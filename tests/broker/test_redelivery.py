# SPDX-License-Identifier: Apache-2.0
"""``redeliver=True`` over a real broker: across a stop, and across a process that dies.

What the broker sends again, under which number and marked how, is the broker's to
decide, and the whole feature rests on it.
"""

import asyncio
import os
import socket
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest

from wactorz.core.actor import Actor, Message
from wactorz.core.mqtt import mqtt_client
from wactorz.core.redelivery import MAX_DEATHS
from wactorz.core.subscriptions import SubscriptionHub

from .conftest import until, without_wactorz_settings

pytestmark = [pytest.mark.real_mqtt_client, pytest.mark.timeout(240)]

#: More than the broker sends unconfirmed at once by default.
MANY = 50

#: An agent in a process of its own, which one message ends on the spot.
_DIES = """
import asyncio, os, sys
from wactorz.core.actor import Actor

HOST, PORT, STATE, NAME, TOPIC = sys.argv[1], int(sys.argv[2]), *sys.argv[3:6]


class Taker(Actor):
    async def handle_message(self, msg):
        return None

    async def take(self, payload):
        if payload == "deadly":
            await asyncio.sleep(0.5)  # for the others to be in hand too
            os._exit(9)
        await asyncio.sleep(1)
        print("handled", payload, flush=True)


async def main():
    taker = Taker(name=NAME, persistence_dir=STATE)
    taker._mqtt_broker, taker._mqtt_port = HOST, PORT
    taker.subscribe(TOPIC, taker.take, redeliver=True, concurrency=3)
    if sys.argv[6:] == ["subscribe"]:
        while any(hub._client is None for hub in taker._redelivery_hubs):
            await asyncio.sleep(0.05)
    else:
        await asyncio.sleep(5)  # longer than the deadly message takes to end this
    await asyncio.sleep(0.5)
    for task in taker._tasks:
        task.cancel()
    await asyncio.gather(*taker._tasks, return_exceptions=True)


asyncio.run(main())
"""


class Taker(Actor):
    def __init__(self, broker: tuple[str, int], gate: asyncio.Event, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._mqtt_broker, self._mqtt_port = broker
        self.gate = gate
        self.began: list[Any] = []
        self.handled: list[Any] = []

    async def take(self, payload: Any) -> None:
        self.began.append(payload)
        await self.gate.wait()
        self.handled.append(payload)

    async def handle_message(self, msg: Message) -> None:
        return None


async def _publish(broker: tuple[str, int], topic: str, payloads: list[Any]) -> None:
    async with mqtt_client(*broker) as client:
        for payload in payloads:
            await client.publish(topic, str(payload), qos=1)


async def _ready(taker: Taker) -> None:
    hubs = taker._redelivery_hubs
    await until(lambda: all(h._client is not None for h in hubs), "the agent connected")
    await asyncio.sleep(0.5)  # the subscription itself, which the hub does not announce


async def test_nothing_is_lost_across_a_stop(broker: tuple[str, int], tmp_path: Path) -> None:
    topic = f"redelivery/{uuid.uuid4().hex[:8]}"
    name = f"taker-{uuid.uuid4().hex[:8]}"
    shut, opened = asyncio.Event(), asyncio.Event()
    opened.set()
    first = Taker(broker, shut, name=name, persistence_dir=str(tmp_path))
    first.subscribe(topic, first.take, redeliver=True, concurrency=3)
    await _ready(first)
    await _publish(broker, topic, list(range(MANY)))
    await until(lambda: len(first.began) == 3, "three messages being handled")
    await first.stop()
    await _publish(broker, topic, [MANY])

    second = Taker(broker, opened, name=name, persistence_dir=str(tmp_path))
    second.subscribe(topic, second.take, redeliver=True, concurrency=3)
    await until(lambda: len(second.handled) > MANY, "every message handled")
    await asyncio.sleep(0.5)
    await second.stop()

    assert first.handled == []
    assert sorted(second.handled) == list(range(MANY + 1))

    third = Taker(broker, opened, name=name, persistence_dir=str(tmp_path))
    third.subscribe(topic, third.take, redeliver=True)
    await _ready(third)
    await third.stop()
    assert third.began == [], "all of them were confirmed"


async def test_a_message_that_ends_the_process_is_given_up_and_the_rest_are_handled(
    broker: tuple[str, int], tmp_path: Path
) -> None:
    topic = f"redelivery/{uuid.uuid4().hex[:8]}"
    name = f"taker-{uuid.uuid4().hex[:8]}"
    script = tmp_path / "taker.py"
    script.write_text(_DIES, encoding="utf-8")
    # Its own install, as the client id the broker knows it by is made from that.
    # An empty settings file, so that a developer's own `.env` is not read.
    settings = tmp_path / "settings.env"
    settings.touch()
    environment = without_wactorz_settings(os.environ) | {
        "WACTORZ_STATE_DIR": str(tmp_path),
        "WACTORZ_ENV_FILE": str(settings),
    }

    async def run(*extra: str) -> subprocess.CompletedProcess[str]:
        return await asyncio.to_thread(
            subprocess.run,
            [sys.executable, str(script), *map(str, broker), str(tmp_path), name, topic, *extra],
            env=environment,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=40,
            check=False,
        )

    # The session has to exist before anything is published for it.
    made = await run("subscribe")
    assert made.returncode == 0, made.stderr
    await _publish(broker, topic, ['"next"', '"deadly"', '"last"'])

    deaths = 0
    handled: list[str] = []
    for _ in range(MAX_DEATHS + 3):
        ran = await run()
        handled += ran.stdout.splitlines()
        if ran.returncode != 9:
            break
        deaths += 1

    assert ran.returncode == 0, ran.stderr
    assert deaths == MAX_DEATHS + 1, "the first of them is not counted"
    assert "handled last" in handled
    assert "handled next" in handled


async def test_a_full_topic_does_not_hold_up_another(
    broker: tuple[str, int], tmp_path: Path
) -> None:
    """Every message of one topic waits for a message on the other."""
    name = f"taker-{uuid.uuid4().hex[:8]}"
    gate = asyncio.Event()
    taker = Taker(broker, gate, name=name, persistence_dir=str(tmp_path))

    async def let_go(_payload: Any) -> None:
        gate.set()

    taker.subscribe(f"{name}/full", taker.take, redeliver=True)
    taker.subscribe(f"{name}/other", let_go, redeliver=True)
    await _ready(taker)
    await _publish(broker, f"{name}/full", list(range(130)))
    await _publish(broker, f"{name}/other", [1])

    await until(lambda: len(taker.handled) == 130, "every message handled")
    await taker.stop()
    assert taker.handled == list(range(130))


async def test_a_dropped_connection_and_a_payload_nobody_can_read(
    broker: tuple[str, int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A retained message is not handled again at a reconnect, and nesting ends no connection."""
    monkeypatch.setattr(SubscriptionHub, "RECONNECT_DELAY", 0.2)
    name = f"taker-{uuid.uuid4().hex[:8]}"
    gate = asyncio.Event()
    gate.set()
    async with mqtt_client(*broker) as client:
        await client.publish(name, "1", qos=1, retain=True)
    taker = Taker(broker, gate, name=name, persistence_dir=str(tmp_path))
    taker.subscribe(name, taker.take, redeliver=True)
    hub = taker._redelivery_hubs[0]
    await until(lambda: taker.handled == [1], "the retained message")
    nested = "[" * 100_000
    await _publish(broker, name, [nested])
    await until(lambda: len(taker.handled) == 2 and not hub._open, "the nested one")
    await asyncio.sleep(0.5)  # for the broker to have the confirmation

    first = hub._client
    first._client._sock.shutdown(socket.SHUT_RDWR)
    await until(lambda: hub._client not in (None, first), "a new connection")
    await _publish(broker, name, [2])
    await until(lambda: 2 in taker.handled, "the one after the reconnect")
    await taker.stop()
    async with mqtt_client(*broker) as client:
        await client.publish(name, None, qos=1, retain=True)

    assert taker.handled == [1, {"raw": nested}, 2]
