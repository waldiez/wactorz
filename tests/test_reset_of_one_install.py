# SPDX-License-Identifier: Apache-2.0
"""``wactorz-reset --state-dir`` clears the install it names, and no other."""

import logging
import sys
from pathlib import Path

import pytest

from wactorz import reset
from wactorz.core.persistence import PickleStore, WactorzDB

SCOPES = ("--all", "--chat", "--state", "--metrics", "--spawns", "--logs")


def _install(directory: Path) -> Path:
    """An install with something in every place a reset clears."""
    directory.mkdir()
    with WactorzDB(directory / "wactorz.db") as db:
        db.kv_set("main", "conversation_history", ["hello"])
        db.kv_set("main", "_user_facts", {"name": "Ada"})
        db.kv_set("main", "_final_cost", 1.5)
        db.kv_set("main", "_spawned_agents_by_id", {"1": {"name": "cam"}})
    store = PickleStore(str(directory))
    store.update("cam", "count", 7)
    store.flush()
    (directory / "wactorz.log").write_text("a line", encoding="utf-8")
    return directory


def _held(directory: Path) -> dict[str, object]:
    """What is still there of what `_install` made."""
    with WactorzDB(directory / "wactorz.db") as db:
        found: dict[str, object] = {
            key: db.kv_get("main", key, None)
            for key in ("conversation_history", "_user_facts", "_final_cost")
        }
        found["spawns"] = db.kv_get("main", "_spawned_agents_by_id", None)
    found["pickle"] = (directory / "cam" / "state.pkl").exists()
    found["log"] = (directory / "wactorz.log").read_text(encoding="utf-8")
    return found


@pytest.fixture(name="real")
def real_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The install a reset clears when it is told of no other."""
    real = _install(tmp_path / "real")
    monkeypatch.setattr(reset, "_DEFAULT_STATE", str(real))
    monkeypatch.setattr(reset, "_DEFAULT_DB", real / "wactorz.db")
    return real


def _run(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["wactorz-reset", *args])
    reset.main()


@pytest.mark.parametrize("scope", SCOPES)
def test_the_default_install_is_left_alone(
    scope: str, real: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _held(real)
    other = _install(tmp_path / "other")

    _run(monkeypatch, scope, "--state-dir", str(other))

    assert _held(real) == before
    assert _held(other) != before


def test_all_of_the_named_install_goes(
    real: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = _install(tmp_path / "other")

    _run(monkeypatch, "--all", "--state-dir", str(other))

    assert not any(_held(other).values())


def test_with_no_directory_named_the_default_one_goes(
    real: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run(monkeypatch, "--all")

    assert not any(_held(real).values())


def test_a_directory_that_is_not_there_is_refused_and_not_made(
    real: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before = _held(real)

    with pytest.raises(SystemExit) as stopped:
        _run(monkeypatch, "--all", "--state-dir", str(tmp_path / "typo"))

    assert stopped.value.code == 2
    assert "no state directory" in capsys.readouterr().err
    assert not (tmp_path / "typo").exists()
    assert _held(real) == before


def test_a_log_this_process_writes_for_another_install_is_kept(real: Path, tmp_path: Path) -> None:
    other = _install(tmp_path / "other")
    handler = logging.FileHandler(real / "wactorz.log", encoding="utf-8")
    logging.root.addHandler(handler)
    try:
        reset.reset_logs(str(other))
    finally:
        logging.root.removeHandler(handler)
        handler.close()

    assert "a line" in (real / "wactorz.log").read_text(encoding="utf-8")
    assert (other / "wactorz.log").read_text(encoding="utf-8") == ""
