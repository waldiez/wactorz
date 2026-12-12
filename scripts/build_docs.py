#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Wactorz docs builder.

Converts docs/*.md → static/docs/*.html using a custom dark template that matches
the landing page (Chakra Petch + JetBrains Mono, #05080e background).

Usage:
    python3 scripts/build_docs.py               # build → static/docs/
    python3 scripts/build_docs.py --check       # does static/docs match a clean build?
    python3 scripts/build_docs.py --serve       # build + serve on :8001
    python3 scripts/build_docs.py --serve 8002  # custom port
    python3 scripts/build_docs.py --reload      # serve + watch docs/ for changes
"""

import argparse
import http.server
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

try:
    from watchdog.events import FileSystemEvent, FileSystemEventHandler
    from watchdog.observers import Observer

    HAS_WATCHDOG = True
except ImportError:
    HAS_WATCHDOG = False

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SITE = ROOT / "static" / "docs"
STATIC = ROOT / "static"
#: The pdoc template and the typedoc stylesheet that give the API reference the
#: docs site's look.
API_THEME = DOCS / "api-theme"


def _get_version() -> str:
    version_file = ROOT / "wactorz" / "_version.py"
    m = re.search(r'__version__\s*=\s*"([^"]+)"', version_file.read_text(encoding="utf-8"))
    return m.group(1) if m else "0.0.0"


# ── Navigation definition ──────────────────────────────────────────────────────
# Each section maps to a subdirectory under site/
# Format: (label, subdir, [(page_label, md_filename), ...]) or (label, url)
NAV = [
    (
        "Guide",
        "guide",
        [
            ("Installation", "development.md"),
            ("Docker Hub", "dockerhub.md"),
            ("Windows", "windows.md"),
            ("Architecture", "architecture.md"),
            ("Agents", "agents.md"),
            ("Library", "library.md"),
            ("Auto-Wiring", "mqtt_auto_wiring.md"),
            ("Interfaces", "interfaces.md"),
            ("Pipelines", "pipelines.md"),
            ("Remote Nodes", "remote-nodes.md"),
            ("Security", "security.md"),
            ("Prometheus", "prometheus.md"),
            ("Extensions", "extensions.md"),
            ("Deployment", "deployment.md"),
            ("Configuration", "configuration.md"),
        ],
    ),
    (
        "Catalogue agents",
        "catalogue",
        [
            ("Overview", "catalogue-agents.md"),
            ("Google — setup & login", "catalogue-google-setup.md"),
            ("Google Calendar", "catalogue-google-calendar.md"),
            ("Gmail", "catalogue-gmail.md"),
            ("Weather", "catalogue-weather.md"),
            ("Smart Energy", "catalogue-smart-energy.md"),
            ("Reachy Mini", "catalogue-reachy-mini.md"),
            ("Anomaly Detector", "catalogue-anomaly-detector.md"),
            ("Device Manuals", "catalogue-manual.md"),
            ("Doc → PPTX", "catalogue-doc-to-pptx.md"),
            ("Time-Series Collector", "catalogue-timeseries.md"),
        ],
    ),
    # ("Reference", "reference", [
    #    ("REST & WebSocket API", "api.md"),
    #    ("Prometheus Monitoring", "prometheus.md"),
    #    ("MQTT Topics",          "mqtt_topics.md"),
    #    ("Python API",           "python-api.md"),
    # ]),
    # ("JS/TS Docs ↗",  "https://waldiez.github.io/wactorz/api/js/"),
    # ("Python Docs ↗", "https://waldiez.github.io/wactorz/api/python/"),
]

# ── HTML template ──────────────────────────────────────────────────────────────
TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <title>{title} — Wactorz</title>
  <meta name="description" content="Wactorz — Actor-model multi-agent AI framework"/>
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="Wactorz" />
  <meta property="og:title" content="{title} — Wactorz" />
  <meta property="og:description" content="Spawn, coordinate and monitor AI agents at runtime. Python · MQTT." />
  <meta property="og:image" content="https://waldiez.io/images/wactorz/og.png" />
  <meta property="og:image:width" content="1200" />
  <meta property="og:image:height" content="630" />
  <meta property="og:image:alt" content="The Wactorz mark beside its name and what it does" />
  <meta name="twitter:card" content="summary_large_image" />
  <link rel="icon" href="https://waldiez.io/images/wactorz/favicon.svg" type="image/svg+xml" />
  <link rel="icon" href="https://waldiez.github.io/media/images/wactorz/icon.ico" />
  <link rel="preconnect" href="https://fonts.googleapis.com"/>
  <link href="https://fonts.googleapis.com/css2?family=Chakra+Petch:wght@300;400;500;600;700&family=JetBrains+Mono:wght@300;400;500&display=swap" rel="stylesheet"/>
  <style>
    *,*::before,*::after{{box-sizing:border-box;margin:0;padding:0}}
    :root{{
      --bg:#05080e;--bg2:#080d1a;--bg3:#0d1426;
      --border:#1a2140;--border-hi:#2a3560;
      --blue:#4f8ef7;--cyan:#00d4ff;
      --text:#dde3f0;--muted:#5a6890;--muted-hi:#8899bb;
      --mono:'JetBrains Mono',monospace;
      --display:'Chakra Petch',sans-serif;
    }}
    html{{scroll-behavior:smooth}}
    body{{background:var(--bg);color:var(--text);font-family:var(--mono);font-size:.9rem;line-height:1.75;display:flex;flex-direction:column;min-height:100vh}}
    ::-webkit-scrollbar{{width:5px}}
    ::-webkit-scrollbar-thumb{{background:var(--border-hi);border-radius:3px}}

    /* ── Nav bar ── */
    .topbar{{position:sticky;top:0;z-index:50;display:flex;align-items:center;justify-content:space-between;padding:0 1.5rem;height:52px;border-bottom:1px solid var(--border);background:rgba(5,8,14,.88);backdrop-filter:blur(10px)}}
    .topbar-logo{{font-family:var(--display);font-weight:600;font-size:.95rem;letter-spacing:.06em;color:#fff;text-decoration:none;display:flex;align-items:center;gap:.5rem}}
    .topbar-links{{display:flex;gap:.1rem}}
    .topbar-links a{{font-family:var(--mono);font-size:.75rem;color:var(--muted-hi);text-decoration:none;padding:.3rem .65rem;border-radius:3px;border:1px solid transparent;transition:all .15s}}
    .topbar-links a:hover,.topbar-links a.active{{color:var(--text);border-color:var(--border-hi);background:rgba(79,142,247,.07)}}

    /* ── Layout ── */
    .layout{{display:flex;flex:1}}

    /* ── Sidebar ── */
    .sidebar{{width:220px;flex-shrink:0;border-right:1px solid var(--border);padding:1.5rem 0;overflow-y:auto;position:sticky;top:52px;height:calc(100vh - 52px);background:var(--bg2)}}
    .sidebar-group{{margin-bottom:1.25rem}}
    .sidebar-label{{font-family:var(--display);font-size:.68rem;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);padding:.1rem 1.25rem .4rem;font-weight:500}}
    /* Collapsible groups: only the active section is open by default */
    details.sidebar-group > summary.sidebar-label{{cursor:pointer;list-style:none;display:flex;align-items:center;justify-content:space-between;user-select:none;transition:color .15s}}
    details.sidebar-group > summary.sidebar-label::-webkit-details-marker{{display:none}}
    details.sidebar-group > summary.sidebar-label::after{{content:'▸';font-size:.6rem;color:var(--muted);transition:transform .15s;transform:translateY(-1px)}}
    details.sidebar-group[open] > summary.sidebar-label::after{{content:'▾'}}
    details.sidebar-group > summary.sidebar-label:hover{{color:var(--muted-hi)}}
    .sidebar a{{display:block;font-size:.8rem;color:var(--muted-hi);text-decoration:none;padding:.32rem 1.25rem;border-left:2px solid transparent;transition:all .15s}}
    .sidebar a:hover{{color:var(--text);border-left-color:var(--border-hi);background:rgba(79,142,247,.04)}}
    .sidebar a.active{{color:var(--blue);border-left-color:var(--blue);background:rgba(79,142,247,.06)}}
    .sidebar a.external{{color:var(--muted);font-size:.76rem}}

    /* ── Content ── */
    .content{{flex:1;padding:3rem 3.5rem 5rem;max-width:860px;min-width:0}}

    /* ── Typography ── */
    .content h1{{font-family:var(--display);font-size:2rem;font-weight:700;letter-spacing:-.02em;color:#fff;margin-bottom:1rem;line-height:1.15}}
    .content h2{{font-family:var(--display);font-size:1.35rem;font-weight:600;color:#fff;margin:2.5rem 0 .75rem;padding-bottom:.4rem;border-bottom:1px solid var(--border)}}
    .content h3{{font-family:var(--display);font-size:1.05rem;font-weight:500;color:var(--text);margin:1.75rem 0 .5rem}}
    .content h4{{font-family:var(--display);font-size:.9rem;font-weight:500;color:var(--muted-hi);margin:1.25rem 0 .35rem}}
    .content p{{margin-bottom:1rem;color:var(--text)}}
    .content a{{color:var(--blue);text-decoration:none}}
    .content a:hover{{text-decoration:underline}}
    .content ul,.content ol{{margin:.5rem 0 1rem 1.5rem}}
    .content li{{margin:.25rem 0}}
    .content strong{{color:#fff;font-weight:500}}
    .content em{{color:var(--muted-hi)}}
    .content hr{{border:none;border-top:1px solid var(--border);margin:2rem 0}}

    /* ── Code ── */
    .content code{{font-family:var(--mono);font-size:.82em;background:var(--bg3);color:var(--cyan);padding:.15em .4em;border-radius:3px;border:1px solid var(--border)}}
    .content pre{{background:var(--bg3);border:1px solid var(--border);border-radius:4px;padding:1.25rem 1.5rem;overflow-x:auto;margin:1rem 0 1.5rem;position:relative}}
    .content pre code{{background:none;border:none;padding:0;color:var(--text);font-size:.83rem;line-height:1.7}}

    /* ── Pygments syntax highlight overrides ── */
    .highlight .hll{{background:#1a2140}}
    .highlight .c,.highlight .ch,.highlight .cm,.highlight .cp,.highlight .cpf,.highlight .cs{{color:#546e7a;font-style:italic}}
    .highlight .k,.highlight .kc,.highlight .kd,.highlight .kn,.highlight .kp,.highlight .kr,.highlight .kt{{color:#c792ea}}
    .highlight .s,.highlight .s1,.highlight .s2,.highlight .sb,.highlight .sc,.highlight .dl,.highlight .sd,.highlight .se,.highlight .sh,.highlight .si,.highlight .sx,.highlight .sr,.highlight .ss{{color:#c3e88d}}
    .highlight .n{{color:var(--text)}}
    .highlight .na,.highlight .nb,.highlight .nc,.highlight .nd,.highlight .ne,.highlight .nf,.highlight .nl,.highlight .nn{{color:#82aaff}}
    .highlight .mi,.highlight .mf,.highlight .mh,.highlight .mo{{color:#f78c6c}}
    .highlight .o,.highlight .ow{{color:#89ddff}}
    .highlight .p{{color:var(--text)}}

    /* ── Blockquote / admonition ── */
    .content blockquote{{border-left:3px solid var(--blue);margin:1rem 0;padding:.75rem 1.25rem;background:rgba(79,142,247,.05);color:var(--muted-hi)}}

    /* ── Tables ── */
    .content table{{width:100%;border-collapse:collapse;margin:1rem 0 1.5rem;font-size:.83rem}}
    .content th{{background:var(--bg3);color:var(--text);font-weight:500;padding:.6rem 1rem;border:1px solid var(--border);text-align:left}}
    .content td{{padding:.5rem 1rem;border:1px solid var(--border);color:var(--muted-hi)}}
    .content tr:hover td{{background:rgba(79,142,247,.03)}}

    /* ── Footer ── */
    footer{{border-top:1px solid var(--border);padding:1.25rem 2rem;font-family:var(--mono);font-size:.75rem;color:var(--muted);display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:.5rem}}
    footer a{{color:var(--muted-hi);text-decoration:none}}
    footer a:hover{{color:var(--text)}}

    /* ── Responsive ── */
    @media(max-width:768px){{
      .sidebar{{display:none}}
      .content{{padding:2rem 1.25rem 4rem}}
    }}
  </style>
</head>
<body>
<header class="topbar">
  <a href="{root}index.html" class="topbar-logo">Wactorz</a>
  <nav class="topbar-links">
    <a href="https://github.com/waldiez/wactorz">GitHub</a>
    <a href="https://pypi.org/project/wactorz/">PyPI</a>
  </nav>
</header>

<div class="layout">
  <aside class="sidebar">
{sidebar}
  </aside>
  <main class="content">
{body}
  </main>
</div>

<footer>
  <span>Wactorz &mdash; Apache-2.0 &mdash; <a href="https://github.com/waldiez/wactorz">GitHub</a></span>
  <span>Built with <a href="https://github.com/waldiez/wactorz/blob/main/scripts/build_docs.py">build_docs.py</a></span>
</footer>
</body>
</html>
"""


# ── Markdown renderer ──────────────────────────────────────────────────────────


def _ensure_markdown() -> bool:
    try:
        import markdown  # noqa: F401

    except ImportError:
        print("[build_docs] installing markdown + pygments …")
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", "-q", "markdown", "pygments"]
        )
        return True
    else:
        return True


def render_md(text: str) -> str:
    import markdown
    from markdown.extensions.codehilite import CodeHiliteExtension

    md = markdown.Markdown(
        extensions=[
            "fenced_code",
            "tables",
            "toc",
            "admonition",
            "attr_list",
            CodeHiliteExtension(css_class="highlight", guess_lang=True, noclasses=False),
        ]
    )
    return md.convert(text)


# ── Nav helpers ───────────────────────────────────────────────────────────────


def _md_to_html_path(md_file: str) -> str:
    """'development.md' → 'development.html'"""
    return re.sub(r"\.md$", ".html", md_file)


#: Where a page the site does not build is read instead: its Markdown, rendered
#: on GitHub, which is also where the README sends readers for those pages.
GITHUB_DOCS = "https://github.com/waldiez/wactorz/blob/main/docs/"

#: A link from one docs page to another as the sources write it: a bare
#: `name.md`, perhaps with a `#fragment`. A link with a scheme or a path is left
#: alone, and one inside a code block cannot match, its quotes being escaped.
_DOC_LINK = re.compile(r'href="([A-Za-z0-9_-]+\.md)(#[^"]*)?"')


def _doc_link_target(match: re.Match[str], root: str, built: dict[str, str]) -> str:
    """The href for one link to a sibling page: its built page, or its source."""
    name, fragment = match.group(1), match.group(2) or ""
    subdir = built.get(name)
    if subdir is None:
        return f'href="{GITHUB_DOCS}{name}{fragment}"'
    return f'href="{root}{subdir}/{_md_to_html_path(name)}{fragment}"'


def link_docs_pages(html: str, root: str, built: dict[str, str]) -> str:
    """Point links to sibling `.md` pages at what the site actually serves.

    The sources link to each other as `.md`, so the links work where GitHub
    renders them. The site serves `.html`, so left as written they 404 there.
    `built` maps each page the site builds to its section.
    """
    return _DOC_LINK.sub(lambda m: _doc_link_target(m, root, built), html)


def build_sidebar(active_md: str, active_subdir: str, root: str = "../") -> str:
    lines: list[str] = []
    for item in NAV:
        label = item[0]
        if len(item) == 2:
            url = item[1]
            lines.append(
                f'    <a href="{url}" class="external" target="_blank" rel="noopener">{label}</a>'
            )
        else:
            subdir, children = item[1], item[2]
            # A collapsible group; only the section containing the current page
            # is open by default, so the sidebar stays uncluttered for newcomers.
            is_active_group = any(
                child_md == active_md and subdir == active_subdir for _, child_md in children
            )
            open_attr: str = " open" if is_active_group else ""
            lines.append(f'    <details class="sidebar-group"{open_attr}>')
            lines.append(f'      <summary class="sidebar-label">{label}</summary>')
            for child_label, child_md in children:
                href = f"{root}{subdir}/{_md_to_html_path(child_md)}"
                cls = "active" if child_md == active_md and subdir == active_subdir else ""
                lines.append(f'      <a href="{href}" class="{cls}">{child_label}</a>')
            lines.append("    </details>")
    return "\n".join(lines)


def extract_title(md_text: str, fallback: str) -> str:
    m = re.search(r"^#\s+(.+)$", md_text, re.MULTILINE)
    return m.group(1).strip() if m else fallback


# ── Build ─────────────────────────────────────────────────────────────────────


def collect_pages() -> list[tuple[str, str, Path]]:
    """Return (subdir, md_filename, path) for all pages referenced in NAV."""
    pages = []
    for item in NAV:
        if len(item) == 3:
            subdir, children = item[1], item[2]
            for _, child_md in children:
                pages.append((subdir, child_md, DOCS / child_md))
    return pages


def _redirect(target: str) -> str:
    return f'<!DOCTYPE html><meta http-equiv="refresh" content="0; url={target}"><a href="{target}">{target}</a>\n'


#: A 1x1 transparent ICO, for a checkout whose frontend has no icon.
_PLACEHOLDER_ICO = bytes.fromhex(
    "000001000100010100000100010030000000160000002800000001000000020000000100010000"
    "000000080000000000000000000000020000000000000000000000ffffff000000000000000000"
)


def write_favicon(site_dir: Path, public: Path = ROOT / "frontend" / "public") -> None:
    """Give the site the dashboard's icon, copied on every build so a changed one reaches it.

    Where the frontend has no icon, a placeholder keeps the dev server free of 404s.
    """
    favicon = site_dir / "favicon.ico"
    for candidate in (public / "icon.ico", public / "favicon.ico"):
        if candidate.exists():
            shutil.copy(candidate, favicon)
            return
    favicon.write_bytes(_PLACEHOLDER_ICO)


def _write(path: Path, text: str) -> None:
    """Write `text` with LF line endings, so a build on Windows matches one on Linux."""
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def render(site_dir: Path) -> None:
    """Write the Markdown pages, landing page and assets into `site_dir`.

    Writes into whatever is there and removes nothing, so it is meant for an
    empty directory: `build` renders into a temporary one and mirrors the result.
    """
    _ensure_markdown()

    site_dir.mkdir(parents=True, exist_ok=True)

    # Copy assets
    assets_src = DOCS / "assets"
    if assets_src.is_dir():
        shutil.copytree(assets_src, site_dir / "assets", dirs_exist_ok=True)

    write_favicon(site_dir)

    # Copy landing page, stamping the current version into the badge
    version = _get_version()
    landing = DOCS / "_landing.html"
    if landing.exists():
        text = landing.read_text(encoding="utf-8")
        # Stage word preserved, not assumed — see sync_versions.update_docs_landing.
        text = re.sub(r"v\d+\.\d+\.\d+ · (\w+)", lambda m: f"v{version} · {m.group(1)}", text)
        _write(site_dir / "index.html", text)
        print(f"  landing  → index.html  (v{version})")

    # Write versions.json with the current release

    versions = [
        {"version": "latest", "title": "latest", "aliases": ["stable"]},
        {"version": version, "title": version},
    ]
    _write(site_dir / "versions.json", json.dumps(versions, indent=2) + "\n")
    print(f"  versions → versions.json  (v{version})")

    # Render each markdown page into its subdir
    first_per_subdir: dict[str, str] = {}
    built = {md_name: subdir for subdir, md_name, _path in collect_pages()}
    for subdir, md_name, md_path in collect_pages():
        out_dir = site_dir / subdir
        out_dir.mkdir(parents=True, exist_ok=True)
        first_per_subdir.setdefault(subdir, md_name)

        if not md_path.exists():
            print(f"  [skip]   {md_name} not found")
            continue

        text = md_path.read_text(encoding="utf-8")
        title = extract_title(text, md_name.replace(".md", "").replace("-", " ").title())
        root = "../"  # all content pages are exactly one level deep
        body = link_docs_pages(render_md(text), root, built)
        sidebar = build_sidebar(md_name, subdir, root)

        html = TEMPLATE.format(title=title, sidebar=sidebar, body=body, root=root)
        out = out_dir / _md_to_html_path(md_name)
        _write(out, html)
        print(f"  {md_name:<30} → {subdir}/{out.name}")

    # index.html redirect for each subdir → first page
    for subdir, first_md in first_per_subdir.items():
        idx = site_dir / subdir / "index.html"
        first_html = _md_to_html_path(first_md)
        _write(idx, _redirect(f"./{first_html}"))
        print(f"  index    → {subdir}/index.html → {first_html}")


#: The API reference's folder. `--full` writes it and `.gitignore` keeps it out of
#: the repository, so the Markdown build neither writes, removes nor compares it.
API_DIR = "api"


def _tree(root: Path) -> dict[str, bytes]:
    """Every file under `root` but the API reference, by its POSIX path, with its bytes."""
    if not root.is_dir():
        return {}
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and p.relative_to(root).parts[0] != API_DIR
    }


def compare(clean: Path, site_dir: Path) -> tuple[list[str], list[str], list[str]]:
    """What `site_dir` lacks, has beyond, and has different from the clean build in `clean`."""
    want, have = _tree(clean), _tree(site_dir)
    missing = sorted(want.keys() - have.keys())
    extra = sorted(have.keys() - want.keys())
    changed = sorted(name for name in want.keys() & have.keys() if want[name] != have[name])
    return missing, extra, changed


def _mirror(clean: Path, site_dir: Path) -> None:
    """Make `site_dir` match `clean`, leaving the API reference alone."""
    missing, extra, changed = compare(clean, site_dir)
    for name in missing + changed:
        target = site_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(clean / name, target)
    for name in extra:
        (site_dir / name).unlink()
        print(f"  removed  {name}")
    # Folders the clean build no longer has, deepest first.
    for folder in sorted((p for p in site_dir.rglob("*") if p.is_dir()), reverse=True):
        if folder.relative_to(site_dir).parts[0] != API_DIR and not any(folder.iterdir()):
            folder.rmdir()


def build(site_dir: Path = SITE) -> None:
    """Build the Markdown site into `site_dir`, removing what a clean build would not write."""
    with tempfile.TemporaryDirectory(prefix="wactorz-docs-") as tmp:
        render(Path(tmp))
        site_dir.mkdir(parents=True, exist_ok=True)
        _mirror(Path(tmp), site_dir)
    print(f"\n✓  site built → {site_dir}")


def check(site_dir: Path = SITE) -> list[str]:
    """How `site_dir` differs from a clean build of the sources, one line each; empty when it matches."""
    with tempfile.TemporaryDirectory(prefix="wactorz-docs-") as tmp:
        render(Path(tmp))
        missing, extra, changed = compare(Path(tmp), site_dir)
    return (
        [f"missing  {name}" for name in missing]
        + [f"extra    {name}" for name in extra]
        + [f"stale    {name}" for name in changed]
    )


# ── JS/TS docs ─────────────────────────────────────────────────────────────────


#: What the API reference writes where a link needs the docs site's root. Its
#: pages sit at different depths, and neither pdoc nor typedoc makes a link it
#: was configured with relative to the page it lands on.
DOCS_ROOT_MARK = "@docs/"


def resolve_docs_root(html: str, depth: int) -> str:
    """Point `html`'s links to the docs root at it, from a page `depth` folders down."""
    return html.replace(f'href="{DOCS_ROOT_MARK}', f'href="{"../" * depth}')


def _resolve_docs_root_in(out_dir: Path, site_dir: Path) -> None:
    """Resolve the root mark in every page under `out_dir`."""
    for html_file in out_dir.rglob("*.html"):
        text = html_file.read_text(encoding="utf-8")
        if DOCS_ROOT_MARK not in text:
            continue
        depth = len(html_file.parent.relative_to(site_dir).parts)
        html_file.write_text(resolve_docs_root(text, depth), encoding="utf-8")


def build_jsdocs(site_dir: Path = SITE) -> None:
    frontend_dir = ROOT / "frontend"
    out_dir = site_dir / "api" / "js"
    if not frontend_dir.is_dir():
        print("  [skip] frontend/ not found")
        return
    print("  building typedoc …")
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        r = subprocess.run(
            ["bun", "run", "docs"],
            cwd=frontend_dir,
            check=False,
            env={**os.environ, "FORCE_COLOR": "0"},
        )
    except FileNotFoundError:
        print("  [skip] bun not found")
        return
    if r.returncode != 0:
        print("  [warn] typedoc failed")
        return
    # typedoc --out is hardcoded to ../site/api/js (relative to frontend/);
    # copy the result into the docs tree.
    js_src = ROOT / "site" / "api" / "js"
    if js_src.is_dir():
        shutil.copytree(js_src, out_dir, dirs_exist_ok=True)
        _resolve_docs_root_in(out_dir, site_dir)
        print("  typedoc  → static/docs/api/js/")
    else:
        print(f"  [warn] typedoc output not found at {js_src.relative_to(ROOT)}")


def build_pydocs(site_dir: Path = SITE) -> None:
    out_dir = site_dir / "api" / "python"
    print("  building pydoc …")
    try:
        import pdoc.render  # optional dependency: the docs extra
    except ImportError:
        print("  [skip] pdoc not installed (pip install 'wactorz[docs]')")
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        # The docs site's look: its colours, fonts and top bar (docs/api-theme).
        pdoc.render.configure(
            template_directory=API_THEME / "pdoc",
            favicon="https://waldiez.github.io/media/images/wactorz/icon.ico",
            footer_text="Wactorz",
        )
        pdoc.pdoc("wactorz", output_directory=out_dir)
    except Exception as exc:
        print(f"  [warn] pdoc failed: {exc}")
        return
    _resolve_docs_root_in(out_dir, site_dir)
    print("  pydoc    → static/docs/api/python/")


# ── Watcher ────────────────────────────────────────────────────────────────────

WATCH_PATTERNS = {".py", ".md", ".html", ".css", ".json", ".yaml", ".yml"}
WATCH_IGNORE = {"__pycache__", ".git", ".mypy_cache", ".ruff_cache", ".pytest_cache"}
WATCH_DIRS = [DOCS, ROOT / "wactorz"]


def _start_watcher() -> None:
    """Watch core source + docs/ and rebuild on changes. Uses watchdog when available, falls back to polling."""
    if HAS_WATCHDOG:
        _start_watchdog_watcher()
    else:
        print("  [reload] watchdog not installed, falling back to polling (pip install watchdog)")
        t = threading.Thread(target=_poll_and_rebuild, daemon=True)
        t.start()


def _poll_and_rebuild(interval: float = 1.0) -> None:
    def _snapshot() -> dict[str, Any]:
        result = {}
        for d in WATCH_DIRS:
            if d.exists():
                result.update({p: p.stat().st_mtime for p in d.rglob("*") if p.is_file()})
        return result

    known = _snapshot()
    while True:
        time.sleep(interval)
        try:
            current = _snapshot()
        except OSError:
            continue
        if current != known:
            for p in current:
                if current[p] != known.get(p):
                    print(f"  [reload] {Path(p).relative_to(ROOT)}")
            known = current
            try:
                build()
            except Exception as exc:
                print(f"  [reload] build error: {exc}")


def _start_watchdog_watcher() -> None:
    class _RebuildHandler(FileSystemEventHandler):
        def __init__(self) -> None:
            super().__init__()
            self._timer: threading.Timer | None = None
            self._last = 0.0

        def _should_watch(self, path: str) -> bool:
            p = Path(path)
            if not any(p.name.endswith(ext) for ext in WATCH_PATTERNS):
                return False
            return not any(part in WATCH_IGNORE for part in p.parts)

        def _schedule(self, path: str) -> None:
            if time.time() - self._last < 2.0:
                return
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(0.5, self._rebuild, args=(path,))
            self._timer.start()

        def _rebuild(self, path: str) -> None:
            self._last = time.time()
            try:
                print(f"  [reload] {Path(path).relative_to(ROOT)}")
            except ValueError:
                print(f"  [reload] {path}")
            try:
                build()
            except Exception as exc:
                print(f"  [reload] build error: {exc}")

        def on_modified(self, event: FileSystemEvent) -> None:
            if not event.is_directory and self._should_watch(str(event.src_path)):
                self._schedule(str(event.src_path))

        def on_created(self, event: FileSystemEvent) -> None:
            if not event.is_directory and self._should_watch(str(event.src_path)):
                self._schedule(str(event.src_path))

        def on_deleted(self, event: FileSystemEvent) -> None:
            if not event.is_directory and self._should_watch(str(event.src_path)):
                self._schedule(str(event.src_path))

    handler = _RebuildHandler()
    observer = Observer()
    for d in WATCH_DIRS:
        if d.exists():
            observer.schedule(handler, str(d), recursive=True)
            print(f"  watching {d.relative_to(ROOT)}/")
    observer.daemon = True
    observer.start()


# ── Serve ──────────────────────────────────────────────────────────────────────


def serve(port: int = 8001, full: bool = False, reload: bool = False) -> None:
    build()
    if full:
        build_jsdocs()
        build_pydocs()

    if reload:
        _start_watcher()

    os.chdir(SITE)
    handler = http.server.SimpleHTTPRequestHandler

    class _Handler(handler):
        def log_message(self, fmt: str, *args: Any) -> None:
            msg = str(args[0]) if args else ""
            if not any(x in msg for x in (".js", ".css", ".woff", ".png", ".ico", ".svg")):
                super().log_message(fmt, *args)

        def translate_path(self, path: str) -> str:
            # strip query string
            path = path.split("?", 1)[0].split("#", 1)[0]
            result = super().translate_path(path)
            # serve index.html for bare directory paths

            p = Path(result)
            if p.is_dir():
                idx = p / "index.html"
                if idx.exists():
                    return str(idx)
            return result

    with http.server.HTTPServer(("", port), _Handler) as httpd:
        url = f"http://localhost:{port}/"
        print(f"\n  docs      → {url}")
        print(f"  guide     → {url}guide/")
        print(f"  api/js    → {url}api/js/")
        print(f"  api/python→ {url}api/python/")
        print("\nPress Ctrl-C to stop.\n")
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Wactorz docs builder")
    parser.add_argument(
        "--serve",
        nargs="?",
        const=8001,
        type=int,
        metavar="PORT",
        help="serve after building (default port 8001)",
    )
    parser.add_argument("--full", action="store_true", help="also build typedoc and pydoc")
    parser.add_argument(
        "--check",
        action="store_true",
        help="compare static/docs with a clean build, writing nothing; exit 1 if they differ",
    )
    parser.add_argument(
        "--reload", action="store_true", help="watch docs/ and rebuild on changes (implies --serve)"
    )
    args = parser.parse_args()

    # The build prints arrows; a Windows console's default code page has none.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    if args.check:
        problems = check()
        if problems:
            print()
            print("static/docs does not match a clean build of docs/:")
            for line in problems:
                print(f"  {line}")
            print("Run 'make docs-build' and commit static/docs.")
            sys.exit(1)
        print()
        print("static/docs matches a clean build.")
        sys.exit(0)

    if args.reload:
        args.serve = args.serve or 8001

    if args.serve is not None:
        serve(args.serve, full=args.full, reload=args.reload)
    else:
        build()
        if args.full:
            build_jsdocs()
            build_pydocs()
