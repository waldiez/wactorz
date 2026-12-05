# SPDX-License-Identifier: Apache-2.0
"""`WACTORZ_ENV_FILE` picks the `.env` a process loads, or none.

A program that starts Wactorz for itself -- a test run joining a developer's broker,
say -- hands it every setting, and must not have the `.env` of whatever project
Wactorz is installed in filled in behind it. The file is loaded once, at import,
so each case starts an interpreter of its own.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from wactorz import config

#: Prints what the probe setting is once the package's settings are loaded.
_PROBE = "import os, wactorz.config; print(os.environ.get('WACTORZ_ENV_FILE_PROBE', '<unset>'))"


def _run(tmp_path: Path, **env: str) -> subprocess.CompletedProcess[str]:
    clean = {
        k: v
        for k, v in os.environ.items()
        if k not in {"WACTORZ_ENV_FILE", "WACTORZ_ENV_FILE_PROBE"}
    }
    return subprocess.run(  # this interpreter, a fixed program
        [sys.executable, "-c", _PROBE],
        cwd=tmp_path,
        env={**clean, **env},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


class TestTheFileLoaded:
    def test_a_path_is_that_file(self, tmp_path: Path) -> None:
        chosen = tmp_path / "chosen.env"
        chosen.write_text("WACTORZ_ENV_FILE_PROBE=from-the-chosen-file\n", encoding="utf-8")

        result = _run(tmp_path, WACTORZ_ENV_FILE=str(chosen))

        assert result.stdout.strip() == "from-the-chosen-file", result.stderr

    def test_a_path_that_is_not_there_is_said(self, tmp_path: Path) -> None:
        result = _run(tmp_path, WACTORZ_ENV_FILE=str(tmp_path / "missing.env"))

        assert "MissingEnvFileWarning" in result.stderr
        assert "no .env was loaded" in result.stderr
        assert result.stdout.strip() == "<unset>"

    def test_real_variables_still_win(self, tmp_path: Path) -> None:
        chosen = tmp_path / "chosen.env"
        chosen.write_text("WACTORZ_ENV_FILE_PROBE=from-the-file\n", encoding="utf-8")

        result = _run(tmp_path, WACTORZ_ENV_FILE=str(chosen), WACTORZ_ENV_FILE_PROBE="real")

        assert result.stdout.strip() == "real", result.stderr


class TestWhichFile:
    def test_empty_is_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WACTORZ_ENV_FILE", "")

        assert config.env_file_to_load() is None

    def test_a_path_is_taken_as_given(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("WACTORZ_ENV_FILE", str(tmp_path / "x.env"))

        assert config.env_file_to_load() == tmp_path / "x.env"

    def test_unset_searches_as_before(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("WACTORZ_ENV_FILE", raising=False)
        monkeypatch.setattr(config, "find_dotenv", lambda: "/somewhere/.env")
        monkeypatch.setattr(Path, "exists", lambda self: False)

        assert config.env_file_to_load() == Path("/somewhere/.env")
