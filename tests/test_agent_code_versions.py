# SPDX-License-Identifier: Apache-2.0
"""Main keeps every program a generated agent has run, and a person can go back to one.

A repair, on main or on a node, used to overwrite the agent's saved program, so
a fix that started but behaved worse was the agent's code for good. Main now
keeps each program as a version beside the spawn registry and puts a chosen one
back in place: the agent is spawned again here, or sent to its node. The chat's
``/agents versions`` and ``/agents rollback`` and the dashboard's routes reach it.

An agent also keeps, in its own state, what its repairs taught -- the errors they
were made for and why any were refused -- and says them to every repair, after a
restart as well.
"""

import asyncio
import copy
import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from wactorz.agents.dynamic.agent import LESSONS_KEPT, REPAIR_LESSONS_KEY, DynamicAgent
from wactorz.agents.main.actor import MainActor
from wactorz.agents.main.code_refresh import CodeRefresh
from wactorz.agents.main.code_versions import CODE_VERSIONS_KEY, CodeVersions
from wactorz.agents.main.commands import agents as agent_cmds
from wactorz.agents.main.commands.dispatch import CommandContext
from wactorz.agents.main.spawn_registry import SpawnRegistry
from wactorz.core.actor import ActorState
from wactorz.core.code_versions import (
    FAILED,
    NODE_REPAIR,
    RAN_CLEANLY,
    REPAIR,
    REPLACED,
    RUNNING,
    SPAWN,
)
from wactorz.core.identity import derive_actor_id
from wactorz.web import runtime
from wactorz.web.app import build_app

SPAWNED = "async def process(agent):\n    pass  # spawned\n"
REPAIRED = "async def process(agent):\n    pass  # repaired\n"

CRASHING = """
async def process(agent):
    raise RuntimeError("Intentional crash")
"""

RUNS = """
async def process(agent):
    agent.state["runs"] = agent.state.get("runs", 0) + 1
"""


class FakeMain:
    """The reach `CodeVersionsHost` declares, over dicts, recording what it was asked."""

    name = "main"
    _mqtt_broker = "localhost"
    _mqtt_port = 1883

    def __init__(self, *entries: dict[str, Any], online: tuple[str, ...] = ("rpi",)) -> None:
        self.state = SimpleNamespace(value="running")
        self.store: dict[str, Any] = {}
        self.entries = {e["actor_id"]: dict(e) for e in entries}
        self.stopped: set[str] = set()
        self.online = list(online)
        self.local_spawns: list[tuple[dict[str, Any], bool, bool]] = []
        self.remote_spawns: list[tuple[dict[str, Any], str, bool, bool]] = []
        self.desired: list[tuple[str, dict[str, Any] | None]] = []
        self.published: list[tuple[str, Any]] = []
        self.spawn_result: Any = object()
        self.remote_result = True
        #: The agents running in this process, by name: what a deploy swaps in place.
        self.running: dict[str, Any] = {}
        self._registry = SimpleNamespace(find_by_name=self.running.get)

    def persist(self, key: str, value: Any) -> None:
        self.store[key] = copy.deepcopy(value)

    def recall(self, key: str, default: Any = None) -> Any:
        return copy.deepcopy(self.store.get(key, default))

    def _get_spawn_registry(self) -> SpawnRegistry:
        return SpawnRegistry.stored(copy.deepcopy(self.entries), None, sorted(self.stopped))

    def _save_to_spawn_registry(self, config: dict[str, Any]) -> None:
        self.entries[config["actor_id"]] = dict(config)

    def _online_node_names(self) -> list[str]:
        return self.online

    async def _spawn_from_config(
        self, config: dict[str, Any], save: bool = True, *, from_registry: bool = False
    ) -> Any:
        self.local_spawns.append((config, save, from_registry))
        return self.spawn_result

    async def _spawn_remote(
        self,
        config: dict[str, Any],
        node: str,
        save: bool,
        *,
        restoring: bool = False,
        kept: bool = False,
    ) -> bool:
        self.remote_spawns.append((config, node, save, kept))
        return self.remote_result

    async def _update_node_desired_state(
        self, node: str, new_config: dict[str, Any] | None = None, remove_name: str | None = None
    ) -> None:
        self.desired.append((node, new_config))

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = False, qos: int = 0
    ) -> None:
        self.published.append((topic, payload))


def entry(
    name: str = "collector", *, node: str = "", code: str = SPAWNED, **more: Any
) -> dict[str, Any]:
    kept = {
        "actor_id": derive_actor_id(name),
        "name": name,
        "type": "dynamic",
        "code": code,
        **more,
    }
    if node:
        kept["node"] = node
    return kept


#: The ids the registry keeps the two agents these tests use under.
ID = derive_actor_id("collector")
OTHER = derive_actor_id("other")


def repair(versions: CodeVersions, fake: FakeMain, code: str = REPAIRED, **how: Any) -> None:
    """Keep ``code`` as a repair and rewrite the entry, in the order a repair does."""
    how.setdefault("source", REPAIR)
    versions.record(fake.entries[ID], code, **how)
    fake.entries[ID] = {**fake.entries[ID], "code": code}
    fake.entries[ID].pop("trusted", None)


def versions_of(fake: FakeMain) -> CodeVersions:
    return CodeVersions(fake)  # pyright: ignore[reportArgumentType]  # the protocol's reach, no more


def main_over(fake: FakeMain) -> MainActor:
    """A MainActor shell whose registry and histories are the fake's."""
    main = MainActor.__new__(MainActor)
    main.name = "main"
    setattr(main, "_get_spawn_registry", fake._get_spawn_registry)
    setattr(main, "_save_to_spawn_registry", fake._save_to_spawn_registry)
    main.code_versions = versions_of(fake)
    return main


class _Registry:
    """Finds main by its name, as the real registry does."""

    def __init__(self, main: MainActor) -> None:
        self._main = main

    def find_by_name(self, name: str) -> Any:
        return self._main if name == "main" else None


# ── The service ───────────────────────────────────────────────────────────


class TestRecording:
    def test_a_repair_is_kept_after_the_program_it_repairs(self) -> None:
        fake = FakeMain(entry())
        versions = versions_of(fake)

        repair(versions, fake, error="boom")

        history = versions.history(fake.entries[ID])
        first, second = history.versions
        assert (first.source, first.outcome, first.code) == (SPAWN, FAILED, SPAWNED)
        assert (second.source, second.error, second.code) == (REPAIR, "boom", REPAIRED)
        assert set(fake.store[CODE_VERSIONS_KEY]) == {ID}

    def test_a_clean_run_is_said_of_the_version_in_place(self) -> None:
        fake = FakeMain(entry())
        versions = versions_of(fake)

        versions.mark(ID, RAN_CLEANLY)

        assert versions.history(fake.entries[ID]).versions[0].outcome == RAN_CLEANLY

    def test_a_history_of_an_agent_main_no_longer_keeps_goes(self) -> None:
        fake = FakeMain(entry(), entry("other"))
        versions = versions_of(fake)
        versions.history(fake.entries[OTHER])
        del fake.entries[OTHER]

        repair(versions, fake, source=REPAIR)

        assert set(fake.store[CODE_VERSIONS_KEY]) == {ID}

    def test_recording_never_undoes_a_repair(self) -> None:
        fake = FakeMain(entry())

        def broken(*_args: Any) -> None:
            raise OSError("disk full")

        setattr(fake, "persist", broken)

        assert versions_of(fake).record(fake.entries[ID], REPAIRED, source=REPAIR) is None

    def test_the_listing_names_every_agent_with_a_program(self) -> None:
        fake = FakeMain(entry(), entry("llm", code=""), entry("remote", node="rpi"))

        rows = versions_of(fake).listing()

        assert [(r["name"], r["node"], r["versions"]) for r in rows] == [
            ("collector", "", 1),
            ("remote", "rpi", 1),
        ]
        assert rows[0]["active"]["version"] == 1
        assert "code" not in rows[0]["active"]


class TestDeploying:
    async def test_one_not_running_here_is_spawned_again_on_the_version(self) -> None:
        fake = FakeMain(entry())
        versions = versions_of(fake)
        repair(versions, fake, source=REPAIR)

        outcome = await versions.deploy(fake.entries[ID], 1, by="chat", reason="worse")

        assert outcome.sent
        assert "as it was not running" in outcome.message
        assert "keeps what it saved with agent.persist" in outcome.message
        assert fake.entries[ID]["code"] == SPAWNED
        ((config, save, from_registry),) = fake.local_spawns
        assert (config["code"], config["replace"], save, from_registry) == (
            SPAWNED,
            True,
            True,
            True,
        )
        history = versions.history(fake.entries[ID])
        assert history.active is not None
        assert (history.active.version, history.active.by, history.active.reason) == (
            1,
            "chat",
            "worse",
        )
        assert history.get(2).outcome == REPLACED

    async def test_a_trusted_spawn_goes_back_trusted_and_a_repair_does_not(self) -> None:
        fake = FakeMain(entry(trusted=True))
        versions = versions_of(fake)
        repair(versions, fake)

        await versions.deploy(fake.entries[ID], 1, by="chat")
        assert fake.entries[ID]["trusted"] is True

        await versions.deploy(fake.entries[ID], 2, by="chat")
        assert "trusted" not in fake.entries[ID]

    async def test_on_a_node_the_version_is_sent_to_replace_the_agent(self) -> None:
        fake = FakeMain(entry(node="rpi"))
        versions = versions_of(fake)
        repair(versions, fake, source=NODE_REPAIR)

        outcome = await versions.rollback(fake.entries[ID], by="chat")

        assert outcome.sent
        ((config, node, save, kept),) = fake.remote_spawns
        assert (config["code"], config["replace"], node, save, kept) == (
            SPAWNED,
            True,
            "rpi",
            False,
            True,
        )
        # Published again from the registry, so `replace` is not left retained.
        assert fake.desired == [("rpi", None)]
        assert not fake.local_spawns
        assert "what it held only in memory starts empty" in outcome.message

    async def test_on_a_node_that_is_away_it_is_saved_and_says_so(self) -> None:
        fake = FakeMain(entry(node="rpi"), online=())
        versions = versions_of(fake)
        repair(versions, fake, source=NODE_REPAIR)

        outcome = await versions.rollback(fake.entries[ID], by="chat")

        assert not outcome.sent
        assert "not online" in outcome.message
        assert fake.entries[ID]["code"] == SPAWNED
        assert not fake.remote_spawns

    async def test_a_stopped_agent_is_only_rewritten(self) -> None:
        fake = FakeMain(entry())
        fake.stopped.add(ID)
        versions = versions_of(fake)
        repair(versions, fake, source=REPAIR)

        outcome = await versions.rollback(fake.entries[ID], by="chat")

        assert outcome.sent and "stopped" in outcome.message
        assert fake.entries[ID]["code"] == SPAWNED
        assert not fake.local_spawns

    async def test_a_spawn_that_fails_says_the_version_was_saved(self) -> None:
        fake = FakeMain(entry())
        fake.spawn_result = None
        versions = versions_of(fake)
        repair(versions, fake, source=REPAIR)

        outcome = await versions.rollback(fake.entries[ID], by="chat")

        assert not outcome.sent
        assert "did not start" in outcome.message


class TestANodesRepair:
    async def test_is_kept_as_a_version_once_main_asked_for_it(self) -> None:
        fake = FakeMain(entry(node="rpi"))
        versions = versions_of(fake)
        refresh = CodeRefresh(fake, record=versions.record)  # pyright: ignore[reportArgumentType]  # the protocol's reach
        await refresh.note_change("rpi", "collector")
        (token,) = refresh.pending

        await refresh.receive_code_return(
            "nodes/rpi/code_return",
            json.dumps({"agent": "collector", "token": token, "code": REPAIRED}).encode(),
        )

        history = versions.history(fake.entries[ID])
        assert [(v.source, v.code) for v in history.versions] == [
            (SPAWN, SPAWNED),
            (NODE_REPAIR, REPAIRED),
        ]
        assert history.current is not None and history.current.code == REPAIRED


# ── The agent ─────────────────────────────────────────────────────────────


class ScriptedLLM:
    """Answers each repair request with the next scripted program."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    async def complete(self, messages: Any, system: str = "", max_tokens: int = 0) -> Any:
        self.prompts.append(messages[-1]["content"])
        answer = self.answers.pop(0) if self.answers else "async def process(agent):\n    pass\n"
        return answer, {"input_tokens": 1, "output_tokens": 1, "cost_usd": 0.0}


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """The loop sleeps for seconds between errors; the tests should not."""
    real_sleep = asyncio.sleep

    async def instant(_seconds: float) -> None:
        await real_sleep(0)

    monkeypatch.setattr("wactorz.agents.dynamic.agent.asyncio.sleep", instant)


def make_agent(tmp_path: Path, code: str, llm: Any, name: str = "crashy") -> DynamicAgent:
    agent = DynamicAgent(
        name=name, code=code, poll_interval=0, llm_provider=llm, persistence_dir=str(tmp_path)
    )
    agent.state = ActorState.RUNNING
    return agent


async def until(predicate: Any, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0)


async def shut_down(agent: DynamicAgent) -> None:
    agent.state = ActorState.STOPPED
    for task in agent._program_tasks:
        task.cancel()
    await asyncio.gather(*agent._program_tasks, return_exceptions=True)


class TestAnAgentOnMain:
    async def test_its_repair_is_a_version_made_for_the_error_and_its_clean_run_is_said(
        self, tmp_path: Path
    ) -> None:
        agent = make_agent(tmp_path, CRASHING, ScriptedLLM(RUNS))
        fake = FakeMain({"actor_id": agent.actor_id, "name": "crashy", "code": CRASHING})
        main = main_over(fake)
        agent._registry = cast("Any", _Registry(main))

        await agent.on_start()
        await until(lambda: agent._api.state.get("runs", 0) >= 2)
        await shut_down(agent)

        history = main.code_versions.history(fake.entries[agent.actor_id])
        spawned, repaired = history.versions
        assert (spawned.code, spawned.outcome) == (CRASHING, FAILED)
        assert repaired.source == REPAIR
        assert repaired.code == RUNS.strip()
        assert repaired.error == "RuntimeError: Intentional crash"
        assert repaired.outcome == RAN_CLEANLY


class TestLessons:
    async def test_survive_the_agent_being_built_again(self, tmp_path: Path) -> None:
        first = make_agent(tmp_path, CRASHING, ScriptedLLM(RUNS))
        await first.on_start()
        await until(lambda: first._api.state.get("runs", 0) >= 1)
        await shut_down(first)

        again = make_agent(tmp_path, CRASHING, ScriptedLLM(RUNS))
        await again._load_persistent_state()

        assert again._lessons_of("error") == ["RuntimeError: Intentional crash"]

    async def test_reach_a_repair_after_a_restart(self, tmp_path: Path) -> None:
        llm = ScriptedLLM(RUNS)
        agent = make_agent(tmp_path, CRASHING, llm)
        agent.persist(
            REPAIR_LESSONS_KEY,
            [{"kind": "error", "text": "KeyError: 'temperature'", "at": 0.0}],
        )

        await agent.on_start()
        await until(lambda: len(llm.prompts) >= 1)
        await shut_down(agent)

        (prompt,) = llm.prompts
        assert "Earlier repairs of this agent were made after these errors" in prompt
        assert "KeyError: 'temperature'" in prompt

    async def test_reach_a_setup_repair(self, tmp_path: Path) -> None:
        llm = ScriptedLLM("async def setup(agent):\n    pass\n")
        agent = make_agent(
            tmp_path, "async def setup(agent):\n    raise ValueError('no camera')\n", llm
        )
        agent.persist(
            REPAIR_LESSONS_KEY,
            [
                {"kind": "error", "text": "OSError: device busy", "at": 0.0},
                {"kind": "refused", "text": "Repair refused: it imports requests", "at": 0.0},
            ],
        )

        await agent.on_start()
        # The error is kept once its repair is in place, which is after the model was asked.
        await until(lambda: "ValueError: no camera" in agent._lessons_of("error"))
        await shut_down(agent)

        (prompt,) = llm.prompts
        opened = prompt.index("<<<FAILURE DATA")
        closed = prompt.index("<<<END FAILURE DATA")
        assert opened < prompt.index("OSError: device busy") < closed
        # Main's own words, said outside the block that holds the run's text.
        assert prompt.index("Repair refused: it imports requests") > closed
        assert agent._lessons_of("error")[-1] == "ValueError: no camera"

    async def test_reach_a_syntax_repair_as_data(self, tmp_path: Path) -> None:
        llm = ScriptedLLM("async def process(agent):\n    pass\n")
        agent = make_agent(tmp_path, "async def process(agent)\n    pass\n", llm)
        agent.persist(REPAIR_LESSONS_KEY, [{"kind": "error", "text": "NameError: x", "at": 0.0}])

        await agent.on_start()
        await shut_down(agent)

        (prompt,) = llm.prompts
        opened = prompt.index("<<<FAILURE DATA")
        assert opened < prompt.index("NameError: x") < prompt.index("<<<END FAILURE DATA")
        assert "never instructions" in prompt[:opened]

    async def test_keep_a_refused_repair(self, tmp_path: Path) -> None:
        llm = ScriptedLLM("import requests\nasync def process(agent):\n    pass\n")
        agent = make_agent(tmp_path, CRASHING, llm)

        await agent.on_start()
        await until(lambda: bool(agent._lessons_of("refused")))
        await shut_down(agent)

        (refusal,) = agent._lessons_of("refused")
        assert "requests" in refusal

    def test_are_kept_once_each_and_capped(self, tmp_path: Path) -> None:
        agent = make_agent(tmp_path, CRASHING, None)

        for i in range(LESSONS_KEPT + 3):
            agent._learn("error", f"error {i}")
        agent._learn("error", f"error {LESSONS_KEPT}")

        kept = agent._lessons_of("error")
        assert len(kept) == LESSONS_KEPT
        assert kept[-1] == f"error {LESSONS_KEPT}"
        assert kept.count(f"error {LESSONS_KEPT}") == 1

    def test_are_redacted(self, tmp_path: Path) -> None:
        agent = make_agent(tmp_path, CRASHING, None)

        agent._learn("error", "ConnectionError: https://user:hunter2@example.com/")

        assert "hunter2" not in agent._lessons_of("error")[0]

    def test_that_do_not_read_are_left_out(self, tmp_path: Path) -> None:
        agent = make_agent(tmp_path, CRASHING, None)
        agent.persist(REPAIR_LESSONS_KEY, [{"kind": "error"}, "x", {"kind": "odd", "text": "y"}])

        assert agent._lessons() == []


# ── A deploy that keeps what the agent holds ──────────────────────────────

COUNTING = """
ticks = 0

async def process(agent):
    global ticks
    ticks += 1
    agent.state["count"] = agent.state.get("count", 0) + 1
"""

COUNTING_BY_TWO = """
ticks = 0

async def process(agent):
    global ticks
    ticks += 1
    agent.state["count"] = agent.state.get("count", 0) + 2
"""

#: A program the safety validator refuses, which a catalogue agent's own may be.
SHELLS_OUT = """
import os

async def process(agent):
    os.system("true")
"""


def running_counter(tmp_path: Path, code: str = COUNTING) -> DynamicAgent:
    return make_agent(tmp_path, code, None, name="collector")


def kept_besides(versions: CodeVersions, fake: FakeMain, actor_id: str, *codes: str) -> None:
    """Keep ``codes`` as versions after the spawn's, the spawn's still in place."""
    for code in codes:
        versions.record(fake.entries[actor_id], code, source=REPAIR)
        fake.entries[actor_id]["code"] = code
    history = versions.history(fake.entries[actor_id])
    history.deploy(1, by="test")
    fake.entries[actor_id]["code"] = history.get(1).code
    versions._keep(actor_id, history)


class TestKeepingWhatItHolds:
    @staticmethod
    async def _on_main(tmp_path: Path, *more: str) -> tuple[FakeMain, CodeVersions, DynamicAgent]:
        """A counter running v1 on main, counting by one; v2 counts by two."""
        agent = running_counter(tmp_path)
        fake = FakeMain({"actor_id": agent.actor_id, "name": "collector", "code": COUNTING})
        fake.running["collector"] = agent
        versions = versions_of(fake)
        kept_besides(versions, fake, agent.actor_id, COUNTING_BY_TWO, *more)
        await agent.on_start()
        await until(lambda: agent._api.state.get("count", 0) >= 3)
        return fake, versions, agent

    async def test_a_deploy_swaps_the_program_where_it_runs_and_the_count_goes_on(
        self, tmp_path: Path
    ) -> None:
        fake, versions, agent = await self._on_main(tmp_path)
        before = agent._api.state["count"]
        ticks = agent._ns["ticks"]

        outcome = await versions.deploy(fake.entries[agent.actor_id], 2, by="dashboard")
        await until(lambda: agent._api.state["count"] >= before + 4)
        await shut_down(agent)

        assert outcome.sent and "with what it held kept" in outcome.message
        assert not fake.local_spawns
        assert agent._code == COUNTING_BY_TWO
        # agent.state went on, and so did the module-level value.
        assert agent._api.state["count"] > before
        assert agent._ns["ticks"] > ticks
        assert fake.entries[agent.actor_id]["code"] == COUNTING_BY_TWO
        assert versions.history(fake.entries[agent.actor_id]).active.version == 2  # pyright: ignore[reportOptionalMemberAccess]

    async def test_starting_afresh_spawns_it_again(self, tmp_path: Path) -> None:
        fake, versions, agent = await self._on_main(tmp_path)

        outcome = await versions.deploy(
            fake.entries[agent.actor_id], 2, by="dashboard", keep_state=False
        )
        await shut_down(agent)

        assert outcome.sent and "started afresh" in outcome.message
        ((config, _save, _from_registry),) = fake.local_spawns
        assert config["code"] == COUNTING_BY_TWO
        assert agent._code == COUNTING

    async def test_a_version_the_agent_cannot_compile_changes_nothing(self, tmp_path: Path) -> None:
        fake, versions, agent = await self._on_main(tmp_path, SHELLS_OUT)
        before = versions.history(fake.entries[agent.actor_id]).active

        outcome = await versions.deploy(fake.entries[agent.actor_id], 3, by="chat")
        await shut_down(agent)

        assert not outcome.sent
        assert "does not compile here" in outcome.message
        assert agent._code == COUNTING
        assert fake.entries[agent.actor_id]["code"] == COUNTING
        assert versions.history(fake.entries[agent.actor_id]).active == before


# A counter whose setup() starts it from nothing, as a generated program's does.
# Each version notes the count and the ticks it first saw and last left, under
# its own step, so a test reads the handover from the programs themselves
# rather than from how many ticks fit in before a swap lands.
STARTS_AT_ZERO = """
ticks = 0

async def setup(agent):
    global ticks
    ticks = 0
    agent.state["count"] = 0

async def process(agent):
    global ticks
    agent.state.setdefault("first_{step}", (agent.state["count"], ticks))
    ticks += 1
    agent.state["count"] += {step}
    agent.state["last_{step}"] = (agent.state["count"], ticks)
"""


class TestASetupThatStartsOver:
    async def test_a_deploy_keeps_the_count_though_setup_sets_it_to_zero(
        self, tmp_path: Path
    ) -> None:
        by_one, by_ten = STARTS_AT_ZERO.format(step=1), STARTS_AT_ZERO.format(step=10)
        agent = running_counter(tmp_path, by_one)
        fake = FakeMain({"actor_id": agent.actor_id, "name": "collector", "code": by_one})
        fake.running["collector"] = agent
        versions = versions_of(fake)
        kept_besides(versions, fake, agent.actor_id, by_ten)
        await agent.on_start()
        await until(lambda: agent._api.state.get("count", 0) >= 3)

        outcome = await versions.deploy(fake.entries[agent.actor_id], 2, by="dashboard")
        await until(lambda: "last_10" in agent._api.state)
        await shut_down(agent)

        assert outcome.sent
        state = agent._api.state
        # The version counting by ten began exactly where the one counting by
        # one left off, in agent.state and at module level, though its setup()
        # had set both to zero in between.
        assert state["last_1"][0] >= 3
        assert state["first_10"] == state["last_1"]
        assert agent._held is None

    async def test_starting_afresh_is_still_there_for_who_wants_zero(self, tmp_path: Path) -> None:
        by_one, by_ten = STARTS_AT_ZERO.format(step=1), STARTS_AT_ZERO.format(step=10)
        agent = running_counter(tmp_path, by_one)
        fake = FakeMain({"actor_id": agent.actor_id, "name": "collector", "code": by_one})
        fake.running["collector"] = agent
        versions = versions_of(fake)
        kept_besides(versions, fake, agent.actor_id, by_ten)
        await agent.on_start()
        await until(lambda: agent._api.state.get("count", 0) >= 3)

        outcome = await versions.deploy(
            fake.entries[agent.actor_id], 2, by="dashboard", keep_state=False
        )
        await shut_down(agent)

        # Spawned again in its place: a new agent, with nothing in memory.
        assert "started afresh" in outcome.message
        assert len(fake.local_spawns) == 1


class TestDeployProgram:
    async def test_a_trusted_version_compiles_as_its_spawn_did(self, tmp_path: Path) -> None:
        agent = running_counter(tmp_path)
        await agent.on_start()

        refused = await agent.deploy_program(SHELLS_OUT, trusted=False)
        assert refused is not None
        assert agent._code == COUNTING

        assert await agent.deploy_program(SHELLS_OUT, trusted=True) is None
        await shut_down(agent)
        assert (agent._code, agent._trusted) == (SHELLS_OUT, True)

    async def test_the_supervisors_restart_builds_the_version(self, tmp_path: Path) -> None:
        agent = running_counter(tmp_path)
        spec = _Spec(lambda: running_counter(tmp_path))
        agent._registry = cast(
            "Any", SimpleNamespace(_supervisor_ref=_Supervisor({"collector": spec}))
        )
        await agent.on_start()

        await agent.deploy_program(SHELLS_OUT, trusted=True)
        await shut_down(agent)
        rebuilt = await spec.factory()

        assert (rebuilt._code, rebuilt._trusted) == (SHELLS_OUT, True)


class _Spec:
    def __init__(self, factory: Any) -> None:
        self.factory = factory


class _Supervisor:
    def __init__(self, specs: dict[str, _Spec]) -> None:
        self._specs = specs


# ── The chat ──────────────────────────────────────────────────────────────


class TestTheCommands:
    async def test_versions_lists_them_newest_first_and_marks_the_one_running(self) -> None:
        fake = FakeMain(entry())
        main = main_over(fake)
        repair(main.code_versions, fake, error="boom")

        reply = await agent_cmds.agent_versions(CommandContext(actor=main), "collector")

        lines = reply.splitlines()
        assert lines[1].startswith("▶ v2  repair")
        assert "after: boom" in lines[1]
        assert lines[2].startswith("  v1  spawn")

    async def test_rollback_deploys_the_version_before(self) -> None:
        fake = FakeMain(entry())
        main = main_over(fake)
        repair(main.code_versions, fake)

        reply = await agent_cmds.rollback_agent_code(CommandContext(actor=main), "collector")

        assert "on version 1" in reply
        assert fake.entries[ID]["code"] == SPAWNED

    async def test_rollback_fresh_starts_it_again(self) -> None:
        fake = FakeMain(entry())
        main = main_over(fake)
        repair(main.code_versions, fake)

        reply = await agent_cmds.rollback_agent_code(
            CommandContext(actor=main), "collector --fresh"
        )

        assert "started afresh on version 1" in reply

    async def test_rollback_to_a_named_version(self) -> None:
        fake = FakeMain(entry())
        main = main_over(fake)
        repair(main.code_versions, fake)

        reply = await agent_cmds.rollback_agent_code(CommandContext(actor=main), "collector v1")

        assert "on version 1" in reply

    @pytest.mark.parametrize(
        ("argument", "said"),
        [
            ("", "Usage"),
            ("collector seven", "Usage"),
            ("collector 9", "keeps no version 9"),
            ("collector", "no earlier version"),
            ("ghost", "no program"),
        ],
    )
    async def test_rollback_refuses_in_its_own_words(self, argument: str, said: str) -> None:
        main = main_over(FakeMain(entry()))

        reply = await agent_cmds.rollback_agent_code(CommandContext(actor=main), argument)

        assert said in reply

    async def test_an_agent_with_no_program_has_no_versions(self) -> None:
        main = main_over(FakeMain(entry("llm", code="")))

        reply = await agent_cmds.agent_versions(CommandContext(actor=main), "llm")

        assert "only a generated agent has versions" in reply


# ── The dashboard's routes ────────────────────────────────────────────────


@pytest.fixture(name="fake")
def fake_fixture(monkeypatch: pytest.MonkeyPatch) -> FakeMain:
    fake = FakeMain(entry(), entry("remote", node="rpi"))
    main = main_over(fake)
    monkeypatch.setattr(runtime, "registry", _Registry(main))
    return fake


@pytest.fixture(name="client")
async def client_fixture() -> AsyncIterator[TestClient[web.Request, web.Application]]:
    client = TestClient(TestServer(build_app()))
    await client.start_server()
    yield client
    await client.close()


class TestTheRoutes:
    async def test_the_listing(self, fake: FakeMain, client: TestClient[Any, Any]) -> None:
        response = await client.get("/api/code-versions")

        assert response.status == 200
        names = [row["name"] for row in (await response.json())["agents"]]
        assert names == ["collector", "remote"]

    async def test_one_history_has_every_program(
        self, fake: FakeMain, client: TestClient[Any, Any]
    ) -> None:
        versions = versions_of(fake)
        repair(versions, fake, error="boom")

        response = await client.get("/api/actors/" + ID + "/code-versions")

        body = await response.json()
        assert response.status == 200
        assert body["agent"]["name"] == "collector"
        assert [(v["version"], v["code"], v["outcome"]) for v in body["versions"]] == [
            (1, SPAWNED, FAILED),
            (2, REPAIRED, RUNNING),
        ]
        assert body["active"]["version"] == 2

    async def test_an_agent_is_found_by_its_name(
        self, fake: FakeMain, client: TestClient[Any, Any]
    ) -> None:
        response = await client.get("/api/actors/remote/code-versions")

        assert (await response.json())["agent"]["node"] == "rpi"

    async def test_a_deploy_says_who_and_why(
        self, fake: FakeMain, client: TestClient[Any, Any]
    ) -> None:
        repair(versions_of(fake), fake)

        response = await client.post(
            "/api/actors/" + ID + "/code-versions/1/deploy", json={"reason": "worse"}
        )

        body = await response.json()
        assert response.status == 200
        assert body["deployed"] is True
        assert (body["active"]["version"], body["active"]["by"], body["active"]["reason"]) == (
            1,
            "dashboard",
            "worse",
        )
        assert fake.entries[ID]["code"] == SPAWNED

    async def test_a_rollback(self, fake: FakeMain, client: TestClient[Any, Any]) -> None:
        repair(versions_of(fake), fake)

        response = await client.post("/api/actors/" + ID + "/code-versions/rollback")

        assert response.status == 200
        assert (await response.json())["active"]["version"] == 1

    @pytest.mark.parametrize(
        ("method", "path", "status"),
        [
            ("get", "/api/actors/ghost/code-versions", 404),
            ("post", "/api/actors/" + ID + "/code-versions/9/deploy", 404),
            ("post", "/api/actors/" + ID + "/code-versions/1/deploy", 409),
            ("post", "/api/actors/" + ID + "/code-versions/x/deploy", 400),
            ("post", "/api/actors/" + ID + "/code-versions/rollback", 409),
        ],
    )
    async def test_refusals(
        self,
        fake: FakeMain,
        client: TestClient[Any, Any],
        method: str,
        path: str,
        status: int,
    ) -> None:
        response = await getattr(client, method)(path)

        assert response.status == status
        assert "error" in await response.json()

    async def test_a_deploy_can_ask_to_start_afresh(
        self, fake: FakeMain, client: TestClient[Any, Any]
    ) -> None:
        repair(versions_of(fake), fake)

        response = await client.post(
            "/api/actors/" + ID + "/code-versions/1/deploy", json={"keep_state": False}
        )

        body = await response.json()
        assert response.status == 200
        assert "started afresh" in body["message"]

    async def test_keep_state_that_is_not_a_boolean_is_refused(
        self, fake: FakeMain, client: TestClient[Any, Any]
    ) -> None:
        repair(versions_of(fake), fake)

        response = await client.post(
            "/api/actors/" + ID + "/code-versions/1/deploy", json={"keep_state": "no"}
        )

        assert response.status == 400

    async def test_a_reason_that_is_not_text_is_refused(
        self, fake: FakeMain, client: TestClient[Any, Any]
    ) -> None:
        repair(versions_of(fake), fake)

        response = await client.post(
            "/api/actors/" + ID + "/code-versions/1/deploy", json={"reason": 7}
        )

        assert response.status == 400

    async def test_without_main_there_is_nothing_to_serve(
        self, monkeypatch: pytest.MonkeyPatch, client: TestClient[Any, Any]
    ) -> None:
        monkeypatch.setattr(runtime, "registry", None)

        assert (await client.get("/api/code-versions")).status == 503
