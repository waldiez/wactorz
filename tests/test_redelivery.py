# SPDX-License-Identifier: Apache-2.0
"""A subscription with ``redeliver=True`` confirms a message once it is handled.

The stand-in broker here keeps what a client has not confirmed and sends it again,
marked as sent before, on the next connection, as a broker does for a session it
holds. ``tests/broker/test_redelivery.py`` runs the same over a real one.
"""

import asyncio
import contextlib
import json
import logging
import threading
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest

import wactorz
from wactorz.agents.function_agent import spec_of
from wactorz.core import redelivery, subscriptions
from wactorz.core.actor import Actor, ActorState, Message
from wactorz.core.redelivery import (
    MAX_DEATHS,
    MAX_TRIES,
    TRIES_FILE,
    RedeliveryError,
    RedeliveryHub,
    TriesFile,
)
from wactorz.core.topic_bus import topic_matches

TOPIC = "orders/new"


class FakeMessage:
    def __init__(self, mid: int, topic: str, payload: bytes, qos: int) -> None:
        self.mid = mid
        self.topic = topic
        self.payload = payload
        self.qos = qos


class FakeClient:
    """One connection: what the broker sends down it, and which of it is marked as sent before."""

    def __init__(self, broker: "FakeBroker", session: "FakeSession") -> None:
        self._broker = broker
        self._session = session
        self.arriving: asyncio.Queue[FakeMessage | None] = asyncio.Queue()
        self.again: set[int] = set()

    async def __aenter__(self) -> "FakeClient":
        self._session.connect(self)
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self._session.live = None

    async def subscribe(self, topic: str, **options: Any) -> None:
        self._broker.subscribed.append((topic, options))
        if self._session.topic is None:
            self._session.topic = topic
            for published in list(self._broker.published):
                self._session.take(*published)

    def sent_before(self, mid: int) -> bool:
        return mid in self.again

    def confirm(self, mid: int, qos: int) -> bool:
        assert qos == 1
        # As paho does on a connection that is gone: it takes the confirmation,
        # and the broker never hears of it.
        if self is self._session.live:
            self._session.held.pop(mid)
        return True

    @property
    def messages(self) -> Any:
        return self._stream()

    async def _stream(self) -> AsyncIterator[FakeMessage]:
        while (message := await self.arriving.get()) is not None:
            yield message
        raise ConnectionError("the broker went away")


class FakeSession:
    """What the broker keeps for one client id: its subscription, and what is not confirmed."""

    def __init__(self) -> None:
        self.topic: str | None = None
        self.held: dict[int, FakeMessage] = {}
        #: Those of them a connection was given: only these are marked when sent again.
        self.sent: set[int] = set()
        self.live: FakeClient | None = None
        self._next = 1

    def connect(self, client: FakeClient) -> None:
        self.live = client
        for message in self.held.values():
            self._send(client, message)

    def take(self, payload: bytes, topic: str, qos: int, sent: bool) -> None:
        if self.topic is None or not topic_matches(self.topic, topic):
            return
        message = FakeMessage(self._next if qos else 0, topic, payload, qos)
        if qos:
            self.held[self._next] = message
            if sent:
                self.sent.add(self._next)
            self._next += 1
        if self.live is not None:
            self._send(self.live, message)

    def _send(self, client: FakeClient, message: FakeMessage) -> None:
        if message.qos:
            if message.mid in self.sent:
                client.again.add(message.mid)
            self.sent.add(message.mid)
        client.arriving.put_nowait(message)

    def lose(self) -> None:
        """Forget everything, as a broker restarted with nothing on disk does."""
        self.held.clear()
        self.sent.clear()
        self._next = 1


class FakeBroker:
    """A session for each client id. What was published is there for a subscription made later."""

    def __init__(self) -> None:
        self.sessions: dict[str, FakeSession] = {}
        self.published: list[tuple[bytes, str, int, bool]] = []
        self.subscribed: list[tuple[str, dict[str, Any]]] = []
        self.connections: list[dict[str, Any]] = []

    def __call__(self, _host: str, _port: int, **kwargs: Any) -> FakeClient:
        self.connections.append(kwargs)
        session = self.sessions.setdefault(kwargs["identifier"], FakeSession())
        return FakeClient(self, session)

    def publish(
        self, payload: Any, topic: str = TOPIC, qos: int = 1, sent: bool = False, raw: bool = False
    ) -> None:
        """Take a message; ``sent`` is one that a connection now gone was already given."""
        message = (payload if raw else json.dumps(payload).encode(), topic, qos, sent)
        self.published.append(message)
        for session in self.sessions.values():
            session.take(*message)

    def session(self, topic: str = TOPIC) -> FakeSession:
        return next(s for s in self.sessions.values() if s.topic == topic)

    @property
    def live(self) -> bool:
        """Whether every subscription asked for is made."""
        return bool(self.sessions) and all(s.live and s.topic for s in self.sessions.values())

    def drop_connection(self) -> None:
        client = self.session().live
        assert client is not None
        client.arriving.put_nowait(None)

    def waiting(self, topic: str = TOPIC) -> list[Any]:
        return [json.loads(m.payload) for m in self.session(topic).held.values()]

    def settled(self) -> bool:
        """Whether everything published has been confirmed, by every subscription to it."""
        return self.live and not any(s.held for s in self.sessions.values())


class Taker(Actor):
    """Writes down what it is given, and fails or waits when told to."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.began: list[Any] = []
        self.handled: list[Any] = []
        self.fails: Callable[[Any], bool] = lambda _payload: False
        self.gate = asyncio.Event()
        self.gate.set()

    async def take(self, payload: Any) -> None:
        self.began.append(payload)
        await self.gate.wait()
        if self.fails(payload):
            raise RuntimeError(f"cannot take {payload}")
        self.handled.append(payload)

    async def handle_message(self, msg: Message) -> None:
        return None


@pytest.fixture(name="broker", autouse=True)
def broker_fixture(monkeypatch: pytest.MonkeyPatch) -> FakeBroker:
    fake = FakeBroker()
    monkeypatch.setattr(subscriptions, "mqtt_client", fake)
    monkeypatch.setattr(subscriptions.SubscriptionHub, "RECONNECT_DELAY", 0)
    monkeypatch.setattr(redelivery, "RETRY_DELAYS", (0.0, 0.0))
    return fake


@pytest.fixture(name="new_taker")
async def new_taker_fixture(tmp_path: Path) -> AsyncIterator[Callable[[], Taker]]:
    made: list[Taker] = []

    def _new() -> Taker:
        made.append(Taker(name="taker", persistence_dir=str(tmp_path)))
        return made[-1]

    yield _new
    for taker in made:
        await hang_up(taker)


async def until(condition: Callable[[], object]) -> None:
    async def poll() -> None:
        while not condition():
            await asyncio.sleep(0.001)

    await asyncio.wait_for(poll(), 20)


async def hang_up(actor: Actor) -> None:
    """Close the actor's connections as a stop does."""
    hubs = [*actor._redelivery_hubs, *([actor._sub_hub] if actor._sub_hub else [])]
    workers = [w for hub in hubs for b in hub._bindings for w in b.workers]
    for task in actor._tasks:
        task.cancel()
    await asyncio.gather(*actor._tasks, return_exceptions=True)
    await asyncio.gather(*workers, return_exceptions=True)
    actor._tasks.clear()
    actor._forget_subscriptions()


async def tries_on_disk(actor: Actor) -> list[int]:
    """The counts in the actor's file, once a write under way has finished."""
    path = Path(actor._persistence_dir) / TRIES_FILE
    with redelivery._tries_file(path)._writing:
        pass
    if not path.exists():
        return []
    return [tries for tries, _when in json.loads(path.read_text(encoding="utf-8")).values()]


class TestConfirming:
    async def test_a_message_is_confirmed_only_once_its_callback_returned(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()
        taker.gate.clear()
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        broker.publish(1)
        await until(lambda: taker.began)

        assert broker.waiting() == [1]
        taker.gate.set()
        await until(broker.settled)

        assert taker.handled == [1]
        assert await tries_on_disk(taker) == []

    async def test_what_was_waiting_at_a_stop_comes_again_and_nothing_is_lost(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        first = new_taker()
        first.gate.clear()
        first.subscribe(TOPIC, first.take, redeliver=True)
        for number in range(5):
            broker.publish(number)
        await until(lambda: first.began)
        await hang_up(first)
        assert broker.waiting() == [0, 1, 2, 3, 4]

        second = new_taker()
        second.subscribe(TOPIC, second.take, redeliver=True)
        await until(broker.settled)

        assert second.handled == [0, 1, 2, 3, 4]

    async def test_a_message_still_being_handled_when_the_connection_drops_runs_once(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()
        taker.gate.clear()
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        broker.publish("a")
        await until(lambda: taker.began)
        broker.drop_connection()
        await until(lambda: len(broker.connections) == 2 and broker.live)
        taker.gate.set()
        broker.publish("b")
        await until(broker.settled)

        assert taker.began == ["a", "b"]

    async def test_one_finished_while_the_connection_was_down_is_confirmed_and_not_run_again(
        self,
        broker: FakeBroker,
        new_taker: Callable[[], Taker],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(subscriptions.SubscriptionHub, "RECONNECT_DELAY", 0.05)
        taker = new_taker()
        taker.gate.clear()
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        broker.publish("a")
        await until(lambda: taker.began)
        broker.drop_connection()
        await until(lambda: taker._redelivery_hubs[0]._client is None)
        taker.gate.set()
        await until(lambda: taker.handled)
        await until(broker.settled)

        assert taker.began == ["a"]

    async def test_a_new_message_under_the_number_of_one_in_hand_is_not_taken_for_it(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()
        taker.gate.clear()
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        broker.publish("before")
        await until(lambda: taker.began)
        broker.session().lose()
        broker.drop_connection()
        broker.publish("after", sent=True)
        await until(lambda: len(broker.connections) == 2 and broker.live)
        taker.gate.set()
        await until(broker.settled)

        assert taker.handled == ["before", "after"]

    async def test_a_callback_that_swallows_the_stop_confirms_nothing(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()

        async def cut_short(payload: Any) -> None:
            if payload != "slow":
                raise RuntimeError("no")
            taker.began.append(payload)
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.Event().wait()

        taker.subscribe(TOPIC, cut_short, redeliver=True, concurrency=2)
        broker.publish("slow")
        await until(lambda: taker.began)
        # The connection is up when its worker is cancelled: the other one failed.
        for number in range(subscriptions.MAX_CONSECUTIVE_FAILURES):
            broker.publish(number)
        await until(lambda: taker.state == ActorState.FAILED)
        worker = taker._redelivery_hubs[0]
        await until(lambda: 1 not in worker._open)

        assert broker.waiting() == ["slow"]

    async def test_one_that_turns_the_stop_into_an_error_is_not_tried_again(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()

        async def wraps(payload: Any) -> None:
            taker.began.append(payload)
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                raise RuntimeError("interrupted") from None

        taker.subscribe(TOPIC, wraps, redeliver=True)
        broker.publish(1)
        await until(lambda: taker.began)
        await hang_up(taker)

        assert (taker.began, broker.waiting()) == ([1], [1])


class TestSeveralSubscriptions:
    async def test_each_has_a_connection_and_confirms_for_itself(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()
        seen: list[Any] = []
        taker.gate.clear()
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        taker.subscribe("orders/#", seen.append, redeliver=True)
        broker.publish(1)
        await until(lambda: seen and not broker.waiting("orders/#"))
        assert broker.waiting() == [1]

        taker.gate.set()
        await until(broker.settled)
        assert (taker.handled, seen) == ([1], [1])

    async def test_two_to_the_same_topic_each_get_the_message(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()
        seen: list[Any] = []
        broker.publish("x", sent=True)
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        taker.subscribe(TOPIC, seen.append, redeliver=True)
        await until(broker.settled)

        assert (taker.handled, seen) == (["x"], ["x"])
        assert len({c["identifier"] for c in broker.connections}) == 2

    async def test_one_made_late_still_gets_what_came_before_it(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()
        seen: list[Any] = []
        broker.publish("x")
        taker.subscribe("orders/#", seen.append, redeliver=True)
        await until(lambda: seen)
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        await until(lambda: len(broker.sessions) == 2 and broker.settled())

        assert taker.handled == ["x"]

    async def test_a_restart_finds_each_ones_own_session(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        for _ in range(2):
            taker = new_taker()
            taker.subscribe(TOPIC, taker.take, redeliver=True)
            taker.subscribe("refunds/new", taker.take, redeliver=True)
            await until(lambda: broker.live)
            await hang_up(taker)

        assert len(broker.sessions) == 2


class TestFailures:
    async def test_a_callback_that_fails_once_is_given_the_message_again(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()
        taker.fails = lambda _payload: len(taker.began) == 1
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        broker.publish("x")
        await until(broker.settled)

        assert (taker.began, taker.handled) == (["x", "x"], ["x"])
        assert taker.metrics.errors == 0

    async def test_one_that_always_fails_is_given_up_and_the_next_is_handled(
        self,
        broker: FakeBroker,
        new_taker: Callable[[], Taker],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        taker = new_taker()
        taker.fails = lambda payload: payload == "bad"
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        broker.publish("bad")
        broker.publish("good")
        await until(broker.settled)

        assert taker.began == ["bad"] * MAX_TRIES + ["good"]
        assert taker.handled == ["good"]
        assert taker.metrics.errors == 1
        assert "Gave up on a message on orders/new" in caplog.text

    async def test_a_task_the_callback_awaits_being_cancelled_is_a_failure_of_it(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()
        calls: list[Any] = []

        async def awaits_a_cancelled_task(payload: Any) -> None:
            calls.append(payload)
            if len(calls) == 1:
                raise asyncio.CancelledError

        taker.subscribe(TOPIC, awaits_a_cancelled_task, redeliver=True)
        broker.publish(1)
        await until(broker.settled)

        assert calls == [1, 1]

    async def test_what_comes_after_the_subscription_failed_waits_for_the_restart(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()
        seen: list[Any] = []
        taker.fails = lambda _payload: True
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        taker.subscribe("orders/#", seen.append, redeliver=True)
        await until(lambda: broker.live)
        for number in range(subscriptions.MAX_CONSECUTIVE_FAILURES):
            broker.publish(number)
        await until(lambda: taker.state == ActorState.FAILED)
        broker.publish("late")
        await until(lambda: "late" in seen and not broker.waiting("orders/#"))
        client = broker.session().live
        assert client is not None
        await until(client.arriving.empty)
        await asyncio.sleep(0)

        assert broker.waiting() == ["late"]

    async def test_it_waits_between_the_tries(
        self,
        broker: FakeBroker,
        new_taker: Callable[[], Taker],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(redelivery, "RETRY_DELAYS", (0.05, 0.05))
        taker = new_taker()
        at: list[float] = []

        async def fails(_payload: Any) -> None:
            at.append(time.monotonic())
            raise RuntimeError("no")

        taker.subscribe(TOPIC, fails, redeliver=True)
        broker.publish(1)
        await until(broker.settled)

        assert len(at) == MAX_TRIES
        # Less than the delay by what a coarse clock may be out.
        assert at[2] - at[0] > 0.06

    async def test_json_nested_too_deep_to_read_is_a_message_like_any_other(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()
        nested = "[" * 200_000
        broker.publish(nested.encode(), raw=True)
        broker.publish("good")
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        await until(broker.settled)

        assert taker.handled == [{"raw": nested}, "good"]
        assert len(broker.connections) == 1


class TestProcessesThatDie:
    """What a process that died in a callback leaves: a message sent again, and its count."""

    async def test_a_message_sent_again_is_counted_while_it_is_handled(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        broker.publish("x", sent=True)
        taker = new_taker()
        taker.gate.clear()
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        await until(lambda: taker.began)
        assert await tries_on_disk(taker) == [1]

        taker.gate.set()
        await until(broker.settled)
        # Removed a moment after, in a thread.
        path = Path(taker._persistence_dir) / TRIES_FILE
        await until(lambda: not path.exists())

    async def test_one_the_process_keeps_ending_on_is_given_up_and_the_others_are_not(
        self,
        broker: FakeBroker,
        new_taker: Callable[[], Taker],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Three messages in hand at once, one of which ends the process each time it is handled."""
        for payload in ("slow", "deadly", "other"):
            broker.publish(payload, sent=True)
        handled: list[Any] = []
        for _ in range(MAX_DEATHS + 2):
            taker = new_taker()
            died = asyncio.Event()

            async def take(payload: Any, died: asyncio.Event = died) -> None:
                if payload == "deadly":
                    died.set()
                    await asyncio.Event().wait()
                # Longer than it takes the deadly one to be begun beside it.
                await asyncio.sleep(0.02)
                if not died.is_set():
                    handled.append(payload)
                else:
                    await asyncio.Event().wait()

            taker.subscribe(TOPIC, take, redeliver=True, concurrency=3)
            ended = asyncio.ensure_future(died.wait())
            await until(lambda ended=ended: ended.done() or broker.settled())
            ended.cancel()
            if not died.is_set():
                break
            path = Path(taker._persistence_dir) / TRIES_FILE
            await tries_on_disk(taker)
            counts = path.read_text(encoding="utf-8")
            await hang_up(taker)
            # What a process that died there would have left, and read at its start.
            path.write_text(counts, encoding="utf-8")
            redelivery._tries_files.clear()

        assert sorted(handled) == ["other", "slow"]
        assert caplog.text.count("Gave up on a message") == 1
        assert "the process ended" in caplog.text
        assert broker.settled()

    async def test_a_stop_while_the_count_is_being_written_is_not_counted(
        self,
        broker: FakeBroker,
        new_taker: Callable[[], Taker],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        writing, go_on = threading.Event(), threading.Event()
        write = TriesFile._write

        def slow_write(self: TriesFile) -> None:
            if threading.current_thread() is not threading.main_thread():
                writing.set()
                go_on.wait(20)
            write(self)

        monkeypatch.setattr(TriesFile, "_write", slow_write)
        broker.publish("x", sent=True)
        taker = new_taker()
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        await until(writing.is_set)
        await hang_up(taker)
        go_on.set()
        # Every thread the loop had is then done, the slow write among them.
        await asyncio.get_running_loop().shutdown_default_executor()

        assert await tries_on_disk(taker) == []
        assert taker.began == []

    async def test_stops_are_not_counted_against_a_message(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        broker.publish("x", sent=True)
        for _ in range(MAX_TRIES + 1):
            taker = new_taker()
            taker.gate.clear()
            taker.subscribe(TOPIC, taker.take, redeliver=True)
            await until(lambda taker=taker: taker.began)
            await hang_up(taker)
            assert await tries_on_disk(taker) == []

        assert broker.waiting() == ["x"]

    async def test_an_unreadable_or_old_count_starts_over(self, tmp_path: Path) -> None:
        path = tmp_path / TRIES_FILE
        for kept in ("not json", "[1]", json.dumps({"k": [MAX_TRIES, 0]})):
            path.write_text(kept, encoding="utf-8")
            assert await TriesFile(path).of("k") == 0


class TestTheConnection:
    async def test_it_is_apart_from_the_ordinary_one_and_confirms_by_hand(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()
        taker.subscribe("sensors/#", taker.take)
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        await until(lambda: len(broker.subscribed) == 2)

        plain, kept = broker.connections
        assert plain["identifier"] != kept["identifier"]
        assert "manual_ack" not in plain
        assert kept["manual_ack"] is True
        assert kept["clean_start"] is False
        assert kept["properties"].ReceiveMaximum == RedeliveryHub.QUEUE_MAX
        options = dict(broker.subscribed)[TOPIC]["options"]
        assert options.QoS == 1
        assert options.retainHandling == options.RETAIN_SEND_IF_NEW_SUB

    async def test_the_broker_may_send_as_many_as_are_handled_at_once(
        self, broker: FakeBroker, new_taker: Callable[[], Taker]
    ) -> None:
        taker = new_taker()
        taker.subscribe(TOPIC, taker.take, redeliver=True, concurrency=250)
        await until(lambda: broker.live)

        assert broker.connections[0]["properties"].ReceiveMaximum == 250

    async def test_an_actor_with_no_name_of_its_own_is_refused(self, tmp_path: Path) -> None:
        unnamed = Taker(persistence_dir=str(tmp_path))

        with pytest.raises(RedeliveryError, match="Give it a name"):
            unnamed.subscribe(TOPIC, unnamed.take, redeliver=True)

    async def test_messages_sent_at_qos_0_are_not_piled_up(
        self, broker: FakeBroker, new_taker: Callable[[], Taker], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(RedeliveryHub, "QUEUE_MAX", 2)
        taker = new_taker()
        taker.gate.clear()
        taker.subscribe(TOPIC, taker.take, redeliver=True)
        await until(lambda: broker.live)
        broker.publish(0, qos=0)
        await until(lambda: taker.began)
        for number in range(1, 6):
            broker.publish(number, qos=0)
        broker.publish("kept")
        hub = taker._redelivery_hubs[0]
        await until(lambda: hub._bindings[0].queue.qsize() == 3)
        taker.gate.set()
        await until(broker.settled)

        assert taker.handled == [0, 1, 2, "kept"]


class TestADecoratedFunction:
    async def test_its_topics_are_subscribed_to_that_way(
        self, broker: FakeBroker, tmp_path: Path
    ) -> None:
        seen: list[Any] = []

        @wactorz.agent(subscribes=TOPIC, redeliver=True)
        def take_order(order: Any) -> None:
            seen.append(order)

        spec = spec_of(take_order)
        assert spec is not None
        actor = spec.build(persistence_dir=str(tmp_path))
        await actor.on_start()
        broker.publish(7)
        await until(lambda: seen and broker.settled())
        await hang_up(actor)

        assert seen == [7]

    def test_one_that_subscribes_to_nothing_is_refused(self) -> None:
        with pytest.raises(RedeliveryError, match="subscribes to nothing"):
            wactorz.agent(redeliver=True)(lambda payload: payload)


class TestWhatAnOrdinarySubscriptionLoses:
    async def test_a_stop_says_how_many_messages(
        self,
        broker: FakeBroker,
        new_taker: Callable[[], Taker],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        taker = new_taker()
        taker.gate.clear()
        taker.subscribe(TOPIC, taker.take)
        await until(lambda: broker.live)
        for number in range(4):
            broker.publish(number, qos=0)
        await until(lambda: taker.began)
        hub = taker._sub_hub
        assert hub is not None
        await until(lambda: hub._bindings[0].queue.qsize() == 3)

        with caplog.at_level(logging.WARNING):
            await hang_up(taker)

        assert "Stopped listening to orders/new with 4 message(s) not handled" in caplog.text

    async def test_a_stop_with_nothing_waiting_says_nothing(
        self,
        broker: FakeBroker,
        new_taker: Callable[[], Taker],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        taker = new_taker()
        taker.subscribe(TOPIC, taker.take)
        await until(lambda: broker.live)
        broker.publish(1, qos=0)
        await until(lambda: taker.handled)
        await asyncio.sleep(0)

        await hang_up(taker)

        assert "not handled" not in caplog.text


class TestDeleting:
    async def test_an_agent_deleted_from_a_node_leaves_no_counts(self, tmp_path: Path) -> None:
        await TriesFile(tmp_path / TRIES_FILE).begin("k")

        redelivery.remove_tries(tmp_path)
        redelivery.remove_tries(tmp_path)

        assert list(tmp_path.iterdir()) == []
