# SPDX-License-Identifier: Apache-2.0
"""What an agent holds is set aside across a swap of its program, and given back.

The new program's setup() is written to start an agent from nothing. Run after
a repair or a deploy, it would put a running agent back at the beginning, so
the plain values the agent held are copied before it runs and put back once it
has returned. Machinery is the new program's to build and is never given back.
"""

from typing import Any

import pytest

from wactorz.agents.dynamic.carryover import Held, give_back, hold, is_plain


class _Client:
    pass


class TestWhatIsPlain:
    @pytest.mark.parametrize(
        "value",
        [
            0,
            1.5,
            "text",
            b"bytes",
            None,
            True,
            [1, [2, {"a": (3, 4)}]],
            {"k": {"n": [1.0]}},
            {1, 2},
        ],
    )
    def test_data_all_the_way_down_is(self, value: Any) -> None:
        assert is_plain(value)

    @pytest.mark.parametrize(
        "value", [_Client(), [1, _Client()], {"client": _Client()}, {"a": [{"b": object()}]}, len]
    )
    def test_anything_holding_machinery_is_not(self, value: Any) -> None:
        assert not is_plain(value)

    def test_a_value_that_holds_itself_is_not(self) -> None:
        loop: list[Any] = []
        loop.append(loop)

        assert not is_plain(loop)


class TestHoldingAndGivingBack:
    def test_what_setup_started_over_is_as_it_was(self) -> None:
        state = {"count": 12, "readings": [1, 2, 3], "latest": 21.5}
        ns = {"ticks": 12, "seen": [1, 2]}
        held = hold(state, ns, ["ticks", "seen"])

        # setup() starts over: by assignment, through a global, and in place.
        state["count"] = 0
        state["readings"].clear()
        state["latest"] = None
        ns["ticks"] = 0
        ns["seen"].clear()
        restored = give_back(held, state, ns, "demo")

        assert state == {"count": 12, "readings": [1, 2, 3], "latest": 21.5}
        assert ns == {"ticks": 12, "seen": [1, 2]}
        assert set(restored) == {
            "agent.state['count']",
            "agent.state['readings']",
            "agent.state['latest']",
            "ticks",
            "seen",
        }

    def test_what_setup_adds_is_kept_and_what_it_left_alone_is_not_touched(self) -> None:
        readings = [1, 2]
        state: dict[str, Any] = {"readings": readings}
        held = hold(state, {}, [])

        state["started"] = True

        assert give_back(held, state, {}, "demo") == []
        assert state["started"] is True
        assert state["readings"] is readings

    def test_a_key_setup_removed_is_given_back(self) -> None:
        state = {"count": 12}
        held = hold(state, {}, [])

        state.clear()
        give_back(held, state, {}, "demo")

        assert state == {"count": 12}

    def test_machinery_is_neither_held_nor_overwritten(self) -> None:
        old, new = _Client(), _Client()
        state: dict[str, Any] = {"client": old, "pool": [old], "mode": "idle"}
        held = hold(state, {}, [])
        assert set(held.state) == {"mode"}

        # setup() builds a client where the agent held a plain value.
        state["client"] = new
        state["mode"] = new
        give_back(held, state, {}, "demo")

        assert state["client"] is new
        assert state["mode"] is new

    def test_a_module_name_the_new_program_dropped_is_not_brought_back(self) -> None:
        held = Held(module={"ticks": 12, "gone": 3})
        ns: dict[str, Any] = {"ticks": 0}

        give_back(held, {}, ns, "demo")

        assert ns == {"ticks": 12}

    def test_only_the_names_carried_are_held(self) -> None:
        held = hold(
            {}, {"ticks": 12, "injected": 5, "client": _Client()}, ["ticks", "client", "absent"]
        )

        assert held.module == {"ticks": 12}
