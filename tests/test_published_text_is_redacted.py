# SPDX-License-Identifier: Apache-2.0
"""What an agent says about itself is redacted before it goes on the broker.

A log line is redacted where it is written, and the same words also go out on the
agent's topics: its logs, its errors with their traceback, its alerts, and the
questions it asks. Anything that may read the broker reads those, and a question
book is retained there. What an agent publishes as data is its own, and is sent
as it is.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from tests.test_node_runner import RecordingRunner
from wactorz.agents.dynamic import DynamicAgent
from wactorz.agents.function_agent import FunctionAgent, _summary, agent, spec_of
from wactorz.core.questions import QUESTIONS_KEY, Question, QuestionIdError, book_of
from wactorz.core.topics import agent_topic
from wactorz.monitoring.log_redaction import redacted_head, redacted_tail

SECRET = "hunter2-broker"
SAID = f"could not connect with password={SECRET} to the broker"
HIDDEN = "could not connect with password=[redacted] to the broker"


class Broker:
    """Stands in for the publisher: what reached it, decoded, by the topic's last level."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def publish(self, topic: str, payload: Any, **_: Any) -> None:
        self.sent.append((topic, payload if isinstance(payload, str) else repr(payload)))

    def last(self, leaf: str) -> dict[str, Any]:
        return json.loads(next(p for t, p in reversed(self.sent) if t.endswith(f"/{leaf}")))


@agent(name="talker")
def talker(payload: Any) -> Any:
    raise ConnectionError(SAID)


@pytest.fixture(name="broker")
def broker_fixture() -> Broker:
    return Broker()


@pytest.fixture(name="actor")
def actor_fixture(broker: Broker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FunctionAgent:
    spec = spec_of(talker)
    assert spec is not None
    actor = spec.build(persistence_dir=str(tmp_path))
    actor._mqtt_client = broker
    monkeypatch.setattr(actor, "subscribe", lambda *_a, **_k: None)
    return actor


class TestLogsErrorsAndAlerts:
    async def test_a_failure_said_on_the_feed(self, actor: FunctionAgent, broker: Broker) -> None:
        with pytest.raises(ConnectionError):
            await actor._on_message({}, "door/in")

        assert broker.last("logs")["message"] == f"talker() failed on door/in: {HIDDEN}"

    @pytest.mark.parametrize("leaf", ["logs", "errors", "alert"])
    async def test_every_text_in_the_frame(
        self, actor: FunctionAgent, broker: Broker, leaf: str
    ) -> None:
        frame = {"message": SAID, "error": SAID, "timestamp": 1.5, "fatal": False}

        await actor._mqtt_publish(agent_topic(actor.actor_id, leaf), frame)

        sent = broker.last(leaf)
        assert (sent["message"], sent["error"]) == (HIDDEN, HIDDEN)
        assert (sent["timestamp"], sent["fatal"]) == (1.5, False)
        # The caller's own copy is not rewritten under it.
        assert frame["message"] == SAID

    async def test_an_error_event_with_its_traceback(self, broker: Broker, tmp_path: Path) -> None:
        actor = DynamicAgent(name="dyn", code="", persistence_dir=str(tmp_path))
        actor._mqtt_client = broker
        # Long enough that the cut to the last of it takes the key's first line away.
        key = f"-----BEGIN {'EC '}PRIVATE KEY-----\n" + "keybody\n" * 400

        await actor._publish_error("process", ConnectionError(SAID), traceback_str=key)

        assert broker.last("errors")["error"] == HIDDEN
        assert "keybody" not in broker.last("errors")["traceback"]
        assert broker.last("alert")["message"] == f"[process] {HIDDEN}"

    async def test_what_an_agent_publishes_as_data_is_sent_as_it_is(
        self, actor: FunctionAgent, broker: Broker
    ) -> None:
        for topic in (
            "factory/logs",
            agent_topic(actor.actor_id, "result"),
            agent_topic(actor.actor_id, "data", "alert"),
        ):
            await actor.publish(topic, {"message": SAID})

            assert json.loads(broker.sent[-1][1])["message"] == SAID

    async def test_a_result_cut_to_a_line_for_the_feed(self) -> None:
        # The cut falls inside the password, before the `@` it is known by.
        url = f"mqtt://agent:{SECRET}@broker"

        line = _summary("x " * 68 + url)

        assert "hunter2" not in line

    async def test_what_a_node_says_for_itself(self, tmp_path: Path) -> None:
        runner = RecordingRunner(tmp_path)

        await runner._log_to_dashboard("error", SAID)

        ((_, frame, _),) = runner.published
        assert frame["message"] == HIDDEN


class TestQuestions:
    async def test_in_the_chat_message_and_the_retained_book(
        self, actor: FunctionAgent, broker: Broker
    ) -> None:
        with pytest.raises(TimeoutError):
            await actor.ask_operator(SAID, options=["Retry", "Stop"], timeout=0)

        assert broker.last("chat")["content"] == HIDDEN
        assert broker.last("questions")["questions"][0]["text"] == HIDDEN

    async def test_shown_again_on_the_dashboard(self, actor: FunctionAgent, broker: Broker) -> None:
        with pytest.raises(TimeoutError):
            await actor.ask_operator(
                SAID, options=["Retry", "Stop"], channel="telegram", user="1", timeout=0
            )

        assert broker.last("chat")["content"].endswith(HIDDEN)
        assert all(SECRET not in payload for _, payload in broker.sent)

    async def test_a_permission(self, actor: FunctionAgent, broker: Broker) -> None:
        await actor.ask_permission(SAID, ["Allow", "Refuse"])

        assert broker.last("chat")["content"] == HIDDEN
        assert broker.last("questions")["questions"][0]["text"] == HIDDEN

    async def test_one_kept_by_a_release_that_did_not_redact(
        self, actor: FunctionAgent, broker: Broker
    ) -> None:
        options = ("Retry", "Stop")
        old = [
            Question(id="open", text=SAID, options=options, channel="dashboard", sent=False),
            Question(id="done", text=SAID, options=options, channel="dashboard", answer="Stop"),
        ]
        actor.persist(QUESTIONS_KEY, book_of(old))

        await actor.start()
        try:
            # The same question still, by the words it was asked with.
            with pytest.raises(TimeoutError):
                await actor.ask_operator(SAID, options=options, id="open", timeout=0)
            with pytest.raises(QuestionIdError):
                await actor.ask_operator("Another?", options=options, id="open", timeout=0)
        finally:
            await actor.stop()

        assert [q["text"] for q in broker.last("questions")["questions"]] == [HIDDEN, HIDDEN]
        assert broker.last("chat")["content"] == HIDDEN
        assert all(SECRET not in payload for _, payload in broker.sent)


class TestCuttingToLength:
    """A cut must not take away what a secret is known by, and leave the rest."""

    URL = f"https://bob:{SECRET}@pypi.example/simple"

    def test_every_cut_from_either_end(self) -> None:
        text = f"before {self.URL} after"

        for chars in range(1, len(text) + 1):
            assert "unter2" not in redacted_head(text, chars)
            assert "roker" not in redacted_tail(text, chars)

    def test_the_length_asked_for(self) -> None:
        assert redacted_head("abcdef", 4) == "abcd"
        assert redacted_tail("abcdef", 4) == "cdef"
        assert redacted_head("abc", 10) == redacted_tail("abc", 10) == "abc"
