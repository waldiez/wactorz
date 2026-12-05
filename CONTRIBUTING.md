# Contributing to Wactorz

First off — thank you. Wactorz is built in the open and every contribution matters.

## Ways to Contribute

- **Bug reports** — open a [GitHub issue](https://github.com/waldiez/wactorz/issues/new?template=bug_report.yml)
- **Feature requests** — open a [feature issue](https://github.com/waldiez/wactorz/issues/new?template=feature_request.yml)
- **Code** — fork → branch → PR
- **Docs** — the `docs/` directory is Markdown built by `scripts/build_docs.py`; PRs welcome
- **Testing** — add test cases in `tests/`

## Development Setup

```bash
# --filter=blob:none: every commit and branch, with older versions of files
# fetched only when something reads them (a log of a file, a checkout of an old
# commit). A fraction of a full clone's download.
git clone --filter=blob:none https://github.com/waldiez/wactorz
cd wactorz

# Python (editable install with all extras and dev tooling). With uv on PATH
# this installs the versions pinned in uv.lock into .venv; without it, pip
# installs from the ranges in pyproject.toml. Either way the other make targets
# use .venv. USE_UV=0 forces pip.
make install-dev

# Frontend: make build-frontend also copies the build into a non-editable install
make install-frontend
make build-frontend
# Without make (PowerShell): with the editable install above, this is the same
#   cd frontend; bun install; bun run build; cd ..

# Docs (optional — only needed if you change docs/ source files)
# make docs-build    → regenerates static/docs/ (guide + reference pages)
# API reference docs (JS/Python) are not committed; they are built
# by CI and published to https://docs.waldiez.io/wactorz/api/python/
# and https://docs.waldiez.io/wactorz/api/js/
```

**Dependencies.** `pyproject.toml` keeps ranges, because Wactorz is installed as
a library too. `uv.lock` pins them for development and CI: after changing a
dependency, run `make lock` and commit `uv.lock` (CI refuses one that does not
match), and `make audit` checks the locked versions for known vulnerabilities.
One CI job still installs with plain pip and no lockfile, as users do. The
packages agents install while running, locally and on edge nodes, go through
pip on purpose: it is on every machine Wactorz runs on, and uv is not.

Run the tests and linters:

```bash
make test           # Python + frontend tests
make lint           # Python + frontend lint gates (lint-py, lint-frontend for one side)
```

There is also an end-to-end suite that runs the real thing — a broker, the app
as a process, a node deployed over SSH, and a browser. It starts all of it
itself. It is not part of `make test` and is not a required check; run it when
you have changed something it covers:

```bash
make e2e-setup      # once: Playwright and the browser it drives
make e2e            # needs Docker
```

See `e2e/README.md` for what it covers and how to add a journey.

## Pull Request Process

1. Fork the repo and create a branch: `git checkout -b feat/my-feature`
2. Make your changes — keep commits focused and atomic
3. Run tests: `make test`
4. Update docs if your change affects public API or behaviour
5. Open a PR against `dev` — fill in the PR template

**PR title format:** `type: short description`
Types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`

## Code Style

- **Python**: `make lint-py` — ruff format + lint gate, and basedpyright over the package, tests and scripts
- **TypeScript**: `make lint-frontend` — Prettier, ESLint and `tsc` typecheck

Install the commit hooks to run these on every commit: `make precommit-install`. They run
through [prek](https://github.com/j178/prek), a faster drop-in for pre-commit that reads the
same `.pre-commit-config.yaml`; it comes with `make install-dev`. The hooks use the
project's `.venv` whether or not it is activated, and run the tests git knows about: a new
test file you have not staged is left out, since the hook sets your other unstaged changes
aside and the file would run without the code it tests.

## Commit Messages

Follow [Conventional Commits](https://www.conventionalcommits.org/):

```
feat(agents): add WizAgent coin economy tracking
fix(mqtt): handle connack timeout with TCP bridge fallback
docs: update MQTT topics reference for 0.2.0
```

## Project Layout

```
wactorz/          Python package source
├── agents/         Built-in agent implementations
├── core/           Actor base, registry, supervisor
└── interfaces/     CLI, REST, Discord, WhatsApp, Telegram interfaces

frontend/           Web card dashboard (TypeScript + Vite)
docs/               Documentation (MkDocs + custom landing page)
tests/              Python test suite
```

## Adding a New Agent

1. Create `wactorz/agents/my_agent.py` — extend `Actor` or `LLMAgent`
2. Register it in `wactorz/cli.py` via `system.supervisor.supervise(...)`
3. Add docs in `docs/agents.md`
4. Add a test if the agent has non-trivial logic

## Questions?

Open a [Discussion](https://github.com/waldiez/wactorz/discussions) or reach us at development@waldiez.io.
