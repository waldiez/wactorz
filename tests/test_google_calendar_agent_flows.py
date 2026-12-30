# SPDX-License-Identifier: Apache-2.0
"""The calendar agent's request flow: understanding a request, then serving it.

A request is understood by the model when there is one and by a rule-based
parser otherwise. Event times are computed in the calendar's time zone, named
by `CALENDAR_MCP_TIMEZONE` or `TZ`, and fall back to local time when that name
is not a zone this machine knows — the offsets in the timestamps still pin the
window.

An event missing its title or time is held, and the next message that supplies
the missing part completes it, so "add a meeting" followed by "tomorrow 3pm to
4pm" creates one event rather than listing tomorrow's.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from wactorz.agents import google_calendar_agent as cal_mod
from wactorz.agents.google_calendar_agent import (
    GoogleCalendarAgent,
    _calendar_timezone,
    _extract_json,
    _fallback_parse,
    _list_events_arguments,
    _parse_create_details,
    _time_on_day,
)
from wactorz.core.actor import Message, MessageType
from wactorz.interfaces import mcp_server


class _Llm:
    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)

    async def complete(self, **_kwargs: Any) -> Any:
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply, {"input_tokens": 2, "output_tokens": 1, "cost_usd": 0.001}


class _Client:
    def __init__(self, answer: str | Exception = "ok") -> None:
        self.answer = answer
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, tool: str, args: dict[str, Any]) -> str:
        self.calls.append((tool, args))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _agent(
    tmp_path: Path, llm: _Llm | None = None, answer: str | Exception = "ok"
) -> tuple[GoogleCalendarAgent, _Client]:
    agent = GoogleCalendarAgent(llm_provider=None, persistence_dir=str(tmp_path))
    agent.llm = llm  # pyright: ignore[reportAttributeAccessIssue]
    client = _Client(answer)
    agent.client = client  # pyright: ignore[reportAttributeAccessIssue]
    return agent, client


@pytest.fixture(autouse=True)
def _utc_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CALENDAR_MCP_TIMEZONE", "UTC")


class TestTimeZone:
    def test_a_named_zone_is_used_and_handed_to_the_api(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CALENDAR_MCP_TIMEZONE", "Europe/Athens")

        tz, name = _calendar_timezone()

        assert name == "Europe/Athens"
        assert datetime(2026, 7, 1, tzinfo=tz).utcoffset() == timedelta(hours=3)

    def test_an_unknown_zone_falls_back_to_local_time(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CALENDAR_MCP_TIMEZONE", "Mars/Olympus")

        tz, _ = _calendar_timezone()

        assert tz is not None

    @pytest.mark.usefixtures("machine_in_athens")
    @pytest.mark.parametrize("module", [cal_mod, mcp_server])
    def test_with_none_named_the_machine_s_own_zone_follows_its_clocks(
        self, module: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # `TZ` stands for the machine's setting here, so the calendar is kept from it
        # by a name that is no zone.
        monkeypatch.setenv("CALENDAR_MCP_TIMEZONE", "Not/AZone")

        tz, name = module._calendar_timezone()

        assert name is None
        assert datetime(2026, 7, 1, 10, tzinfo=tz).isoformat() == "2026-07-01T10:00:00+03:00"
        assert datetime(2026, 12, 1, 10, tzinfo=tz).isoformat() == "2026-12-01T10:00:00+02:00"

    @pytest.mark.parametrize(
        ("now", "end"),
        [
            # An hour before the clocks go back from 04:00 to 03:00, and forward from 03:00.
            (datetime(2026, 10, 25, 0, tzinfo=UTC), "2026-10-25T04:00:00+02:00"),
            (datetime(2027, 3, 28, 0, tzinfo=UTC), "2027-03-28T05:00:00+03:00"),
        ],
    )
    def test_two_hours_are_two_hours_across_a_clock_change(
        self, now: datetime, end: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Clock(datetime):
            @classmethod
            def now(cls, tz: Any = None) -> datetime:  # pyright: ignore[reportIncompatibleMethodOverride]
                return now.astimezone(tz)

        monkeypatch.setenv("CALENDAR_MCP_TIMEZONE", "Europe/Athens")
        monkeypatch.setattr(cal_mod, "datetime", Clock)

        details = _parse_create_details("make an event now for 2 hours")

        assert datetime.fromisoformat(details["end"]) - now == timedelta(hours=2)
        assert details["end"] == end

    @pytest.mark.parametrize(
        ("action", "days"), [("today", 1), ("tomorrow", 1), ("week", 7), ("list_events", 365)]
    )
    def test_each_listing_covers_its_window(self, action: str, days: int) -> None:
        args = _list_events_arguments(action, 5)

        start = datetime.fromisoformat(args["startTime"])
        end = datetime.fromisoformat(args["endTime"])
        assert end - start == timedelta(days=days)
        assert args["pageSize"] == 5 and args["timeZone"] == "UTC"

    def test_twelve_oclock_is_read_correctly(self) -> None:
        day = datetime(2026, 1, 1, tzinfo=UTC)

        assert _time_on_day(day, 12, 0, "am").hour == 0
        assert _time_on_day(day, 12, 30, "pm").hour == 12
        assert _time_on_day(day, 3, 0, "pm").hour == 15


class TestParsing:
    def test_a_titled_range_tomorrow(self) -> None:
        details = _parse_create_details("add a meeting called Standup tomorrow 11pm to 1am")

        start = datetime.fromisoformat(details["start"])
        end = datetime.fromisoformat(details["end"])
        assert details["summary"] == "Standup"
        assert (start.hour, end.hour) == (23, 1)
        assert end - start == timedelta(hours=2), "an end before the start rolls to the next day"

    def test_now_for_a_duration(self) -> None:
        details = _parse_create_details("block now for 30 minutes")

        start = datetime.fromisoformat(details["start"])
        assert datetime.fromisoformat(details["end"]) - start == timedelta(minutes=30)

    def test_a_single_time_lasts_an_hour(self) -> None:
        details = _parse_create_details("dentist at 3pm")

        start = datetime.fromisoformat(details["start"])
        assert (start.hour, datetime.fromisoformat(details["end"]) - start) == (
            15,
            timedelta(hours=1),
        )

    def test_empty_text_has_no_details(self) -> None:
        assert _parse_create_details("  ") == {}

    @pytest.mark.parametrize(
        ("text", "action"),
        [
            ("help", "help"),
            ("book a room at 2pm", "create_event"),
            ("cancel that", "delete_event"),
            ("what about tomorrow", "tomorrow"),
            ("this week please", "week"),
            ("show my agenda", "list_events"),
            ("hello", "today"),
        ],
    )
    def test_the_rule_based_parser(self, text: str, action: str) -> None:
        assert _fallback_parse(text)["action"] == action

    def test_json_is_found_inside_fences(self) -> None:
        assert _extract_json('```json\n{"action": "week"}\n```') == '{"action": "week"}'


class TestServing:
    async def test_an_empty_request_lists_today(self, tmp_path: Path) -> None:
        agent, client = _agent(tmp_path)

        await agent._process({})

        assert client.calls[0][0] == "list_events"

    async def test_the_model_decides_and_a_create_keeps_the_parsed_times(
        self, tmp_path: Path
    ) -> None:
        agent, client = _agent(
            tmp_path,
            _Llm('{"action": "create_event", "summary": "Dentist", "location": "Main St"}'),
        )

        await agent._process({"text": "dentist at 3pm"})

        tool, args = client.calls[0]
        assert tool == "create_event"
        assert args["summary"] == "Dentist" and args["location"] == "Main St"
        assert datetime.fromisoformat(args["startTime"]).hour == 15
        assert agent.total_cost_usd > 0

    @pytest.mark.parametrize("reply", ["not json", RuntimeError("down")])
    async def test_an_unusable_model_answer_falls_back_to_the_parser(
        self, tmp_path: Path, reply: str | Exception
    ) -> None:
        agent, client = _agent(tmp_path, _Llm(reply))

        await agent._process({"text": "this week"})

        assert client.calls[0][0] == "list_events"

    async def test_an_incomplete_event_is_held_and_completed_by_the_next_message(
        self, tmp_path: Path
    ) -> None:
        agent, client = _agent(tmp_path)

        held = await agent._process({"text": "add an event called Gym"})
        done = await agent._process({"text": "6pm to 7pm"})

        assert held["missing"] == ["start", "end"]
        assert held["result"].startswith("Sure. What time")
        tool, args = client.calls[0]
        assert (tool, args["summary"]) == ("create_event", "Gym")
        assert done == {"result": "ok"}
        assert agent._pending_create == {}

    @pytest.mark.parametrize(
        ("answer", "day_offset"),
        [("tomorrow 6pm to 7pm", 1), ("today 6pm to 7pm", 0), ("6pm to 7pm this week", 0)],
    )
    async def test_an_answer_that_names_a_day_completes_it_too(
        self, tmp_path: Path, answer: str, day_offset: int
    ) -> None:
        # On its own "tomorrow 6pm to 7pm" reads as "show me tomorrow", and
        # that is what it was taken for: the event stayed held and tomorrow's
        # events were listed instead.
        agent, client = _agent(tmp_path)
        await agent._process({"text": "add an event called Gym"})

        done = await agent._process({"text": answer})

        ((tool, args),) = client.calls
        assert (tool, args["summary"]) == ("create_event", "Gym")
        day = (datetime.now(UTC) + timedelta(days=day_offset)).date().isoformat()
        assert args["startTime"].startswith(f"{day}T18:00:00")
        assert args["endTime"].startswith(f"{day}T19:00:00")
        assert done == {"result": "ok"}
        assert agent._pending_create == {}

    @pytest.mark.parametrize(
        ("request_text", "listed"),
        [("what's on today?", "today"), ("show this week", "week"), ("tomorrow", "tomorrow")],
    )
    async def test_a_new_request_is_not_taken_for_the_answer(
        self, tmp_path: Path, request_text: str, listed: str
    ) -> None:
        # Any text at all used to be merged into the held event, so asking
        # something else while one was held only got the question repeated.
        agent, client = _agent(tmp_path)
        await agent._process({"text": "add an event called Gym"})

        answer = await agent._process({"text": request_text})

        assert [tool for tool, _ in client.calls] == ["list_events"]
        assert "missing" not in answer
        assert agent._pending_create == {"action": "create_event", "summary": "Gym"}

    async def test_the_held_event_can_still_be_completed_after_another_request(
        self, tmp_path: Path
    ) -> None:
        agent, client = _agent(tmp_path)
        await agent._process({"text": "add an event called Gym"})
        await agent._process({"text": "what's on today?"})

        await agent._process({"text": "6pm to 7pm"})

        assert [tool for tool, _ in client.calls] == ["list_events", "create_event"]
        assert client.calls[-1][1]["summary"] == "Gym"

    async def test_a_bare_title_names_an_event_held_for_its_title(self, tmp_path: Path) -> None:
        agent, client = _agent(tmp_path)
        held = {
            "operation": "create_event",
            "start": "2026-11-20T18:00:00+00:00",
            "end": "2026-11-20T19:00:00+00:00",
        }
        assert (await agent._process(held))["result"] == "What should I call the event?"

        await agent._process({"text": "Gym"})

        assert client.calls == [
            (
                "create_event",
                {"summary": "Gym", "startTime": held["start"], "endTime": held["end"]},
            )
        ]
        assert agent._pending_create == {}

    async def test_a_models_create_event_is_completed_from_the_held_event(
        self, tmp_path: Path
    ) -> None:
        agent, client = _agent(tmp_path, llm=_Llm('{"action": "create_event", "summary": "Gym"}'))
        held = {
            "operation": "create_event",
            "start": "2026-11-20T18:00:00+00:00",
            "end": "2026-11-20T19:00:00+00:00",
        }
        await agent._process(held)

        answer = await agent._process({"text": "Gym"})

        assert "missing" not in answer
        assert client.calls == [
            (
                "create_event",
                {"summary": "Gym", "startTime": held["start"], "endTime": held["end"]},
            )
        ]

    async def test_the_models_placeholder_title_does_not_replace_a_held_one(
        self, tmp_path: Path
    ) -> None:
        # The model is told to call an untitled event "New event"; given the
        # times alone, that is what it answers, and the held title must win.
        agent, client = _agent(
            tmp_path,
            llm=_Llm(
                '{"action": "create_event", "summary": "Gym", "start": "", "end": ""}',
                '{"action": "create_event", "summary": "New event", "start": "s", "end": "e"}',
            ),
        )
        await agent._process({"text": "add an event called Gym"})

        await agent._process({"text": "tomorrow 6pm to 7pm"})

        assert client.calls == [
            ("create_event", {"summary": "Gym", "startTime": "s", "endTime": "e"})
        ]

    async def test_a_title_in_the_words_beats_the_models_placeholder(self, tmp_path: Path) -> None:
        agent, client = _agent(
            tmp_path,
            llm=_Llm(
                '{"action": "create_event", "summary": "New event", "start": "s", "end": "e"}'
            ),
        )

        await agent._process({"text": "add an event called Gym 6pm to 7pm"})

        assert client.calls[-1][1]["summary"] == "Gym"

    async def test_a_model_reading_the_title_as_a_listing_still_names_the_event(
        self, tmp_path: Path
    ) -> None:
        agent, client = _agent(tmp_path, llm=_Llm('{"action": "today"}'))
        await agent._process({"operation": "create_event", "start": "s", "end": "e"})

        await agent._process({"text": "Team standup"})

        assert client.calls == [
            ("create_event", {"summary": "Team standup", "startTime": "s", "endTime": "e"})
        ]

    @pytest.mark.parametrize(
        "request_text",
        [
            "what's on today?",
            "show my calendar",
            "delete event id abc123",
            "tomorrow's events please",
        ],
    )
    async def test_another_request_is_not_taken_for_the_title(
        self, tmp_path: Path, request_text: str
    ) -> None:
        agent, client = _agent(tmp_path)
        await agent._process({"operation": "create_event", "start": "s", "end": "e"})

        await agent._process({"text": request_text})

        assert "create_event" not in [tool for tool, _ in client.calls]
        held = agent._pending_create
        assert (held.get("start"), held.get("end"), held.get("summary")) == ("s", "e", None)

    @pytest.mark.parametrize(
        ("payload", "message"),
        [
            (
                {"operation": "create_event", "start": "a", "end": "b"},
                "What should I call the event?",
            ),
            ({"operation": "create_event"}, "Sure. What should I call it, and when"),
        ],
    )
    async def test_the_missing_part_is_asked_for(
        self, tmp_path: Path, payload: dict[str, Any], message: str
    ) -> None:
        agent, _ = _agent(tmp_path)

        assert (await agent._process(payload))["result"].startswith(message)

    async def test_a_structured_create_passes_its_extras(self, tmp_path: Path) -> None:
        agent, client = _agent(tmp_path)

        await agent._process(
            {
                "operation": "create_event",
                "summary": "Trip",
                "startTime": "s",
                "endTime": "e",
                "calendar_id": "work",
                "timezone": "UTC",
                "description": "d",
            }
        )

        assert client.calls == [
            (
                "create_event",
                {
                    "summary": "Trip",
                    "startTime": "s",
                    "endTime": "e",
                    "calendarId": "work",
                    "timeZone": "UTC",
                    "description": "d",
                },
            )
        ]

    async def test_a_followup_that_is_another_action_is_not_merged(self, tmp_path: Path) -> None:
        agent, client = _agent(tmp_path)
        await agent._process({"text": "add an event called Gym"})

        await agent._process({"operation": "week", "text": "at 5pm"})

        assert [tool for tool, _ in client.calls] == ["list_events"]
        assert agent._pending_create == {"action": "create_event", "summary": "Gym"}

    async def test_delete_needs_an_id(self, tmp_path: Path) -> None:
        agent, client = _agent(tmp_path)

        missing = await agent._process({"operation": "delete_event"})
        deleted = await agent._process({"operation": "delete_event", "eventId": "e1"})

        assert missing["missing"] == ["event_id"]
        assert deleted == {"result": "ok", "event_id": "e1"}
        assert client.calls == [("delete_event", {"eventId": "e1"})]

    async def test_status_help_unknown_and_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            cal_mod, "calendar_mcp_config_status", lambda: {"calendar_mcp_auth": False}
        )
        agent, _ = _agent(tmp_path, answer=RuntimeError("quota"))

        assert "not connected yet" in (await agent._process({"operation": "status"}))["result"]
        assert "Google Calendar" in (await agent._process({"text": "what can you do"}))["result"]
        assert await agent._process({"operation": "move"}) == {
            "result": "Unsupported calendar action: move"
        }
        assert await agent._process({"operation": "today"}) == {
            "result": "Google Calendar error: quota",
            "error": "quota",
        }


class TestEntryPoints:
    async def test_chat_and_tasks(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        agent, _ = _agent(tmp_path, answer="2 events")
        monkeypatch.setattr(agent, "_log_chat_turn", lambda *a, **k: None)
        sent: list[tuple[str, Any]] = []

        async def _send(target: str, msg_type: MessageType, payload: Any = None) -> bool:
            sent.append((target, payload))
            return True

        monkeypatch.setattr(agent, "send", _send)

        chunks = [chunk async for chunk in agent.chat_stream("today")]
        await agent.handle_message(
            Message(
                type=MessageType.TASK,
                sender_id="main",
                payload={"operation": "today", "_task_id": "t"},
            )
        )
        await agent.handle_message(Message(type=MessageType.TASK, sender_id="", payload=None))
        await agent.handle_message(Message(type=MessageType.RESULT, sender_id="main"))

        assert chunks == ["2 events", {}]
        assert sent == [("main", {"result": "2 events", "task": "today", "_task_id": "t"})]
