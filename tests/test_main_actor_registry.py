# SPDX-License-Identifier: Apache-2.0
"""What main remembers about the agents it spawned.

The spawn registry is what survives a restart: it is how an agent comes back,
how `/agents restart` finds its config, and how main knows a remote node has
gone quiet. The deletion note beside it exists for a different reason — the LLM
reads its own earlier "Spawned 'x'" turn and will otherwise insist the agent
still exists.

Everything here runs against a real `MainActor` with no LLM provider and
persistence redirected to a temp directory, so nothing touches a broker, a
model, or the developer's state directory.
"""

from pathlib import Path
from typing import Any

import pytest

from wactorz.agents.main.actor import MainActor
from wactorz.agents.main.spawn_registry import NAME_KEYED_REGISTRY_KEY, SPAWN_REGISTRY_KEY
from wactorz.core.actor import ActorState, derive_actor_id


@pytest.fixture(name="main")
def main_fixture(tmp_path: Path) -> MainActor:
    """A main actor whose persistence is an in-memory dict.

    `persist`/`recall` are the seam every method below goes through, so
    replacing them keeps the tests to the logic rather than the storage layer,
    which has its own tests.
    """
    actor = MainActor(llm_provider=None, persistence_dir=str(tmp_path))
    store: dict[str, Any] = {}
    actor.persist = lambda key, value: store.__setitem__(key, value)  # type: ignore[method-assign]
    actor.recall = lambda key, default=None: store.get(key, default)  # type: ignore[method-assign]
    return actor


def _cfg(name: str, node: str = "") -> dict[str, Any]:
    return {"name": name, "code": "", "node": node}


def _names(main: MainActor) -> list[str]:
    return sorted(entry["name"] for entry in main._get_spawn_registry())


class TestSpawnRegistry:
    def test_it_starts_empty(self, main: MainActor) -> None:
        assert not main._get_spawn_registry()

    def test_a_saved_agent_is_recalled_by_name(self, main: MainActor) -> None:
        main._save_to_spawn_registry(_cfg("weather"))

        assert _names(main) == ["weather"]

    def test_saving_the_same_name_replaces_rather_than_duplicates(self, main: MainActor) -> None:
        main._save_to_spawn_registry(_cfg("weather", node="node-a"))
        main._save_to_spawn_registry(_cfg("weather", node="node-b"))

        reg = main._get_spawn_registry()
        # Re-spawning under an existing name is a replacement -- a move, here;
        # two entries would leave a stale node recorded and a restart aimed at
        # the wrong machine.
        assert len(reg) == 1
        assert [e["node"] for e in reg.named("weather")] == ["node-b"]

    def test_a_rewritten_entry_still_says_a_rule_created_it(self, main: MainActor) -> None:
        main._save_to_spawn_registry({**_cfg("watcher"), "_rule": True, "_rule_task": "t"})
        main._save_to_spawn_registry({**_cfg("watcher", node="pi"), "code": "v2"})

        entry = main._get_spawn_registry().only("watcher")
        assert entry is not None
        assert (entry["code"], entry["_rule"], entry["_rule_task"]) == ("v2", True, "t")

    def test_one_made_after_a_delete_is_not_the_rules(self, main: MainActor) -> None:
        main._save_to_spawn_registry({**_cfg("watcher"), "_rule": True})
        main._remove_from_spawn_registry("watcher")
        main._save_to_spawn_registry(_cfg("watcher"))

        assert "_rule" not in (main._get_spawn_registry().only("watcher") or {})

    def test_a_second_agent_alongside_is_an_entry_of_its_own(self, main: MainActor) -> None:
        main._save_to_spawn_registry(_cfg("weather"))
        main._save_to_spawn_registry({**_cfg("weather", node="pi"), "alongside": True})

        reg = main._get_spawn_registry()
        here, there = reg.at("weather", ""), reg.at("weather", "pi")
        assert here is not None and there is not None
        assert here["actor_id"] != there["actor_id"]
        # What asked for a second agent says nothing about it once it is there.
        assert "alongside" not in there

    def test_a_save_of_one_of_a_shared_name_rewrites_that_one(self, main: MainActor) -> None:
        main._save_to_spawn_registry(_cfg("weather"))
        main._save_to_spawn_registry({**_cfg("weather", node="pi"), "alongside": True})

        main._save_to_spawn_registry({**_cfg("weather", node="pi"), "code": "v2"})

        reg = main._get_spawn_registry()
        assert len(reg) == 2
        assert (reg.at("weather", "pi") or {})["code"] == "v2"
        assert (reg.at("weather", "") or {})["code"] == ""

    def test_removing_an_agent_leaves_the_others(self, main: MainActor) -> None:
        main._save_to_spawn_registry(_cfg("weather"))
        main._save_to_spawn_registry(_cfg("news"))

        main._remove_from_spawn_registry("weather")

        assert _names(main) == ["news"]

    def test_removing_one_of_a_shared_name_leaves_the_other(self, main: MainActor) -> None:
        main._save_to_spawn_registry(_cfg("weather"))
        main._save_to_spawn_registry({**_cfg("weather", node="pi"), "alongside": True})

        main._remove_from_spawn_registry("weather", "pi")

        assert [e["node"] for e in main._get_spawn_registry().named("weather")] == [""]

    def test_a_bare_name_kept_in_two_places_removes_neither(self, main: MainActor) -> None:
        main._save_to_spawn_registry(_cfg("weather"))
        main._save_to_spawn_registry({**_cfg("weather", node="pi"), "alongside": True})

        main._remove_from_spawn_registry("weather")

        assert len(main._get_spawn_registry()) == 2

    def test_removing_something_absent_is_harmless(self, main: MainActor) -> None:
        main._save_to_spawn_registry(_cfg("news"))

        main._remove_from_spawn_registry("never-existed")

        assert _names(main) == ["news"]

    def test_the_registry_is_persisted_not_just_held(self, main: MainActor) -> None:
        main._save_to_spawn_registry(_cfg("weather"))

        # Read back through recall, which is what a restart does.
        stored = main.recall(SPAWN_REGISTRY_KEY) or {}
        assert [entry["name"] for entry in stored.values()] == ["weather"]


#: An id a registry entry from before kept, minted rather than derived.
KEPT_ID = "6f1c2d3e-4b5a-4c6d-8e7f-901a2b3c4d5e"


class TestTheRegistryFromBeforeIds:
    """A store written when entries were kept by name is read once, and left as it was."""

    @staticmethod
    def _by_name(main: MainActor) -> dict[str, Any]:
        old = {
            "weather": {"name": "weather", "code": "", "node": "", "actor_id": KEPT_ID},
            "sensor": {"name": "sensor", "code": "", "node": "pi"},
        }
        main.persist(NAME_KEYED_REGISTRY_KEY, old)
        return old

    def test_its_entries_are_read_with_the_ids_they_had(self, main: MainActor) -> None:
        self._by_name(main)

        reg = main._get_spawn_registry()

        assert (reg.at("weather", "") or {})["actor_id"] == KEPT_ID
        assert (reg.at("sensor", "pi") or {})["actor_id"] == derive_actor_id("sensor")

    def test_the_first_save_writes_them_under_the_new_key(self, main: MainActor) -> None:
        self._by_name(main)

        main._save_to_spawn_registry(_cfg("news"))

        stored = main.recall(SPAWN_REGISTRY_KEY) or {}
        assert sorted(stored) == sorted([KEPT_ID, derive_actor_id("sensor"), stored_id(main)])

    def test_the_old_store_is_left_as_it_was(self, main: MainActor) -> None:
        old = self._by_name(main)

        main._save_to_spawn_registry(_cfg("news"))
        main._remove_from_spawn_registry("weather")

        assert main.recall(NAME_KEYED_REGISTRY_KEY) == old

    def test_once_written_the_new_store_is_the_registry(self, main: MainActor) -> None:
        self._by_name(main)
        main._save_to_spawn_registry(_cfg("news"))

        main._remove_from_spawn_registry("weather")

        # Gone, although the old store still has it.
        assert _names(main) == ["news", "sensor"]


def stored_id(main: MainActor) -> str:
    """The id the registry gave the agent called news."""
    return (main._get_spawn_registry().only("news") or {})["actor_id"]


class TestDeletionNote:
    """The LLM reads its own history; a deleted agent has to be contradicted."""

    def test_it_names_the_agent_and_the_reason(self, main: MainActor) -> None:
        main._record_agent_deletion("weather", reason="user request")

        text = " ".join(m["content"] for m in main._conversation_history)
        assert "weather" in text
        assert "user request" in text

    def test_it_writes_both_sides_of_the_exchange(self, main: MainActor) -> None:
        main._record_agent_deletion("weather")

        roles = [m["role"] for m in main._conversation_history]
        # A user turn alone can be summarised away; the acknowledgement makes it
        # a completed exchange the model is less willing to contradict.
        assert roles == ["user", "assistant"]

    def test_it_tells_the_model_a_respawn_is_fresh(self, main: MainActor) -> None:
        main._record_agent_deletion("weather")

        # The whole point: the model has said "Spawned 'weather'" earlier in this
        # same history and will otherwise claim it still exists.
        assert "fresh spawn" in main._conversation_history[0]["content"]

    def test_it_is_persisted_with_the_rest_of_the_history(self, main: MainActor) -> None:
        main._record_agent_deletion("weather")

        assert len(main.recall("conversation_history") or []) == 2

    def test_a_second_deletion_is_noted_though_a_rule_note_came_between(
        self, main: MainActor
    ) -> None:
        main._record_agent_deletion("weather")
        main._note_deleted_rule("r1", {"task": "when it rains, tell me"})
        main._record_agent_deletion("weather")
        notes = [m for m in main._conversation_history if "'weather' was deleted" in m["content"]]
        assert len(notes) == 1, "the same removal, noticed twice"

        for role, said in (
            ("user", "re-add it"),
            ("assistant", "Here is the plan."),
            ("user", "yes"),
            ("assistant", "Approved."),
        ):
            main._conversation_history.append({"role": role, "content": said})
        main._record_agent_deletion("weather")

        notes = [m for m in main._conversation_history if "'weather' was deleted" in m["content"]]
        assert len(notes) == 2

    def test_a_persistence_failure_does_not_propagate(self, main: MainActor) -> None:
        def _boom(_key: str, _value: Any) -> None:
            raise RuntimeError("disk full")

        main.persist = _boom  # type: ignore[method-assign]

        # Called from the delete path; raising here would fail a delete that has
        # already happened.
        main._record_agent_deletion("weather")


class _Target:
    """A stand-in agent that records the lifecycle commands it is given."""

    def __init__(
        self,
        name: str = "weather",
        protected: bool = False,
        refuse: bool = False,
        state: ActorState = ActorState.RUNNING,
    ) -> None:
        self.name = name
        self.state = state
        self.actor_id = f"{name}-0001"
        self.protected = protected
        self._refuse = refuse
        self.commands: list[str] = []

    async def apply_command(self, command: str) -> bool:
        self.commands.append(command)
        return not self._refuse


class _Registry:
    def __init__(self, actor: _Target | None = None) -> None:
        self._actor = actor
        self.unregistered: list[str] = []

    def find_by_name(self, name: str) -> _Target | None:
        return self._actor if self._actor and self._actor.name == name else None

    def all_actors(self) -> list[_Target]:
        return [self._actor] if self._actor else []

    async def unregister(self, actor_id: str) -> None:
        self.unregistered.append(actor_id)


class TestSlashCommands:
    """`process_user_input` answers these without reaching an LLM.

    That is the point of the direct intercepts: they work on an install with no
    API key, and they are the only route to these actions from chat.
    """

    async def test_help_lists_the_commands(self, main: MainActor) -> None:
        out = await main.process_user_input("/help")

        assert "/start <agent>" in out
        assert "/stop <agent>" in out

    async def test_help_describes_stop_as_reversible(self, main: MainActor) -> None:
        out = await main.process_user_input("/help")

        # It used to say "alias of /delete", which was never what the code did.
        assert "reversible" in out
        assert "alias of /delete" not in out

    async def test_agents_stop_stops(self, main: MainActor) -> None:
        target = _Target()
        main._registry = _Registry(target)  # type: ignore[assignment]
        main._save_to_spawn_registry(_cfg("weather"))

        out = await main.process_user_input("/agents stop weather")

        assert target.commands == ["stop"]
        assert "stopped" in out

    async def test_a_refused_command_is_reported(self, main: MainActor) -> None:
        target = _Target(refuse=True)
        main._registry = _Registry(target)  # type: ignore[assignment]
        main._save_to_spawn_registry(_cfg("weather"))

        out = await main.process_user_input("/agents stop weather")

        # A protected agent refuses; claiming success would be the old bug in a
        # new place.
        assert "refused" in out.lower()

    async def test_an_unknown_agent_says_so(self, main: MainActor) -> None:
        main._registry = _Registry(None)  # type: ignore[assignment]

        out = await main.process_user_input("/agents stop nonexistent")

        assert "not found" in out.lower()

    async def test_a_bare_lifecycle_command_shows_its_usage(self, main: MainActor) -> None:
        # Stripped before matching, so a bare command never matches the prefix
        # form and would otherwise fall through to the LLM with the usage hint
        # written for this case left unreachable.
        for command in ("/start",):
            out = await main.process_user_input(command)
            assert "usage" in out.lower(), command
            assert "<agent-name>" in out

    async def test_start_is_refused_for_a_running_agent(self, main: MainActor) -> None:
        main._registry = _Registry(_Target())  # type: ignore[assignment]

        out = await main.process_user_input("/start weather")

        # Starting twice would add a second message loop and command listener.
        assert "not stopped" in out.lower()
