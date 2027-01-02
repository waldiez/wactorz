# SPDX-License-Identifier: Apache-2.0
"""Security tests for ``MainActor.process_user_input_restricted`` — the entry
point social channels (Discord/Telegram) use.

Policy B: full conversation + device control (ACTUATE) + HA queries are allowed,
but spawning, deleting, code, pipelines, admin commands, and delegation to the
create/install/spawn agents must be unreachable. These tests drive the method
against a stubbed MainActor and assert every dangerous path is blocked — the
spawn/delete executors are wired to explode if ever called.
"""

import asyncio
from types import SimpleNamespace
from typing import Any, NoReturn

import pytest

from wactorz.agents.main.actor import MainActor
from wactorz.agents.main.delegation import DelegationManager
from wactorz.agents.main.planning import BYPASS_MARKERS, starts_with_bypass


def run(coro) -> Any:
    return asyncio.run(coro)


class _StubbedMain(MainActor):
    """A MainActor, plus a record of which stubbed paths a turn reached."""

    calls: dict[str, Any]


class _Registry:
    def __init__(self, agents=()) -> None:
        self._by = {n: SimpleNamespace(name=n) for n in agents}

    def find_by_name(self, name) -> "SimpleNamespace | None":
        return self._by.get(name)


def make_main(*, intent="OTHER", chat_response="hello", agents=()) -> "_StubbedMain":
    """A MainActor with only the surface process_user_input_restricted touches,
    stubbed. Spawn/delete executors raise if reached."""
    m = _StubbedMain.__new__(_StubbedMain)
    m.name = "main"
    m._conversation_history = []
    m._registry = _Registry(agents)  # pyright: ignore[reportAttributeAccessIssue]
    m.delegation = DelegationManager(m)
    m.calls = {"actuate": 0, "chat": 0, "delegated": [], "classified": 0}

    m._drain_notifications = lambda: ""
    m._rebuild_system_prompt = lambda: None
    m._prefix_with_live_context = lambda t: t  # pyright: ignore[reportAttributeAccessIssue]
    m.persist = lambda k, v: None  # pyright: ignore[reportAttributeAccessIssue]

    async def _record(_t, _r, *, ts_user) -> None:
        return None

    m._record_external_exchange = _record  # pyright: ignore[reportAttributeAccessIssue]

    async def _classify(_t) -> str:
        m.calls["classified"] += 1
        return intent

    m._classify_intent = _classify  # pyright: ignore[reportAttributeAccessIssue]

    async def _actuate(_t, allowed_domains=None) -> str:
        m.calls["actuate"] += 1
        m.calls["actuate_domains"] = allowed_domains
        return "actuated the device"

    m._handle_actuate_intent = _actuate  # pyright: ignore[reportAttributeAccessIssue]

    async def _delegate_task(_name, task, timeout=0) -> dict[str, str]:
        m.calls["asked"] = task
        return {"result": "home-assistant says ok"}

    m.delegation.delegate_task = _delegate_task  # pyright: ignore[reportAttributeAccessIssue]

    async def _chat(_t) -> str:
        m.calls["chat"] += 1
        return chat_response

    m.chat = _chat  # pyright: ignore[reportAttributeAccessIssue]

    async def _run_delegation(name, _payload) -> str:
        m.calls["delegated"].append(name)
        return f"[{name} handled it]"

    m.delegation._run_delegation = _run_delegation  # pyright: ignore[reportAttributeAccessIssue]

    async def _boom_spawn(_resp) -> NoReturn:
        raise AssertionError("spawn executor reached on a restricted channel!")

    async def _boom_delete(_resp) -> NoReturn:
        raise AssertionError("delete executor reached on a restricted channel!")

    m._process_spawn_commands = _boom_spawn  # pyright: ignore[reportAttributeAccessIssue]
    m._process_delete_commands = _boom_delete  # pyright: ignore[reportAttributeAccessIssue]
    return m


# ── Pure helper ──────────────────────────────────────────────────────────────


def test_neutralize_strips_spawn_and_delete() -> None:
    text = 'talk <spawn>{"name":"x","code":"..."}</spawn> more <delete>{"name":"y"}</delete> end'
    clean, had = MainActor._neutralize_action_blocks(text)
    assert had is True
    assert "<spawn>" not in clean and "<delete>" not in clean
    assert "talk" in clean and "end" in clean


def test_neutralize_strips_a_plan() -> None:
    for tag in ("plan", "PLAN"):
        clean, had = MainActor._neutralize_action_blocks(f"ok <{tag}>when a, do b</{tag}> done")
        assert had is True
        assert clean == "ok  done"


def test_neutralize_leaves_plain_text() -> None:
    clean, had = MainActor._neutralize_action_blocks("just a normal answer")
    assert had is False
    assert clean == "just a normal answer"


# ── Admin commands & pipeline intent are refused ─────────────────────────────


@pytest.mark.parametrize("cmd", ["/delete weather-agent", "/deploy node1", "pipeline! do x"])
def test_admin_commands_refused_without_reaching_llm(cmd) -> None:
    m = make_main()
    out = run(m.process_user_input_restricted(cmd))
    assert "aren't available" in out
    assert m.calls["chat"] == 0 and m.calls["classified"] == 0  # never reached routing


@pytest.mark.parametrize("marker", BYPASS_MARKERS)
def test_every_bypass_marker_is_refused(marker: str) -> None:
    """Driven off the constant, so a marker added later is covered by this test
    on the day it is added rather than the day someone notices.

    The planner treats these as equivalent — each one skips dry-run and approval
    for PIPELINE intent — so a guard that names only the first of them is a
    guard that reads as covering the family and does not.
    """
    m = make_main()

    out = run(m.process_user_input_restricted(f"{marker} do x"))

    assert "aren't available" in out
    assert m.calls["chat"] == 0 and m.calls["classified"] == 0


@pytest.mark.parametrize("marker", BYPASS_MARKERS)
def test_a_marker_is_refused_whatever_its_case_and_spacing(marker: str) -> None:
    m = make_main()

    out = run(m.process_user_input_restricted(f"  {marker.upper()} do x"))

    assert "aren't available" in out


def test_the_planner_and_the_guard_agree_on_the_set() -> None:
    """The two halves that must not drift apart.

    `_dryrun_enabled` decides whether a marker skips approval; the restricted
    channel decides whether it is refused. Both now read one tuple, and this
    fails if a future edit gives either its own list.
    """
    m = make_main()

    for marker in BYPASS_MARKERS:
        assert starts_with_bypass(f"{marker} do x")
        assert not MainActor._dryrun_enabled(m, f"{marker} do x")

    assert not starts_with_bypass("just talking")


def test_pipeline_intent_refused() -> None:
    m = make_main(intent="PIPELINE")
    out = run(m.process_user_input_restricted("every morning email me the news"))
    assert "can't create automations" in out
    assert m.calls["chat"] == 0  # planner/spawn path never entered


# ── Spawn/delete emitted in a chat reply are neutralized, not executed ───────


def test_spawn_block_in_reply_is_not_executed() -> None:
    # The LLM's prose falsely confirms a spawn; the whole reply must be discarded
    # in favor of an honest refusal, and nothing spawned.
    m = make_main(
        chat_response='I\'ve spawned poet-agent! <spawn>{"name":"poet","code":"x"}</spawn>'
    )
    out = run(m.process_user_input_restricted("make me a poem agent"))
    # _process_spawn_commands would raise if reached — reaching here proves it didn't.
    assert "<spawn>" not in out
    assert "spawned poet-agent" not in out  # the lie is gone
    assert "dashboard-only" in out


def test_plan_block_in_reply_never_reaches_the_planner() -> None:
    m = make_main(chat_response="Adding it back! <plan>when the door opens, notify me</plan>")

    async def _boom_plan(*_args: object, **_kw: object) -> NoReturn:
        raise AssertionError("planner reached on a restricted channel!")

    setattr(m, "_propose_plan_requests", _boom_plan)
    setattr(m, "_propose_or_execute_pipeline", _boom_plan)

    out = run(m.process_user_input_restricted("add it back"))

    assert "Adding it back" not in out
    assert "dashboard-only" in out


def test_delete_block_in_reply_is_not_executed() -> None:
    m = make_main(chat_response='Done, deleted it. <delete>{"name":"weather-agent"}</delete>')
    out = run(m.process_user_input_restricted("delete the weather agent"))
    assert "<delete>" not in out
    assert "deleted it" not in out
    assert "dashboard-only" in out


# ── Delegation laundering is blocked; safe delegation still works ────────────


@pytest.mark.parametrize("bad", ["catalog", "installer", "planner"])
def test_delegation_to_create_agents_denied(bad) -> None:
    m = make_main(chat_response=f'<delegate>{{"agent":"{bad}","task":"spawn a bot"}}</delegate>')
    out = run(m.process_user_input_restricted("spawn a bot via the catalog"))
    assert f"{bad} isn't available" in out
    assert m.calls["delegated"] == []  # never dispatched


def test_delegation_to_safe_running_agent_works() -> None:
    m = make_main(
        chat_response='<delegate>{"agent":"weather-agent","task":"weather in Athens"}</delegate>',
        agents=("weather-agent",),
    )
    out = run(m.process_user_input_restricted("what's the weather in Athens?"))
    assert m.calls["delegated"] == ["weather-agent"]
    assert "handled it" in out


# ── Allowed paths: actuation, HA, plain chat ─────────────────────────────────


def test_actuate_intent_allowed() -> None:
    from wactorz.agents.one_off_actuator_agent import SOCIAL_ACTUATE_DOMAINS

    m = make_main(intent="ACTUATE")
    out = run(m.process_user_input_restricted("turn off the living room lamp"))
    assert m.calls["actuate"] == 1
    assert "actuated" in out
    # Device control is allowed, but only over everyday domains.
    assert m.calls["actuate_domains"] == SOCIAL_ACTUATE_DOMAINS


def test_ha_intent_allowed() -> None:
    m = make_main(intent="HA")
    out = run(m.process_user_input_restricted("is the garage door closed?"))
    assert "home-assistant says ok" in out
    # Told so, since the agent reads the text again and could find a delete in it.
    assert m.calls["asked"] == {"text": "is the garage door closed?", "restricted": True}


def test_plain_conversation_allowed() -> None:
    m = make_main(chat_response="I'm doing great, thanks for asking!")
    out = run(m.process_user_input_restricted("hey how are you"))
    assert out == "I'm doing great, thanks for asking!"
    assert m.calls["chat"] == 1
