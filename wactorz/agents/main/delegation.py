# SPDX-License-Identifier: Apache-2.0
"""Handing a task to another agent and waiting for its answer.

Two routes, tried in order: an agent in this process gets the task through its
mailbox, and one on another machine gets it over MQTT. An agent that is neither
is not an error to raise — the caller is told nothing came back and decides what
that means.

The reply topic is subscribed before the caller publishes. Publishing first
loses the answer of any agent quick enough to reply before the subscription
exists: the broker drops it and the caller waits out its whole timeout on work
that in fact succeeded, which reads as a flaky node rather than a bug.

Delegations arrive in two shapes. A `<delegate>` block is unambiguous. An
`@mention` is what the model writes anyway, and only some count — one starting a
line or sentence is an instruction, while one buried mid-sentence is the model
telling the *user* about an agent, and dispatching that would run something
nobody asked for and rewrite the sentence explaining it.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import logging
import re
import uuid
from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING, Any, NamedTuple

from ... import shipped_uploads
from ...core.actor import ReplyError, ask_through
from ...core.addresses import MAIN_NODE, Address, parse
from ...core.blob_transfer import send_file, to_node_topic
from ...core.mqtt import (
    SERVER_SESSION_EXPIRY_SECONDS,
    client_id,
    install_id,
    mqtt_client,
    session_kwargs,
    user_properties,
)
from ...core.node_publications import admit
from ...core.topics import main_topic
from .blocks import ACTION_BLOCK

if TYPE_CHECKING:
    from .hosts import DelegationHost

logger: logging.Logger = logging.getLogger(__name__)


class _Delegation(NamedTuple):
    """One delegation found in a reply, and how it was written."""

    text: str
    agent_name: str
    payload: dict[str, Any]
    is_bare: bool


#: An `@mention` that begins a line or a sentence, and so is an instruction.
_BARE_MENTION = re.compile(r"(?:^|\n|[.!?:]\s+)(@([\w][\w\-]*)[ \t]+)")

#: Markdown code: a fenced block, closed by a line of its own or by the end of the
#: text, or a span within a paragraph, whose backticks are as many on both sides.
_CODE = re.compile(
    r"^[ \t>]*(?P<fence>`{3,}(?=[^`\n]*$)|~{3,})[^\n]*"
    r"(?:\n(?:.*\n)*?[ \t>]*(?P=fence)[`~]*[ \t]*\r?$|[\s\S]*\Z)"
    r"|(?<!`)(?P<ticks>`+)(?!`)(?:(?!\n[ \t]*\r?\n)[\s\S])+?(?<!`)(?P=ticks)(?!`)",
    re.MULTILINE,
)

_MENTION_IN_CODE = re.compile(r"(?<!\w)@(?=\w[\w\-]*\s)")


def _without_example(code: re.Match[str]) -> str:
    """A placeholder for a fenced block; a span as it is, with no mention left in it.

    A span may be part of a task, such as the file name it is about.
    """
    return "[code]" if code["fence"] else _MENTION_IN_CODE.sub("(at)", code[0])


def _without_blocks(written: str) -> str:
    """``written`` with its action blocks replaced, and no mention left in its Markdown code.

    A block's placeholder is on a line of its own, so that a mention before the
    block ends there, and what follows it does not become the start of a line.
    """
    return _CODE.sub(_without_example, ACTION_BLOCK.sub("\n[block]", written))


#: The only agents a social channel may delegate to.
#:
#: An allow-list rather than a deny-list: anything added to the system is out of
#: reach from Discord and Telegram until someone decides otherwise, which is the
#: safe direction for a default to fail in.
RESTRICTED_DELEGATION_ALLOW = frozenset({"weather-agent", "home-assistant-agent"})

#: What the model may ask the installer for. Not ``node_run``: a command for a
#: node's shell is the operator's to type, as ``/nodes run``, and the model asks
#: for a named operation (``node_op``) instead. What it reads is untrusted text,
#: so a command it writes could be anyone's.
MODEL_INSTALLER_ACTIONS = frozenset(
    {
        "check",
        "history",
        "install",
        "node_deploy",
        "node_install",
        "node_install_for_agent",
        "node_op",
        "resolve",
    }
)

#: How long to wait for a reply subscription before publishing regardless.
#:
#: Publishing anyway is deliberate: the task still gets done and its side
#: effects are usually what the caller wanted, so losing the answer beats losing
#: the work. The reason is logged, so a timeout that follows is explained.
SUBSCRIBE_TIMEOUT_S = 5.0

#: How long a node is given to answer a task the user addressed to it by name.
#:
#: Shorter than a delegation the model made, because someone is watching this
#: one arrive.
REMOTE_MENTION_TIMEOUT_S = 30.0

#: How long an agent in this process is given to answer the same.
LOCAL_MENTION_TIMEOUT_S = 60.0

#: How long the Home Assistant agent is given. Longer than the rest: it may be
#: waiting on the house to answer.
HOME_ASSISTANT_TIMEOUT_S = 120.0

#: How long a freshly spawned catalogue recipe is given to appear.
CATALOGUE_SETTLE_S = 0.5


def _readable(result: Any) -> str:
    """The part of a reply worth showing, whichever field it arrived in.

    Falls back to the whole thing rather than to silence: an agent that
    answered in an unexpected shape still answered.
    """
    if isinstance(result, dict):
        # The dashboard reads the same fields in the same order (`reply_text` in
        # web/chat.py), so an agent reads alike whichever way it was asked.
        for field in ("result", "response", "reply", "text", "message", "content"):
            value = result.get(field)
            if value:
                return str(value)
    return str(result)


def _restricted_payload(agent_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    """``payload`` as a restricted turn may send it: Home Assistant's agent is told to change
    nothing, over whatever the model wrote.
    """
    if agent_name.lower() == "home-assistant-agent":
        return {**payload, "restricted": True}
    return payload


class DelegationManager:
    """Sends tasks to other agents and turns their replies into text."""

    def __init__(self, host: DelegationHost) -> None:
        self.host = host

    @contextlib.asynccontextmanager
    async def _reply_topic(self, node: str) -> AsyncGenerator[tuple[str, asyncio.Future[Any]]]:
        """A reply topic that is already subscribed, and the future its answer lands in.

        The answer is the first message there signed by ``node``, the node the
        task goes to. Every node can read the task and publish on its reply
        topic, so one that is not signed by it is passed over and the wait goes
        on, rather than ending with whatever arrived first.

        **Subscribing before the caller publishes is the whole point.** Both
        call sites used to publish first and subscribe after, so an agent that
        answered quickly answered into nothing: the reply was published to a
        topic with no subscriber, dropped by the broker, and the caller waited
        out its full timeout for a task that had in fact succeeded. It reads as
        a flaky node, which is why it survived so long. The monitor's own copy
        of this logic was corrected years ago and the fix was never brought back
        here.

        Publishes anyway if the subscription does not come up in time. The task
        still gets done, and its side effects are usually what the caller wanted;
        losing the answer is worse than losing the work. The reason is logged, so
        a timeout that follows is explained rather than mysterious.
        """
        topic = main_topic("reply", self.host.actor_id, uuid.uuid4().hex[:8])
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self.host._result_futures[topic] = future
        subscribed = asyncio.Event()

        async def _listen() -> None:
            try:
                async with mqtt_client(
                    self.host._mqtt_broker,
                    self.host._mqtt_port,
                    identifier=client_id("srv", install_id(), "delegation"),
                    **session_kwargs(SERVER_SESSION_EXPIRY_SECONDS),
                ) as client:
                    await client.subscribe(topic, qos=1)
                    subscribed.set()
                    async for msg in client.messages:
                        raw = bytes(msg.payload or b"")
                        if not admit(node, topic, raw, user_properties(msg), "a task reply"):
                            continue
                        try:
                            if not future.done():
                                future.set_result(json.loads(raw.decode()))
                        except Exception as exc:
                            logger.debug(
                                "[%s] Undecodable reply on %r: %s", self.host.name, topic, exc
                            )
                        return
            except Exception as exc:
                if not future.done():
                    future.set_exception(exc)
            finally:
                # Whatever happened, stop the caller waiting on a listener that
                # is no longer going to subscribe.
                subscribed.set()

        task = asyncio.create_task(_listen())
        try:
            try:
                await asyncio.wait_for(subscribed.wait(), timeout=SUBSCRIBE_TIMEOUT_S)
            except TimeoutError:
                logger.warning(
                    "[%s] reply subscription for %s did not come up in %.0fs — sending anyway, "
                    "so a reply may be missed",
                    self.host.name,
                    topic,
                    SUBSCRIBE_TIMEOUT_S,
                )
            yield topic, future
        finally:
            task.cancel()
            self.host._result_futures.pop(topic, None)

    async def delegate_task(
        self, target_name: str, task: Any, timeout: float = 60.0
    ) -> dict[str, Any] | None:
        """Send text or a structured task through the same validated delegation routes."""
        if isinstance(task, dict):
            payload = dict(task)
            payload.setdefault("text", json.dumps(task))
            return await self._delegate(target_name, payload, payload, timeout)
        text = str(task)
        return await self._delegate(
            target_name, {"text": text}, {"text": text, "payload": text}, timeout
        )

    async def delegate_payload(
        self, target_name: str, payload: dict[str, Any], timeout: float = 60.0
    ) -> dict[str, Any] | None:
        """`delegate_task` for a structured task: ``payload`` reaches the agent as it is.

        The planner's route to an agent it did not find in its own process,
        which on a node it cannot reach itself.
        """
        return await self._delegate(target_name, payload, payload, timeout)

    async def _delegate(
        self,
        target_name: str,
        local: dict[str, Any],
        remote: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any] | None:
        """``local`` to the agent here, or ``remote`` to it on its node; None if neither has it."""
        if not self.host._registry:
            return None

        resolution = self.host.resolve_address(target_name)
        if resolution.ambiguous:
            logger.warning("[%s] delegate_task: %s", self.host.name, resolution.refusal())
            return {"error": resolution.refusal()}
        found = resolution.found
        refusal = self.host.task_refusal(found) if found is not None else None
        if refusal:
            logger.warning("[%s] delegate_task: %s", self.host.name, refusal)
            return {"error": refusal}
        target_name = found.name if found is not None else target_name
        if found is not None and found.node == MAIN_NODE:
            # ── Local path (fast, in-process) ────────────────────────────────
            try:
                return await ask_through(self.host, target_name, local, timeout=timeout)
            except ReplyError as exc:
                # The agent's own account of its failure is the answer here;
                # every caller reads the reply's fields and says what it finds.
                return exc.reply
            except (TimeoutError, RuntimeError, LookupError):
                # No answer is coming: a mailbox with no room is the same as an
                # agent that never replies, without the wait.
                return None

        # ── Remote path: the agent is on a known node ────────────────────────
        remote_node = found.node if found is not None else ""
        if not remote_node:
            logger.warning(
                "[%s] delegate_task: %r not found locally or remotely", self.host.name, target_name
            )
            return None
        refusal = self.host.nodes.refuses_tasks(remote_node) or self._uploads_refusal(
            remote, remote_node
        )
        if refusal:
            logger.warning(
                "[%s] delegate_task: %r not sent: %s", self.host.name, target_name, refusal
            )
            return {"error": refusal}
        remote, files = await self._with_uploads(remote)

        async with self._reply_topic(remote_node) as (reply_topic, future):
            await self.host._mqtt_publish(
                self.host.task_topic_for(Address(target_name, remote_node)),
                {**remote, "_reply_topic": reply_topic, "_remote_task": True},
            )
            await self._send_uploads(files, remote_node)
            try:
                return await asyncio.wait_for(asyncio.shield(future), timeout=timeout)
            except TimeoutError:
                logger.warning(
                    "[%s] delegate_task: %r on %r timed out after %ss",
                    self.host.name,
                    target_name,
                    remote_node,
                    timeout,
                )
                return None

    def _uploads_refusal(self, task: dict[str, Any], node: str) -> str | None:
        """Why ``task`` cannot go to ``node`` with the uploads it names, or None."""
        if not shipped_uploads.named_ids(task):
            return None
        return self.host.nodes.refuses_uploads(node)

    @staticmethod
    async def _with_uploads(
        task: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        """``task`` with the uploads it names listed for a node, and that list by id.

        The task as it was, and an empty list, when it names none held here.
        """
        named = shipped_uploads.named_ids(task)
        files = await asyncio.to_thread(shipped_uploads.describe, named) if named else {}
        if not files:
            return task, {}
        return {**task, shipped_uploads.TASK_KEY: files}, files

    async def _send_uploads(self, files: dict[str, dict[str, Any]], node: str) -> None:
        """Send ``node`` the bytes of each upload a task names, after the task.

        On the node's blob topic, as a migration sends an agent's blobs: the
        node holds the task until they arrive and match the hashes it names.
        """
        publish = functools.partial(self.host._mqtt_publish, qos=1)
        for file_id, entry in files.items():
            await send_file(
                shipped_uploads.path_of(file_id),
                to_node_topic(node, entry["sha256"]),
                publish,
            )

    async def delegate_to_installer(
        self, payload: dict[str, Any], timeout: float = 300.0
    ) -> dict[str, Any]:
        """Send a task to the installer agent and wait for the result.

        Main's own route to it, for every action it takes: a local ``install``
        or ``check``, and the node actions only main may ask for -- ``node_deploy``,
        ``node_install``, a named read-only ``node_op``, and ``node_run``, which
        main sends for a command the operator typed as ``/nodes run`` and never
        for one the model wrote (see `MODEL_INSTALLER_ACTIONS`). The timeout is
        generous because deploys involve SSH and pip installs.
        """
        if not self.host._registry:
            return {"error": "No registry available"}
        try:
            return await ask_through(self.host, "installer", payload, timeout=timeout)
        except LookupError:
            return {"error": "installer agent not found"}
        except ReplyError as exc:
            # A failed install is the installer's report, read by the caller.
            return exc.reply
        except TimeoutError:
            return {"error": f"Installer timed out after {timeout}s"}
        except RuntimeError as exc:
            return {"error": str(exc)}

    async def _run_delegation(self, agent_name: str, payload: Any) -> str:
        """Dispatch one already-resolved delegation and format the result string.
        Shared by @mention delegations and <delegate> blocks.
        """
        action = payload.get("action", "install") if isinstance(payload, dict) else "install"
        if agent_name == "installer" and action not in MODEL_INSTALLER_ACTIONS:
            logger.warning("[%s] Refused the model's %r for the installer", self.host.name, action)
            return (
                f"[installer: '{action}' is not something the assistant may ask for. A command "
                "for a node is typed by the operator: /nodes run <node> <command>]"
            )
        json_str = json.dumps(payload)
        logger.info(
            "[%s] Executing LLM delegation → @%s %s", self.host.name, agent_name, json_str[:80]
        )
        try:
            if agent_name == "installer" and isinstance(payload, dict):
                # The installer reads its action from the payload itself, so
                # it is sent as one rather than as task text.
                result = await self.delegate_to_installer(payload, timeout=300.0)
            else:
                result = await self.delegate_task(agent_name, payload, timeout=300.0)
        except Exception as e:
            return f"[{agent_name} error: {e}]"
        # Formatting the reply is outside the guard on purpose: only the
        # delegation can fail, and reporting a formatting bug as an agent error
        # would send the reader looking at the wrong machine.
        if not result:
            return f"[{agent_name} did not respond]"
        if not isinstance(result, dict):
            return f"✅ {agent_name}: {result}"
        error = result.get("error")
        if error:
            return f"❌ {agent_name} failed: {error}"
        for key in ("pptx_path", "image_path", "result", "message", "output", "text"):
            if result.get(key):
                return f"✅ {agent_name} completed: {key}={result[key]}"
        return f"✅ {agent_name} completed: {result}"

    async def _process_delegate_commands(
        self, response: str, restricted: bool = False
    ) -> tuple[str, list[str]]:
        """Scan the LLM response for structured delegation blocks and execute them:

            <delegate>{"agent": "manual-agent", "task": "search for the Philips 2200 manual"}</delegate>
            <delegate>{"agent": "weather-agent", "payload": {"city": "Athens"}}</delegate>

        This is the orchestrator-side counterpart of <spawn>/<delete> and the
        PREFERRED way for the LLM to delegate: unlike a free-text @mention it is
        unambiguous, never truncated, and carries a structured payload.

        Accepted block fields:
          - "agent"  (required) — target agent name
          - "task"   — free-text task; wrapped as {"text": task}
          - "payload"— explicit dict payload (takes precedence over "task")

        Returns (cleaned_response, [result_strings]). The <delegate> block is
        replaced in-place with its result so the user sees the outcome.
        """
        pattern = r"<delegate>(.*?)</delegate>"
        results: list[str] = []

        matches = list(re.finditer(pattern, response, re.DOTALL))
        for m in matches:
            block = m.group(1).strip()
            try:
                cfg = json.loads(block)
            except json.JSONDecodeError:
                logger.exception(
                    "[%s] Invalid <delegate> JSON\nRaw block: %s", self.host.name, block[:200]
                )
                response = response.replace(m.group(0), "[delegate: malformed block]")
                continue

            agent_name = (cfg.get("agent") or cfg.get("name") or "").strip()
            if not agent_name:
                logger.warning(
                    "[%s] <delegate> block missing 'agent': %s", self.host.name, block[:200]
                )
                response = response.replace(m.group(0), "[delegate: no agent named]")
                continue
            if agent_name == self.host.name:
                response = response.replace(m.group(0), "")
                continue
            if self.host._is_interface_source(agent_name):
                marker = f"[interface loop prevented: {self.host._current_interface_source()}]"
                logger.warning(
                    "[%s] Refusing to delegate an interface request back to %s",
                    self.host.name,
                    self.host._current_interface_source(),
                )
                results.append(marker)
                response = response.replace(m.group(0), marker)
                continue

            if isinstance(cfg.get("payload"), dict):
                payload = cfg["payload"]
            else:
                payload = {"text": str(cfg.get("task", "")).strip()}

            if restricted:
                # Resolve-only (no spawn), allow-listed targets only.
                if agent_name.lower() not in RESTRICTED_DELEGATION_ALLOW:
                    result_str = f"[{agent_name} isn't available from this channel]"
                    results.append(result_str)
                    response = response.replace(m.group(0), result_str)
                    continue
                payload = _restricted_payload(agent_name, payload)
                target = (
                    self.host._registry.find_by_name(agent_name) if self.host._registry else None
                )
            else:
                target, _spawnable = await self.host._resolve_or_spawn(agent_name)
            if not target:
                result_str = f"[Could not reach {agent_name}]"
            else:
                # Use the resolved actor's real name so delegation lands even
                # when the LLM used a fuzzy alias ('smart energy agent').
                result_str = await self._run_delegation(target.name, payload)

            results.append(result_str)
            response = response.replace(m.group(0), result_str)

        return response, results

    def _json_mentions(self, response: str) -> tuple[list[_Delegation], list[tuple[int, int]]]:
        """`@agent {json}` anywhere in the text, and the spans they consume.

        The payload is found by counting braces rather than by a pattern, so a
        nested object survives. A brace inside a string value does not: the scan
        does not know which are quoted, stops early, and the block is skipped —
        a limitation rather than a decision.
        """
        found: list[_Delegation] = []
        spans: list[tuple[int, int]] = []
        for m in re.finditer(r"@([\w][\w\-]*)\s+(\{)", response):
            agent_name = m.group(1)
            if agent_name == self.host.name:
                continue
            start = m.start(2)
            depth, end = 0, start
            for i, ch in enumerate(response[start:], start):
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        end = i + 1
                        break
            if depth != 0:
                continue
            try:
                payload = json.loads(response[start:end])
            except json.JSONDecodeError:
                continue
            found.append(_Delegation(response[m.start() : end], agent_name, payload, False))
            spans.append((m.start(), end))
        return found, spans

    def _bare_mentions(self, response: str, taken: list[tuple[int, int]]) -> list[_Delegation]:
        """`@agent do the thing` at a line or sentence boundary.

        The boundary is the whole rule. An `@name` buried mid-sentence is the
        model telling the user about an agent rather than calling one, and
        dispatching it would run something nobody asked for and rewrite the
        sentence that explains it.
        """
        found: list[_Delegation] = []
        for m in _BARE_MENTION.finditer(response):
            agent_name = m.group(2)
            if agent_name == self.host.name:
                continue
            at_start, payload_start = m.start(1), m.end(1)
            if any(s <= at_start < e for s, e in taken):
                continue  # already read as the JSON form
            if payload_start < len(response) and response[payload_start] == "{":
                continue  # the JSON form owns this one
            tail = response[payload_start:]
            stop = re.search(r"[.!?\n]", tail)
            cut = stop.start() if stop else len(tail)
            task = tail[:cut].strip()
            if not task:
                continue
            found.append(
                _Delegation(
                    response[at_start : payload_start + cut], agent_name, {"text": task}, True
                )
            )
        return found

    async def _execute_llm_delegations(self, response: str, *, written: str | None = None) -> str:
        """Run the `@mention` delegations in `response`, replacing each with its result.

        ``written`` is the reply as main's model wrote it, and the only place
        mentions are looked for. By now ``response`` also holds what agents
        answered, and a line in an answer that reads like a mention is
        something a web page or a mail said, not main asking for anything.
        """
        own_text = _without_blocks(response if written is None else written)
        json_form, spans = self._json_mentions(own_text)
        delegations = json_form + self._bare_mentions(own_text, spans)

        replacements: list[tuple[str, str]] = []
        for full_match, agent_name, payload, is_bare in delegations:
            if self.host._is_interface_source(agent_name):
                source = self.host._current_interface_source()
                logger.warning(
                    "[%s] Refusing to delegate an interface request back to %s",
                    self.host.name,
                    source,
                )
                replacements.append((full_match, f"[interface loop prevented: {source}]"))
                continue
            target, spawnable = await self.host._resolve_or_spawn(agent_name)
            if target:
                replacements.append((full_match, await self._run_delegation(target.name, payload)))
                continue
            if is_bare and not spawnable:
                # Prose, almost certainly: an unknown name written without
                # braces is far more likely to be a turn of phrase than intent,
                # and rewriting the line would cost the reader a sentence.
                logger.debug(
                    "[%s] Ignoring bare mention of unknown agent %r", self.host.name, agent_name
                )
                continue
            replacements.append((full_match, f"[Could not reach {agent_name}]"))

        for original, replacement in replacements:
            response = response.replace(original, replacement)
        return response

    async def _spawn_from_catalogue(self, target_name: str) -> tuple[Any, str | None]:
        """Bring a catalogue recipe up so it can be asked, if there is one.

        Returns the agent and no error, or nothing and why. A name with no
        recipe is neither: there was nothing to try.
        """
        registry = self.host._registry
        manifest = self.host._agent_manifests.get(target_name, {})
        catalog = manifest.get("catalog")
        if not (manifest.get("spawnable") and catalog) or not registry:
            return None, None

        catalogue = registry.find_by_name(catalog)
        if not (catalogue and hasattr(catalogue, "_action_spawn")):
            return None, None

        logger.info(
            "[%s] %r not running — auto-spawning via %s...",
            self.host.name,
            target_name,
            catalog,
        )
        try:
            result = await catalogue._action_spawn(target_name, {})  # pyright: ignore[reportAttributeAccessIssue]
        except Exception as exc:
            return None, str(exc)
        if not (result and result.get("ok")):
            return None, (result.get("message", "unknown error") if result else "no response")

        await asyncio.sleep(CATALOGUE_SETTLE_S)
        logger.info("[%s] %r spawned, routing task...", self.host.name, target_name)
        return registry.find_by_name(target_name), None

    async def _ask_here(self, target_name: str, message: str) -> str:
        """Ask an agent running in this process, and format what it said."""
        result = await self.delegate_task(target_name, message, timeout=LOCAL_MENTION_TIMEOUT_S)
        if not result:
            return f"{target_name} did not respond."
        return f"**{target_name}**: {_readable(result)}"

    async def _ask_node(self, target_name: str, node: str, message: str) -> str:
        """Ask an agent on another machine, over the broker."""
        refusal = self.host.nodes.refuses_tasks(node)
        if refusal:
            return f"{target_name} was not asked: {refusal}."
        async with self._reply_topic(node) as (reply_topic, future):
            await self.host._mqtt_publish(
                self.host.task_topic_for(Address(target_name, node)),
                {
                    "text": message,
                    "_reply_topic": reply_topic,
                    "_remote_task": True,
                    "payload": message,
                },
            )
            try:
                result = await asyncio.wait_for(
                    asyncio.shield(future), timeout=REMOTE_MENTION_TIMEOUT_S
                )
            except TimeoutError:
                return (
                    f"{target_name} on {node} did not respond within "
                    f"{REMOTE_MENTION_TIMEOUT_S:.0f}s."
                )
            return f"**{target_name}** (on {node}): {_readable(result)}"

    async def ask_home_assistant(self, text: str, *, restricted: bool = False) -> str:
        """Put a question to the Home Assistant agent, and say what came back.

        Three callers ask it the same way — the plain turn, the streaming one,
        and the social one — so the three answers it can give are written once.
        A missing agent and a silent one read differently on purpose: one is
        something to go and fix, the other is worth retrying.

        ``restricted`` is for a channel that may look but not change: the agent
        classifies the text again itself, so it has to be told.
        """
        result = await self.delegate_task(
            "home-assistant-agent",
            {"text": text, "restricted": True} if restricted else text,
            timeout=HOME_ASSISTANT_TIMEOUT_S,
        )
        if result and isinstance(result, dict) and result.get("result"):
            return str(result["result"])
        if not result:
            return "I could not reach the Home Assistant agent right now. Please retry."
        return "The Home Assistant agent did not return a result. Please retry."

    async def route_mention(self, text: str) -> str:
        """Hand a task the user addressed to a named agent, and report the reply.

        Tried in order of how cheaply the agent can be reached: running in this
        process, spawnable from the catalogue, or running on another machine.
        The reply names the node when one answered, because the same agent name
        can exist in more than one place.

        Distinct from the mentions a model writes into its own reply, which are
        guessed at rather than typed — see `_execute_llm_delegations`.
        """
        parts = text.split(None, 1)
        target_name = parts[0].lstrip("@").rstrip(":,")
        # Nothing after the name means there is no task to separate out, so the
        # agent is given what was typed rather than an empty string.
        message = parts[1].strip() if len(parts) > 1 else text

        resolution = self.host.resolve_address(target_name)
        if resolution.ambiguous:
            return resolution.refusal(mention=True)
        found = resolution.found
        if found is not None and found.node != MAIN_NODE:
            return self.host.task_refusal(found) or await self._ask_node(
                found.name, found.node, message
            )
        if found is not None:
            return await self._ask_here(found.name, message)

        # A recipe is spawned here, so only for a name that asks for no other node.
        address = parse(target_name)
        if address.node in ("", MAIN_NODE):
            target, refusal = await self._spawn_from_catalogue(address.name)
            if refusal is not None:
                return f"Could not spawn '{address.name}': {refusal}"
            if target:
                return await self._ask_here(address.name, message)

        # Naming the agents that do exist turns "not found" into something the
        # reader can act on: the usual cause is a name typed from memory.
        known = [a for info in self.host._known_nodes.values() for a in info.get("agents", [])]
        if known:
            return f"Agent '{target_name}' not found. Remote agents: {', '.join(known)}"
        return f"Agent '{target_name}' not found."
