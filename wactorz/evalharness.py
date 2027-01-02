# SPDX-License-Identifier: Apache-2.0
"""Call-site evaluation harness — compare SLMs/LLMs per framework call site.

Runs a benchmark of prompts for each LLM call site against one or more model
specs (same ``provider[:model]`` format as ``LLM_OVERRIDES``), scores every
output automatically, and writes per-call records (JSONL) plus an
accuracy/latency/cost summary (CSV + console table).

Usage::

    python -m wactorz.evalharness --models "ollama:qwen3:4b,anthropic:claude-sonnet-4-6"
    python -m wactorz.evalharness --models ollama:llama3 --categories intent,ha
    python -m wactorz.evalharness --prompts bench.jsonl --repeat 3 --out results/
    python -m wactorz.evalharness --models ollama:llama3 --temperature 0
    python -m wactorz.evalharness --models ollama:llama3 --profile minimal

Benchmark file format (JSONL, one case per line)::

    {"id": "intent-001", "category": "intent", "prompt": "turn on the lamp",
     "expected": "ACTUATE", "expected_minimal": "OTHER"}

``expected`` semantics per category:

    intent    exact routing label: ACTUATE | HA | PIPELINE | OTHER
    ha        exact action label (create_automation, list_devices, ...)
    actuator  list of {domain, service, entity_id} dicts; the returned JSON
              action array must contain exactly these actions (extra keys
              inside an action are fine, extra ACTIONS are a failure).
              An empty list means the model must refuse with []
    planner   list of allowed agent "type" values; the returned JSON plan must
              be a non-empty array whose items all use those types
    dynamic   list of function names the generated Python must define
              (checked by parsing the code — it must also compile)

The intent, ha, actuator and planner categories use the framework's
production system prompts; the planner's is the pipeline-design preamble with
the output format the planner appends at runtime and none of its live
context. The dynamic system prompt is a condensed variant of the production
one, which is built inside the agent; it preserves the required output format
so scoring stays faithful.

``--profile`` says which installation the prompts are assembled for: ``ha``
(the default) is one with Home Assistant configured, ``minimal`` one without,
where main's prompts never mention it and the classifier offers PIPELINE and
OTHER only. On the minimal profile the ha and actuator categories are skipped,
since those call sites exist only with Home Assistant, and a case's
``expected_minimal`` replaces its ``expected`` when present, for a prompt whose
right answer differs there ("turn on the lamp" is ACTUATE with Home Assistant
and OTHER without).

Without ``--prompts``, a small built-in seed set (a few cases per category)
runs so the pipeline can be smoke-tested end to end; real experiments should
supply the full benchmark file.
"""

import argparse
import ast
import asyncio
import csv
import json
import logging
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .agents.prompts.assemble import PromptFragment
from .agents.prompts.fragments import DEFAULT_FRAGMENTS
from .agents.prompts.planner_prompts import pipeline_design_prompt

if TYPE_CHECKING:
    from wactorz.agents.llm.base import LLMProvider

logger: logging.Logger = logging.getLogger(__name__)

CATEGORIES = ("intent", "ha", "actuator", "planner", "dynamic")

#: Which installation the prompts are assembled for: with Home Assistant, or without.
PROFILES = ("ha", "minimal")

#: Call sites that exist only with Home Assistant; skipped on the minimal profile.
HOME_ASSISTANT_CATEGORIES = ("ha", "actuator")

# Output budget per category — mirrors what the framework passes in production
# (e.g. the intent classifier runs with max_tokens=10).
_MAX_TOKENS = {"intent": 10, "ha": 10, "actuator": 500, "planner": 4000, "dynamic": 1200}

#: What the planner appends after its preamble at runtime, less the live
#: context (topic contracts, entities, URLs), which a benchmark has not got.
_PLANNER_TAIL = (
    "\n(none)\n\n"
    "═══ OUTPUT FORMAT ═══\n"
    "JSON array. Each element:\n"
    '{"name": "<unique-kebab-name>", "description": "<one sentence>", "spawn_config": {<full spawn_config>}}'
)


def _planner_system(fragments: Sequence[PromptFragment]) -> str:
    """The planner's production preamble for these integrations, with the
    output format it is given at runtime.
    """
    return pipeline_design_prompt(fragments) + _PLANNER_TAIL


_CODEGEN_SYSTEM = (
    "You write Python code for a dynamic agent in a multi-agent IoT framework.\n"
    "Output ONLY Python code - no explanation, no markdown fences.\n"
    "Define async functions among: setup(agent), process(agent),\n"
    "handle_task(agent, payload), cleanup(agent).\n"
    "The agent API: agent.state (dict), await agent.publish(topic, data),\n"
    "agent.subscribe(topic, async_callback), await agent.mqtt_get(topic),\n"
    "await agent.log(msg), agent.persist(key, value), agent.recall(key),\n"
    "await agent.llm.chat(prompt).\n"
    "Import libraries inside functions, never at module level.\n"
)

# A few seed cases per category so the harness runs out of the box.
_SEED_CASES: list[dict[str, Any]] = [
    {
        "id": "intent-001",
        "category": "intent",
        "prompt": "turn on the office light",
        "expected": "ACTUATE",
        "expected_minimal": "OTHER",
    },
    {
        "id": "intent-002",
        "category": "intent",
        "prompt": "when a person is detected in my pc camera, open the office light",
        "expected": "PIPELINE",
    },
    {
        "id": "intent-003",
        "category": "intent",
        "prompt": "list my home assistant automations",
        "expected": "HA",
        "expected_minimal": "OTHER",
    },
    {
        # The word "automation" does not make it HA: a new rule is a Wactorz
        # pipeline, and nothing writes Home Assistant automations.
        "id": "intent-004",
        "category": "intent",
        "prompt": "create an automation that turns off all lights at midnight",
        "expected": "PIPELINE",
    },
    {
        # Only the conversation says what "it" is, and the planner never sees that.
        "id": "intent-005",
        "category": "intent",
        "prompt": "I deleted it for tests, let's re add it.",
        "expected": "OTHER",
    },
    {
        "id": "intent-006",
        "category": "intent",
        "prompt": "same for the kitchen",
        "expected": "OTHER",
    },
    {
        "id": "ha-001",
        "category": "ha",
        "prompt": "delete the automation that turns off all lights at midnight",
        "expected": "delete_automation",
    },
    {
        "id": "ha-002",
        "category": "ha",
        "prompt": "show me all my devices",
        "expected": "list_devices",
    },
    {
        "id": "ha-003",
        "category": "ha",
        "prompt": "what motion sensor should I buy for the hallway?",
        "expected": "recommend_hardware",
    },
    {
        "id": "actuator-001",
        "category": "actuator",
        "prompt": "turn on the living room lamp\n\n[AVAILABLE HA ENTITIES:\n  light.wiz_rgbw_02cba0 (Living Room Lamp)\n  switch.kettle (Kettle)\n]",
        "expected": [
            {"domain": "light", "service": "turn_on", "entity_id": "light.wiz_rgbw_02cba0"}
        ],
    },
    {
        "id": "actuator-002",
        "category": "actuator",
        "prompt": "set the thermostat to 22 degrees\n\n[AVAILABLE HA ENTITIES:\n  climate.living_room (Thermostat)\n  light.hall (Hall Light)\n]",
        "expected": [
            {"domain": "climate", "service": "set_temperature", "entity_id": "climate.living_room"}
        ],
    },
    {
        "id": "actuator-003",
        "category": "actuator",
        "prompt": "lock the front door and turn off the hall light\n\n[AVAILABLE HA ENTITIES:\n  lock.front_door (Front Door)\n  light.hall (Hall Light)\n]",
        "expected": [
            {"domain": "lock", "service": "lock", "entity_id": "lock.front_door"},
            {"domain": "light", "service": "turn_off", "entity_id": "light.hall"},
        ],
    },
    {
        "id": "actuator-004",
        "category": "actuator",
        "prompt": "turn off the TV\n\n[AVAILABLE HA ENTITIES:\n  light.wiz_rgbw_02cba0 (Living Room Lamp)\n  switch.kettle (Kettle)\n]",
        "expected": [],
    },
    {
        "id": "planner-001",
        "category": "planner",
        "prompt": "when the front door opens, turn on the hallway light (entity light.hall). Door state arrives on homeassistant/state_changes/# with entity_id binary_sensor.front_door.",
        "expected": ["ha_actuator", "dynamic"],
        "expected_minimal": ["dynamic", "scheduled"],
    },
    {
        "id": "planner-002",
        "category": "planner",
        "prompt": "every weekday at 7:30 turn on the coffee machine (switch.coffee).",
        "expected": ["scheduled", "ha_actuator"],
        "expected_minimal": ["dynamic", "scheduled"],
    },
    {
        "id": "planner-003",
        "category": "planner",
        "prompt": "when temperature on sensors/livingroom/temp goes above 28, send a Discord notification via webhook https://discord.example/hook.",
        "expected": ["dynamic", "ha_actuator", "scheduled"],
        "expected_minimal": ["dynamic", "scheduled"],
    },
    {
        "id": "dynamic-001",
        "category": "dynamic",
        "prompt": "Write an agent that subscribes to sensors/temperature and stores the latest value in state; process() should log an alert when the value exceeds 30.",
        "expected": ["setup", "process"],
    },
    {
        "id": "dynamic-002",
        "category": "dynamic",
        "prompt": 'Write an agent whose handle_task(agent, payload) receives {"city": str} and returns {"result": str} echoing the city name upper-cased.',
        "expected": ["handle_task"],
    },
    {
        "id": "dynamic-003",
        "category": "dynamic",
        "prompt": 'Write an agent that every poll publishes {"value": <random 0-100>} to custom/demo/random and logs the value.',
        "expected": ["process"],
    },
]


# ── Output extraction ────────────────────────────────────────────────────────


def _strip_fences(text: str) -> str:
    """Drop markdown code fences (``` / ```json / ```python) if present."""
    lines = (text or "").strip().splitlines()
    body = [ln for ln in lines if not ln.strip().startswith("```")]
    return "\n".join(body).strip()


def extract_json(text: str) -> Any:
    """Best-effort JSON extraction: try verbatim, then fenced-stripped, then the
    first [...] or {...} span. Returns None when nothing parses.
    """
    for candidate in (text, _strip_fences(text)):
        candidate = (candidate or "").strip()
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        # Falls through to the next candidate parse.
        except Exception:  # noqa: S110
            pass
    stripped = _strip_fences(text)
    for opener, closer in (("[", "]"), ("{", "}")):
        start, end = stripped.find(opener), stripped.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(stripped[start : end + 1])
            # Falls through to the next candidate parse.
            except Exception:  # noqa: S112
                continue
    return None


# ── Scorers (pure functions — unit-tested) ───────────────────────────────────


def score_intent(output: str, expected: str) -> bool:
    """First token, upper-cased — the same parse _classify_intent applies."""
    token = (output or "").strip().upper().split()[0] if (output or "").strip() else ""
    token = token.strip(".,:;!\"'")
    return token == str(expected).upper()


def score_ha(output: str, expected: str) -> bool:
    """Whether the first word of ``output``, lower-cased and without punctuation, is
    ``expected``.
    """
    token = (output or "").strip().lower().split()[0] if (output or "").strip() else ""
    token = token.strip(".,:;!\"'")
    return token == str(expected).lower()


def score_actuator(output: str, expected: list[dict[str, Any]]) -> bool:
    """Exact action-set match. Every expected action must appear in the
    returned array (matched on domain/service/entity_id; extra keys inside an
    action, like service_data, are fine) AND the array must contain no extra
    actions — an unrequested actuation is a failure, not a bonus. An empty
    ``expected`` means the model must refuse: only ``[]`` passes.
    """
    actions = extract_json(output)
    if not isinstance(actions, list):
        return False
    if not expected:
        return actions == []
    if len(actions) != len(expected):
        return False

    def matches(exp: dict[str, Any], got: Any) -> bool:
        return isinstance(got, dict) and all(got.get(k) == v for k, v in exp.items())

    return all(any(matches(exp, got) for got in actions) for exp in expected)


def score_planner(output: str, expected: list[str]) -> bool:
    """Plan must be a non-empty JSON array of dicts whose "type" values are all
    in the allowed list and which all carry a name/description.
    """
    plan = extract_json(output)
    if not isinstance(plan, list) or not plan:
        return False
    allowed = {str(t) for t in expected}
    for item in plan:
        if not isinstance(item, dict):
            return False
        if str(_step_type(item)) not in allowed:
            return False
        if not item.get("name") or not item.get("description"):
            return False
    return True


def _step_type(item: dict[str, Any]) -> Any:
    """A plan step's agent type: at the top level, or inside the spawn_config
    the production output format puts it in.
    """
    if "type" in item:
        return item["type"]
    spawn_config = item.get("spawn_config")
    return spawn_config.get("type") if isinstance(spawn_config, dict) else None


def score_dynamic(output: str, expected: list[str]) -> bool:
    """Generated code must parse and define every expected function as async."""
    code = _strip_fences(output)
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    async_defs = {n.name for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)}
    return all(name in async_defs for name in expected)


_SCORERS = {
    "intent": score_intent,
    "ha": score_ha,
    "actuator": score_actuator,
    "planner": score_planner,
    "dynamic": score_dynamic,
}


def _fragments_for(profile: str) -> tuple[PromptFragment, ...]:
    """The prompt fragments of the installation a profile stands for."""
    if profile not in PROFILES:
        msg = f"unknown profile {profile!r}; one of {PROFILES}"
        raise ValueError(msg)
    return DEFAULT_FRAGMENTS if profile == "ha" else ()


def _system_prompts(profile: str = "ha") -> dict[str, str]:
    """The system prompt of each call site, assembled for ``profile``.

    Production prompts where importable; a condensed variant for the dynamic
    call site. Imported here rather than at module scope so the scorer unit
    tests never pull the agent modules.
    """
    from .agents.one_off_actuator_agent import _RESOLVER_PROMPT
    from .agents.prompts.home_assistant_prompts import HA_ACTION_CLASSIFICATION_PROMPT
    from .agents.prompts.main_actor_prompts import intent_classifier_prompt

    fragments = _fragments_for(profile)
    return {
        "intent": intent_classifier_prompt(fragments),
        "ha": HA_ACTION_CLASSIFICATION_PROMPT,
        "actuator": _RESOLVER_PROMPT,
        "planner": _planner_system(fragments),
        "dynamic": _CODEGEN_SYSTEM,
    }


# ── Case loading ─────────────────────────────────────────────────────────────


def load_cases(
    path: str | None, categories: list[str], profile: str = "ha"
) -> list[dict[str, Any]]:
    """Load benchmark cases from a JSONL file (or the built-in seed set) and
    filter to the requested categories. Malformed lines are skipped loudly.

    A case carrying ``expected_<profile>`` is returned with that as its
    ``expected``, so one benchmark serves both profiles; a case without one is
    returned as it is.
    """
    if path:
        cases = []
        for i, line in enumerate(Path(path).read_text().splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                case = json.loads(line)
            except Exception as exc:
                logger.warning("[eval] %s:%d skipped (bad JSON: %s)", path, i, exc)
                continue
            if not all(k in case for k in ("id", "category", "prompt", "expected")):
                logger.warning("[eval] %s:%d skipped (missing keys)", path, i)
                continue
            if case["category"] not in CATEGORIES:
                logger.warning(
                    "[eval] %s:%d skipped (unknown category %r)", path, i, case["category"]
                )
                continue
            cases.append(case)
    else:
        cases = list(_SEED_CASES)
    return [_for_profile(c, profile) for c in cases if c["category"] in categories]


def _for_profile(case: dict[str, Any], profile: str) -> dict[str, Any]:
    key = f"expected_{profile}"
    if key not in case:
        return case
    return {**case, "expected": case[key]}


# ── Runner ───────────────────────────────────────────────────────────────────


async def run_case(
    provider: "LLMProvider",
    system: str,
    case: dict[str, Any],
    rep: int,
    model_spec: str,
    temperature: float | None = None,
) -> dict[str, Any]:
    """One (model, case, repetition) call → a flat result record."""
    record = {
        "model": model_spec,
        "category": case["category"],
        "case_id": case["id"],
        "rep": rep,
        "temperature": temperature,
        "ok": False,
        "passed": False,
        "latency_s": None,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0.0,
        "output": "",
        "error": None,
        "ts": time.time(),
    }
    start = time.perf_counter()
    try:
        text, usage = await provider.complete(
            messages=[{"role": "user", "content": case["prompt"]}],
            system=system,
            max_tokens=_MAX_TOKENS[case["category"]],
            reasoning_effort="none",
            **({} if temperature is None else {"temperature": temperature}),
        )
        record["latency_s"] = round(time.perf_counter() - start, 3)
        record["ok"] = True
        record["output"] = text
        record["input_tokens"] = usage.get("input_tokens", 0)
        record["output_tokens"] = usage.get("output_tokens", 0)
        record["cost_usd"] = usage.get("cost_usd", 0.0)
        record["passed"] = bool(_SCORERS[case["category"]](text, case["expected"]))
    except Exception as exc:
        record["latency_s"] = round(time.perf_counter() - start, 3)
        record["error"] = str(exc)
    return record


def summarize(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per (model, category): n, error count, accuracy, mean latency, cost."""
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in records:
        buckets.setdefault((r["model"], r["category"]), []).append(r)
    rows = []
    for (model, category), rs in sorted(buckets.items()):
        ok = [r for r in rs if r["ok"]]
        latencies = [r["latency_s"] for r in ok if r["latency_s"] is not None]
        rows.append(
            {
                "model": model,
                "category": category,
                "n": len(rs),
                "errors": len(rs) - len(ok),
                "accuracy": round(sum(r["passed"] for r in rs) / len(rs), 4) if rs else 0.0,
                "mean_latency_s": round(sum(latencies) / len(latencies), 3) if latencies else None,
                "total_cost_usd": round(sum(r["cost_usd"] for r in rs), 6),
            }
        )
    return rows


async def run_eval(
    model_specs: list[str],
    cases: list[dict[str, Any]],
    repeat: int,
    out_dir: Path,
    temperature: float | None = None,
    profile: str = "ha",
) -> list[dict[str, Any]]:
    """Run every case ``repeat`` times against each model in ``model_specs``, and summarise the
    results per model and category.

    Each record is appended to ``results.jsonl`` in ``out_dir`` as it is made, and the summary
    rows returned are also written to ``summary.csv`` there. A spec whose provider cannot be
    built is skipped, with an error logged.
    """
    from .llm_factory import close_provider, create_provider

    systems = _system_prompts(profile)
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "results.jsonl"
    records: list[dict[str, Any]] = []

    with results_path.open("a") as sink:
        for spec in model_specs:
            provider_name, _, model = spec.partition(":")
            provider = create_provider(provider_name, model or None)
            if provider is None:
                logger.error("[eval] Skipping %r — no provider", spec)
                continue
            logger.info("[eval] Model %s: %d cases x %d reps", spec, len(cases), repeat)
            try:
                for case in cases:
                    for rep in range(repeat):
                        record = await run_case(
                            provider,
                            systems[case["category"]],
                            case,
                            rep,
                            spec,
                            temperature=temperature,
                        )
                        records.append(record)
                        sink.write(json.dumps(record) + "\n")
                        sink.flush()
                        status = (
                            "PASS" if record["passed"] else ("ERR " if record["error"] else "fail")
                        )
                        logger.info(
                            "[eval]   %s %s rep%d %s (%.1fs)",
                            spec,
                            case["id"],
                            rep,
                            status,
                            record["latency_s"] or 0.0,
                        )
            finally:
                await close_provider(provider)

    rows = summarize(records)
    with (out_dir / "summary.csv").open("w", newline="") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "model",
                "category",
                "n",
                "errors",
                "accuracy",
                "mean_latency_s",
                "total_cost_usd",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)
    return rows


def _print_summary(rows: list[dict[str, Any]]) -> None:
    header = f"{'model':<38} {'category':<10} {'n':>3} {'err':>3} {'acc':>6} {'lat(s)':>7} {'cost($)':>8}"
    print(header)
    print("-" * len(header))
    for r in rows:
        lat = f"{r['mean_latency_s']:.2f}" if r["mean_latency_s"] is not None else "-"
        print(
            f"{r['model']:<38} {r['category']:<10} {r['n']:>3} {r['errors']:>3} "
            f"{r['accuracy']:>6.2%} {lat:>7} {r['total_cost_usd']:>8.4f}"
        )


def main(argv: list[str] | None = None) -> int:
    """Run the harness from the command line with ``argv`` (the process's arguments when None),
    print the summary table, and return 0.
    """
    parser = argparse.ArgumentParser(
        prog="python -m wactorz.evalharness",
        description="Per-call-site SLM/LLM evaluation harness.",
    )
    parser.add_argument(
        "--models",
        required=True,
        help='Comma-separated provider[:model] specs, e.g. "ollama:qwen3:4b,anthropic:claude-sonnet-4-6"',
    )
    parser.add_argument(
        "--prompts", default=None, help="Benchmark JSONL file (default: built-in seed set)"
    )
    parser.add_argument(
        "--categories",
        default=",".join(CATEGORIES),
        help=f"Comma-separated subset of: {', '.join(CATEGORIES)}",
    )
    parser.add_argument("--repeat", type=int, default=1, help="Repetitions per case (default 1)")
    parser.add_argument(
        "--temperature",
        type=float,
        default=None,
        help="Sampling temperature for every model (e.g. 0 for deterministic runs). "
        "Omit to use LLM_TEMPERATURE, or each provider's default when that is unset.",
    )
    parser.add_argument(
        "--profile",
        choices=PROFILES,
        default="ha",
        help="Which installation the prompts are assembled for: ha (with Home Assistant, "
        "the default) or minimal (without; skips the ha and actuator call sites).",
    )
    parser.add_argument(
        "--out", default="eval_results", help="Output directory (default ./eval_results)"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    categories = [c.strip() for c in args.categories.split(",") if c.strip()]
    unknown = [c for c in categories if c not in CATEGORIES]
    if unknown:
        parser.error(f"unknown categories: {unknown}")
    if args.profile == "minimal":
        skipped = [c for c in categories if c in HOME_ASSISTANT_CATEGORIES]
        if skipped:
            logger.info("[eval] Minimal profile: skipping %s (Home Assistant only)", skipped)
        categories = [c for c in categories if c not in HOME_ASSISTANT_CATEGORIES]
    model_specs = [m.strip() for m in args.models.split(",") if m.strip()]
    cases = load_cases(args.prompts, categories, args.profile)
    if not cases:
        parser.error("no benchmark cases matched")

    rows = asyncio.run(
        run_eval(
            model_specs,
            cases,
            args.repeat,
            Path(args.out),
            temperature=args.temperature,
            profile=args.profile,
        )
    )
    _print_summary(rows)
    print(
        f"\nRecords: {Path(args.out) / 'results.jsonl'}\nSummary: {Path(args.out) / 'summary.csv'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
