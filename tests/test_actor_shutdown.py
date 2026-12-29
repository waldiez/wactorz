# SPDX-License-Identifier: Apache-2.0
"""Stopping an actor must finish before it reports being stopped.

``cancel()`` only requests cancellation. ``stop()`` cancelled the actor's tasks
and returned immediately, so a task part-way through a message unwound after the
actor was already reported stopped. The task list was never cleared either, so
starting the actor again added a second message loop, heartbeat and command
listener beside the ones still winding down — and two command listeners on one
topic means every command is handled twice.
"""

import asyncio
import time
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from wactorz.core.actor import Actor, ActorState, Message, MessageType


class _Worker(Actor):
    """Records the messages it was given, and can be held mid-message."""

    def __init__(self, name: str = "worker") -> None:
        super().__init__(name=name)
        self.handled: list[str] = []
        self.entered = asyncio.Event()
        self.release: asyncio.Event | None = None

    async def handle_message(self, message: Message) -> None:
        self.entered.set()
        if self.release is not None:
            await self.release.wait()
        self.handled.append(str(message.payload))


@pytest.fixture(name="worker")
async def worker_fixture() -> AsyncIterator[_Worker]:
    """A started actor, stopped again if the test leaves it running."""
    actor = _Worker()
    await actor.start()
    yield actor
    if actor.state != ActorState.STOPPED:
        await actor.stop()


class TestStopWaitsForItsTasks:
    async def test_the_actors_own_loops_are_finished(self, worker: _Worker) -> None:
        tasks = list(worker._tasks)
        await worker.stop()
        assert all(task.done() for task in tasks)

    async def test_the_task_list_is_emptied(self, worker: _Worker) -> None:
        await worker.stop()
        assert worker._tasks == []

    async def test_stopping_twice_is_harmless(self, worker: _Worker) -> None:
        await worker.stop()
        await worker.stop()
        assert worker._tasks == []


class TestStartingAgain:
    async def test_a_restarted_actor_runs_one_of_each_loop(self, worker: _Worker) -> None:
        await worker.stop()
        await worker.start()
        try:
            # Three, not six. The stale ones were never removed, so a restarted
            # actor ran two command listeners on the same topic and handled
            # every command twice.
            assert len(worker._tasks) == 3
            assert all(not task.done() for task in worker._tasks)
        finally:
            await worker.stop()

    async def test_a_restarted_actor_processes_messages(self, worker: _Worker) -> None:
        await worker.stop()
        await worker.start()
        try:
            await worker._mailbox.put(
                Message(type=MessageType.TASK, sender_id="test", payload="after restart")
            )
            await asyncio.wait_for(worker.entered.wait(), timeout=2)
        finally:
            await worker.stop()

        assert worker.handled == ["after restart"]


class TestCancellationIsNotSwallowed:
    """Consuming a caller's cancellation strands whoever is waiting on it."""

    async def test_stop_lets_cancellation_through(self, worker: _Worker) -> None:
        started = asyncio.Event()

        async def _stopper() -> None:
            started.set()
            await worker.stop()

        task = asyncio.create_task(_stopper())
        await started.wait()
        await asyncio.sleep(0)
        task.cancel()

        # Without this the error was caught inside the wind-down and dropped:
        # the task carried on as though it had never been cancelled, and
        # whoever awaited it waited for good. This is how the supervisor's
        # watch loop survived its own cancellation and hung Supervisor.stop().
        with pytest.raises(asyncio.CancelledError):
            await task

    async def test_the_task_list_is_cleared_even_when_cancelled(self, worker: _Worker) -> None:
        async def _stopper() -> None:
            await worker.stop()

        task = asyncio.create_task(_stopper())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        # Cancelled or not, the stop runs to its end; asking again waits for it.
        await worker.stop()

        # An actor that has stopped must not keep references
        # to the tasks of the run that just ended.
        assert worker._tasks == []


class TestRestartingTheSameInstance:
    """Counters are restored for a fresh actor, not re-added to a live one."""

    async def test_the_message_count_does_not_double(self, worker: _Worker, tmp_path: Path) -> None:
        worker._persistence_api = None
        worker._persistence_dir = tmp_path
        worker.metrics.messages_processed = 7

        for _ in range(3):
            await worker.stop()
            await worker.start()

        # The supervisor restarts by building a new actor, where adding the
        # persisted count is right. start() restarts this same object, whose
        # count is already the live total — adding it again gave 14, then 28.
        assert worker.metrics.messages_processed == 7
        await worker.stop()

    async def test_a_fresh_instance_still_restores(self, tmp_path: Path) -> None:
        first = _Worker()
        first._persistence_api = None
        first._persistence_dir = tmp_path
        await first.start()
        first.metrics.messages_processed = 7
        await first.stop()

        second = _Worker()
        second._persistence_api = None
        second._persistence_dir = tmp_path
        await second.start()
        try:
            # This is the case the restore exists for, and it must keep working.
            assert second.metrics.messages_processed == 7
        finally:
            await second.stop()


class TestStopDoesNotHang:
    async def test_a_task_that_will_not_unwind_is_given_up_on(self, worker: _Worker) -> None:
        running = asyncio.Event()
        relent = False

        async def _uncancellable() -> None:
            running.set()
            while True:
                try:
                    await asyncio.sleep(0.01)
                except asyncio.CancelledError:
                    if relent:
                        raise
                    # Refuses to stop — a handler swallowing cancellation, or a
                    # library that retries through it.

        stubborn = asyncio.create_task(_uncancellable())
        await running.wait()  # cancelling before it starts would end it cleanly
        worker._tasks.append(stubborn)
        worker.TASK_SHUTDOWN_TIMEOUT = 0.3

        began = time.monotonic()
        try:
            await asyncio.wait_for(worker.stop(), timeout=3)
        finally:
            relent = True
            stubborn.cancel()
            await asyncio.gather(stubborn, return_exceptions=True)
        waited = time.monotonic() - began

        # It waited rather than cancelling and walking away, and it gave up
        # rather than letting one task hold up the whole shutdown.
        #
        # The lower bound carries a tolerance because the event loop's timer and
        # time.monotonic() are not the same clock: on Windows the wait returns a
        # few milliseconds early (0.297 against a 0.3 timeout), which says
        # nothing about the behaviour under test.
        assert 0.3 - 0.02 <= waited < 3
        assert worker._tasks == []

    async def test_stopping_from_inside_a_task_does_not_deadlock(self, worker: _Worker) -> None:
        # A stop command arrives on the command listener, which then calls
        # stop() — a task cannot wait for itself.
        async def _stop_from_within() -> None:
            await worker.stop()

        own = asyncio.create_task(_stop_from_within())
        worker._tasks.append(own)

        await asyncio.wait_for(own, timeout=3)
        assert worker.state == ActorState.STOPPED


class _Counted(Actor):
    """Counts its on_stop calls, and can be held inside one."""

    def __init__(self) -> None:
        super().__init__(name="counted")
        self.stops = 0
        self.hold: asyncio.Event | None = None

    async def handle_message(self, message: Message) -> None:
        return None

    async def on_stop(self) -> None:
        self.stops += 1
        if self.hold is not None:
            await self.hold.wait()


class TestStopRunsOncePerRun:
    """A second stop, from a replace, a migration or a delete meeting shutdown, repeats nothing."""

    async def test_a_second_stop_does_not_run_on_stop_again(self) -> None:
        actor = _Counted()
        await actor.start()

        await actor.stop()
        await actor.stop()

        assert actor.stops == 1

    async def test_a_second_stop_returns_only_once_the_first_has_finished(self) -> None:
        # So a caller that goes on to act on the stopped actor -- a delete that
        # purges its state -- does so after the stop's saves, not during them.
        actor = _Counted()
        await actor.start()
        actor.hold = asyncio.Event()
        first = asyncio.create_task(actor.stop())
        while actor.stops == 0:
            await asyncio.sleep(0.01)

        second = asyncio.create_task(actor.stop())
        await asyncio.sleep(0.05)
        assert not second.done()

        actor.hold.set()
        await asyncio.wait_for(asyncio.gather(first, second), timeout=5)
        assert actor.stops == 1

    async def test_after_a_restart_it_stops_in_full_again(self) -> None:
        actor = _Counted()
        await actor.start()
        await actor.stop()

        await actor.start()
        await actor.stop()

        assert actor.stops == 2


class _FailsToStart(Actor):
    """An actor whose own setup raises, until told not to."""

    def __init__(self, persistence_dir: Path) -> None:
        super().__init__(name="flaky", persistence_dir=str(persistence_dir))
        self.broken = True

    async def on_start(self) -> None:
        if self.broken:
            raise RuntimeError("setup crashed")

    async def handle_message(self, message: Message) -> None:  # pragma: no cover - never delivered
        return None


class TestAFailedStartCommand:
    """A start command whose start fails leaves the actor stopped, not half running."""

    async def test_it_is_stopped_with_no_loops_and_the_caller_hears_why(
        self, tmp_path: Path
    ) -> None:
        actor = _FailsToStart(tmp_path)
        actor.state = ActorState.STOPPED

        with pytest.raises(RuntimeError, match="setup crashed"):
            await actor.apply_command("start")

        assert actor.state == ActorState.STOPPED
        assert actor._tasks == []

    async def test_a_later_start_can_try_again(self, tmp_path: Path) -> None:
        actor = _FailsToStart(tmp_path)
        actor.state = ActorState.STOPPED
        with pytest.raises(RuntimeError):
            await actor.apply_command("start")

        actor.broken = False
        try:
            assert await actor.apply_command("start") is True
            assert actor.state == ActorState.RUNNING
            assert len(actor._tasks) == 3
        finally:
            await actor.stop()
