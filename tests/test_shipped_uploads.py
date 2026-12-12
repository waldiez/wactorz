# SPDX-License-Identifier: Apache-2.0
"""A chat upload a task names reaches an agent on a node.

An upload is stored on main and read by its id; an agent on a node looks the id
up on its own disk. So main sends the file beside the task, and the node puts it
where the id resolves before the agent sees the task. The round trip here runs
main's half under one state directory and the node's under another, as the two
machines are.
"""

import asyncio
import hashlib
import os
from pathlib import Path
from typing import Any

import pytest

from tests.test_delegation import _Broker, _Main
from tests.test_node_runner import RecordingRunner
from tests.waiting import until
from wactorz import shipped_uploads
from wactorz.core.blob_transfer import chunks, sha256_of_topic
from wactorz.documents import DocumentRefused, readable_document
from wactorz.web import uploads

PDF = b"%PDF-1.7\n" + b"x" * 300_000
#: Reads the upload its task names, the way doc-to-pptx does.
READER = """
from wactorz.documents import readable_document


async def handle_task(agent, payload):
    path = readable_document(file_id=payload["file_id"])
    return {"size": path.stat().st_size, "head": path.read_bytes()[:8].decode()}
"""


class _Arrival:
    """What a node receives of a task: the message, then each blob's chunks."""

    def __init__(self, main: _Main) -> None:
        (self.topic, self.task), *rest = main.published
        self.chunks = [(sha256_of_topic(topic), bytes(data)) for topic, data in rest]


def _entry(data: bytes, name: str = "report.pdf") -> dict[str, Any]:
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "name": name,
        "mime": "application/pdf",
    }


async def _deliver(runner: RecordingRunner, data: bytes) -> None:
    sha = hashlib.sha256(data).hexdigest()
    for message in chunks(data):
        await runner.inbox.accept(sha, message)


def _task(file_id: str, entries: dict[str, Any], reply: str = "main/reply/t") -> dict[str, Any]:
    return {
        "file_id": file_id,
        "text": "make a deck",
        shipped_uploads.TASK_KEY: entries,
        "_reply_topic": reply,
        "_remote_task": True,
    }


def _replies(runner: RecordingRunner, topic: str = "main/reply/t") -> list[Any]:
    return [payload for t, payload, _ in runner.published if t == topic]


@pytest.fixture(name="node_state")
def node_state_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The node's own state directory, which is not main's."""
    path = tmp_path / "node-state"
    monkeypatch.setenv("WACTORZ_STATE_DIR", str(path))
    return path


@pytest.fixture(name="node")
async def node_fixture(tmp_path: Path, node_state: Path) -> Any:
    runner = RecordingRunner(node_state)
    await runner.supervisor.start()
    await runner.spawn_agent({"name": "reader", "code": READER})
    try:
        yield runner
    finally:
        await runner.stop_all()
        if runner.supervisor._watch_task:
            runner.supervisor._watch_task.cancel()


# ── which uploads a task names ─────────────────────────────────────────────


class TestNamedIds:
    def test_a_file_id_at_the_top_or_in_the_payload_is_named_once(self) -> None:
        one, two = "a" * 32, "b" * 32

        named = shipped_uploads.named_ids(
            {"file_id": one, "payload": {"file_id": two}, "other": {"file_id": "c" * 32}}
        )

        assert named == [one, two]
        assert shipped_uploads.named_ids({"file_id": one, "payload": {"file_id": one}}) == [one]

    @pytest.mark.parametrize("value", ["report.pdf", "../../etc/passwd", 42, None, "A" * 32])
    def test_a_value_that_is_not_an_upload_id_is_not_named(self, value: object) -> None:
        assert shipped_uploads.named_ids({"file_id": value}) == []


# ── main's half ────────────────────────────────────────────────────────────


class TestMainSendsTheFile:
    async def test_a_task_naming_an_upload_carries_its_hash_and_the_bytes_follow(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stored = uploads.store(PDF, "report.pdf")
        main = _Main(known_nodes={"rpi": {"agents": ["reader"]}})
        monkeypatch.setattr("wactorz.agents.main.delegation.mqtt_client", _Broker())

        await main.actor.delegation.delegate_task("reader", {"file_id": stored["id"]}, timeout=0.05)

        arrival = _Arrival(main)
        assert arrival.task[shipped_uploads.TASK_KEY] == {stored["id"]: _entry(PDF)}
        sha = hashlib.sha256(PDF).hexdigest()
        assert {topic for topic, _ in main.published[1:]} == {f"nodes/rpi/blob/{sha}"}
        assert [message for _, message in arrival.chunks] == list(chunks(PDF))

    async def test_an_id_main_does_not_hold_sends_no_file(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        main = _Main(known_nodes={"rpi": {"agents": ["reader"]}})
        monkeypatch.setattr("wactorz.agents.main.delegation.mqtt_client", _Broker())

        await main.actor.delegation.delegate_task("reader", {"file_id": "f" * 32}, timeout=0.05)

        ((_topic, task),) = main.published
        assert shipped_uploads.TASK_KEY not in task
        assert task["file_id"] == "f" * 32

    async def test_a_task_naming_no_upload_is_sent_as_before(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        main = _Main(known_nodes={"rpi": {"agents": ["reader"]}})
        monkeypatch.setattr("wactorz.agents.main.delegation.mqtt_client", _Broker())

        await main.actor.delegation.delegate_task("reader", {"city": "Athens"}, timeout=0.05)

        ((_topic, task),) = main.published
        assert shipped_uploads.TASK_KEY not in task

    async def test_a_node_that_cannot_take_uploads_is_not_sent_the_task(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stored = uploads.store(PDF, "report.pdf")
        main = _Main(known_nodes={"rpi": {"agents": ["reader"]}})
        main.actor.nodes.node_manifests = {"rpi": {"tasks_by_node": True}}
        monkeypatch.setattr("wactorz.agents.main.delegation.mqtt_client", _Broker())

        result = await main.actor.delegation.delegate_task(
            "reader", {"file_id": stored["id"]}, timeout=0.05
        )

        assert not main.published
        assert result is not None
        assert "cannot receive a chat attachment" in result["error"]
        assert "/deploy rpi" in result["error"]

    async def test_a_node_that_says_it_takes_uploads_is_sent_them(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stored = uploads.store(PDF, "report.pdf")
        main = _Main(known_nodes={"rpi": {"agents": ["reader"]}})
        main.actor.nodes.node_manifests = {"rpi": {"tasks_by_node": True, "takes_uploads": True}}
        monkeypatch.setattr("wactorz.agents.main.delegation.mqtt_client", _Broker())

        await main.actor.delegation.delegate_task("reader", {"file_id": stored["id"]}, timeout=0.05)

        assert shipped_uploads.TASK_KEY in main.published[0][1]

    async def test_an_agent_on_main_is_handed_the_id_alone(self) -> None:
        stored = uploads.store(PDF, "report.pdf")
        main = _Main(running=("reader",))

        await main.actor.delegation.delegate_task("reader", {"file_id": stored["id"]})

        assert shipped_uploads.TASK_KEY not in main.sent[0][2]
        assert not main.published


# ── the node's half ────────────────────────────────────────────────────────


class TestTheNodeWaitsForTheFile:
    async def test_main_to_node_the_agent_reads_the_upload_it_was_named(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        main_state = tmp_path / "main-state"
        monkeypatch.setenv("WACTORZ_STATE_DIR", str(main_state))
        stored = uploads.store(PDF, "report.pdf")
        main = _Main(known_nodes={"rpi": {"agents": ["reader"]}})
        monkeypatch.setattr("wactorz.agents.main.delegation.mqtt_client", _Broker())
        await main.actor.delegation.delegate_task("reader", {"file_id": stored["id"]}, timeout=0.05)
        arrival = _Arrival(main)

        node_state = tmp_path / "node-state"
        monkeypatch.setenv("WACTORZ_STATE_DIR", str(node_state))
        runner = RecordingRunner(node_state)
        await runner.supervisor.start()
        try:
            await runner.spawn_agent({"name": "reader", "code": READER})
            task = {**arrival.task, "_reply_topic": "main/reply/t"}
            await runner._on_task(arrival.topic, task, None)
            for sha, message in arrival.chunks:
                assert sha is not None
                await runner.inbox.accept(sha, message)

            await until(lambda: _replies(runner), "the task answered")
        finally:
            await runner.stop_all()
            if runner.supervisor._watch_task:
                runner.supervisor._watch_task.cancel()

        assert _replies(runner) == [{"size": len(PDF), "head": "%PDF-1.7"}]
        assert (node_state / "uploads" / str(stored["id"])).read_bytes() == PDF
        assert (main_state / "uploads" / str(stored["id"])).read_bytes() == PDF

    async def test_the_agent_is_not_asked_before_the_file_is_here(
        self, node: RecordingRunner
    ) -> None:
        file_id = "a" * 32

        await node._on_task(
            "agents/by-name/reader/task", _task(file_id, {file_id: _entry(PDF)}), None
        )
        for _ in range(20):
            await asyncio.sleep(0)
        assert not _replies(node)

        await _deliver(node, PDF)
        await until(lambda: _replies(node), "the task answered")

        assert _replies(node) == [{"size": len(PDF), "head": "%PDF-1.7"}]

    async def test_what_the_agent_sees_does_not_carry_the_shipping_list(
        self, node: RecordingRunner
    ) -> None:
        await node.spawn_agent(
            {
                "name": "keys",
                "code": "async def handle_task(agent, payload):\n    return {'keys': sorted(payload)}\n",
            }
        )
        file_id = "a" * 32
        await _deliver(node, PDF)

        await node._on_task(
            "agents/by-name/keys/task", _task(file_id, {file_id: _entry(PDF)}), None
        )
        await until(lambda: _replies(node), "the task answered")

        assert _replies(node) == [{"keys": ["file_id", "text"]}]

    async def test_a_copy_already_here_is_used_without_waiting(
        self, node: RecordingRunner, node_state: Path
    ) -> None:
        file_id = "a" * 32
        await _deliver(node, PDF)
        await node._on_task(
            "agents/by-name/reader/task", _task(file_id, {file_id: _entry(PDF)}), None
        )
        await until(lambda: _replies(node), "the task answered")

        # Nothing is delivered for the second: it would wait if it needed it.
        await node._on_task(
            "agents/by-name/reader/task",
            _task(file_id, {file_id: _entry(PDF)}, "main/reply/u"),
            None,
        )
        await until(lambda: _replies(node, "main/reply/u"), "the task answered")

        assert _replies(node, "main/reply/u") == [{"size": len(PDF), "head": "%PDF-1.7"}]

    async def test_a_copy_whose_bytes_differ_is_replaced(
        self, node: RecordingRunner, node_state: Path
    ) -> None:
        file_id = "a" * 32
        stale = node_state / "uploads" / file_id
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_bytes(b"%PDF-old")

        await node._on_task(
            "agents/by-name/reader/task", _task(file_id, {file_id: _entry(PDF)}), None
        )
        await _deliver(node, PDF)
        await until(lambda: _replies(node), "the task answered")

        assert stale.read_bytes() == PDF

    async def test_a_file_that_never_arrives_is_said_and_the_agent_not_asked(
        self, node: RecordingRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("wactorz.node.runner.wait_for", lambda _size: 0.05)
        file_id = "a" * 32

        await node._on_task(
            "agents/by-name/reader/task", _task(file_id, {file_id: _entry(PDF)}), None
        )
        await until(lambda: _replies(node), "the task answered")

        ((reply),) = _replies(node)
        assert reply["agent"] == "reader"
        assert "reader was not asked" in reply["error"]
        assert "did not arrive" in reply["error"]

    async def test_bytes_that_do_not_match_the_hash_are_not_used(
        self, node: RecordingRunner, monkeypatch: pytest.MonkeyPatch, node_state: Path
    ) -> None:
        monkeypatch.setattr("wactorz.node.runner.wait_for", lambda _size: 0.2)
        file_id = "a" * 32
        entry = _entry(PDF)

        await node._on_task("agents/by-name/reader/task", _task(file_id, {file_id: entry}), None)
        for message in chunks(b"%PDF-forged" + b"y" * 1000):
            await node.inbox.accept(entry["sha256"], message)
        await until(lambda: _replies(node), "the task answered")

        assert "did not arrive" in _replies(node)[0]["error"]
        assert not (node_state / "uploads" / file_id).exists()

    @pytest.mark.parametrize(
        "shipped",
        [
            "not a mapping",
            {"../escape": _entry(PDF)},
            {"a" * 32: {"sha256": "nope", "size": 3}},
            {"a" * 32: {"sha256": "0" * 64, "size": -1}},
            {"a" * 32: {"sha256": "0" * 64, "size": True}},
        ],
    )
    async def test_a_misnamed_shipping_list_is_refused(
        self, node: RecordingRunner, shipped: Any
    ) -> None:
        task = {**_task("a" * 32, {}), shipped_uploads.TASK_KEY: shipped}

        await node._on_task("agents/by-name/reader/task", task, None)
        await until(lambda: _replies(node), "the task answered")

        assert "not named properly" in _replies(node)[0]["error"]

    async def test_the_node_says_it_takes_uploads(self, node: RecordingRunner) -> None:
        await node._publish_manifest()

        (manifest,) = [d for t, d, _r in node.published if t == "nodes/rpi/manifest"]
        assert manifest["takes_uploads"] is True


class TestTwoIdsOfOneFile:
    """The same bytes attached twice: two ids, one hash, one arrival."""

    def test_each_id_gets_its_copy(self, tmp_path: Path, node_state: Path) -> None:
        one, two = "a" * 32, "b" * 32
        arrived = tmp_path / "blob"
        arrived.write_bytes(PDF)
        sha = _entry(PDF)["sha256"]

        shipped_uploads.place({one: _entry(PDF), two: _entry(PDF)}, {sha: arrived})

        assert shipped_uploads.path_of(one).read_bytes() == PDF
        assert shipped_uploads.path_of(two).read_bytes() == PDF

    async def test_a_task_naming_both_runs_the_agent(self, node: RecordingRunner) -> None:
        one, two = "a" * 32, "b" * 32
        task = _task(one, {one: _entry(PDF), two: _entry(PDF, "copy.pdf")})
        task["payload"] = {"file_id": two}

        await node._on_task("agents/by-name/reader/task", task, None)
        await _deliver(node, PDF)
        await until(lambda: _replies(node), "the task answered")

        assert _replies(node) == [{"size": len(PDF), "head": "%PDF-1.7"}]
        assert shipped_uploads.path_of(two).read_bytes() == PDF
        record = uploads.metadata(two)
        assert record is not None
        assert record["name"] == "copy.pdf"


class TestTheNodeSweepsWithoutATask:
    """A copy goes after a day whether or not another task with uploads comes."""

    async def test_a_day_old_copy_and_a_stale_blob_go_at_start(
        self, node: RecordingRunner, node_state: Path
    ) -> None:
        copy = uploads.upload_dir() / ("a" * 32)
        copy.write_bytes(b"x")
        leftover = node.inbox.path("0" * 64)
        leftover.parent.mkdir(parents=True, exist_ok=True)
        leftover.write_bytes(b"y")
        for path in (copy, leftover):
            os.utime(path, (0, 0))
        node._running = True

        sweeping = asyncio.create_task(node._sweep_loop())
        try:
            await until(lambda: not copy.exists() and not leftover.exists(), "both swept")
        finally:
            node._running = False
            sweeping.cancel()

    async def test_a_failed_sweep_is_said_and_the_loop_goes_on(
        self,
        node: RecordingRunner,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        calls: list[int] = []

        def failing(_keep: object) -> int:
            calls.append(1)
            raise OSError("disk gone")

        monkeypatch.setattr(shipped_uploads, "sweep", failing)
        monkeypatch.setattr("wactorz.node.runner.SWEEP_EVERY_S", 0.01)
        node._running = True

        sweeping = asyncio.create_task(node._sweep_loop())
        try:
            await until(lambda: len(calls) >= 2, "a second sweep after the first failed")
        finally:
            node._running = False
            sweeping.cancel()

        assert "disk gone" in caplog.text


# ── keeping and sweeping copies ────────────────────────────────────────────


class TestCopies:
    def test_a_copy_unused_for_a_day_is_swept_and_one_named_now_is_kept(
        self, node_state: Path
    ) -> None:
        directory = uploads.upload_dir()
        old, named = "a" * 32, "b" * 32
        for file_id in (old, named):
            (directory / file_id).write_bytes(b"x")
            day_ago = (directory / file_id).stat().st_mtime - uploads.UNSENT_GRACE_S - 60
            os.utime(directory / file_id, (day_ago, day_ago))

        shipped_uploads.sweep([named])

        assert not (directory / old).exists()
        assert (directory / named).exists()

    def test_a_copy_found_again_counts_its_age_from_then(self, node_state: Path) -> None:
        directory = uploads.upload_dir()
        file_id = "a" * 32
        (directory / file_id).write_bytes(PDF)
        os.utime(directory / file_id, (0, 0))

        assert shipped_uploads.already_here({file_id: _entry(PDF)}) == {file_id}
        assert (directory / file_id).stat().st_mtime > 0

    def test_a_placed_copy_has_the_record_main_keeps(
        self, tmp_path: Path, node_state: Path
    ) -> None:
        file_id = "a" * 32
        arrived = tmp_path / "blob"
        arrived.write_bytes(PDF)

        shipped_uploads.place({file_id: _entry(PDF)}, {_entry(PDF)["sha256"]: arrived})

        assert uploads.metadata(file_id) == {
            "id": file_id,
            "name": "report.pdf",
            "mime": "application/pdf",
            "size": len(PDF),
        }

    def test_a_file_gone_before_it_was_placed_is_said(
        self, tmp_path: Path, node_state: Path
    ) -> None:
        file_id = "a" * 32

        with pytest.raises(shipped_uploads.UploadsNotPlaced, match=file_id):
            shipped_uploads.place(
                {file_id: _entry(PDF)}, {_entry(PDF)["sha256"]: tmp_path / "gone"}
            )


# ── what an agent is told when the file is not there ───────────────────────


def test_an_upload_not_here_says_it_may_be_on_another_machine(node_state: Path) -> None:
    with pytest.raises(DocumentRefused) as refused:
        readable_document(file_id="a" * 32)

    assert "may have been removed" in str(refused.value)
    assert "runs on a node" in str(refused.value)
