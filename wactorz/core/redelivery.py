# SPDX-License-Identifier: Apache-2.0
"""Subscriptions whose messages the broker keeps until they are handled.

An ordinary subscription tells the broker it has a message as soon as the message
arrives, and holds it in memory until its callback is free: what is waiting when
the agent stops is gone. One made with ``redeliver=True`` tells the broker once
its callback has returned. A message waiting, or half handled, when the agent
stops or its process dies is still the broker's, which sends it again when the
agent is back.

Delivery is then at least once, never exactly once: a message half handled at the
stop is handled again from the start, and a callback has to cope with that.

Each of these subscriptions has a connection of its own. The broker sends a
client only so many messages it has not been told are handled, so on a shared one
a slow callback would hold up every other topic. It also means a message is the
business of one callback: what another did with it confirms nothing.

A callback that raises is given the message again, and after a few tries the
message is given up, so that one nobody can handle does not stay in the way of
the rest. One that takes the whole process down never gets to raise, so the tries
of a message the broker has sent before are counted on disk. The broker says which
those are, and the others cost no write. A process can die for reasons that are
not the message's, and with many in hand: a message that was in hand more than
once is therefore handled with no other such message beside it, which leaves the
count to the one that deserves it.
"""

import asyncio
import contextlib
import hashlib
import json
import logging
import threading
import time
import weakref
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from paho.mqtt.subscribeoptions import SubscribeOptions

from .atomic_io import write_text
from .mqtt import AGENT_SESSION_EXPIRY_SECONDS
from .subscriptions import (
    Binding,
    SubscriptionHub,
    decode_payload,
    is_durable_actor,
    safe_invoke,
)

logger: logging.Logger = logging.getLogger(__name__)

#: Seconds before each further try of a message whose callback raised.
RETRY_DELAYS: tuple[float, ...] = (2.0, 15.0)
#: How many times a message is tried before it is given up.
MAX_TRIES: int = len(RETRY_DELAYS) + 1
#: How many times the process may end while it handles a message the broker sent
#: again. More than the tries above: a power cut is nobody's failure.
MAX_DEATHS = 5
#: How long a message waits for its turn to be handled without another that was
#: in hand when a process ended. Not for ever: it may be what that one waits for.
ALONE_WAIT_S = 60.0
#: Where the tries of messages sent again are counted, in the agent's directory.
TRIES_FILE = "redelivery.json"
#: How long a count is kept: past the time the broker holds the message it is of.
_COUNT_KEPT_S = 24 * AGENT_SESSION_EXPIRY_SECONDS


class RedeliveryError(ValueError):
    """``redeliver=True`` where messages could not be delivered again."""

    @classmethod
    def unnamed(cls, agent: str, topic: str) -> "RedeliveryError":
        """An agent the broker cannot know again after a restart."""
        return cls(
            f"[{agent}] cannot subscribe to {topic!r} with redeliver=True: the agent has no name "
            "of its own, so after a restart the broker would not know it for the same one. "
            "Give it a name."
        )

    @classmethod
    def no_topic(cls, name: str) -> "RedeliveryError":
        """A declaration with nothing to redeliver."""
        return cls(
            f"agent {name!r} has redeliver=True and subscribes to nothing; it is for the "
            "messages of a topic, not for tasks"
        )


def remove_tries(agent_dir: Path) -> None:
    """Remove the counts kept in ``agent_dir``, for an agent that is being deleted."""
    (agent_dir / TRIES_FILE).unlink(missing_ok=True)


class TriesFile:
    """How often each message the broker sent again was begun and not finished."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._counts: dict[str, tuple[int, float]] | None = None
        #: The messages whose present try is in the counts.
        self._begun: set[str] = set()
        #: Held for a whole write, which takes the counts as they are by then:
        #: whichever write comes last is then also the newest.
        self._writing = threading.Lock()

    async def of(self, key: str) -> int:
        """How many tries of ``key`` were begun and not finished."""
        return (await self._loaded()).get(key, (0, 0.0))[0]

    async def begin(self, key: str) -> None:
        """Count one more try of ``key``, on disk before this returns."""
        counts = await self._loaded()
        counts[key] = (counts.get(key, (0, 0.0))[0] + 1, time.time())
        self._begun.add(key)
        await asyncio.to_thread(self._write)

    async def forget(self, key: str) -> None:
        """``key`` is done with, handled or given up."""
        self._begun.discard(key)
        if (await self._loaded()).pop(key, None) is not None:
            await asyncio.to_thread(self._write)

    def give_back(self, key: str) -> None:
        """Take the present try of ``key`` back: the agent was stopped, and the message is not to blame.

        Written here and now, not in a thread: the caller has been cancelled,
        and there may be no loop left to wait on one.
        """
        if self._counts is None or key not in self._begun:
            return
        self._begun.discard(key)
        tries, when = self._counts.pop(key)
        if tries > 1:
            self._counts[key] = (tries - 1, when)
        self._write()

    async def _loaded(self) -> dict[str, tuple[int, float]]:
        if self._counts is None:
            kept = await asyncio.to_thread(self._read)
            # Another message may have got here first, and counted since.
            if self._counts is None:
                self._counts = kept
        return self._counts

    def _read(self) -> dict[str, tuple[int, float]]:
        try:
            kept = json.loads(self._path.read_text(encoding="utf-8"))
            oldest = time.time() - _COUNT_KEPT_S
            return {
                str(key): (int(tries), float(when))
                for key, (tries, when) in kept.items()
                if float(when) > oldest
            }
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            logger.warning("Could not read %s, so its counts start over: %s", self._path, exc)
            return {}

    def _write(self) -> None:
        with self._writing:
            counts = dict(self._counts or {})
            try:
                if not counts:
                    self._path.unlink(missing_ok=True)
                    return
                self._path.parent.mkdir(parents=True, exist_ok=True)
                write_text(self._path, json.dumps(counts))
            except OSError as exc:
                # The message is still worth handling; only the count is at stake.
                logger.warning("Could not write %s: %s", self._path, exc)


#: The counts in use, by file: an agent's subscriptions share theirs, and one
#: started again in this process may overlap with the end of its last run.
_tries_files: weakref.WeakValueDictionary[Path, TriesFile] = weakref.WeakValueDictionary()

#: The turn each event loop gives the messages that are to be handled alone.
_alone: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    weakref.WeakKeyDictionary()
)


def _tries_file(path: Path) -> TriesFile:
    """The counts kept at ``path``, the same ones for everybody in this process."""
    tries = _tries_files.get(path)
    if tries is None:
        tries = _tries_files[path] = TriesFile(path)
    return tries


@contextlib.asynccontextmanager
async def _handled_alone() -> AsyncIterator[None]:
    """Wait until no other message that was in hand when a process ended is being handled.

    In the whole process, whichever agent it belongs to, since they end together.
    """
    mine = False
    turn = _alone.setdefault(asyncio.get_running_loop(), asyncio.Lock())
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(ALONE_WAIT_S):
            await turn.acquire()
            mine = True
    try:
        yield
    finally:
        if mine:
            turn.release()


class Delivery:
    """One message, from its arrival until the broker is told it was handled."""

    def __init__(self, message: Any, client: Any, again: bool) -> None:
        self.topic: str = str(message.topic)
        self.payload: Any = decode_payload(message.payload)
        self.mid: int = message.mid
        self.qos: int = message.qos
        #: The connection it came by last, which is the one to confirm it on.
        self.client = client
        #: Whether the broker had sent it before.
        self.again = again
        #: Whether its callback is done with it, handled or given up.
        self.done: bool = False
        #: What tells this message from another the broker gave the same number.
        self.digest: str = hashlib.sha256(
            f"{self.mid} {self.topic} ".encode() + bytes(message.payload)
        ).hexdigest()


def _stopping() -> bool:
    """Whether the worker this runs in has been cancelled.

    Asked of the task rather than read from the exception: a callback may turn
    its cancellation into another error, or return as if nothing was the matter,
    and one that awaits a task someone else cancelled raises the same exception
    without being stopped.
    """
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


class RedeliveryHub(SubscriptionHub):
    """The connection carrying one ``redeliver=True`` subscription of an actor.

    ``nth`` tells apart several subscriptions of the actor to the same ``topic``.
    """

    def __init__(self, actor: Any, topic: str, nth: int) -> None:
        super().__init__(actor, durable=True)
        # From the topic, so that after a restart each subscription finds its own
        # messages, and one the agent no longer makes is forgotten by the broker.
        self._name = f"{hashlib.sha256(topic.encode()).hexdigest()[:16]}-{nth}"
        self.PURPOSE: str | None = f"redeliver-{self._name}"
        self.topic = topic
        #: How many messages the broker may have sent and not been told of.
        self._window = self.QUEUE_MAX
        #: Those messages, by the broker's number for each.
        self._open: dict[int, Delivery] = {}
        self._tries = _tries_file(Path(actor._persistence_dir) / TRIES_FILE)

    def bind(self, topic: str, callback: Any, *, concurrency: int = 1) -> asyncio.Task[Any] | None:
        """Make the subscription, with room at the broker for ``concurrency`` messages at once."""
        started = super().bind(topic, callback, concurrency=concurrency)
        self._window = max(self._window, concurrency)
        # The window is what bounds this queue; a message dropped to make room
        # would be one the broker was told is handled.
        self._bindings[-1].queue = asyncio.Queue()
        return started

    def _session_kwargs(self) -> dict[str, Any]:
        kwargs = super()._session_kwargs()
        kwargs["properties"].ReceiveMaximum = min(self._window, 65_535)
        return {**kwargs, "manual_ack": True}

    def _subscribe_options(self) -> dict[str, Any]:
        # A retained message is sent when the subscription is made, and not at
        # every reconnect: until it is confirmed the broker holds it like any other.
        return {
            "options": SubscribeOptions(
                qos=self._qos(), retainHandling=SubscribeOptions.RETAIN_SEND_IF_NEW_SUB
            )
        }

    def _dispatch(self, message: Any) -> None:
        """Queue one message, and remember it until its callback is done with it."""
        client = self._client
        delivery = Delivery(message, client, bool(message.qos) and client.sent_before(message.mid))
        if not self._bindings:
            # Its callback failed too often. Left unconfirmed, it comes again
            # once the supervisor has restarted the actor.
            return
        binding = self._bindings[0]
        if not delivery.qos:
            if binding.queue.qsize() >= self._window:
                # Sent with no promise of delivery, so the broker does not hold
                # back however many there are.
                binding.dropped += 1
                return
        else:
            known = self._open.get(delivery.mid)
            if delivery.again and known is not None and known.digest == delivery.digest:
                # The connection dropped while it was here, and the broker sent
                # it again on the new one. It is being handled, or has been.
                known.client = client
                if known.done:
                    self._confirm(known)
                return
            self._open[delivery.mid] = delivery
        binding.queue.put_nowait(delivery)

    async def _invoke(self, binding: Binding, payload: Any) -> None:
        """Handle one message, trying again if its callback raises, and confirm it after."""
        delivery: Delivery = payload
        key = f"{self._name}:{delivery.digest}"
        failure: BaseException | None = None
        try:
            given_up = not await self._handle(binding, delivery, key)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        # BaseException, as in the shared hub: a `SystemExit` would end the process.
        except BaseException as error:
            failure, given_up = error, True
        if _stopping():
            # However the callback took it, its work may be half done.
            self._leave_with_broker(delivery)
            self._tries.give_back(key)
            raise asyncio.CancelledError
        if given_up:
            logger.error(
                "[%s] Gave up on a message on %s, which is lost: %s",
                self._actor.name,
                delivery.topic,
                f"its callback failed {MAX_TRIES} times"
                if failure is not None
                else f"the process ended {MAX_DEATHS} times while it was being handled again",
                exc_info=failure,
            )
        delivery.done = True
        self._confirm(delivery)
        if delivery.again:
            await self._tries.forget(key)
        if failure is not None:
            await self._record_failure(binding, failure)
        elif not given_up:
            self._record_success(binding)

    async def _handle(self, binding: Binding, delivery: Delivery, key: str) -> bool:
        """Run the callback. False for a message the process has ended on too often."""
        if not delivery.again:
            await self._try(binding, delivery)
            return True
        deaths = await self._tries.of(key)
        if deaths >= MAX_DEATHS:
            return False
        async with _handled_alone() if deaths else contextlib.nullcontext():
            await self._tries.begin(key)
            await self._try(binding, delivery)
        return True

    async def _try(self, binding: Binding, delivery: Delivery) -> None:
        """Run the callback until it returns, raising its last failure once the tries are spent."""
        for delay in RETRY_DELAYS:
            try:
                await safe_invoke(binding.callback, delivery.payload, self._actor, self._warned)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException as error:
                if _stopping():
                    raise
                logger.warning(
                    "[%s] A message on %s was not handled; trying it again in %gs",
                    self._actor.name,
                    delivery.topic,
                    delay,
                    exc_info=error,
                )
            else:
                return
            await asyncio.sleep(delay)
        await safe_invoke(binding.callback, delivery.payload, self._actor, self._warned)

    def _confirm(self, delivery: Delivery) -> None:
        """Tell the broker ``delivery`` was handled, if the connection it came by is up.

        If not, it stays known here as done, and is confirmed when the broker
        sends it again on the next one.
        """
        if self._open.get(delivery.mid) is not delivery or delivery.client is not self._client:
            return
        if delivery.client.confirm(delivery.mid, delivery.qos):
            del self._open[delivery.mid]

    def _leave_with_broker(self, delivery: Delivery) -> None:
        """Forget ``delivery`` unconfirmed, so that it is a new message when it comes again."""
        if self._open.get(delivery.mid) is delivery:
            del self._open[delivery.mid]

    def _unhandled(self, binding: Binding) -> int:
        """The messages that are lost with ``binding``: those sent with no promise of delivery."""
        lost = 0
        while not binding.queue.empty():
            delivery = binding.queue.get_nowait()
            binding.queue.task_done()
            if delivery.qos:
                self._leave_with_broker(delivery)
            else:
                lost += 1
        return lost


def hub_for_redelivery(actor: Any, topic: str, others: list[RedeliveryHub]) -> RedeliveryHub:
    """A hub for one more subscription of ``actor``, beside the ``others`` it has.

    Refused when the broker could not hold messages for the actor.
    """
    if not is_durable_actor(actor):
        raise RedeliveryError.unnamed(actor.name, topic)
    hub = RedeliveryHub(actor, topic, sum(other.topic == topic for other in others))
    others.append(hub)
    return hub
