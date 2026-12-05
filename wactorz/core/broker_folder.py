# SPDX-License-Identifier: Apache-2.0
"""Which install a broker's folder belongs to, so no other install writes into it.

A broker Wactorz provides reads its certificate, the CA, the node accounts and
their access list from one folder. Those files belong together: the certificate
is issued by one install's CA, and the passwords are derived from that install's
secret. A second install writing into the same folder replaces them with its own,
and the broker then serves a certificate nothing trusts and refuses every node.
Two installs can come to share a folder innocently -- a test run started with a
copy of the real install's ``.env``, say -- so the folder says whose it is.

It does so with a marker file holding an id derived from the install's node
signing secret, under a context of its own (`node_signing.derive`). The secret
exists with TLS off and outlives a CA that is minted again, and the id says
nothing about the secret.

What an install may do with a folder:

- **Its own marker:** write.
- **Another install's marker:** write nothing.
- **No marker and none of the broker's files:** claim it. The marker is created
  exclusively, so of two installs starting at once only one gets it.
- **No marker but the broker's files** (any folder written before markers): adopt
  it only when what is there proves it is this install's, and refuse otherwise.
  Every line of the password file has to be what this install derives for that
  account, checked line by line so a node added or removed since does not make
  the folder look foreign; the certificate has to be issued by this install's
  CA, and the CA has to be this install's. One artifact that is another's, one
  that cannot be read, or nothing that proves anything, refuses it.

A refused folder is taken over on purpose (`take_over`), never by guessing.

Deciding and writing are one step, under a lock on a file in the folder
(`locked`): without it, two writers could both find the folder empty, or one could
write between another's claim and its writes. compose's certificate step works on
a copy of the folder and takes the same lock on the real one, with ``flock``,
for as long as the copy is out.
"""

import logging
import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from cryptography import x509

from . import broker_accounts, broker_tls
from .mqtt_tls import CA_FILE
from .node_signing import derive

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

logger: logging.Logger = logging.getLogger(__name__)

#: The marker, inside the folder. Hidden, so a listing shows the broker's files.
MARKER_FILE = ".wactorz-install"

#: The file every writer locks while it decides and writes; see `locked`.
LOCK_FILE = ".wactorz-lock"

#: How long a writer waits for another to finish. compose's certificate step holds
#: the lock for as long as one run of a Python process takes; this is generous.
LOCK_WAIT_S = 30.0

_LOCK_POLL_S = 0.1

#: The files the marker guards under their usual names: everything an install
#: writes into the folder. An export under other names guards those as well.
GUARDED_FILES = (
    broker_tls.BROKER_CERT_FILE,
    broker_tls.BROKER_KEY_FILE,
    CA_FILE,
    broker_accounts.PASSWORD_FILE,
    broker_accounts.ACL_FILE,
)

#: Binds the id to this use; see `derive`.
_CONTEXT = b"wactorz-broker-folder-v1:"

#: How the take-over is asked for, quoted in every refusal.
TAKE_OVER_HINT = (
    "If the folder is this install's -- its state directory was reset or moved -- take "
    "it over: python -m wactorz.broker_certificates --take-over --export {folder} "
    "(under docker compose: docker compose run --rm -e MQTT_CERTS_TAKE_OVER=1 mqtt-certs)."
)


class FolderBusyError(TimeoutError):
    """Another writer held the folder's lock for longer than a writer waits."""

    def __init__(self, folder: Path, waited_s: float) -> None:
        super().__init__(
            f"Another writer held {folder} for {waited_s:g}s; nothing was written there this time."
        )


@dataclass(frozen=True)
class FileNames:
    """What the broker's certificate, its key and the CA are called in the folder.

    ``ca`` empty means the CA is not written there.
    """

    cert: str = broker_tls.BROKER_CERT_FILE
    key: str = broker_tls.BROKER_KEY_FILE
    ca: str = CA_FILE


class _Kind(Enum):
    CERT = "cert"
    KEY = "key"
    CA = "ca"
    PASSWORDS = "passwords"
    ACL = "acl"


class _Verdict(Enum):
    OURS = "ours"
    ANOTHERS = "another install's"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class Refusal:
    """Why an install may not write into a folder."""

    reason: str
    #: What the take-over command is given: the folder's path, or a placeholder
    #: where the path this process sees is not the one its owner would type.
    export_as: str

    def message(self) -> str:
        """The reason, with how to take the folder over."""
        sentence = self.reason[:1].upper() + self.reason[1:]
        return f"{sentence} {TAKE_OVER_HINT.format(folder=self.export_as)}"


def install_id() -> str:
    """This install's id in a folder's marker."""
    return derive(_CONTEXT, "").hex()


@contextmanager
def locked(folder: Path, wait_s: float | None = None) -> Iterator[None]:
    """Hold ``folder``'s lock, so no other writer decides or writes while this one does.

    Waits up to ``wait_s`` (`LOCK_WAIT_S` unless given) for another writer, by polling, then raises
    `FolderBusyError` (a ``TimeoutError``). The wait blocks the thread: the server
    takes the lock at startup, before anything else runs. Creates the folder if it
    is not there. Raises ``OSError`` when the lock file cannot be opened.
    """
    folder.mkdir(parents=True, exist_ok=True)
    # Read-only is enough to lock on POSIX, and lets a writer that does not own
    # the file -- compose's root creates it -- still wait its turn.
    mode = os.O_RDWR if sys.platform == "win32" else os.O_RDONLY
    fd = os.open(folder / LOCK_FILE, mode | os.O_CREAT, 0o644)
    try:
        wait = LOCK_WAIT_S if wait_s is None else wait_s
        deadline = time.monotonic() + wait
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                raise FolderBusyError(folder, wait)
            time.sleep(_LOCK_POLL_S)
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


def claim(
    folder: Path, ca: Path, shown_as: str = "", names: FileNames | None = None
) -> Refusal | None:
    """Make ``folder`` this install's if it may be; why not, or None.

    Call it under `locked`, and write under the same hold. ``ca`` is this
    install's CA certificate, which may not exist: with TLS off there is none, and
    then a certificate in the folder cannot be this install's. ``shown_as`` names
    the folder in what is said, for a caller working on a copy of it -- compose's
    certificate step does. ``names`` are the names this caller writes the broker's
    files under; files under the usual names are weighed as well. Creates the
    folder if it is not there. Raises ``OSError`` when the folder or its marker
    cannot be read or written.
    """
    where = _Where(shown_as or str(folder), "<folder>" if shown_as else str(folder))
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / MARKER_FILE
    if marker.exists():
        return _check_marker(folder, where)
    kinds = _guarded(names or FileNames())
    present = {name: kind for name, kind in kinds.items() if (folder / name).exists()}
    if present:
        refusal = _adoption_refusal(folder, present, ca, where)
        if refusal:
            return refusal
    if not _create_marker(marker):
        # Another start created it between the look and the claim.
        return _check_marker(folder, where)
    if present:
        logger.info("[mqtt-broker] Adopted %s: what it holds is this install's.", where.shown)
    return None


def take_over(folder: Path, shown_as: str = "") -> None:
    """Mark ``folder`` as this install's whatever it held, for the next write to replace."""
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / MARKER_FILE
    staging = folder / f"{MARKER_FILE}.tmp"
    staging.write_text(f"{install_id()}\n", encoding="utf-8")
    staging.replace(marker)
    logger.warning("[mqtt-broker] Took over %s for this install.", shown_as or folder)


def _guarded(names: FileNames) -> dict[str, _Kind]:
    """Every file the marker guards, by name, for a writer using ``names``."""
    kinds: dict[str, _Kind] = {}
    for chosen in (FileNames(), names):
        kinds[chosen.cert] = _Kind.CERT
        kinds[chosen.key] = _Kind.KEY
        if chosen.ca:
            kinds[chosen.ca] = _Kind.CA
    kinds[broker_accounts.PASSWORD_FILE] = _Kind.PASSWORDS
    kinds[broker_accounts.ACL_FILE] = _Kind.ACL
    return kinds


def _try_lock(fd: int) -> bool:
    if sys.platform == "win32":
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _unlock(fd: int) -> None:
    if sys.platform == "win32":
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)


@dataclass(frozen=True)
class _Where:
    """How a folder is named in a refusal, and in the take-over command it suggests."""

    shown: str
    export_as: str


def _check_marker(folder: Path, where: _Where) -> Refusal | None:
    held = (folder / MARKER_FILE).read_text(encoding="utf-8").strip()
    if held == install_id():
        return None
    return Refusal(
        f"{where.shown} belongs to another Wactorz install (its {MARKER_FILE} names "
        "another), so this one writes nothing there.",
        where.export_as,
    )


def _create_marker(marker: Path) -> bool:
    """Create the marker unless it exists; whether this call created it."""
    try:
        fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(f"{install_id()}\n")
    return True


def _adoption_refusal(
    folder: Path, present: dict[str, _Kind], ca: Path, where: _Where
) -> Refusal | None:
    """Why a folder with the broker's files and no marker is not adopted, or None."""
    verdicts = {
        name: verdict
        for name, kind in present.items()
        if (verdict := _verdict(folder / name, kind, ca)) is not None
    }
    anothers = sorted(name for name, v in verdicts.items() if v is _Verdict.ANOTHERS)
    unreadable = sorted(name for name, v in verdicts.items() if v is _Verdict.UNREADABLE)
    if anothers:
        reason = (
            f"{where.shown} holds {', '.join(anothers)} from another Wactorz install, so this one "
            "writes nothing there."
        )
    elif unreadable:
        reason = (
            f"{where.shown} holds {', '.join(unreadable)}, which cannot be read, so whose the "
            "folder is cannot be told and this install writes nothing there."
        )
    elif not verdicts:
        reason = (
            f"{where.shown} holds {', '.join(present)} and nothing that shows which install wrote "
            "them, so this one writes nothing there."
        )
    else:
        return None
    return Refusal(reason, where.export_as)


def _verdict(path: Path, kind: _Kind, ca: Path) -> _Verdict | None:
    """What ``path`` says about whose the folder is; None when it says nothing."""
    if kind is _Kind.PASSWORDS:
        return _passwords_verdict(path)
    if kind is _Kind.CERT:
        return _certificate_verdict(path, ca)
    if kind is _Kind.CA:
        return _ca_verdict(path, ca)
    # The key proves nothing without its certificate, and the access list holds
    # no secret: anyone could have written the same one.
    return None


def _passwords_verdict(path: Path) -> _Verdict | None:
    try:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, UnicodeDecodeError):
        return _Verdict.UNREADABLE
    if not lines:
        return None
    for line in lines:
        account, separator, _ = line.partition(":")
        if not separator or broker_accounts.name_error(account):
            return _Verdict.UNREADABLE
        if line != broker_accounts.password_line(account):
            return _Verdict.ANOTHERS
    return _Verdict.OURS


def _certificate_verdict(path: Path, ca: Path) -> _Verdict:
    try:
        cert = x509.load_pem_x509_certificate(path.read_bytes())
    except (OSError, ValueError):
        return _Verdict.UNREADABLE
    try:
        ca_cert = x509.load_pem_x509_certificate(ca.read_bytes())
    except (OSError, ValueError):
        # No CA of this install's issued it, as there is none to have done so.
        return _Verdict.ANOTHERS
    return _Verdict.OURS if broker_tls.issued_by(cert, ca_cert) else _Verdict.ANOTHERS


def _ca_verdict(path: Path, ca: Path) -> _Verdict:
    try:
        held = path.read_bytes()
    except OSError:
        return _Verdict.UNREADABLE
    try:
        ours = ca.read_bytes()
    except OSError:
        return _Verdict.ANOTHERS
    return _Verdict.OURS if held == ours else _Verdict.ANOTHERS
