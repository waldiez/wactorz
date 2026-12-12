# SPDX-License-Identifier: Apache-2.0
"""A broker's folder belongs to one install, and no other install writes into it.

Two installs that share a folder -- a throwaway test run given the real install's
`.env`, say -- would each write their own certificate and passwords there, and
the broker would serve whichever came last: a certificate from a CA nothing else
trusts, and passwords no deployed node holds. These pin who may write, on every
path that writes: the server's start, `python -m wactorz.broker_certificates
--export` (compose and the add-ons), and the take-over that settles a folder
the guard cannot tell.
"""

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from wactorz import broker_certificates, broker_files, config
from wactorz.config import DeployTarget
from wactorz.core import broker_accounts, broker_folder, broker_tls, node_signing
from wactorz.core.mqtt_tls import CA_FILE, generated_ca_path


@pytest.fixture(autouse=True)
def _fresh_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Each test starts as an install of its own: its own state directory and secret."""
    return _become(monkeypatch, tmp_path / "first")


def _become(monkeypatch: pytest.MonkeyPatch, state: Path) -> Path:
    """Act as the install whose state is ``state``, as a second machine would be."""
    monkeypatch.setenv("WACTORZ_STATE_DIR", str(state))
    monkeypatch.setattr(node_signing, "_secret", None)
    return state


def _write_as_this_install(folder: Path, nodes: tuple[str, ...] = ("rpi",)) -> None:
    """What this install's server leaves in a folder written before markers."""
    files = broker_tls.ensure(["mosquitto"])
    broker_tls.export(
        files,
        folder,
        cert_name=broker_tls.BROKER_CERT_FILE,
        key_name=broker_tls.BROKER_KEY_FILE,
        ca_name=CA_FILE,
    )
    broker_accounts.write_files(folder, nodes)


def _snapshot(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(folder.iterdir())}


def _claim(folder: Path) -> broker_folder.Refusal | None:
    return broker_folder.claim(folder, generated_ca_path())


class TestTheMarker:
    def test_an_empty_folder_is_claimed(self, tmp_path: Path) -> None:
        folder = tmp_path / "broker"

        assert _claim(folder) is None

        marker = (folder / broker_folder.MARKER_FILE).read_text(encoding="utf-8")
        assert marker.strip() == broker_folder.install_id()

    def test_the_install_that_claimed_it_may_write_again(self, tmp_path: Path) -> None:
        folder = tmp_path / "broker"
        assert _claim(folder) is None

        assert _claim(folder) is None

    def test_another_install_may_not(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        folder = tmp_path / "broker"
        assert _claim(folder) is None
        _become(monkeypatch, tmp_path / "second")

        refusal = _claim(folder)

        assert refusal is not None
        assert "belongs to another Wactorz install" in refusal.message()
        assert "--take-over --export" in refusal.message()

    def test_the_id_says_nothing_about_the_secret(self) -> None:
        identity = broker_folder.install_id()

        assert identity not in node_signing.node_key("")
        assert identity != broker_accounts.password("")

    def test_two_starts_at_once_leave_it_to_the_first(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The second start found the folder empty, and the first created the
        # marker before the second could: the exclusive create is what decides.
        folder = tmp_path / "broker"
        folder.mkdir()
        _become(monkeypatch, tmp_path / "second")
        (folder / broker_folder.MARKER_FILE).write_text(
            f"{broker_folder.install_id()}\n", encoding="utf-8"
        )
        _become(monkeypatch, tmp_path / "first")
        original_exists = Path.exists
        monkeypatch.setattr(
            Path,
            "exists",
            lambda self: False if self.name == broker_folder.MARKER_FILE else original_exists(self),
        )

        refusal = _claim(folder)

        assert refusal is not None
        assert "belongs to another Wactorz install" in refusal.reason


class TestAFolderWrittenBeforeMarkers:
    def test_this_installs_files_are_adopted(self, tmp_path: Path) -> None:
        folder = tmp_path / "broker"
        _write_as_this_install(folder)

        assert _claim(folder) is None
        assert (folder / broker_folder.MARKER_FILE).exists()

    def test_a_node_added_since_does_not_make_it_look_foreign(self, tmp_path: Path) -> None:
        # Checked line by line, not against today's node list.
        folder = tmp_path / "broker"
        _write_as_this_install(folder, nodes=("rpi-kitchen",))

        assert _claim(folder) is None

    def test_another_installs_files_are_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "broker"
        _write_as_this_install(folder)
        _become(monkeypatch, tmp_path / "second")
        broker_tls.ensure(["mosquitto"])

        refusal = _claim(folder)

        assert refusal is not None
        assert "from another Wactorz install" in refusal.reason
        assert not (folder / broker_folder.MARKER_FILE).exists()

    def test_passwords_alone_decide_it_when_there_is_no_certificate(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "broker"
        broker_accounts.write_files(folder, ["rpi"])
        assert _claim(folder) is None

        other = tmp_path / "other"
        broker_accounts.write_files(other, ["rpi"])
        _become(monkeypatch, tmp_path / "second")
        refusal = _claim(other)
        assert refusal is not None
        assert broker_accounts.PASSWORD_FILE in refusal.reason

    def test_a_certificate_with_another_installs_passwords_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "broker"
        _write_as_this_install(folder)
        _become(monkeypatch, tmp_path / "second")
        broker_accounts.write_files(folder, ["rpi"])
        _become(monkeypatch, tmp_path / "first")

        refusal = _claim(folder)

        assert refusal is not None
        assert refusal.reason.count(broker_accounts.PASSWORD_FILE) == 1
        assert broker_tls.BROKER_CERT_FILE not in refusal.reason

    def test_a_certificate_with_no_ca_here_is_not_this_installs(self, tmp_path: Path) -> None:
        # With TLS off this install has no CA, so no certificate is its own.
        folder = tmp_path / "broker"
        _write_as_this_install(folder)
        generated_ca_path().unlink()

        refusal = _claim(folder)

        assert refusal is not None
        assert broker_tls.BROKER_CERT_FILE in refusal.reason

    @pytest.mark.parametrize(
        ("name", "content"),
        [
            (broker_accounts.ACL_FILE, "pattern readwrite #\n"),
            (broker_accounts.PASSWORD_FILE, ""),
            (broker_tls.BROKER_KEY_FILE, "a key with no certificate\n"),
        ],
    )
    def test_nothing_that_proves_anything_is_refused(
        self, tmp_path: Path, name: str, content: str
    ) -> None:
        folder = tmp_path / "broker"
        folder.mkdir()
        (folder / name).write_text(content, encoding="utf-8")

        refusal = _claim(folder)

        assert refusal is not None
        assert "nothing that shows which install wrote them" in refusal.reason

    @pytest.mark.parametrize(
        ("name", "content"),
        [
            (broker_accounts.PASSWORD_FILE, "no separator here\n"),
            (broker_tls.BROKER_CERT_FILE, "not a certificate\n"),
        ],
    )
    def test_what_cannot_be_read_is_refused_even_beside_proof(
        self, tmp_path: Path, name: str, content: str
    ) -> None:
        folder = tmp_path / "broker"
        _write_as_this_install(folder)
        (folder / name).write_text(content, encoding="utf-8")

        refusal = _claim(folder)

        assert refusal is not None
        assert "cannot be read" in refusal.reason


class TestTheLock:
    def test_a_second_writer_waits_and_then_gives_up(self, tmp_path: Path) -> None:
        folder = tmp_path / "broker"
        with broker_folder.locked(folder):
            with pytest.raises(broker_folder.FolderBusyError) as raised:
                with broker_folder.locked(folder, wait_s=0.2):
                    pass

        assert isinstance(raised.value, TimeoutError)
        assert "nothing was written there" in str(raised.value)

    def test_it_is_free_again_once_released(self, tmp_path: Path) -> None:
        folder = tmp_path / "broker"
        with broker_folder.locked(folder):
            pass

        with broker_folder.locked(folder, wait_s=0.2):
            pass


class TestFilesUnderOtherNames:
    """An export may name the broker's files as another broker expects them."""

    NAMES = broker_folder.FileNames(cert="server.pem", key="server.key", ca="trust.pem")

    def _export(self, folder: Path) -> None:
        files = broker_tls.ensure(["mosquitto"])
        broker_tls.export(
            files, folder, cert_name=self.NAMES.cert, key_name=self.NAMES.key, ca_name=self.NAMES.ca
        )

    def test_another_installs_files_under_those_names_are_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "broker"
        self._export(folder)
        _become(monkeypatch, tmp_path / "second")
        broker_tls.ensure(["mosquitto"])

        refusal = broker_folder.claim(folder, generated_ca_path(), names=self.NAMES)

        assert refusal is not None
        assert "server.pem" in refusal.reason
        assert "trust.pem" in refusal.reason

    def test_this_installs_are_adopted(self, tmp_path: Path) -> None:
        folder = tmp_path / "broker"
        self._export(folder)

        assert broker_folder.claim(folder, generated_ca_path(), names=self.NAMES) is None

    def test_files_under_the_usual_names_still_count(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "broker"
        _write_as_this_install(folder)
        _become(monkeypatch, tmp_path / "second")
        broker_tls.ensure(["mosquitto"])

        refusal = broker_folder.claim(folder, generated_ca_path(), names=self.NAMES)

        assert refusal is not None
        assert broker_tls.BROKER_CERT_FILE in refusal.reason


class TestTakingOver:
    def test_a_refused_folder_becomes_this_installs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "broker"
        assert _claim(folder) is None
        _become(monkeypatch, tmp_path / "second")
        assert _claim(folder) is not None

        broker_folder.take_over(folder)

        assert _claim(folder) is None


def _configure(monkeypatch: pytest.MonkeyPatch, **fields: Any) -> None:
    patched = replace(config.CONFIG, **fields)
    monkeypatch.setattr(config, "CONFIG", patched)
    monkeypatch.setattr(broker_files, "CONFIG", patched)
    monkeypatch.setattr(broker_certificates, "CONFIG", patched)


class TestTheServersStart:
    def _settings(self, folder: Path) -> dict[str, Any]:
        return {
            "node_accounts": True,
            "mqtt_tls": "1",
            "mqtt_tls_ca": "",
            "mqtt_broker_dir": str(folder),
            "deploy_targets": (DeployTarget(name="rpi"),),
        }

    def test_it_writes_the_ca_beside_the_certificate(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "broker"
        _configure(monkeypatch, **self._settings(folder))

        assert broker_files.prepare_broker_files() == ""

        assert (folder / CA_FILE).read_bytes() == generated_ca_path().read_bytes()
        assert (folder / broker_folder.MARKER_FILE).exists()

    def test_another_installs_folder_is_left_as_it_was(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        folder = tmp_path / "broker"
        _configure(monkeypatch, **self._settings(folder))
        assert broker_files.prepare_broker_files() == ""
        before = _snapshot(folder)
        _become(monkeypatch, tmp_path / "second")

        with caplog.at_level(logging.WARNING, logger=broker_files.__name__):
            # The server still starts: its own connection does not need the folder.
            assert broker_files.prepare_broker_files() == ""

        assert _snapshot(folder) == before
        assert "belongs to another Wactorz install" in caplog.text
        assert caplog.text.count("[mqtt-broker]") == 1

    def test_while_another_writer_holds_the_folder_it_writes_nothing(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # compose's certificate step holds the lock while its copy of the folder is out.
        folder = tmp_path / "broker"
        _configure(monkeypatch, **self._settings(folder))
        monkeypatch.setattr(broker_folder, "LOCK_WAIT_S", 0.2)

        with broker_folder.locked(folder):
            with caplog.at_level(logging.WARNING, logger=broker_files.__name__):
                assert broker_files.prepare_broker_files() == ""

        assert sorted(path.name for path in folder.iterdir()) == [broker_folder.LOCK_FILE]
        assert "nothing was written there" in caplog.text

    def test_with_nothing_to_write_the_folder_is_not_touched(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "broker"
        _configure(
            monkeypatch, **{**self._settings(folder), "node_accounts": False, "mqtt_tls": "0"}
        )

        assert broker_files.prepare_broker_files() == ""

        assert not folder.exists()


class TestTheExportCommand:
    def _run(self, tmp_path: Path, folder: Path, *extra: str) -> int:
        return broker_certificates.main(
            ["--dir", str(tmp_path / "tls"), "--export", str(folder), "--ca-name", CA_FILE, *extra]
        )

    def test_it_exports_into_a_folder_it_claims(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "broker"
        _configure(monkeypatch, node_accounts=True, deploy_targets=(DeployTarget(name="rpi"),))

        assert self._run(tmp_path, folder) == 0

        for name in broker_folder.GUARDED_FILES:
            assert (folder / name).exists(), name

    def test_another_installs_folder_is_refused_and_left_alone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "broker"
        _configure(monkeypatch, node_accounts=True, deploy_targets=(DeployTarget(name="rpi"),))
        assert self._run(tmp_path, folder) == 0
        before = _snapshot(folder)
        _become(monkeypatch, tmp_path / "second")

        assert self._run(tmp_path / "second", folder) == broker_certificates.REFUSED

        assert _snapshot(folder) == before

    def test_the_server_and_the_command_agree_on_one_install(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # compose's mqtt-certs and a server run on the host share a folder and a state.
        folder = tmp_path / "broker"
        _configure(
            monkeypatch,
            node_accounts=True,
            mqtt_tls="1",
            mqtt_tls_ca="",
            mqtt_broker_dir=str(folder),
            deploy_targets=(DeployTarget(name="rpi"),),
        )
        assert broker_certificates.main(["--export", str(folder), "--ca-name", CA_FILE]) == 0

        assert broker_files.prepare_broker_files() == ""
        assert _claim(folder) is None

    def test_take_over_replaces_another_installs_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "broker"
        _configure(monkeypatch, node_accounts=True, deploy_targets=(DeployTarget(name="rpi"),))
        assert self._run(tmp_path, folder) == 0
        _become(monkeypatch, tmp_path / "second")

        assert self._run(tmp_path / "second", folder, "--take-over") == 0

        ca = (tmp_path / "second" / "tls" / CA_FILE).read_bytes()
        assert (folder / CA_FILE).read_bytes() == ca
        assert _claim(folder) is None

    def test_a_copy_is_named_as_the_folder_it_stands_for(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        # compose's certificate step works on a copy in /tmp: a refusal naming that
        # path, or suggesting it to --export, would send its owner somewhere useless.
        folder = tmp_path / "broker"
        _configure(monkeypatch, node_accounts=True, deploy_targets=(DeployTarget(name="rpi"),))
        assert self._run(tmp_path, folder) == 0
        _become(monkeypatch, tmp_path / "second")

        with caplog.at_level(logging.WARNING, logger=broker_certificates.__name__):
            status = self._run(tmp_path / "second", folder, "--shown-as", "the broker's folder")

        assert status == broker_certificates.REFUSED
        assert "The broker's folder belongs to another Wactorz install" in caplog.text
        assert "--export <folder>" in caplog.text
        assert str(folder) not in caplog.text

    def test_custom_names_are_weighed_when_adopting(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "broker"
        names = ["--cert-name", "server.pem", "--key-name", "server.key", "--ca-name", "trust.pem"]
        _configure(monkeypatch, node_accounts=False)
        assert self._run(tmp_path, folder, *names) == 0
        (folder / broker_folder.MARKER_FILE).unlink()  # as written before markers
        assert not any((folder / name).exists() for name in broker_folder.GUARDED_FILES)
        _become(monkeypatch, tmp_path / "second")

        assert self._run(tmp_path / "second", folder, *names) == broker_certificates.REFUSED

    def test_take_over_without_a_folder_is_refused(self) -> None:
        with pytest.raises(SystemExit):
            broker_certificates.main(["--take-over"])
