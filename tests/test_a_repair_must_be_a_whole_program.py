# SPDX-License-Identifier: Apache-2.0
"""A repair replaces an agent's program only with a whole one.

An answer with nothing in it compiles, and so does one that gives only the
function it changed. Put in place, either leaves an agent that reads as running,
does less than it did or nothing, and is saved that way for every later start.
"""

import asyncio
from pathlib import Path
from typing import Any

import pytest

from wactorz.agents.dynamic.agent import DynamicAgent
from wactorz.agents.dynamic.safety import entry_points_a_repair_drops
from wactorz.core.actor import ActorState
from wactorz.node.agent import NodeAgent
from wactorz.node.llm import REPAIR_TIMEOUT_S, BridgeProvider, NoAnswerFromMainError
from wactorz.node.runner import NodeRunner

CRASHING_PROCESS = """
async def process(agent):
    raise RuntimeError("no reading")

async def handle_task(agent, payload):
    return {"result": "here"}
"""

CRASHING_SETUP = """
async def setup(agent):
    raise RuntimeError("no camera")

async def process(agent):
    pass
"""

BROKEN_SYNTAX = """
async def setup(agent)
    pass

async def process(agent):
    pass
"""

NO_PROGRAM = ["", "  \n", "```python\n```", "```\n\n```"]


class ScriptedLLM:
    """Gives every repair request the same answer."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.prompts: list[str] = []

    async def complete(self, messages: Any, system: str = "", max_tokens: int = 0) -> Any:
        self.prompts.append(messages[-1]["content"])
        return self.answer, {"input_tokens": 1, "output_tokens": 1, "cost_usd": 0.0}


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """The loop sleeps for seconds between errors; the tests should not."""
    real_sleep = asyncio.sleep

    async def instant(_seconds: float) -> None:
        await real_sleep(0)

    monkeypatch.setattr("wactorz.agents.dynamic.agent.asyncio.sleep", instant)


def make_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, code: str, llm: Any
) -> tuple[DynamicAgent, list[str]]:
    agent = DynamicAgent(
        name="patient", code=code, poll_interval=0, llm_provider=llm, persistence_dir=str(tmp_path)
    )
    agent.state = ActorState.RUNNING
    said: list[str] = []

    async def publish(_topic: str, payload: Any, *_args: Any, **_kwargs: Any) -> None:
        if isinstance(payload, dict) and payload.get("type") == "log":
            said.append(payload["message"])

    monkeypatch.setattr(agent, "_mqtt_publish", publish)
    return agent, said


async def until_failed(agent: DynamicAgent) -> None:
    async with asyncio.timeout(10):
        while agent.state is not ActorState.FAILED:
            await asyncio.sleep(0)
    for task in agent._program_tasks:
        task.cancel()
    await asyncio.gather(*agent._program_tasks, return_exceptions=True)


@pytest.mark.parametrize("answer", NO_PROGRAM)
@pytest.mark.parametrize("code", [CRASHING_PROCESS, CRASHING_SETUP, BROKEN_SYNTAX])
async def test_an_answer_with_no_program_leaves_the_one_there_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str, answer: str
) -> None:
    llm = ScriptedLLM(answer)
    agent, said = make_agent(monkeypatch, tmp_path, code, llm)

    await agent.on_start()
    await until_failed(agent)

    assert llm.prompts
    assert agent._code == code
    assert any("held no program" in line for line in said)


@pytest.mark.parametrize(
    ("code", "answer", "lost"),
    [
        (CRASHING_PROCESS, "async def process(agent):\n    pass\n", "handle_task()"),
        (CRASHING_SETUP, "async def setup(agent):\n    pass\n", "process()"),
        (BROKEN_SYNTAX, "async def setup(agent):\n    pass\n", "process()"),
        (CRASHING_PROCESS, "# The reading was missing.\n", "process(), handle_task()"),
    ],
)
async def test_a_repair_that_loses_a_function_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str, answer: str, lost: str
) -> None:
    agent, said = make_agent(monkeypatch, tmp_path, code, ScriptedLLM(answer))

    await agent.on_start()
    await until_failed(agent)

    assert agent._code == code
    assert any(f"leaves out {lost}" in line for line in said)


async def test_the_next_repair_is_told_what_the_last_one_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    llm = ScriptedLLM("async def process(agent):\n    pass\n")
    agent, _said = make_agent(monkeypatch, tmp_path, CRASHING_PROCESS, llm)

    await agent.on_start()
    await until_failed(agent)

    assert "leaves out handle_task()" in llm.prompts[1]


class TestWhatCountsAsLost:
    def test_a_helper_may_go(self) -> None:
        assert not entry_points_a_repair_drops(
            "def helper(): pass\nasync def setup(agent): helper()", "async def setup(agent): pass"
        )

    def test_a_function_defined_another_way_is_still_there(self) -> None:
        current = "async def setup(agent): pass\nasync def process(agent): pass"
        repaired = (
            "try:\n    import cv2\nexcept ImportError:\n    async def setup(agent): pass\n"
            "else:\n    async def setup(agent): pass\n"
            "async def _tick(agent): pass\nprocess = _tick\n"
        )
        assert not entry_points_a_repair_drops(current, repaired)

    def test_a_function_inside_another_is_not_the_programs(self) -> None:
        nested = "def make():\n    async def process(agent): pass\n"
        assert entry_points_a_repair_drops("async def process(agent): pass", nested) == ["process"]
        assert not entry_points_a_repair_drops(nested, "async def setup(agent): pass")

    @pytest.mark.parametrize(
        "value", ["process = Process()", "process = None", "for process in []:\n    pass"]
    )
    def test_a_value_of_that_name_may_be_renamed(self, value: str) -> None:
        # The host calls it each tick and fails, and the repair is another name.
        task = "async def handle_task(agent, payload): pass\n"
        assert not entry_points_a_repair_drops(f"{value}\n{task}", f"proc = None\n{task}")

    @pytest.mark.parametrize(
        "repaired",
        [
            "process = None",
            "if __name__ == '__main__':\n    async def process(agent): pass",
        ],
    )
    def test_a_name_that_will_not_be_a_function_is_lost(self, repaired: str) -> None:
        assert entry_points_a_repair_drops("async def process(agent): pass", repaired) == [
            "process"
        ]

    @pytest.mark.parametrize("repaired", ["process = partial(tick, 1)", "from program import *"])
    def test_a_name_that_may_be_a_function_is_not(self, repaired: str) -> None:
        assert not entry_points_a_repair_drops("async def process(agent): pass", repaired)

    def test_a_program_that_does_not_parse_is_read_by_its_lines(self) -> None:
        broken = "    async def setup(agent)\n        pass\n    def cleanup(agent): pass\n"
        assert entry_points_a_repair_drops(broken, "x = 1") == ["setup", "cleanup"]

    def test_an_answer_that_does_not_parse_is_left_to_the_compiler(self) -> None:
        assert not entry_points_a_repair_drops("async def process(agent): pass", "def (")


class TestOnANode:
    """A node has no model of its own; main's silence is not an answer."""

    def _agent(self, tmp_path: Path, code: str) -> NodeAgent:
        runner = NodeRunner("localhost", 1883, "rpi", state_dir=str(tmp_path))
        return NodeAgent({"name": "patient", "code": code}, runner)

    async def test_main_saying_nothing_is_an_error_asked_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        agent = self._agent(tmp_path, CRASHING_PROCESS)
        asked: list[float] = []

        async def silent(_topic: str, _payload: Any, timeout: float) -> Any:
            asked.append(timeout)

        monkeypatch.setattr(agent, "ask_main", silent)

        with pytest.raises(NoAnswerFromMainError, match="did not answer"):
            await BridgeProvider(agent).complete([{"role": "user", "content": "tide?"}])
        assert len(asked) == 1

    @pytest.mark.parametrize("crash", [ConnectionError, TimeoutError, OSError, RuntimeError])
    async def test_what_the_agent_crashed_with_does_not_have_main_asked_again(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, crash: type[Exception]
    ) -> None:
        # A repair is asked for while the crash is being handled, which makes the
        # crash the context of whatever fails next.
        agent = self._agent(tmp_path, CRASHING_PROCESS)
        asked: list[float] = []

        async def silent(_topic: str, _payload: Any, timeout: float) -> Any:
            asked.append(timeout)

        monkeypatch.setattr(agent, "ask_main", silent)

        try:
            raise crash
        except crash:
            with pytest.raises(NoAnswerFromMainError):
                await BridgeProvider(agent).complete([{"role": "user", "content": "tide?"}])
        assert len(asked) == 1

    async def test_a_short_limit_on_an_attempt_does_not_either(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        agent = self._agent(tmp_path, CRASHING_PROCESS)
        asked: list[float] = []

        async def silent(_topic: str, _payload: Any, timeout: float) -> Any:
            asked.append(timeout)

        monkeypatch.setattr(agent, "ask_main", silent)
        monkeypatch.setattr("wactorz.node.llm.attempt_timeout", lambda: 100.0)

        assert await agent._fix_runtime_with_llm(CRASHING_PROCESS, "no reading", "") is None
        assert len(asked) == 1
        assert asked[0] < 100.0

    async def test_an_agents_own_wait_still_ends_in_an_empty_text(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        agent = self._agent(tmp_path, CRASHING_PROCESS)

        async def silent(_topic: str, _payload: Any, timeout: float) -> Any:
            return None

        monkeypatch.setattr(agent, "ask_main", silent)

        assert await agent._api.chat("tide?", timeout=600) == ""

    async def test_a_repair_waits_longer_and_keeps_the_program(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        agent = self._agent(tmp_path, CRASHING_PROCESS)
        asked: list[float] = []

        async def silent(_topic: str, _payload: Any, timeout: float) -> Any:
            asked.append(timeout)

        monkeypatch.setattr(agent, "ask_main", silent)

        assert await agent._fix_runtime_with_llm(CRASHING_PROCESS, "no reading", "") is None
        assert await agent._fix_syntax_with_llm(BROKEN_SYNTAX, "expected ':'") is None
        assert asked == [REPAIR_TIMEOUT_S] * 2
