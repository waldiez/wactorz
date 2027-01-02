# Architecture

Wactorz is a Python-first asyncio actor-model framework for building multi-agent AI systems. Agents communicate via MQTT and run in a single process — start everything with one command.

## Overview

The framework is built on three ideas: every agent is an independent **actor** with its own message loop; **MQTT** is the universal communication bus (between agents, to the dashboard, and to external systems); and **DynamicAgent** allows the LLM to write and spawn new agents at runtime without restarting the process.

```
┌─────────────────────────────────────────────────────────────────┐
│  User interfaces                                                 │
│  CLI  ·  REST  ·  Discord  ·  WhatsApp  ·  Telegram             │
│  Web UI (port 8888)                                              │
└────────────────────────┬────────────────────────────────────────┘
                         │  asyncio  (single Python process)
                         ▼
┌────────────────────────────────────────────────────────────────────────┐
│  ActorSystem  (wactorz/core/registry.py)                               │
│                                                                        │
│  Supervisor  ──  ONE_FOR_ONE restart strategy per actor                │
│  ActorRegistry  ──  name → actor lookup, MQTT publisher                │
│                                                                        │
│  MainActor                  LLM orchestrator, intent routing, spawn reg│
│  MonitorActor               heartbeat watchdog, alerts main on failure │
│  CatalogAgent               pre-built recipe library, spawns on demand │
│  InstallerAgent             pip installs deps for dynamic agents       │
│  HomeAssistantAgent         HA REST API — entities, services, automa…  │
│  HomeAssistantStateBridge   streams HA state changes → MQTT            │
│  HomeAssistantMapAgent      entity → friendly name / domain resolver   │
│  TimeSeriesCollector        writes MQTT streams to SQLite time-series  │
│  PlannerAgent*              per-request planner, exits after planning  │
│  DynamicAgent*              LLM-generated Python, spawned at runtime   │
│  ScheduledAgent*            first-class time triggers                  │
└────────────────────────────┬───────────────────────────────────────────┘
   * not in the supervised set — spawned and managed by the spawn registry
                             │  pub / sub
                             ▼
                    MQTT broker  (separate process — Mosquitto)
                    :1883 TCP  (default)
                             │
              ┌──────────────┴──────────────┐
              ▼                             ▼
   Home Assistant              External systems via MQTT
   WebSocket API               custom topics, any device or service
```

> **💡 One command to start** — Running `wactorz` starts the actor system and the web dashboard. A separate MQTT broker (Mosquitto) must be running first — start it with `docker compose up -d` from the repo root.

---

## Components

### Core — `wactorz/core/`

| File | Responsibility |
|------|----------------|
| `actor.py` | `Actor` base class — message loop, heartbeat, persistence (SQLite / memory / Pickle), supervisor strategy enum |
| `registry.py` | `ActorSystem`, `ActorRegistry`, `Supervisor` |
| `mqtt_publisher.py` | `MQTTPublisher` — shared aiomqtt connection with a durable outbox |

### Built-in Agents — `wactorz/agents/`

See the [Agents reference](agents.md) for full documentation. A summary of the core actors:

| Agent | Role |
|-------|------|
| **MainActor** | LLM orchestrator. Classifies intent, routes messages, manages the spawn registry and user memory. |
| **PlannerAgent** | Spawned per pipeline request. Generates a multi-agent plan and spawns the required DynamicAgents. |
| **DynamicAgent** | Executes LLM-generated Python at runtime from a `setup()` / `process()` / `handle_task()` code string. |
| **CatalogAgent** | Pre-built recipe library. Loads agents from `catalogue_agents/` and spawns them on request. |
| **HomeAssistantAgent** | Wraps the HA REST API — entities, services, automations. Uses internal LLM calls for classification. |
| **HomeAssistantStateBridgeAgent** | Streams HA state changes to MQTT so pipeline agents can react to device events in real time. |
| **MonitorActor** | Tracks heartbeats from all actors. Alerts main when an agent is unresponsive for >60 s. |
| **InstallerAgent** | Runs `pip install` in a subprocess. Called automatically before spawning a recipe with declared dependencies. |
| **LLMAgent** | Base class for LLM-backed agents. Handles conversation history, rolling summarisation, and cost tracking across all providers. |

---

## Actor Lifecycle

Every actor in Wactorz follows the same asyncio lifecycle:

```python
class MyAgent(Actor):
    async def on_start(self):
        # Called once when the actor starts.
        # Long-running work (MQTT subscriptions, polling loops)
        # must be launched as asyncio.create_task() — never awaited directly.
        asyncio.create_task(self._my_loop())

    async def handle_message(self, msg: Message):
        # Called for every message in the inbox.
        # msg.type is one of: START, STOP, DELETE,
        # TASK, RESULT, HEARTBEAT, SPAWN, TICK, STATUS_REQUEST, STATUS_RESPONSE.
        if msg.type == MessageType.TASK:
            result = await self._do_work(msg.payload)
            await self.send(msg.reply_to, MessageType.RESULT, result)

    async def on_stop(self):
        # Optional cleanup.
        pass
```

The Supervisor wraps each actor with a `ONE_FOR_ONE` restart policy. If an actor crashes, only that actor is restarted — others keep running. `max_restarts` and `restart_delay` are configurable per actor.

---

## Persistence

Wactorz uses a three-tier persistence layer (`wactorz/core/persistence/`) that routes each key to the appropriate store:

| Store | Location | Used for |
|-------|----------|----------|
| **SQLite** | `state/wactorz.db` | Durable structured data: spawn registry, pipeline rules, user facts, topic contracts, conversation history, time-series sensor/detection/HA-state data |
| **Process memory** | in-process, lost on restart | Ephemeral fast-access data: observed topic samples, agent metrics, heartbeat state |
| **Pickle** | `state/{actor_name}/state.pkl` | Arbitrary Python objects: custom agent state dicts, cv2 captures |
| **Blobs** | `state/{actor_name}/blobs/` | Bytes, numpy arrays, torch tensors and modules, scikit-learn-family models, one file per key |

`Actor.persist(key, value)` and `Actor.recall(key)` route automatically to the correct store based on the key name. Existing agent code works without changes.

Each value in `state.pkl` is pickled on its own, so one that no longer unpickles after a library upgrade costs that key and not the rest of the agent's state; its bytes are kept in the file until the key is written again. The pickle store keeps each agent's state in memory once it has read it, and writes the file about a second after a change, from a worker thread, so the disk is never waited for on the event loop. A node does the same with its agents' JSON state files.

A value stored directly under a key that is bytes, a numpy array (not one of objects), a torch tensor, a `state_dict()`, a torch module, or a scikit-learn, XGBoost, LightGBM or CatBoost model is kept as a blob: a file of its own in `blobs/` beside the state file, which holds a marker in its place. It is written when its key is persisted, not with every other key, so a model persisted once costs nothing when a counter beside it changes; and it is written only then, so a value changed in place is saved by persisting it again. Nodes keep blobs the same way, beside their JSON state. A stop, a migration and a clean shutdown write what is waiting. Anything that changes or removes a state file in a running server — a reset, a migration step — goes through the store, because the copy in memory is what gets written next.

The spawn registry (`_spawned_agents`) is stored in SQLite. On restart, MainActor re-spawns every entry so dynamic agents and catalog agents survive reboots.

On first startup after upgrading from an older version, `migrate_from_pickle()` reads existing `.pkl` files and moves structured keys to their store. Pickle files are left in place for keys that remain in pickle.

---

## MQTT Topics

| Topic pattern | Publisher | Subscriber | Payload |
|---------------|-----------|------------|---------|
| `agents/{id}/chat` | any actor | UI | `{role, content, interface}` |
| `agents/{id}/heartbeat` | every actor | MonitorActor | `{name, state, ts, ...}` |
| `agents/{id}/logs` | any actor | dashboard | `{type, message, ts}` |
| `agents/{id}/manifest` | any actor | main | capabilities, input/output schema |
| `homeassistant/state_changes/#` | HA state bridge | pipeline agents | `{entity_id, domain, new_state, old_state}` |

> **State bridge topic format** — When `HA_STATE_BRIDGE_PER_ENTITY=1` the bridge publishes to `homeassistant/state_changes/{domain}/{entity_id}`. When `=0` (default) it publishes everything to the flat topic `homeassistant/state_changes`. Always subscribe to the wildcard `#` and filter by `entity_id` in the payload.

---

## Message Flow

### User → Agent (any interface)

```
User types:  "@my-agent {"action": "status"}"
  │
  ▼
Interface (dashboard / CLIInterface / RESTInterface / DiscordInterface / WhatsAppInterface / TelegramInterface)
  │  calls orchestrator.handle_turn(text, channel=...)   ← the seam; main is the default behind it
  ▼
MainActor._classify_intent()     ← one LLM call: ACTUATE | HA | PIPELINE | OTHER
  │
  ├── ACTUATE  → OneOffActuatorAgent (ephemeral) ← immediate HA device control
  ├── HA       → send to home-assistant-agent
  ├── PIPELINE → spawn PlannerAgent → multi-agent pipeline + persisted rule
  ├── OTHER    → main.chat()       ← conversational reply; a <plan> block in it goes to PlannerAgent
  └── @mention detected  →  send directly to named actor
          │
          ▼
      target-agent.handle_message(msg)
          │
          ▼
      handle_task(agent, payload)  →  returns dict result
          │
          ▼
      main receives RESULT, formats, returns to user
```

**The orchestrator seam.** The chat surfaces never reach main by name. Each
calls an `Orchestrator` (`wactorz/orchestration.py`: `handle_turn`,
`handle_turn_stream`, `commands`) through `runtime.orchestrator`, naming the
channel the message came in on: `dashboard`, `cli` and `rest` are the
operator's, `social` is a public bot. `MainOrchestrator` adapts main's three
entry points to it and routes a social channel to the restricted one;
`DirectOrchestrator` answers the minimal profile without a model, by sending
`@name {json}` to the agent as a task; a deployment supplies its own with
`run(orchestrator=...)` or `WACTORZ_ORCHESTRATOR=package.module:attr`. A
message that names an agent still reaches that agent directly, and the node
commands (`/deploy`, `/migrate`, `/nodes`) still go to main, which holds the
node table.

### Pipeline (HA state → Discord notification)

```
HA state changes (lamp turns on)
  │
  ▼
HomeAssistantStateBridgeAgent
  │  publishes homeassistant/state_changes  (flat topic, per_entity=0)
  ▼
Mosquitto
  │
  ▼
lamp-on-discord-notify (DynamicAgent)
  │  setup(): agent.subscribe("homeassistant/state_changes/#", on_state)
  │  on_state(): if entity_id == "light.wiz_..." and new_state["state"] == "on":
  │      httpx.post(discord_webhook, {"content": "Lamp is on!"})
  ▼
Discord channel
```

---

## LLM Providers

| Provider | Flag | Env var | Example model |
|----------|------|---------|---------------|
| `AnthropicProvider` | `--llm anthropic` | `ANTHROPIC_API_KEY` | `claude-sonnet-4-6` (also the global `LLM_MODEL` default) |
| `OpenAIProvider` | `--llm openai` | `OPENAI_API_KEY` | `gpt-5.4-mini` |
| `OllamaProvider` | `--llm ollama --ollama-model llama3` | — (local; uses `OLLAMA_URL`) | `llama3`, `mistral`, etc. |
| `NIMProvider` | `--llm nim --nim-model meta/llama-3.3-70b-instruct` | `NIM_API_KEY` | `meta/llama-3.3-70b-instruct` |
| `GeminiProvider` | `--llm gemini --gemini-model gemini-3.5-flash-lite` | `GEMINI_API_KEY` | `gemini-3.5-flash-lite` (Gemini's own default, used when `LLM_MODEL` is explicitly empty) |
| `BedrockProvider` | `--llm bedrock` | AWS credentials; `BEDROCK_REGION` | `global.amazon.ergo-1.0` (no default: `LLM_MODEL` names it) |

All providers implement `complete(messages, system) → (text, usage)` and `stream(messages, system) → AsyncGenerator`. Cost tracking (USD per 1M tokens) is built into every provider and accumulated in `LLMAgent.metrics`.

### Sampling temperature

`LLM_TEMPERATURE` sets the sampling temperature for every provider and every call (`0` for
deterministic routing and actuation; unset keeps each provider's default — Anthropic, OpenAI and
Gemini default to `1.0`, Ollama to `0.8`, so pinning it is what makes runs comparable across
backends). Ollama receives it as `options.temperature`; the others take it as a top-level request
parameter. An individual call site can still pass `temperature=` to `complete()` / `stream()`,
which wins over the env setting. The resolved value is logged at startup.

One exception, and it is not configurable: Anthropic removed the sampling parameters with Claude
Opus 4.7, and a request that carries `temperature` to one of those models is refused rather than
ignored. `AnthropicProvider` therefore leaves the parameter off for the models known to have
dropped it, and learns the rest the first time one refuses — that request is retried without the
parameter, and it is omitted for the remainder of the process. Those models are effectively pinned
to their own default, so pinning a temperature no longer makes runs comparable against them.

### The `fake` provider

`LLM_PROVIDER=fake` selects a provider that answers from a script and never calls
a model. It is a real provider reached through the same factory, so it streams,
reports token counts and a (tiny, non-zero) cost, and is subject to the same
spend cap — the system around it behaves exactly as it would against a paid
model.

It is **not a small or offline model**. It does not reason about anything: the
intent classifier is told a fixed answer, fact extraction is told there is
nothing to store, and everything else matches the request against a script.
Useful for running the dashboard without an API key, for end-to-end runs that
need the same answer twice, and for recording a walkthrough without paying per
take. Useless for anything that depends on the reply being *right*.

```bash
LLM_PROVIDER=fake
LLM_FAKE_SCRIPT='{"weather": "It is 22 degrees and clear."}'   # substring → reply
LLM_FAKE_INTENT=OTHER                                          # ACTUATE | HA | PIPELINE | OTHER
```

Both are optional; the defaults answer every request. Unmatched messages get a
default reply that is deliberately obviously synthetic, so a recording made
against it cannot be mistaken for a real session.

### Per-call-site overrides

`LLM_OVERRIDES` routes individual call sites to different providers/models, falling back to the global `LLM_PROVIDER` for any site not listed (`wactorz/llm_factory.py`):

```bash
LLM_OVERRIDES="intent=ollama:qwen3:4b,planner=anthropic:claude-sonnet-4-6"
```

| Site | Call it configures |
|------|--------------------|
| `main` | MainActor conversation + history summarization |
| `intent` | Intent classification (ACTUATE / HA / PIPELINE / OTHER) |
| `planner` | PlannerAgent planning and code generation |
| `actuator` | OneOffActuatorAgent direct device control |
| `ha` | HomeAssistantAgent internal classification |
| `dynamic` | `get_llm()` shim inside generated DynamicAgent code |

The format is `<site>=<provider>[:<model>]`; only the first colon splits provider from model, so Ollama tags like `qwen3:4b` work. A malformed entry or a provider that fails to construct logs a warning and leaves that site on the global provider. An entry naming a site not in the table above is skipped with a warning too — nothing would read it, and a silent no-op looks exactly like an override that did not work. `site=none` disables the LLM for that site.

Surrounding quotes are stripped, from the value as a whole and from each site and model, as they are from `LLM_PROVIDER` and `LLM_MODEL`. Several ways of setting an environment variable keep the quotes as part of the value — Windows `set VAR="…"`, Docker's `env_file`, an unbalanced quote in a hand-edited `.env` — and split on `,` and `=` afterwards, those quotes land on the first site name and the last model name. The site then matches nothing and the model is one character away from real, which the API answers with `404 … model: claude-sonnet-4-6"`. The startup line logs the parsed table rather than the raw string, so an entry that was dropped is visible by its absence.

For Ollama, `system` is encoded as the first `{"role": "system"}` entry in the native `/api/chat` `messages` array for both blocking and streaming calls. This keeps local model behavior aligned with the hosted providers, which already receive system instructions through their chat-message APIs.

### Prompt fragments

Main's system prompt, its intent classifier, its fact extraction and the planner's prompts are
not fixed texts. Each is a **template**: a core that holds on every installation, with named slots
that the **fragments** of the configured integrations fill (`wactorz/agents/prompts/assemble.py`).
A slot shows what the fragments insert into it, or its own default when none does, so a prompt
rendered for a given set of fragments is the same every time.

Which fragments an installation gets is decided once, at startup, in `app.py`, by the same test
that decides whether the Home Assistant agents start: `HA_URL` and `HA_TOKEN`, or
`WACTORZ_HA_AGENTS=on|off` outright. Main is built with the result and hands it to every planner it
spawns. Without Home Assistant, main never mentions it, the classifier offers and the router accepts
only `PIPELINE` and `OTHER`, and the planner designs from MQTT topics and the live data flows with no
`ha_actuator` type and no entity or camera sections. A `MainActor` or `PlannerAgent` constructed
directly, outside `build_system`, gets every fragment, so library code and tests see no difference.

Two tests guard the mechanism. `tests/test_prompts_are_pinned.py` keeps the prompts a Home Assistant
installation sends word for word under `tests/parity_fixtures/prompts/`; a prompt change shows up as
a fixture diff in the pull request that makes it, regenerated with
`WACTORZ_UPDATE_PROMPT_FIXTURES=1 pytest tests/test_prompts_are_pinned.py`.
`tests/test_prompt_fragments.py` renders every prompt with no fragments and checks that Home
Assistant is not mentioned.

An integration adds its own text by returning a `PromptFragment` (its name, a mapping of slot name to
text per template, and the intent tokens it adds) and listing it in
`wactorz/agents/prompts/fragments.py`; `home_assistant_prompts.py` holds the one that exists. A
fragment naming a slot a template has not got is refused when rendered, so a misspelt slot cannot
vanish silently.

---

## Supervision Tree

The supervisor is configured in `cli.py` inside `build_system()`. Each actor is registered with a factory function (called fresh on each restart), a strategy, and restart limits:

```python
system.supervisor
  .supervise("main",     make_main,     strategy=ONE_FOR_ONE, max_restarts=10)
  .supervise("monitor",  make_monitor,  strategy=ONE_FOR_ONE, max_restarts=10)
  .supervise("catalog",  make_catalog,  strategy=ONE_FOR_ONE, max_restarts=10)
  .supervise("home-assistant-agent", make_ha_agent, max_restarts=5)
  # ... etc
```

Dynamic agents (spawned by main or planner) are **not** in the supervision tree — they are managed by the spawn registry. On restart, main re-spawns them from the persisted `_spawned_agents` key in `state/wactorz.db` (SQLite).

---

## Running Wactorz

The `wactorz` command starts the actor system and the web dashboard. It connects to an **external MQTT broker** (Mosquitto) that must already be running. The simplest way is `docker compose up -d` from the repo, which starts Mosquitto on `:1883`.

```bash
# Start with Anthropic Claude (default interface: CLI)
wactorz

# Choose a different LLM provider
wactorz --llm gemini --gemini-model gemini-3.5-flash-lite
wactorz --llm openai
wactorz --llm ollama --ollama-model llama3
wactorz --llm nim --nim-model meta/llama-3.3-70b-instruct
LLM_MODEL=eu.anthropic.claude-haiku-5-5 wactorz --llm bedrock   # AWS credentials and region

# Hot-reload in dev (restarts on source file changes)
wactorz --reload

# Discord bot
wactorz --interface discord   # the token is DISCORD_BOT_TOKEN, in .env or the environment

# WhatsApp (via Twilio)
wactorz --interface whatsapp

# Telegram
wactorz --interface telegram  # the token is TELEGRAM_BOT_TOKEN, in .env or the environment

# REST API
wactorz --interface rest --port 8000

# Custom MQTT broker (external)
wactorz --mqtt-broker 192.168.1.10 --mqtt-port 1883

# Disable web dashboard
wactorz --no-monitor
```

### Interfaces

| Interface | Flag | Notes |
|-----------|------|-------|
| **CLI** | `--interface cli` | Default. Interactive terminal with streaming responses. |
| **REST** | `--interface rest` | HTTP API on `--port` (default 8000). POST `/chat`, GET `/agents`. |
| **MCP** | separate `wactorz-mcp` process | Stdio Model Context Protocol server backed by Wactorz REST. |
| **Discord** | `--interface discord` | Bot responds in channels and DMs. Requires `DISCORD_BOT_TOKEN`. |
| **WhatsApp** | `--interface whatsapp` | Via Twilio. Requires `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_NUMBER`. |
| **Telegram** | `--interface telegram` | Bot API. Requires `TELEGRAM_BOT_TOKEN`. |

The web dashboard starts automatically on `http://localhost:8888` regardless of which interface is active, unless `--no-monitor` is passed. It shows live agent status, heartbeats, logs, and a chat interface.
