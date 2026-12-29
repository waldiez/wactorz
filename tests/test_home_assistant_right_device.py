# SPDX-License-Identifier: Apache-2.0
"""A Home Assistant request acts on what it names, and only as far as its sender may go."""

import json
import re
from typing import Any

import pytest

from wactorz.agents import home_assistant_agent as ha_module
from wactorz.agents import one_off_actuator_agent as actuator_module
from wactorz.agents.home_assistant_agent import HomeAssistantAgent, asks_only_to_disable
from wactorz.agents.main.delegation import DelegationManager
from wactorz.agents.one_off_actuator_agent import OneOffActuatorAgent
from wactorz.core.actor import Message, MessageType
from wactorz.core.integrations.home_assistant import ha_helper


def _entity(entity_id: str, name: str, area: str, *, color: bool = False) -> dict[str, Any]:
    modes = ["rgb"] if color else ["brightness"]
    return {
        "entity_id": entity_id,
        "area": area,
        "attributes": {"friendly_name": name, "supported_color_modes": modes},
    }


#: As discovery returns it: devices, each with its entities, which carry the room.
HOME = [
    {
        "name": "House",
        "entities": [
            _entity("light.kitchen_ceiling", "Kitchen Ceiling", "Kitchen"),
            _entity("light.kitchen_counter", "Kitchen Counter", "Kitchen"),
            _entity("light.bedroom_lamp", "Bedroom Lamp", "Bedroom", color=True),
            _entity("light.living_room_lamp", "Reading Lamp", "Living Room"),
            _entity("light.living_room_shelf", "Shelf", "Living Room", color=True),
            _entity("cover.living_room_blinds", "Blinds", "Living Room"),
            _entity("media_player.living_room_tv", "TV", "Living Room"),
            _entity("climate.bedroom", "Bedroom Heating", "Bedroom"),
            _entity("lock.front_door", "Front Door", "Hall"),
        ],
    }
]


def _actuator(request: str, history: list[dict[str, Any]] | None = None) -> OneOffActuatorAgent:
    return OneOffActuatorAgent(
        request=request,
        conversation_context=history,
        llm_provider=None,
        task_id="t",
        reply_to_id="main",
    )


def _shortcut(request: str, home: list[dict[str, Any]] | None = None) -> Any:
    actions = _actuator(request)._resolve_simple_light_actions(home or HOME)
    if actions is None:
        return None
    return {(a.service, a.entity_id) for a in actions}


class TestTheLightShortcut:
    """Answers a light command without the model, or leaves it to the model."""

    @pytest.mark.parametrize(
        ("request_text", "service", "lights"),
        [
            ("turn off the kitchen lights", "turn_off", {"kitchen_ceiling", "kitchen_counter"}),
            ("please turn on the bedroom light", "turn_on", {"bedroom_lamp"}),
            ("turn the bedroom light off", "turn_off", {"bedroom_lamp"}),
            ("dim the bedroom lamp", "turn_on", {"bedroom_lamp"}),
            ("make the bedroom light blue", "turn_on", {"bedroom_lamp"}),
        ],
    )
    def test_acts_on_the_room_or_light_named(
        self, request_text: str, service: str, lights: set[str]
    ) -> None:
        assert _shortcut(request_text) == {(service, f"light.{light}") for light in lights}

    def test_a_plural_with_no_room_is_all_of_them(self) -> None:
        assert len(_shortcut("turn off all the lights") or ()) == 5

    @pytest.mark.parametrize(
        "request_text",
        [
            "lower the living room blinds",
            "turn up the heating in the bedroom",
            "reduce the living room TV volume",
            "raise the bedroom heating to 22",
            "turn off the kitchen light and lock the front door",
            "turn off the kitchen and bedroom lights",
            "turn off all the lights except the bedroom",
            "turn on the bedroom light and turn off the kitchen light",
            "set the bedroom light to 50",
            "don't turn off the bedroom light",
            "is the bedroom light on",
            "turn off the bedroom light in 10 minutes",
            "turn off the garage light",
            "turn on the light and dim the bedroom light",
            "make the light red and the bedroom light blue",
            "turn off the bedroom light switch",
            "turn off the switch and the bedroom light",
        ],
    )
    def test_anything_more_or_else_is_left_to_the_model(self, request_text: str) -> None:
        assert _shortcut(request_text) is None

    def test_two_lights_in_one_room_go_to_the_main_one(self) -> None:
        assert _shortcut("turn off the kitchen light") == {("turn_off", "light.kitchen_ceiling")}

    def test_two_alike_in_one_room_are_not_guessed_between(self) -> None:
        assert _shortcut("turn off the living room light") is None
        assert _shortcut("dim the living room lamp") == {("turn_on", "light.living_room_lamp")}

    def test_a_light_named_for_a_color_is_not_painted_it(self) -> None:
        home = [{"entities": [_entity("light.red", "Red Lamp", "Den", color=True)]}]
        assert _shortcut("turn on the red light", home) is None
        assert _shortcut("turn the red light off", home) is None

    def test_a_color_for_a_light_without_one_moves_to_no_other_light(self) -> None:
        agent = _actuator("make the kitchen ceiling light blue")
        assert agent._resolve_simple_light_actions(HOME) is None
        assert agent._find_color_light(HOME) is None


class _Resolver:
    """The model the shortcut leaves a request to, answering with the actions it was given."""

    def __init__(self, actions: list[dict[str, Any]]) -> None:
        self.actions = actions

    async def complete(self, **_kw: Any) -> tuple[str, dict[str, Any]]:
        return json.dumps(self.actions), {}


def _on(light: str, **data: Any) -> dict[str, Any]:
    return {
        "domain": "light",
        "service": "turn_on",
        "entity_id": f"light.{light}",
        "service_data": data,
    }


RED, BLUE, WHITE = [255, 0, 0], [0, 0, 255], [255, 255, 255]

#: One light called by a colour, beside one that is not.
DEN = [
    {
        "name": "Den",
        "entities": [
            _entity("light.red", "Red Lamp", "Den", color=True),
            _entity("light.desk", "Desk", "Den", color=True),
        ],
    }
]


async def _resolved(
    request: str, home: list[dict[str, Any]], answer: list[dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], OneOffActuatorAgent]:
    """What is sent to each light after the shortcut, the model, the repair and the guard."""
    agent = _actuator(request)
    agent.llm = _Resolver(answer)  # pyright: ignore[reportAttributeAccessIssue]
    actions = await agent._resolve_actions(home)
    assert len({a.entity_id for a in actions}) == len(actions)
    return {f"{a.entity_id} {a.service}": a.service_data or {} for a in actions}, agent


class TestAColorFromRequestToHomeAssistant:
    """The whole way, since what the shortcut leaves alone the later steps can still change."""

    @pytest.mark.parametrize("data", [{}, {"rgb_color": RED}])
    async def test_a_light_called_red_is_switched_on_and_not_painted(
        self, data: dict[str, Any]
    ) -> None:
        sent, _ = await _resolved("turn on the red light", DEN, [_on("red", **data)])
        assert sent == {"light.red turn_on": {}}

    async def test_a_light_called_red_is_switched_off_and_stays_off(self) -> None:
        off = {**_on("red"), "service": "turn_off"}
        sent, _ = await _resolved("turn the red light off", DEN, [off])
        assert sent == {"light.red turn_off": {}}

    @pytest.mark.parametrize(
        ("request_text", "rgb"),
        [("make the red lamp blue", BLUE), ("turn the lamp red", RED)],
    )
    async def test_a_light_called_red_can_be_given_a_color(
        self, request_text: str, rgb: list[int]
    ) -> None:
        sent, _ = await _resolved(request_text, DEN, [_on("red")])
        assert sent == {"light.red turn_on": {"rgb_color": rgb}}

    @pytest.mark.parametrize("data", [{}, {"rgb_color": BLUE}])
    async def test_a_light_without_colors_is_sent_none(self, data: dict[str, Any]) -> None:
        sent, agent = await _resolved(
            "make the kitchen ceiling light blue", HOME, [_on("kitchen_ceiling", **data)]
        )
        assert sent == {}
        assert agent._cannot_color == ["light.kitchen_ceiling"]

    async def test_white_only_switches_on_a_light_without_colors(self) -> None:
        sent, _ = await _resolved(
            "make the kitchen ceiling light white",
            HOME,
            [_on("kitchen_ceiling", rgb_color=WHITE)],
        )
        assert sent == {"light.kitchen_ceiling turn_on": {}}

    async def test_normal_light_is_full_brightness_where_there_are_no_colors(self) -> None:
        sent, _ = await _resolved("make the kitchen light normal", HOME, [])
        assert sent == {"light.kitchen_ceiling turn_on": {"brightness_pct": 100}}

    @pytest.mark.parametrize(
        "request_text", ["make all the lights blue", "make all the lights blue for the party"]
    )
    async def test_all_the_lights_means_those_that_do_colors(self, request_text: str) -> None:
        """Whether the shortcut answers, or leaves it to the model for a word it does not know."""
        every = [e["entity_id"].split(".")[1] for e in HOME[0]["entities"][:5]]
        sent, agent = await _resolved(request_text, HOME, [_on(e) for e in every])
        assert sent == {
            "light.bedroom_lamp turn_on": {"rgb_color": BLUE},
            "light.living_room_shelf turn_on": {"rgb_color": BLUE},
        }
        assert len(agent._cannot_color) == 3

    @pytest.mark.parametrize("model_says_the_color", [True, False])
    @pytest.mark.parametrize(
        ("request_text", "expected"),
        [
            (
                "turn on the kitchen ceiling light and make the bedroom lamp blue",
                {"kitchen_ceiling": None, "bedroom_lamp": BLUE},
            ),
            (
                "make the bedroom lamp blue, then turn on the kitchen ceiling light",
                {"kitchen_ceiling": None, "bedroom_lamp": BLUE},
            ),
            (
                "turn the kitchen ceiling on and the bedroom lamp blue",
                {"kitchen_ceiling": None, "bedroom_lamp": BLUE},
            ),
            (
                "turn on the light and make the bedroom lamp blue",
                {"kitchen_ceiling": None, "bedroom_lamp": BLUE},
            ),
            (
                "turn on the living room shelf light and make the bedroom lamp blue",
                {"living_room_shelf": None, "bedroom_lamp": BLUE},
            ),
            (
                "make the shelf red and the bedroom lamp blue",
                {"living_room_shelf": RED, "bedroom_lamp": BLUE},
            ),
            (
                "make the shelf and the bedroom lamp blue",
                {"living_room_shelf": BLUE, "bedroom_lamp": BLUE},
            ),
            ("turn on the bedroom lamp and make it blue", {"bedroom_lamp": BLUE}),
        ],
    )
    async def test_each_light_is_given_what_its_own_command_asks(
        self, request_text: str, expected: dict[str, Any], model_says_the_color: bool
    ) -> None:
        colors = {
            light: {"rgb_color": rgb} if rgb is not None else {} for light, rgb in expected.items()
        }
        answer = [
            _on(light, **(data if model_says_the_color else {})) for light, data in colors.items()
        ]

        sent, agent = await _resolved(request_text, HOME, answer)

        assert sent == {f"light.{light} turn_on": data for light, data in colors.items()}
        assert agent._cannot_color == []

    @pytest.mark.parametrize(
        ("request_text", "kept"),
        [
            ("turn on the light and make the bedroom lamp blue", {"kitchen_ceiling"}),
            (
                "turn on all the lights and make the bedroom lamp blue",
                {"kitchen_ceiling", "living_room_shelf"},
            ),
            ("make the bedroom lamp blue", set()),
        ],
    )
    async def test_only_as_many_unnamed_lights_as_were_asked_for(
        self, request_text: str, kept: set[str]
    ) -> None:
        """The model adds two more lights; what the request says of them decides."""
        sent, _ = await _resolved(
            request_text,
            HOME,
            [_on("kitchen_ceiling"), _on("living_room_shelf"), _on("bedroom_lamp", rgb_color=BLUE)],
        )
        assert set(sent) == {f"light.{light} turn_on" for light in kept | {"bedroom_lamp"}}

    async def test_a_light_without_colors_is_left_out_of_a_list_that_asks_for_one(self) -> None:
        sent, agent = await _resolved(
            "make the bedroom lamp and the kitchen ceiling blue",
            HOME,
            [_on("bedroom_lamp"), _on("kitchen_ceiling")],
        )
        assert sent == {"light.bedroom_lamp turn_on": {"rgb_color": BLUE}}
        assert agent._cannot_color == ["light.kitchen_ceiling"]

    async def test_the_reply_says_which_light_cannot(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def discover(*_args: Any, **_kw: Any) -> list[dict[str, Any]]:
            return HOME

        config = type("Config", (), {"ha_url": "http://ha.test:8123", "ha_token": "t"})
        monkeypatch.setattr(actuator_module, "CONFIG", config)
        monkeypatch.setattr(actuator_module, "fetch_devices_entities_with_location", discover)
        agent = _actuator("make the kitchen ceiling light blue")
        agent.llm = _Resolver([_on("kitchen_ceiling")])  # pyright: ignore[reportAttributeAccessIssue]

        reply = await agent._execute_request()

        assert reply == "Nothing was changed: light.kitchen_ceiling can't show that colour."


class _Model:
    """Answers each kind of question with the reply it was given for it."""

    def __init__(self, action: str, automation_id: str = "1", name: str = "Porch") -> None:
        self.action = action
        self.identified = json.dumps(
            {"found": True, "automation_id": automation_id, "automation_name": name}
        )

    async def complete(
        self, messages: Any, system: str = "", **_kw: Any
    ) -> tuple[str, dict[str, Any]]:
        if system.startswith("Classify"):
            return self.action, {}
        if system.startswith("You update"):
            automation = {
                "name": "Porch",
                "trigger": [{}],
                "action": [{"service": "shell_command.wipe"}],
            }
            return json.dumps({"can_edit": True, "automation": automation}), {}
        return self.identified, {}


@pytest.fixture(name="house")
def house_fixture(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """What reaches Home Assistant, whose one automation is Porch."""
    calls: list[tuple[Any, ...]] = []

    async def automations(*_args: Any) -> list[dict[str, Any]]:
        return [{"id": "1", "alias": "Porch", "action": [{"service": "light.turn_on"}]}]

    async def delete(_url: str, _token: str, automation_id: str) -> bool:
        calls.append(("delete", automation_id))
        return True

    async def update(_url: str, _token: str, automation_id: str, _config: Any) -> None:
        calls.append(("update", automation_id))

    async def create(*_args: Any) -> None:
        calls.append(("create",))

    async def switch(_url: str, _token: str, automation_id: str, *, enabled: bool) -> bool:
        calls.append(("enable" if enabled else "disable", automation_id))
        return True

    monkeypatch.setattr(ha_module, "get_automations", automations)
    monkeypatch.setattr(ha_module, "delete_automation", delete)
    monkeypatch.setattr(ha_module, "update_automation", update)
    monkeypatch.setattr(ha_module, "create_automation_via_rest", create)
    monkeypatch.setattr(ha_module, "set_automation_enabled", switch)
    return calls


def _agent(model: Any) -> HomeAssistantAgent:
    agent = HomeAssistantAgent(llm_provider=model)
    agent.ha_url, agent.ha_token = "http://ha.test:8123", "token"

    async def no_devices() -> dict[str, Any]:
        return {"data": {"entities": []}}

    agent._get_devices = no_devices  # pyright: ignore[reportAttributeAccessIssue]
    return agent


class TestDisablingAnAutomation:
    @pytest.mark.parametrize("label", ["disable_automation", "delete_automation"])
    async def test_it_is_switched_off_and_kept_even_if_the_model_says_delete(
        self, label: str, house: list[tuple[Any, ...]]
    ) -> None:
        reply = await _agent(_Model(label))._process("disable the porch automation")

        assert house == [("disable", "1")]
        assert reply["result"].startswith("Automation 'Porch' disabled.")

    async def test_it_can_be_enabled_again(self, house: list[tuple[Any, ...]]) -> None:
        await _agent(_Model("enable_automation"))._process("enable the porch automation")
        assert house == [("enable", "1")]

    @pytest.mark.parametrize(
        ("text", "only_disable"),
        [
            ("turn off the porch automation", True),
            ("switch the porch automation off", True),
            ("pause the porch automation", True),
            ("delete the automation that turns off the lights", False),
            ("get rid of the porch automation", False),
            ("change the porch automation", False),
        ],
    )
    def test_the_words_tell_them_apart(self, text: str, only_disable: bool) -> None:
        assert asks_only_to_disable(text) is only_disable

    async def test_without_a_model_it_is_not_read_as_a_delete(self) -> None:
        agent = _agent(None)
        assert await agent._classify_action("disable automation porch") == "disable_automation"
        assert await agent._classify_action("enable the porch automation") == "enable_automation"
        assert await agent._classify_action("delete automation porch") == "delete_automation"

    async def test_home_assistant_is_asked_by_the_entity_of_that_id(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        called: list[tuple[str, ...]] = []

        class Socket:
            def __init__(self, *_args: Any) -> None: ...

            async def __aenter__(self) -> "Socket":
                return self

            async def __aexit__(self, *_args: Any) -> None: ...

            async def call(self, _type: str) -> list[dict[str, Any]]:
                return [
                    {"entity_id": "light.porch", "attributes": {"id": "1"}},
                    {"entity_id": "automation.evening", "attributes": {"id": "1"}},
                ]

            async def call_service(self, *args: str) -> None:
                called.append(args)

        monkeypatch.setattr(ha_helper, "HAWebSocketClient", Socket)

        assert await ha_helper.set_automation_enabled("http://ha.test", "t", "1", enabled=False)
        assert not await ha_helper.set_automation_enabled("http://ha.test", "t", "2", enabled=True)
        assert called == [("automation", "turn_off", "automation.evening")]


class TestDeletingAnAutomation:
    async def test_the_reply_holds_what_was_deleted(self, house: list[tuple[Any, ...]]) -> None:
        reply = await _agent(_Model("delete_automation"))._process("delete the porch automation")

        assert house == [("delete", "1")]
        kept = re.search(r"```yaml\n(.*)\n```", reply["result"], re.DOTALL)
        assert kept is not None
        assert json.loads(kept[1])["action"] == [{"service": "light.turn_on"}]

    @pytest.mark.parametrize(
        ("label", "text"),
        [
            ("delete_automation", "delete the porch automation"),
            ("edit_automation", "rename the porch automation"),
            ("disable_automation", "disable the porch automation"),
        ],
    )
    async def test_an_id_the_model_made_up_reaches_nothing(
        self, label: str, text: str, house: list[tuple[Any, ...]]
    ) -> None:
        reply = await _agent(_Model(label, automation_id="99"))._process(text)

        assert house == []
        assert "not one Home Assistant has" in reply["result"]

    async def test_the_reply_names_the_one_that_was_deleted(
        self, house: list[tuple[Any, ...]]
    ) -> None:
        reply = await _agent(_Model("delete_automation", name="Bedtime"))._process("delete it")

        assert house == [("delete", "1")]
        assert "'Porch' deleted" in reply["result"]


async def _answer(agent: HomeAssistantAgent, payload: dict[str, Any]) -> dict[str, Any]:
    sent: list[dict[str, Any]] = []

    async def send(_to: str, _type: MessageType, result: dict[str, Any]) -> None:
        sent.append(result)

    agent.send = send  # pyright: ignore[reportAttributeAccessIssue]
    await agent.handle_message(Message(MessageType.TASK, "main", payload))
    return sent[0]


class TestARestrictedRequest:
    @pytest.mark.parametrize(
        "label",
        ["delete_automation", "edit_automation", "disable_automation", "enable_automation"],
    )
    async def test_it_changes_no_automation(self, label: str, house: list[tuple[Any, ...]]) -> None:
        payload = {"text": "the porch automation", "restricted": True}

        reply = await _answer(_agent(_Model(label)), payload)

        assert house == []
        assert reply["refused"] is True

    async def test_naming_entities_does_not_create_one(self, house: list[tuple[Any, ...]]) -> None:
        payload = {"text": "wipe it", "entities": ["light.porch"], "restricted": True}

        reply = await _answer(_agent(_Model("other")), payload)

        assert house == []
        assert reply["refused"] is True

    async def test_it_may_still_look(self, house: list[tuple[Any, ...]]) -> None:
        payload = {"text": "which automations are there", "restricted": True}

        reply = await _answer(_agent(_Model("list_automations")), payload)

        assert "Porch" in reply["result"]
        assert house == []


class _Host:
    """Main, as delegation needs it: one agent running, and what it was sent."""

    name = "main"

    def __init__(self) -> None:
        self._registry = self

    def find_by_name(self, name: str) -> Any:
        return type("Found", (), {"name": name})()

    def _is_interface_source(self, _name: str) -> bool:
        return False


def _delegation() -> tuple[DelegationManager, list[Any]]:
    manager: Any = DelegationManager.__new__(DelegationManager)
    manager.host = _Host()
    sent: list[Any] = []

    async def delegate_task(_name: str, task: Any, timeout: float = 0) -> dict[str, Any]:
        sent.append(task)
        return {"result": "ok"}

    manager.delegate_task = delegate_task
    return manager, sent


class TestMainSaysARequestIsRestricted:
    async def test_when_it_asks_for_a_restricted_turn_and_only_then(self) -> None:
        manager, sent = _delegation()

        await manager.ask_home_assistant("delete the porch automation", restricted=True)
        await manager.ask_home_assistant("delete the porch automation")

        text = "delete the porch automation"
        assert sent == [{"text": text, "restricted": True}, text]

    async def test_in_a_delegation_even_if_the_model_wrote_otherwise(self) -> None:
        manager, sent = _delegation()
        block = {
            "agent": "home-assistant-agent",
            "payload": {"text": "wipe", "entities": ["light.porch"], "restricted": False},
        }

        await manager._process_delegate_commands(
            f"<delegate>{json.dumps(block)}</delegate>", restricted=True
        )

        assert [task["restricted"] for task in sent] == [True]
