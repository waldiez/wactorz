# SPDX-License-Identifier: Apache-2.0
"""What a package offers, loaded when it is first asked for.

Importing any module of a package runs the package's ``__init__`` first. One
that imports everything it offers makes each process pay for all of it: a
training run's child, or a command that clears a database, would load every
agent and the libraries behind them to use none.

So such an ``__init__`` lists where each name comes from, and hands the list to
`loader`. The names are imported a second time under ``TYPE_CHECKING``, which is
what editors and type checkers read.
"""

import sys
from collections.abc import Callable, Mapping, Sequence
from importlib import import_module
from typing import Any


def loader(
    package: str, names: Mapping[str, Sequence[str]]
) -> tuple[Callable[[str], Any], Callable[[], list[str]]]:
    """The ``__getattr__`` and ``__dir__`` of ``package``.

    ``names`` has the names it offers, by the module they come from, relative to
    the package. A submodule is found by its own name too, so
    ``wactorz.config`` works after ``import wactorz`` alone.
    """
    module_of = {name: module for module, offered in names.items() for name in offered}

    def load(name: str) -> Any:
        if name in module_of:
            value = getattr(import_module(module_of[name], package), name)
            # Kept, so that the next use finds it without coming here.
            setattr(sys.modules[package], name, value)
            return value
        if name.startswith("_"):
            raise NoSuchNameError(package, name)
        submodule = f"{package}.{name}"
        try:
            return import_module(submodule)
        except ModuleNotFoundError as exc:
            # One it has, that needs something not installed, says so itself.
            if exc.name != submodule:
                raise
            raise NoSuchNameError(package, name) from exc

    def listed() -> list[str]:
        return sorted({*vars(sys.modules[package]), *module_of})

    return load, listed


class NoSuchNameError(AttributeError):
    """A name a package does not offer."""

    def __init__(self, package: str, name: str) -> None:
        super().__init__(
            f"module {package!r} has no attribute {name!r}", name=name, obj=sys.modules.get(package)
        )
