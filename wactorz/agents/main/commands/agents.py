# SPDX-License-Identifier: Apache-2.0
"""Commands that act on a single agent.

Each of these changes what is running: restarting one, or moving it to another
machine. The checks that come first are the point — a command that acts on the
wrong agent is not recoverable by typing the right one afterwards.
"""

import logging
import time

from ....core.actor import ActorState
from ....core.addresses import MAIN_NODE, node_of
from ....core.code_versions import CodeVersionError
from ....core.state_snapshot import FORCE_FLAG
from ..addresses import Registered, registered_agent
from ..code_versions import program_of
from ..lifecycle import ProtectedAgentError
from ..spawn_registry import RULE_KEYS
from ..turn_actions import TurnActions
from .dispatch import CommandContext, command
from .groups import AGENTS, NODES

logger: logging.Logger = logging.getLogger(__name__)


def _named(ctx: CommandContext, argument: str) -> tuple[Registered, str | None]:
    """The registered agent ``argument`` names, or why it names none: see `registered_agent`."""
    return registered_agent(ctx.actor, argument)


@command(
    "/migrate",
    exact=("/migrate",),
    prefixes=("/migrate ",),
    summary="move an agent to a different node",
    group=NODES,
    forms=(
        (
            "/migrate <agent> <node> [--force]",
            "move an agent to a different node (state preserved)",
        ),
    ),
)
async def migrate_agent_cmd(ctx: CommandContext, argument: str) -> str:
    """Move an agent to a different node.

    ``--force`` moves an agent whose state holds values that cannot travel as
    JSON, leaving those behind; without it such a move is refused.
    """
    words = argument.split()
    force = FORCE_FLAG in words
    parts = [w for w in words if w != FORCE_FLAG]
    if len(parts) < 2:
        return (
            "Usage: /migrate <agent-name> <target-node> [--force]\n"
            "Examples:\n"
            "  /migrate temp-sensor rpi-bedroom   — remote to remote\n"
            "  /migrate temp-sensor local         — remote back to main node\n"
            "  /migrate temp-sensor rpi-a         — local to remote\n"
            "  --force moves it even if some of its state cannot travel, leaving that behind"
        )
    named, refusal = _named(ctx, parts[0])
    if refusal:
        return refusal
    agent_name, target_node = named.name, parts[1]
    try:
        result = await ctx.actor.migrate_agent(parts[0], target_node, force=force)
    except Exception as exc:
        logger.exception("[main] /migrate failed for %r → %r", agent_name, target_node)
        return f"Migrate failed: {exc}"
    sym = "OK" if result.get("success") else "FAIL"
    return f"[{sym}] {result.get('message', str(result))}"


@command(
    "/agents restart",
    prefixes=("/agents restart ",),
    summary="restart an agent, state preserved",
    group=AGENTS,
    forms=(("/agents restart <agent>", "restart an agent, local or remote, state preserved"),),
)
async def restart_agent(ctx: CommandContext, argument: str) -> str:
    """Restart an agent, state preserved."""
    named, refusal = _named(ctx, argument)
    if refusal:
        return refusal
    agent_name, node = named.name, named.node
    if not agent_name:
        return "Usage: /agents restart <agent-name>"
    if node:
        # Through main, which starts one that was stopped and has a running one
        # replaced in place by its node.
        outcome = await ctx.actor.restart_agent_on_node(agent_name, node, _kept_id(named))
        return outcome.message
    # Local agent — stop and re-spawn using config from spawn registry
    config = named.entry
    if not config:
        return await _restart_in_place(ctx, agent_name)
    if ctx.actor._registry:
        target = ctx.actor._registry.find_by_name(agent_name)
        if target:
            # Release from supervision and stop *before* unregistering.
            # Stopping a still-supervised actor looks like a crash, and
            # unregistering first leaves it unreachable while it shuts
            # down. Unlike the stop path above, the actor really does go
            # here — a fresh one replaces it below.
            await target.apply_command("stop")
            await ctx.actor._registry.unregister(target.actor_id)
    new_config = dict(config)
    new_config["replace"] = True
    # Straight from the registry a few lines up, so a catalog agent
    # restarts trusted rather than failing the validator it never had
    # to pass.
    await ctx.actor._spawn_from_config(new_config, save=True, from_registry=True)
    return f"Agent '{agent_name}' restarted locally."


async def _restart_in_place(ctx: CommandContext, agent_name: str) -> str:
    """Restart a local agent the spawn registry keeps no config for: stop it, then start it.

    Such an agent was handed in by code (`run(agents=...)`, `serve(agents=...)`)
    or is one of main's own, so there is nothing to build a fresh one from. The
    same actor goes down and comes back up instead, its state kept as a stop and
    a start keep it. One already stopped is only started.
    """
    target = ctx.actor._registry.find_by_name(agent_name) if ctx.actor._registry else None
    if target is None:
        return f"Agent '{agent_name}' not found locally."
    if target is ctx.actor:
        return f"'{agent_name}' cannot restart itself: it is running this command."
    if target.state != ActorState.STOPPED and not await target.apply_command("stop"):
        return f"'{agent_name}' refused stop (it may be essential), so it was not restarted."
    try:
        started = await target.apply_command("start")
    except Exception as exc:
        logger.exception("[main] restart of %r failed to start it again", agent_name)
        return f"'{agent_name}' stopped, but failed to start again: {exc}"
    if not started:
        return f"'{agent_name}' stopped, but refused start."
    return f"Agent '{agent_name}' restarted locally."


@command(
    "/agents copy",
    prefixes=("/agents copy ",),
    summary="run a second agent of a name on another node",
    group=AGENTS,
    forms=(
        (
            "/agents copy <agent> <node>",
            "run a second agent of that name, from its config, on another node (alongside)",
        ),
    ),
)
async def copy_agent(ctx: CommandContext, argument: str) -> str:
    """Run a second agent of a name on another host, spawned from the first one's config.

    The copy is a new agent: an id of its own, and none of the first one's
    state. Each is then reached by its address, ``name@node``.
    """
    parts = argument.split()
    if len(parts) != 2:
        return (
            "Usage: /agents copy <agent> <node>\n"
            "  Runs a second agent of that name, from the same config, on another node.\n"
            "  Example: /agents copy counter rpi-kitchen   — counter@main and counter@rpi-kitchen"
        )
    named, refusal = _named(ctx, parts[0])
    if refusal:
        return refusal
    if named.entry is None:
        return f"'{named.name}' was not spawned by main, so main holds no config to copy."
    target = node_of(parts[1])
    # Nor is it a rule's, whatever the first one is: it was asked for by itself.
    own = ("actor_id", "node", "replace", *RULE_KEYS)
    config = {k: v for k, v in named.entry.items() if k not in own}
    config["alongside"] = True
    if target != MAIN_NODE:
        config["node"] = target
    # From the entry, so a catalogue agent's copy is as trusted as the agent.
    result = await ctx.actor.spawn_placed(config, earned=True)
    if not result:
        return f"Copying '{named.name}' to '{target}' failed; the log says why."
    return TurnActions((result,)).summary("")


#: Who a deploy made from the chat is recorded as made by, as a model move's is.
BY_CHAT = "chat"

#: Asks a deploy to start the agent again rather than keep what it holds.
FRESH_FLAG = "--fresh"


def _with_program(ctx: CommandContext, argument: str) -> tuple[Registered, str | None]:
    """The agent ``argument`` names, when main keeps a program for it; or why not."""
    named, refusal = _named(ctx, argument)
    if refusal:
        return named, refusal
    if named.entry is None or not program_of(named.entry):
        return named, (
            f"'{named.name}' runs no program main keeps: only a generated agent has versions."
        )
    return named, None


@command(
    "/agents versions",
    prefixes=("/agents versions ",),
    summary="list the versions of an agent's program",
    group=AGENTS,
    forms=(
        (
            "/agents versions <agent>",
            "every kept version of a generated agent's program, and the one it runs",
        ),
    ),
)
async def agent_versions(ctx: CommandContext, argument: str) -> str:
    """List the versions of a generated agent's program, newest first."""
    if not argument.strip():
        return "Usage: /agents versions <agent>"
    named, refusal = _with_program(ctx, argument.strip())
    if refusal or named.entry is None:
        return refusal or ""
    history = ctx.actor.code_versions.history(named.entry)
    active = history.active.version if history.active is not None else None
    lines = [f"Versions of {named.name}'s program (newest first):"]
    for version in reversed(history.versions):
        mark = "▶" if version.version == active else " "
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(version.at))
        line = f"{mark} v{version.version}  {version.source}  {when}  {version.outcome}"
        if version.error:
            line += f"  — after: {version.error.splitlines()[0][:120]}"
        lines.append(line)
    lines.append(f"/agents rollback {named.name} <version> deploys one.")
    return "\n".join(lines)


@command(
    "/agents rollback",
    prefixes=("/agents rollback ",),
    summary="put an agent back on an earlier version of its program",
    group=AGENTS,
    forms=(
        ("/agents rollback <agent>", "put a generated agent back on the program it ran before"),
        ("/agents rollback <agent> <version>", "deploy that version of its program"),
        (
            "/agents rollback <agent> [version] --fresh",
            "the same, the agent starting again with only what it persisted",
        ),
    ),
)
async def rollback_agent_code(ctx: CommandContext, argument: str) -> str:
    """Deploy a kept version of a generated agent's program: the one before, or the one named.

    The agent goes on with what it holds, as after a repair; ``--fresh`` starts
    it again on the version instead, with only what it persisted.
    """
    words = argument.split()
    fresh = FRESH_FLAG in words
    parts = [w for w in words if w != FRESH_FLAG]
    if len(parts) not in (1, 2) or (len(parts) == 2 and not parts[1].lstrip("v").isdigit()):
        return (
            "Usage: /agents rollback <agent> [version] [--fresh]\n"
            "  Without a version, goes back to the program it ran before.\n"
            "  The agent keeps what it holds; --fresh starts it again with only what it persisted.\n"
            "  /agents versions <agent> lists the versions."
        )
    named, refusal = _with_program(ctx, parts[0])
    if refusal or named.entry is None:
        return refusal or ""
    try:
        if len(parts) == 2:
            outcome = await ctx.actor.code_versions.deploy(
                named.entry, int(parts[1].lstrip("v")), by=BY_CHAT, keep_state=not fresh
            )
        else:
            outcome = await ctx.actor.code_versions.rollback(
                named.entry, by=BY_CHAT, keep_state=not fresh
            )
    except CodeVersionError as exc:
        return f"Not deployed: {exc}."
    return outcome.message


def _kept_id(named: Registered) -> str | None:
    """The id main keeps the agent ``named`` under, when it keeps it: which of its name is meant."""
    return (named.entry or {}).get("actor_id")


async def _start_agent(ctx: CommandContext, agent_name: str) -> str:
    """Start a stopped agent, here or on its node."""
    if not agent_name:
        return "Usage: /start <agent-name>"
    named, refusal = _named(ctx, agent_name)
    if refusal:
        return refusal
    agent_name, node = named.name, named.node

    # An agent on a node is started by main spawning it there again, from the
    # config it kept when the agent was stopped.
    if node:
        outcome = await ctx.actor.start_agent_on_node(agent_name, node, _kept_id(named))
        return outcome.message

    if not ctx.actor._registry:
        return "No actor registry available."

    target = ctx.actor._registry.find_by_name(agent_name)
    if target is None:
        return f"Agent '{agent_name}' not found locally."

    # Explicit, so a caller is told nothing changed rather than left to assume.
    if target.state != ActorState.STOPPED:
        return f"Agent '{agent_name}' is not stopped (state: {target.state.name})."

    try:
        # apply_command rather than target.start(): it is the one place the
        # lifecycle rules live, and it puts a started agent back under
        # supervision.
        applied = await target.apply_command("start")
    except Exception as exc:
        logger.exception("[main] /start failed for %r", agent_name)
        return f"Failed to start '{agent_name}': {exc}"

    if not applied:
        return f"'{agent_name}' refused start."
    return f"Agent '{agent_name}' started."


async def _act_on_agent(ctx: CommandContext, verb: str, agent_name: str) -> str:
    """Stop or permanently delete an agent, local or remote."""
    if not agent_name:
        return f"Usage: /agents {verb} <agent-name>"
    named, refusal = _named(ctx, agent_name)
    if refusal:
        return refusal
    agent_name, node = named.name, named.node
    is_delete = verb in ("delete", "remove")

    if is_delete:
        # Delegate to the canonical permanent-delete helper so the
        # chat path and the LLM <delete> path behave identically.
        try:
            await ctx.actor.delete_spawned_agent(agent_name, node if named.entry else None)
        except ProtectedAgentError as exc:
            return f"Not deleted: {exc}."
        except Exception as e:
            logger.exception("[%s] delete_spawned_agent(%r) failed", ctx.actor.name, agent_name)
            return f"Delete of '{agent_name}' failed: {e}"
        return (
            f"Agent '{agent_name}' permanently deleted "
            f"(state file removed, retained MQTT topics cleared)."
        )

    # A stop is reversible: keep the state and the spawn-registry entry.
    past = "stopped"

    if node:
        # Through main, which remembers the stop: the agent keeps its entry, and
        # neither its node's reboot nor main's restart starts it again.
        outcome = await ctx.actor.stop_agent_on_node(agent_name, node, _kept_id(named))
        if outcome.sent:
            ctx.actor._record_agent_deletion(
                agent_name, reason=f"manually {past} via /agents on node '{node}'"
            )
        return outcome.message
    # Local agent
    if ctx.actor._registry:
        target = ctx.actor._registry.find_by_name(agent_name)
        if target:
            # apply_command, not stop(): a bare stop() skips the supervision
            # release, which makes a deliberate stop look like a crash to the
            # watchdog, and unregisters before stopping, leaving the actor
            # unreachable while it is still shutting down.
            if not await target.apply_command(verb):
                return f"'{agent_name}' refused {verb} (it may be protected or essential)."
            ctx.actor._record_agent_deletion(agent_name, reason=f"manually {past} via /agents")
            return (
                f"Agent '{agent_name}' {past}. "
                f"State is preserved — use /agents restart {agent_name} to resume."
            )
    return f"Agent '{agent_name}' not found locally."


@command(
    "/start",
    prefixes=("/start ",),
    bare_ok=True,
    summary="start a stopped agent back up",
    group=AGENTS,
    forms=(("/start <agent>", "start a stopped agent back up"),),
)
async def start_agent(ctx: CommandContext, argument: str) -> str:
    """Start a stopped agent back up."""
    return await _start_agent(ctx, argument)


@command(
    "/agents stop",
    prefixes=("/agents stop ",),
    summary="stop an agent, keeping its state",
    group=AGENTS,
    forms=(
        ("/stop <agent>", "stop an agent, keeping its state (reversible)"),
        ("/agents stop <agent>", "the same as /stop"),
    ),
)
async def stop_agent(ctx: CommandContext, argument: str) -> str:
    """Stop an agent, keeping its state."""
    return await _act_on_agent(ctx, "stop", argument)


@command(
    "/agents delete",
    prefixes=("/agents delete ",),
    summary="delete an agent permanently",
    group=AGENTS,
    forms=(
        ("/delete <agent>", "stop an agent and remove it from the spawn registry"),
        ("/agents delete <agent>", "the same as /delete"),
    ),
)
async def delete_agent(ctx: CommandContext, argument: str) -> str:
    """Delete an agent and every trace of it."""
    return await _act_on_agent(ctx, "delete", argument)


@command(
    "/agents remove",
    prefixes=("/agents remove ",),
    summary="delete an agent permanently",
    group=AGENTS,
    forms=(("/agents remove <agent>", "the same as /delete"),),
)
async def remove_agent(ctx: CommandContext, argument: str) -> str:
    """Delete an agent and every trace of it. Another spelling of delete."""
    return await _act_on_agent(ctx, "remove", argument)


@command(
    "/agents",
    exact=("/agents", "/capabilities"),
    prefixes=("/agents ", "/capabilities "),
    summary="list all known agents, or filter by capability keyword",
    group=AGENTS,
    forms=(
        ("/agents", "list all known agents with descriptions and schemas"),
        ("/agents <keyword>", "filter agents by capability keyword"),
        ("/capabilities", "the same as /agents"),
    ),
)
async def list_agents(ctx: CommandContext, argument: str) -> str:
    """List every known agent, optionally filtered by a capability keyword.

    Registered after the `/agents <verb>` handlers on purpose: this matches any
    `/agents …`, so ahead of them it would read `stop` as a search term and
    report that no agent matches it, having stopped nothing.
    """
    keyword = argument
    caps = ctx.actor.list_capabilities(keyword)
    if not caps:
        msg = "No agents found" + (f" matching {keyword!r}" if keyword else "") + "."
        msg += " Agents publish their capabilities on startup."
        return msg
    lines = ["Agent capabilities" + (" matching " + repr(keyword) if keyword else "") + ":"]
    for a in caps:
        running = (
            "\U0001f7e2" if a["running"] else ("\U0001f4e6" if a["spawnable"] else "\U0001f534")
        )
        node_str = f" on {a['node']}" if a.get("node") else ""
        lines.append("")
        lines.append(f"  {running} [{a['name']}]{node_str}")
        lines.append(f"    description : {a['description']}")
        if a["capabilities"]:
            lines.append(f"    capabilities: {', '.join(a['capabilities'])}")
        if a["input_schema"]:
            lines.append(f"    input       : {a['input_schema']}")
        if a["output_schema"]:
            lines.append(f"    output      : {a['output_schema']}")
        if a["spawnable"]:
            lines.append(f"    spawnable   : yes — @catalog spawn {a['name']}")
    lines.append(
        "\nLegend: \U0001f7e2 running  \U0001f4e6 spawnable (not yet running)  \U0001f534 stopped"
    )
    lines.append("Filter: /agents <keyword>   e.g. /agents discord")
    return "\n".join(lines)
