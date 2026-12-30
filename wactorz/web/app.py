# SPDX-License-Identifier: Apache-2.0
"""Composition root: build the aiohttp app, wire routes, run the server.

``build_app`` is the single place every route is registered, which makes the
monitor's HTTP surface readable in one screen. Extensions are wired in here too
(``setup_all``) — before the static catch-all, or ``/{path:.+}`` would shadow
their routes.
"""

import asyncio
import logging
import sys
from typing import NoReturn

from aiohttp import web
from aiohttp.typedefs import Handler

from .. import config
from ..config import CONFIG, MAX_REQUEST_BYTES
from ..core.paths import ensure_state_dir
from ..ext import PANELS, setup_all
from ..monitoring import http_metrics
from . import (
    answers,
    api_actors,
    api_code,
    api_commands,
    api_data,
    api_labels,
    api_log_capture,
    api_logs,
    api_models,
    api_provenance,
    api_reset,
    api_system,
    api_uploads,
    auth,
    chat,
    cost,
    db_writer,
    log_stream,
    login,
    metrics,
    metrics_history,
    mqtt,
    origins,
    panels,
    probes,
    questions,
    relay,
    runtime,
    sessions,
    static_site,
    wiring,
    ws,
)

Response = web.Response | web.FileResponse | web.StreamResponse

logger: logging.Logger = logging.getLogger(__name__)


# ── Startup preconditions ──────────────────────────────────────────────────
async def check_ws_port() -> bool:
    """Whether WS_PORT looks free.

    Advisory only. It binds and releases, so the answer is already stale by the
    time the real bind happens — the failure that matters is handled where the
    server actually starts. This exists to fail early with a clear message
    alongside the other preconditions, not to guarantee the port.
    """
    try:
        server = await asyncio.start_server(lambda r, w: None, CONFIG.bind_host, runtime.WS_PORT)
        server.close()
        await server.wait_closed()
    except OSError as exc:
        # The message is the whole story; a bind traceback adds nothing actionable.
        logger.error("[startup] Port %d already in use — %s", runtime.WS_PORT, exc)  # noqa: TRY400  # the message is the whole story; a bind traceback adds nothing
        return False
    else:
        return True


def build_app() -> web.Application:
    """Create the monitor app with every route registered.

    Kept separate from :func:`main` so the full HTTP surface is readable in
    one place, and so tests can build the real app without binding a port.
    """

    @web.middleware
    async def cors_middleware(request: web.Request, handler: Handler) -> Response:
        """Decide whether a browser somewhere else may act on this server.

        In middleware rather than per route: nearly every path below is
        registered twice, under `/api/x` and a bare `/x`, and a per-route
        decorator would guard whichever alias its author remembered.

        The probes are left alone: they change nothing and say only whether the
        process is up, and a load balancer or an orchestrator asks under a name
        of its own.
        """
        refusal = None if request.path in probes.PROBE_PATHS else origins.refuse(request)
        if refusal is not None:
            return refusal

        origin = origins.allowed_origin(request)
        if request.method == "OPTIONS":
            return web.Response(headers=origins.cors_headers(origin))
        response = await handler(request)
        try:
            response.headers.update(origins.cors_headers(origin))
        except Exception:
            logger.debug("[cors] Could not set headers for %s", origin, exc_info=True)
        return response

    # Read when `/metrics` is rendered, so it is the count at that moment.
    http_metrics.WS_CONNECTIONS.set_function(lambda: len(runtime.ws_clients))
    app = web.Application(
        # The metrics first, so a request either check refuses is counted too.
        # Between the other two, order matters only for which refusal a caller
        # sees first; both run.
        middlewares=[
            http_metrics.middleware_for(http_metrics.DASHBOARD),
            cors_middleware,
            auth.auth_middleware,
        ],
        client_max_size=MAX_REQUEST_BYTES,
    )
    # Expose the registry to extensions (via app.get) before setup_all() runs.
    # None in standalone/legacy MQTT mode — consumers handle that.
    from ..core import contract

    app[contract.ACTOR_REGISTRY] = runtime.registry

    app.router.add_get("/", static_site.index_handler)
    for path in sorted(probes.LIVENESS_PATHS):
        app.router.add_get(path, probes.liveness_handler)
    for path in sorted(probes.READINESS_PATHS):
        app.router.add_get(path, api_system.readiness_handler)
    # Here as well as on the REST interface, which runs only when it is the
    # chosen interface; behind the same key check as every other route.
    app.router.add_get("/metrics", metrics.handler_for(metrics.build_monitor()))
    for prefix in ("/api", ""):
        app.router.add_get(f"{prefix}/nodes", api_system.nodes_handler)
        app.router.add_delete(f"{prefix}/nodes/{{node}}", api_system.remove_node_handler)
        app.router.add_get(f"{prefix}/history/agents", metrics_history.agents_field_handler)
        app.router.add_get(
            f"{prefix}/history/agents/{{name}}", metrics_history.agent_history_handler
        )
        app.router.add_get(f"{prefix}/history/nodes/{{name}}", metrics_history.node_history_handler)
    # Sign-in. Exempt from the key check and from nothing else — `POST /login`
    # stays inside the origin gate, which is what stands in for a CSRF token.
    app.router.add_get("/login", login.login_page_handler)
    app.router.add_post("/login", login.login_submit_handler)
    app.router.add_post("/logout", login.logout_handler)
    app.router.add_post("/logout/all", login.logout_everywhere_handler)
    app.router.add_get("/api/cost", api_system.cost_handler)
    app.router.add_get("/cost", api_system.cost_handler)
    app.router.add_post("/api/cost/limit", api_system.cost_limit_handler)
    app.router.add_post("/cost/limit", api_system.cost_limit_handler)
    app.router.add_post("/api/cost/reset", api_system.cost_reset_handler)
    app.router.add_post("/cost/reset", api_system.cost_reset_handler)
    app.router.add_get("/ws", ws.ws_handler)

    # Actor collection
    app.router.add_get("/api/actors", api_actors.actors_handler)
    app.router.add_get("/api/introductions", api_actors.introductions_handler)
    app.router.add_get("/actors", api_actors.actors_handler)

    # Actor control — sub-routes must be registered before /{actor_id} catch-all
    app.router.add_post("/api/actors/{actor_id}/message", api_actors.send_message_handler)
    app.router.add_post("/actors/{actor_id}/message", api_actors.send_message_handler)
    app.router.add_post("/api/actors/{actor_id}/start", api_actors.start_actor_handler)
    app.router.add_post("/actors/{actor_id}/start", api_actors.start_actor_handler)
    app.router.add_post("/api/actors/{actor_id}/stop", api_actors.stop_actor_handler)
    app.router.add_post("/actors/{actor_id}/stop", api_actors.stop_actor_handler)
    app.router.add_get("/api/actors/{actor_id}/metrics", api_actors.actor_metrics_handler)
    app.router.add_get("/actors/{actor_id}/metrics", api_actors.actor_metrics_handler)
    app.router.add_get("/api/actors/{actor_id}/history", api_actors.actor_history_handler)
    app.router.add_get("/actors/{actor_id}/history", api_actors.actor_history_handler)
    # `/api/` only, as every route added since `/api/logs`: they return agents' programs.
    app.router.add_get("/api/code-versions", api_code.listing_handler)
    app.router.add_get("/api/actors/{actor_id}/code-versions", api_code.history_handler)
    app.router.add_post("/api/actors/{actor_id}/code-versions/rollback", api_code.rollback_handler)
    app.router.add_post(
        "/api/actors/{actor_id}/code-versions/{version}/deploy", api_code.deploy_handler
    )

    # Actor CRUD
    app.router.add_get("/api/actors/{actor_id}", api_actors.actor_handler)
    app.router.add_get("/actors/{actor_id}", api_actors.actor_handler)
    app.router.add_delete("/api/actors/{actor_id}", api_actors.delete_actor_handler)
    app.router.add_delete("/actors/{actor_id}", api_actors.delete_actor_handler)

    # Chat (REST fire-and-forget)
    app.router.add_post("/api/chat", chat.rest_chat_handler)
    app.router.add_post("/chat", chat.rest_chat_handler)
    app.router.add_post("/api/chat/stop", chat.rest_chat_stop_handler)
    app.router.add_post("/chat/stop", chat.rest_chat_stop_handler)

    app.router.add_get("/api/chats", api_system.chat_log_handler)
    app.router.add_get("/chats", api_system.chat_log_handler)
    # `/api/` only, unlike the pairs around it: the commands the chat box completes.
    app.router.add_get("/api/commands", api_commands.commands_handler)

    app.router.add_get("/api/config", api_system.config_handler)
    app.router.add_get("/config", api_system.config_handler)

    # `/api/` only, unlike the pairs above: whatever authentication lands will be
    # middleware over that prefix, and a bare `/logs` alias would sit outside it.
    app.router.add_get("/api/logs", api_logs.logs_handler)
    # Under `/api/` like the rest, so the key check covers the write without a
    # second rule. DEBUG additionally needs a host-side flag — see the module.
    app.router.add_get("/api/logs/capture", api_log_capture.capture_state_handler)
    app.router.add_post("/api/logs/capture", api_log_capture.capture_handler)
    # Only when asked for: these write caller-supplied bytes to disk.
    if config.UPLOADS_ENABLED:
        app.router.add_post("/api/upload", api_uploads.upload_handler)
        app.router.add_post("/upload", api_uploads.upload_handler)
        app.router.add_get("/api/upload/{file_id}", api_uploads.download_handler)
        app.router.add_get("/upload/{file_id}", api_uploads.download_handler)

    app.router.add_get("/api/feed", api_system.feed_handler)
    app.router.add_get("/feed", api_system.feed_handler)
    app.router.add_post("/api/reset", api_reset.reset_handler)
    # `/api/` only, as every route added since `/api/logs`: the bare pairs above
    # are kept for the clients that called them before the prefix.
    app.router.add_get("/api/models", api_models.models_handler)
    app.router.add_get("/api/models/{name}", api_models.model_handler)
    app.router.add_get("/api/models/{name}/moves", api_models.moves_handler)
    app.router.add_get("/api/models/{name}/trial", api_models.trial_handler)
    app.router.add_get("/api/models/{name}/trial/series", api_models.trial_series_handler)
    app.router.add_get("/api/models/{name}/trials", api_models.trials_handler)
    app.router.add_get("/api/models/{name}/drift", api_models.drift_handler)
    app.router.add_post("/api/models/{name}/active", api_models.set_active_handler)
    app.router.add_post("/api/models/{name}/shadow", api_models.set_shadow_handler)
    app.router.add_delete("/api/models/{name}/shadow", api_models.clear_shadow_handler)
    app.router.add_post("/api/models/{name}/promote", api_models.promote_handler)
    app.router.add_post("/api/models/{name}/rollback", api_models.rollback_handler)
    app.router.add_put("/api/models/{name}/policy", api_models.set_policy_handler)
    app.router.add_delete("/api/models/{name}/policy", api_models.clear_policy_handler)
    app.router.add_get("/api/labels", api_labels.labels_handler)
    app.router.add_get("/api/labels/effective", api_labels.effective_handler)
    app.router.add_get("/api/provenance", api_provenance.nodes_handler)
    app.router.add_get("/api/provenance/{id}", api_provenance.node_handler)
    api_data.setup(app)
    app.router.add_get("/api/wiring", wiring.wiring_handler)
    app.router.add_get("/api/questions", questions.questions_handler)
    app.router.add_post("/api/questions/{agent_id}/{question_id}/answer", answers.answer_handler)

    # Extensions (wactorz/ext/): additive features register their own routes
    # and startup/teardown hooks here. Must run BEFORE the docs/static
    # catch-alls below, or the /{path:.+} route shadows extension routes.
    setup_all(app)
    relay.follow(topic for panel in app[PANELS].values() for topic in panel.topics)
    app.router.add_get("/api/ext/{name}/panel.js", panels.script_handler)

    app.router.add_get("/docs", static_site.docs_redirect)
    app.router.add_get("/docs/", static_site.docs_handler)
    app.router.add_get("/docs/{path:.+}", static_site.docs_handler)

    app.router.add_get("/favicon.svg", static_site.index_handler)
    app.router.add_get("/{path:.+}", static_site.static_handler)
    return app


def _abort_port_in_use(exc: OSError) -> NoReturn:
    """Report a lost bind race as a startup failure rather than a traceback."""
    logger.error("[startup] Port %d already in use — %s", runtime.WS_PORT, exc)
    raise SystemExit(1) from exc


async def main(exit_on_failure: bool = False) -> None:
    """Check the port, serve the app, then run the broker listener forever.

    The broker is deliberately not a precondition. The listener connects in the
    background and keeps retrying, and `/ready` reports the broker until it is
    up, so a broker that starts after this process is picked up when it arrives
    rather than leaving the process without a dashboard until it is restarted.

    With ``exit_on_failure`` a port already in use raises ``SystemExit`` (the
    console-script path); otherwise it returns so an embedding app can carry on.
    """
    if not await check_ws_port():
        logger.error("[startup] Cannot start: port %d already in use", runtime.WS_PORT)
        if exit_on_failure:
            raise SystemExit(1)
        return

    weak_key = auth.weak_key_warning(CONFIG.api_key)
    if weak_key:
        # Said on this path too: the process root has its own copy, and starting
        # the monitor alone must not be the quiet way to skip the advice.
        logger.warning("[startup] %s", weak_key)

    refusal = auth.exposure_refusal(CONFIG.bind_host, CONFIG.api_key)
    if refusal:
        # Before the socket, not after: a process that has already bound has
        # already been reachable.
        logger.error("[startup] %s", refusal)
        if exit_on_failure:
            raise SystemExit(1)
        return

    # Before the socket: a browser that still holds a cookie from the last run
    # should not race a store that has not read the file yet, and be sent to the
    # login form for a session that was there all along.
    # `ensure_` rather than `resolve_`: a server is starting, and a state
    # directory that does not exist yet would otherwise make every write fail
    # quietly and sessions never survive anything.
    sessions.store.bind(ensure_state_dir(), CONFIG.api_key)

    origins.log_mode()
    origins.warn_loopback_proxies()
    # Read once, on a thread, before the first message can arrive: the ledger,
    # so banking spend never reads it on the loop, and the totals the dashboard
    # is sent, so its first snapshot is not empty.
    await cost.load_lifetime()
    await cost.refresh_totals()
    app = build_app()

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, CONFIG.bind_host, runtime.WS_PORT)
    # The preflight above narrows this window but cannot close it: it binds,
    # releases, and something else can take the port before this call. So the bind
    # that matters reports for itself rather than raising through as a traceback
    # from inside aiohttp.
    try:
        await site.start()
    except OSError as exc:
        await runner.cleanup()
        _abort_port_in_use(exc)
    logger.info("Monitor  → http://localhost:%s/", runtime.WS_PORT)
    if static_site.DOCS_SITE.is_dir():
        logger.info("Docs     → http://localhost:%s/docs/", runtime.WS_PORT)

    # Held in a local so the task is not garbage-collected mid-flight, and
    # cancelled below so shutdown does not leave it running.
    totals_task = asyncio.create_task(ws.totals_broadcaster())
    # Follows the log for pages that are already open. Same shape as the totals
    # broadcaster — a sleep and a broadcast — so it unwinds on cancel just as
    # quickly.
    log_task = asyncio.create_task(log_stream.log_push_loop())
    # The metrics history: a sleep and a write handed to a worker thread.
    history_task = asyncio.create_task(metrics_history.record_loop())
    try:
        await mqtt.mqtt_listener()
    finally:
        # cancel() only requests it; awaiting is what makes shutdown mean the
        # task has actually unwound. No timeout needed here — unlike an actor's
        # tasks, these are a sleep and a broadcast or a write, so they stop
        # immediately.
        totals_task.cancel()
        log_task.cancel()
        history_task.cancel()
        await asyncio.gather(totals_task, log_task, history_task, return_exceptions=True)
        # Closes the listening socket and every open connection. Without it the
        # port stays bound until the process exits, so an embedding application
        # that stops the monitor cannot start it again.
        await runner.cleanup()
        # Last, once nothing can queue more: what is queued is written, or said
        # to be lost, before the process closes the database after this returns.
        await db_writer.writer.close()


def cli_main() -> None:
    """Console-script entry point (``wactorz-monitor``).

    Windows drives the loop manually so paho-mqtt can close its sockets before
    interpreter shutdown; every other platform just uses ``asyncio.run``.
    """
    if sys.platform == "win32":
        # On Windows we manage the loop manually so paho-mqtt's __del__ doesn't
        # race against a closed loop during interpreter shutdown, which would
        # produce spurious "RuntimeError: Event loop is closed" noise from
        # aiomqtt's _on_socket_close callback.
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        exit_exc = None
        try:
            loop.run_until_complete(main(exit_on_failure=True))
        except (KeyboardInterrupt, SystemExit) as _exit:
            exit_exc = _exit
        finally:
            # Cancel all pending tasks so paho gets a chance to close its
            # sockets while the loop is still alive.
            try:
                pending = asyncio.all_tasks(loop)
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:  # noqa: S110  # sealing the loop; nothing left to report to
                pass
            # Brief sleep lets paho's internal socket-close callback fire
            # before we seal the loop for good.
            try:
                loop.run_until_complete(asyncio.sleep(0.25))
            except Exception:  # noqa: S110  # sealing the loop; nothing left to report to
                pass
            loop.close()
            if exit_exc is not None:
                raise exit_exc
    else:
        asyncio.run(main(exit_on_failure=True))
