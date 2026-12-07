# SPDX-License-Identifier: Apache-2.0
"""One sentence, two requests, and the half that must not be dropped.

`_embodied_command_for_text` matches a verb *anywhere* in a sentence and returns
exactly one command, and `handle_task` then replaces the whole request with it.
For "do a dance" that is right and saves an LLM call. For "turn on the light and
do a dance" it discards the smart-home half with no error and no mention, and
the reply reads as a success — which is the shape of failure a user cannot tell
apart from the robot simply not managing the task.

Only the planner can emit a robot command and a Home Assistant command from one
sentence, so a request naming both belongs to it.
"""

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from wactorz.catalogue_agents.reachy_mini_agent import AGENT_CODE

NS: dict[str, Any] = {}
exec(compile(AGENT_CODE, "reachy_mini_agent<AGENT_CODE>", "exec"), NS)


def shortcut(text: str) -> Any:
    return NS["_embodied_command_for_text"](text)


class TestASentenceThatAlsoAsksForSomethingElse:
    """These must reach the planner, which can emit a robot command and a Home
    Assistant command from one sentence."""

    @pytest.mark.parametrize(
        "text",
        [
            "turn on the light and make it green and do a dance",
            "turn the light green and do a dance",
            "turn on the light and nod",
            "do a dance and turn the light red",
            "dim the lamp then wiggle",
            "turn off the switch and look around",
            "put the tv on and nod",
        ],
    )
    def test_the_shortcut_stands_aside(self, text: str) -> None:
        assert shortcut(text) is None, (
            "the shortcut answered a two-part request with one command, which "
            "silently discards the other part"
        )

    @pytest.mark.parametrize(
        "text",
        [
            "άναψε το φως και χόρεψε",
            "σβήσε τη λάμπα και κούνα τις κεραίες",
        ],
    )
    def test_it_stands_aside_in_greek_too(self, text: str) -> None:
        """Greek joins clauses with «και», which no English joiner would catch."""
        assert shortcut(text) is None


class TestSingleRequestsStayInstant:
    """The shortcut exists to skip an LLM call. Deferring everything with a
    conjunction in it would trade one bug for a slower robot."""

    @pytest.mark.parametrize(
        ("text", "expected_cmd"),
        [
            ("do a dance", "gesture"),
            ("nod", "gesture"),
            ("turn around", "gesture"),
            ("look around", "look_around"),
            ("what do you see", "look_around"),
            ("calm down", "life"),
            ("showtime", "life"),
            ("antennas only", "life"),
            ("stop moving", "life"),
        ],
    )
    def test_it_still_answers_directly(self, text: str, expected_cmd: str) -> None:
        result = shortcut(text)
        assert result is not None, f"{text!r} lost its shortcut"
        assert result["cmd"] == expected_cmd

    def test_a_conjunction_alone_does_not_defer(self) -> None:
        """ "Turn around and tell me what you see" is one `look_behind`, not two
        requests — the command already does both halves."""
        result = shortcut("Turn around and tell me what you see")

        assert result is not None
        assert result["cmd"] == "look_behind"

    def test_a_light_named_without_a_second_request_is_untouched(self) -> None:
        """No joiner, so nothing was dropped; this always went to the planner."""
        assert shortcut("turn on the light") is None

    def test_around_is_not_mistaken_for_the_word_and(self) -> None:
        """The joiner is matched with spaces, so "around" cannot trip it."""
        assert shortcut("look around") is not None


class TestTheGuardItself:
    def test_a_joiner_with_no_other_domain_is_not_compound(self) -> None:
        assert NS["_asks_for_more_than_one_thing"]("nod and smile", "nod and smile") is False

    def test_a_joiner_plus_a_device_is_compound(self) -> None:
        text = "turn on the light and nod"
        assert NS["_asks_for_more_than_one_thing"](text, text) is True

    def test_a_device_with_no_joiner_is_not_compound(self) -> None:
        text = "turn on the light"
        assert NS["_asks_for_more_than_one_thing"](text, text) is False

    def test_the_exempt_phrases_are_never_treated_as_compound(self) -> None:
        for phrase in NS["_JOINED_SINGLE_INTENTS"]:
            assert NS["_asks_for_more_than_one_thing"](phrase, phrase) is False

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("nod and dance", ["nod", "dance"]),
            ("dance then nod", ["dance", "nod"]),
            ("nod, then nod; wiggle your antennas", ["nod", "nod", "wiggle"]),
        ],
    )
    async def test_dispatches_each_clause_once_in_order(self, monkeypatch, text, expected) -> None:
        agent = SimpleNamespace(state={"mini": object()}, publish=AsyncMock(), log=AsyncMock())

        async def gesture(_agent, payload) -> dict[str, str]:
            return {"result": payload["name"]}

        handler = AsyncMock(side_effect=gesture)
        monkeypatch.setitem(NS, "_gesture", handler)
        result = await NS["handle_task"](agent, {"text": text})
        assert result["ok"] and result["completed"] == expected
        assert [c.args[1]["name"] for c in handler.await_args_list] == expected

    @pytest.mark.parametrize(
        "text",
        ["nod or dance", "don't dance", "dance and fly", "nod and stop moving", "what is a dance"],
    )
    async def test_ambiguous_unsupported_and_conflicting_requests_do_not_move(
        self, monkeypatch, text
    ) -> None:
        agent = SimpleNamespace(state={"mini": object()}, publish=AsyncMock(), log=AsyncMock())
        gesture = AsyncMock()
        monkeypatch.setitem(NS, "_gesture", gesture)
        result = await NS["handle_task"](agent, {"text": text})
        assert not result["ok"]
        gesture.assert_not_awaited()

    async def test_partial_failure_reports_completed_steps_and_does_not_replay(
        self, monkeypatch
    ) -> None:
        agent = SimpleNamespace(state={"mini": object()}, publish=AsyncMock(), log=AsyncMock())
        gesture = AsyncMock(side_effect=[{"result": "Nodded."}, RuntimeError("motor unavailable")])
        monkeypatch.setitem(NS, "_gesture", gesture)
        result = await NS["handle_task"](agent, {"text": "nod and dance then nod"})
        assert not result["ok"] and result["completed"] == ["nod"]
        assert result["failed_action"] == "dance" and gesture.await_count == 2
        assert agent.publish.await_args.args[1]["ok"] is False

    async def test_competing_motor_command_is_refused_and_stop_aborts_sequence(
        self, monkeypatch
    ) -> None:
        started, finish = asyncio.Event(), asyncio.Event()
        agent = SimpleNamespace(
            state={"mini": SimpleNamespace()}, publish=AsyncMock(), log=AsyncMock()
        )

        async def held(_agent, _payload) -> dict[str, str]:
            started.set()
            await finish.wait()
            return {"result": "Nodded."}

        gesture = AsyncMock(side_effect=held)
        monkeypatch.setitem(NS, "_gesture", gesture)
        monkeypatch.setitem(NS, "_stop_audio", AsyncMock())
        first = asyncio.create_task(NS["handle_task"](agent, {"text": "nod then dance"}))
        await started.wait()
        denied = await NS["_dispatch"](agent, "set_pose", {"yaw": 5}, True)
        assert not denied["ok"] and "in progress" in denied["error"]
        assert (await NS["handle_task"](agent, {"text": "stop"}))["ok"]
        finish.set()
        result = await first
        assert not result["ok"] and gesture.await_count == 1
        assert not agent.state["_command_motion"]


async def test_turn_and_gesture_use_their_own_validated_handlers(monkeypatch) -> None:
    agent = SimpleNamespace(state={"mini": object()}, publish=AsyncMock(), log=AsyncMock())
    turn = AsyncMock(return_value={"result": "Turned."})
    gesture = AsyncMock(return_value={"result": "Nodded."})
    monkeypatch.setitem(NS, "_turn", turn)
    monkeypatch.setitem(NS, "_gesture", gesture)
    result = await NS["handle_task"](agent, {"text": "turn right by 25 degrees then nod"})
    assert result["completed"] == ["turn", "nod"]
    assert turn.await_args is not None
    assert turn.await_args.args[1] == {"cmd": "turn", "angle": -25}
