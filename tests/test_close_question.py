# SPDX-License-Identifier: Apache-2.0
"""An agent closes a question it asked, which no answer is wanted for any more.

A flow's run can end while its question to a person is open: the question would
then stay in the Inbox for good, and a pick reach only ``on_operator_answer``.
``close_question`` records it closed in the book, with a reason, tells every
dashboard, and ends whoever waits with ``QuestionClosedError``. The dashboard
shows a close only as the book recorded it, for any kind of question, so a
close is never taken for a pick or for words a person typed.
"""

import asyncio
import dataclasses
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from tests.test_ask_operator import Wired, wired_fixture  # noqa: F401 (the fixture)
from tests.test_question_ledger import _isolated, _publish, _question  # noqa: F401 (autouse)
from wactorz import errors
from wactorz.agents.dynamic import DynamicAgent
from wactorz.agents.dynamic.api import AgentAPI
from wactorz.client.questions import _question_from
from wactorz.core import outbound
from wactorz.core.actor import QuestionClosedError
from wactorz.core.outbound import CLOSED_INDEX, answer_topic
from wactorz.core.questions import MAX_REASON_CHARS, NO_REASON, closing_reason
from wactorz.web import events


async def _asking(wired: Wired, **kwargs: Any) -> tuple[asyncio.Task[str], str]:
    """An `ask_operator` call waiting for its answer, and its question's id."""
    kwargs.setdefault("options", ["yes", "no"])
    task = asyncio.create_task(wired.actor.ask_operator("Go on?", **kwargs))
    await wired.settle()
    return task, wired.chat_frames[-1]["id"]


def _closings(wired: Wired) -> list[dict[str, Any]]:
    return [p for t, p in wired.frames if t == answer_topic(wired.actor.actor_id)]


class TestClosing:
    async def test_the_waiter_is_told_it_was_closed_and_why(self, wired: Wired) -> None:
        asking, question_id = await _asking(wired)

        closed = await wired.actor.close_question(question_id, "the run ended")

        assert closed is True
        with pytest.raises(QuestionClosedError) as raised:
            await asking
        assert (raised.value.question_id, raised.value.reason) == (question_id, "the run ended")
        assert "the run ended" in str(raised.value)

    async def test_the_book_says_closed_and_every_dashboard_is_told_after_it(
        self, wired: Wired
    ) -> None:
        asking, question_id = await _asking(wired)

        await wired.actor.close_question(question_id, "the run ended")
        with pytest.raises(QuestionClosedError):
            await asking

        (kept,) = wired.book
        assert (kept.open, kept.answer, kept.answer_index) == (False, "the run ended", CLOSED_INDEX)
        (frame,) = _closings(wired)
        assert (frame["id"], frame["option"], frame["index"]) == (
            question_id,
            "the run ended",
            CLOSED_INDEX,
        )
        topics = [t for t, _ in wired.frames]
        book_at = max(i for i, t in enumerate(topics) if t.endswith("/questions"))
        assert book_at < topics.index(answer_topic(wired.actor.actor_id))

    async def test_a_pick_after_it_is_ignored_and_reaches_no_hook(
        self, wired: Wired, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        heard: list[str] = []

        async def _hook(_question: Any, option: str) -> None:
            heard.append(option)

        monkeypatch.setattr(wired.actor, "on_operator_answer", _hook)
        asking, question_id = await _asking(wired)
        await wired.actor.close_question(question_id, "stopped")
        with pytest.raises(QuestionClosedError):
            await asking

        await wired.answer("yes", id=question_id)

        assert heard == []
        (kept,) = wired.book
        assert kept.answer == "stopped"

    async def test_asking_for_it_later_raises_too(self, wired: Wired) -> None:
        asking, question_id = await _asking(wired, id="waldiez-run1-step2")
        await wired.actor.close_question(question_id, "dropped on restart")
        with pytest.raises(QuestionClosedError):
            await asking

        with pytest.raises(QuestionClosedError):
            await wired.actor.wait_for_answer(question_id)
        with pytest.raises(QuestionClosedError):
            await wired.actor.ask_operator("Go on?", options=["yes", "no"], id="waldiez-run1-step2")

    async def test_a_question_nobody_waits_for_is_closed_too(self, wired: Wired) -> None:
        asking, question_id = await _asking(wired)
        asking.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asking

        assert await wired.actor.close_question(question_id, "the run ended") is True
        assert wired.actor.open_questions() == []

    async def test_a_question_asked_for_words_closes_the_same_way(
        self, wired: Wired, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(type(wired.actor), "_takes_words", True, raising=False)
        asking, question_id = await _asking(wired, options=[], free_text=True)

        await wired.actor.close_question(question_id, "timed out")

        with pytest.raises(QuestionClosedError):
            await asking
        (kept,) = wired.book
        assert (kept.answer, kept.answer_index) == ("timed out", CLOSED_INDEX)


class TestWhatIsNotClosed:
    async def test_closing_twice_closes_once(self, wired: Wired) -> None:
        asking, question_id = await _asking(wired)
        assert await wired.actor.close_question(question_id, "first") is True
        with pytest.raises(QuestionClosedError):
            await asking

        assert await wired.actor.close_question(question_id, "second") is False
        (kept,) = wired.book
        assert kept.answer == "first"
        assert len(_closings(wired)) == 1

    async def test_an_answered_question_keeps_its_answer(self, wired: Wired) -> None:
        asking, question_id = await _asking(wired)
        await wired.answer("yes", id=question_id)
        assert await asking == "yes"

        assert await wired.actor.close_question(question_id, "the run ended") is False
        (kept,) = wired.book
        assert kept.answer == "yes"

    async def test_a_question_never_asked_here_is_left_alone(self, wired: Wired) -> None:
        assert await wired.actor.close_question("never-asked", "the run ended") is False
        assert wired.frames == []


class TestTheReason:
    @pytest.mark.parametrize("raw", ["", "   "])
    def test_none_given_says_closed(self, raw: str) -> None:
        assert closing_reason(raw) == NO_REASON

    def test_a_long_one_is_cut(self) -> None:
        assert len(closing_reason("x" * 1000)) == MAX_REASON_CHARS

    async def test_the_frame_carries_the_reason_as_kept(self, wired: Wired) -> None:
        asking, question_id = await _asking(wired)

        await wired.actor.close_question(question_id, "  " + "y" * 500)
        with pytest.raises(QuestionClosedError) as raised:
            await asking

        (kept,) = wired.book
        (frame,) = _closings(wired)
        assert kept.answer == frame["option"] == raised.value.reason == "y" * MAX_REASON_CHARS


class TestAChatChannel:
    async def test_the_chat_it_went_to_is_told_it_is_no_longer_needed(self, wired: Wired) -> None:
        asking, question_id = await _asking(wired, channel="telegram", user="42")

        await wired.actor.close_question(question_id, "the run ended")
        with pytest.raises(QuestionClosedError):
            await asking

        note = wired.chat_frames[-1]
        assert note["id"] != question_id
        assert (note["channel"], note["user"]) == ("telegram", "42")
        assert note["content"] == "No longer needed (the run ended): Go on?"
        assert not note.get("options")

    async def test_a_dashboard_question_sends_no_note(self, wired: Wired) -> None:
        asking, question_id = await _asking(wired)
        before = len(wired.chat_frames)

        await wired.actor.close_question(question_id, "the run ended")
        with pytest.raises(QuestionClosedError):
            await asking

        assert len(wired.chat_frames) == before

    async def test_a_note_that_cannot_be_sent_is_logged_and_the_close_stands(
        self,
        wired: Wired,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        asking, question_id = await _asking(wired, channel="telegram", user="42")

        async def _fails(*_args: Any, **_kwargs: Any) -> str:
            raise ConnectionError("telegram unreachable")

        monkeypatch.setattr(wired.actor, "notify_user", _fails)
        with caplog.at_level(logging.WARNING):
            closed = await wired.actor.close_question(question_id, "the run ended")
        with pytest.raises(QuestionClosedError):
            await asking

        assert closed is True
        assert "telegram unreachable" in caplog.text
        assert not wired.book[0].open


class TestTheError:
    def test_it_is_a_lookup_error_and_not_a_timeout(self) -> None:
        assert issubclass(QuestionClosedError, LookupError)
        assert not issubclass(QuestionClosedError, TimeoutError)

    def test_it_is_public(self) -> None:
        assert errors.QuestionClosedError is QuestionClosedError
        assert "QuestionClosedError" in errors.__all__


class TestAPermission:
    async def test_close_permission_is_close_question(self, wired: Wired) -> None:
        question_id = await wired.actor.ask_permission("Install it?", ["Install", "Refuse"])

        await wired.actor.close_permission(question_id, "No answer in time")

        (kept,) = wired.book
        assert (kept.answer, kept.answer_index) == ("No answer in time", CLOSED_INDEX)


class TestAProgram:
    async def test_a_generated_agent_closes_through_its_api(self, tmp_path: Path) -> None:
        actor = DynamicAgent(name="flow", code="", persistence_dir=str(tmp_path))
        called: list[tuple[str, str]] = []

        async def _close(question_id: str, reason: str) -> bool:
            called.append((question_id, reason))
            return True

        actor.close_question = _close  # type: ignore[method-assign]

        assert await AgentAPI(actor).close_question("q1", "the run ended") is True
        assert called == [("q1", "the run ended")]


# ── what the dashboard is shown ────────────────────────────────────────────


def _closing(reason: str, qid: str = "q1", index: int = CLOSED_INDEX) -> str:
    return json.dumps({"id": qid, "option": reason, "index": index, "channel": "flow"})


def _closed(reason: str, **over: Any) -> Any:
    return dataclasses.replace(
        _question("q1", asked_at=1.0),
        answer=reason,
        answer_index=CLOSED_INDEX,
        answered_at=2.0,
        **over,
    )


class TestTheDashboard:
    def test_a_close_the_book_recorded_reaches_the_browsers(self) -> None:
        _publish("a1", "flow", _closed("the run ended"))

        assert not events.refused_answer(outbound.answer_topic("a1"), _closing("the run ended"))

    def test_a_close_of_an_open_question_is_refused(self) -> None:
        _publish("a1", "flow", _question("q1", asked_at=1.0))

        assert events.refused_answer(outbound.answer_topic("a1"), _closing("the run ended"))

    def test_a_close_with_another_reason_is_refused(self) -> None:
        _publish("a1", "flow", _closed("the run ended"))

        assert events.refused_answer(outbound.answer_topic("a1"), _closing("Allowed"))

    def test_a_pick_of_a_closed_question_is_refused(self) -> None:
        _publish("a1", "flow", _closed("the run ended"))

        assert events.refused_answer(outbound.answer_topic("a1"), _closing("yes", index=0))

    def test_a_closed_question_asked_for_words_is_not_taken_for_its_words(self) -> None:
        # Its reason sits where words would: a frame offering the reason as typed
        # words is not that close, and is shown to nobody.
        _publish("a1", "flow", _closed("the run ended", options=(), free_text=True, max_chars=4000))

        assert events.refused_answer(
            outbound.answer_topic("a1"), _closing("the run ended", index=0)
        )
        assert not events.refused_answer(outbound.answer_topic("a1"), _closing("the run ended"))


def test_the_client_marks_a_closed_question() -> None:
    closed = _question_from({"id": "q1", "answer": "the run ended", "answer_index": CLOSED_INDEX})
    picked = _question_from({"id": "q2", "answer": "yes", "answer_index": 0})

    assert (closed.closed, closed.answer) == (True, "the run ended")
    assert picked.closed is False
