# Installation

Wactorz requires Python 3.11 or later and a running MQTT broker (Mosquitto). The `wactorz` command starts the actor system and the web dashboard. On Windows, see also [Windows](windows.md).

Check your Python first:

```bash
python3 --version   # Windows: py --version
```

Python 3.10 and earlier cannot install current releases: pip stops with `requires a different Python`. Install a newer Python and make the virtual environment again with it.

---

## Install

#### From PyPI

```bash
python3 -m venv .venv
.venv/bin/pip install "wactorz[all]"    # Windows: .venv\Scripts\pip
```

#### Latest from GitHub

```bash
pip install "wactorz[all] @ git+https://github.com/waldiez/wactorz.git"
```

#### From source (editable)

```bash
git clone --filter=blob:none https://github.com/waldiez/wactorz
cd wactorz
pip install -e ".[all]"
```

---

## Optional dependencies

The `[all]` extra installs everything except the heavier stacks, `ml` and `vision`. Install individual extras as needed:

| Extra | Installs | Needed for |
|---|---|---|
| `wactorz[anthropic]` | `anthropic` | `--llm anthropic` (default) |
| `wactorz[openai]` | `openai` | `--llm openai` |
| `wactorz[google]` | `google-genai` | `--llm gemini` |
| `wactorz[bedrock]` | `aiobotocore`, `botocore[crt]` | `--llm bedrock` (the CRT is for `aws login` profiles) |
| `wactorz[discord]` | `discord.py` | `--interface discord` |
| `wactorz[whatsapp]` | `twilio` | `--interface whatsapp` |
| `wactorz[telegram]` | `python-telegram-bot` | `--interface telegram` |
| `wactorz[mcp]` | `mcp` | MCP-compatible clients |
| `wactorz[tts]` | `edge-tts` | text-to-speech support |
| `wactorz[cron]` | `croniter` | cron-expression schedules |
| `wactorz[data]` | `pandas` | query results as a DataFrame |
| `wactorz[vision]` | `opencv-python` | camera capture in generated code |
| `wactorz[ml]` | `ultralytics`, `torch`, `numpy` | webcam detection pipelines |
| `wactorz[all]` | all of the above except `ml` and `vision` | recommended starting point |

> **Tip:** You only need to install the dep for the provider you actually use. If you plan to switch providers, install `wactorz[all]` once and set the active provider via `--llm` flag or `LLM_PROVIDER` in `.env`.

---

## Quick start

```bash
# 1. Create a .env file with your LLM key (see Configuration below).
#    From a clone, start from the template; otherwise create .env yourself.
cp .env.template .env
# edit .env and set LLM_API_KEY (or whichever provider you use)

# 2. Run an MQTT broker for this machine only, if you do not have one
docker run -d --name mosquitto -p 127.0.0.1:1883:1883 eclipse-mosquitto:2.1.4-alpine mosquitto -c /mosquitto-no-auth.conf

# 3. Start Wactorz, from the folder that holds .env
wactorz

# 4. Open the web dashboard
# http://localhost:8888
```

That's it. The CLI interface starts in your terminal and the web dashboard opens at `localhost:8888`. Both can be used simultaneously.

The broker in step 2 accepts anyone who can reach it, so it is published on `127.0.0.1` only. Before nodes or other machines connect to it, give it accounts: the Docker Compose stack below does, with `MQTT_USERNAME` and `MQTT_PASSWORD`, and [Security](security.md) covers the rest.

#### Switch interface or provider

```bash
# Use Gemini instead of Claude
wactorz --llm gemini --gemini-model gemini-3.5-flash-lite

# Or a model on Amazon Bedrock, with AWS's own credentials
LLM_MODEL=global.amazon.ergo-1.0 BEDROCK_REGION=eu-central-1 wactorz --llm bedrock

# Discord bot
wactorz --interface discord   # the token is DISCORD_BOT_TOKEN, in .env or the environment

# Hot-reload during development (restarts on source file changes)
wactorz --reload
```

---

## Upgrading

Upgrade the way you installed:

```bash
# From PyPI
.venv/bin/pip install --upgrade "wactorz[all]"

# From source
git pull
pip install -e ".[all]"

# Docker Compose from the repository
git pull
docker compose --profile python up -d --build

# Docker Hub image
docker compose pull
docker compose up -d
```

The Home Assistant add-on updates from its page in Home Assistant.

Main and its edge nodes must run the same release series (the same major and minor number), so after an upgrade that changes the minor number, run `/deploy <node>` for every node. Until then main refuses to send them new agents. See [Remote nodes](remote-nodes.md).

Read the **Before you upgrade** section of the [changelog](https://github.com/waldiez/wactorz/blob/main/CHANGELOG.md) for the release you are moving to. For 0.8:

- **Python 3.11 or later**, on main and on every node. Upgrade Python before you upgrade Wactorz.
- **Packages that register agents, pipelines or extensions through entry points load only when named** in `WACTORZ_EXTENSIONS` (`*` loads everything installed, as before). A node reads its own list from `DEPLOY_<NODE>_EXTENSIONS` on main; under Home Assistant, set the add-on's `extensions` option.
- **Redeploy every node** with `/deploy <node>`, as above.

---

## Configuration

Wactorz reads configuration from a `.env` file in the working directory. All values can also be passed as environment variables.

#### Core

```env
# LLM provider — anthropic | openai | ollama | nim | gemini | bedrock
LLM_PROVIDER=anthropic
LLM_MODEL=claude-sonnet-4-6

# API keys — set whichever provider you use
LLM_API_KEY=sk-ant-...
```

#### Home Assistant

```env
HA_URL=http://homeassistant.local:8123
HA_TOKEN=eyJ...              # Long-lived access token from HA profile page
HA_STATE_BRIDGE_PER_ENTITY=0 # 0 = flat topic (default), 1 = per-entity topics
```

#### Interfaces

```env
# Discord
DISCORD_BOT_TOKEN=MTI4...

# WhatsApp (Twilio)
TWILIO_ACCOUNT_SID=ACxxx...
TWILIO_AUTH_TOKEN=...
TWILIO_WHATSAPP_NUMBER=whatsapp:+14155238886

# Telegram
TELEGRAM_BOT_TOKEN=1234567890:AAF...

# REST API auth (optional)
API_KEY=my-secret-key

# MCP server (optional)
WACTORZ_URL=http://localhost:8000
WACTORZ_API_KEY=              # optional; mirrors API_KEY for REST auth
```

#### MQTT broker

```env
# Only needed if using an external broker instead of the embedded one
MQTT_HOST=localhost
MQTT_PORT=1883
# The dev broker authenticates, with defaults (wactorz / wactorz-dev) and bound
# to loopback, so no setup is needed either way: compose injects them for the
# containers, and run.sh applies the same ones when WACTORZ_DEV_MODE=1 for a
# host-run backend. Fill these in to point at a broker of your own instead.
MQTT_USERNAME=
MQTT_PASSWORD=
```

#### Web dashboard

```env
MONITOR_PORT=8888   # dashboard port, default 8888; WS_PORT is read only when this is unset
```

---

## Running Mosquitto via Docker

For a broker on this machine only:

```bash
docker run -d --name mosquitto -p 127.0.0.1:1883:1883 eclipse-mosquitto:2.1.4-alpine mosquitto -c /mosquitto-no-auth.conf
```

Mosquitto 2 accepts no connections from outside its container unless it is given a configuration, which is what `/mosquitto-no-auth.conf` (shipped in the image) does. That configuration allows anonymous clients, so keep it on `127.0.0.1`. For a broker with accounts, use the repository's Docker Compose stack (`docker compose up -d` starts the broker alone), which needs `MQTT_PASSWORD` set in `.env`.

> **Note (Docker Desktop on Windows/Mac):** When services run inside Docker and need to reach the broker on the host, use `host.docker.internal` as the broker hostname instead of `localhost`.

---

## Web UI

The web dashboard at `http://localhost:8888` starts automatically with every `wactorz` invocation. It provides a real-time view of the running system:

- **Agent grid** — live heartbeat status for every registered actor
- **Log stream** — real-time output from all agents via WebSocket
- **Chat** — full conversation interface, equivalent to the CLI
- **Docs** — this documentation at `/docs/`

```bash
# Change the dashboard port
wactorz --monitor-port 9000

# Disable the dashboard entirely
wactorz --no-monitor
```

> **Browser cache:** If you update doc files and still see old content, do a hard refresh: **Ctrl+Shift+R** (Windows/Linux) or **Cmd+Shift+R** (Mac).

---

## MCP

Wactorz includes an optional Model Context Protocol server for local MCP clients. Install the extra, start Wactorz's REST interface, then point your MCP client at the stdio server.

```bash
pip install -e ".[mcp]"

# Terminal 1
wactorz --interface rest --port 8000

# Terminal 2: verify registered tools
python -c "import asyncio, wactorz.interfaces.mcp_server as s; print([t.name for t in asyncio.run(s.mcp.list_tools())])"
```

The registered tools are:

```text
ask_wactorz, ask_agent, list_agents, list_capabilities,
stop_agent,
ha_list_entities, ha_get_state, ha_call_service
```

The `mcp` extra uses MCP Python SDK 2 (`MCPServer`). The server's tool and resource contract is checked through a real stdio client in `tests/test_mcp_sdk.py`; the same tests exercise the Google client's Streamable HTTP transport, stored OAuth token and structured results against a local endpoint.

Test with the MCP Inspector:

```bash
npx @modelcontextprotocol/inspector python -m wactorz.interfaces.mcp_server
```

Use `list_agents`, `ask_wactorz` with `/agents`, and `wactorz://config` as the first read-only checks. Home Assistant tools require `HA_URL` and `HA_TOKEN`; service calls can change real devices, so test read-only tools before `ha_call_service`.

MCP client config:

```json
{
  "mcpServers": {
    "wactorz": {
      "command": "python",
      "args": ["-m", "wactorz.interfaces.mcp_server"],
      "env": {
        "WACTORZ_URL": "http://localhost:8000"
      }
    }
  }
}
```

ChatGPT custom connectors require a remote HTTP/SSE MCP server; this Wactorz MCP entrypoint is currently a local stdio server intended for desktop/editor MCP clients.

---

## Docker

Wactorz ships with a `Dockerfile` and Docker Compose files for running the full stack in containers. Docker is the recommended approach for production deployments and reproducible dev environments.

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Windows/Mac) or Docker Engine (Linux)
- A `.env` file copied from `.env.template` with your secrets filled in

```bash
cp .env.template .env
# edit .env and set MQTT_PASSWORD and LLM_API_KEY
```

The broker carries agent commands and spawned code, so it refuses to start without `MQTT_PASSWORD`.

### Production stack (profiles)

The main `compose.yaml` uses profiles so you only start what you need:

```bash
# Python agents + MQTT
docker compose --profile python up -d

# MQTT broker only (default)
docker compose up -d

# Everything (Python + Home Assistant)
docker compose --profile full up -d
```

| Profile | Services | Ports |
|---|---|---|
| *(default)* | mosquitto | :1883 |
| `python` | + wactorz-python, the code sandbox, Prometheus, Alertmanager | + :8000, :8888, :9090, :9093 |
| `full` | + wactorz-python, the code sandbox, homeassistant | + :8000, :8888, :8123 |

Once running:

| Service | URL |
|---|---|
| Web UI | http://localhost:8888 |
| REST API | http://localhost:8000 |
| Prometheus (`python` profile) | http://localhost:9090 |

### Stopping and teardown

```bash
# Stop services
docker compose --profile python down

# Stop and remove all volumes and persisted data
docker compose --profile python down -v
```

### Rebuilding after code changes or a fresh start

```bash
# Rebuild and restart just the Python app
docker compose --profile python up -d --build wactorz-python

# Full teardown and clean rebuild
docker compose --profile python down -v
docker compose --profile python up -d --build
```

### Development stack

For local development, `compose.dev.yaml` uses development credentials (`wactorz` / `wactorz-dev`), so it needs no `MQTT_PASSWORD`. On its own it starts only the broker, for a backend run on the host (`make dev-full`); the `app` profile adds the backend in a container:

```bash
# Broker only
docker compose -f compose.dev.yaml up -d

# Broker + backend, rebuilt from the checkout
docker compose -f compose.dev.yaml --profile app up -d --build

# View logs
docker compose -f compose.dev.yaml logs -f wactorz

# Stop everything
docker compose -f compose.dev.yaml --profile app down
```

Services started:

| Container | Port | Description |
|---|---|---|
| `wactorz-dev-mosquitto` | :1883 | MQTT broker (TCP) |
| `wactorz-app` (`app` profile) | :8000, :8888 | Python agent system (REST API + Web UI) |

### Environment variables in Docker

Your `.env` file is loaded automatically via `env_file`. The compose files override a few values so services can reach each other by container name instead of `localhost`:

```env
# These are set automatically by compose — do not override in .env
MQTT_HOST=mosquitto         # container name, not localhost
```

---

## Project structure

```
wactorz/                         ← repo root
├── wactorz/                     ← Python package
│   ├── cli.py                   ← entry point (wactorz command)
│   ├── config.py                ← .env loading, CONFIG object
│   ├── web/                     ← web server: dashboard SPA + REST + WS + docs (aiohttp)
│   │   ├── app.py               ← route table, build_app(), entry point
│   │   ├── runtime.py           ← shared mutable state (registry, db, live state)
│   │   ├── api_actors.py        ← /api/actors… handlers
│   │   ├── api_system.py        ← health, cost, config, feed
│   │   ├── api_reset.py         ← /api/reset + factory keep-set
│   │   ├── chat.py              ← chat routing, slash commands, REST chat
│   │   ├── ws.py                ← /ws transport
│   │   ├── mqtt.py              ← broker listener
│   │   ├── events.py            ← topic → state transitions
│   │   ├── cost.py              ← lifetime ledger
│   │   ├── lifecycle.py         ← purges + deletion
│   │   └── static_site.py       ← SPA + docs serving
│   ├── core/
│   │   ├── actor.py             ← Actor base class, Supervisor, persistence
│   │   └── registry.py          ← ActorSystem, ActorRegistry, MQTT publisher
│   │   ├── persistence.py       ← Actor storage to SQlite
│   │   └── migrations.py        ← Migration to nodes
│   │   ├── topic_bus.py         ← Reactive Pub/Sub Coordination Layer
│   ├── agents/
│   │   ├── main/                ← LLM orchestrator package (actor.py + its machinery)
│   │   ├── llm_agent.py         ← LLM base + all providers
│   │   ├── home_assistant_agent.py
│   │   ├── prompts/
│   │   │   └── home_assistant_prompts.py  ← HA LLM system prompts
│   │   ├── home_assistant_state_bridge_agent.py
│   │   ├── home_assistant_map_agent.py
│   │   ├── monitor_agent.py
│   │   ├── installer_agent.py
│   ├── catalogue_agents/        ← pre-built DynamicAgent recipes
│   ├── interfaces/
│   │   ├── chat_interfaces.py   ← CLI, REST, Discord, WhatsApp, Telegram
│   │   └── mcp_server.py        ← MCP tools/resources for compatible clients
├── static/                      ← source docs + frontend SPA
├── state/                       ← agent persistence (created at runtime)
├── Dockerfile                   ← Python app container
├── .dockerignore
├── compose.yaml                 ← production stack (profiles)
├── compose.dev.yaml             ← development stack
├── .env                         ← your config (gitignored)
├── .env.template                ← annotated config template
└── pyproject.toml
```

---

## Development

### Editable install

```bash
git clone --filter=blob:none https://github.com/waldiez/wactorz
cd wactorz
make install-dev

# Start with hot-reload (restarts on .py/.yaml file changes)
.venv/bin/wactorz --reload
```

`make install-dev` uses [uv](https://docs.astral.sh/uv/) when it is installed,
putting the versions pinned in `uv.lock` into `.venv`; without it, pip installs
from the ranges in `pyproject.toml`. It never removes what is already there, so
extras installed by hand survive it. `USE_UV=0` forces pip. After changing a
dependency, `make lock` re-resolves `uv.lock`, and `make audit` checks it for
known vulnerabilities. What agents install at runtime, here and on edge nodes,
always goes through pip.

### Adding a catalog recipe

```bash
# 1. Create the recipe file: an ordinary module defining setup / process /
#    handle_task / cleanup, as any dynamic agent's code does
touch wactorz/catalogue_agents/my_agent.py

# 2. Register it in catalog_agent.py → _build_catalog()
#    code = _load_recipe("my_agent.py")
#    if code:
#        catalog["my-agent"] = { ...spawn config..., "code": code }

# 3. Restart wactorz — recipe is immediately available
@catalog list
@catalog spawn my-agent
```

### Running tests

```bash
make install-dev
make test-py          # or: .venv/bin/python -m pytest tests
```

---

## Debugging

#### Watch all MQTT traffic

```bash
mosquitto_sub -h localhost -p 1883 -t '#' -v
```

#### Watch a specific agent's logs

```bash
mosquitto_sub -h localhost -t 'agents/+/logs' -v
```

#### Check agent status directly

```
@monitor {"action": "status"}
@catalog list
```

#### Read persistence state

The spawn registry, user facts, and pipeline rules now live in SQLite (`state/wactorz.db`), routed automatically by `PersistenceAPI`. Read them with:

```python
python3 -c "
import sqlite3, json
conn = sqlite3.connect('state/wactorz.db')
row = conn.execute(
    \"SELECT value FROM kv_store WHERE agent='main' AND key='_spawned_agents'\"
).fetchone()
spawned = json.loads(row[0]) if row else {}
print('Spawn registry:', list(spawned.keys()))

row = conn.execute(
    \"SELECT value FROM kv_store WHERE agent='main' AND key='_user_facts'\"
).fetchone()
print('User facts:', json.loads(row[0]) if row else {})
"
```

#### Remove a stuck agent from the spawn registry

```python
python3 -c "
import sqlite3, json
conn = sqlite3.connect('state/wactorz.db')
row = conn.execute(
    \"SELECT value FROM kv_store WHERE agent='main' AND key='_spawned_agents'\"
).fetchone()
spawned = json.loads(row[0]) if row else {}
spawned.pop('my-stuck-agent', None)
conn.execute(
    \"UPDATE kv_store SET value=? WHERE agent='main' AND key='_spawned_agents'\",
    (json.dumps(spawned),),
)
conn.commit()
print('Done. Remaining:', list(spawned.keys()))
"
```
