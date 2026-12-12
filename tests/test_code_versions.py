# SPDX-License-Identifier: Apache-2.0
"""The versions of a generated agent's program, as a history keeps them.

A repair used to overwrite the program for good: a fix that started but behaved
worse could not be undone. A history keeps each program as a numbered version,
with where it came from, the error that led to it and how it went, and an
``active`` pointer that a deploy or a rollback moves, as a stored model's does.
"""

from typing import Any

import pytest

from wactorz.core.artifacts import Pointer
from wactorz.core.code_versions import (
    FAILED,
    NODE_REPAIR,
    RAN_CLEANLY,
    REPAIR,
    REPLACED,
    RUNNING,
    SPAWN,
    VERSIONS_KEPT,
    CodeHistory,
    CodeVersion,
    CodeVersionConflictError,
    CodeVersionError,
    CodeVersionNotFoundError,
)

SPAWNED = "async def process(agent):\n    boom()\n"
FIXED = "async def process(agent):\n    pass\n"
FIXED_AGAIN = "async def process(agent):\n    pass  # again\n"


def spawned(code: str = SPAWNED, *, trusted: bool = False) -> CodeHistory:
    history = CodeHistory("collector")
    history.observe(code, trusted=trusted)
    return history


class TestASpawn:
    def test_is_the_first_version_and_runs(self) -> None:
        history = spawned()

        (version,) = history.versions
        assert (version.version, version.source, version.outcome) == (1, SPAWN, RUNNING)
        assert history.current == version
        assert isinstance(history.active, Pointer)
        assert history.active.previous is None

    def test_seen_again_changes_nothing(self) -> None:
        history = spawned()

        assert history.observe(SPAWNED) is False
        assert len(history.versions) == 1

    def test_spawned_again_with_other_code_replaces_the_one_before(self) -> None:
        history = spawned()

        assert history.observe(FIXED) is True

        first, second = history.versions
        assert first.outcome == REPLACED
        assert (second.version, second.source, history.active.version) == (2, SPAWN, 2)  # pyright: ignore[reportOptionalMemberAccess]

    def test_is_trusted_only_when_its_spawn_was(self) -> None:
        assert spawned(trusted=True).versions[0].trusted is True
        assert spawned().versions[0].trusted is False


class TestARepair:
    def test_is_a_new_version_made_for_the_error_and_the_one_it_repairs_failed(self) -> None:
        history = spawned()

        repaired = history.record(FIXED, source=REPAIR, error="RuntimeError: boom")

        assert (repaired.version, repaired.source, repaired.error) == (
            2,
            REPAIR,
            "RuntimeError: boom",
        )
        assert history.get(1).outcome == FAILED
        assert history.active.previous == 1  # pyright: ignore[reportOptionalMemberAccess]

    def test_is_never_trusted(self) -> None:
        history = spawned(trusted=True)

        assert history.record(FIXED, source=REPAIR).trusted is False

    def test_from_a_node_says_so(self) -> None:
        history = spawned()

        assert history.record(FIXED, source=NODE_REPAIR).source == NODE_REPAIR

    def test_of_a_version_that_ran_cleanly_still_says_it_failed(self) -> None:
        """It ran for a while and then broke: the repair is the evidence."""
        history = spawned()
        history.mark(RAN_CLEANLY)

        history.record(FIXED, source=REPAIR, error="later")

        assert history.get(1).outcome == FAILED

    def test_handing_back_the_program_in_place_changes_nothing(self) -> None:
        history = spawned()

        assert history.record(SPAWNED, source=REPAIR).version == 1
        assert len(history.versions) == 1

    def test_handing_back_an_older_program_points_at_it_again(self) -> None:
        history = spawned()
        history.record(FIXED, source=REPAIR)

        again = history.record(SPAWNED, source=REPAIR)

        assert again.version == 1
        assert len(history.versions) == 2
        assert history.get(2).outcome == FAILED

    def test_keeps_the_error_redacted_and_cut(self) -> None:
        history = spawned()

        repaired = history.record(FIXED, source=REPAIR, error="password=hunter2 " + "x" * 5000)

        assert repaired.error is not None
        assert "hunter2" not in repaired.error
        assert len(repaired.error) <= 2000

    def test_from_nowhere_known_is_refused(self) -> None:
        with pytest.raises(CodeVersionError):
            spawned().record(FIXED, source="elsewhere")


class TestDeployAndRollback:
    def test_a_deploy_moves_the_pointer_and_says_who(self) -> None:
        history = spawned()
        history.record(FIXED, source=REPAIR)

        deployed = history.deploy(1, by="dashboard", reason="the repair is worse")

        assert deployed.version == 1
        assert deployed.outcome == RUNNING
        assert history.active is not None
        assert (history.active.by, history.active.reason, history.active.previous) == (
            "dashboard",
            "the repair is worse",
            2,
        )
        assert history.get(2).outcome == REPLACED

    def test_a_deploy_keeps_what_was_said_of_the_version_it_leaves(self) -> None:
        history = spawned()
        history.record(FIXED, source=REPAIR)
        history.mark(RAN_CLEANLY)

        history.deploy(1, by="chat")

        assert history.get(2).outcome == RAN_CLEANLY

    def test_deploying_the_version_in_place_is_a_conflict(self) -> None:
        with pytest.raises(CodeVersionConflictError):
            spawned().deploy(1, by="chat")

    def test_deploying_a_version_not_kept_is_not_found(self) -> None:
        with pytest.raises(CodeVersionNotFoundError):
            spawned().deploy(7, by="chat")

    def test_a_rollback_steps_back_one(self) -> None:
        history = spawned()
        history.record(FIXED, source=REPAIR)
        history.record(FIXED_AGAIN, source=REPAIR)

        assert history.rollback(by="chat").version == 2
        assert history.rollback(by="chat").version == 3

    def test_a_rollback_with_nowhere_to_go_is_a_conflict(self) -> None:
        with pytest.raises(CodeVersionConflictError):
            spawned().rollback(by="chat")


class TestWhatIsKept:
    def test_the_oldest_go_first_and_never_the_one_in_place(self) -> None:
        history = spawned()
        history.record(FIXED, source=REPAIR)
        history.deploy(1, by="chat")
        for i in range(VERSIONS_KEPT + 5):
            history.versions.append(
                CodeVersion(
                    version=history.next_version,
                    code=f"# {i}\n",
                    sha256=f"{i:064x}",
                    source=REPAIR,
                    at=0.0,
                )
            )
            history.next_version += 1
        history._cap()

        assert len(history.versions) == VERSIONS_KEPT
        assert history.current is not None and history.current.version == 1

    def test_a_number_is_never_given_twice(self) -> None:
        history = spawned()
        for i in range(VERSIONS_KEPT + 3):
            history.record(f"# repair {i}\n", source=REPAIR)

        numbers = [v.version for v in history.versions]
        assert numbers == sorted(set(numbers))
        assert history.next_version == VERSIONS_KEPT + 5

        read = CodeHistory.from_json("collector", history.to_json())
        assert read.record("# one more\n", source=REPAIR).version == VERSIONS_KEPT + 5


class TestTheStoredForm:
    def test_reads_back_as_it_was(self) -> None:
        history = spawned(trusted=True)
        history.record(FIXED, source=REPAIR, error="boom")
        history.deploy(1, by="dashboard", reason="worse")

        read = CodeHistory.from_json("collector", history.to_json())

        assert read.versions == history.versions
        assert read.active == history.active
        assert read.next_version == history.next_version

    @pytest.mark.parametrize("stored", [None, [], "x", {"versions": "x"}])
    def test_what_does_not_read_is_an_empty_history(self, stored: Any) -> None:
        assert CodeHistory.from_json("collector", stored).versions == []

    def test_a_pointer_whose_bytes_changed_is_dropped(self) -> None:
        stored = spawned().to_json()
        stored["versions"][0]["code"] = "something else\n"

        read = CodeHistory.from_json("collector", stored)

        assert read.active is None
        # Seen again as what the entry runs, it is the version it always was.
        assert read.observe("something else\n") is True
        assert read.active is not None and read.active.version == 1
        assert len(read.versions) == 1

    def test_a_version_cannot_claim_trust_it_was_not_spawned_with(self) -> None:
        stored = spawned().to_json()
        stored["versions"][0].update(source=REPAIR, trusted=True)

        assert CodeHistory.from_json("collector", stored).versions[0].trusted is False

    def test_a_listing_leaves_the_programs_out(self) -> None:
        described = spawned().describe()

        (version,) = described["versions"]
        assert "code" not in version
        assert version["lines"] == 2
        assert described["active"]["version"] == 1
