# SPDX-License-Identifier: Apache-2.0
"""The programs generated agents have run, for the dashboard's Code view.

``GET /api/code-versions`` lists every agent main keeps a program for, with the
version it runs. ``GET /api/actors/{actor_id}/code-versions`` gives one agent's
history: every kept version with its program, where it came from, the error
that led to it and how it went, and the ``active`` pointer -- the shape a
stored model's history has (`wactorz.core.code_versions`). The rest put a
version in place, as ``/agents rollback`` does in the chat, recorded as made
``by`` the dashboard:

- ``POST /api/actors/{actor_id}/code-versions/{version}/deploy``;
- ``POST /api/actors/{actor_id}/code-versions/rollback``: back to the version
  the pointer last left.

Each takes an optional ``reason``, and ``keep_state`` (true unless said):
whether the agent goes on with what it holds, its program swapped where it
runs, or starts again on the version with only what it persisted. An agent on
a node always starts again. ``actor_id`` is the agent's id, or a name
(``name@node`` where the name is kept in more than one place). A version that
is not kept is a 404, a move that would change nothing or has nowhere to go a
409. A deploy that was saved but did not reach the agent -- its node is away,
or the spawn was refused -- answers 200 with ``deployed`` false and says why.

Every route is under ``/api/``, behind the same key and session check as the
rest of the API: these return programs, which say what the agents do and
may hold what was written into them.
"""

from typing import Any

from aiohttp import web

from ..agents.lookup import find_main_actor
from ..agents.main.addresses import registered_agent
from ..agents.main.code_versions import CodeVersions, program_of
from ..core.code_versions import (
    CodeVersionConflictError,
    CodeVersionError,
    CodeVersionNotFoundError,
)
from . import runtime

#: Who a deploy made here is recorded as made by.
BY = "dashboard"

#: The longest reason kept with a deploy.
MAX_REASON_CHARS = 500


def _main() -> Any:
    return find_main_actor(runtime.registry) if runtime.registry is not None else None


def _versions(main: Any) -> CodeVersions | None:
    versions = getattr(main, "code_versions", None)
    return versions if isinstance(versions, CodeVersions) else None


def _entry(main: Any, wanted: str) -> dict[str, Any] | web.Response:
    """The registry entry ``wanted`` names, by id or by name, or the 404 for none."""
    registry = main._get_spawn_registry()
    entry = registry.by_id(wanted)
    if entry is None:
        named, refusal = registered_agent(main, wanted)
        if refusal:
            return web.json_response({"error": refusal}, status=404)
        entry = named.entry
    if entry is None or not program_of(entry):
        return web.json_response(
            {"error": f"main keeps no program for {wanted!r}: only a generated agent has one"},
            status=404,
        )
    return entry


def _detail(versions: CodeVersions, main: Any, entry: dict[str, Any]) -> dict[str, Any]:
    """One agent's history, every version with its program, for the dashboard."""
    history = versions.history(entry)
    described = history.describe()
    by_number = {v.version: v.code for v in history.versions}
    for version in described["versions"]:
        version["code"] = by_number[version["version"]]
    return {
        "agent": {
            "actorId": entry["actor_id"],
            "name": entry["name"],
            "node": str(entry.get("node") or ""),
            "stopped": main._get_spawn_registry().is_stopped(entry["actor_id"]),
            "description": str(entry.get("description") or ""),
        },
        **described,
    }


async def _asked(request: web.Request) -> tuple[str | None, bool] | web.Response:
    """The reason the body gives (None for none) and whether the agent keeps its state.

    ``keep_state`` defaults to true: the agent goes on with what it holds. Or
    the 400 for a body that is not one.
    """
    if not request.can_read_body:
        return None, True
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"error": "the body is not JSON"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "the body is a JSON object"}, status=400)
    reason = body.get("reason")
    if reason is not None and not isinstance(reason, str):
        return web.json_response({"error": "a reason is text"}, status=400)
    keep_state = body.get("keep_state", True)
    if not isinstance(keep_state, bool):
        return web.json_response({"error": "keep_state is true or false"}, status=400)
    return ((reason or "").strip()[:MAX_REASON_CHARS] or None), keep_state


def _refusal(exc: CodeVersionError) -> web.Response:
    if isinstance(exc, CodeVersionNotFoundError):
        status = 404
    elif isinstance(exc, CodeVersionConflictError):
        status = 409
    else:
        status = 400
    return web.json_response({"error": str(exc)}, status=status)


def _unavailable() -> web.Response:
    return web.json_response({"error": "main is not running here"}, status=503)


async def listing_handler(_request: web.Request) -> web.Response:
    """Every agent main keeps a program for, with the version it runs."""
    versions = _versions(_main())
    if versions is None:
        return _unavailable()
    return web.json_response({"agents": versions.listing()})


async def history_handler(request: web.Request) -> web.Response:
    """One agent's kept versions, with their programs, and the one it runs."""
    main = _main()
    versions = _versions(main)
    if versions is None:
        return _unavailable()
    entry = _entry(main, request.match_info["actor_id"])
    if isinstance(entry, web.Response):
        return entry
    return web.json_response(_detail(versions, main, entry))


async def _move(request: web.Request, version: int | None) -> web.Response:
    """Deploy ``version`` of the agent the path names, or roll back for None."""
    main = _main()
    versions = _versions(main)
    if versions is None:
        return _unavailable()
    entry = _entry(main, request.match_info["actor_id"])
    if isinstance(entry, web.Response):
        return entry
    asked = await _asked(request)
    if isinstance(asked, web.Response):
        return asked
    reason, keep_state = asked
    try:
        if version is None:
            outcome = await versions.rollback(entry, by=BY, reason=reason, keep_state=keep_state)
        else:
            outcome = await versions.deploy(
                entry, version, by=BY, reason=reason, keep_state=keep_state
            )
    except CodeVersionError as exc:
        return _refusal(exc)
    kept = main._get_spawn_registry().by_id(entry["actor_id"]) or entry
    return web.json_response(
        {"deployed": outcome.sent, "message": outcome.message, **_detail(versions, main, kept)}
    )


async def deploy_handler(request: web.Request) -> web.Response:
    """Put the agent on the version the path names."""
    raw = request.match_info["version"]
    if not raw.isdigit() or int(raw) < 1:
        return web.json_response({"error": "name the version, a number from 1"}, status=400)
    return await _move(request, int(raw))


async def rollback_handler(request: web.Request) -> web.Response:
    """Put the agent back on the version it last left."""
    return await _move(request, None)
