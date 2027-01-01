# SPDX-License-Identifier: Apache-2.0
"""Base Actor - the foundation of the Actor Model framework.
Every agent IS an actor. Actors communicate via message passing only.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import dataclasses
import functools
import inspect
import json
import logging
import sys
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable, Coroutine, Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Protocol

from ..monitoring import actor_metrics
from ..monitoring.agent_metrics import RecentDurations
from ..monitoring.log_redaction import redact
from . import models, topic_bus
from .artifacts import ArtifactError
from .atomic_io import quarantine_unreadable, write_bytes
from .avatars import Avatar
from .cancellation import cancel_all_until_done
from .heartbeats import AgentHeartbeat
from .identity import derive_actor_id
from .labels import Label, LabelError, Labels, LabelSpec
from .manifests import AgentManifest
from .outbound import (
    CLOSED_INDEX,
    DASHBOARD,
    Answer,
    OptionsError,
    answer_topic,
    check_channel,
    check_options,
)
from .paths import agent_state_dir, resolve_state_dir
from .persistence.api import EPHEMERAL_KEYS, SQLITE_KEYS
from .persistence.pickle_store import encode_state, read_state_file
from .persistence.stores import get_db
from .questions import (
    CUT_SHORT,
    MAX_TEXT_CHARS,
    QUESTIONS_KEY,
    Question,
    QuestionIdError,
    answered,
    book_frame,
    book_of,
    checked_id,
    closing_reason,
    context_text,
    questions_in,
    questions_topic,
    same_question,
)
from .redelivery import RedeliveryHub, hub_for_redelivery
from .spawn_introduction import mark_introductions_changed
from .state_versions import Upgrade, declared_version, upgraded
from .subscriptions import SubscriptionHub, is_durable_actor
from .task_text import TaskEnvelope
from .topic_bus import StreamWindow
from .topics import AGENTS, agent_topic, own_topic_parts, wire_topic
from .turns import TURN_KEY, current_turn, is_task_topic, outside_any_turn, working_on

if TYPE_CHECKING:
    # Imported for type hints only — avoids a runtime import cycle (registry imports actor).
    from .persistence import PersistenceAPI
    from .registry import ActorRegistry


class SupervisorStrategy(str, Enum):
    """Restart strategy for supervised actors — inspired by Erlang/OTP.

    ONE_FOR_ONE   — restart only the crashed actor, leave siblings untouched.
                    Use for independent workers (weather-agent, news-agent, …).

    ONE_FOR_ALL   — if one supervised actor crashes, restart ALL siblings too.
                    Use when actors share state or have hard ordering dependencies.

    REST_FOR_ONE  — restart the crashed actor AND every actor that was registered
                    after it (i.e. downstream dependents).
                    Use when later actors depend on earlier ones being healthy first.
    """

    ONE_FOR_ONE = "one_for_one"
    ONE_FOR_ALL = "one_for_all"
    REST_FOR_ONE = "rest_for_one"


logger: logging.Logger = logging.getLogger(__name__)

#: Objects the per-heartbeat size walk may visit before it stops descending.
SIZE_WALK_BUDGET = 2000


def forbidden(command: str, *, protected: bool, essential: bool) -> bool:
    """Whether policy refuses this command, regardless of the actor's state.

    Two different questions. ``protected`` marks an agent defined in code rather
    than spawned, so a delete drops a registry entry nothing can recreate.
    ``essential`` marks one whose stop would take away the means of undoing it.
    A refusal for either reason is a rule about the agent, not about the moment,
    which is what separates it from a command declined because the state is
    wrong.

    Shared rather than reimplemented per entry point: the transports each had
    their own copy, and a copy is only ever as current as the last person to
    remember it.
    """
    return (protected and command == "delete") or (essential and command == "stop")


def has_stable_id(actor: object) -> bool:
    """Whether this actor's id survives a restart, and so can hold a broker session.

    An actor's id is stable when it was given one, as an agent main spawned is
    given the id its spawn registry keeps, or when it derives one from its name.
    Either way the same agent reconnects as the same client and resumes whatever
    the broker held for it. An anonymous actor is given a fresh id every
    incarnation, so a session kept under the old id is unreachable -- keeping
    one is not harmful, it is pointless, and it costs the broker state until it
    expires.
    """
    return bool(getattr(actor, "stable_id", False))


def _takes_actor_id(actor_class: Callable[..., Any]) -> bool:
    """Whether ``actor_class`` can be handed ``actor_id`` when it is called."""
    try:
        parameters = inspect.signature(actor_class).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "actor_id" or p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters)


def build_actor(
    actor_class: Callable[..., Actor], actor_id: str | None, kwargs: Mapping[str, Any]
) -> Actor:
    """``actor_class(**kwargs)``, running under ``actor_id`` when one is given.

    The id is handed to a constructor that takes it, and set on the actor once
    built otherwise, before anything has started: a catalogue class or a
    factory written without the parameter still runs under the id main keeps.
    """
    if actor_id and _takes_actor_id(actor_class):
        return actor_class(**kwargs, actor_id=actor_id)
    actor = actor_class(**kwargs)
    if actor_id:
        actor.actor_id = actor_id
        actor.stable_id = True
    return actor


class ActorState(str, Enum):
    """Where an actor is in its lifecycle."""

    IDLE = "idle"
    RUNNING = "running"
    STOPPED = "stopped"
    FAILED = "failed"


class MessageType(str, Enum):
    """What a message is asking of its recipient."""

    # Lifecycle
    START = "start"
    STOP = "stop"
    DELETE = "delete"
    # Communication
    TASK = "task"
    RESULT = "result"
    HEARTBEAT = "heartbeat"
    SPAWN = "spawn"
    # Internal
    TICK = "tick"
    STATUS_REQUEST = "status_request"
    STATUS_RESPONSE = "status_response"


#: How long a sender waits for room in a full mailbox before its message is
#: refused. Long enough to outlast a burst the recipient is working through,
#: and bounded so that one actor which has stopped reading cannot hold every
#: actor that writes to it.
MAILBOX_WAIT_S = 30.0

#: How long a listener waits before it tries the broker again.
RECONNECT_DELAY_S = 5.0

#: How often a waiting sender looks again for room.
_MAILBOX_POLL_S = 0.05

#: Message types that only report: losing one loses nothing a later one will
#: not say again.
_REPORT_TYPES = frozenset(
    {
        MessageType.HEARTBEAT,
        MessageType.TICK,
        MessageType.STATUS_REQUEST,
        MessageType.STATUS_RESPONSE,
    }
)


@dataclass
class Message:
    """One unit of communication between actors."""

    type: MessageType
    sender_id: str
    payload: Any = None
    reply_to: str | None = None
    message_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: float = field(default_factory=time.time)
    #: The chat turn this message is part of, taken from where it was made;
    #: "" for one that belongs to none. Its recipient works inside that turn.
    turn_id: str = field(default_factory=current_turn)

    @property
    def is_notification(self) -> bool:
        """Whether this only reports something, and asks nothing of its recipient.

        A heartbeat, a status exchange, or an alert for main's notification
        list. A full mailbox drops these at once: the sender is a supervisor or
        a monitor, which must not be held up by the actor it is reporting to.
        """
        if self.type in _REPORT_TYPES:
            return True
        return (
            self.type == MessageType.TASK
            and isinstance(self.payload, dict)
            and bool(self.payload.get("_monitor_notification"))
        )

    def to_dict(self) -> dict[str, Any]:
        """A JSON-serialisable form, for MQTT and the dashboard."""
        return {
            "type": self.type.value,
            "sender_id": self.sender_id,
            "payload": self.payload,
            "reply_to": self.reply_to,
            "message_id": self.message_id,
            "timestamp": self.timestamp,
        }


@dataclass
class ActorMetrics:
    """Running counters for one actor, reported in heartbeats.

    `messages_received` and `heartbeats` count the current process only; unlike
    `messages_processed` they are not restored after a restart.
    """

    messages_received: int = 0
    messages_processed: int = 0
    errors: int = 0
    start_time: float = field(default_factory=time.time)
    last_heartbeat: float = field(default_factory=time.time)
    tasks_completed: int = 0
    #: Tasks that raised or ran out of time; the latter are also `tasks_timed_out`.
    tasks_failed: int = 0
    tasks_timed_out: int = 0
    restart_count: int = 0  # incremented by Supervisor on each restart
    heartbeats: int = 0
    #: Messages this actor's mailbox had no room for and did not take.
    messages_refused: int = 0
    #: Model calls this actor recorded itself, through :meth:`Actor.record_llm_cost`:
    #: calls made outside the system's own providers, which record their own.
    llm_calls: int = 0
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0
    llm_cost_usd: float = 0.0

    @property
    def uptime(self) -> float:
        """Seconds since the actor started."""
        return time.time() - self.start_time


def is_coroutine_callable(fn: Any) -> bool:
    """Whether calling ``fn`` is known to return a coroutine: an async function or method,
    or an object whose ``__call__`` is one.
    """
    # The class's `__call__`, as Python itself looks it up when calling `fn`.
    call = inspect.getattr_static(type(fn), "__call__", None)
    return inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(call)


async def run_callable(fn: Callable[..., Any], *args: Any) -> Any:
    """Call ``fn`` with ``args`` and return its result, whatever kind of callable it is.

    A coroutine callable is awaited on the loop. Anything else runs on a worker
    thread, so a call that blocks -- a model's `predict`, a file read -- does not
    hold the event loop every other actor in the process shares. What a plain
    callable returns may still be awaitable -- a lambda around a coroutine
    function, an async function behind a plain decorator -- and is then awaited
    on the loop, rather than dropped unawaited.
    """
    if is_coroutine_callable(fn):
        return await fn(*args)
    result = await asyncio.to_thread(fn, *args)
    if inspect.isawaitable(result):
        return await result
    return result


#: The leaves of an agent's own topics that say how it is doing, in words: a log
#: line, an error and its traceback, an alert.
_REPORTS = frozenset({"logs", "errors", "alert"})


def _as_sent(topic: str, frame: dict[str, Any]) -> dict[str, Any]:
    """``frame`` as it goes out on ``topic``: each text redacted when it is an agent's report.

    Such words come from exceptions and programs as a log line's do, and the log
    is redacted where it is written. Anything on another topic is the agent's
    data, and is sent as it is.
    """
    parts = own_topic_parts(topic)
    if parts is None or parts[0] != AGENTS or len(parts) != 3 or parts[2] not in _REPORTS:
        return frame
    return {k: redact(v) if isinstance(v, str) else v for k, v in frame.items()}


def _as_coroutine_callback(callback: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """``callback`` as something the hub can await, whatever kind it was given; see
    :func:`run_callable`.
    """
    if is_coroutine_callable(callback):
        return callback
    return functools.partial(run_callable, callback)


#: How long an ask waits for its reply when the caller names no limit. The bug
#: this prevents is an unbounded wait, so the limit is generous: an agent that
#: calls a model or a device is slow and still healthy.
DEFAULT_ASK_TIMEOUT_S = 60.0


def ask_payload(payload: Any, *, task_id: str, reply_to: str) -> dict[str, Any]:
    """The TASK payload of an ask: the request, tagged so the reply finds its way back.

    A request that is not a dict travels as ``{"text": ...}``, which is what an
    agent that reads natural language expects. The two tags are the convention
    every agent already honours: ``_task_id`` is echoed on the RESULT, and
    ``_reply_to`` says where the RESULT goes.
    """
    body = dict(payload) if isinstance(payload, dict) else {"text": str(payload)}
    envelope: TaskEnvelope = {"_task_id": task_id, "_reply_to": reply_to}
    return {**body, **envelope}


class ReplyError(RuntimeError):
    """An agent answered an ask with an error, as the ``error`` of its reply says.

    Raised rather than returned so a caller cannot mistake it for an answer;
    ``reply`` is the whole payload, for a caller that reports what the agent
    said rather than that it failed.
    """

    def __init__(self, target: str, reply: dict[str, Any]) -> None:
        super().__init__(f"{target!r} answered with an error: {reply['error']}")
        self.target = target
        self.reply = reply


class AskError(RuntimeError):
    """An ask that could not be sent."""

    @classmethod
    def no_registry(cls, asker: str, target: str) -> AskError:
        """The error for ``asker`` asking ``target`` with no registry to find it in."""
        return cls(f"[{asker}] cannot ask {target!r}: no registry attached")

    @classmethod
    def mailbox_full(cls, target: str) -> AskError:
        """The error for asking ``target`` while its mailbox is full."""
        return cls(f"{target!r} is not taking messages: its mailbox is full")


class NotFoundError(LookupError):
    """An agent, or a question, that is not there to be asked or waited on."""

    @classmethod
    def agent(cls, target: str) -> NotFoundError:
        """The error for asking ``target`` when no agent by that name is running."""
        return cls(f"no agent named {target!r} is running")

    @classmethod
    def question(cls, asker: str, question_id: str) -> NotFoundError:
        """The error for ``asker`` waiting on ``question_id``, which names no question it asked."""
        return cls(f"[{asker}] no question with id {question_id!r}")


class NoAnswerError(asyncio.TimeoutError):
    """The time to wait for an answer passed.

    A `TimeoutError` (`asyncio.TimeoutError` is the same class), which is what
    callers catch.
    """

    @classmethod
    def from_agent(cls, target: str, timeout: float) -> NoAnswerError:
        """The error for ``target`` giving no answer within ``timeout`` seconds."""
        return cls(f"{target!r} did not answer within {timeout:g}s")

    @classmethod
    def to_question(cls, asker: str, text: str, timeout: float | None) -> NoAnswerError:
        """The error for no answer to ``asker``'s question ``text``, within ``timeout`` seconds
        when there was one.
        """
        waited = "" if timeout is None else f" within {timeout:g}s"
        return cls(f"[{asker}] no answer to {text[:60]!r}{waited}")


class QuestionClosedError(LookupError):
    """A question was closed by the agent that asked it, so no answer is coming.

    A `LookupError`, as for a question not there to wait on: code catching
    `TimeoutError` for a person who never answered does not take a close for one.
    """

    def __init__(self, question_id: str, reason: str) -> None:
        super().__init__(f"question {question_id!r} was closed: {reason}")
        #: The question closed, and why, as :meth:`Actor.close_question` was told.
        self.question_id = question_id
        self.reason = reason


class UnnamedModelError(KeyError):
    """A model key the agent's ``models`` does not declare."""

    def __init__(self, key: str, agent: str, named: str) -> None:
        super().__init__(f"no model {key!r} for {agent} (it names: {named})")


class NotBytesError(TypeError):
    """A key read with `Actor.recall_bytes` that holds something persist_bytes did not write."""

    def __init__(self, key: str, value: Any) -> None:
        super().__init__(f"{key!r} holds a {type(value).__name__}, not what persist_bytes writes")


class NotCallableError(TypeError):
    """A subscription given something that cannot be called with a payload."""

    def __init__(self, topic: str, callback: Any) -> None:
        super().__init__(f"subscribe({topic!r}) needs a callable callback, got {callback!r}")


class AskHost(Protocol):
    """What :func:`ask_through` needs of the actor asking: the actor surface
    every mixin host already declares.
    """

    name: str
    actor_id: str
    _registry: Any
    _result_futures: Any

    async def send(self, target_id: str, msg_type: Any, payload: Any) -> bool:
        """Send ``target_id`` a message of ``msg_type`` carrying ``payload``; whether it was
        delivered.
        """
        ...


async def ask_through(
    host: AskHost, target: str, payload: Any, *, timeout: float = DEFAULT_ASK_TIMEOUT_S
) -> Any:
    """Send the agent called ``target`` a task on ``host``'s behalf and wait for its reply.

    The body of :meth:`Actor.ask`, callable on anything with an actor's surface,
    so a mixin asks through its host the way the actor itself would. See
    :meth:`Actor.ask` for the contract.
    """
    if host._registry is None:
        raise AskError.no_registry(host.name, target)
    actor = host._registry.find_by_name(target)
    if actor is None:
        raise NotFoundError.agent(target)
    task_id = f"ask_{uuid.uuid4().hex[:12]}"
    future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
    host._result_futures[task_id] = future
    try:
        taken = await host.send(
            actor.actor_id,
            MessageType.TASK,
            ask_payload(payload, task_id=task_id, reply_to=host.actor_id),
        )
        if taken is False:
            raise AskError.mailbox_full(target)
        try:
            reply = await asyncio.wait_for(future, timeout=timeout)
        except TimeoutError:
            raise NoAnswerError.from_agent(target, timeout) from None
    finally:
        host._result_futures.pop(task_id, None)
    return reply_value(reply, task_id=task_id, target=target)


def reply_value(reply: Any, *, task_id: str, target: str) -> Any:
    """What an ask returns from the RESULT payload it was answered with.

    The correlation id is stripped, so the caller sees the agent's answer and
    nothing of the plumbing. A reply whose ``error`` is set is an agent saying
    it failed -- the shape a decorated function's exception takes, and what
    the dynamic agents' ``send_to`` returns on failure -- and is raised rather
    than handed back as a value, so a caller cannot mistake it for an answer.
    """
    if not isinstance(reply, dict):
        return reply
    if reply.get("error"):
        raise ReplyError(target, reply)
    cleaned = {k: v for k, v in reply.items() if k != "_task_id"}
    # "task" is the older spelling of the id, still echoed by some agents; an
    # agent that uses the key for its own text keeps it.
    if cleaned.get("task") == task_id:
        del cleaned["task"]
    return cleaned


def declared_topics(value: Any) -> tuple[str, ...]:
    """``SUBSCRIBES`` or ``PUBLISHES`` as a tuple of topics: one string, several, or none."""
    if isinstance(value, str):
        return (value,) if value else ()
    return tuple(str(topic) for topic in value or () if topic)


#: Whether `Actor.spawn` leaves the child it builds stopped: see `born_stopped`.
_BORN_STOPPED: ContextVar[bool] = ContextVar("born_stopped", default=False)


@contextlib.contextmanager
def born_stopped() -> Iterator[None]:
    """Within this block, `Actor.spawn` builds its child and does not start it.

    For putting back an agent that was stopped on purpose when the process last
    ran. The child is registered and known to the supervisor, in the state a
    stop leaves an actor in, so it is listed and can be started; ``on_start``
    and ``on_stop`` are not called, and nothing of it runs. A context variable
    rather than an argument, since a spawn from a config goes through a helper
    per kind of agent, and through a task of its own when packages are
    installed first: a task started inside the block keeps the setting.
    """
    token = _BORN_STOPPED.set(True)
    try:
        yield
    finally:
        _BORN_STOPPED.reset(token)


def _check_asking(
    options: Sequence[str], *, free_text: bool, label: object, takes_words: bool
) -> None:
    """Refuse what cannot be asked together: words with options or a label, or where none reach.

    Without ``free_text`` a question needs options. Raised before anything is
    recorded or sent.
    """
    if not free_text:
        if not options:
            raise OptionsError.none()
        return
    if options:
        raise OptionsError.free_text_with_options()
    if label is not None:
        raise LabelError.free_text()
    if not takes_words:
        raise OptionsError.free_text_on_node()


def _free_text_flag(question: Question) -> dict[str, Any]:
    """What a question's chat message carries to say it is answered in words: nothing, or that."""
    return {"free_text": True} if question.free_text else {}


class Actor(ABC):
    """Base Actor class. All agents inherit from this.
    Actors are fully async and communicate only through messages.
    """

    #: Which of the dashboard's ready-made characters stands for agents of this
    #: class; empty for a character drawn from the agent's name.
    AVATAR_KIND: ClassVar[str] = ""

    def __init__(
        self,
        actor_id: str | None = None,
        name: str | None = None,
        persistence_dir: str | None = None,
        mailbox_size: int = 1000,
        avatar: Avatar | None = None,
    ) -> None:
        #: The character the dashboard draws for this actor, carried in every
        #: heartbeat: the one a spawn asked for, else this class's kind, else
        #: nothing, and the dashboard draws one from the name.
        self.avatar: Avatar = (
            dict(avatar)
            if avatar is not None
            else ({"kind": self.AVATAR_KIND} if self.AVATAR_KIND else {})
        )
        if actor_id:
            self.actor_id = actor_id
        elif name:
            # Deterministic UUID from name — same name always gets same ID across restarts
            self.actor_id = derive_actor_id(name)
        else:
            self.actor_id: str = str(uuid.uuid4())
        #: Whether the id outlives this incarnation: given, or derived from the
        #: name. See `has_stable_id`.
        self.stable_id: bool = bool(actor_id or name)
        self.name: str = name or f"actor-{self.actor_id[:8]}"
        self.state = ActorState.IDLE
        #: Why restarting this actor cannot help, once it has failed for a reason
        #: a restart in the same process would meet again, such as a module that
        #: is not installed. The Supervisor leaves such an actor failed rather than
        #: restarting it in a loop; a restart someone asks for still happens.
        self.restart_futile: str | None = None
        self.metrics: ActorMetrics = ActorMetrics()

        # Async mailbox (inbox)
        self._mailbox: asyncio.Queue[Any] = asyncio.Queue(maxsize=mailbox_size)
        #: When the message being handled was taken up, on the monotonic clock;
        #: None between messages.
        self._handling_since: float | None = None
        #: What recent messages waited and took, for the percentiles in the
        #: metrics frame. See `wactorz.monitoring.actor_metrics`.
        self._queue_waits = RecentDurations()
        self._message_durations = RecentDurations()
        self._outbox: dict[str, asyncio.Queue[Any]] = {}  # actor_id -> queue ref

        # Registry reference (set by ActorSystem)
        self._registry: ActorRegistry | None = None
        self._mqtt_client: Any | None = None
        self._mqtt_broker: str = "localhost"
        self._mqtt_port: int = 1883

        #: The node this actor runs on, empty when it runs on main. Set by the
        #: node runner on the agents it starts; every heartbeat carries it, so
        #: the dashboard can place an agent without having to ask which node
        #: claimed it. The empty string is what the rest of the framework means
        #: by local — see main's `is_target_local`.
        self._node: str = ""
        #: Whether a person's answer in words can reach this actor, so it may ask
        #: for one (`ask_operator(free_text=True)`). Here the server hands it
        #: over in this process; on a node the runner sets it, true only while
        #: the node enforces main's signature on the topic the answer comes by.
        self._takes_words: bool = True

        #: The one broker connection this actor's subscriptions share, made on
        #: the first `subscribe`. None until then, so an actor that never
        #: subscribes never connects for it.
        self._sub_hub: SubscriptionHub | None = None
        #: The connections of its ``redeliver=True`` subscriptions, one for each.
        self._redelivery_hubs: list[RedeliveryHub] = []
        #: Rolling windows by topic, from `window`. One per topic: a second call
        #: for the same topic returns the window that has been filling.
        self._windows: dict[str, StreamWindow] = {}

        # Persistence
        # Use name as persistence folder so it survives restarts with same name
        # Falls back to actor_id for anonymous actors

        # `resolve_state_dir` rather than a literal: where durable state lives is
        # one question with one answer (explicit argument, else
        # `WACTORZ_STATE_DIR`, else `./state`). The old `./actor_state` default
        # was a second opinion that disagreed with the resolver, so a caller who
        # omitted the argument wrote somewhere nothing else would look.
        # Through `agent_state_dir`, so a name like `..` is refused rather than
        # walking out of the state directory it was given.
        # Only named here: the directory is made when the actor starts, or when
        # `state_dir` is first asked for, so an actor can be built without
        # touching the disk.
        self._persistence_dir = agent_state_dir(persistence_dir or resolve_state_dir(), self.name)
        self._persistent_state: dict[str, Any] = {}
        #: Without a persistence API: the pickled bytes of each value in the
        #: state file that would not unpickle, written back until set again.
        self._unreadable_state: dict[str, bytes] = {}

        # Unified persistence API — set by ActorSystem if available,
        # otherwise falls back to legacy pickle behavior
        self._persistence_api: PersistenceAPI | None = None

        # Protection — if True, delete is refused. These are agents defined in
        # code rather than spawned, so deleting one drops a spawn-registry entry
        # that nothing can recreate from the interface.
        self.protected: bool = False

        # Essential — if True, stop is refused as well. Reserved for an agent the
        # user would be stopping their own way of undoing it: everything else can
        # be stopped and started again from its card.
        self.essential: bool = False

        # Supervisor reference — set by Supervisor when this actor is registered under it
        self.supervisor_id: str | None = None

        # Handlers
        self._handlers: dict[MessageType, Callable[..., Any]] = {}
        #: Correlation id → the future waiting on that request's RESULT.
        #: Populated by whoever sends a TASK carrying `_task_id`; settled by
        #: `_resolve_pending_result` as the RESULT is received, ahead of the
        #: mailbox, so a handler waiting on it is not in its own way.
        self._result_futures: dict[str, asyncio.Future[Any]] = {}
        #: The manifest this actor last published, as it published it (see
        #: `_send_manifest`). Main reads its own agents' manifests from here
        #: rather than from the broker, where any node may publish one under
        #: their names.
        self._published_manifest: AgentManifest | None = None
        #: Who waits for the person's answer to a question, by question id:
        #: one future per question, and how many waiters share it.
        self._answer_waiters: dict[str, tuple[asyncio.Future[str], int]] = {}
        #: Whether this actor already listens on its own answer topic.
        self._hearing_answers = False
        #: The task sending each question still being sent, by question id: one
        #: per question, so two asking at once send it once.
        self._deliveries: dict[str, asyncio.Task[None]] = {}
        self._setup_default_handlers()

        # Background tasks
        self._tasks: list[asyncio.Task[Any]] = []
        #: This run's stop, once one is asked for; see stop(). Cleared by start().
        self._stopped: asyncio.Task[None] | None = None
        #: Whether tasks of this actor are being cancelled and waited for; see stop().
        self._ending_tasks = False
        #: The models this actor names, each with the path it is read at here.
        #: Filled when it starts, from `declared_models`, unless whoever built it
        #: -- a node, a spawn of generated code -- already did.
        self._artifacts: dict[str, dict[str, Any]] = {}
        #: What `load_model` has loaded, by key, so a model is read once.
        self._loaded_models: dict[str, Any] = {}
        #: Whether each loaded key was read with ``allow_code``, so a swap
        #: reads the new version the way the program read the old one.
        self._model_load_flags: dict[str, bool] = {}

        logger.info("[%s] Actor created with id=%s", self.name, self.actor_id)

    # ─── Lifecycle ────────────────────────────────────────────────────────────

    async def start(self) -> None:
        """Start the actor's event loop, once a stop still under way has finished."""
        await self._stop_finished()
        self._stopped = None
        self.state = ActorState.RUNNING
        self.metrics.start_time = time.time()
        await asyncio.to_thread(self._persistence_dir.mkdir, parents=True, exist_ok=True)
        await self._load_persistent_state()
        await self._bring_state_up_to_date(self.state_version, self._class_upgrade())
        await self._resolve_models()
        # Restore the message count from a previous run — but only into a fresh
        # instance. The supervisor restarts by building a new actor, whose count
        # is zero; the start command restarts *this* object, whose count is
        # already the live total. Adding the persisted value there counts every
        # message twice, and again on each subsequent stop/start.
        if self.metrics.messages_processed == 0:
            saved_msgs = self.recall("_messages_processed", {})
            if isinstance(saved_msgs, dict) and saved_msgs.get("count"):
                self.metrics.messages_processed = int(saved_msgs["count"])
        await self.on_start()
        if self._published_manifest is None:
            await self._announce_declared()
        self._redact_kept_questions()
        # A question asked before a restart is still open: listen for its
        # answer, which goes to `on_operator_answer` since nothing awaits it,
        # and say again what the book holds, for a reader that missed it. A
        # permission is closed instead: what waited for it did not survive.
        still_open = self.open_questions()
        for question in still_open:
            if question.permission:
                await self.close_permission(question.id, CUT_SHORT)
        if any(not question.permission for question in still_open):
            self._hear_answers()
        if self.questions():
            await self._publish_questions()
        # A question recorded but never sent, its sending cut short by a stop or
        # a crash: sent now, or nobody would ever see it.
        for question in still_open:
            if not question.permission and not question.sent:
                self._deliver(question)
        # Outside whatever turn started this actor: each message brings its own.
        self._tasks.append(asyncio.create_task(outside_any_turn(self._message_loop, self.name)))
        self._tasks.append(asyncio.create_task(outside_any_turn(self._heartbeat_loop, self.name)))
        self._tasks.append(asyncio.create_task(outside_any_turn(self._command_listener, self.name)))
        await self._publish_status()
        logger.info("[%s] Actor started.", self.name)

    async def stop(self) -> None:
        """Gracefully stop the actor, once per run however many ask.

        A second stop -- a replace or a migration that reaches an actor the
        supervisor also stops, or shutdown meeting a delete -- would run
        ``on_stop`` and the state saves again. It waits for the first to finish
        instead, and returns: a caller that goes on to act on the stopped actor,
        such as a delete purging its state, then acts after the stop and not
        during it. ``start()`` begins a new run.

        The stop is a task of its own, so whoever asked can be cancelled without
        cutting it short. They learn of it once the actor has cleaned up and
        saved, or a host that ends on it would close the loop too soon. Unless it
        is the stop that cancels them: a task of this actor that asked, however
        far down, is waited for by the stop, and must not wait for it in turn.
        """
        if self._stopped is not None:
            await self._stop_finished()
            return
        self._stopped = asyncio.create_task(
            self._stop_once(asyncio.current_task()), name=f"stop-{self.name}"
        )
        stopping = self._stopped
        cancelled = False
        while not stopping.done():
            try:
                await asyncio.wait({stopping})
            except asyncio.CancelledError:
                if self._ending_tasks:
                    raise
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError
        stopping.result()

    async def _stop_finished(self) -> None:
        """Wait for a stop under way, if there is one, however it ends."""
        if self._stopped is not None and not self._stopped.done():
            await asyncio.wait({self._stopped})

    async def _stop_once(self, asker: asyncio.Task[Any] | None) -> None:
        """What stopping does: wind down, clean up, save, and say so.

        A cancellation arriving here is the event loop being closed, which cancels
        every task there is. It is remembered and raised at the end, so that the
        steps left, saving above all, still run.
        """
        self.state: ActorState = ActorState.STOPPED
        cancelled = False
        try:
            await self._wind_down_tasks(asker)
        except asyncio.CancelledError:
            cancelled = True
        # Each window holds a broker connection of its own, and a restart builds
        # a new actor with windows of its own.
        self._close_windows()
        # Its connection has just been wound down. Kept, its subscriptions would be
        # joined by the ones `on_start` makes in the next run, and every message
        # handled once for each.
        self._forget_subscriptions()
        # A failure in either is said and the stop goes on: the actor still has
        # to come off the broker and out of the registry, and an agent's own
        # `on_stop` is code nobody here wrote.
        cancelled = await self._run_on_stop() or cancelled
        try:
            await asyncio.shield(self._save_persistent_state())
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            logger.exception(
                "[%s] Could not save state while stopping; what it last persisted may be lost",
                self.name,
            )

        # ── Persist message count so overview survives restarts ──────────
        if self.metrics.messages_processed > 0:
            self.persist("_messages_processed", {"count": self.metrics.messages_processed})

        # ── Persist final cost metrics (for LLM-backed agents) ─────────
        # Cost data lives in-memory and dies with the agent object.
        # Persist it so the UI can show lifetime costs for deleted agents.
        if hasattr(self, "total_cost_usd") and getattr(self, "total_cost_usd", 0) > 0:
            self.persist(
                "_final_cost",
                {
                    "input_tokens": getattr(self, "total_input_tokens", 0),
                    "output_tokens": getattr(self, "total_output_tokens", 0),
                    "cost_usd": round(getattr(self, "total_cost_usd", 0), 6),
                    "name": self.name,
                    "stopped_at": time.time(),
                },
            )

        # ── Publish final metrics before the agent disappears ──────────
        # The heartbeat loop is already cancelled at this point, so this
        # is the UI's last chance to capture cost/usage data.
        try:
            final_metrics = self._build_metrics()
            final_metrics["final"] = True  # signals UI this is the last message
            await self._mqtt_publish(
                agent_topic(self.actor_id, "metrics"),
                final_metrics,
            )
        except Exception:  # noqa: S110  # a last telemetry frame, sent on the way out
            pass

        await self._publish_status()
        # ── Unregister from TopicBus ───────────────────────────────────
        # Remove this agent's TopicContract so the planner doesn't wire
        # against topics from stopped/deleted/replaced agents.
        try:
            bus = topic_bus.get_topic_bus()
            if bus:
                bus.unregister(self.name, self.actor_id, self._node)
        except Exception:  # noqa: S110  # TopicBus is optional; not being registered is not fatal
            pass  # TopicBus not initialised or unavailable — not fatal
        actor_metrics.forget(self.name)
        logger.info("[%s] Actor stopped.", self.name)
        if cancelled:
            raise asyncio.CancelledError

    def _forget_subscriptions(self) -> None:
        """Drop what this run subscribed to, its connection being closed already."""
        self._sub_hub = None
        self._redelivery_hubs = []
        self._hearing_answers = False

    async def _run_on_stop(self) -> bool:
        """Run ``on_stop`` to its end or its time limit; True if cancelled while waiting.

        In a task of its own, which tells apart the two cancellations that can come
        out of it. One raised inside ``on_stop`` -- it awaited a task it had just
        cancelled, the ordinary way to end one -- is its own failure. Taken for a
        cancellation of the stop, it would end the shutdown of every other actor.
        """
        hook = asyncio.create_task(self.on_stop(), name=f"on-stop-{self.name}")
        cancelled = False
        deadline = time.monotonic() + self.ON_STOP_TIMEOUT
        while not hook.done() and (left := deadline - time.monotonic()) > 0:
            try:
                await asyncio.wait({hook}, timeout=left)
            except asyncio.CancelledError:
                cancelled = True
        if not hook.done():
            logger.warning(
                "[%s] on_stop did not finish within %gs; stopping without it.",
                self.name,
                self.ON_STOP_TIMEOUT,
            )
            await cancel_all_until_done([hook], timeout=self.TASK_SHUTDOWN_TIMEOUT)
        elif hook.cancelled():
            if not cancelled:
                logger.warning(
                    "[%s] on_stop was cut short by a cancellation of its own, most likely "
                    "from awaiting a task it had cancelled; stopping anyway",
                    self.name,
                )
        elif (error := hook.exception()) is not None:
            logger.error("[%s] on_stop failed; stopping anyway", self.name, exc_info=error)
        return cancelled

    #: How long stop() waits for a cancelled task before giving up on it.
    TASK_SHUTDOWN_TIMEOUT = 5.0
    #: How long stop() waits for ``on_stop``. Generous, since a cleanup may have a
    #: device or a job to wind down; without a limit one that hangs would hold up
    #: its own restart, and the shutdown of every actor after it.
    ON_STOP_TIMEOUT = 30.0

    async def _discard_child(self, child: Actor) -> None:
        """Stop and unregister a child whose start did not complete."""
        with contextlib.suppress(Exception):
            await child.stop()
        if self._registry:
            with contextlib.suppress(Exception):
                await self._registry.unregister(child.actor_id)

    def run_detached(
        self, coro: Coroutine[Any, Any, Any], *, name: str | None = None
    ) -> asyncio.Task[Any]:
        """Run ``coro`` alongside the actor, as a task the actor owns.

        For work the caller does not wait for. A bare ``asyncio.create_task``
        keeps no reference, so the task can be garbage-collected part-way
        through, and nothing cancels it when the actor stops: it goes on
        running against an actor, or a system, that has already shut down.
        This one is held in ``_tasks`` until it ends, so ``stop()`` cancels and
        waits for it like the actor's own loops, and a failure is logged rather
        than surfacing as "exception never retrieved" whenever it is collected.
        """
        task = asyncio.create_task(coro, name=name)
        if self.state == ActorState.STOPPED:
            # Too late to own it: stop() sets this before winding tasks down,
            # so one added now would be cleared without being cancelled.
            task.cancel()
            logger.debug("[%s] Not starting %s: the actor has stopped", self.name, task.get_name())
            return task
        self._tasks.append(task)
        task.add_done_callback(self._forget_detached)
        return task

    def _forget_detached(self, task: asyncio.Task[Any]) -> None:
        """Drop a finished detached task, reporting how it failed if it did."""
        # Already gone when stop() cleared the list while winding down.
        if task in self._tasks:
            self._tasks.remove(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error(
                "[%s] Background task %s failed", self.name, task.get_name(), exc_info=error
            )

    async def _wind_down_tasks(self, asker: asyncio.Task[Any] | None = None) -> None:
        """Cancel the actor's own tasks and wait for them to actually finish.

        ``cancel()`` only requests cancellation. Returning without awaiting left
        a task that was part-way through a message to unwind after ``stop()``
        had already reported the actor stopped — and since the task list was
        never cleared, starting the actor again ran a second message loop, a
        second heartbeat and a second command listener alongside the ones still
        winding down, so every command was handled twice.

        The task this runs in is left alone, and so is ``asker``, the one that
        asked for the stop: a stop command arrives on the command listener, and
        waiting for a task that is itself waiting for the stop would never end.
        Each loop is written to exit once the state is STOPPED, which is already set.
        """
        spared = (asyncio.current_task(), asker)
        others = [task for task in self._tasks if task not in spared]
        self._ending_tasks = True
        try:
            if others:
                # Bounded: a task that will not unwind must not hold up shutdown.
                # Each is asked again while it keeps running: on Python 3.11 a
                # cancellation that lands inside a wait_for is discarded, and
                # the broker and Home Assistant clients both wait that way, so one
                # request can leave stop() waiting out the whole timeout.
                # cancel_all_until_done never uses wait_for itself, for the same
                # reason: a caller cancelled while waiting here still learns it was.
                still_running = await cancel_all_until_done(
                    others, timeout=self.TASK_SHUTDOWN_TIMEOUT
                )
                if still_running:
                    logger.warning(
                        "[%s] %d task(s) did not stop within %gs.",
                        self.name,
                        len(still_running),
                        self.TASK_SHUTDOWN_TIMEOUT,
                    )
        # CancelledError is deliberately not caught. Swallowing it consumes the
        # caller's own cancellation: the supervisor's watch loop was cancelled
        # here while stopping an actor, never saw the error, resumed its poll
        # loop, and left Supervisor.stop() awaiting a task that could no longer
        # finish. Clearing the task list still happens either way.
        finally:
            self._ending_tasks = False
            self._tasks.clear()

    # ─── Message Loop ─────────────────────────────────────────────────────────

    async def _message_loop(self) -> None:
        """Main message processing loop."""
        while self.state not in (ActorState.STOPPED, ActorState.FAILED):
            try:
                msg = await asyncio.wait_for(self._mailbox.get(), timeout=1.0)
                self.metrics.messages_received += 1
                # Only count meaningful messages — not heartbeats, status pings, lifecycle
                _noise = {
                    MessageType.HEARTBEAT,
                    MessageType.STATUS_REQUEST,
                    MessageType.STATUS_RESPONSE,
                    MessageType.STOP,
                }
                counted = msg.type not in _noise
                if counted:
                    self.metrics.messages_processed += 1
                    self._message_waited(msg)
                self._handling_since = time.monotonic()
                try:
                    await self._dispatch(msg)
                finally:
                    if counted:
                        self._message_handled(time.monotonic() - self._handling_since)
                    self._handling_since = None
                self._mailbox.task_done()

            except TimeoutError:
                continue
            except asyncio.CancelledError:
                break
            except Exception:
                self.metrics.errors += 1
                logger.exception("[%s] Error in message loop", self.name)

    def _message_waited(self, msg: Message) -> None:
        """Record how long ``msg`` sat in the mailbox, from when it was made."""
        waited = max(0.0, time.time() - msg.timestamp)
        self._queue_waits.add(waited)
        actor_metrics.QUEUE_WAIT.labels(actor_name=self.name).observe(waited)

    def _message_handled(self, seconds: float) -> None:
        """Record how long the handler took over one message."""
        self._message_durations.add(seconds)
        actor_metrics.MESSAGE_DURATION.labels(actor_name=self.name).observe(seconds)

    def _resolve_pending_result(self, msg: Message) -> bool:
        """Settle a waiting future from a RESULT's correlation id.

        Request/reply is a convention rather than a framework feature: the
        sender tags a TASK with `_task_id` and blocks on a future keyed by it,
        and the recipient echoes that id back.

        It belongs here, ahead of every handler, so that any actor can receive a
        reply without opting in — a per-agent implementation makes the ability
        depend on which agent is receiving. Called on receipt, before the
        mailbox, and again at dispatch for a reply handed in by another route.
        Returns True when the message was a reply someone was waiting for, in
        which case there is nothing left to dispatch: the caller already has it.
        """
        if msg.type != MessageType.RESULT or not isinstance(msg.payload, dict):
            return False
        # "task" is the older spelling and still on the wire from some agents.
        fid = msg.payload.get("_task_id") or msg.payload.get("task")
        future = self._result_futures.get(fid) if fid else None
        if future is None:
            return False
        if not future.done():
            future.set_result(msg.payload)
        return True

    async def _dispatch(self, msg: Message) -> None:
        """Dispatch message to the appropriate handler, inside the turn it belongs to."""
        with working_on(msg.turn_id, self.name):
            if self._resolve_pending_result(msg):
                return
            handler = self._handlers.get(msg.type)
            if handler:
                await handler(msg)
            else:
                await self.handle_message(msg)

    def _setup_default_handlers(self) -> None:
        self._handlers = {
            MessageType.START: self._handle_lifecycle,
            MessageType.STOP: self._handle_lifecycle,
            MessageType.STATUS_REQUEST: self._handle_status_request,
            MessageType.HEARTBEAT: self._handle_heartbeat_msg,
        }

    async def _handle_lifecycle(self, msg: Message) -> None:
        """Apply a lifecycle message through the one implementation of it.

        Message-passing is another way to ask for the same thing, not another
        set of rules: START/STOP all route through `apply_command`,
        so an essential actor refuses a STOP message exactly as it refuses the
        REST and dashboard routes, and the supervision release happens once
        rather than per entry point.
        """
        await self.apply_command(msg.type.value)

    async def _handle_status_request(self, msg: Message) -> None:
        status = self.get_status()
        # Reply to sender_id (always), reply_to is optional override
        target = msg.reply_to or msg.sender_id
        if target:
            await self.send(target, MessageType.STATUS_RESPONSE, status)

    async def _handle_heartbeat_msg(self, msg: Message) -> None:
        pass  # Monitor actor handles these

    # ─── Heartbeat ────────────────────────────────────────────────────────────

    async def _heartbeat_loop(self, interval: float = 10.0) -> None:
        """Periodically publish heartbeat via MQTT."""
        # Publish immediately on start so monitor sees agent right away
        await asyncio.sleep(0.5)
        self.metrics.heartbeats += 1
        await self._mqtt_publish(agent_topic(self.actor_id, "heartbeat"), self._build_heartbeat())
        await self._mqtt_publish(agent_topic(self.actor_id, "metrics"), self._build_metrics())
        while self.state not in (ActorState.STOPPED, ActorState.FAILED):
            try:
                await asyncio.sleep(interval)
                hb = self._build_heartbeat()
                self.metrics.heartbeats += 1
                self.metrics.last_heartbeat = time.time()
                await self._mqtt_publish(agent_topic(self.actor_id, "heartbeat"), hb)
                await self._mqtt_publish(
                    agent_topic(self.actor_id, "metrics"), self._build_metrics()
                )
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("[%s] Heartbeat error: %s", self.name, e)

    def _estimate_memory_mb(self) -> float:
        """Bounded deep-size walk over this actor's own data structures.

        Bounded in breadth as well as depth: the walk runs on the event loop on
        every heartbeat, so it stops after ``SIZE_WALK_BUDGET`` objects and its
        cost stays flat however far the actor's state has grown. Past that point
        the result is a lower bound rather than a full accounting.
        Uses only sys.getsizeof — no new deps, works on Windows.
        """
        seen: set[int] = set()

        def _deep(obj: object, depth: int) -> int:
            if depth > 5 or len(seen) >= SIZE_WALK_BUDGET:
                return 0
            oid = id(obj)
            if oid in seen:
                return 0
            seen.add(oid)
            sz = sys.getsizeof(obj)
            if isinstance(obj, dict):
                sz += sum(_deep(k, depth + 1) + _deep(v, depth + 1) for k, v in obj.items())
            elif isinstance(obj, (list, tuple, set, frozenset)):
                sz += sum(_deep(item, depth + 1) for item in obj)
            return sz

        total = 0
        for attr in ("_persistent_state", "_outbox", "metrics"):
            val = getattr(self, attr, None)
            if val is not None:
                total += _deep(val, 0)
        # Rough proxy for messages sitting in the mailbox (~512 B each)
        total += self._mailbox.qsize() * 512
        return total / (1024 * 1024)

    def _build_heartbeat(self) -> AgentHeartbeat:
        """What this actor reports every heartbeat.

        No CPU figure: actors share one process, and so one CPU reading, which
        the monitor publishes once on `system/host`. Measured per actor it was
        that same number under every agent's name.
        """
        return {
            "actor_id": self.actor_id,
            "name": self.name,
            "timestamp": time.time(),
            "state": self.state.value,
            "memory_mb": self._estimate_memory_mb(),
            "task": self._current_task_description(),
            "protected": self.protected,
            "essential": self.essential,
            "node": self._node,
            "avatar": self.avatar,
        }

    def _build_metrics(self) -> dict[str, Any]:
        metrics = {
            "actor_id": self.actor_id,
            "messages_processed": self.metrics.messages_processed,
            "errors": self.metrics.errors,
            "uptime": self.metrics.uptime,
            "tasks_completed": self.metrics.tasks_completed,
            "tasks_failed": self.metrics.tasks_failed,
            "tasks_timed_out": self.metrics.tasks_timed_out,
            "restart_count": self.metrics.restart_count,
        }
        if self.metrics.llm_calls:
            # The keys the dashboard reads from an LLM agent, so a card shows
            # spend the same way whichever way the model was called.
            metrics["cost_usd"] = round(self.metrics.llm_cost_usd, 6)
            metrics["input_tokens"] = self.metrics.llm_input_tokens
            metrics["output_tokens"] = self.metrics.llm_output_tokens
            metrics["llm_calls"] = self.metrics.llm_calls
        # The recent p50 and p95, once there are any: how a node's actors, which
        # serve no `/metrics`, report what waiting and handling take.
        metrics.update(self._queue_waits.summary("queue_wait"))
        metrics.update(self._message_durations.summary("message"))
        return metrics

    LIFECYCLE_COMMANDS = ("start", "stop", "delete")

    def _release_from_supervision(self) -> None:
        """Tell the supervisor this actor is leaving deliberately.

        The Erlang unlink. Stopping without it is indistinguishable from
        crashing, so the heartbeat-silence watchdog fires ~35s later and
        restarts the actor that was just deliberately stopped.
        """
        if self._registry and hasattr(self._registry, "_supervisor_ref"):
            sup = self._registry._supervisor_ref
            if sup is not None:
                sup.release(self.name)

    def _leave_supervision(self) -> None:
        """Tell the supervisor this actor is gone for good: deleted, or ended itself.

        Stronger than :meth:`_release_from_supervision`, which keeps the entry so
        a stopped actor can be supervised again when it starts. An actor that
        will not come back needs no entry, and a kept one holds what the actor
        was built from until the process exits.
        """
        if self._registry and hasattr(self._registry, "_supervisor_ref"):
            sup = self._registry._supervisor_ref
            if sup is not None:
                sup.drop_supervised(self.name)

    def _resume_supervision(self) -> None:
        """Put this actor back under supervision after a deliberate stop.

        The mirror of :meth:`_release_from_supervision`. Without it a restarted
        actor runs unwatched — it would crash and stay down, which is exactly
        what supervision exists to prevent.
        """
        if self._registry and hasattr(self._registry, "_supervisor_ref"):
            sup = self._registry._supervisor_ref
            if sup is not None:
                sup.resupervise(self.name, self)

    def _remember_stop(self, stopped: bool) -> None:
        """Have main remember that this actor was stopped on purpose, or started again.

        What makes a stop outlast a restart of the process: main puts back the
        agents it spawned when it starts, and one it remembers as stopped is put
        back stopped. Said once the stop or the start has happened, so one that
        fails leaves what main remembers as it was. Main keeps it for the agents
        it spawned, by id; for any other actor this does nothing.
        """
        main = self._registry.find_by_name("main") if self._registry else None
        remember = getattr(main, "keep_local_stop", None)
        if remember is not None:
            remember(self.actor_id, stopped)

    async def apply_command(self, command: str) -> bool:
        """Run a lifecycle command on this actor. Returns whether it took effect.

        These are not a dispatch table, which is why they live here rather than
        in the transport below: ``stop`` must release from supervision first, and
        ``delete`` also clears the spawn registry and unregisters. A caller that
        holds the actor and simply awaits ``stop()`` gets it restarted half a
        minute later by the watchdog.

        Every entry point routes through this — the broker listener, and the web
        layer when the actor is local — so the two cannot drift apart.

        Returns ``False`` when the command was refused -- ``delete`` on a
        protected actor, ``stop`` on an essential one -- or unknown, so a caller
        can report that rather than claim success.
        """
        if forbidden(command, protected=self.protected, essential=self.essential):
            logger.warning("[%s] Ignoring %r — refused by policy.", self.name, command)
            return False

        if command == "start":
            # An actor reads as stopped from the moment its stop begins. Waited
            # out before looking, so of two starts given meanwhile one is refused.
            await self._stop_finished()
            if self.state != ActorState.STOPPED:
                logger.warning("[%s] Ignoring 'start' — actor is %s.", self.name, self.state.value)
                return False
            try:
                await self.start()
            except BaseException:
                # `start` marks the actor running before `on_start`, and starts
                # its loops last: one that fails part-way would be reported
                # running with nothing running. It is wound back down, as the
                # supervisor does with a spawn that fails to start, so it shows
                # as stopped and a later start can try again; the caller still
                # hears why.
                with contextlib.suppress(Exception):
                    await self.stop()
                raise
            self._resume_supervision()
            self._remember_stop(False)
        elif command == "stop":
            self._release_from_supervision()
            await self.stop()
            self._remember_stop(True)
        elif command == "delete":
            self._leave_supervision()
            await self.delete_own_traces()
            if self._registry:
                main = self._registry.find_by_name("main")
                if main and hasattr(main, "_remove_from_spawn_registry"):
                    main._remove_from_spawn_registry(self.name, actor_id=self.actor_id)  # pyright: ignore[reportAttributeAccessIssue]
                await self._registry.unregister(self.actor_id)
            await self.stop()
        else:
            logger.warning("[%s] Unknown command: %r", self.name, command)
            return False
        return True

    async def delete_own_traces(self) -> None:
        """Run `on_delete`, never letting a failure in it stop the deletion."""
        try:
            await self.on_delete()
        except Exception:
            logger.exception("[%s] on_delete failed; deleting anyway", self.name)

    async def _command_listener(self) -> None:
        """Carry commands from agents/{id}/commands to :meth:`apply_command`.

        Transport only. Needed for actors a caller cannot reach in process —
        after the direct-dispatch change that means agents on remote nodes.
        """
        # local: avoids core/__init__ import cycle
        from .mqtt import (
            AGENT_SESSION_EXPIRY_SECONDS,
            agent_client_id,
            mqtt_client,
            reconnect_wait,
            session_kwargs,
        )

        topic = agent_topic(self.actor_id, "commands")
        # Same rule the subscription hub follows: only an identity that
        # survives a restart can resume a session, so an anonymous actor
        # connects clean rather than leaving one behind per incarnation.
        durable = has_stable_id(self)
        session = session_kwargs(AGENT_SESSION_EXPIRY_SECONDS) if durable else {}
        # A `commands` purpose: SubscriptionHub already holds this agent's
        # unqualified id, and two connections sharing an id kick each other off
        # the broker for ever.
        identifier = agent_client_id(str(self.actor_id), self._node, "commands")
        # Whether the connection is known to be down, so it is said when it
        # goes and when it comes back, not at every attempt in between.
        down = False
        while self.state not in (ActorState.STOPPED, ActorState.FAILED):
            try:
                async with mqtt_client(
                    self._mqtt_broker,
                    self._mqtt_port,
                    identifier=identifier,
                    # Control, not telemetry: a dropped stop leaves an agent
                    # running while the dashboard reports it stopped.
                    **session,
                ) as client:
                    await client.subscribe(topic, qos=1 if durable else 0)
                    logger.debug("[%s] Subscribed to %s", self.name, topic)
                    if down:
                        down = False
                        logger.info("[%s] Listening for commands again.", self.name)
                    async for message in client.messages:
                        try:
                            data = json.loads(message.payload.decode())
                            command = data.get("command", "")
                            logger.info("[%s] Received command: %s", self.name, command)
                            applied = await self.apply_command(command)
                            # Only stop listening if it actually took effect: a
                            # an actor that refuses a command by policy must keep
                            # receiving commands afterwards.
                            if applied and command in ("stop", "delete"):
                                return
                        except Exception:
                            logger.exception("[%s] Command parse error", self.name)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                if self.state not in (ActorState.STOPPED, ActorState.FAILED):
                    if not down:
                        down = True
                        logger.warning(
                            "[%s] Lost the broker connection it takes commands on (%s). A stop "
                            "or delete sent over the broker will not reach it until it is "
                            "back; trying again every %gs or so.",
                            self.name,
                            exc,
                            RECONNECT_DELAY_S,
                        )
                    await asyncio.sleep(reconnect_wait(RECONNECT_DELAY_S))

    def _current_task_description(self) -> str:
        return "idle"  # Override in subclasses

    # ─── Messaging ────────────────────────────────────────────────────────────

    async def send(self, target_id: str, msg_type: MessageType, payload: Any = None) -> bool:
        """Send a message to another actor."""
        if self._registry is None:
            logger.warning("[%s] No registry attached, cannot send messages.", self.name)
            return False
        msg = Message(type=msg_type, sender_id=self.actor_id, payload=payload)
        return await self._registry.deliver(target_id, msg)

    async def ask(
        self, target: str, payload: Any, *, timeout: float = DEFAULT_ASK_TIMEOUT_S
    ) -> Any:
        """Send the agent called ``target`` a task and wait for its reply.

        The one way for an agent to ask another a question: the request goes
        as a TASK with a correlation id and this actor as the reply address,
        and the RESULT that echoes the id settles the wait. Returns what the
        agent answered, less the plumbing (see :func:`reply_value`).

        Raises ``LookupError`` when no agent of that name is in the registry,
        ``RuntimeError`` when the target is not taking messages, :class:`ReplyError`
        (a ``RuntimeError``) when it answers with an error, and
        ``asyncio.TimeoutError`` after ``timeout`` seconds with no reply.
        Whatever the outcome, nothing is left waiting.
        """
        return await ask_through(self, target, payload, timeout=timeout)

    async def broadcast(self, msg_type: MessageType, payload: Any = None) -> None:
        """Broadcast to all registered actors."""
        if self._registry:
            await self._registry.broadcast(self.actor_id, msg_type, payload)

    @property
    def takes_words(self) -> bool:
        """Whether this actor may ask a person for words, ``ask_operator(free_text=True)``.

        True on main, where the server hands the answer over in this process;
        on a node, only while the node enforces main's signature on the topic
        the answer comes by. A program that will ask for words can check it
        before it starts the work, rather than be refused at the question.
        """
        return self._takes_words

    @property
    def handling_seconds(self) -> float:
        """How long this actor has been on the message it is handling; 0 when idle.

        The heartbeat is a task of its own and carries on whatever the message
        loop is doing, so an actor waiting for ever on one message still looks
        alive. This is what tells the two apart.
        """
        since = self._handling_since
        return 0.0 if since is None else time.monotonic() - since

    async def receive(self, msg: Message) -> bool:
        """Put a message in this actor's mailbox. False if there was no room for it.

        A mailbox with room takes the message at once. A full one means this
        actor is not keeping up, and the sender is usually another actor in the
        middle of handling a message of its own, so how long it may be held is
        bounded: a notification is dropped on the spot, and anything else waits
        ``MAILBOX_WAIT_S`` for room and is then refused. Either way the sender
        is told, and can report that rather than hang.

        A RESULT this actor is waiting for settles its future here, on receipt,
        and never enters the mailbox. The wait is usually inside a handler, and
        a handler runs on the message loop: a reply that had to go through the
        mailbox would wait for the very handler that is waiting for it.
        """
        if self._resolve_pending_result(msg):
            return True
        if self.offer(msg):
            return True
        if msg.is_notification:
            self._note_refused(msg, "dropped a notification")
            return False
        deadline = time.monotonic() + MAILBOX_WAIT_S
        while time.monotonic() < deadline:
            await asyncio.sleep(_MAILBOX_POLL_S)
            if self.offer(msg):
                return True
        self._note_refused(msg, f"refused a message after waiting {MAILBOX_WAIT_S:g}s")
        return False

    def offer(self, msg: Message) -> bool:
        """Put a message in the mailbox if it has room, without waiting. True if it did."""
        try:
            self._mailbox.put_nowait(msg)
        except asyncio.QueueFull:
            return False
        return True

    def _note_refused(self, msg: Message, what: str) -> None:
        """Count a message the mailbox had no room for, and say so at a rate a log can carry."""
        self.metrics.messages_refused += 1
        refused = self.metrics.messages_refused
        if refused == 1 or refused % 100 == 0:
            logger.warning(
                "[%s] Mailbox full at %d: %s (%s from %s; %d refused so far). The actor is "
                "not keeping up with what it is sent, or is stuck on one message.",
                self.name,
                self._mailbox.maxsize,
                what,
                msg.type.value,
                msg.sender_id[:8],
                refused,
            )

    # ─── Actor Spawning ───────────────────────────────────────────────────────

    async def spawn(
        self,
        actor_class: type[Actor],
        *,
        actor_id: str | None = None,
        avatar: Avatar | None = None,
        **kwargs: Any,
    ) -> Actor:
        """Spawn a child actor, under ``actor_id`` when one is given. The child inherits:
        - MQTT client (so it can publish heartbeats/status)
        - Registry (so it can send/receive messages)
        - Persistence dir defaults to same root
        - Persistence API (SQLite/memory/Pickle routing)

        Erlang/OTP supervision: if the owning ActorSystem has a Supervisor,
        the child is automatically registered under it with ONE_FOR_ONE so it
        will be restarted if it crashes — no child is an orphan.

        ``avatar`` is what the child wears in place of its class's kind: put on
        it here, before it starts and on every rebuild after a crash, rather
        than handed to its constructor, which not every agent class takes.
        """
        # Default persistence to same root as parent
        kwargs.setdefault("persistence_dir", str(self._persistence_dir.parent))

        child = build_actor(actor_class, actor_id, kwargs)
        if avatar is not None:
            child.avatar = dict(avatar)

        # Inherit everything from parent
        child._mqtt_client = self._mqtt_client  # MQTT publish connection
        child._mqtt_broker = self._mqtt_broker  # broker address for command listener
        child._mqtt_port = self._mqtt_port  # broker port
        child._registry = self._registry  # message routing

        # Inherit persistence API if available
        if self._persistence_api is not None:
            try:
                from .persistence import PersistenceAPI, get_db, get_pickle_store

                db = get_db()
                pkl = get_pickle_store()
                if db and pkl:
                    child._persistence_api = PersistenceAPI(db, pkl, child.name)
            except ImportError:
                pass

        # Register in registry
        if self._registry:
            await self._registry.register(child)

        stopped = _BORN_STOPPED.get()
        if stopped:
            # Put back as it was left: registered, so it has a card and can be
            # started, with nothing of it running and neither hook called.
            child.state = ActorState.STOPPED
        else:
            await self._start_child(child)

        # ── Erlang/OTP: register child under Supervisor so it's never an orphan ──
        # We reach into the registry to find the ActorSystem's supervisor.
        # If no supervisor is available this is a safe no-op.
        try:
            if self._registry and hasattr(self._registry, "_supervisor_ref"):
                supervisor = self._registry._supervisor_ref
                if supervisor is not None:
                    # Snapshot what the child was built from. The factory runs
                    # again on every restart, possibly much later, and must
                    # rebuild the child as it was rather than from whatever this
                    # actor's settings have become since.
                    cls = actor_class
                    kw = dict(kwargs)
                    # The id it runs under, not the one a rebuild would derive.
                    kept_id = child.actor_id if child.stable_id else None
                    mc = self._mqtt_client
                    mb = self._mqtt_broker
                    mp = self._mqtt_port
                    papi = self._persistence_api

                    worn = dict(avatar) if avatar is not None else None

                    async def _child_factory() -> Actor:
                        c = build_actor(cls, kept_id, kw)
                        if worn is not None:
                            c.avatar = dict(worn)
                        c._mqtt_client = mc
                        c._mqtt_broker = mb
                        c._mqtt_port = mp
                        if papi is not None:
                            try:
                                from .persistence import (
                                    PersistenceAPI,
                                    get_db,
                                    get_pickle_store,
                                )

                                db = get_db()
                                pkl = get_pickle_store()
                                if db and pkl:
                                    c._persistence_api = PersistenceAPI(db, pkl, c.name)
                            except ImportError:
                                pass
                        return c

                    # Adopted as it runs, so the watch loop monitors it at once
                    # without a redundant restart -- and re-armed if the name
                    # was supervised before and released, or it would not be.
                    supervisor.adopt(
                        child.name,
                        _child_factory,
                        child,
                        strategy=SupervisorStrategy.ONE_FOR_ONE,
                        max_restarts=5,
                        restart_window=60.0,
                        restart_delay=2.0,
                    )
                    if stopped:
                        # Known to the supervisor and not watched, as after a
                        # deliberate stop: a start is what supervises it again.
                        supervisor.release(child.name)
                    logger.info(
                        "[%s] Child '%s' auto-registered under Supervisor.", self.name, child.name
                    )
        except Exception as _sup_err:
            # Never let supervision registration crash the spawn itself
            logger.warning(
                "[%s] Could not auto-supervise child '%s': %s", self.name, child.name, _sup_err
            )

        # Immediately announce to monitor - don't wait for heartbeat loop
        await child._publish_status()
        await child._mqtt_publish(
            agent_topic(child.actor_id, "heartbeat"),
            child._build_heartbeat(),
        )
        await child._mqtt_publish(
            agent_topic(child.actor_id, "metrics"),
            child._build_metrics(),
        )

        # Notify parent's topic that it spawned a child
        await self._mqtt_publish(
            agent_topic(self.actor_id, "spawned"),
            {"child_id": child.actor_id, "child_name": child.name, "timestamp": time.time()},
        )
        logger.info("[%s] Spawned: %s (%s)", self.name, child.name, child.actor_id[:8])
        return child

    async def _start_child(self, child: Actor) -> None:
        """Start ``child``, which is registered already, or take it back out.

        A start that fails or is cancelled leaves nothing else holding the child
        to stop it, and supervision has not adopted it yet.
        """
        try:
            await child.start()
        except BaseException:
            # Shielded, so a second cancellation cannot cut the cleanup short;
            # it is still passed on once the cleanup is done.
            try:
                await asyncio.shield(self._discard_child(child))
            except asyncio.CancelledError:
                raise asyncio.CancelledError from None
            raise

    # ─── Persistence ──────────────────────────────────────────────────────────

    async def _save_persistent_state(self) -> None:
        """Save state to disk. Called on stop() after on_stop()."""
        if self._persistence_api is not None:
            # State is kept per key as persist() is called, and its file is
            # written a moment later. A stop does not leave that to the moment:
            # once it returns, the file holds what the agent last persisted.
            self._persistence_api.flush()
            return
        self._write_state_file()

    async def _load_persistent_state(self) -> None:
        """Load state from disk. Called on start() before on_start().

        With a persistence API there is nothing to load here: the store reads
        the agent's state file itself, a value at a time, the first time it is
        asked. Reading it here as well would hold a second copy that `recall`
        could fall back to after the store had dropped a key, and a single
        value that no longer unpickles would cost the whole file.
        """
        if self._persistence_api is not None:
            return
        path = self._persistence_dir / "state.pkl"
        if not path.exists():
            return
        try:
            decoded = read_state_file(path)
        except Exception as e:
            self._keep_unreadable_state(path, e)
            return
        self._persistent_state = decoded.values
        self._unreadable_state = dict(decoded.unreadable)
        if decoded.unreadable:
            logger.warning(
                "[%s] Starting without %s, which could not be read: %s. Kept in %s.",
                self.name,
                ", ".join(sorted(decoded.unreadable)),
                "; ".join(f"{k}: {r}" for k, r in sorted(decoded.reasons.items())),
                path,
            )
        logger.info("[%s] Loaded persistent state.", self.name)

    def _write_state_file(self) -> None:
        """Write the whole state, for an actor with no persistence API."""
        try:
            data, unpicklable = encode_state(self._persistent_state, self._unreadable_state)
            self._persistence_dir.mkdir(parents=True, exist_ok=True)
            write_bytes(self._persistence_dir / "state.pkl", data)
        except Exception:
            logger.exception("[%s] Failed to save state", self.name)
            return
        if unpicklable:
            logger.warning(
                "[%s] Not writing %s: it cannot be pickled. The rest of the state was written.",
                self.name,
                ", ".join(unpicklable),
            )

    # ─── Models ───────────────────────────────────────────────────────────────

    #: The models this agent loads, by the key it reads each under: references
    #: to artifacts kept with ``wactorz-artifacts``, ``{"model": "imu-detector:3"}``.
    #: Resolved before `on_start`, which can then read them; an agent whose
    #: model is not there does not start. See `wactorz.core.models`.
    MODELS: ClassVar[Mapping[str, Any]] = {}

    def declared_models(self) -> Mapping[str, Any]:
        """The models this agent names: `MODELS`, unless a subclass says otherwise."""
        return self.MODELS

    async def _resolve_models(self) -> None:
        """Find each declared model in main's store, before the agent starts."""
        declared = self.declared_models()
        if not declared or self._artifacts:
            return
        try:
            self._artifacts = await asyncio.to_thread(
                models.resolve_in_store, declared, resolve_state_dir()
            )
        except ArtifactError as exc:
            raise models.ModelError.cannot_start(self.name, exc) from exc

    @property
    def artifacts(self) -> dict[str, dict[str, Any]]:
        """Each model this agent names: its name, version, format, size and path here."""
        return {key: dict(entry) for key, entry in self._artifacts.items()}

    def artifact_path(self, key: str) -> str:
        """Where the model this agent names as ``key`` is, on this host.

        A file, or for a directory artifact the directory it unpacks to, for
        whatever library reads it: ``onnxruntime.InferenceSession(me.artifact_path("model"))``.
        """
        return str(self._artifact(key)["path"])

    async def load_model(self, key: str, *, allow_code: bool = False) -> Any:
        """The model named ``key``, loaded once and kept, off the event loop.

        Reads the formats `wactorz.core.models` has a loader for; open any
        other through `artifact_path`. ``allow_code`` loads a pickle, a joblib
        file or a whole torch module, which run code from the file.

        An agent that was built but never started -- a function agent called
        from a notebook or a test -- finds its declared models here, on the
        first load, as `start` would have.
        """
        if key not in self._loaded_models:
            await self._resolve_models()
            entry = self._artifact(key)
            self._loaded_models[key] = await asyncio.to_thread(
                models.load, entry, allow_code=allow_code
            )
            self._model_load_flags[key] = allow_code
        return self._loaded_models[key]

    async def swap_model(self, key: str, entry: Mapping[str, Any]) -> Any:
        """Serve the version ``entry`` names under ``key`` from now on, without a restart.

        ``entry`` is a pinned artifact with the ``path`` it is read at on this
        host, as `artifacts` holds them. A model the program loaded through
        `load_model` is read again first, off the event loop and with the same
        ``allow_code`` as before, so the old one is served until the new one is
        in memory; then the path and the loaded object change together, in one
        assignment, and `on_model_swapped` tells the program. One the program
        opens itself through `artifact_path` changes path only, and the hook
        says so with ``None``.

        Returns what is now loaded, or None. Raises what the loader raises when
        the new version cannot be read, and then nothing has changed: the agent
        keeps serving what it served. Raises `UnnamedModelError` for a key this
        agent does not name.
        """
        self._artifact(key)
        loaded: Any = None
        if key in self._loaded_models:
            loaded = await asyncio.to_thread(
                models.load, entry, allow_code=self._model_load_flags.get(key, False)
            )
        self._artifacts[key] = dict(entry)
        if key in self._loaded_models:
            self._loaded_models[key] = loaded
        await self.on_model_swapped(key, loaded)
        return loaded

    async def on_model_swapped(self, key: str, model: Any) -> None:
        """The version under ``key`` changed; ``model`` is the new one, or None. Override to react.

        Called after `swap_model` has put the new version in place, so a
        program that kept the old object somewhere replaces it here. The
        default does nothing: a program that reads through `load_model` or
        `artifact_path` on each call already sees the new version.
        """

    def _artifact(self, key: str) -> dict[str, Any]:
        entry = self._artifacts.get(key)
        if entry is None:
            named = ", ".join(sorted(self._artifacts)) or "none"
            raise UnnamedModelError(key, self.name, named)
        return entry

    # ─── State versions ───────────────────────────────────────────────────────

    #: The version of what this agent persists, for a subclass that upgrades it;
    #: None for one that does not. See `wactorz.core.state_versions`.
    state_version: int | None = None

    def _class_upgrade(self) -> Upgrade | None:
        """The subclass's ``upgrade_state(state, from_version)``, when it defines one."""
        upgrade = getattr(self, "upgrade_state", None)
        return upgrade if callable(upgrade) else None

    async def _bring_state_up_to_date(self, declared: Any, upgrade: Upgrade | None) -> None:
        """Upgrade what this agent persisted to ``declared``, before its code runs.

        Raises `StateUpgradeError` when a step fails, with nothing written.
        Nothing happens for an agent that declares no version.
        """
        version = declared_version(declared)
        if declared is not None and version is None:
            logger.warning(
                "[%s] Its state version %r is not a whole number from 0; state left as it is.",
                self.name,
                declared,
            )
        if version is None:
            return
        state = self._own_state()
        new = await upgraded(self.name, state, version, upgrade)
        if new is not None:
            self._replace_own_state(state, new)

    def _own_state(self) -> dict[str, Any]:
        """The keys this agent persists for itself, without the framework's own.

        The keys routed to SQLite or memory are the framework's (conversation
        history, metrics and the like) and are not the agent's to reshape.
        """
        if self._persistence_api is not None:
            routed = SQLITE_KEYS | EPHEMERAL_KEYS
            return {k: v for k, v in self._persistence_api.all().items() if k not in routed}
        return dict(self._persistent_state)

    def _replace_own_state(self, old: dict[str, Any], new: dict[str, Any]) -> None:
        """Make ``new`` this agent's own state, where ``old`` was."""
        if self._persistence_api is not None:
            for key in old.keys() - new.keys():
                self._persistence_api.delete(key)
            for key, value in new.items():
                self._persistence_api.set(key, value)
            # Written now rather than a moment later, so the upgraded state is
            # on disk before the agent's code runs against it. The store writes
            # the whole file in one replace: a crash leaves either version.
            self._persistence_api.flush()
            return
        self._persistent_state = dict(new)
        self._unreadable_state = {k: v for k, v in self._unreadable_state.items() if k not in new}
        self._write_state_file()

    def _keep_unreadable_state(self, path: Path, exc: Exception) -> None:
        """Move a state file we could not read out of the next save's way.

        Starting empty is the right call — the agent must come up — but the very
        next `persist` would write over the file, so the only record of what was
        lost has to be taken out of that path first.
        """
        kept = quarantine_unreadable(path)
        logger.error(
            "[%s] Failed to load state: %s — %s",
            self.name,
            exc,
            f"kept at {kept}" if kept else "the file could not be preserved",
        )

    @property
    def state_dir(self) -> Path:
        """This actor's own directory under the state directory, for files it keeps.

        Model weights, a checkpoint store, a local experiment log: anything
        too large or too un-JSON for :meth:`persist`. It exists whenever it is
        asked for, survives restarts and is removed with the actor on a
        delete. What moves with a migration is the persisted state, not these
        files; an agent that must find a file on another machine ships it.
        """
        self._persistence_dir.mkdir(parents=True, exist_ok=True)
        return self._persistence_dir

    def record_llm_cost(
        self,
        cost_usd: float,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        model: str = "",
        provider: str = "",
    ) -> None:
        """Count a model call this actor made outside the system's own providers.

        For a LangChain chain, an AG2 chat or an SDK called directly: the
        system's providers record their own spend, and a call that bypasses
        them would otherwise be invisible. The spend joins the dashboard's
        counters for this actor and the process-wide total the cost limit is
        checked against. ``model`` and ``provider`` are for the log line.
        """
        # A genuine circular import: the cost ledger lives with the LLM agents,
        # whose package imports this module.
        from ..agents.llm.cost import accumulate_global_cost

        metrics = self.metrics
        metrics.llm_calls += 1
        metrics.llm_input_tokens += max(0, int(input_tokens))
        metrics.llm_output_tokens += max(0, int(output_tokens))
        cost = max(0.0, float(cost_usd))
        metrics.llm_cost_usd += cost
        accumulate_global_cost(cost)
        logger.debug(
            "[%s] LLM call %s%s: %d in / %d out, $%.6f",
            self.name,
            provider + "/" if provider else "",
            model or "?",
            input_tokens,
            output_tokens,
            cost,
        )

    def persist(self, key: str, value: Any) -> None:
        """Persist a key-value pair. Routes to the correct backend:
          - Known structured keys → SQLite
          - Known ephemeral keys → process memory
          - Everything else → Pickle

        If the new PersistenceAPI is not available, falls back to legacy
        pickle behavior (writes entire dict to disk on every call).
        """
        if self._persistence_api is not None:
            self._persistence_api.set(key, value)
            return

        # Without a store the whole state goes to disk on every call, written
        # atomically, so an interrupted write cannot lose the keys beside this one.
        self._persistent_state[key] = value
        self._unreadable_state.pop(key, None)
        self._write_state_file()

    def recall(self, key: str, default: Any = None) -> Any:
        """Recall a persisted value. Routes to the correct backend.
        Returns default if the key doesn't exist.
        """
        if self._persistence_api is not None:
            # A stored None reads as absent, so `recall(key, [])` never hands
            # back None to code about to append to it.
            result = self._persistence_api.get(key)
            return default if result is None else result
        return self._persistent_state.get(key, default)

    def persist_bytes(self, key: str, data: bytes) -> None:
        """Persist raw bytes as text, so they go wherever the state goes.

        A migration ships the state as JSON and a node keeps it as JSON, and
        neither carries ``bytes``: a value that does not encode is left behind.
        Stored as base64 text, a pickled estimator, a ``state_dict`` or an ONNX
        file is a string like any other and travels with the agent.
        :meth:`recall_bytes` turns it back. The whole state must still fit a
        migration's size limit, so this is for a model, not a dataset.
        """
        self.persist(key, base64.b64encode(data).decode("ascii"))

    def recall_bytes(self, key: str) -> bytes | None:
        """What :meth:`persist_bytes` stored under ``key``, or None when nothing is there."""
        text = self.recall(key)
        if text is None:
            return None
        if not isinstance(text, str):
            raise NotBytesError(key, text)
        return base64.b64decode(text, validate=True)

    # ─── Subscriptions ────────────────────────────────────────────────────────

    def _make_hub(self) -> SubscriptionHub:
        """The hub that carries this actor's subscriptions.

        A method so a subclass can hand out one with its own failure policy: a
        generated program's hub asks the model to repair a failing callback.
        """
        return SubscriptionHub(self, durable=is_durable_actor(self))

    def subscribe(
        self,
        topic: str,
        callback: Callable[[Any], Any],
        *,
        concurrency: int = 1,
        redeliver: bool = False,
    ) -> None:
        """Call ``callback(payload)`` for every message matching ``topic``.

        ``topic`` is an MQTT filter, so ``sensors/#`` and ``sensors/+/temp``
        work. The payload is the message decoded as JSON, or ``{"raw": text}``
        when it is not JSON. The callback may be a coroutine function or a
        plain one; messages on one topic are handled one at a time, in order,
        so a callback that keeps state between calls is never run against
        itself. Every subscription of this actor shares one broker connection,
        opened by the first call and closed when the actor stops, but for those
        with ``redeliver``, which have one each.

        ``concurrency`` above one runs that many messages of the topic at once,
        for a callback that waits on a model or a job rather than computes:
        order is then not kept, and the callback runs against itself.

        What is waiting for its turn when the actor stops is lost. With
        ``redeliver`` the broker keeps each message until the callback has
        returned, and sends it again if the actor stopped or its process died
        first. The callback may then be given a message twice. One it raises on
        is tried again twice, and then logged and given up. It holds for
        messages published at QoS 1, which the broker keeps for up to an hour
        while the actor is away, and needs an actor with a name of its own:
        :class:`~wactorz.core.redelivery.RedeliveryError` says so otherwise.

        A callback that keeps raising marks the actor FAILED after a few
        failures in a row, which is the supervisor's cue to restart it. A topic
        of Wactorz's own may be written bare, as for `publish`.
        """
        if not callable(callback):
            raise NotCallableError(topic, callback)
        topic = wire_topic(topic)
        if redeliver:
            hub: SubscriptionHub = hub_for_redelivery(self, topic, self._redelivery_hubs)
        else:
            if self._sub_hub is None:
                self._sub_hub = self._make_hub()
            hub = self._sub_hub
        task = hub.bind(topic, _as_coroutine_callback(callback), concurrency=concurrency)
        if task is not None:
            self._tasks.append(task)

    def window(
        self, topic: str, seconds: float = 300, max_size: int = 1000, *, event_time: bool = False
    ) -> StreamWindow:
        """A rolling window over the last ``seconds`` of messages on ``topic``.

        Returns a :class:`~wactorz.core.topic_bus.StreamWindow`, with ``mean``,
        ``min``, ``max``, ``rising``, ``falling``, ``absent_for`` and the rest,
        fed from the broker from the moment it is made. One window per topic:
        asking again for the same topic returns the one that has been filling.
        ``event_time`` times entries by what each payload says happened and
        ends the window at the newest entry, for a replay or a source on its
        own clock; off, the wall clock. A topic of Wactorz's own may be written
        bare, as for `publish`.
        """
        topic = wire_topic(topic)
        existing = self._windows.get(topic)
        if existing is not None:
            return existing
        bus = topic_bus.get_topic_bus()
        if bus is not None:
            made = bus.make_window(topic, seconds=seconds, max_size=max_size, event_time=event_time)
        else:
            made = StreamWindow(topic, seconds=seconds, max_size=max_size, event_time=event_time)
            made.start(self._mqtt_broker, self._mqtt_port)
        self._windows[topic] = made
        return made

    def _close_windows(self) -> None:
        """Stop every window this actor opened."""
        for topic, made in list(self._windows.items()):
            try:
                made.stop()
            except Exception as exc:
                logger.debug("[%s] Window on %s would not stop: %s", self.name, topic, exc)
        self._windows.clear()

    # ─── MQTT ─────────────────────────────────────────────────────────────────

    async def publish(
        self, topic: str, payload: Any, *, retain: bool = False, qos: int = 0
    ) -> None:
        """Publish ``payload`` on ``topic`` for anything on the broker to read.

        A dict or list goes out as JSON, bytes as they are, anything else as
        text. ``retain`` keeps the last message on the broker for whoever
        subscribes later; ``qos=1`` asks for at-least-once delivery, for a
        message that must not be lost while the broker is away.

        A dict sent is also kept on this agent's contract in main's topic
        registry, when main runs in this process, as what the agent was seen
        publishing on ``topic``: an agent often publishes topics it never
        declared, and the wiring shows what it really sends.

        A topic of Wactorz's own may be written bare; it goes under the
        install's namespace (`wactorz.core.topics.wire_topic`).
        """
        topic = wire_topic(topic)
        await self._mqtt_publish(topic, payload, retain=retain, qos=qos)
        if isinstance(payload, dict):
            self._note_published(topic, payload)

    def _note_published(self, topic: str, payload: dict[str, Any]) -> None:
        """Keep ``payload`` on this agent's contract as what it publishes on ``topic``; best-effort."""
        bus = topic_bus.get_topic_bus()
        if bus is None or topic_bus.is_machinery(topic):
            return
        try:
            contract = bus.registry.get(self.name, self.actor_id, self._node or None)
            if contract is not None:
                contract.update_observed(topic, payload)
        except Exception as exc:
            logger.debug("[%s] Recording what it published on %r failed: %s", self.name, topic, exc)

    async def _mqtt_publish(
        self, topic: str, payload: Any, retain: bool = False, qos: int = 0
    ) -> None:
        if self._mqtt_client:
            try:
                # Stamp telemetry frames with the agent's own name. logs/spawned
                # payloads carry only the topic id, and while an agent is being
                # spawned or installing deps it isn't in any registry yet — but it
                # always knows self.name, so the feed can attribute the row.
                if isinstance(payload, dict) and (topic.endswith(("/logs", "/spawned"))):
                    payload.setdefault("name", self.name)
                # The turn travels with a task to another machine, and with what
                # an agent reports while it works on one, so both can be found
                # by it there and on the dashboard.
                turn = current_turn()
                if turn and isinstance(payload, dict):
                    if is_task_topic(topic):
                        payload.setdefault(TURN_KEY, turn)
                    elif topic.endswith("/logs"):
                        payload.setdefault("turn", turn)
                # Empty bytes = clear a retained message (MQTT spec)
                # Must send raw empty bytes, not JSON-encoded
                if payload == b"" or (payload is None and retain):
                    encoded = b""
                elif isinstance(payload, (bytes, bytearray)):
                    encoded = payload
                else:
                    if isinstance(payload, dict):
                        payload = _as_sent(topic, payload)
                    encoded = json.dumps(payload)
                user_properties = self._publish_properties(topic, encoded)
                if user_properties:
                    await self._mqtt_client.publish(
                        topic, encoded, retain=retain, qos=qos, user_properties=user_properties
                    )
                else:
                    await self._mqtt_client.publish(topic, encoded, retain=retain, qos=qos)
            except Exception as e:
                logger.debug("[%s] MQTT publish failed: %s", self.name, e)

    def _publish_properties(self, topic: str, encoded: Any) -> list[tuple[str, str]] | None:
        """MQTT v5 user properties to send with ``encoded`` on ``topic``. None for most actors."""
        return None

    async def _publish_status(self) -> None:
        await self._mqtt_publish(agent_topic(self.actor_id, "status"), self.get_status())

    async def notify_user(
        self,
        text: str,
        *,
        options: Sequence[str] = (),
        channel: str = DASHBOARD,
        user: str = "",
        **extra: Any,
    ) -> str:
        """Say ``text`` to a person, outside any turn, and return the message's id.

        The message goes on ``agents/{id}/chat``: the dashboard shows every such
        frame, and the chat channels deliver the ones addressed to them. Use it
        for what the person did not just ask for: a long delegated task
        finishing after the reply already returned, a sensor alert, scheduled
        output, a reactive automation.

        ``options`` offers the person a choice: Telegram and the dashboard show
        buttons, Discord and WhatsApp a numbered list. The pick comes back on
        ``agents/{id}/answer`` naming the id this returns, which the agent reads
        with ``subscribe``. ``channel`` is where to send it, ``dashboard`` when
        unsaid; ``user`` is who to reach there, a Telegram or Discord user id or
        a WhatsApp number, and is not needed for the dashboard. The frame is
        published whether or not that channel is running: the dashboard shows
        it either way, and the channel, if it runs, logs what it could not do.

        Raises ``ValueError`` for options or a channel the channels cannot show.
        """
        payload: dict[str, Any] = {
            "id": uuid.uuid4().hex,
            "from": self.name,
            "to": "user",
            "content": str(text),
            "timestamp": time.time(),
        }
        if extra:
            payload.update(extra)
        checked = check_options(options)
        if checked:
            payload["options"] = list(checked)
        named = check_channel(channel)
        if named != DASHBOARD or user:
            payload["channel"] = named
            payload["user"] = str(user).strip()
        # QoS 1: neither critical-prefixed nor telemetry-suffixed, so the
        # publisher would leave this at 0 -- and a frame emitted while the
        # monitor is reconnecting would simply be gone. The agent said
        # something; the user never sees it.
        await self._mqtt_publish(agent_topic(self.actor_id, "chat"), payload, qos=1)
        return payload["id"]

    # ─── Questions to a person ────────────────────────────────────────────────

    async def ask_operator(
        self,
        text: str,
        *,
        options: Sequence[str] = (),
        channel: str = DASHBOARD,
        user: str = "",
        timeout: float | None = None,
        label: Mapping[str, Any] | None = None,
        context: str = "",
        id: str | None = None,
        free_text: bool = False,
    ) -> str:
        """Ask the person ``text``, offer ``options``, and return the one they pick.

        The question goes out as :meth:`notify_user` sends it, on ``channel``
        to ``user``, and is written into this actor's state until it is
        answered, so a restart in between loses nothing: the actor listens
        again when it starts, and the answer reaches
        :meth:`on_operator_answer`, or :meth:`wait_for_answer` if the agent
        asks for it by id. The first pick on any channel is the answer; the
        dashboard shows every question and can answer it whatever channel it
        went to.

        ``timeout`` is seconds to wait, None to wait for as long as the actor
        runs. When it passes on a question sent to a chat channel, the
        question is shown again on the dashboard, saying where it was asked,
        and waited for once more for the same time; then
        ``asyncio.TimeoutError`` is raised. The question stays open, and a
        later pick still reaches :meth:`on_operator_answer`.

        ``label`` makes the answer a label of the provenance graph: the
        ``source`` it is about, the window from ``start`` (and to ``end``, open
        when unsaid) in event time, and ``values``, which option stands for
        which label value; an option left out, such as "Not sure", makes none.
        Main records the label once the answer is in the question book, for an
        agent here or on a node. See docs/design/labels-and-provenance.md.

        ``context`` says why this is being asked: what the agent saw, what the
        answer will change. It is shown with the question in the dashboard's
        Inbox, and is not sent to chat channels.

        ``id`` names the question, for an agent that asks again after a
        restart and must not ask twice: when this agent's book already holds a
        question by that id asking the same thing (the words, options, channel,
        person, label and context), its answer is returned, or waited for while
        it is open, and it is sent again only if its sending never finished.
        Without it, the question gets an id of its own.

        The question is in the book before it is sent, and sending it is a task
        of its own, which goes on when the call that asked is cancelled. One
        whose sending was cut short by a stop or a crash is sent when the agent
        starts. So a question reaches the person at least once: twice, under
        the same id, if the agent stops between sending it and recording that
        it did.

        ``free_text=True`` asks for words instead of a pick: no options, and the
        person answers in the dashboard's Inbox with what they type, which is
        returned trimmed, cleaned of control characters, redacted best-effort
        and cut to :data:`~wactorz.core.questions.MAX_TEXT_CHARS`. On a chat
        channel the question is sent with word that it is answered there. The
        answer is taken only from the dashboard, handed over in this process,
        never from the answer topic, which anything on the broker can write to;
        main forwards it to an agent on a node over the node's signed control
        topic, so one there can ask only while its node enforces that signature.

        Raises ``ValueError`` for no options, options or a channel the channels
        cannot show, a ``label`` that cannot be used, ``free_text`` with options
        or a label or where :attr:`takes_words` is false, or an ``id`` that is
        not one or names another question already asked
        (:class:`~wactorz.core.questions.QuestionIdError`) -- before anything is
        sent.
        """
        _check_asking(options, free_text=free_text, label=label, takes_words=self._takes_words)
        checked = check_options(options)
        spec = None if label is None else LabelSpec.parse(label, checked)
        question = Question(
            id=uuid.uuid4().hex if id is None else checked_id(id),
            text=redact(str(text)),
            options=checked,
            channel=check_channel(channel),
            user=str(user).strip(),
            asked_at=time.time(),
            label=None if spec is None else spec.to_dict(),
            context=context_text(context),
            free_text=free_text,
            max_chars=MAX_TEXT_CHARS if free_text else 0,
        )
        question_id = question.id
        # Looked up and recorded with no await between, so two calls naming one
        # id make one question, and the second waits on the first's.
        asked = self.questions().get(question_id)
        if asked is not None:
            if not same_question(asked, question):
                raise QuestionIdError.taken(question_id)
            self._hear_answers()
            if asked.open and not asked.sent:
                await asyncio.shield(self._deliver(asked))
            return await self.wait_for_answer(question_id, timeout=timeout)
        self._record_question(dataclasses.replace(question, sent=False))
        self._hear_answers()
        # Shielded: a caller cancelled now leaves the question to be sent all
        # the same, so a later call naming it, or a restart, finds it shown.
        await asyncio.shield(self._deliver(question))
        try:
            return await self.wait_for_answer(question_id, timeout=timeout)
        except TimeoutError:
            if timeout is None or question.channel == DASHBOARD:
                raise
        # Nothing came from the chat channel: the same question, the same id,
        # on the dashboard, where the operator looks when a channel is quiet.
        await self.notify_user(
            f"Still waiting for an answer (asked on {question.channel}): {question.text}",
            options=options,
            id=question_id,
            **_free_text_flag(question),
        )
        await self._write_question(
            Question(**{**question.to_dict(), "options": question.options, "fallen_back": True})
        )
        return await self.wait_for_answer(question_id, timeout=timeout)

    async def label(
        self,
        source: str,
        value: str,
        *,
        start: Any,
        end: Any = None,
        note: str = "",
        model: str = "",
    ) -> Label:
        """Record that ``source`` was ``value`` from ``start`` (to ``end``, open when unsaid).

        Times are event times: Unix seconds, or ISO 8601 with an offset. The
        label is recorded as this agent's, superseding the earlier labels it
        overlaps on ``source`` (see :class:`wactorz.core.labels.Labels`).

        Main keeps the labels, so an agent on a node cannot write one this way
        yet; its questions' answers still become labels through
        :meth:`ask_operator`. Raises :class:`~wactorz.core.labels.LabelError`
        for a label that cannot be taken as written, or there.
        """
        db = get_db()
        if getattr(self, "reads_history_from_main", False) or db is None:
            raise LabelError.not_here()
        return await asyncio.to_thread(
            Labels(db).write,
            source=source,
            start=start,
            end=end,
            value=value,
            actor=f"agent:{self.name}",
            note=note,
            model=model,
        )

    async def wait_for_answer(self, question_id: str, *, timeout: float | None = None) -> str:
        """The answer to the question ``question_id``, waiting up to ``timeout`` seconds.

        The option picked, or for a ``free_text`` question the words typed.

        Returns at once for a question already answered. ``LookupError`` for a
        question this actor never asked, ``asyncio.TimeoutError`` when the time
        passes; the question stays open either way.
        """
        question = self.questions().get(question_id)
        if question is None:
            raise NotFoundError.question(self.name, question_id)
        if question.closed:
            raise QuestionClosedError(question_id, question.answer or "")
        if question.answer is not None:
            return question.answer
        self._hear_answers()
        entry = self._answer_waiters.get(question_id)
        future = entry[0] if entry is not None and not entry[0].done() else None
        if future is None:
            future = asyncio.get_running_loop().create_future()
            entry = (future, 0)
        self._answer_waiters[question_id] = (future, entry[1] + 1)  # pyright: ignore[reportOptionalSubscript]
        try:
            # Shielded: a waiter that gives up must not cancel the future a
            # later answer, or another waiter, still needs.
            return await asyncio.wait_for(asyncio.shield(future), timeout=timeout)
        except TimeoutError:
            raise NoAnswerError.to_question(self.name, question.text, timeout) from None
        finally:
            # The last waiter to leave takes the future with it, so a pick that
            # comes later finds nobody waiting and goes to `on_operator_answer`.
            left = self._answer_waiters.get(question_id)
            if left is not None and left[0] is future:
                if left[1] <= 1:
                    self._answer_waiters.pop(question_id, None)
                else:
                    self._answer_waiters[question_id] = (future, left[1] - 1)

    def questions(self) -> dict[str, Question]:
        """Every question this actor has asked and still keeps, by id."""
        return questions_in(self.recall(QUESTIONS_KEY, {}))

    def open_questions(self) -> list[Question]:
        """The questions still waiting for an answer, oldest first."""
        return sorted((q for q in self.questions().values() if q.open), key=lambda q: q.asked_at)

    async def ask_permission(self, text: str, options: Sequence[str]) -> str:
        """Ask the person on the dashboard for leave to do something, and return the question's id.

        The question is in the book, so it stays in the Inbox and survives a
        reload, but unlike :meth:`ask_operator` nothing here listens for the
        answer: the topic it would arrive on is open to anything on the broker,
        which could then grant itself the permission. The caller waits for its
        own ``dashboard_answer`` (see
        :class:`~wactorz.core.outbound.TakesDashboardAnswers`), records the
        pick with :meth:`permission_answered`, and ends a wait with no pick by
        :meth:`close_permission`.
        """
        # In the book before it is sent, as every question is: an answer can only
        # come once it is, and the book is what it is checked against.
        question = Question(
            id=uuid.uuid4().hex,
            text=redact(str(text)),
            options=check_options(options),
            channel=DASHBOARD,
            asked_at=time.time(),
            permission=True,
        )
        await self._write_question(question)
        await self.notify_user(question.text, options=options, id=question.id)
        return question.id

    async def permission_answered(self, answer: Answer) -> None:
        """Record ``answer`` in the book, for a question still open."""
        question = self.questions().get(answer.id)
        if question is not None and question.open:
            await self._write_question(
                answered(question, answer.option, answer.index, answer.channel, answer.note)
            )

    async def close_permission(self, question_id: str, option: str) -> None:
        """End the permission ``question_id`` with ``option``, as :meth:`close_question` does."""
        await self.close_question(question_id, option)

    async def close_question(self, question_id: str, reason: str) -> bool:
        """Close the open question ``question_id``, which no answer is wanted for any more.

        For a question this actor asked, with :meth:`ask_operator` or
        :meth:`ask_permission`: when what asked it has ended, say, and the
        person should not answer into nothing. It is recorded in the book as
        closed, with ``reason``, then every dashboard is told, which shows the
        reason where the question was. A question that went to a chat channel
        cannot be taken back there, so that chat is told it is no longer needed.

        Whoever waits for its answer gets :class:`QuestionClosedError`, now or
        on asking for it later; :meth:`on_operator_answer` is not called, and a
        pick that comes after is ignored. Returns whether it was closed now:
        False for a question already answered or closed, or never asked here.
        """
        question = self.questions().get(question_id)
        if question is None or not question.open:
            return False
        why = closing_reason(reason)
        await self._write_question(answered(question, why, CLOSED_INDEX, self.name))
        # After the book: a dashboard shows a close only as the book has recorded it.
        closing = Answer(
            id=question_id,
            agent_id=self.actor_id,
            option=why,
            index=CLOSED_INDEX,
            channel=self.name,
            timestamp=time.time(),
        )
        await self._mqtt_publish(closing.topic, closing.to_payload(), qos=1)
        waiting = self._answer_waiters.pop(question_id, None)
        if waiting is not None and not waiting[0].done():
            waiting[0].set_exception(QuestionClosedError(question_id, why))
        if question.channel != DASHBOARD:
            await self._say_no_longer_needed(question, why)
        return True

    async def _say_no_longer_needed(self, question: Question, reason: str) -> None:
        """Tell the chat ``question`` went to that it is closed; a failure is logged, not raised.

        The question is closed by then whatever this does: the chat is told as a
        courtesy, so a person does not answer a question nobody waits for.
        """
        try:
            await self.notify_user(
                f"No longer needed ({reason}): {question.text}",
                channel=question.channel,
                user=question.user,
            )
        except Exception as exc:
            logger.warning(
                "[%s] could not tell %s that %r is closed: %s",
                self.name,
                question.channel,
                question.id,
                exc,
            )

    async def on_operator_answer(self, question: Question, option: str) -> None:
        """Called with the person's pick when nothing awaits it.

        That is a question asked before a restart, one asked without waiting,
        or one whose wait timed out. Override it to act on the answer; the
        default only logs it. An answer :meth:`ask_operator` or
        :meth:`wait_for_answer` is waiting for goes to them instead.
        """
        logger.info(
            "[%s] %r was answered %r on %s",
            self.name,
            question.text[:60],
            option,
            question.answer_channel,
        )

    def _deliver(self, question: Question) -> asyncio.Task[None]:
        """The task sending ``question`` to the person: one per question while it runs.

        Kept with the actor's tasks, so a stop ends it; the question then stays
        unsent in the book, and is sent when the agent starts again.
        """
        task = self._deliveries.get(question.id)
        if task is None:
            task = asyncio.create_task(self._send_question(question))
            self._deliveries[question.id] = task
            self._tasks.append(task)
            task.add_done_callback(self._delivery_ended)
        return task

    def _delivery_ended(self, task: asyncio.Task[None]) -> None:
        """Forget ``task`` once it has ended, sent or not."""
        for question_id, running in list(self._deliveries.items()):
            if running is task:
                del self._deliveries[question_id]
        if task in self._tasks:
            self._tasks.remove(task)

    async def _send_question(self, question: Question) -> None:
        """Publish the book, send ``question``, then record that it was sent.

        The book is in the dashboard's Inbox before the message goes, and the
        question can be answered there meanwhile. One answered by then is not
        sent: its message would arrive after the answer, and offer as open a
        question already settled.
        """
        await self._publish_questions()
        settled = self.questions().get(question.id)
        if settled is None or not settled.open:
            return
        await self.notify_user(
            question.text,
            options=question.options,
            channel=question.channel,
            user=question.user,
            id=question.id,
            **_free_text_flag(question),
        )
        current = self.questions().get(question.id)
        if current is not None and not current.sent:
            await self._write_question(dataclasses.replace(current, sent=True))

    async def _write_question(self, question: Question) -> None:
        """Put ``question`` in the book, replacing its earlier record, and say so."""
        self._record_question(question)
        await self._publish_questions()

    def _redact_kept_questions(self) -> None:
        """Redact the texts in the book a release that kept them as they were asked has left.

        Before the book is published, or a question in it sent.
        """
        book = self.questions()
        cleaned = {
            key: dataclasses.replace(question, text=redact(question.text))
            for key, question in book.items()
        }
        if cleaned != book:
            self.persist(QUESTIONS_KEY, book_of(cleaned))

    def _record_question(self, question: Question) -> None:
        """Put ``question`` in the book, replacing its earlier record, without saying so yet."""
        book = self.questions()
        book[question.id] = question
        self.persist(QUESTIONS_KEY, book_of(book))

    async def _publish_questions(self) -> None:
        """Publish the book, retained, for whoever shows a person what is waiting.

        QoS 1: a lost frame leaves a question asked on no screen.
        """
        await self._mqtt_publish(
            questions_topic(self.actor_id),
            book_frame(self.name, self.questions()),
            retain=True,
            qos=1,
        )

    def _hear_answers(self) -> None:
        """Listen on this actor's answer topic, once."""
        if self._hearing_answers:
            return
        self._hearing_answers = True
        self.subscribe(answer_topic(self.actor_id), self._on_answer_frame)

    async def _on_answer_frame(self, payload: Any) -> None:
        """One frame on the answer topic: the first pick for an open question settles it."""
        answer = Answer.from_payload(self.actor_id, payload)
        if answer is None:
            return
        question = self.questions().get(answer.id)
        if question is None:
            logger.debug("[%s] an answer to a question not asked here: %s", self.name, answer.id)
            return
        if question.permission:
            logger.debug("[%s] a broker answer to a permission, ignored: %s", self.name, answer.id)
            return
        if question.answer is not None:
            logger.debug(
                "[%s] %r was already answered; ignoring %r", self.name, question.id, answer.option
            )
            return
        if answer.option not in question.options:
            # Whatever may write this agent's answer topic may send anything; an
            # answer is one of the options offered, or it answers nothing. A
            # question asked for words offers none, so nothing here answers it:
            # its words come from the dashboard alone (`take_free_text`).
            logger.debug(
                "[%s] %r is not an option of %r; ignored", self.name, answer.option, question.id
            )
            return
        index = question.options.index(answer.option)
        await self._settle(answered(question, answer.option, index, answer.channel, answer.note))

    async def take_free_text(self, answer: Answer) -> str | None:
        """Take the words the dashboard took for a question asked with ``free_text``.

        Handed over in this process by the web server, the one way such an
        answer is taken; ``answer.option`` is the text, already cleaned
        (`questions.typed_text`). It is recorded in the book, then published on
        this agent's answer topic, so the other dashboards close the question,
        then returned to whoever waits. Returns why it was not taken, or None.
        """
        question = self.questions().get(answer.id)
        if question is None:
            return "This agent asked no such question."
        if not question.free_text:
            return "This question is answered by picking one of its options."
        if not question.open:
            return "This question was already answered."
        settled = answered(question, answer.option, None, answer.channel)
        await self._write_question(settled)
        # After the book: a dashboard shows an answer to such a question only as
        # the book has recorded it.
        await self._mqtt_publish(answer.topic, answer.to_payload(), qos=1)
        await self._settle(settled, recorded=True)
        return None

    async def _settle(self, settled: Question, *, recorded: bool = False) -> None:
        """Record ``settled`` unless it is, and hand its answer to whoever waits, or the hook."""
        if not recorded:
            await self._write_question(settled)
        option = settled.answer or ""
        waiting = self._answer_waiters.pop(settled.id, None)
        if waiting is not None and not waiting[0].done():
            waiting[0].set_result(option)
            return
        await self.on_operator_answer(settled, option)

    # ─── Status ───────────────────────────────────────────────────────────────

    def get_status(self) -> dict[str, Any]:
        """This actor's identity, state and counters, as the dashboard shows them."""
        return {
            "actor_id": self.actor_id,
            "name": self.name,
            "state": self.state.value,
            "uptime": self.metrics.uptime,
            "messages_processed": self.metrics.messages_processed,
            "restart_count": self.metrics.restart_count,
            "supervised": self.supervisor_id is not None,
        }

    # ─── Abstract / Override ──────────────────────────────────────────────────

    async def on_start(self) -> None:
        """Called when actor starts. Override for init logic."""

    async def publish_manifest(
        self,
        description: str = "",
        publishes: list[str] | None = None,
        capabilities: list[str] | None = None,
        input_schema: dict[str, Any] | None = None,
        output_schema: dict[str, Any] | None = None,
        subscribes: list[str] | None = None,
    ) -> None:
        """Publish a capability manifest so main's topic registry can discover this actor.
        Call from on_start() in any actor that wants to be discoverable.
        Manifests are retained — main sees them immediately even after restart.

        input_schema / output_schema — dicts describing expected payload fields, e.g.:
            input_schema  = {"city": "str — city name to fetch weather for"}
            output_schema = {"temp_c": "float", "condition": "str", "humidity": "int"}
        """
        manifest: AgentManifest = {
            "name": self.name,
            "actor_id": self.actor_id,
            "description": description,
            # Held as they travel, as the agent publishes and subscribes to them.
            "publishes": [wire_topic(t) for t in publishes or []],
            "subscribes": [wire_topic(t) for t in subscribes or []],
            "capabilities": capabilities or [],
            "input_schema": input_schema or {},
            "output_schema": output_schema or {},
            "timestamp": time.time(),
        }
        await self._send_manifest(manifest)

    async def _announce_declared(self) -> None:
        """Publish a manifest from what the class declares, for an actor that announced nothing itself.

        An `Actor` subclass registered with the system says what it reads and
        writes in ``SUBSCRIBES`` and ``PUBLISHES``; without a manifest main
        would know none of it, and the agent would be missing from the topic
        registry and the wiring. One that declares no topics is left as it is.
        """
        cls = type(self)
        subscribes = declared_topics(getattr(cls, "SUBSCRIBES", ()))
        publishes = declared_topics(getattr(cls, "PUBLISHES", ()))
        if not subscribes and not publishes:
            return
        await self.publish_manifest(
            description=str(getattr(cls, "DESCRIPTION", "") or ""),
            publishes=list(publishes),
            capabilities=[str(c) for c in getattr(cls, "CAPABILITIES", ()) or ()],
            input_schema=dict(getattr(cls, "INPUT_SCHEMA", {}) or {}),
            output_schema=dict(getattr(cls, "OUTPUT_SCHEMA", {}) or {}),
            subscribes=list(subscribes),
        )

    async def _send_manifest(self, manifest: AgentManifest) -> None:
        """Publish ``manifest`` as this actor's, retained, and keep it as the one main reads.

        Every manifest goes out through here, so the copy main trusts for its
        own agents is always the one last sent.
        """
        if self._artifacts and "models" not in manifest:
            # The models it serves, by name: which version stands where is the store's to say.
            manifest = {**manifest, "models": models.served_models(self._artifacts)}
        previous = self._published_manifest or {}
        self._published_manifest = manifest
        if previous.get("description") != manifest.get("description"):
            mark_introductions_changed()
        await self._mqtt_publish(agent_topic(self.actor_id, "manifest"), manifest, retain=True)

    async def withdraw_manifest(self) -> None:
        """Withdraw the retained manifest, announcing that this actor is gone.

        An empty retained payload is the MQTT idiom for taking a retained message
        back. The manifest topic is keyed on the actor id whoever published it —
        the actor itself or the API of a generated agent — so one call withdraws
        it either way, and the dashboard reads the withdrawal as the actor
        ceasing to exist.

        Call it from an ending the actor decides on for itself; a stop is not
        one, because a stopped actor still exists and can be started again. At
        QoS 1 because a lost withdrawal leaves the broker replaying the manifest
        to every subscriber that connects later.
        """
        await self._mqtt_publish(agent_topic(self.actor_id, "manifest"), b"", retain=True, qos=1)

    async def on_stop(self) -> None:
        """Called when actor stops. Override for cleanup."""

    async def on_delete(self) -> None:
        """Called before the stop that ends a deletion. Override to remove what stop keeps.

        A stop is expected to be undone later, so it keeps state; a delete
        promises that no trace of the agent is left. The caller purges the
        stores it knows about afterwards. This is for everything else the agent
        owns: files of its own, and retained messages outside `agents/<id>/`.

        It runs where an agent is deleted in this process: main's delete, the
        actor's own `delete` command, and a factory reset forgetting it. A
        node's runner does not call it. Its delete also drops the copy an agent
        leaves behind when it migrates, and there the agent lives on elsewhere
        under the same topics, so removing its retained messages would take
        them from the copy that is running.
        """

    @abstractmethod
    async def handle_message(self, msg: Message) -> None:
        """Handle messages not caught by default handlers."""

    def __repr__(self) -> str:
        return f"<Actor name={self.name} id={self.actor_id[:8]} state={self.state.value}>"
