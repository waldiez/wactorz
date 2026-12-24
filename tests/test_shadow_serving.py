# SPDX-License-Identifier: Apache-2.0
"""A model's shadow version runs beside the served one, and the trial is compared and recorded.

A function agent serving a model by its bare name takes the version the
``shadow`` pointer names, runs it after the active one on each message with a
view of the actor that reads the shadow version, publishes under ``shadow/``
and never writes the agent's state, and keeps one pair per message. A pass is
skipped, never queued, while the previous one runs. Main starts and ends the
trial in the serving agents when the pointer moves, compares the pairs when it
ends, and writes the outcome; the routes show the comparison and the outcomes.
``docs/design/model-pointers.md`` ("Shadow serving") is the decision these pin.
"""

import asyncio
import dataclasses
import json
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import wactorz
from wactorz.agents import shadow_serving as agent_side
from wactorz.agents.function_agent import FunctionAgent, spec_of
from wactorz.agents.main import shadow_serving as main_side
from wactorz.agents.main.hosts import SwapHost
from wactorz.agents.main.shadow_serving import ShadowServing
from wactorz.agents.main.spawn_registry import SpawnRegistry
from wactorz.core import models
from wactorz.core.actor import ActorState
from wactorz.core.artifacts import ArtifactError, ArtifactStore, pinned
from wactorz.core.judgement import declared
from wactorz.core.labels import Labels
from wactorz.core.paths import resolve_state_dir
from wactorz.core.persistence import WactorzDB
from wactorz.core.provenance import OUTCOME, Provenance
from wactorz.core.shadow_trial import (
    CLEARED,
    PROMOTED,
    compare,
    judgement_of_trial,
    outcomes_of,
    record_outcome,
    series,
)
from wactorz.data import data_root, parquet
from wactorz.data.files import hour_start
from wactorz.data.parquet import Writer, frame
from wactorz.monitoring import model_metrics
from wactorz.web import api_models, runtime
from wactorz.web.app import build_app

T0 = 1_760_000_000.0
#: How far into its hour the fixture's trial starts. The recorder files every hour apart, and the
#: pairs a test writes from the trial's start, seconds apart, must share a file for the checks that
#: count the files read: half an hour leaves room on both sides.
MID_HOUR = 1800.0

# ── The store ─────────────────────────────────────────────────────────────────


@pytest.fixture(name="state")
def state_fixture() -> Path:
    """The state directory every test runs with (the conftest points it at a temp directory)."""
    return Path(resolve_state_dir())


@pytest.fixture(name="store")
def store_fixture(state: Path, tmp_path: Path) -> ArtifactStore:
    """``imu`` in two versions of raw bytes: v1 active, v2 on trial as shadow.

    The trial began in the middle of the hour before this one: in the past, as a trial that is
    checked has, and far from the hour's edges, wherever the clock is when the test runs.
    """
    store = ArtifactStore.in_state_dir(state)
    for version in (1, 2):
        weights = tmp_path / f"imu-{version}.bin"
        weights.write_bytes(f"imu weights {version}".encode())
        store.add(weights, "imu", format_name="raw", metadata={"k_sigma": 7 - version})
    began = hour_start(time.time()) - 3600.0 + MID_HOUR
    with pytest.MonkeyPatch.context() as clock:
        clock.setattr(time, "time", lambda: began)
        store.move("active", "imu:1", by="test")
        store.move("shadow", "imu:2", by="dashboard", reason="trying it")
    return store


@pytest.fixture(name="db")
def db_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[WactorzDB]:
    with WactorzDB(tmp_path / "db" / "wactorz.db") as database:
        monkeypatch.setattr(main_side, "get_db", lambda: database)
        monkeypatch.setattr(api_models, "get_db", lambda: database)
        yield database


@pytest.fixture(name="graph")
def graph_fixture(db: WactorzDB) -> Provenance:
    return Provenance(db)


def pairs_of(state: Path, name: str = "imu") -> list[dict[str, Any]]:
    return frame(data_root(state), f"shadow/{name}", 0, 4_000_000_000).to_pylist()


# ── The function agent ────────────────────────────────────────────────────────


@pytest.fixture(name="published")
def published_fixture(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    """Every MQTT publish any function agent makes, by topic."""
    seen: list[tuple[str, Any]] = []

    async def record(self: Any, topic: str, payload: Any, **_kwargs: Any) -> None:
        seen.append((topic, payload))

    monkeypatch.setattr(FunctionAgent, "_mqtt_publish", record)
    return seen


@wactorz.agent(
    name="imu-anomaly",
    subscribes="sensors/imu/#",
    publishes="anomalies/imu",
    models={"model": "imu"},
)
async def detect(reading: dict[str, Any], me: wactorz.FunctionAgent) -> dict[str, Any] | None:
    """Score a reading with whatever version ``me`` holds; remember the version that saw it."""
    weights = await me.load_model("model")
    version = int(weights.decode().split()[-1])
    me.persist("last_version", version)
    if version == 2 and reading.get("slow"):
        await asyncio.sleep(0.05)
    score = float(reading["x"]) * version
    if score < 0:
        return None
    await me.publish("custom/scores", {"score": score})
    return {"score": score, "version": version}


def _topics(published: list[tuple[str, Any]], topic: str) -> list[Any]:
    return [payload for t, payload in published if t == topic]


async def _settled(agent: FunctionAgent) -> None:
    """Wait for the shadow pass the last message started, if any."""
    for _ in range(200):
        if not agent._shadow_busy and not any(
            t.get_name() == f"{agent.name}:shadow" and not t.done() for t in agent._tasks
        ):
            return
        await asyncio.sleep(0.005)
    pytest.fail("the shadow pass never finished")


@pytest.fixture(name="agent")
async def agent_fixture(
    store: ArtifactStore, tmp_path: Path, published: list[tuple[str, Any]]
) -> AsyncIterator[FunctionAgent]:
    spec = spec_of(detect)
    assert spec is not None
    built = spec.build(persistence_dir=str(tmp_path / "agents"))
    built.state = ActorState.RUNNING
    await built._resolve_models()
    await built._resolve_shadows()
    yield built
    await built.on_stop()
    for task in built._tasks:
        task.cancel()


class TestTheShadowPass:
    async def test_the_shadow_version_answers_after_the_active_one(
        self, agent: FunctionAgent, published: list[tuple[str, Any]], state: Path
    ) -> None:
        assert agent.shadow["model"]["version"] == 2

        await agent._on_message({"x": 3, "ts": T0}, "sensors/imu/#")
        await _settled(agent)

        assert _topics(published, "anomalies/imu") == [{"score": 3.0, "version": 1}]
        assert _topics(published, "shadow/anomalies/imu") == [{"score": 6.0, "version": 2}]
        assert _topics(published, "custom/scores") == [{"score": 3.0}]
        assert _topics(published, "shadow/custom/scores") == [{"score": 6.0}]
        assert agent.shadow_passes == 1

    async def test_the_trial_never_writes_the_agents_memory(self, agent: FunctionAgent) -> None:
        await agent._on_message({"x": 3, "ts": T0}, "sensors/imu/#")
        await _settled(agent)

        assert agent.recall("last_version") == 1

    async def test_one_pair_per_message_is_kept_in_event_time(
        self, agent: FunctionAgent, state: Path
    ) -> None:
        await agent._on_message({"x": 3, "ts": T0, "device": "left-wrist"}, "sensors/imu/#")
        await _settled(agent)
        await agent._on_message({"x": -1, "ts": T0 + 1}, "sensors/imu/#")
        await _settled(agent)
        await agent._pairs["imu"].flush()

        rows = pairs_of(state)

        assert [(r["ts"], r["source"]) for r in rows] == [
            (T0, "left-wrist"),
            (T0 + 1, "sensors/imu/#"),
        ]
        assert (rows[0]["active_version"], rows[0]["shadow_version"]) == (1.0, 2.0)
        assert json.loads(rows[0]["active_output"]) == {"score": 3.0, "version": 1}
        assert json.loads(rows[0]["shadow_output"]) == {"score": 6.0, "version": 2}
        assert rows[1]["active_output"] is None and rows[1]["shadow_output"] is None
        assert rows[0]["active_ms"] >= 0 and rows[0]["shadow_ms"] >= 0
        assert rows[0]["time_source"] == "payload"

    async def test_a_pass_is_skipped_not_queued_while_the_last_one_runs(
        self, agent: FunctionAgent, published: list[tuple[str, Any]]
    ) -> None:
        await agent._on_message({"x": 1, "slow": True}, "sensors/imu/#")
        await agent._on_message({"x": 2}, "sensors/imu/#")
        await _settled(agent)

        assert len(_topics(published, "anomalies/imu")) == 2
        assert len(_topics(published, "shadow/anomalies/imu")) == 1
        assert (agent.shadow_passes, agent.shadow_skipped) == (1, 1)

    async def test_clearing_the_shadow_ends_the_trial(
        self, agent: FunctionAgent, published: list[tuple[str, Any]]
    ) -> None:
        await agent.swap_shadow("model", None)
        await agent._on_message({"x": 3}, "sensors/imu/#")
        await _settled(agent)

        assert agent.shadow == {}
        assert _topics(published, "shadow/anomalies/imu") == []
        assert agent._pairs == {}
        assert any("no longer trying imu:2" in p.get("message", "") for _, p in published)

    async def test_moving_the_shadow_to_another_version_writes_the_firsts_pairs(
        self, agent: FunctionAgent, store: ArtifactStore, state: Path, tmp_path: Path
    ) -> None:
        """The first trial's outcome is read from the disk when the pointer moves on."""
        weights = tmp_path / "imu-3.bin"
        weights.write_bytes(b"imu weights 3")
        third = store.add(weights, "imu", format_name="raw")
        await agent._on_message({"x": 3, "ts": T0}, "sensors/imu/#")
        await _settled(agent)
        assert pairs_of(state) == []

        entry = pinned(third)
        await agent.swap_shadow("model", {**entry, "path": str(store.readable_path(entry))})

        assert [pair["shadow_version"] for pair in pairs_of(state)] == [2]
        assert agent.shadow["model"]["version"] == 3

    async def test_a_shadow_that_will_not_load_leaves_the_trial_as_it_was(
        self, agent: FunctionAgent, store: ArtifactStore
    ) -> None:
        await agent.load_model("model")
        gone = {**pinned(store.resolve("imu:2")), "path": str(store.root / "nowhere.bin")}

        with pytest.raises(FileNotFoundError):
            await agent.swap_shadow("model", gone)

        assert agent.shadow["model"]["path"] != gone["path"]

    async def test_a_shadow_that_is_the_version_served_is_no_trial(
        self, store: ArtifactStore, tmp_path: Path, published: list[tuple[str, Any]]
    ) -> None:
        # With no version active the newest, v2, is served, and it is the shadow too.
        store.clear("active", "imu", by="test")
        spec = spec_of(detect)
        assert spec is not None
        agent = spec.build(persistence_dir=str(tmp_path / "agents"))
        await agent._resolve_models()
        await agent._resolve_shadows()

        await agent._on_message({"x": 3}, "sensors/imu/#")

        assert agent.artifacts["model"]["version"] == 2
        assert agent.shadow == {}
        assert _topics(published, "shadow/anomalies/imu") == []

    async def test_moving_active_off_the_shadow_starts_its_trial(
        self, store: ArtifactStore, tmp_path: Path
    ) -> None:
        store.clear("active", "imu", by="test")
        spec = spec_of(detect)
        assert spec is not None
        agent = spec.build(persistence_dir=str(tmp_path / "agents"))
        await agent._resolve_models()
        await agent._resolve_shadows()
        assert agent.shadow == {}
        store.move("active", "imu:1", by="test")
        older = store.pin("imu:active")

        # What hot swap does when `active` moves: the agent now serves v1.
        await agent.swap_model("model", {**older, "path": str(store.readable_path(older))})

        assert agent.artifacts["model"]["version"] == 1
        assert agent.shadow["model"]["version"] == 2

    async def test_moving_active_onto_the_shadow_ends_its_trial(
        self, agent: FunctionAgent, store: ArtifactStore
    ) -> None:
        assert agent.shadow["model"]["version"] == 2
        store.move("active", "imu:2", by="test")
        newer = store.pin("imu:active")

        await agent.swap_model("model", {**newer, "path": str(store.readable_path(newer))})

        assert agent.artifacts["model"]["version"] == 2
        assert agent.shadow == {}

    async def test_a_shadow_that_will_not_load_leaves_the_version_served_swapped(
        self,
        store: ArtifactStore,
        tmp_path: Path,
        published: list[tuple[str, Any]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        store.clear("active", "imu", by="test")
        spec = spec_of(detect)
        assert spec is not None
        agent = spec.build(persistence_dir=str(tmp_path / "agents"))
        await agent._resolve_models()
        await agent.load_model("model")
        gone = {**pinned(store.resolve("imu:2")), "path": str(store.root / "nowhere.bin")}
        monkeypatch.setattr(models, "resolve_shadow", lambda _entry, _state_dir: gone)
        store.move("active", "imu:1", by="test")
        older = store.pin("imu:active")

        # Hot swap reads a raise as "kept the old version"; v1 is served, so none may escape.
        await agent.swap_model("model", {**older, "path": str(store.readable_path(older))})

        assert agent.artifacts["model"]["version"] == 1
        assert agent.shadow == {}
        assert any("no shadow for model" in p.get("message", "") for _, p in published)

    async def test_being_handed_the_version_served_ends_the_trial(
        self, agent: FunctionAgent, store: ArtifactStore
    ) -> None:
        served = agent.artifacts["model"]
        assert agent.shadow["model"]["version"] == 2

        await agent.swap_shadow("model", served)

        assert agent.shadow == {}

    async def test_without_a_shadow_pointer_there_is_no_pass(
        self, store: ArtifactStore, tmp_path: Path, published: list[tuple[str, Any]]
    ) -> None:
        store.clear("shadow", "imu", by="test")
        spec = spec_of(detect)
        assert spec is not None
        agent = spec.build(persistence_dir=str(tmp_path / "agents"))
        await agent._resolve_models()
        await agent._resolve_shadows()

        await agent._on_message({"x": 3}, "sensors/imu/#")

        assert agent.shadow == {}
        assert _topics(published, "shadow/anomalies/imu") == []

    async def test_an_agent_on_a_node_runs_no_shadow_yet(
        self, store: ArtifactStore, tmp_path: Path
    ) -> None:
        spec = spec_of(detect)
        assert spec is not None
        agent = spec.build(persistence_dir=str(tmp_path / "agents"))
        agent._node = "rpi"
        await agent._resolve_models()

        await agent._resolve_shadows()

        assert agent.shadow == {}

    async def test_a_failing_shadow_pass_is_a_pair_with_the_error(
        self, store: ArtifactStore, tmp_path: Path, published: list[tuple[str, Any]], state: Path
    ) -> None:
        @wactorz.agent(name="fragile", subscribes="s/#", publishes="out", models={"model": "imu"})
        async def fragile(reading: dict[str, Any], me: wactorz.FunctionAgent) -> dict[str, Any]:
            if me.artifacts["model"]["version"] == 2:
                raise RuntimeError("v2 cannot read this")
            return {"ok": True}

        spec = spec_of(fragile)
        assert spec is not None
        agent = spec.build(persistence_dir=str(tmp_path / "agents"))
        agent.state = ActorState.RUNNING
        await agent._resolve_models()
        await agent._resolve_shadows()
        try:
            await agent._on_message({"x": 1, "ts": T0}, "s/#")
            await _settled(agent)
            await agent._pairs["imu"].flush()
        finally:
            await agent.on_stop()

        (row,) = pairs_of(state)
        assert row["shadow_error"] == "RuntimeError: v2 cannot read this"
        assert row["shadow_output"] is None
        assert _topics(published, "out") == [{"ok": True}]


class TestWhatTheShadowSees:
    async def test_the_view_reads_the_shadow_and_reaches_the_actor_for_the_rest(
        self, agent: FunctionAgent, store: ArtifactStore
    ) -> None:
        view = agent_side.ShadowView(agent)

        assert view.artifacts["model"]["version"] == 2
        assert view.artifacts["model"]["metadata"] == {"k_sigma": 5}
        assert agent.artifacts["model"]["metadata"] == {"k_sigma": 6}
        assert view.artifact_path("model") == agent.shadow["model"]["path"]
        assert await view.load_model("model") == b"imu weights 2"
        assert await agent.load_model("model") == b"imu weights 1"
        assert view.name == agent.name
        assert view.options is agent.options

    async def test_what_the_served_pass_sends_or_writes_is_withheld_from_the_shadow_pass(
        self, agent: FunctionAgent, published: list[tuple[str, Any]], state: Path
    ) -> None:
        """A served function with side effects has them once per input, not once more from the trial."""
        sent: list[Any] = []
        labelled: list[Any] = []

        async def send(target: str, msg_type: Any, payload: Any = None) -> bool:
            sent.append((target, payload))
            return True

        async def label(source: str, value: str, **kwargs: Any) -> None:
            labelled.append((source, value))

        agent.send = send  # type: ignore[method-assign]
        agent.label = label  # type: ignore[method-assign,assignment]

        async def alarm(reading: dict[str, Any], me: Any) -> dict[str, Any]:
            await me.notify_user(f"x is {reading['x']}")
            await me.send("pager", "task", {"x": reading["x"]})
            await me.broadcast("task", {"x": reading["x"]})
            await me.label("left-wrist", "fault", start=reading["ts"])
            me.persist("seen", reading["x"])
            return {"score": float(reading["x"])}

        agent.spec = dataclasses.replace(agent.spec, fn=alarm)

        await agent._on_message({"x": 3, "ts": T0}, "sensors/imu/#")
        await _settled(agent)

        chat = [payload["content"] for topic, payload in published if topic.endswith("/chat")]
        assert chat == ["x is 3"]
        assert sent == [("pager", {"x": 3})] and labelled == [("left-wrist", "fault")]
        assert agent.shadow_passes == 1 and agent.shadow_withheld == 5
        await agent.on_stop()
        (pair,) = pairs_of(state)
        assert pair["shadow_error"] is None and pair["shadow_output"] == pair["active_output"]

    @pytest.mark.parametrize(
        "name",
        ["ask_operator", "ask", "spawn", "subscribe", "stop", "close_question", "_mqtt_publish"],
    )
    async def test_the_view_refuses_what_it_is_not_told_it_may_use(
        self, agent: FunctionAgent, name: str
    ) -> None:
        """An allow-list: what the actor can do is refused unless the view names it."""
        assert hasattr(agent, name)
        view = agent_side.ShadowView(agent)

        with pytest.raises(agent_side.ShadowPassError, match=name):
            getattr(view, name)

    async def test_what_a_subclass_adds_is_its_own_and_the_shadow_pass_reads_it(
        self, store: ArtifactStore, tmp_path: Path, published: list[tuple[str, Any]], state: Path
    ) -> None:
        """A library agent keeps its state on itself, some of it set before the actor's own."""

        async def score(reading: dict[str, Any], me: Any) -> dict[str, Any]:
            version = int(me.artifacts["model"]["version"])
            me.seen[version] = me.seen.get(version, 0) + 1
            return {"score": me.scaled(reading["x"]), "source": me.source}

        class Scorer(FunctionAgent):
            LABEL = "scorer"

            def __init__(self, **options: Any) -> None:
                self.source = "left-wrist"
                self.seen: dict[int, int] = {}
                spec = spec_of(detect)
                assert spec is not None
                super().__init__(dataclasses.replace(spec, fn=score), **options)
                self.gain = 2.0

            def scaled(self, x: float) -> float:
                return float(x) * self.gain

            async def notify_user(self, text: str, **kwargs: Any) -> str:
                return await super().notify_user(text, **kwargs)

        agent = Scorer(persistence_dir=str(tmp_path / "agents"))
        agent.state = ActorState.RUNNING
        await agent._resolve_models()
        await agent._resolve_shadows()
        view = agent_side.ShadowView(agent)

        await agent._on_message({"x": 3, "ts": T0}, "sensors/imu/#")
        await _settled(agent)
        await agent.on_stop()

        (pair,) = pairs_of(state)
        assert pair["shadow_error"] is None and pair["shadow_output"] == pair["active_output"]
        assert agent.seen == {1: 1, 2: 1}
        assert (view.LABEL, view.gain, view.source) == ("scorer", 2.0, "left-wrist")
        # What the actor has stays the view's to answer for, overridden or not.
        await view.notify_user("x")
        assert view.withheld == ["notify_user"]
        assert [t for t, _ in published if t.endswith("/chat")] == []
        for name in ("spawn", "state", "_tasks", "_seen"):
            with pytest.raises(agent_side.ShadowPassError):
                getattr(view, name)
        with pytest.raises(AttributeError, match="nothing_by_this_name"):
            _ = view.nothing_by_this_name

    def test_every_call_the_view_lets_through_is_one_the_actor_has(
        self, agent: FunctionAgent
    ) -> None:
        assert [name for name in sorted(agent_side.READS) if not hasattr(agent, name)] == []

    async def test_a_function_that_asks_on_the_shadow_pass_is_a_pair_with_the_error(
        self, agent: FunctionAgent, published: list[tuple[str, Any]], state: Path
    ) -> None:
        async def asks(reading: dict[str, Any], me: Any) -> dict[str, Any]:
            if isinstance(me, agent_side.ShadowView):
                await me.ask_operator("Is this a fault?", options=["Yes", "No"])
            return {"score": 1.0}

        agent.spec = dataclasses.replace(agent.spec, fn=asks)

        await agent._on_message({"x": 3, "ts": T0}, "sensors/imu/#")
        await _settled(agent)
        await agent.on_stop()

        (pair,) = pairs_of(state)
        assert pair["shadow_error"].startswith(
            "ShadowPassError: a shadow pass cannot use 'ask_operator'"
        )
        assert [t for t, _ in published if t.endswith("/chat")] == []

    def test_an_input_hashes_the_same_whatever_its_key_order(self) -> None:
        assert agent_side.input_sha256({"a": 1, "b": 2}) == agent_side.input_sha256(
            {"b": 2, "a": 1}
        )


# ── Main's side ───────────────────────────────────────────────────────────────


class _Serving:
    """A function agent on main, as the trial reaches it."""

    def __init__(self, name: str, entry: dict[str, Any]) -> None:
        self.name = name
        self.artifacts = {"model": dict(entry)}
        self.swaps: list[tuple[str, dict[str, Any] | None]] = []

    async def swap_shadow(self, key: str, entry: dict[str, Any] | None) -> None:
        self.swaps.append((key, None if entry is None else dict(entry)))


class _Plain:
    """An agent with models but no shadow of its own: a dynamic agent."""

    name = "plain"

    def __init__(self, entry: dict[str, Any]) -> None:
        self.artifacts = {"model": dict(entry)}


class _Registry:
    def __init__(self) -> None:
        self.running: list[Any] = []

    def all_actors(self) -> list[Any]:
        return list(self.running)

    def find_by_name(self, name: str) -> Any:
        return next((a for a in self.running if a.name == name), None)


class _Host:
    def __init__(self) -> None:
        self.name = "main"
        self.actor_id = "main-id"
        self.state = ActorState.RUNNING
        self._mqtt_broker = "localhost"
        self._mqtt_port = 1883
        self._registry = _Registry()
        self.published: list[tuple[str, Any]] = []

    def _get_spawn_registry(self) -> SpawnRegistry:
        return SpawnRegistry.from_names({})

    def _save_to_spawn_registry(self, config: dict[str, Any]) -> None:
        pass

    async def _update_node_desired_state(
        self, node: str, new_config: dict[str, Any] | None = None, remove_name: str | None = None
    ) -> None:
        pass

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = False, qos: int = 0
    ) -> None:
        self.published.append((topic, payload))

    def feed(self) -> list[str]:
        return [
            p["message"]
            for t, p in self.published
            if t == "agents/main-id/logs" and p.get("type") == "model"
        ]


@pytest.fixture(name="host")
def host_fixture() -> _Host:
    return _Host()


@pytest.fixture(name="serving")
def serving_fixture(host: _Host, store: ArtifactStore) -> _Serving:
    actor = _Serving("imu-anomaly", {**pinned(store.resolve("imu:1")), "follows": "active"})
    host._registry.running.append(actor)
    host._registry.running.append(_Plain({**pinned(store.resolve("imu:1")), "follows": "active"}))
    return actor


@pytest.fixture(name="later")
def later_fixture(store: ArtifactStore, monkeypatch: pytest.MonkeyPatch) -> float:
    """``now`` as main and the routes read it: well after the trial's pairs, which are seconds apart."""
    shadow = store.pointer("imu", "shadow")
    assert shadow is not None
    now = shadow.moved_at + 100
    monkeypatch.setattr(main_side, "time", SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(api_models, "time", SimpleNamespace(time=lambda: now))
    return now


@pytest.fixture(name="trials")
def trials_fixture(host: _Host) -> ShadowServing:
    # The fake declares what the service reads; it stands in for MainActor.
    return ShadowServing(cast("SwapHost", host))


def _pairs(state: Path, since: float, count: int, *, events_from: float | None = None) -> None:
    """``count`` pairs of ``imu``'s trial arriving from ``since``, agreeing on all but the last.

    Their event times start at ``events_from``, for readings sent late or
    replayed; at ``since`` when unsaid, for readings that arrive as they happen.
    """
    writer = Writer(data_root(state), "shadow/imu")
    events = since if events_from is None else events_from
    for i in range(count):
        same = i < count - 1
        writer.append(
            {
                "ts": events + i,
                "arrived": since + i,
                "time_source": "payload",
                "input_sha256": "a" * 64,
                "source": "left-wrist",
                "active_version": 1,
                "shadow_version": 2,
                "active_output": json.dumps({"score": 1.0}),
                "shadow_output": json.dumps({"score": 1.0 if same else 3.0}),
                "active_ms": 1.0,
                "shadow_ms": 2.0,
                "shadow_error": None,
            }
        )
    writer.flush()


class TestMainStartsAndEndsTheTrial:
    async def test_a_set_pointer_gives_the_serving_agents_the_version(
        self, host: _Host, serving: _Serving, trials: ShadowServing, store: ArtifactStore
    ) -> None:
        now = store.pointer("imu", "shadow")

        await trials.follow([("imu", "shadow", now, None)])

        ((key, entry),) = serving.swaps
        assert key == "model"
        assert entry is not None
        assert (entry["version"], entry["follows"]) == (2, "shadow")
        assert Path(entry["path"]).read_bytes() == b"imu weights 2"

    async def test_the_active_pointer_moving_is_not_the_trials_business(
        self, serving: _Serving, trials: ShadowServing, store: ArtifactStore
    ) -> None:
        await trials.follow([("imu", "active", store.pointer("imu", "active"), None)])

        assert serving.swaps == []

    async def test_a_cleared_pointer_ends_the_trial_and_records_what_it_showed(
        self,
        later: float,
        host: _Host,
        serving: _Serving,
        trials: ShadowServing,
        store: ArtifactStore,
        graph: Provenance,
        state: Path,
    ) -> None:
        was = store.pointer("imu", "shadow")
        assert was is not None
        _pairs(state, was.moved_at, 4)
        store.clear("shadow", "imu", by="dashboard")

        await trials.follow([("imu", "shadow", None, was)])

        assert serving.swaps == [("model", None)]
        assert host.feed() == ["the trial of imu:2 ended (cleared): 4 pair(s), agreed on 75%"]
        (outcome,) = outcomes_of(graph, "imu")
        assert (outcome["ended"], outcome["shadow_version"], outcome["active_version"]) == (
            CLEARED,
            2,
            1,
        )
        assert (outcome["pairs"], outcome["agreement"]) == (4, 0.75)
        assert (outcome["since"], outcome["until"]) == (was.moved_at, later)
        assert outcome["score"]["difference_mean"] == 0.5

    async def test_moving_the_pointer_to_another_version_ends_the_first_trial(
        self,
        later: float,
        host: _Host,
        serving: _Serving,
        trials: ShadowServing,
        store: ArtifactStore,
        graph: Provenance,
        state: Path,
        tmp_path: Path,
    ) -> None:
        was = store.pointer("imu", "shadow")
        assert was is not None
        _pairs(state, was.moved_at, 4)
        weights = tmp_path / "imu-3.bin"
        weights.write_bytes(b"imu weights 3")
        store.add(weights, "imu", format_name="raw")
        # Ten seconds on: the first trial's four pairs arrived before, the second's two after.
        now = dataclasses.replace(
            store.move("shadow", "imu:3", by="dashboard"), moved_at=was.moved_at + 10
        )
        _pairs(state, now.moved_at, 2)
        model_metrics.record_trial("imu", {"agreement": 0.5})

        await trials.follow([("imu", "shadow", now, was)])

        assert [(key, entry and entry["version"]) for key, entry in serving.swaps] == [("model", 3)]
        assert host.feed() == ["the trial of imu:2 ended (cleared): 4 pair(s), agreed on 75%"]
        (outcome,) = outcomes_of(graph, "imu")
        assert (outcome["ended"], outcome["shadow_version"], outcome["active_version"]) == (
            CLEARED,
            2,
            1,
        )
        assert (outcome["since"], outcome["until"]) == (was.moved_at, now.moved_at)
        assert outcome["pairs"] == 4
        assert next(iter(model_metrics.AGREEMENT.collect())).samples == []

    async def test_a_pointer_heard_again_where_it_stands_ends_nothing(
        self,
        host: _Host,
        serving: _Serving,
        trials: ShadowServing,
        store: ArtifactStore,
        graph: Provenance,
    ) -> None:
        now = store.pointer("imu", "shadow")

        await trials.follow([("imu", "shadow", now, now)])

        assert host.feed() == [] and outcomes_of(graph, "imu") == []

    async def test_a_version_that_cannot_be_tried_still_ends_the_trial_before_it(
        self,
        later: float,
        host: _Host,
        serving: _Serving,
        trials: ShadowServing,
        store: ArtifactStore,
        graph: Provenance,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        was = store.pointer("imu", "shadow")
        assert was is not None
        now = dataclasses.replace(was, version=3, moved_at=was.moved_at + 10)

        async def gone(self: ShadowServing, name: str) -> dict[str, Any]:
            raise ArtifactError("imu:3 is gone")

        monkeypatch.setattr(ShadowServing, "_shadow_entry", gone)

        await trials.follow([("imu", "shadow", now, was)])

        assert serving.swaps == [("model", None)]
        assert host.feed()[0] == "imu:shadow cannot be tried: imu:3 is gone"
        assert [o["shadow_version"] for o in outcomes_of(graph, "imu")] == [2]

    async def test_a_check_reads_each_file_of_pairs_once_and_judges_only_what_changed(
        self,
        trials: ShadowServing,
        store: ArtifactStore,
        db: WactorzDB,
        state: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        shadow = store.pointer("imu", "shadow")
        assert shadow is not None
        opened: list[Path] = []
        judged: list[int] = []
        read, compared = parquet._read, main_side.compare

        def reading(paths: Any, *args: Any, **kwargs: Any) -> Any:
            opened.extend(paths)
            return read(paths, *args, **kwargs)

        def comparing(rows: Any, **kwargs: Any) -> dict[str, Any]:
            judged.append(len(rows))
            return compared(rows, **kwargs)

        monkeypatch.setattr(parquet, "_read", reading)
        monkeypatch.setattr(main_side, "compare", comparing)
        _pairs(state, shadow.moved_at, 4)
        now = shadow.moved_at + 100

        await trials.check_policies(now=now)
        await trials.check_policies(now=now + 60)
        assert (len(opened), judged) == (1, [4])

        _pairs(state, shadow.moved_at + 10, 2)
        await trials.check_policies(now=now + 120)
        assert (len(opened), len(set(opened)), judged) == (2, 2, [4, 6])

        # A label, or what the version is judged on, changes what the same pairs show.
        store.judge("imu:2", declared(positive=["fault"], by="cli"))
        await trials.check_policies(now=now + 180)
        Labels(db).write(source="left-wrist", start=shadow.moved_at, value="fault", actor="op")
        await trials.check_policies(now=now + 240)
        await trials.check_policies(now=now + 300)
        assert (len(opened), judged) == (2, [4, 6, 6, 6])

    def test_the_store_is_built_once_for_a_state_directory(
        self,
        trials: ShadowServing,
        store: ArtifactStore,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        first = trials.store
        assert trials.store is first

        monkeypatch.setattr(main_side, "resolve_state_dir", lambda: str(tmp_path / "elsewhere"))
        assert trials.store is not first

    async def test_the_outcome_counts_pairs_that_arrived_in_the_trial_whatever_their_event_time(
        self,
        later: float,
        trials: ShadowServing,
        store: ArtifactStore,
        graph: Provenance,
        state: Path,
    ) -> None:
        was = store.pointer("imu", "shadow")
        assert was is not None
        # A week of readings replayed during the trial, and two that arrived before it began.
        _pairs(state, was.moved_at, 4, events_from=was.moved_at - 7 * 86400)
        _pairs(state, was.moved_at - 50, 2)
        store.clear("shadow", "imu", by="dashboard")

        await trials.follow([("imu", "shadow", None, was)])

        (outcome,) = outcomes_of(graph, "imu")
        assert (outcome["pairs"], outcome["agreement"]) == (4, 0.75)

    async def test_the_outcome_is_judged_as_the_version_on_trial_declares(
        self,
        later: float,
        trials: ShadowServing,
        store: ArtifactStore,
        graph: Provenance,
        db: WactorzDB,
        state: Path,
    ) -> None:
        was = store.pointer("imu", "shadow")
        assert was is not None
        store.judge("imu:2", declared(positive=["fault"], by="cli"))
        _pairs(state, was.moved_at, 4)
        Labels(db).write(source="left-wrist", start=was.moved_at, value="fault", actor="op")
        store.clear("shadow", "imu", by="dashboard")

        await trials.follow([("imu", "shadow", None, was)])

        (outcome,) = outcomes_of(graph, "imu")
        assert outcome["labels"]["from"] == "imu:2"
        assert (outcome["labels"]["positives"], outcome["labels"]["shadow"]["recall"]) == (4, 1.0)

    async def test_without_persistence_the_trial_still_agrees_as_the_version_declares(
        self,
        later: float,
        host: _Host,
        trials: ShadowServing,
        store: ArtifactStore,
        state: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        was = store.pointer("imu", "shadow")
        assert was is not None
        # Both sides flag every pair; the last differs only in its score.
        store.judge("imu:2", declared(positive=["fault"], by="cli"))
        _pairs(state, was.moved_at, 4)
        monkeypatch.setattr(main_side, "get_db", lambda: None)
        store.clear("shadow", "imu", by="dashboard")

        await trials.follow([("imu", "shadow", None, was)])

        assert host.feed() == ["the trial of imu:2 ended (cleared): 4 pair(s), agreed on 100%"]

    async def test_an_outcome_that_cannot_be_judged_is_still_compared(
        self,
        later: float,
        trials: ShadowServing,
        store: ArtifactStore,
        graph: Provenance,
        state: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        was = store.pointer("imu", "shadow")
        assert was is not None
        store.judge("imu:2", declared(positive=["fault"], by="cli"))
        _pairs(state, was.moved_at, 2)

        def broken(*_: Any, **__: Any) -> Any:
            raise RuntimeError("the labels table is locked")

        monkeypatch.setattr(main_side, "labels_for", broken)
        store.clear("shadow", "imu", by="dashboard")

        await trials.follow([("imu", "shadow", None, was)])

        (outcome,) = outcomes_of(graph, "imu")
        assert outcome["pairs"] == 2 and "labels" not in outcome

    async def test_a_promotion_ends_the_trial_as_won(
        self,
        later: float,
        host: _Host,
        serving: _Serving,
        trials: ShadowServing,
        store: ArtifactStore,
        graph: Provenance,
        state: Path,
    ) -> None:
        was = store.pointer("imu", "shadow")
        assert was is not None
        _pairs(state, was.moved_at, 2)
        store.promote("imu", by="dashboard", reason="better")

        await trials.follow([("imu", "shadow", None, was)])

        (outcome,) = outcomes_of(graph, "imu")
        assert (outcome["ended"], outcome["active_version"], outcome["by"]) == (
            PROMOTED,
            1,
            "dashboard",
        )

    async def test_the_same_ending_heard_twice_is_one_outcome(
        self, serving: _Serving, trials: ShadowServing, store: ArtifactStore, graph: Provenance
    ) -> None:
        was = store.pointer("imu", "shadow")
        store.clear("shadow", "imu", by="dashboard")

        await trials.follow([("imu", "shadow", None, was)])
        await trials.follow([("imu", "shadow", None, was)])

        assert len(graph.nodes(OUTCOME)) == 1

    async def test_a_version_that_cannot_be_pinned_is_said(
        self, host: _Host, serving: _Serving, trials: ShadowServing, store: ArtifactStore
    ) -> None:
        now = store.pointer("imu", "shadow")
        store.clear("shadow", "imu", by="test")

        await trials.follow([("imu", "shadow", now, None)])

        assert serving.swaps == []
        assert host.feed() == [f"imu:shadow cannot be tried: {_no_shadow(store)}"]


def _no_shadow(store: ArtifactStore) -> str:
    try:
        store.pin("imu:shadow")
    except Exception as exc:
        return str(exc)
    return ""


# ── The comparison ────────────────────────────────────────────────────────────


def _row(ts: float, active: Any, shadow: Any, **extra: Any) -> dict[str, Any]:
    return {
        "ts": ts,
        "active_output": None if active is None else json.dumps(active),
        "shadow_output": None if shadow is None else json.dumps(shadow),
        "active_ms": 1.0,
        "shadow_ms": 3.0,
        "active_version": 1,
        "shadow_version": 2,
        **extra,
    }


class TestTheSeries:
    def test_a_row_at_the_end_of_the_window_is_outside_it(self) -> None:
        kept = series([_row(10.0, 1, 1)], since=0.0, until=10.0, points=2)

        assert [bucket["pairs"] for bucket in kept] == [0, 0]

    def test_each_stretch_says_its_middle(self) -> None:
        kept = series([], since=0.0, until=10.0, points=2)

        assert [bucket["ts"] for bucket in kept] == [2.5, 7.5]

    @pytest.mark.parametrize(("until", "points"), [(0.0, 2), (-1.0, 2), (10.0, 0)])
    def test_an_empty_window_has_no_stretches(self, until: float, points: int) -> None:
        assert series([], since=0.0, until=until, points=points) == []

    def test_a_flag_is_not_a_latency(self) -> None:
        (bucket,) = series([_row(1.0, 1, 1, active_ms=True)], since=0.0, until=10.0, points=1)

        assert bucket["active_ms"] is None


class TestTheComparison:
    def test_agreement_scores_and_latency(self) -> None:
        rows = [
            _row(T0, {"score": 1.0}, {"score": 1.0}),
            _row(T0 + 1, None, None),
            _row(T0 + 2, {"score": 2.0}, {"score": 4.0}),
            _row(T0 + 3, None, {"score": 5.0}, shadow_error=None),
            _row(T0 + 4, {"score": 1.0}, None, shadow_error="RuntimeError: x"),
        ]

        summary = compare(rows)

        assert summary["pairs"] == 5
        assert summary["agreement"] == 0.4
        assert summary["flagged"] == {"active": 3, "shadow": 3}
        assert summary["shadow_errors"] == 1
        assert summary["score"]["difference_mean"] == 1.0
        assert summary["score"]["scored"] == 2
        assert summary["latency"]["shadow"]["mean_ms"] == 3.0
        assert summary["versions"] == {"active": [1], "shadow": [2]}
        assert summary["span"] == {"since": T0, "until": T0 + 5}
        assert compare([])["agreement"] is None
        assert compare([])["span"] is None

    def test_detectors_agree_on_flagging_whatever_else_each_output_holds(self) -> None:
        rows = [
            _row(T0, {"score": 6.1}, {"score": 7.4}),
            _row(T0 + 1, None, None),
            _row(T0 + 2, {"score": 6.0}, None),
        ]

        summary = compare(rows, judgement=declared(positive=["fault"]))

        assert summary["agreement"] == pytest.approx(2 / 3)
        assert compare(rows)["agreement"] == pytest.approx(1 / 3)

    def test_classifiers_agree_on_the_class_in_their_field(self) -> None:
        rows = [
            _row(
                T0,
                {"appliance": "kettle", "distance": 0.4},
                {"appliance": "kettle", "distance": 1.2},
            ),
            _row(T0 + 1, {"appliance": "washer"}, {"appliance": "kettle"}),
            _row(T0 + 2, {"appliance": " oven "}, {"appliance": "oven", "sure": True}),
            # Neither gave a class: alike, as neither flagging is for a detector.
            _row(T0 + 3, None, {"other": "kettle"}),
        ]

        summary = compare(rows, judgement=declared(kind="classifier", field="appliance"))

        assert summary["agreement"] == 0.75

    def test_regressors_agree_on_the_number_in_their_field(self) -> None:
        rows = [
            _row(T0, {"co2": 812.0, "spread": 4}, {"co2": "812", "spread": 9}),
            _row(T0 + 1, {"co2": 812.0}, {"co2": 813.0}),
        ]

        summary = compare(rows, judgement=declared(kind="regressor", field="co2"))

        assert summary["agreement"] == 0.5

    def test_precision_and_recall_against_the_labels(self, db: WactorzDB) -> None:
        labels = Labels(db)
        labels.write(source="left-wrist", start=T0, end=T0 + 2, value="fault", actor="op")
        labels.write(source="left-wrist", start=T0 + 2, end=T0 + 4, value="maintenance", actor="op")
        rows = [
            _row(T0, {"score": 9}, {"score": 9}),  # fault: both right
            _row(T0 + 1, None, {"score": 9}),  # fault: shadow right, active missed
            _row(T0 + 2, {"score": 9}, None),  # maintenance: active wrong, shadow right
            _row(T0 + 3, None, None),  # maintenance: both right
            _row(T0 + 10, {"score": 9}, None),  # unlabelled: left out
        ]

        summary = compare(
            rows,
            judgement=declared(positive=["fault"], source="left-wrist"),
            labels={"left-wrist": labels.effective("left-wrist")},
        )

        against = summary["labels"]
        assert (against["labelled"], against["positives"]) == (4, 2)
        assert (against["active"]["precision"], against["active"]["recall"]) == (0.5, 0.5)
        assert (against["shadow"]["precision"], against["shadow"]["recall"]) == (1.0, 1.0)

    def test_the_version_the_pairs_name_most_is_asked_first(self, store: ArtifactStore) -> None:
        store.judge("imu:1", declared(positive=["one"], by="cli"))
        store.judge("imu:2", declared(positive=["two"], by="cli"))
        rows = [{"shadow_version": 1}, {"shadow_version": 1}, {"shadow_version": 2}]

        found = judgement_of_trial(store, "imu", rows, shadow=2)

        assert found is not None and found[1] == "imu:1"
        # Pairs naming no version leave it to the pointers: the shadow given, then active.
        assert judgement_of_trial(store, "imu", [{}], shadow=2) == (
            store.resolve("imu:2").judgement,
            "imu:2",
        )
        assert judgement_of_trial(store, "imu", [{}]) == (store.resolve("imu:1").judgement, "imu:1")

    def test_an_outcome_is_about_the_model_and_written_once(self, graph: Provenance) -> None:
        summary = compare([_row(T0, {"score": 1}, {"score": 1})])
        for _ in range(2):
            record_outcome(
                graph,
                name="imu",
                shadow_version=2,
                active_version=1,
                since=T0,
                until=T0 + 60,
                ended=CLEARED,
                summary=summary,
                by="",
            )

        (outcome,) = outcomes_of(graph, "imu")
        assert (outcome["pairs"], outcome["until"], outcome["what"]) == (1, T0 + 60, "shadow_trial")


# ── The routes ────────────────────────────────────────────────────────────────


@pytest.fixture(name="client")
async def client_fixture(
    db: WactorzDB, store: ArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[TestClient[web.Request, web.Application]]:
    monkeypatch.setattr(runtime, "db", db)
    client = TestClient(TestServer(build_app()))
    await client.start_server()
    yield client
    await client.close()


class TestTheTrialRoutes:
    async def test_the_trial_so_far_is_compared_from_when_the_shadow_was_set(
        self,
        client: TestClient[web.Request, web.Application],
        later: float,
        store: ArtifactStore,
        state: Path,
    ) -> None:
        shadow = store.pointer("imu", "shadow")
        assert shadow is not None
        _pairs(state, shadow.moved_at, 3)

        body = await (await client.get("/api/models/imu/trial")).json()

        assert (body["pairs"], body["since"], body["shadow"]["version"]) == (3, shadow.moved_at, 2)
        assert body["agreement"] == pytest.approx(2 / 3)
        assert "labels" not in body

    async def test_a_declared_judgement_judges_the_trial_without_being_asked(
        self,
        client: TestClient[web.Request, web.Application],
        later: float,
        store: ArtifactStore,
        state: Path,
        db: WactorzDB,
    ) -> None:
        shadow = store.pointer("imu", "shadow")
        assert shadow is not None
        store.judge("imu:2", declared(positive=["fault"], by="cli"))
        _pairs(state, shadow.moved_at, 3)
        # Labelled under the pairs' own source: the trial finds them without a `source`.
        Labels(db).write(source="left-wrist", start=shadow.moved_at, value="fault", actor="op")

        body = await (await client.get("/api/models/imu/trial")).json()

        against = body["labels"]
        assert (against["from"], against["kind"], against["sources"]) == (
            "imu:2",
            "detector",
            ["left-wrist"],
        )
        assert (against["positives"], against["active"]["recall"]) == (3, 1.0)
        assert against["active"]["faults"]["seen"] == 1

    async def test_a_past_window_is_judged_as_the_versions_that_ran_then(
        self,
        client: TestClient[web.Request, web.Application],
        later: float,
        store: ArtifactStore,
        state: Path,
        tmp_path: Path,
        db: WactorzDB,
    ) -> None:
        was = store.pointer("imu", "shadow")
        assert was is not None
        store.judge("imu:2", declared(positive=["old-fault"], by="cli"))
        _pairs(state, was.moved_at, 3)  # imu:2's trial
        third = tmp_path / "imu-3.bin"
        third.write_bytes(b"imu weights 3")
        store.add(
            third, "imu", format_name="raw", judged_on=declared(positive=["new-fault"], by="cli")
        )
        store.clear("shadow", "imu", by="dashboard")
        store.move("shadow", "imu:3", by="dashboard")

        body = await (
            await client.get(
                "/api/models/imu/trial", params={"since": was.moved_at, "until": was.moved_at + 10}
            )
        ).json()

        assert (body["labels"]["from"], body["labels"]["positive"]) == ("imu:2", ["old-fault"])

    async def test_the_active_versions_judgement_serves_when_the_shadow_has_none(
        self,
        client: TestClient[web.Request, web.Application],
        later: float,
        store: ArtifactStore,
        state: Path,
        db: WactorzDB,
    ) -> None:
        shadow = store.pointer("imu", "shadow")
        assert shadow is not None
        store.judge("imu:1", declared(positive=["fault"], by="cli"))
        _pairs(state, shadow.moved_at, 2)

        body = await (await client.get("/api/models/imu/trial")).json()

        assert body["labels"]["from"] == "imu:1"
        assert body["labels"]["unlabelled"] == 2

    async def test_a_named_source_replaces_the_declared_one(
        self,
        client: TestClient[web.Request, web.Application],
        later: float,
        store: ArtifactStore,
        state: Path,
        db: WactorzDB,
    ) -> None:
        shadow = store.pointer("imu", "shadow")
        assert shadow is not None
        store.judge("imu:2", declared(positive=["fault"], by="cli"))
        _pairs(state, shadow.moved_at, 2)
        Labels(db).write(source="line-3", start=shadow.moved_at, value="fault", actor="op")

        body = await (await client.get("/api/models/imu/trial", params={"source": "line-3"})).json()

        assert (body["source"], body["labels"]["sources"]) == ("line-3", ["line-3"])
        assert body["labels"]["judged_on"]["positive"] == ["fault"]

    async def test_positive_values_that_are_not_labels_are_refused(
        self, client: TestClient[web.Request, web.Application], later: float, store: ArtifactStore
    ) -> None:
        answer = await client.get("/api/models/imu/trial", params={"positive": "x" * 65})

        assert answer.status == 400
        assert "is not a label value" in (await answer.json())["error"]

    async def test_without_persistence_a_declared_judgement_says_why_it_is_missing(
        self,
        later: float,
        store: ArtifactStore,
        state: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        shadow = store.pointer("imu", "shadow")
        assert shadow is not None
        store.judge("imu:2", declared(positive=["fault"], by="cli"))
        _pairs(state, shadow.moved_at, 2)
        monkeypatch.setattr(runtime, "db", None)
        monkeypatch.setattr(api_models, "get_db", lambda: None)
        client = TestClient(TestServer(build_app()))
        await client.start_server()
        try:
            body = await (await client.get("/api/models/imu/trial")).json()
            asked = await client.get("/api/models/imu/trial", params={"positive": "fault"})
        finally:
            await client.close()

        assert "labels" not in body
        assert body["labels_unavailable"] == "persistence is not running, so no labels can be read"
        assert asked.status == 503

    async def test_labels_are_joined_when_a_source_and_its_positive_values_are_named(
        self,
        client: TestClient[web.Request, web.Application],
        later: float,
        store: ArtifactStore,
        state: Path,
        db: WactorzDB,
    ) -> None:
        shadow = store.pointer("imu", "shadow")
        assert shadow is not None
        _pairs(state, shadow.moved_at, 3)
        Labels(db).write(source="left-wrist", start=shadow.moved_at, value="fault", actor="op")

        body = await (
            await client.get(
                "/api/models/imu/trial", params={"source": "left-wrist", "positive": "fault"}
            )
        ).json()

        assert body["labels"]["positives"] == 3
        assert body["labels"]["active"]["recall"] == 1.0

    async def test_pairs_count_by_when_they_arrived_not_by_their_event_time(
        self,
        client: TestClient[web.Request, web.Application],
        later: float,
        store: ArtifactStore,
        state: Path,
    ) -> None:
        shadow = store.pointer("imu", "shadow")
        assert shadow is not None
        # Sent late or replayed: arrived during the trial, with event times from a week before it.
        _pairs(state, shadow.moved_at, 3, events_from=shadow.moved_at - 7 * 86400)
        # Arrived before the trial began, with event times inside it (a device clock ahead).
        _pairs(state, shadow.moved_at - 50, 2, events_from=shadow.moved_at + 10)

        body = await (await client.get("/api/models/imu/trial")).json()

        assert (body["pairs"], body["since"]) == (3, shadow.moved_at)
        assert body["agreement"] == pytest.approx(2 / 3)

    async def test_labels_are_matched_on_the_event_time_of_late_pairs(
        self,
        client: TestClient[web.Request, web.Application],
        later: float,
        store: ArtifactStore,
        state: Path,
        db: WactorzDB,
    ) -> None:
        shadow = store.pointer("imu", "shadow")
        assert shadow is not None
        week_before = shadow.moved_at - 7 * 86400
        _pairs(state, shadow.moved_at, 3, events_from=week_before)
        # A fault that lasted the first two readings of that week, and nothing after.
        Labels(db).write(
            source="left-wrist", start=week_before, end=week_before + 2, value="fault", actor="op"
        )

        body = await (
            await client.get(
                "/api/models/imu/trial", params={"source": "left-wrist", "positive": "fault"}
            )
        ).json()

        assert (body["labels"]["labelled"], body["labels"]["positives"]) == (2, 2)

    async def test_the_series_of_late_pairs_is_drawn_at_their_event_times(
        self,
        client: TestClient[web.Request, web.Application],
        later: float,
        store: ArtifactStore,
        state: Path,
    ) -> None:
        shadow = store.pointer("imu", "shadow")
        assert shadow is not None
        week_before = shadow.moved_at - 7 * 86400
        _pairs(state, shadow.moved_at, 3, events_from=week_before)

        answer = await client.get("/api/models/imu/trial/series", params={"points": 3})

        buckets = (await answer.json())["buckets"]
        assert [b["pairs"] for b in buckets] == [1, 1, 1]
        assert week_before <= buckets[0]["ts"] < buckets[-1]["ts"] < week_before + 3

    async def test_the_series_cuts_the_trial_into_stretches_of_time(
        self, client: Any, state: Path
    ) -> None:
        writer = Writer(data_root(state), "shadow/imu")
        for offset, active, shadow, ms in (
            (1, {"score": 1.0}, {"score": 3.0}, 2.0),
            (2, {"score": 2.0}, {"score": 4.0}, 4.0),
            (31, {"score": 5.0}, None, 1.0),
        ):
            writer.append(
                {
                    **_row(T0 + offset, active, shadow, active_ms=ms, shadow_ms=ms + 2),
                    "arrived": T0 + offset,
                    "time_source": "payload",
                }
            )
        writer.flush()

        answer = await client.get(
            "/api/models/imu/trial/series",
            params={"since": T0, "until": T0 + 40, "points": 4},
        )

        assert answer.status == 200
        first, empty, _third, last = (await answer.json())["buckets"]
        assert (first["pairs"], first["active_score"], first["shadow_score"]) == (2, 1.5, 3.5)
        assert (first["active_ms"], first["shadow_ms"]) == (3.0, 5.0)
        assert (empty["pairs"], empty["active_score"], empty["shadow_ms"]) == (0, None, None)
        assert (last["active_score"], last["shadow_score"]) == (5.0, None)

    @pytest.mark.parametrize("points", ["0", "-1", "many", "1001"])
    async def test_the_series_refuses_a_bad_count(self, client: Any, points: str) -> None:
        answer = await client.get("/api/models/imu/trial/series", params={"points": points})

        assert answer.status == 400

    @pytest.mark.parametrize(
        "params", [{"until": "1e20"}, {"since": "inf"}, {"since": "-1"}, {"until": "nan"}]
    )
    async def test_the_trial_refuses_a_time_no_date_holds(
        self, client: Any, params: dict[str, str]
    ) -> None:
        answer = await client.get("/api/models/imu/trial", params=params)

        assert answer.status == 400

    async def test_without_a_shadow_there_is_no_trial_unless_a_window_is_given(
        self,
        client: TestClient[web.Request, web.Application],
        later: float,
        store: ArtifactStore,
        state: Path,
    ) -> None:
        shadow = store.pointer("imu", "shadow")
        assert shadow is not None
        _pairs(state, shadow.moved_at, 2)
        store.clear("shadow", "imu", by="test")

        assert (await client.get("/api/models/imu/trial")).status == 404
        assert (await client.get("/api/models/imu/trial/series")).status == 404
        body = await (
            await client.get("/api/models/imu/trial", params={"since": shadow.moved_at})
        ).json()
        assert body["pairs"] == 2
        assert (await client.get("/api/models/imu/trial", params={"since": "soon"})).status == 400

    async def test_a_dashboard_read_of_an_ended_or_replaced_trial_is_empty(
        self,
        client: TestClient[web.Request, web.Application],
        later: float,
        store: ArtifactStore,
        state: Path,
    ) -> None:
        shadow = store.pointer("imu", "shadow")
        assert shadow is not None
        _pairs(state, shadow.moved_at, 2)
        params = {"started_at": shadow.moved_at}
        matching = await client.get("/api/models/imu/trial", params=params)
        assert matching.status == 200
        assert (await matching.json())["pairs"] == 2

        # The same pointer may be replaced between reading model details and its figures.
        for started_at in (shadow.moved_at - 1, shadow.moved_at):
            if started_at == shadow.moved_at:
                store.clear("shadow", "imu", by="test")
            asked = {"started_at": started_at}
            trial = await client.get("/api/models/imu/trial", params=asked)
            chart = await client.get("/api/models/imu/trial/series", params=asked)
            assert trial.status == chart.status == 200
            assert await trial.json() is None
            assert (await chart.json())["buckets"] == []

        invalid = await client.get("/api/models/imu/trial", params={"started_at": "nan"})
        assert invalid.status == 400

    async def test_the_outcomes_of_ended_trials_are_listed(
        self, client: TestClient[web.Request, web.Application], graph: Provenance
    ) -> None:
        record_outcome(
            graph,
            name="imu",
            shadow_version=2,
            active_version=1,
            since=T0,
            until=T0 + 60,
            ended=PROMOTED,
            summary=compare([]),
            by="dashboard",
        )

        body = await (await client.get("/api/models/imu/trials")).json()

        assert [(t["shadow_version"], t["ended"]) for t in body["trials"]] == [(2, PROMOTED)]
