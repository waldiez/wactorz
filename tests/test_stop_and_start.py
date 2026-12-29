# SPDX-License-Identifier: Apache-2.0
"""Stopping and starting actors: each stop runs whole, once, and concerns that actor alone.

An actor's cleanup is code nobody here wrote. It may be slow, hang, or end in a
cancellation it caused itself, and whoever asked for the stop may be cancelled
while it runs. None of that may cost the actor its state, or another its stop.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.waiting import until
from wactorz import app
from wactorz.agents.dynamic.agent import DynamicAgent
from wactorz.agents.main.commands.agents import _act_on_agent
from wactorz.agents.main.lifecycle import LifecycleService, ProtectedAgentError
from wactorz.agents.main.spawn_registry import SpawnRegistry
from wactorz.core.actor import Actor, ActorState, Message
from wactorz.core.outbound import answer_topic
from wactorz.core.registry import ActorRegistry, ActorSystem, SupervisedSpec, Supervisor
from wactorz.web import api_reset, lifecycle, runtime

#: Shorter than any wait in these tests that would only end by a time limit.
SOON = 10.0


class Plain(Actor):
    def __init__(self, name: str, tmp_path: Path, **kwargs: Any) -> None:
        super().__init__(name=name, persistence_dir=str(tmp_path), **kwargs)
        self.events: list[str] = []

    async def handle_message(self, msg: Message) -> None:
        return None

    async def on_start(self) -> None:
        self.events.append("started")

    async def on_stop(self) -> None:
        self.events.append("stopped")


class Slow(Plain):
    """Its cleanup waits until it is let go."""

    def __init__(self, name: str, tmp_path: Path) -> None:
        super().__init__(name, tmp_path)
        self.stopping = asyncio.Event()
        self.let_go = asyncio.Event()

    async def on_stop(self) -> None:
        self.stopping.set()
        await self.let_go.wait()
        self.persist("cleaned", True)
        self.events.append("stopped")


class EndsItsTask(Plain):
    """Ends a task of its own the ordinary way, and lets the cancellation out."""

    async def on_stop(self) -> None:
        task = asyncio.create_task(asyncio.sleep(3600))
        await asyncio.sleep(0)
        task.cancel()
        await task


def supervise(supervisor: Supervisor, name: str, factory: Callable[[], Any]) -> None:
    supervisor.supervise(name, factory, restart_delay=0)


def actor_of(supervisor: Supervisor, name: str) -> Actor | None:
    return supervisor._specs[name].actor


@pytest.fixture(name="supervisor")
def supervisor_fixture() -> Supervisor:
    registry = ActorRegistry()
    supervisor = Supervisor(registry, lambda _actor: None, poll_interval=0.01)
    registry._supervisor_ref = supervisor  # pyright: ignore[reportAttributeAccessIssue]
    return supervisor


class TestAStopRunsWhole:
    async def test_cancelling_whoever_asked_does_not_cut_it_short(self, tmp_path: Path) -> None:
        actor = Slow("slow", tmp_path)
        await actor.start()
        asking = asyncio.create_task(actor.stop())
        await actor.stopping.wait()

        asking.cancel()
        await asyncio.sleep(0.02)
        assert not asking.done()
        actor.let_go.set()

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(asking, SOON)
        assert actor.events == ["started", "stopped"]
        again = Plain("slow", tmp_path)
        await again.start()
        assert again.recall("cleaned") is True
        await again.stop()

    async def test_a_task_the_stop_is_ending_does_not_wait_for_it(self, tmp_path: Path) -> None:
        # The one that asks is inside a task the stop cancels and waits for.
        actor = Plain("ends-itself", tmp_path)
        await actor.start()

        async def ends_it() -> None:
            await asyncio.gather(asyncio.create_task(actor.stop()))

        actor.run_detached(ends_it())
        await until(lambda: actor._stopped is not None, "the stop being asked for")
        started = asyncio.get_running_loop().time()
        await actor.stop()

        assert asyncio.get_running_loop().time() - started < actor.TASK_SHUTDOWN_TIMEOUT / 2
        assert actor.events == ["started", "stopped"]

    async def test_on_stop_runs_when_the_asker_is_cancelled_before_it(self, tmp_path: Path) -> None:
        actor = Plain("a", tmp_path)
        await actor.start()
        unwound = asyncio.Event()
        winding = asyncio.Event()

        async def takes_a_while() -> None:
            try:
                await asyncio.sleep(3600)
            finally:
                winding.set()
                await unwound.wait()

        actor.run_detached(takes_a_while())
        await asyncio.sleep(0)
        asking = asyncio.create_task(actor.stop())
        await winding.wait()
        asking.cancel()
        await asyncio.gather(asking, return_exceptions=True)

        unwound.set()
        await asyncio.wait_for(actor.stop(), SOON)
        assert actor.events == ["started", "stopped"]

    async def test_a_cleanup_that_hangs_is_given_up_on(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        actor = Slow("stuck", tmp_path)
        actor.ON_STOP_TIMEOUT = 0.05
        await actor.start()

        with caplog.at_level(logging.WARNING):
            await asyncio.wait_for(actor.stop(), SOON)

        assert "[stuck] on_stop did not finish" in caplog.text

    async def test_a_cleanup_cancelled_by_itself_stops_no_one_else(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        system = ActorSystem(state_dir=str(tmp_path))
        first, last = Plain("first", tmp_path), Plain("last", tmp_path)
        supervise(system.supervisor, "first", lambda: first)
        supervise(system.supervisor, "bad", lambda: EndsItsTask("bad", tmp_path))
        supervise(system.supervisor, "last", lambda: last)
        await system.supervisor.start()

        with caplog.at_level(logging.WARNING):
            await asyncio.wait_for(system.stop_all(), SOON)

        assert first.events == last.events == ["started", "stopped"]
        assert "[bad] on_stop was cut short" in caplog.text

    async def test_such_an_actor_is_restarted_after_a_crash(
        self, supervisor: Supervisor, tmp_path: Path
    ) -> None:
        supervise(supervisor, "bad", lambda: EndsItsTask("bad", tmp_path))
        await supervisor.start()
        crashed = actor_of(supervisor, "bad")
        assert crashed is not None
        crashed.state = ActorState.FAILED

        await until(lambda: actor_of(supervisor, "bad") not in (None, crashed), "the restart")
        await supervisor.stop()


class TestStartingAgain:
    async def test_subscriptions_are_made_afresh(self, tmp_path: Path) -> None:
        class Listens(Plain):
            async def on_start(self) -> None:
                self.subscribe("room/door", self.events.append)

        actor = Listens("listens", tmp_path)
        for _ in range(3):
            await actor.start()
            hub = actor._sub_hub
            assert hub is not None
            assert [binding.topic for binding in hub._bindings] == ["room/door"]
            await actor.stop()

    async def test_a_program_s_callbacks_are_not_kept(self, tmp_path: Path) -> None:
        agent = DynamicAgent(
            name="listens",
            code="def heard(payload):\n    pass\n\n"
            "async def setup(agent):\n    agent.subscribe('room/door', heard)\n",
            persistence_dir=str(tmp_path),
        )
        for _ in range(3):
            await agent.start()
            await until(lambda: agent._subscribed_topics, "setup() subscribing")
            assert len(agent._subscribed_topics) == 1
            await agent.stop()
            assert agent._subscribed_topics == {}

    async def test_answers_are_listened_for_again(self, tmp_path: Path) -> None:
        actor = Plain("asks", tmp_path)
        await actor.start()
        actor._hear_answers()
        await actor.stop()

        await actor.start()
        actor._hear_answers()

        hub = actor._sub_hub
        assert hub is not None
        assert [binding.topic for binding in hub._bindings] == [answer_topic(actor.actor_id)]
        await actor.stop()

    async def test_a_start_given_during_a_stop_waits_for_it(self, tmp_path: Path) -> None:
        actor = Slow("slow", tmp_path)
        await actor.start()
        stopping = asyncio.create_task(actor.apply_command("stop"))
        await actor.stopping.wait()
        starts = [asyncio.create_task(actor.apply_command("start")) for _ in range(2)]
        await asyncio.sleep(0.05)
        assert actor.events == ["started"]

        actor.let_go.set()
        assert await asyncio.wait_for(stopping, SOON) is True

        # Two presses, one start: the second finds it running.
        assert sorted(await asyncio.wait_for(asyncio.gather(*starts), SOON)) == [False, True]
        assert actor.events == ["started", "stopped", "started"]
        assert actor.state == ActorState.RUNNING
        assert len(actor._tasks) == 3
        await actor.stop()


class TestOneActorThatDoesNotStart:
    @pytest.mark.parametrize("where", ["factory", "on_start", "start"])
    async def test_the_others_run_and_it_is_tried_again(
        self, where: str, supervisor: Supervisor, tmp_path: Path
    ) -> None:
        tries = 0

        class Fails(Plain):
            async def start(self) -> None:
                if where == "start":
                    raise ConnectionError("sensor offline")
                await super().start()

            async def on_start(self) -> None:
                raise ConnectionError("sensor offline")

        def factory() -> Actor:
            nonlocal tries
            tries += 1
            if tries > 1:
                return Plain("bad", tmp_path)
            if where == "factory":
                raise ConnectionError("sensor offline")
            return Fails("bad", tmp_path)

        supervise(supervisor, "bad", factory)
        supervise(supervisor, "good", lambda: Plain("good", tmp_path))

        await asyncio.wait_for(supervisor.start(), SOON)

        good = actor_of(supervisor, "good")
        assert good is not None and good.state == ActorState.RUNNING
        await until(lambda: actor_of(supervisor, "bad"), "the failed one being started again")
        await supervisor.stop()

    async def test_one_that_hangs_goes_on_beside_the_others(
        self, supervisor: Supervisor, tmp_path: Path
    ) -> None:
        ready = asyncio.Event()

        class Waits(Plain):
            async def on_start(self) -> None:
                await ready.wait()

        supervisor.START_PATIENCE_S = 0.05
        supervise(supervisor, "slow", lambda: Waits("slow", tmp_path))
        supervise(supervisor, "good", lambda: Plain("good", tmp_path))

        await asyncio.wait_for(supervisor.start(), SOON)

        assert actor_of(supervisor, "good") is not None
        assert supervisor.running
        assert supervisor._specs["slow"].restarting
        ready.set()
        await until(lambda: actor_of(supervisor, "slow"), "the slow one finishing its start")
        assert supervisor._specs["slow"].restarts == 0
        await supervisor.stop()

    async def test_an_essential_one_is_waited_for(
        self, supervisor: Supervisor, tmp_path: Path
    ) -> None:
        ready = asyncio.Event()

        class Main(Plain):
            def __init__(self) -> None:
                super().__init__("main", tmp_path)
                self.essential = True

            async def on_start(self) -> None:
                await ready.wait()

        supervisor.START_PATIENCE_S = 0.01
        supervise(supervisor, "main", Main)
        starting = asyncio.create_task(supervisor.start())
        await asyncio.sleep(0.1)
        assert not starting.done()

        ready.set()
        await asyncio.wait_for(starting, SOON)
        assert actor_of(supervisor, "main") is not None
        await supervisor.stop()

    async def test_a_cancelled_startup_ends_the_start_under_way(
        self, supervisor: Supervisor, tmp_path: Path
    ) -> None:
        class Hangs(Plain):
            async def on_start(self) -> None:
                self.events.append("starting")
                await asyncio.sleep(3600)

        actor = Hangs("hangs", tmp_path)
        supervise(supervisor, "hangs", lambda: actor)
        starting = asyncio.create_task(supervisor.start())
        await until(lambda: actor.events, "the start being under way")

        starting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(starting, SOON)

        assert actor.state == ActorState.STOPPED
        assert supervisor._registry.all_actors() == []


async def nothing(*_args: Any, **_kwargs: Any) -> None:
    return None


class Deleting:
    """Main's delete over a real supervisor, with what it does recorded in order."""

    def __init__(self, supervisor: Supervisor, events: list[str]) -> None:
        self.events = events
        host: Any = SimpleNamespace(
            name="main",
            _registry=supervisor._registry,
            _get_spawn_registry=lambda: SpawnRegistry.from_names(
                {"agent": {"name": "agent", "actor_id": "id-1"}}
            ),
            _remove_from_spawn_registry=lambda *_args, **_kwargs: events.append("unregistered"),
            _node_running_agent=lambda _name: "",
            _agent_manifests={},
            _mqtt_publish=nothing,
        )
        host.delete_spawned_agent = self.delete
        self.host = host
        service: Any = LifecycleService(host)
        service._clear_agent_manifest = nothing
        service._purge_agent_retained_topics = nothing
        service._purge_stored_state = lambda _name: events.append("purged")
        service._record_agent_deletion = lambda _name, reason="": events.append("recorded")
        self.service = service

    async def delete(self, name: str, node: str | None = None) -> None:
        await self.service.delete_spawned_agent(name, node)


async def crashed(supervisor: Supervisor, factory: Callable[[], Any], delay: float = 3600) -> None:
    """An actor that has crashed, and is out of the registry until it is restarted."""
    supervisor.supervise("agent", factory, restart_delay=delay)
    await supervisor.start()
    actor = actor_of(supervisor, "agent")
    assert actor is not None
    actor.state = ActorState.FAILED
    await until(lambda: actor_of(supervisor, "agent") is not actor, "the crash being noticed")


class TestDeletingOneWaitingToBeRestarted:
    async def test_it_does_not_come_back(self, supervisor: Supervisor, tmp_path: Path) -> None:
        await crashed(supervisor, lambda: Plain("agent", tmp_path))
        restart = supervisor._specs["agent"]._restart_task
        assert restart is not None
        deleting = Deleting(supervisor, [])

        await deleting.delete("agent")

        assert not supervisor.supervises("agent")
        assert restart.done()
        assert deleting.events == ["unregistered", "purged", "recorded"]
        await supervisor.stop()

    @pytest.mark.parametrize("shared", [False, True], ids=["its-own", "a-group"])
    async def test_one_being_rebuilt_never_starts(
        self, shared: bool, supervisor: Supervisor, tmp_path: Path
    ) -> None:
        # The factory loses its cancellation, as a wait_for on Python 3.11 can.
        events: list[str] = []
        building, let_go = asyncio.Event(), asyncio.Event()
        built = 0

        async def factory() -> Actor:
            nonlocal built
            built += 1
            if built > 1:
                building.set()
                while not let_go.is_set():
                    try:
                        await let_go.wait()
                    except asyncio.CancelledError:
                        events.append("cancellation lost")
            actor = Plain("agent", tmp_path)
            actor.events = events
            return actor

        await crashed(supervisor, factory, delay=0)
        await asyncio.wait_for(building.wait(), SOON)
        if shared:
            other = SupervisedSpec(factory=lambda: Plain("other", tmp_path))
            other._restart_task = supervisor._specs["agent"]._restart_task
            supervisor._specs["other"] = other
        events.clear()

        deleting = asyncio.create_task(Deleting(supervisor, events).delete("agent"))
        await asyncio.sleep(0.05)
        purged_early = "purged" in events
        # Let go before anything is asserted: a factory left waiting ignores the
        # cancellation that ends the test, too.
        let_go.set()
        assert not purged_early
        await asyncio.wait_for(deleting, SOON)

        assert [event for event in events if event != "cancellation lost"] == [
            "unregistered",
            "purged",
            "recorded",
        ]
        assert supervisor._registry.all_actors() == []
        await supervisor.stop()

    async def test_one_starting_again_is_stopped_before_its_state_goes(
        self, supervisor: Supervisor, tmp_path: Path
    ) -> None:
        events: list[str] = []
        starts = 0

        class Starts(Plain):
            async def on_start(self) -> None:
                nonlocal starts
                starts += 1
                if starts > 1:
                    events.append("starting")
                    await asyncio.sleep(3600)

            async def on_stop(self) -> None:
                events.append("stopped")

        await crashed(supervisor, lambda: Starts("agent", tmp_path), delay=0)
        await until(lambda: "starting" in events, "the restart being under way")
        events.clear()
        deleting = Deleting(supervisor, events)

        async def purge(_actor: Actor, _name: str) -> None:
            events.append("purged")

        deleting.service._purge_local_agent_persistence = purge

        await asyncio.wait_for(deleting.delete("agent"), SOON)

        assert events == ["unregistered", "stopped", "purged", "recorded"]
        assert supervisor._registry.all_actors() == []
        await supervisor.stop()

    async def test_a_factory_reset_takes_it_too(
        self, supervisor: Supervisor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await crashed(supervisor, lambda: Plain("agent", tmp_path))
        monkeypatch.setattr(runtime, "registry", supervisor._registry)

        await api_reset._stop_for_good([])

        assert not supervisor.supervises("agent")
        await supervisor.stop()


class TestAProtectedAgent:
    @pytest.fixture(name="protected", params=["running", "waiting"])
    async def protected_fixture(
        self, request: pytest.FixtureRequest, supervisor: Supervisor, tmp_path: Path
    ) -> AsyncIterator[Supervisor]:
        def factory() -> Actor:
            actor = Plain("agent", tmp_path)
            actor.protected = True
            return actor

        if request.param == "waiting":
            await crashed(supervisor, factory)
        else:
            supervise(supervisor, "agent", factory)
            await supervisor.start()
        yield supervisor
        await supervisor.stop()

    async def test_a_delete_changes_nothing_and_says_so(self, protected: Supervisor) -> None:
        deleting = Deleting(protected, [])

        with pytest.raises(ProtectedAgentError, match="'agent' is protected"):
            await deleting.delete("agent")

        assert deleting.events == []
        assert protected.supervises("agent")

    async def test_chat_reports_the_refusal(self, protected: Supervisor) -> None:
        deleting = Deleting(protected, [])
        ctx: Any = SimpleNamespace(actor=deleting.host)

        reply = await _act_on_agent(ctx, "delete", "agent")

        assert reply == "Not deleted: 'agent' is protected and cannot be deleted."

    async def test_a_block_the_model_wrote_reports_it_too(self, protected: Supervisor) -> None:
        deleting = Deleting(protected, [])

        _, deleted, _, refused = await deleting.service._process_delete_commands(
            "<delete>agent</delete>"
        )

        assert deleted == []
        assert refused == ["'agent' is protected and cannot be deleted"]

    async def test_the_dashboard_is_refused(
        self, protected: Supervisor, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(runtime, "registry", protected._registry)

        assert await lifecycle.delete_agent("agent") == lifecycle.REFUSED_PROTECTED
        assert protected.supervises("agent")


async def test_a_signal_is_not_repeated_into_a_stop_under_way(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The request is repeated until it lands, and a system that is stopping has had it.
    monkeypatch.setattr(app.cancellation, "RECANCEL_AFTER_S", 0.01)
    handlers: list[Callable[[], None]] = []
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "add_signal_handler", lambda _sig, handler: handlers.append(handler))
    system = SimpleNamespace(stopping=False)
    monkeypatch.setattr(app, "_current_system", system)
    cancelled = 0

    async def run() -> None:
        nonlocal cancelled
        app._install_signal_handlers()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled += 1
            system.stopping = True
        try:
            await asyncio.sleep(0.2)
        except asyncio.CancelledError:
            cancelled += 1

    running = asyncio.create_task(run())
    await until(lambda: handlers, "the handlers being installed")
    handlers[0]()
    await asyncio.wait_for(running, SOON)

    assert cancelled == 1
