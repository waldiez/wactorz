# SPDX-License-Identifier: Apache-2.0
import asyncio
import sys
import threading
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from wactorz.catalogue_agents.reachy_mini_agent import AGENT_CODE
from wactorz.catalogue_agents.reachy_wake import WakeDetector, WakeWordError

NS: dict[str, Any] = {}
exec(compile(AGENT_CODE, "reachy-mini", "exec"), NS)


def test_missing_optional_decoder_has_install_hint(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "pocketsphinx", None)
    with pytest.raises(WakeWordError, match="reachy-wake"):
        WakeDetector("hey reachy")


def test_bundled_dictionary_supports_reachy_without_download() -> None:
    pytest.importorskip("pocketsphinx")
    detector = WakeDetector("Hey Reachy")
    assert detector.phrase == "hey reachy"
    assert detector.decoder.lookup_word("reachy")
    with pytest.raises(WakeWordError, match="Unknown wake word"):
        WakeDetector("zzqqxx")


async def test_playback_preempts_wake_capture_before_sound_and_drops_stale_hit(monkeypatch) -> None:
    agent = SimpleNamespace(state={}, log=AsyncMock(), publish=AsyncMock())
    listening = threading.Event()
    released = threading.Event()

    def detect(_media, cancel) -> bool:
        listening.set()
        cancel.wait(5)
        released.set()
        return True

    detector = SimpleNamespace(listen=detect)
    start = AsyncMock()
    monkeypatch.setitem(NS, "_require_mic", Mock())
    monkeypatch.setitem(NS, "_conversation_start", start)
    task = asyncio.create_task(NS["_wake_word_loop"](agent, detector))
    try:
        assert await asyncio.to_thread(listening.wait, 2)
        async with NS["_pause_wake"](agent):
            assert released.is_set()
            start.assert_not_awaited()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_local_detection_opens_only_one_bounded_voice_turn(monkeypatch) -> None:
    agent = SimpleNamespace(state={}, log=AsyncMock(), publish=AsyncMock())
    detector = SimpleNamespace(listen=Mock(return_value=True))
    activated = asyncio.Event()

    async def start(_agent, payload) -> None:
        assert payload["max_turns"] == 1 and 0 < payload["inactivity_timeout"] <= 10
        _agent.state["conversation_session"] = {"active": True}
        activated.set()

    monkeypatch.setitem(NS, "_require_mic", Mock())
    monkeypatch.setitem(NS, "_conversation_start", start)
    task = asyncio.create_task(NS["_wake_word_loop"](agent, detector))
    try:
        await asyncio.wait_for(activated.wait(), 2)
        assert detector.listen.call_count == 1
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_mic_failure_disarms_and_reports_once(monkeypatch) -> None:
    agent = SimpleNamespace(state={}, log=AsyncMock(), publish=AsyncMock())
    detector = SimpleNamespace(listen=Mock(side_effect=RuntimeError("device lost")))
    monkeypatch.setitem(NS, "_require_mic", Mock())
    await NS["_wake_word_loop"](agent, detector)
    event = agent.publish.await_args.args[1]
    assert event["ok"] is False and "device lost" in event["error"]
    assert detector.listen.call_count == 1
    assert "_wake_worker" not in agent.state


@pytest.mark.parametrize(
    ("setting", "armed"), [("", False), ("off", False), ("sometimes", False), ("on", True)]
)
async def test_startup_requires_an_explicit_valid_opt_in(monkeypatch, setting, armed) -> None:
    agent = SimpleNamespace(state={}, log=AsyncMock())
    activate = AsyncMock()
    monkeypatch.setenv("REACHY_WAKE_WORD", setting)
    monkeypatch.setitem(NS, "_wake_word", activate)
    await NS["_arm_configured_wake"](agent)
    assert bool(activate.await_count) == armed
    if setting == "sometimes":
        agent.log.assert_awaited_once()


async def test_chat_can_arm_then_disarm_the_optional_wake_worker(monkeypatch) -> None:
    agent = SimpleNamespace(
        state={"mini": object()},
        publish=AsyncMock(),
        log=AsyncMock(),
        run_in_background=asyncio.create_task,
    )
    listening = asyncio.Event()

    async def monitor(_agent, _detector) -> None:
        listening.set()
        await asyncio.Future()

    monkeypatch.setitem(NS, "_voice_input_problem", lambda *_a, **_kw: None)
    monkeypatch.setitem(NS, "_require_mic", Mock())
    monkeypatch.setitem(NS, "_wake_word_loop", monitor)
    monkeypatch.setattr(
        "wactorz.catalogue_agents.reachy_wake.WakeDetector",
        lambda phrase: SimpleNamespace(phrase=phrase),
    )
    result = await NS["handle_task"](agent, {"text": "enable hey reachy"})
    assert result["ok"] and result["armed"]
    await asyncio.wait_for(listening.wait(), 2)
    result = await NS["handle_task"](agent, {"text": "disable hey reachy"})
    assert result["ok"] and not result["armed"] and "_wake_task" not in agent.state
    monkeypatch.setenv("REACHY_WAKE_WORD", "on")
    await NS["_arm_configured_wake"](agent)
    assert "_wake_task" not in agent.state
