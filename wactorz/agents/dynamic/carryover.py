# SPDX-License-Identifier: Apache-2.0
"""What an agent remembers across an in-place code repair.

A repair compiles the model's new code into a fresh namespace, so anything the
old program kept at module level (`count = 0` read through `global count`)
would start over. Plain values are copied across for the names the new
program also defines at module level, so a counter or a conversation history
survives the fix. Anything that is machinery rather than memory is left to the
new program, which builds its own in setup(): functions, classes, modules, and
objects holding a resource such as an open camera.

The new program then starts from its own setup(), which is written to start an
agent from nothing: `agent.state["count"] = 0`, or `count = 0` through
`global count`. Run after a swap, those lines would put the agent back at the
beginning, which is the one thing a swap is meant not to do. So what the agent
held is set aside before setup() runs (`hold`) and given back once it has
returned (`give_back`): setup() rebuilds the machinery and may add what was not
there, and every plain value the agent already held is as it was. Machinery is
never given back: a value that is not plain data all the way down, or a name
setup() has put machinery under, is the new program's.
"""

import copy
import logging
import types
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .resources import ENTRY_POINTS

logger: logging.Logger = logging.getLogger(__name__)

#: Values that are memory rather than machinery, so they are copied across.
DATA_TYPES = (bool, int, float, str, bytes, list, dict, set, tuple)

#: What the new program defines under a name that must never be overwritten.
CODE_TYPES = (types.FunctionType, type, types.ModuleType)

#: Values with nothing inside them, and the containers that may hold them.
_SCALARS = (bool, int, float, str, bytes, type(None))
_CONTAINERS = (list, dict, set, tuple, frozenset)

#: How deep a value is read before it is taken not to be plain: deeper than any
#: memory an agent keeps, and what stops a value that holds itself.
_PLAIN_DEPTH = 12


@dataclass
class Held:
    """What an agent held when its program was swapped: copies, apart from the agent's own."""

    #: The plain values of `agent.state`, by key.
    state: dict[str, Any] = field(default_factory=dict)
    #: The plain module-level values carried into the new program, by name.
    module: dict[str, Any] = field(default_factory=dict)


def is_plain(value: Any, depth: int = 0) -> bool:
    """Whether ``value`` is data all the way down: numbers, text and containers of them.

    A list of readings is; a list of open connections is not, and neither is
    anything the walk cannot see into.
    """
    if isinstance(value, _SCALARS):
        return True
    if depth >= _PLAIN_DEPTH or not isinstance(value, _CONTAINERS):
        return False
    if isinstance(value, dict):
        return all(is_plain(k, depth + 1) and is_plain(v, depth + 1) for k, v in value.items())
    return all(is_plain(item, depth + 1) for item in value)


def hold(state: Mapping[str, Any], ns: Mapping[str, Any], carried: Iterable[str]) -> Held:
    """Set aside what the agent holds, before the new program's setup() runs.

    ``state`` is `agent.state`; ``carried`` the names `carry_over_globals`
    copied into ``ns``. Copied, so that a setup() that empties a list in place
    empties its own.
    """
    return Held(
        state={k: copy.deepcopy(v) for k, v in state.items() if is_plain(v)},
        module={k: copy.deepcopy(ns[k]) for k in carried if k in ns and is_plain(ns[k])},
    )


def give_back(held: Held, state: dict[str, Any], ns: dict[str, Any], log_name: str) -> list[str]:
    """Put back what setup() started over, once it has returned; what was put back.

    A key of `agent.state` is given back whatever setup() did with it, unless
    setup() put machinery there. A module-level name is given back while the
    program still defines it as plain data.
    """
    restored: list[str] = []
    for key, value in held.state.items():
        if key in state and (state[key] == value or not is_plain(state[key])):
            continue
        state[key] = value
        restored.append(f"agent.state[{key!r}]")
    for name, value in held.module.items():
        if name not in ns or ns[name] == value or not is_plain(ns[name]):
            continue
        ns[name] = value
        restored.append(name)
    if restored:
        logger.info("[%s] Gave back what setup() started over: %s", log_name, restored)
    return restored


def carry_over_globals(old_ns: dict[str, Any], new_ns: dict[str, Any], log_name: str) -> list[str]:
    """Copy the old program's plain module-level values into the new namespace.

    Only names the new code defines itself are touched, so a value the fix
    dropped is not resurrected and nothing the host injected is disturbed.
    Returns the names carried over.
    """
    carried: list[str] = []
    for key, value in old_ns.items():
        if key.startswith("__") or key in ENTRY_POINTS or key not in new_ns:
            continue
        if not isinstance(value, DATA_TYPES) or isinstance(new_ns[key], CODE_TYPES):
            continue
        new_ns[key] = value
        carried.append(key)
    if carried:
        logger.info("[%s] Carried over module state across repair: %s", log_name, carried)
    return carried
