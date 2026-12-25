# SPDX-License-Identifier: Apache-2.0
"""CATALOG AGENT — manual-agent
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Searches the internet for device manuals, downloads PDFs, extracts text,
and answers questions about the device using the agent's LLM.

Front-ended by an LLM router: users send plain natural language and the
router decides which internal tool to call (load_manual, ask, status, clear).
The legacy {"action": "...", ...} dict form is still accepted for programmatic
callers (catalog/planner routing).

EXAMPLES (natural language)
───────────────────────────
  "load the manual for my Philips 2200"
  "Philips EP2200 manual please"
  "how do I descale it?"
  "what's the cleaning procedure"
  "what manual is loaded?"
  "forget it" / "clear"

SPAWN CONFIG
────────────
{
  "name":        "manual-agent",
  "type":        "dynamic",
  "description": "Finds device manuals on the web, downloads the PDF, extracts text, and answers questions about the device in natural language using the agent's LLM.",
  "capabilities": ["web_search", "pdf_extraction", "qa_assistant", "device_manuals", "natural_language"],
  "install":     ["httpx", "pymupdf", "pdfplumber", "duckduckgo-search"],
  "input_schema": {
    "text": "str — natural-language request (e.g. 'load the Philips 2200 manual', 'refresh the manual', 'how do I descale it?'). Structured load_manual requests accept device, url and refresh."
  },
  "output_schema": {
    "result":  "str  — Human-readable response (loaded confirmation, answer, status, etc.)",
    "answer":  "str  — LLM-generated answer to a question (when applicable)",
    "device":  "str  — Device model name (when applicable)",
    "url":     "str  — URL of the downloaded manual PDF (when applicable)",
    "pages":   "int  — Number of pages in the PDF (when applicable)",
    "error":   "str  — Error message if something went wrong"
  },
  "poll_interval": 3600
}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

State lives in `agent.state`; the framework passes `agent` to setup(),
handle_task() and process().
"""

import asyncio
import base64
import contextlib
import io
import ipaddress
import json
import logging
import random
import re
import socket
import time
import urllib.parse
import urllib.request
from collections.abc import AsyncIterator, Callable, Iterable
from typing import Any, TypedDict, cast

from wactorz.agents.dynamic.api import AgentAPI
from wactorz.core.state_snapshot import encoded_size

logger: logging.Logger = logging.getLogger("manual-agent")

TRUSTED_SITES = [
    "manualslib.com",
    "manualzz.com",
    "manuals.plus",
    "documents.philips.com",
    "download.p4c.philips.com",
    "support.brother.com",
    "docs.brother.com",
    "support.hp.com",
    "support.epson.net",
    "support.canon.com",
    "dl.owneriq.net",
]

_SEARCH_ENGINE_DOMAINS = {
    "bing.com",
    "microsoft.com",
    "google.com",
    "googleapis.com",
    "gstatic.com",
    "youtube.com",
    "schema.org",
    "w3.org",
    "microsofttranslator.com",
    "bingapis.com",
}


def _on_site(url: str, sites: Iterable[str]) -> bool:
    """Whether ``url``'s host is one of ``sites`` or a subdomain of one.

    Compares the parsed host, never the text: ``manualslib.com`` in a query
    string or in ``manualslib.com.attacker.example`` does not make a URL
    ManualsLib's.
    """
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").rstrip(".")
    except ValueError:
        return False
    return any(host == site or host.endswith("." + site) for site in sites)


def _manualslib_viewer(url: str) -> bool:
    """Whether ``url`` is a ManualsLib viewer page, whose PDF sits at ``/download.pdf``."""
    return (
        _on_site(url, ("manualslib.com",))
        and urllib.parse.urlsplit(url).path.startswith("/manual/")
        and not url.lower().endswith(".pdf")
    )


_STOPWORDS = {
    "how",
    "do",
    "i",
    "the",
    "a",
    "an",
    "is",
    "are",
    "what",
    "where",
    "when",
    "why",
    "can",
    "does",
    "to",
    "for",
    "of",
    "in",
    "on",
    "at",
    "my",
    "this",
    "that",
    "it",
    "its",
    "with",
    "and",
    "or",
    "be",
    "was",
    "will",
    "has",
    "have",
    "use",
    "using",
    "get",
    "me",
    "please",
    "tell",
    "about",
    "there",
    "their",
    "they",
    "we",
    "you",
    "your",
    "which",
    "make",
    "need",
}


# ══════════════════════════════════════════════════════════════════════════════
# setup — initialise state slots
# ══════════════════════════════════════════════════════════════════════════════


_LAST_MANUAL = "last_manual"
_MAX_SAVED_MANUALS = 10
_MAX_SAVED_MANUAL_BYTES = 1024 * 1024
# Leave room for other keys when the cache travels as ASCII-escaped migration JSON.
_MAX_CACHE_WIRE_BYTES = 7 * 1024 * 1024


class _Manual(TypedDict):
    manual_device: str
    manual_url: str
    manual_pages: int
    manual_text: str


def _manual_record(manual: _Manual) -> dict[str, Any]:
    """Keep the text readable unless escaped JSON would take more room than Base64."""
    record: dict[str, Any] = dict(manual)
    text = manual["manual_text"]
    if not text.isascii():
        packed = base64.b64encode(text.encode("utf-8")).decode("ascii")
        if encoded_size({"manual_text_b64": packed}) < encoded_size({"manual_text": text}):
            del record["manual_text"]
            record["manual_text_b64"] = packed
    return record


def _read_manual(value: Any) -> _Manual | None:
    if not isinstance(value, dict):
        return None
    device = value.get("manual_device")
    url = value.get("manual_url")
    pages = value.get("manual_pages")
    text = value.get("manual_text")
    packed = value.get("manual_text_b64")
    if text is None and isinstance(packed, str):
        if len(packed) > 4 * ((_MAX_SAVED_MANUAL_BYTES + 2) // 3):
            return None
        try:
            text = base64.b64decode(packed, validate=True).decode("utf-8")
        except ValueError:
            return None
    if (
        isinstance(device, str)
        and device
        and isinstance(url, str)
        and url
        and isinstance(pages, int)
        and pages > 0
        and isinstance(text, str)
        and text
    ):
        return {
            "manual_device": device,
            "manual_url": url,
            "manual_pages": pages,
            "manual_text": text,
        }
    return None


def _set_active_manual(agent: AgentAPI, manual: _Manual | None) -> None:
    agent.state.update(
        manual
        or {"manual_device": None, "manual_url": None, "manual_pages": 0, "manual_text": None}
    )


def _manual_lock(agent: AgentAPI) -> asyncio.Lock:
    return agent.state.setdefault("manual_write_lock", asyncio.Lock())


def _read_cache(saved: Any) -> tuple[dict[str, _Manual], dict[str, list[str]], str | None]:
    """Keep valid entries, including a single manual saved by an older recipe."""
    legacy = _read_manual(saved)
    if legacy:
        key = _cache_key(legacy["manual_device"])
        return {key: legacy}, {key: [legacy["manual_url"]]}, key
    manuals: dict[str, _Manual] = {}
    urls: dict[str, list[str]] = {}
    if not isinstance(saved, dict):
        return manuals, urls, None
    records = saved.get("manuals")
    if isinstance(records, list):
        for record in records[-_MAX_SAVED_MANUALS:]:
            manual = _read_manual(record)
            if manual:
                manuals[_cache_key(manual["manual_device"])] = manual
    addresses = saved.get("url_cache")
    if isinstance(addresses, dict):
        for key, candidates in list(addresses.items())[-_MAX_SAVED_MANUALS:]:
            if isinstance(key, str) and isinstance(candidates, list):
                urls[key] = [u for u in candidates[:5] if isinstance(u, str) and u]
    active = saved.get("active")
    return manuals, urls, active if isinstance(active, str) and active in manuals else None


async def _restore_manual(agent: AgentAPI) -> None:
    if "saved_manuals" in agent.state:
        return
    async with _manual_lock(agent):
        if "saved_manuals" not in agent.state:
            saved = await asyncio.to_thread(agent.recall, _LAST_MANUAL)
            manuals, urls, active = await asyncio.to_thread(_read_cache, saved)
            agent.state.update(saved_manuals=manuals, url_cache=urls, saved_device=active)
            _set_active_manual(agent, manuals.get(active) if active else None)


def _persist_manual(
    agent: AgentAPI,
    manual: _Manual | None,
    manuals: dict[str, _Manual],
    urls: dict[str, list[str]],
    active: str | None,
) -> tuple[str | None, str]:
    """Write one snapshot, working on copies while the caller holds the write lock."""
    warning = ""
    if manual is not None:
        key = _cache_key(manual["manual_device"])
        url = manual["manual_url"]
        previous = urls.pop(key, [])
        urls[key] = [url, *[u for u in previous if u != url][:4]]
        if len(urls) > _MAX_SAVED_MANUALS:
            del urls[next(iter(urls))]
        if len(json.dumps(manual, ensure_ascii=False).encode("utf-8")) > _MAX_SAVED_MANUAL_BYTES:
            warning = (
                "This manual exceeds 1 MiB and was not saved. "
                "Its text is available only in this session."
            )
        else:
            # The last entry is the most recently used, including after a cache hit.
            manuals.pop(key, None)
            manuals[key] = manual
            active = key
            if len(manuals) > _MAX_SAVED_MANUALS:
                del manuals[next(iter(manuals))]

    records = [_manual_record(entry) for entry in manuals.values()]
    record = {"manuals": records, "url_cache": urls, "active": active}
    while len(manuals) > 1 and encoded_size(record) > _MAX_CACHE_WIRE_BYTES:
        del manuals[next(iter(manuals))]
        records.pop(0)
    agent.persist(_LAST_MANUAL, record if manuals or urls else None)
    return active, warning


async def _update_cache(agent: AgentAPI, manual: _Manual | None) -> str:
    """Remember a load or forget just the active device. Called under the write lock."""
    manuals = agent.state["saved_manuals"].copy()
    urls = agent.state["url_cache"].copy()
    active = agent.state["saved_device"]
    if manual is None:
        key = _cache_key(agent.state.get("manual_device") or "")
        manuals.pop(key, None)
        urls.pop(key, None)
        active = None
    try:
        active, warning = await asyncio.to_thread(
            _persist_manual, agent, manual, manuals, urls, active
        )
    except (OSError, ValueError, RuntimeError) as exc:
        if manual is None:
            raise
        logger.warning("Could not save manual for %s: %s", manual["manual_device"], exc)
        warning = "This manual was not saved because storage failed. Its text is available only in this session."
    else:
        agent.state.update(saved_manuals=manuals, url_cache=urls, saved_device=active)
    _set_active_manual(agent, manual)
    agent.state["manual_warning"] = warning
    if warning:
        await agent.log(warning)
    return warning


async def _cached_manual_result(
    agent: AgentAPI, device: str, explicit_url: str | None, refresh: bool
) -> dict[str, Any] | None:
    if explicit_url or refresh:
        return None
    key = _cache_key(device)
    async with _manual_lock(agent):
        manual = _read_manual(agent.state)
        if manual is not None and key == _cache_key(manual["manual_device"]):
            return _manual_loaded_result(manual, agent.state.get("manual_warning", ""))
        manual = agent.state["saved_manuals"].get(key)
        if manual is None:
            return None
        warning = await _update_cache(agent, manual)
        return _manual_loaded_result(manual, warning)


def _manual_loaded_result(manual: _Manual, warning: str = "") -> dict[str, Any]:
    device, url = manual["manual_device"], manual["manual_url"]
    pages, text = manual["manual_pages"], manual["manual_text"]
    return {
        "success": True,
        "saved": not warning,
        "device": device,
        "url": url,
        "pages": pages,
        "chars": len(text),
        "preview": text[:300].replace("\n", " ").strip(),
        "result": (
            f"Manual loaded: {device}\n  URL:   {url}\n  Pages: {pages}\n  Chars: {len(text):,}"
            + (f"\n{warning}" if warning else "")
        ),
    }


async def setup(agent: AgentAPI) -> None:
    """Restore the last manual and say how to talk to the agent."""
    await _restore_manual(agent)
    await agent.log(
        "Manual agent ready. Talk to me in plain English — e.g. "
        "'load the Philips 2200 manual' or 'how do I descale it?'"
    )


# ══════════════════════════════════════════════════════════════════════════════
# handle_task — main entry point for @manual-agent messages
# ══════════════════════════════════════════════════════════════════════════════


async def handle_task(agent: AgentAPI, payload: str | dict[str, Any]) -> dict[str, Any]:
    """Handle a task.

    Two entry modes:

      1. Natural language (preferred):
         payload = "how do I descale my Philips 2200?"
         payload = {"text": "load the manual for HP LaserJet M404"}
         → routed through the LLM tool-router, which picks load_manual / ask /
           status / clear automatically and extracts the device or question.

      2. Legacy dict (for catalog/planner programmatic calls):
         payload = {"action": "load_manual", "device": "Philips 2200"}
         payload = {"action": "ask", "question": "how do I descale?"}
         → handled directly, no LLM round-trip.
    """
    await _restore_manual(agent)

    # ── Normalise payload to {text, action?, device?, question?, url?} ──────
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except Exception:
            payload = {"text": payload}

    if not isinstance(payload, dict):
        return {"error": "Invalid payload — expected str or dict"}

    # If the inner "text" field itself looks like JSON, unwrap one level
    # (this happens when messages come through @mention routing).
    raw_text = payload.get("text") or payload.get("message") or payload.get("query") or ""
    if isinstance(raw_text, str) and raw_text.strip().startswith("{"):
        try:
            inner = json.loads(raw_text)
            if isinstance(inner, dict):
                payload = {**payload, **inner}
        except ValueError:
            pass  # looked like JSON and was not: the text is the request

    # ── Mode 1: explicit action field → legacy direct dispatch ──────────────
    action = str(payload.get("action") or "").strip().lower()
    if action:
        return await _dispatch_action(agent, action, payload)

    # ── Mode 2: free-text → LLM router ──────────────────────────────────────
    text = (
        payload.get("text")
        or payload.get("query")
        or payload.get("question")
        or payload.get("message")
        or ""
    )
    if isinstance(text, str):
        text = text.strip()

    if not text:
        return {
            "error": "Empty request.",
            "hint": "Send a natural-language message like 'load the Philips 2200 manual' "
            "or 'how do I descale it?'",
        }

    if _REFRESH_CURRENT_RE.fullmatch(text):
        return await _load_manual_async(agent, agent.state.get("manual_device") or "", refresh=True)
    if not agent.llm:
        # No LLM available — fall back to a best-effort heuristic so the agent
        # is still useful in pure-programmatic deployments.
        return await _heuristic_route(agent, text)

    return await _llm_route(agent, text)


# ══════════════════════════════════════════════════════════════════════════════
# Action dispatcher (shared by legacy dict mode and LLM router)
# ══════════════════════════════════════════════════════════════════════════════


async def _dispatch_action(agent: AgentAPI, action: str, payload: dict[str, Any]) -> dict[str, Any]:
    if action == "load_manual":
        refresh = payload.get("refresh") is True or payload.get("force") is True
        device = payload.get("device") or payload.get("query") or payload.get("text", "")
        if refresh and not device:
            device = agent.state.get("manual_device")
        if not device:
            return {"error": "Missing 'device' field"}
        explicit_url = payload.get("url")
        return await _load_manual(agent, device, explicit_url=explicit_url, refresh=refresh)

    if action == "ask":
        question = payload.get("question") or payload.get("query") or payload.get("text", "")
        if not question:
            return {"error": "Missing 'question' field"}
        return await _ask(agent, question)

    if action == "status":
        return _status(agent)

    if action == "clear":
        async with _manual_lock(agent):
            # A download started earlier may still finish after this clear.
            agent.state["manual_generation"] = agent.state.get("manual_generation", 0) + 1
            await _update_cache(agent, None)
        return {"status": "cleared", "result": "Manual cleared."}

    return {
        "error": f"Unknown action: '{action}'",
        "supported": ["load_manual", "ask", "status", "clear"],
    }


# ══════════════════════════════════════════════════════════════════════════════
# LLM router — turns natural language into a tool call
# ══════════════════════════════════════════════════════════════════════════════

_ROUTER_SYSTEM = """\
You are the dispatcher for a device-manual assistant. Your ONLY job is to
classify the user's message into one of four tools and return a single JSON
object — nothing else, no prose, no markdown fences.

Tools:

  load_manual  — Use when the user wants to fetch/load/find a manual for a
                 specific device. Extract the device model name and NORMALIZE
                 it: correct obvious brand-name misspellings (e.g. "Phillips"
                 → "Philips", "Cannon" → "Canon", "Sumsung" → "Samsung") and
                 use the canonical form. Drop conversational filler ("please",
                 "my", "the", "its a coffee machine"). Keep model numbers
                 and variant suffixes exactly as given.
                 Example: "load the Phillips 2200 manual its a coffee machine"
                          → {"tool": "load_manual", "device": "Philips 2200"}
                 Include "refresh": true only for an explicit request to refresh
                 or re-download the PDF. Use the current model if omitted.
                 Example: "get a fresh copy of the Bosch 100 manual"
                          → {"tool": "load_manual", "device": "Bosch 100", "refresh": true}

  ask          — Use when the user asks a question ABOUT the currently-loaded
                 manual (how-to, troubleshooting, specs, settings). Pass the
                 question through verbatim.
                 Example: "how do I descale it?" → {"tool": "ask",
                                                    "question": "how do I descale it?"}

  status       — Use when the user asks what manual is currently loaded, or
                 wants to see the current state. Use this for short greetings
                 ("hi", "hello") when nothing is loaded yet, so the user sees
                 the agent is idle.
                 Example: "what's loaded?" → {"tool": "status"}

  clear        — Use when the user wants to forget/reset/clear the current
                 manual.
                 Example: "forget it" → {"tool": "clear"}

Disambiguation rules:
  • If the user asks to load a manual, use load_manual even for the loaded device.
  • If a device model is mentioned AND no manual is loaded yet → load_manual.
  • If a device model is mentioned AND it MATCHES the loaded device → ask.
  • If a device model is mentioned AND it is DIFFERENT from the loaded
    device → load_manual (the user is switching devices).
  • If the message is a question with no device name and a manual is loaded
    → ask.
  • If the message is a question with no device name and NO manual is
    loaded → load_manual with the best guess at the device (or, if no device
    is recoverable, ask anyway and let the downstream layer report
    "no manual loaded").

Return EXACTLY one JSON object with a "tool" key. No code fences, no
explanation, no extra keys beyond {tool, device, question, refresh}.
"""


async def _llm_route(agent: AgentAPI, text: str) -> dict[str, Any]:
    """Ask the LLM which tool to call, then call it."""
    loaded_device = agent.state.get("manual_device")
    loaded_pages = agent.state.get("manual_pages", 0)

    state_line = (
        f"Currently loaded manual: {loaded_device} ({loaded_pages} pages)"
        if loaded_device
        else "Currently loaded manual: (none)"
    )

    prompt = f"{state_line}\n\nUser message: {text!r}\n\nReturn the JSON tool call now."

    await agent.log(f"Routing via LLM: {text!r}")

    # The caller routes here only with an LLM; without one, the heuristic answers.
    llm = agent.llm
    if llm is None:
        return await _heuristic_route(agent, text)
    try:
        raw = await llm.complete(
            messages=[{"role": "user", "content": prompt}],
            system=_ROUTER_SYSTEM,
        )
    except Exception as e:
        await agent.log(f"LLM router failed: {e} — falling back to heuristic")
        return await _heuristic_route(agent, text)

    decision = _parse_router_json(raw)
    if not decision:
        await agent.log(f"LLM returned un-parseable router output: {raw!r} — using heuristic")
        return await _heuristic_route(agent, text)

    tool = str(decision.get("tool") or "").strip().lower()
    await agent.log(
        f"Router decision: tool={tool!r} args={ {k: v for k, v in decision.items() if k != 'tool'} }"
    )

    if tool == "load_manual":
        refresh = decision.get("refresh") is True
        device = (decision.get("device") or "").strip()
        if refresh and not device:
            device = loaded_device
        if not device:
            return {
                "error": "I couldn't figure out which device manual to load.",
                "hint": "Try: 'load the manual for <device model>'.",
            }
        return await _load_manual_async(agent, device, refresh=refresh)

    if tool == "ask":
        question = (decision.get("question") or text).strip()
        return await _ask(agent, question)

    if tool == "status":
        return _status(agent)

    if tool == "clear":
        return await _dispatch_action(agent, "clear", {})

    # Unknown tool from the LLM — fall back
    await agent.log(f"Router returned unknown tool {tool!r} — using heuristic")
    return await _heuristic_route(agent, text)


def _parse_router_json(raw: Any) -> dict[str, Any] | None:
    """Extract a JSON object from the LLM's response.

    Tolerates:
      - Bare JSON
      - JSON inside ```json ... ``` fences
      - Leading/trailing prose around a single {...} block
    """
    if not isinstance(raw, str):
        return None
    s = raw.strip()

    # Strip markdown fences if present
    if s.startswith("```"):
        # remove leading ``` (possibly ```json) and trailing ```
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```\s*$", "", s)
        s = s.strip()

    # Try whole-string parse first
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass  # fall through to the embedded-object search below

    # Fall back: greedy brace-matched substring
    m = re.search(r"\{[\s\S]*\}", s)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj
        except Exception:
            return None
    return None


# ══════════════════════════════════════════════════════════════════════════════
# Heuristic router — fallback used when no LLM is available or the LLM fails
# ══════════════════════════════════════════════════════════════════════════════

# Cheap keyword detector — only used as a last resort. The LLM router above
# is the primary path.
# The whole message, not a word in it: "reset" and "drop" are also what people
# ask a manual about ("how do I reset the filter counter?").
_CLEAR_RE = re.compile(
    r"^\s*(?:please\s+)?(?:clear|reset|forget|unload|drop)"
    r"(?:\s+(?:it|that|this|everything|(?:the|this|current|the\s+current)\s+manual))?"
    r"\s*[.!]?\s*$",
    re.IGNORECASE,
)
# A question, by how it starts: with a manual loaded, one is about that manual,
# even when it says "get" or "instructions" as a load request would.
_QUESTION_RE = re.compile(
    r"^\s*(?:how|what|why|where|when|which|who|is|are|does|do|did|should|will|would)\b",
    re.IGNORECASE,
)
_STATUS_RE = re.compile(
    r"\b(status|what(?:'s| is) loaded|which manual|current manual)\b", re.IGNORECASE
)
_REFRESH_CURRENT_RE = re.compile(
    r"\s*(?:please\s+)?(?:refresh|re-?download|reload)"
    r"(?:\s+(?:it|(?:the |this |current |the current )?manual))?\s*[.!]?\s*",
    re.IGNORECASE,
)
_LOAD_RE = re.compile(
    r"\b(load|fetch|get|find|download|search for|refresh|re-?download|reload)\b.*\b(manual|guide|instructions?)\b",
    re.IGNORECASE,
)


async def _heuristic_route(agent: AgentAPI, text: str) -> dict[str, Any]:
    """No-LLM fallback. Tries to do the right thing with regex/keywords."""
    if _CLEAR_RE.search(text):
        return await _dispatch_action(agent, "clear", {})

    if _STATUS_RE.search(text):
        return _status(agent)

    if agent.state.get("manual_text") and _QUESTION_RE.search(text):
        return await _ask(agent, text)

    # Looks like a load request
    if _LOAD_RE.search(text):
        # Strip command verbs to recover the device name
        device = re.sub(
            r"\b(please|can you|could you|load|fetch|get|find|download|search for|refresh|re-?download|reload|the|a|an|manual|guide|instructions?|for|my|of)\b",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip(" ,.?!\"'")
        if device:
            refresh = bool(re.search(r"\b(refresh|re-?download|reload)\b", text, re.IGNORECASE))
            return await _load_manual_async(agent, device, refresh=refresh)

    # Default: if a manual is loaded, treat as a question; else ask to load
    if agent.state.get("manual_text"):
        return await _ask(agent, text)

    return {
        "error": "No manual loaded yet, and I couldn't tell which device you mean.",
        "hint": "Try: 'load the manual for <device model>'.",
    }


# ══════════════════════════════════════════════════════════════════════════════
# Load manual
# ══════════════════════════════════════════════════════════════════════════════


async def _load_manual_async(
    agent: AgentAPI, device: str, explicit_url: str | None = None, *, refresh: bool = False
) -> dict[str, Any]:
    """User-facing load.

    The full search + download + extract can run well past the
    handle_task timeout, so kick it off in the background and return an immediate
    acknowledgement; the final outcome is pushed to the chat panel via
    notify_user() when it's ready.

    Falls back to a synchronous load when the runtime has no background-task
    support, so behaviour is safe everywhere. Every current runtime offers it --
    a node runs the same agent API main does -- but this program is also run by
    hand and pasted into older installs.
    """
    if not device:
        return {"error": "No manual loaded to refresh. Specify a device."}
    cached = await _cached_manual_result(agent, device, explicit_url, refresh)
    if cached is not None:
        return cached
    if hasattr(agent, "run_in_background"):
        generation: int = agent.state.get("manual_generation", 0)
        agent.run_in_background(_load_manual_bg(agent, device, explicit_url, generation, refresh))
        return _ack_load(device)
    return await _load_manual(agent, device, explicit_url=explicit_url, refresh=refresh)


async def _load_manual_bg(
    agent: AgentAPI, device: str, explicit_url: str | None, generation: int, refresh: bool
) -> None:
    """Run the slow load, then notify the user with the outcome."""
    try:
        result = await _load_manual(
            agent, device, explicit_url, generation=generation, refresh=refresh
        )
    except Exception as e:
        await agent.log(f"Background manual load crashed: {e}")
        result = {"error": str(e)}
    if generation != agent.state.get("manual_generation", 0):
        return
    # Both success and failure returns carry a human-readable "result" string.
    message = result.get("result") or result.get("error") or "Manual load finished."
    if hasattr(agent, "notify_user"):
        try:
            await agent.notify_user(message)
        except Exception as e:
            await agent.log(f"notify_user failed: {e}")
        else:
            return
    # No push channel available — at least leave it in the event log.
    await agent.log(message)


def _ack_load(device: str) -> dict[str, Any]:
    return {
        "status": "loading",
        "result": (
            f"Searching for the {device} manual now — I'll download it, read it, "
            f"and message you here when it's ready. Feel free to keep chatting."
        ),
    }


async def _load_manual(
    agent: AgentAPI,
    device: str,
    explicit_url: str | None = None,
    *,
    generation: int | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Try to load a manual for ``device``.

    On failure, ask the LLM for spelling/
    naming variants and retry up to 2 more times. This catches misspellings
    (Phillips → Philips, Cannon → Canon) and brand-omission cases (just "2200"
    → "Philips 2200") that survived the router's normalization.

    If an explicit URL is given, no retry is done — the caller has chosen.
    """
    if generation is None:
        generation = int(agent.state.get("manual_generation", 0))
    # ── Attempt 1 — as given ─────────────────────────────────────────────
    result = await _load_manual_once(agent, device, explicit_url, generation, refresh)
    if explicit_url or "error" not in result:
        return result

    # ── Retry only if the failure was "couldn't find" (not a download error)
    # and we have an LLM to consult.
    err = (result.get("error") or "").lower()
    no_candidates = "could not find" in err  # see _load_manual_once's wording
    if not no_candidates or not agent.llm:
        return result

    variants = await _suggest_device_variants(agent, device)
    if not variants:
        return result

    await agent.log(f"Retrying with LLM-suggested variants: {variants}")

    tried = {device.lower().strip()}
    last_result = result
    for v in variants[:2]:  # cap at 2 retries
        if not v or v.lower().strip() in tried:
            continue
        tried.add(v.lower().strip())
        await agent.log(f"Trying variant: {v!r}")
        r2 = await _load_manual_once(agent, v, None, generation, refresh)
        if "error" not in r2:
            # Success — but tag the result so the caller knows we corrected
            r2 = dict(r2)
            r2["corrected_from"] = device
            r2["result"] = f"(Resolved '{device}' → '{v}')\n" + (r2.get("result") or "")
            return r2
        last_result = r2

    # All variants failed — return the most recent failure (best diagnostics)
    return last_result


async def _suggest_device_variants(agent: AgentAPI, device: str) -> list[str]:
    """Ask the LLM for up to 3 alternate spellings/forms of the device name

    Ordered most-likely first. Returns [] on any failure so the caller can
    fall back gracefully.
    """
    prompt = (
        f"The user asked for the manual of: {device!r}\n\n"
        f"Web search found no results. Suggest up to 3 alternate forms of "
        f"this device name that a manufacturer would actually use, ordered "
        f"most-likely first. Apply these fixes:\n"
        f"  • Correct misspellings of brand names "
        f"(Phillips→Philips, Cannon→Canon, Sumsung→Samsung, etc.)\n"
        f"  • If the brand is missing but inferrable, prepend it.\n"
        f"  • If the model number has a common prefix family "
        f"(Philips espresso 2200 → EP2200), include the prefixed form.\n"
        f"  • If a model number was given without the brand, include both.\n\n"
        f"Return ONLY a JSON array of strings — no prose, no markdown.\n"
        f'Example output: ["Philips EP2200", "Philips 2200 series"]'
    )
    llm = agent.llm
    if llm is None:
        return []
    try:
        raw = await llm.complete(
            messages=[{"role": "user", "content": prompt}],
            system="You are a device-naming expert. Return only valid JSON.",
        )
    except Exception as e:
        await agent.log(f"Variant suggestion LLM call failed: {e}")
        return []

    if not isinstance(raw, str):
        return []
    s = raw.strip()
    if s.startswith("["):
        try:
            arr = json.loads(s)
            return [str(x) for x in arr if isinstance(x, (str,))]
        except (ValueError, TypeError):
            pass  # fall through to the greedy match below
    # Try greedy array match
    m = re.search(r"\[[\s\S]*?\]", s)
    if m:
        try:
            arr = json.loads(m.group(0))
            return [str(x) for x in arr if isinstance(x, (str,))]
        except Exception:
            return []
    return []


async def _candidate_urls(
    agent: AgentAPI, device: str, explicit_url: str | None
) -> AsyncIterator[str]:
    """Search only after the working addresses have all failed to yield text."""
    if explicit_url:
        yield explicit_url
        return
    remembered: list[str] = agent.state.get("url_cache", {}).get(_cache_key(device), [])
    for url in remembered:
        yield url
    seen = set(remembered)
    for url in await asyncio.to_thread(_find_manual_candidates, agent, device):
        if url and url not in seen:
            seen.add(url)
            yield url


async def _load_manual_once(
    agent: AgentAPI, device: str, explicit_url: str | None, generation: int, refresh: bool
) -> dict[str, Any]:
    cancelled = {"error": "Manual load cancelled because the manual was cleared."}
    if generation != agent.state.get("manual_generation", 0):
        return cancelled
    cached = await _cached_manual_result(agent, device, explicit_url, refresh)
    if cached is not None:
        return cached

    await agent.log(f"Searching for manual: {device}")

    candidates: list[str] = []
    async for pdf_url in _candidate_urls(agent, device, explicit_url):
        if generation != agent.state.get("manual_generation", 0):
            return cancelled
        candidates.append(pdf_url)
        i = len(candidates)
        await agent.log(f"[{i}] Trying: {pdf_url}")
        pdf_bytes = await _download_pdf(agent, pdf_url)
        if not pdf_bytes:
            await agent.log(f"[{i}] Download failed — next")
            continue

        size_kb = len(pdf_bytes) // 1024
        await agent.log(f"[{i}] Downloaded {size_kb} KB — extracting...")

        text, pages = await asyncio.to_thread(_extract_text, agent, pdf_bytes)
        if not text:
            await agent.log(f"[{i}] No extractable text — next")
            continue

        manual: _Manual = {
            "manual_text": text,
            "manual_device": device,
            "manual_url": pdf_url,
            "manual_pages": pages,
        }
        async with _manual_lock(agent):
            if generation != agent.state.get("manual_generation", 0):
                return cancelled
            warning = await _update_cache(agent, manual)

        await agent.log(f"✓ Manual loaded: {device} — {pages} pages, {len(text):,} chars")
        return _manual_loaded_result(manual, warning)

    if not candidates:
        await agent.alert(f"No PDF manual found for: {device}", "warning")
        return {
            "error": f"Could not find a PDF manual for: {device}",
            "result": (
                f"I couldn't find a PDF manual for '{device}'. "
                f"Search engines may be rate-limiting — try again in a few minutes, "
                f"or send the URL directly: "
                f'{{"action": "load_manual", "device": "{device}", "url": "https://..."}}'
            ),
            "hint": "Search engines may be rate-limiting. Try again in a few minutes, or "
            "pass an explicit url field with the manual URL.",
        }

    await agent.alert(f"All {len(candidates)} candidates failed for: {device}", "warning")
    return {
        "error": f"Could not load any of {len(candidates)} candidate manuals for: {device}",
        "result": (
            f"I found {len(candidates)} possible manual URLs for '{device}' but "
            f"couldn't successfully download and extract any of them. The PDFs may be "
            f"behind a paywall, redirecting to a viewer page, or simply offline. "
            f"You can supply a direct URL by sending: "
            f'{{"action": "load_manual", "device": "{device}", "url": "https://..."}}'
        ),
        "candidates_tried": candidates,
    }


# ══════════════════════════════════════════════════════════════════════════════
# Search — collect candidates (don't pick just one)
# ══════════════════════════════════════════════════════════════════════════════


def _find_manual_candidates(agent: AgentAPI, device: str) -> list[str]:
    """Returns an ORDERED list of candidate URLs (best first).

    The loader tries
    them one by one, so a 404 or non-PDF HTML page doesn't end the search.
    De-duplicates while preserving order.
    """
    try:
        import httpx  # optional dependency: installed with the recipe
    except ImportError:
        return []

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }

    candidates: list[str] = []

    def add(url: str) -> None:
        if url and url.startswith("http") and url not in candidates:
            candidates.append(url)

    # ── Pass 1: direct vendor patterns (Philips EPxxxx model numbers) ────
    model_m = re.search(r"EP\d{4}", device, re.IGNORECASE)
    if model_m:
        model = model_m.group(0).upper()
        ml = model.lower()
        logger.info("Pass 1: trying direct Philips URLs for model %s", model)
        direct_urls = [
            f"https://www.download.p4c.philips.com/files/e/{ml}/{ml}_pss_aenghk.pdf",
            f"https://www.download.p4c.philips.com/files/e/{ml}_31/{ml}_31_pss_aenghk.pdf",
            f"https://www.download.p4c.philips.com/files/e/{ml}/{ml}_user_manual_en.pdf",
        ]
        try:
            with httpx.Client(follow_redirects=True, timeout=10, headers=headers) as client:
                for url in direct_urls:
                    try:
                        r = client.head(url)
                        ct = r.headers.get("content-type", "")
                        if r.status_code == 200 and ("pdf" in ct or url.endswith(".pdf")):
                            logger.info("  ✓ direct URL works: %s", url)
                            add(url)
                    except Exception:  # noqa: S112  # an unreachable guess is just not a candidate
                        continue
        except Exception as e:
            logger.info("  Philips direct check failed: %s", e)

    # ── Pass 2: DuckDuckGo HTML scrape (THIS is what works — your logs ───
    #     showed 40 hits / 10 URLs from this pass).  We promote it before
    #     DDGS-package queries because:
    #       - it's faster (one HTTP request per query, no multi-page paginate)
    #       - it gives us direct .pdf URLs more reliably
    ddg_urls = _ddg_html_scrape(agent, device, headers)
    for u in ddg_urls:
        add(u)

    # ── Pass 3: DDGS library — only if we still need more candidates ─────
    if len(candidates) < 3:
        ddgs_urls = _ddgs_collect(agent, device)
        for u in ddgs_urls:
            add(u)
    else:
        logger.info("Skipping DDGS library: already have %s candidates", len(candidates))

    logger.info("Total unique candidates collected: %s", len(candidates))
    for i, u in enumerate(candidates[:10], 1):
        logger.info("  [%s] %s", i, u)

    return candidates


def _ddgs_collect(agent: AgentAPI, device: str) -> list[str]:
    """Run DDGS queries, return ALL plausible manual URLs (best-tier first)."""
    queries = [
        f"{device} user manual filetype:pdf",
        f'"{device}" manual site:manualslib.com',
        f"{device} owner manual PDF download",
    ]

    def get_url(r: dict[str, Any]) -> str:
        return r.get("href") or r.get("url") or r.get("link") or ""

    out: list[str] = []
    try:
        try:
            from ddgs import DDGS  # pyright: ignore[reportMissingImports]

            logger.info("Pass 2: using ddgs package")
        except ImportError:
            # Optional, installed with the recipe; the older name of the ddgs package.
            from duckduckgo_search import DDGS  # pyright: ignore[reportMissingImports]

            logger.info("Pass 2: using legacy duckduckgo_search")

        # DDGS supports a comma-separated backend string for ordered fallback.
        # Prefer duckduckgo (real destination URLs) and google/brave (good
        # quality), with bing last because bing has been returning brand
        # homepages instead of manual pages.
        BACKENDS = "duckduckgo, brave, google, yahoo, bing"

        with DDGS() as ddgs:
            for query in queries:
                try:
                    try:
                        results = list(ddgs.text(query, max_results=8, backend=BACKENDS))
                    except TypeError:
                        # very old API — no backend param
                        results = list(ddgs.text(query, max_results=8))

                    logger.info("  query=%r → %s results", query, len(results))
                    if results:
                        # log up to 3 URLs so you can see what we're getting
                        for i, r in enumerate(results[:3]):
                            logger.info(
                                "    [%s] %r  title=%r", i, get_url(r), r.get("title", "")[:50]
                            )

                    ranked = _rank_manual_urls(results, get_url)
                    logger.info("    → %s URL(s) passed the manual filter", len(ranked))
                    out.extend(ranked)
                except Exception as e:
                    logger.info("  DDGS query failed (%r): %s", query, e)
                    continue
    except Exception as e:
        logger.info("Pass 2: DDGS unavailable (%s)", e)
    return out


def _ddg_html_scrape(agent: AgentAPI, device: str, headers: dict[str, Any]) -> list[str]:
    """HTML-search-engine scraping with rate-limit handling.

    Strategy:
      1. Try DuckDuckGo HTML  (html.duckduckgo.com)
      2. If DDG returns 202 (rate-limited) on the first query, skip the rest
         and try Mojeek (independent index, very rarely rate-limits)
      3. Between queries, sleep with jitter to avoid tripping anti-bot
      4. Rotate User-Agent across queries

    Your previous log showed DDG returning 202 (Accepted but no body) — that's
    its "soft block" response. Hammering it harder makes it worse, so we back
    off and switch engines instead.
    """
    try:
        import httpx  # optional dependency: installed with the recipe
    except ImportError:
        return []

    logger.info("Pass 3: HTML-scrape search engines (DDG → Mojeek)")

    queries = [
        f"{device} user manual filetype:pdf",
        f"{device} manual site:manualslib.com",
        f"{device} owner manual PDF",
    ]

    user_agents = [
        "Mozilla/5.0 (X11; Linux x86_64; rv:121.0) Gecko/20100101 Firefox/121.0",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
    ]

    out: list[Any] = []

    def _harvest(html: str, source: str) -> list[str]:
        """Pull manual-shaped URLs out of an HTML response."""
        page_urls: list[Any] = []

        # Direct anchor URLs
        for u in re.findall(r'href="(https?://[^"]+)"', html):
            if _on_site(u, _SEARCH_ENGINE_DOMAINS):
                continue
            if u.lower().endswith(".pdf") or _on_site(u, ("manualslib.com",)):
                page_urls.append(u)

        # DDG redirect wrapper /l/?uddg=<urlencoded>
        for m in re.finditer(r'/l/\?(?:kh=[^&]*&)?uddg=([^"&]+)', html):
            try:
                decoded = urllib.parse.unquote(m.group(1))
                if decoded.startswith("http") and not _on_site(decoded, _SEARCH_ENGINE_DOMAINS):
                    page_urls.append(decoded)
            except Exception:  # noqa: S112  # one malformed result link is skipped
                continue

        cleaned: list[Any] = []
        for u in page_urls:
            # Rewrite ManualsLib viewer pages → direct PDF download
            if _manualslib_viewer(u):
                u = u.split("?")[0].rstrip("/")
                u = u[:-5] + "/download.pdf" if u.endswith(".html") else u + "/download.pdf"
            cleaned.append(u)

        logger.info("  [%s] harvested %s URLs", source, len(cleaned))
        return cleaned

    # ── Engine 1: DuckDuckGo HTML ────────────────────────────────────────
    ddg_blocked = False
    ddg_headers = dict(headers)

    with httpx.Client(follow_redirects=True, timeout=15) as client:
        for i, query in enumerate(queries):
            ddg_headers["User-Agent"] = random.choice(user_agents)  # noqa: S311  # varies a header, not a secret
            q = urllib.parse.quote_plus(query)
            url = f"https://html.duckduckgo.com/html/?q={q}"
            try:
                r = client.get(url, headers=ddg_headers)
            except Exception as e:
                logger.info("  [DDG] query=%r: request failed (%s)", query, e)
                continue

            if r.status_code == 202 or not r.text or len(r.text) < 500:
                # 202 = rate-limited / no body
                logger.info(
                    "  [DDG] query=%r: status=%s body_len=%s — likely rate-limited",
                    query,
                    r.status_code,
                    len(r.text),
                )
                ddg_blocked = True
                # Don't keep hammering — break out and try Mojeek
                break
            if r.status_code != 200:
                logger.info("  [DDG] query=%r: status %s", query, r.status_code)
                continue

            out.extend(_harvest(r.text, "DDG"))

            # Jittered delay between queries (1.5–3.0s) to look human
            if i < len(queries) - 1:
                time.sleep(1.5 + random.random() * 1.5)  # noqa: S311  # jitter, not a secret

    # ── Engine 2: Mojeek (independent index, fallback when DDG is blocked) ─
    if ddg_blocked or len(out) < 3:
        logger.info("  [DDG] blocked or sparse — trying Mojeek")
        with httpx.Client(follow_redirects=True, timeout=15) as client:
            mojeek_headers = dict(headers)
            for i, query in enumerate(queries):
                mojeek_headers["User-Agent"] = random.choice(user_agents)  # noqa: S311  # varies a header, not a secret
                q = urllib.parse.quote_plus(query)
                url = f"https://www.mojeek.com/search?q={q}"
                try:
                    r = client.get(url, headers=mojeek_headers)
                except Exception as e:
                    logger.info("  [Mojeek] query=%r: request failed (%s)", query, e)
                    continue

                if r.status_code != 200 or len(r.text) < 500:
                    logger.info(
                        "  [Mojeek] query=%r: status=%s body_len=%s",
                        query,
                        r.status_code,
                        len(r.text),
                    )
                    continue

                out.extend(_harvest(r.text, "Mojeek"))

                if i < len(queries) - 1:
                    time.sleep(1.0 + random.random() * 1.0)  # noqa: S311  # jitter, not a secret

    # Dedupe preserving order
    seen = set()
    deduped = []
    for u in out:
        if u not in seen:
            seen.add(u)
            deduped.append(u)

    logger.info("  HTML scrape total: %s unique URLs", len(deduped))
    return deduped


def _rank_manual_urls(
    results: list[dict[str, Any]], get_url_fn: Callable[[dict[str, Any]], str]
) -> list[str]:
    """Take a list of search-result dicts and return URLs.

    In priority order:
      Tier 1: direct .pdf
      Tier 2: trusted manual host
      Tier 3: URL or body mentions 'manual' or 'pdf', not a search engine
    """
    t1, t2, t3 = [], [], []
    for r in results:
        u = get_url_fn(r)
        if not u or not u.startswith("http"):
            continue
        u_lower = u.lower()

        # Skip search-engine self-links
        if _on_site(u, _SEARCH_ENGINE_DOMAINS):
            continue

        if u_lower.endswith(".pdf"):
            t1.append(u)
            continue

        if _on_site(u, TRUSTED_SITES):
            # ManualsLib viewer pages → append /download.pdf
            if _on_site(u, ("manualslib.com",)):
                t2.append(u.rstrip("/") + "/download.pdf")
            else:
                t2.append(u)
            continue

        body = (r.get("body", "") + " " + r.get("title", "")).lower()
        if "manual" in u_lower or "pdf" in u_lower or "manual" in body or "pdf" in body:
            t3.append(u)

    return t1 + t2 + t3


# ══════════════════════════════════════════════════════════════════════════════
# Download
# ══════════════════════════════════════════════════════════════════════════════


#: The most a download may weigh. A manual runs to tens of megabytes at most; a
#: response still streaming past this is not one, and would otherwise be held in
#: memory whole.
MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024

#: How many redirects a download follows before giving up.
MAX_REDIRECTS = 5

#: How long each step of a download -- connecting, a proxy's tunnel, the TLS
#: handshake, each read -- may take, in seconds.
DOWNLOAD_TIMEOUT_S = 60.0

#: The most a proxy's answer to CONNECT may weigh before its blank line.
MAX_PROXY_REPLY_BYTES = 64 * 1024

#: Sent with every download: some sites refuse a client that does not look like a browser.
DOWNLOAD_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
}


def _public_address(url: str) -> str | None:
    """The address to fetch ``url`` from, or None unless it is http(s) and its host is public.

    The URLs come from search results and from links inside fetched pages, and
    the machine running this agent sits on a private network. Without the check
    a result -- or a redirect from one -- could point it at a router's admin page
    or a cloud metadata address. Every address the host resolves to must be
    public, and the one returned is the one connected to (see `_pinned`), so a
    name that resolves differently a moment later cannot move the request onto
    the private network. Blocking: resolves the host, so call it off the event
    loop.
    """
    parsed = urllib.parse.urlsplit(url)
    host = _ascii_host(url) if parsed.scheme in ("http", "https") else None
    if not host:
        return None
    try:
        infos = socket.getaddrinfo(host, parsed.port or None)
    except (OSError, UnicodeError):
        return None
    addresses = [str(info[4][0]).split("%", 1)[0] for info in infos]
    if not addresses or not all(ipaddress.ip_address(a).is_global for a in addresses):
        return None
    return addresses[0]


def _ascii_host(url: str) -> str | None:
    """``url``'s host as it goes on the wire: a name in other scripts in its IDNA form.

    The same form is looked up, named in the ``Host`` header and sent over
    TLS, as httpx would send it for the URL itself.
    """
    import httpx  # optional dependency: installed with the recipe, and its IDNA is what goes on the wire

    try:
        host = httpx.URL(url).raw_host.decode("ascii")
    except (httpx.InvalidURL, UnicodeError):
        return None
    return host or None


def _proxy_for(url: str) -> str | None:
    """The proxy configured for ``url``, or None when it goes straight out.

    Read per URL, ``NO_PROXY`` included, as the configuration says; the client
    itself is given no proxy, and `_sent` routes each request.
    """
    parsed = urllib.parse.urlsplit(url)
    proxies = urllib.request.getproxies()
    proxy = proxies.get(parsed.scheme) or proxies.get("all")
    if not proxy or urllib.request.proxy_bypass(parsed.hostname or ""):
        return None
    return proxy


def _bracketed(host: str) -> str:
    """``host`` as it is written in a URL: an IPv6 address in brackets."""
    return f"[{host}]" if ":" in host else host


def _pinned(url: str, address: str) -> tuple[str, dict[str, str], dict[str, Any]]:
    """The request for ``url`` sent to ``address``: its URL, headers and httpx extensions.

    The connection goes to the address that was checked, while the server is
    still asked for ``url``'s host -- in the ``Host`` header, and over TLS as
    the name sent and the name its certificate must carry (``sni_hostname``).
    The connection is closed after the response: httpx pools connections by the
    address in the URL, and a second host at the same address would otherwise be
    sent over a connection whose certificate was checked for the first.
    """
    parsed = urllib.parse.urlsplit(url)
    hostname = _ascii_host(url) or ""
    port = f":{parsed.port}" if parsed.port else ""
    request_url = urllib.parse.urlunsplit(parsed._replace(netloc=_bracketed(address) + port))
    headers = {"Host": _bracketed(hostname) + port, "Connection": "close"}
    extensions: dict[str, Any] = {"sni_hostname": hostname} if parsed.scheme == "https" else {}
    return request_url, headers, extensions


class ProxyTunnelError(OSError):
    """A proxy that would not open a tunnel to the address it was asked for."""

    def __init__(self, proxy: str, reply: str) -> None:
        super().__init__(f"the proxy {proxy} would not open a tunnel: {reply or 'no answer'}")


class _TunnelResponse:
    """httpcore's response through a tunnel, read the way `_fetch_public` reads httpx's."""

    REDIRECTS = (301, 302, 303, 307, 308)

    def __init__(self, response: Any) -> None:
        self._response = response
        self.status_code: int = response.status
        self.headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in response.headers
        }
        self.is_redirect = self.status_code in self.REDIRECTS and "location" in self.headers

    async def aiter_bytes(self) -> AsyncIterator[bytes]:
        """The body, as it arrives."""
        async for chunk in self._response.aiter_stream():
            yield chunk


def _ssl_context() -> Any:
    """How a server's certificate is verified, on every route a download takes.

    httpx's own defaults, with the CAs the environment names (``SSL_CERT_FILE``,
    ``SSL_CERT_DIR``) honoured. The clients are built with ``trust_env=False``
    to keep httpx from choosing a proxy, which would drop those as well, so
    each is given this context instead.
    """
    import httpx  # optional dependency: installed with the recipe

    return httpx.create_ssl_context(trust_env=True)


def _proxy_authorization(proxy: str) -> str:
    """The ``Proxy-Authorization`` header line for a proxy URL that carries a user, else ``""``."""
    parsed = urllib.parse.urlsplit(proxy)
    if parsed.username is None:
        return ""
    user = urllib.parse.unquote(parsed.username)
    password = urllib.parse.unquote(parsed.password or "")
    token = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
    return f"Proxy-Authorization: Basic {token}\r\n"


async def _read_proxy_reply(stream: Any) -> bytes:
    """The proxy's answer to CONNECT, up to its blank line."""
    reply = b""
    while b"\r\n\r\n" not in reply:
        chunk = await stream.read(4096, timeout=DOWNLOAD_TIMEOUT_S)
        if not chunk or len(reply) > MAX_PROXY_REPLY_BYTES:
            break
        reply += chunk
    return reply


@contextlib.asynccontextmanager
async def _tunnelled(proxy: str, url: str, address: str) -> AsyncIterator[_TunnelResponse]:
    """GET ``url`` from ``address`` through a tunnel the HTTP proxy ``proxy`` opens.

    The proxy is asked to connect to the address that was checked, so it looks
    nothing up, and TLS inside the tunnel sends and verifies ``url``'s host
    name. httpx cannot do the second part: through an HTTP proxy it names the
    address in the URL to TLS, which no certificate carries.
    """
    import httpcore  # optional dependency: comes with httpx, installed with the recipe
    import httpx  # optional dependency: installed with the recipe

    via = urllib.parse.urlsplit(proxy)
    target = httpx.URL(url)
    port = target.port or 443
    hostname = _ascii_host(url) or ""
    timeouts = {"connect": DOWNLOAD_TIMEOUT_S, "read": DOWNLOAD_TIMEOUT_S}
    timeouts |= {"write": DOWNLOAD_TIMEOUT_S, "pool": DOWNLOAD_TIMEOUT_S}
    # Declared only when anyio is installed, which httpx requires: typed by its base.
    backend = cast("httpcore.AsyncNetworkBackend", httpcore.AnyIOBackend())
    stream = await backend.connect_tcp(
        via.hostname or "",
        via.port or (443 if via.scheme == "https" else 80),
        timeout=DOWNLOAD_TIMEOUT_S,
    )
    try:
        if via.scheme == "https":
            stream = await stream.start_tls(
                _ssl_context(), server_hostname=via.hostname, timeout=DOWNLOAD_TIMEOUT_S
            )
        where = f"{_bracketed(address)}:{port}"
        await stream.write(
            (
                f"CONNECT {where} HTTP/1.1\r\nHost: {where}\r\n{_proxy_authorization(proxy)}\r\n"
            ).encode("latin-1"),
            timeout=DOWNLOAD_TIMEOUT_S,
        )
        reply = await _read_proxy_reply(stream)
        status = reply.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        if not re.match(r"HTTP/1\.[01] 2\d\d", status):
            raise ProxyTunnelError(via.hostname or proxy, status)
        stream = await stream.start_tls(
            _ssl_context(), server_hostname=hostname, timeout=DOWNLOAD_TIMEOUT_S
        )
        origin = httpcore.Origin(b"https", address.encode("ascii"), port)
        connection = httpcore.AsyncHTTP11Connection(origin=origin, stream=stream)
        request = httpcore.Request(
            "GET",
            httpcore.URL(
                scheme=b"https", host=address.encode("ascii"), port=port, target=target.raw_path
            ),
            headers={**DOWNLOAD_HEADERS, **_pinned(url, address)[1]},
            extensions={"timeout": timeouts},
        )
        response = await connection.handle_async_request(request)
        try:
            yield _TunnelResponse(response)
        finally:
            await response.aclose()
            await connection.aclose()
    finally:
        await stream.aclose()


@contextlib.asynccontextmanager
async def _sent(client: Any, url: str, address: str) -> AsyncIterator[Any]:
    """The response to GET ``url``, sent to ``address`` straight out or through the proxy for it.

    Every route connects to the checked address and names the host: straight
    out by ``client``, which uses no proxy; through an HTTP proxy's tunnel for
    HTTPS (`_tunnelled`); and for plain HTTP, or through a SOCKS proxy, by a
    client given that proxy, which forwards the pinned request as it is.
    """
    request_url, headers, extensions = _pinned(url, address)
    proxy = _proxy_for(url)
    # Schemes compared as parsed, which lowercases them: "HTTPS://" is https.
    scheme = urllib.parse.urlsplit(url).scheme
    proxy_scheme = urllib.parse.urlsplit(proxy).scheme if proxy else ""
    if proxy is None:
        async with client.stream(
            "GET", request_url, headers=headers, extensions=extensions
        ) as resp:
            yield resp
    elif scheme == "https" and proxy_scheme in ("http", "https"):
        async with _tunnelled(proxy, url, address) as resp:
            yield resp
    else:
        import httpx  # optional dependency: installed with the recipe

        async with (
            httpx.AsyncClient(
                proxy=proxy,
                trust_env=False,
                verify=_ssl_context(),
                timeout=DOWNLOAD_TIMEOUT_S,
                headers=DOWNLOAD_HEADERS,
            ) as proxied,
            proxied.stream("GET", request_url, headers=headers, extensions=extensions) as resp,
        ):
            yield resp


async def _fetch_public(agent: AgentAPI, client: Any, url: str) -> tuple[int, str, bytes] | None:
    """GET ``url`` as (status, content type, body), or None if it may not be fetched.

    Redirects are followed here rather than by the client, so every hop is
    checked by :func:`_public_address` and sent to the address it checked,
    straight out or through the proxy configured for it (`_sent`). The body is
    read as a stream and abandoned past ``MAX_DOWNLOAD_BYTES``.
    """
    for _hop in range(MAX_REDIRECTS + 1):
        address = await asyncio.to_thread(_public_address, url)
        if address is None:
            await agent.log(f"Not fetching {url}: not a public web address")
            return None
        async with _sent(client, url, address) as resp:
            if resp.is_redirect:
                url = urllib.parse.urljoin(url, resp.headers.get("location", ""))
                continue
            body = bytearray()
            async for chunk in resp.aiter_bytes():
                body.extend(chunk)
                if len(body) > MAX_DOWNLOAD_BYTES:
                    await agent.log(f"Not fetching {url}: larger than {MAX_DOWNLOAD_BYTES} bytes")
                    return None
            return resp.status_code, resp.headers.get("content-type", ""), bytes(body)
    await agent.log(f"Not fetching {url}: more than {MAX_REDIRECTS} redirects")
    return None


async def _download_pdf(agent: AgentAPI, url: str) -> bytes | None:
    try:
        import httpx  # optional dependency: installed with the recipe
    except ImportError:
        await agent.log("httpx is not installed — cannot download PDF")
        return None

    # The client itself uses no proxy, whatever the environment names: `_sent`
    # routes each request, to the checked address, through the proxy for it.
    try:
        async with httpx.AsyncClient(
            follow_redirects=False,
            timeout=DOWNLOAD_TIMEOUT_S,
            headers=DOWNLOAD_HEADERS,
            trust_env=False,
            verify=_ssl_context(),
        ) as client:
            fetched = await _fetch_public(agent, client, url)
            if fetched is None:
                return None
            status, ct, body = fetched
            if status != 200:
                return None
            if "pdf" in ct or body[:4] == b"%PDF":
                return body
            # Hunt for embedded PDF link in HTML
            text = body.decode("utf-8", errors="replace")
            links = re.findall(r'https?://[^\s"\'<>]+\.pdf', text, re.IGNORECASE)
            if links:
                linked = await _fetch_public(agent, client, links[0])
                if linked and linked[0] == 200 and linked[2][:4] == b"%PDF":
                    return linked[2]
    except Exception as e:
        await agent.log(f"Download failed for {url}: {e}")
    return None


# ══════════════════════════════════════════════════════════════════════════════
# Extract text
# ══════════════════════════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════════════════════
# Extract text — PyMuPDF first (10-20x faster than pdfplumber)
# ══════════════════════════════════════════════════════════════════════════════

# Cap pages we extract. User manuals are often 100+ pages with multi-language
# sections we don't need. Anything beyond this would push us past handle_task's
# 60s timeout, especially on slower CPUs.
_MAX_PAGES_EXTRACTED = 80


def _extract_text(agent: AgentAPI, pdf_bytes: bytes) -> tuple[str, int]:

    # ── Strategy 1: PyMuPDF (fitz) — fast, used by the doc-to-pptx agent too ─
    try:
        import fitz  # pyright: ignore[reportMissingImports]  # optional: installed with the recipe (pymupdf)

        t0 = time.time()
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        total_pages = len(doc)
        max_pages = min(total_pages, _MAX_PAGES_EXTRACTED)
        parts = []
        for i in range(max_pages):
            try:
                t = doc[i].get_text()
                if t:
                    parts.append(t)
            except Exception:  # noqa: S112  # an unreadable page is left out of the text
                continue
        doc.close()
        elapsed = time.time() - t0
        logger.info("  PyMuPDF extracted %s/%s pages in %.1fs", max_pages, total_pages, elapsed)
        if parts:
            return "\n".join(parts), total_pages
    except ImportError:
        logger.info("  PyMuPDF (fitz) not available — falling back to pdfplumber")
    except Exception as e:
        logger.info("  PyMuPDF failed (%s) — falling back to pdfplumber", e)

    # ── Strategy 2: pdfplumber fallback (slow but accurate) ──
    try:
        import pdfplumber  # pyright: ignore[reportMissingImports]  # optional: installed with the recipe

        t0 = time.time()
        parts = []
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            total_pages = len(pdf.pages)
            max_pages = min(total_pages, _MAX_PAGES_EXTRACTED)
            for i in range(max_pages):
                # Time-bound: if pdfplumber is taking too long, bail early
                if time.time() - t0 > 45:
                    logger.info(
                        "  pdfplumber 45s budget exceeded at page %s/%s — stopping", i, max_pages
                    )
                    break
                try:
                    t = pdf.pages[i].extract_text()
                    if t:
                        parts.append(t)
                except Exception:  # noqa: S112  # an unreadable page is left out of the text
                    continue
        elapsed = time.time() - t0
        logger.info("  pdfplumber extracted %s pages in %.1fs", len(parts), elapsed)
        if parts:
            return "\n".join(parts), total_pages
    except ImportError:
        logger.info("  pdfplumber not available either")
    except Exception as e:
        logger.info("  pdfplumber failed: %s", e)

    return "", 0


# ══════════════════════════════════════════════════════════════════════════════
# Ask
# ══════════════════════════════════════════════════════════════════════════════


async def _ask(agent: AgentAPI, question: str) -> dict[str, Any]:
    manual_text = agent.state.get("manual_text")
    device = agent.state.get("manual_device")
    if not manual_text:
        return {
            "error": "No manual loaded yet.",
            "hint": "Tell me which device's manual to load first — "
            "e.g. 'load the Philips 2200 manual'.",
        }
    if not agent.llm:
        return {"error": "No LLM configured on this agent."}

    await agent.log(f"Answering: {question}")

    chunks = _chunk_text(manual_text, 600, 100)
    ranked = _rank_chunks(chunks, question)[:6]
    context = "\n\n---\n\n".join(ranked)

    prompt = (
        f"You are a helpful assistant. Answer the question below using ONLY the provided manual excerpt.\n\n"
        f"Device: {device}\n\n"
        f"Manual excerpt:\n{context[:6000]}\n\n"
        f"Question: {question}\n\n"
        f"Give a clear, step-by-step answer based on the manual. "
        f"If the manual doesn't contain the answer, say so."
    )

    # agent.llm is a LLMInterface wrapper around the underlying provider.
    # Both .complete() and .chat() return just a string — the wrapper handles
    # the (response, usage) tuple unpacking internally and tracks tokens/cost.
    try:
        if hasattr(agent.llm, "complete"):
            response = await agent.llm.complete(
                messages=[{"role": "user", "content": prompt}],
                system="You answer questions strictly based on provided manual content.",
            )
        elif hasattr(agent.llm, "chat"):
            response = await agent.llm.chat(
                prompt,
                system="You answer questions strictly based on provided manual content.",
            )
        else:
            return {
                "error": "LLM provider has no recognised interface (complete/chat).",
                "result": "LLM provider has no recognised interface (complete/chat).",
            }
    except Exception as e:
        await agent.log(f"_ask: LLM call raised: {e}")
        return {
            "error": f"LLM call failed: {e}",
            "result": f"Sorry — the LLM call failed: {e}",
        }

    # The LLMInterface returns "[LLM error: ...]" as the response string on
    # provider failure rather than raising. Treat that as an error too so the
    # caller sees a proper error field instead of a fake answer.
    if isinstance(response, str) and response.startswith("[") and response.endswith("]"):
        await agent.log(f"_ask: LLM returned sentinel: {response}")
        return {
            "error": response.strip("[]"),
            "result": response,
        }

    return {
        "device": device,
        "question": question,
        "answer": response,
        "result": response,  # so the chat panel renders the text directly
    }


# ══════════════════════════════════════════════════════════════════════════════
# Status
# ══════════════════════════════════════════════════════════════════════════════


def _status(agent: AgentAPI) -> dict[str, Any]:
    device = agent.state.get("manual_device")
    if not device:
        return {"status": "idle", "result": "No manual loaded."}
    warning = agent.state.get("manual_warning")
    return {
        "status": "loaded",
        "saved": not warning,
        "device": device,
        "url": agent.state.get("manual_url"),
        "pages": agent.state.get("manual_pages", 0),
        "chars": len(agent.state.get("manual_text") or ""),
        "result": (
            f"Loaded: {device} "
            f"({agent.state.get('manual_pages', 0)} pages, "
            f"{len(agent.state.get('manual_text') or ''):,} chars)"
            + (f"\n{warning}" if warning else "")
        ),
    }


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════


def _cache_key(device: str) -> str:
    """Match case and whitespace variations while preserving model suffixes."""
    return " ".join(device.lower().split())


def _keywords(text: str) -> list[str]:
    words = re.findall(r"[a-z]+", text.lower())
    return [w for w in words if w not in _STOPWORDS and len(w) > 2]


def _chunk_text(text: str, chunk_size: int = 600, overlap: int = 100) -> list[str]:
    words = text.split()
    chunks = []
    i = 0
    while i < len(words):
        chunks.append(" ".join(words[i : i + chunk_size]))
        i += chunk_size - overlap
    return chunks


def _rank_chunks(chunks: list[str], question: str) -> list[str]:
    kws = _keywords(question)
    scored = [(sum(c.lower().count(kw) for kw in kws), c) for c in chunks]
    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored]
