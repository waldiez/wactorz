# SPDX-License-Identifier: Apache-2.0
"""`.env.template` and the settings page (`docs/configuration.md`) agree, and stay short.

The template is what a new install copies, so a value set in it is a value every new
install runs with. These hold the shape that keeps it safe: the essentials first, a
setting left unset unless the page says why the template sets it, every setting it
names described on the page, and every one of them actually read by something.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / ".env.template"
PAGE = ROOT / "docs" / "configuration.md"

#: What a first run needs, in the order "Start here" gives them.
ESSENTIALS = ["MQTT_PASSWORD", "LLM_PROVIDER", "LLM_MODEL", "LLM_API_KEY", "API_KEY"]

#: Settings the page describes that do not belong in the file: two the Home Assistant
#: add-on sets, and the one that chooses which file is loaded.
NOT_IN_THE_TEMPLATE = {"WACTORZ_INGRESS", "WACTORZ_INGRESS_PEERS", "WACTORZ_ENV_FILE"}

#: The template's example nodes; the page describes their settings once, per node.
_EXAMPLE_NODE = re.compile(r"^DEPLOY_RPI_(?:KITCHEN|GARAGE)_")

_SET = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")
_NAMED = re.compile(r"^#?\s*([A-Z][A-Z0-9_]*)=")


def _lines() -> list[str]:
    return TEMPLATE.read_text(encoding="utf-8").splitlines()


def _set_lines() -> list[tuple[str, str]]:
    return [(m[1], m[2]) for line in _lines() if (m := _SET.match(line))]


def _named() -> list[str]:
    """Every setting the template names, set or commented out, in order."""
    names = [m[1] for line in _lines() if (m := _NAMED.match(line))]
    return list(dict.fromkeys(names))


def _on_page(name: str) -> str:
    """The name as the page spells it: one row per node setting, not per example node."""
    return _EXAMPLE_NODE.sub("DEPLOY_<NODE>_", name)


def _page_table(heading: str) -> list[str]:
    """The settings named in the first column of the table under ``heading``."""
    text = PAGE.read_text(encoding="utf-8")
    section = text.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("| `")]
    return [name for row in rows for name in re.findall(r"`([A-Z][A-Z0-9_]*)`", row.split("|")[1])]


def _page_rows() -> dict[str, list[str]]:
    """Every table row on the page, by each setting its first column names."""
    rows: dict[str, list[str]] = {}
    for line in PAGE.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| `"):
            continue
        for name in re.findall(r"`([A-Z][A-Z0-9_<>]*)`", line.split("|")[1]):
            rows.setdefault(name, []).append(line)
    return rows


def _sources() -> str:
    """Everything that reads a setting: the package, the compose files and their scripts."""
    paths = [
        *ROOT.joinpath("wactorz").rglob("*.py"),
        ROOT / "compose.yaml",
        ROOT / "compose.dev.yaml",
        ROOT / "docker-entrypoint.sh",
        *ROOT.joinpath("infra").rglob("*.sh"),
    ]
    return "\n".join(path.read_text(encoding="utf-8") for path in paths)


def _read_by(name: str, sources: str) -> bool:
    """Whether something reads ``name``, including names built from a prefix at run time."""
    if re.search(rf"\b{name}\b", sources):
        return True
    node = _EXAMPLE_NODE.match(name) or name.startswith("DEPLOY_<NODE>_")
    if node:
        suffix = _EXAMPLE_NODE.sub("", name).removeprefix("DEPLOY_<NODE>_")
        return f'f"DEPLOY_{{slug}}_{suffix}"' in sources
    google = re.match(r"^(CALENDAR_MCP|GMAIL_MCP)_(.+)$", name)
    if google:
        prefix, suffix = google.groups()
        return f'prefix="{prefix}"' in sources and f'self._env("{suffix}"' in sources
    return False


class TestTheTemplate:
    def test_start_here_comes_first_with_the_essentials(self) -> None:
        first = [name for name, _ in _set_lines()][: len(ESSENTIALS)]

        assert first == ESSENTIALS

    def test_it_sets_only_what_the_page_says_it_sets(self) -> None:
        """A value set here reaches every new install, so each one is accounted for."""
        set_here = {name for name, _ in _set_lines()} - set(ESSENTIALS)

        assert set_here == set(_page_table("Set by the template"))

    def test_no_comment_follows_a_value(self) -> None:
        """`X=   # note` sets X to `# note`; notes go on the line above."""
        offending = [f"{name}={value}" for name, value in _set_lines() if "#" in value]

        assert offending == []

    def test_every_setting_it_names_is_on_the_page(self) -> None:
        page = PAGE.read_text(encoding="utf-8")
        missing = [name for name in _named() if f"`{_on_page(name)}`" not in page]

        assert missing == []

    def test_every_setting_it_names_is_read_by_something(self) -> None:
        sources = _sources()
        unread = [name for name in _named() if not _read_by(name, sources)]

        assert unread == []

    def test_every_value_it_shows_is_the_one_the_page_gives(self) -> None:
        """The template shows defaults; the page says what they are. The node block is an example."""
        rows = _page_rows()
        shown = [
            (m[1], m[2].strip())
            for line in _lines()
            if (m := re.match(r"^#?\s*([A-Z][A-Z0-9_]*)=(.*)$", line))
        ]
        disagreeing = [
            f"{name}={value}"
            for name, value in shown
            if value
            and not name.startswith("DEPLOY_")
            and not any(f"`{value}`" in row for row in rows.get(name, []))
        ]

        assert disagreeing == []


class TestThePage:
    def test_every_setting_it_describes_is_in_the_template(self) -> None:
        """The template lists every setting, so nobody has to know a name to find it."""
        named = {_on_page(name) for name in _named()}
        absent = [name for name in _page_rows() if name not in named | NOT_IN_THE_TEMPLATE]

        assert absent == []

    def test_every_setting_it_describes_is_read_by_something(self) -> None:
        """A setting renamed or removed in the code does not live on here."""
        sources = _sources()
        unread = [name for name in _page_rows() if not _read_by(name, sources)]

        assert unread == []

    def test_it_is_in_the_docs_navigation(self) -> None:
        build = (ROOT / "scripts" / "build_docs.py").read_text(encoding="utf-8")

        assert '"configuration.md"' in build

    def test_start_here_on_the_page_names_the_essentials(self) -> None:
        assert set(ESSENTIALS) <= set(_page_table("Start here"))
