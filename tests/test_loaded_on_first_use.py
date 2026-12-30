# SPDX-License-Identifier: Apache-2.0
"""The package loads its parts when they are used, and offers all the names it lists.

A command, or a training run's child process, then loads what it needs and not
every agent with the libraries behind it.
"""

import ast
import importlib
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

import wactorz
import wactorz.agents
import wactorz.core

PACKAGES = (wactorz, wactorz.agents, wactorz.core)

#: Run in a fresh interpreter: the modules loaded once the ones named are.
_LOADED = (
    "import importlib, sys; "
    "[importlib.import_module(name) for name in sys.argv[1:]]; "
    "print(*sys.modules)"
)

#: Run in a fresh interpreter: every module named is imported with none of the
#: package loaded, and those that cannot be are printed.
_EACH_FIRST = """
import importlib, sys
for name in sys.stdin.read().split():
    for loaded in [m for m in sys.modules if m.partition(".")[0] == "wactorz"]:
        del sys.modules[loaded]
    try:
        importlib.import_module(name)
    except ImportError as exc:
        print(name, "->", exc)
"""


def _loaded_by(*modules: str) -> set[str]:
    result = subprocess.run(
        [sys.executable, "-c", _LOADED, *modules],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return set(result.stdout.split())


def _source(package: ModuleType) -> ast.Module:
    assert package.__file__ is not None
    return ast.parse(Path(package.__file__).read_text(encoding="utf-8"))


def _seen_by_type_checkers(package: ModuleType) -> dict[str, list[str]]:
    """The names imported under ``TYPE_CHECKING``, by module."""
    (block,) = (node for node in _source(package).body if isinstance(node, ast.If))
    return {
        f".{node.module}": sorted(alias.name for alias in node.names)
        for node in block.body
        if isinstance(node, ast.ImportFrom)
    }


def _loaded_when_asked(package: ModuleType) -> dict[str, list[str]]:
    """The names handed to the loader, by module."""
    (block,) = (node for node in _source(package).body if isinstance(node, ast.If))
    (table,) = (node for part in block.orelse for node in ast.walk(part) if type(node) is ast.Dict)
    return {module: sorted(names) for module, names in ast.literal_eval(table).items()}


@pytest.mark.parametrize("package", PACKAGES, ids=lambda package: package.__name__)
def test_type_checkers_are_told_of_the_names_there_are(package: ModuleType) -> None:
    assert _seen_by_type_checkers(package) == _loaded_when_asked(package)


@pytest.mark.parametrize("package", PACKAGES, ids=lambda package: package.__name__)
def test_every_name_is_the_one_its_module_has(package: ModuleType) -> None:
    offered = _loaded_when_asked(package)

    for module, names in offered.items():
        home = importlib.import_module(module, package.__name__)
        for name in names:
            assert getattr(package, name) is getattr(home, name), name

    everything = {name for names in offered.values() for name in names}
    assert set(package.__all__) - {"__version__"} <= everything
    assert everything <= set(dir(package))


def test_a_name_there_is_not_is_an_attribute_error() -> None:
    assert not hasattr(wactorz, "no_such_thing")
    assert not hasattr(wactorz, "__no_such_thing__")
    with pytest.raises(ImportError):
        importlib.import_module("wactorz.no_such_thing")


def test_a_module_that_needs_something_missing_says_what(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "needs_more.py").write_text("import a_library_not_installed\n", encoding="utf-8")
    monkeypatch.setattr(wactorz, "__path__", [*wactorz.__path__, str(tmp_path)])

    with pytest.raises(ModuleNotFoundError, match="a_library_not_installed"):
        _ = wactorz.needs_more  # pyright: ignore[reportAttributeAccessIssue]


def test_a_module_is_found_by_its_name_after_the_package_alone() -> None:
    script = "import wactorz; print(wactorz.config.__name__, wactorz.core.actor.__name__)"
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=120, check=True
    )

    assert result.stdout.split() == ["wactorz.config", "wactorz.core.actor"]


def test_a_training_run_s_child_loads_no_agent() -> None:
    pytest.importorskip("pyarrow")

    loaded = _loaded_by("wactorz.train.worker")

    assert {"wactorz.agents", "wactorz.app", "aiohttp", "asyncssh", "mcp"} & loaded == set()


def test_the_server_loads_its_agents_before_it_starts() -> None:
    # Loaded at their first use instead, they would hold the event loop, and
    # every actor on it, for as long as that takes.
    loaded = _loaded_by("wactorz.app")

    assert {
        "wactorz.agents.gmail_agent",
        "wactorz.agents.google_calendar_agent",
        "wactorz.agents.one_off_actuator_agent",
        "wactorz.agents.planner.agent",
    } <= loaded


def test_a_package_or_a_module_beside_them_can_be_the_first_one_loaded() -> None:
    # What imports what in a circle works or fails by which comes first.
    assert wactorz.__file__ is not None
    root = Path(wactorz.__file__).parent
    names = [
        ".".join(path.relative_to(root.parent).with_suffix("").parts).removesuffix(".__init__")
        for path in sorted({*root.glob("*.py"), *root.rglob("__init__.py")})
        if path.name != "__main__.py"
    ]

    result = subprocess.run(
        [sys.executable, "-c", _EACH_FIRST],
        input="\n".join(names),
        capture_output=True,
        text=True,
        timeout=300,
        check=True,
    )

    failed = [line for line in result.stdout.splitlines() if " -> " in line]
    assert [line for line in failed if "wactorz" in line.partition(" -> ")[2]] == []
