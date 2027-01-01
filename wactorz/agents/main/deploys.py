# SPDX-License-Identifier: Apache-2.0
"""Asking the installer to deploy a node, and saying how it went.

An install takes as long as the machine needs: seconds on a fast one, minutes
on a small board that builds a package for itself. The chat waits for part of
that and no longer, and the installer carries on. So the wait and the deploy are
kept apart, and whoever stopped waiting is told the result when there is one.
"""

from typing import Any

from ...config import DeployTarget

#: How long the chat's reply to ``/deploy`` stays open for the result.
REPLY_WAIT_S = 120.0

#: How long a deploy may take before nobody listens for its result any more.
#: Far past the slowest install: an end to the wait, not a judgement on the node.
DEPLOY_LIMIT_S = 1800.0

#: What is said when a deploy starts.
HOW_LONG = "This takes about a minute, and several on a small board, while packages install there."


def deploy_request(target: DeployTarget, host: str) -> dict[str, Any]:
    """The installer's task for deploying ``target``, which was found at ``host``.

    No credentials: the installer reads those from the target itself, and a
    payload is message data that may be logged.
    """
    return {
        "action": "node_deploy",
        "host": host,
        "node_name": target.name,
        "broker": target.broker or "localhost",
        "port": target.broker_port,
    }


def still_deploying(node_name: str) -> str:
    """What the chat is told when its wait ends before the deploy does."""
    return (
        f"Node '{node_name}' is still being installed, which is usual for a small board. "
        "The deploy goes on, and its result will be posted in the dashboard's chat."
    )


def deploy_report(node_name: str, result: dict[str, Any]) -> str:
    """The installer's ``result`` as the chat shows it."""
    if not result.get("success"):
        return f"[FAIL] Deploy failed: {result.get('error', result)}"
    return (
        f"[OK] Node '{node_name}' is live and its first heartbeat has arrived.\n\n"
        f"Spawn agents on it:\n"
        f'  "spawn a CPU monitor agent on {node_name}"\n'
        f'  "spawn a temperature sensor on {node_name}"'
    )
