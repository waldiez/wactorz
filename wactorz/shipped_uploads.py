# SPDX-License-Identifier: Apache-2.0
"""Chat uploads a task names, carried to the node its agent runs on.

A file attached in the dashboard is stored on main, and an agent reads it by its
id (see `wactorz.documents`). An agent on a node looks the id up on its own
disk, where the file is not. So when main sends such an agent a task naming an
upload by ``file_id``, it sends the file too:

- the task carries, under :data:`TASK_KEY`, each named upload's SHA-256, size,
  name and type;
- the bytes follow as a blob, on the node's blob topic (`wactorz.core.blob_transfer`);
- the node waits for them before the agent sees the task, puts each file where
  its id resolves on the node, and only then runs the agent.

The hash is what the node trusts, as for any blob: a file is used only when its
bytes hash to what the task names, and the task comes from main. A node keeps
a copy for as long after a task last named it as main keeps an upload no chat
turn names (`wactorz.web.uploads.UNSENT_GRACE_S`), and sweeps at start and
every hour after (`NodeRunner._sweep_loop`); main keeps the original.

Both halves are here, so the shape of an entry is written once: main builds
entries with :func:`describe`, a node reads them with :func:`entries` and puts
them in place with :func:`place`. The functions that touch the disk are
synchronous; callers run them through ``asyncio.to_thread``.
"""

import contextlib
import hashlib
import json
import os
import re
import shutil
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from .web import uploads

#: The key of a task that names the uploads sent with it.
TASK_KEY = "_uploads"

#: The key a task names an upload by, at its top level or in its ``payload``.
FILE_ID_KEY = "file_id"

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_READ_BYTES = 1 << 20


class UploadsMisnamed(ValueError):
    """A task's uploads, as a node received them, are not in the shape main sends."""

    def __init__(self) -> None:
        super().__init__("the uploads sent with it are not named properly")


class UploadsNotPlaced(OSError):
    """A file that arrived could not be put where its id resolves."""

    def __init__(self, file_id: str) -> None:
        super().__init__(f"upload {file_id} arrived but could not be kept on this node")


def named_ids(task: Mapping[str, Any]) -> list[str]:
    """The upload ids ``task`` names by ``file_id``, at its top level or in its ``payload``.

    Only a value with the shape of an upload id counts; whether main holds it is
    for :func:`describe` to say.
    """
    found: list[str] = []
    for where in (task, task.get("payload")):
        if not isinstance(where, Mapping):
            continue
        value = where.get(FILE_ID_KEY)
        if isinstance(value, str) and uploads.is_id(value) and value not in found:
            found.append(value)
    return found


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while block := file.read(_READ_BYTES):
            digest.update(block)
    return digest.hexdigest()


def describe(file_ids: Iterable[str], state_dir: str | None = None) -> dict[str, dict[str, Any]]:
    """The entry a task carries for each of ``file_ids`` stored here, by id.

    An id with no file behind it is left out: the agent then says the upload
    is not there, as it would on main.
    """
    described: dict[str, dict[str, Any]] = {}
    directory = uploads.upload_dir(state_dir)
    for file_id in file_ids:
        path = directory / file_id
        if not uploads.is_id(file_id) or not path.is_file():
            continue
        stored = uploads.metadata(file_id, state_dir) or {}
        described[file_id] = {
            "sha256": _sha256_of(path),
            "size": path.stat().st_size,
            "name": str(stored.get("name") or file_id),
            "mime": str(stored.get("mime") or uploads.OPAQUE_TYPE),
        }
    return described


def path_of(file_id: str, state_dir: str | None = None) -> Path:
    """Where the upload ``file_id`` is stored."""
    return uploads.upload_dir(state_dir) / file_id


def _entry_is_whole(entry: Any) -> bool:
    return (
        isinstance(entry, Mapping)
        and isinstance(entry.get("sha256"), str)
        and bool(_SHA256.match(entry["sha256"]))
        and isinstance(entry.get("size"), int)
        and not isinstance(entry["size"], bool)
        and entry["size"] >= 0
    )


def entries(value: Any) -> dict[str, dict[str, Any]]:
    """The uploads a received task names under :data:`TASK_KEY`, by id.

    Raises :class:`UploadsMisnamed` for anything not in the shape :func:`describe`
    builds, so no part of a path or a hash comes from a malformed task.
    """
    if not isinstance(value, Mapping):
        raise UploadsMisnamed
    named: dict[str, dict[str, Any]] = {}
    for file_id, entry in value.items():
        if not isinstance(file_id, str) or not uploads.is_id(file_id) or not _entry_is_whole(entry):
            raise UploadsMisnamed
        named[file_id] = {
            "sha256": entry["sha256"],
            "size": entry["size"],
            "name": uploads.safe_name(str(entry.get("name") or file_id)),
            "mime": str(entry.get("mime") or uploads.OPAQUE_TYPE),
        }
    return named


def already_here(named: Mapping[str, Mapping[str, Any]], state_dir: str | None = None) -> set[str]:
    """The ids of ``named`` whose file is on this disk with the bytes it names.

    Each one found is touched, so the sweep counts its age from this use.
    """
    here: set[str] = set()
    for file_id, entry in named.items():
        path = path_of(file_id, state_dir)
        with contextlib.suppress(OSError):
            if path.is_file() and _sha256_of(path) == entry["sha256"]:
                os.utime(path)
                here.add(file_id)
    return here


def place(
    named: Mapping[str, Mapping[str, Any]],
    arrived: Mapping[str, Path],
    state_dir: str | None = None,
) -> None:
    """Put each upload of ``named`` that arrived, by hash in ``arrived``, where its id resolves.

    Copied rather than moved: two ids may name the same bytes, which arrive
    once, under their hash; the caller releases what arrived afterwards. Each
    copy is written under the staging name main uses and then renamed, so an
    interrupted copy never leaves a file the id resolves to. Its record is
    written beside it, as main writes one, so the file reads the same here as
    there. Another task naming the same upload may have taken what arrived
    first: a file already in place with the right bytes is kept.
    """
    for file_id, entry in named.items():
        source = arrived.get(entry["sha256"])
        if source is None:
            continue
        target = path_of(file_id, state_dir)
        staging = target.with_name(f".{file_id}.part")
        try:
            shutil.copyfile(source, staging)
            staging.replace(target)
        except FileNotFoundError:
            staging.unlink(missing_ok=True)
            if not already_here({file_id: entry}, state_dir):
                raise UploadsNotPlaced(file_id) from None
        record = {"name": entry["name"], "mime": entry["mime"], "size": entry["size"]}
        target.with_name(f"{file_id}.json").write_text(json.dumps(record), encoding="utf-8")


def sweep(keep: Iterable[str], state_dir: str | None = None) -> int:
    """Remove copies no task has named for a day, apart from ``keep``; how many went."""
    return uploads.sweep(set(keep), state_dir=state_dir)
