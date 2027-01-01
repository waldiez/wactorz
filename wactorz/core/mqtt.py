# SPDX-License-Identifier: Apache-2.0
"""Central aiomqtt client factory.

All in-process MQTT connections go through :func:`mqtt_client` so broker
credentials (``MQTT_USERNAME`` / ``MQTT_PASSWORD``) are applied consistently.

Without this, an external broker with ``allow_anonymous false`` — e.g. the
official Home Assistant Mosquitto add-on — rejects every connection, which is
why the add-on historically only worked with its bundled, anonymous broker.

``CONFIG`` is imported inside the factory rather than at the top. That matters
because ``core/actor.py`` imports this at the top and is itself imported very
early by ``wactorz/__init__.py`` — a module-level ``from ..config import CONFIG``
here re-enters the half-initialised package and causes a circular import.
"""

import asyncio
import logging
import os
import random
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import aiomqtt
from paho.mqtt.enums import MQTTErrorCode
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties

from . import topics
from .mqtt_tls import client_context, tls_enabled

logger: logging.Logger = logging.getLogger(__name__)

#: Where the install id is kept, under the state directory.
INSTALL_ID_FILE = "install_id"

#: How hard to try reading an id a racing process is still writing.
_READ_ATTEMPTS = 5
_READ_BACKOFF_SECONDS = 0.002

#: Cached for the process. The file is read once; a miss costs a stat per call
#: otherwise, and this is on the connect path of every long-lived listener.
_install_id: str | None = None


def install_id() -> str:
    """A stable identifier for this Wactorz install, minted once and kept on disk.

    MQTT client ids must be **unique per connection and stable across
    reconnects**: two connections sharing an id make the broker drop the older
    one, and a client that reconnects under a new id abandons its session. So
    every server-side id needs a component that distinguishes *this install*
    from another one on the same broker.

    Without it the ids collide. That is not hypothetical — the publisher this
    replaces pinned the literal ``wactorz-publisher``, so two Wactorz servers
    against one broker disconnected each other in a loop, for ever. A dev
    instance pointed at a shared broker was enough to trigger it.

    ⚠ **Hostname is not a substitute.** Containers get a fresh one per start, so
    it is neither stable across restarts nor meaningful as an identity.

    Created with ``O_CREAT | O_EXCL`` so only one starting process mints a
    value: the loser of the race reads the winner's rather than writing its own.
    ⚠ The file exists but is empty between the winner's ``open`` and its
    ``write``, so a loser landing in that gap would read nothing and fall back
    to its own id -- the two would then disagree for their lifetimes. The read
    is retried briefly to cover it. Those flags, and the ``FileExistsError`` the
    race raises, behave the same on Windows.

    ⚠ Written as bytes rather than text. ``os.open`` opens in text mode on
    Windows, and an ``os.fdopen(..., "w")`` on top of that translates the
    newline a second time; the reader's ``strip()`` would hide it, so the write
    is kept binary rather than left to be discovered. The ``0o600`` is a POSIX
    tidiness that Windows ignores — this is an identifier that travels in every
    client id, not a secret.
    """
    global _install_id
    if _install_id is not None:
        return _install_id

    from .paths import ensure_state_dir

    path = Path(ensure_state_dir()) / INSTALL_ID_FILE
    minted = uuid.uuid4().hex[:12]
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        minted = _read_minted(path) or minted
    except OSError:
        # An unwritable state directory leaves us with a per-process id, which
        # means durable sessions are abandoned on every restart. Say so rather
        # than degrade silently.
        logger.warning(
            "[MQTT] Could not persist an install id under %s; using a per-process "
            "one, so broker sessions will not be reused across restarts",
            path.parent,
        )
    else:
        with os.fdopen(fd, "wb") as handle:
            handle.write(minted.encode("utf-8"))

    _install_id = minted
    return minted


def _read_minted(path: Path) -> str:
    """Read an id another process is creating, tolerating its empty window.

    ``O_CREAT | O_EXCL`` makes the file appear before its contents do, so a
    racing reader can arrive between the two. The wait is bounded and only ever
    happens on the first run of the first two processes, so a few milliseconds
    here costs nothing measurable and buys agreement on the identity.
    """
    for attempt in range(_READ_ATTEMPTS):
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
        if value:
            return value
        if attempt + 1 < _READ_ATTEMPTS:
            time.sleep(_READ_BACKOFF_SECONDS)
    return ""


#: How long the broker keeps an infrastructure connection's session after it
#: disconnects. Long enough that a server restart, a node reboot or an overnight
#: outage resumes where it left off; short enough that an install that is
#: decommissioned, or a node that never comes back, stops costing broker state.
SERVER_SESSION_EXPIRY_SECONDS = 86400

#: How long the broker keeps an *agent's* session. Much shorter than the
#: server's: durability for an agent is about surviving a reconnect or a reboot,
#: not about replaying hours of readings that are stale by the time they arrive.
AGENT_SESSION_EXPIRY_SECONDS = 3600


def session_kwargs(expiry_seconds: int) -> dict[str, Any]:
    """Connect arguments that make the broker hold this session for a while.

    MQTT v5 rather than v3.1.1, which is what ``clean_session=False`` speaks.
    A v3.1.1 durable session has **no expiry**: the broker keeps it until the
    client returns with a clean session, and with ``persistence true`` -- which
    every broker this ships with sets -- it survives a broker restart too. So an
    abandoned client leaves state behind for ever, and nothing in the protocol
    reclaims it. Naming a lifetime is the whole point of moving.

    The protocol version is per connection, so callers adopt this one at a time.
    """
    properties = Properties(PacketTypes.CONNECT)
    properties.SessionExpiryInterval = expiry_seconds
    return {
        "protocol": aiomqtt.ProtocolVersion.V5,
        "clean_start": False,
        "properties": properties,
    }


def v5_kwargs() -> dict[str, Any]:
    """Connect arguments for a short-lived connection that reads user properties.

    Only MQTT v5 carries them, and a node's signature travels in them, so a
    v3.1.1 subscriber receives every node's message as unsigned. Unlike
    :func:`session_kwargs`, the session ends with the connection.
    """
    return {"protocol": aiomqtt.ProtocolVersion.V5}


def client_id(role: str, scope: str, detail: str | None = None) -> str:
    """Build an MQTT client id: ``wactorz-<role>-<scope>[-<detail>]``.

    ``role`` says what the connection is for (``pub``, ``srv``, ``mon``,
    ``node``, ``nodepub``), ``scope`` is what it belongs to — :func:`install_id`
    for server-side connections, the node name on a node — and ``detail``
    separates connections that share a role and scope.

    ⚠ **``detail`` is not optional for a role that opens more than one
    connection.** Main runs several long-lived listeners; giving any two of them
    the same id makes the broker kick them in a loop, inside a single process.

    The install's namespace (``WACTORZ_NAMESPACE``) is part of the id when one is
    set. A durable session keeps its subscriptions, so an id shared across a
    namespace change would resume the old namespace's subscriptions beside the
    new ones, and the install would go on hearing the other namespace's topics.
    With no namespace the id is as it always is.

    The namespace goes first, after its length: ``wactorz3.dev-node-rpi``.
    Joined with ``-`` like the rest it would be ambiguous, since a namespace and a
    node name may both contain one: namespace ``dev`` and node ``rpi`` would read
    like node ``rpi-dev`` with none, and two connections sharing an id disconnect
    each other in a loop. ``wactorz-`` starts an id with no namespace, a digit
    one with, and the length says where the namespace ends.
    """
    namespace = topics.NAMESPACE
    parts = [f"wactorz{len(namespace)}.{namespace}" if namespace else "wactorz", role, scope]
    if detail:
        parts.append(detail)
    return "-".join(parts)


def agent_client_id(actor_id: str, node: str = "", purpose: str | None = None) -> str:
    """The client id of a connection an agent holds: scoped to where it runs.

    Actor ids come from the agent's name, so the same agent has the same id on
    every machine. Scoped by the id alone, a copy on a node and a copy on main --
    the two sides of a migration, or a node still running what main took back --
    took each other's connection in a loop, each one's connect the other's
    disconnect. The scope is the node's name on a node and this install on main,
    as it is for every other connection; ``purpose`` separates the connections
    one agent holds.
    """
    detail = f"{actor_id}-{purpose}" if purpose else actor_id
    return client_id("agent", node or install_id(), detail)


def reconnect_wait(delay: float) -> float:
    """How long to wait before trying the broker again: ``delay``, and a little more.

    Every actor holds a connection of its own, and a broker that restarts
    drops them all in the same instant. Waiting the same time, they would all
    come back in the same instant too, and again at each retry after. With up
    to half the delay added, differently for each, they arrive a few at a time.
    Never less than ``delay``: that is the pause the broker was promised.
    """
    return delay * random.uniform(1.0, 1.5)  # noqa: S311  # spreading retries, not a secret


#: How long closing a connection whose opener was cancelled may take. A broker
#: that never acknowledges the disconnect is not waited on for ever.
ABANDONED_CONNECT_CLOSE_S = 10.0

#: Closes of connections whose opener was cancelled, held so none is collected
#: before it finishes.
_closing_abandoned: set[asyncio.Task[None]] = set()


async def _close_abandoned(client: aiomqtt.Client, attempt: "asyncio.Future[Any]") -> None:
    """Disconnect ``client`` once its cancelled connect ``attempt`` has finished."""
    await asyncio.wait({attempt})
    if attempt.cancelled() or attempt.exception() is not None:
        # The connect failed on its own; aiomqtt has nothing open to close.
        return
    closing = asyncio.ensure_future(client.__aexit__(None, None, None))
    done, _ = await asyncio.wait({closing}, timeout=ABANDONED_CONNECT_CLOSE_S)
    if closing not in done:
        closing.cancel()
        logger.debug("[MQTT] A connection opened after its caller left did not close in time")
    elif closing.exception() is not None:
        logger.debug(
            "[MQTT] Closing a connection opened after its caller left failed",
            exc_info=closing.exception(),
        )


class Client(aiomqtt.Client):
    """``aiomqtt.Client`` that closes a connection its opener was cancelled while making.

    aiomqtt connects on a worker thread. A task cancelled while that connect is
    still running leaves ``async with`` before entering it, so ``__aexit__``
    never runs, and the socket the worker thread goes on to open stays
    registered with the event loop, with nothing left to close it. An agent
    stopped just after it starts is such a task. Here the connect is left to
    finish and then closed, without holding up the cancelled caller.

    With ``manual_ack`` the broker is not told a message arrived until `confirm`
    is called for it, and sends it again on a later connection until it is.
    """

    def __init__(self, *args: Any, manual_ack: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        #: The numbers of the messages the broker marked as sent before.
        self._sent_before: set[int] = set()
        if manual_ack:
            self._client.manual_ack_set(True)

    def _on_message(self, client: Any, userdata: Any, message: Any) -> None:
        # The mark is on paho's message and not on the one aiomqtt makes of it.
        # A number is not used again until its message is confirmed.
        if message.dup:
            self._sent_before.add(message.mid)
        else:
            self._sent_before.discard(message.mid)
        super()._on_message(client, userdata, message)

    def sent_before(self, mid: int) -> bool:
        """Whether the broker had sent message ``mid`` on an earlier connection."""
        return mid in self._sent_before

    def confirm(self, mid: int, qos: int) -> bool:
        """Tell the broker message ``mid`` was handled. False when it could not be told."""
        return self._client.ack(mid, qos) == MQTTErrorCode.MQTT_ERR_SUCCESS

    async def __aenter__(self) -> "Client":
        attempt = asyncio.ensure_future(super().__aenter__())
        try:
            await asyncio.shield(attempt)
        except asyncio.CancelledError:
            closing = asyncio.ensure_future(_close_abandoned(self, attempt))
            _closing_abandoned.add(closing)
            closing.add_done_callback(_closing_abandoned.discard)
            raise
        return self


def mqtt_client(hostname: str, port: int, **kwargs: Any) -> aiomqtt.Client:
    """Build an ``aiomqtt.Client`` with broker credentials and TLS injected from CONFIG.

    Each is only added when configured *and* not already supplied by the caller,
    so explicit per-call overrides still win.
    """
    from ..config import CONFIG

    if "username" not in kwargs and CONFIG.mqtt_username:
        kwargs["username"] = CONFIG.mqtt_username
    if "password" not in kwargs and CONFIG.mqtt_password:
        kwargs["password"] = CONFIG.mqtt_password
    if tls_enabled(CONFIG.mqtt_tls) and "tls_context" not in kwargs and "tls_params" not in kwargs:
        kwargs["tls_context"] = client_context(CONFIG.mqtt_tls_ca, CONFIG.mqtt_tls_check_hostname)
    return Client(hostname, port, **kwargs)


def broker_exposure_warning(host: str, username: str) -> str | None:
    """What to say at startup about a broker that is not on this machine.

    Naming what actually travels, because the risk is not "unencrypted
    telemetry". The runner **executes code delivered over the broker**
    (`nodes/<name>/spawn`), so anyone who can read the wire sees that code and
    anyone who can write to it runs code on every node. Plaintext plus anonymous
    is remote code execution offered to the network segment.

    There is no TLS support in this client, so a non-loopback broker is always
    plaintext — the message says so rather than implying a setting exists to
    turn it on. Returns None when the broker is local, where none of this bites.
    """
    from .net import is_loopback

    if is_loopback(host):
        return None
    anonymous = not (username or "").strip()
    return (
        f"MQTT broker {host} is not on this machine and the connection is unencrypted"
        f"{' and unauthenticated' if anonymous else ''}. "
        "Broker traffic includes the code spawned agents run, so anyone who can "
        "read this network sees it"
        f"{' and anyone who can reach the broker can run code on every node' if anonymous else ''}. "
        "Keep the broker on localhost, or put it on a network you trust"
        f"{' and set MQTT_USERNAME/MQTT_PASSWORD' if anonymous else ''}."
    )


def publish_properties(user_properties: Sequence[tuple[str, str]]) -> Properties:
    """MQTT v5 PUBLISH properties carrying ``user_properties``, as (name, value) pairs.

    Only v5 connections carry them; every connection here is one, see
    :func:`session_kwargs`.
    """
    properties = Properties(PacketTypes.PUBLISH)
    properties.UserProperty = list(user_properties)
    return properties


def user_properties(msg: Any) -> dict[str, str]:
    """The MQTT v5 user properties a received message carries, by name."""
    pairs = getattr(getattr(msg, "properties", None), "UserProperty", None) or []
    return {str(name): str(value) for name, value in pairs}
