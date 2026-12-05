# Wactorz

**Actor-Model Multi-Agent Framework**  
_Technical Reference & Developer Guide_

---

## Table of Contents

1. [What is Wactorz?](#1-what-is-wactorz)
2. [Architecture](#2-architecture)
3. [Agent Types](#3-agent-types)
4. [Spawning Agents at Runtime](#4-spawning-agents-at-runtime)
5. [Agent-to-Agent Communication](#5-agent-to-agent-communication)
6. [Health Monitoring & Error Recovery](#6-health-monitoring--error-recovery)
7. [Persistence & State](#7-persistence--state)
8. [Memory & User Facts](#8-memory--user-facts)
9. [Reactive Pipelines](#9-reactive-pipelines)
10. [TopicBus — Reactive Pub/Sub Coordination](#10-topicbus--reactive-pubsub-coordination)
11. [Code Safety & Validation](#11-code-safety--validation)
12. [LLM Cost Tracking](#12-llm-cost-tracking)
13. [Interfaces](#13-interfaces)
14. [MQTT Topic Reference](#14-mqtt-topic-reference)
15. [Built-in Specialist Agents](#15-built-in-specialist-agents)
16. [Catalog Agent — Pre-built Recipe Library](#16-catalog-agent--pre-built-recipe-library)
17. [Remote Nodes & Edge Deployment](#17-remote-nodes--edge-deployment)
18. [Installation & Configuration](#18-installation--configuration)
19. [Troubleshooting](#19-troubleshooting)
20. [File Structure](#appendix-file-structure)

---

## 1. What is Wactorz?

Wactorz is an asynchronous, actor-model multi-agent framework built from scratch in Python. It allows an LLM orchestrator ("main") to spawn, coordinate, monitor, and retire live software agents at runtime — without any code restart or predefined agent types.

The core idea is simple: you talk to the system in natural language. The LLM writes Python code, wraps it in a `<spawn>` block, and a new agent appears — running in its own async actor, connected to all other agents via MQTT and direct actor messaging, and persisting its state to disk automatically.

Wactorz was born out of the need for a framework that could operate on real-world IoT data streams at the edge — something existing agent frameworks (LangGraph, CrewAI, AutoGen) were not designed for. It is lightweight enough to run on modest hardware, offline-capable, and fully async.

### Design Principles

- **Everything is an Actor** — agents communicate via messages, not function calls
- **Agents are spawned at runtime** — no hardcoded types, no restart required
- **MQTT is the nervous system** — all events, heartbeats, and results flow through topics
- **Persistence is automatic** — every agent survives a crash and restores its state
- **The LLM is the orchestrator** — it decides what agents to create and how to wire them
- **Errors are first-class** — structured error events trigger real recovery actions
- **Memory is persistent** — conversation history is summarized, user facts are extracted and remembered across restarts

---

## 2. Architecture

### The Actor Model

Each agent is an Actor: an independent unit with its own async message loop, mailbox (`asyncio.Queue`), and lifecycle (`IDLE → RUNNING → STOPPED / FAILED`). Actors never share memory. They communicate by sending typed `Message` objects to each other via the `ActorRegistry`, which maps actor IDs to actor instances.

```
Message flow:

  Actor A                Registry              Actor B
  ───────               ──────────             ───────
  send(B_id, TASK, {…}) ──────────────────►  mailbox.put(msg)
                                              message_loop picks it up
                                              handle_message(msg) fires
                        ◄─────────────────── send(A_id, RESULT, {…})
  handle_message fires
  future.set_result(…)
```

### Intent Routing

Every user message goes through a single cheap LLM call that classifies it into one of four categories before any further processing:

| Intent | Description | Route |
|--------|-------------|-------|
| `ACTUATE` | Immediate one-shot Home Assistant device control — turn on/off lights, set temperature, lock/unlock, open/close covers | → ephemeral `OneOffActuatorAgent` |
| `HA` | Home Assistant management and automation CRUD — list devices/entities/areas, create/edit/delete automations, answer open-ended HA questions (including historical entity state) | → `home-assistant-agent` |
| `PIPELINE` | Reactive rule — "if X then Y", "when X send me a message", any event-driven logic | → `PlannerAgent` |
| `OTHER` | General conversation, coding, questions, everything else | → `main` LLM |

This replaces all previous keyword heuristics with a single LLM classification step. Explicit prefixes (`coordinate:`, `plan:`, `pipeline:`) always win before classification.

### Core Components

| File | Layer | Role |
|------|-------|------|
| `core/actor.py` | Core | Base Actor class — mailbox, lifecycle, heartbeat, spawn, send, persist/recall |
| `core/registry.py` | Core | ActorSystem & ActorRegistry — actor registration, message routing, broadcast |
| `core/topic_bus.py` | Core | TopicBus — reactive pub/sub coordination layer: TopicContract with observed schema introspection, TopicRegistry for topic-based agent discovery, SharedStateHub for retained world state, StreamWindow for temporal reasoning |
| `agents/main/` | Package | The LLM orchestrator (`actor.py`) and the machinery only it uses — commands, delegation, lifecycle, nodes, spawns, manifests, migration, the LLM bridge |
| `agents/monitor_agent.py` | Agent | Health watcher — detects crashes, fires recovery actions, notifies user |
| `agents/llm_agent.py` | Agent | Base LLM agent with rolling history summarization, cost tracking, streaming, and 5 providers |
| `agents/dynamic/` | Agent | Runtime-generated agents — executes LLM-written Python code in a sandboxed namespace |
| `agents/planner/` | Agent | Multi-step task planner + reactive pipeline builder — decomposes tasks, fans out to workers, synthesizes results |
| `agents/installer_agent.py` | Agent | Package manager — installs pip packages locally and on remote nodes via SSH |
| `agents/catalog_agent.py` | Agent | Recipe library — holds pre-built agent configs and spawns them on request without requiring code |
| `agents/manual_agent.py` | Agent | PDF specialist — 3-layer search strategy to find and extract manual content |
| `agents/home_assistant_agent.py` | Agent | Unified HA agent — hardware recommendations and automation CRUD via HA REST API |
| `agents/one_off_actuator_agent.py` | Agent | Ephemeral one-shot HA actuator — resolves natural language to HA service calls, executes, reports, then deletes itself |
| `agents/home_assistant_map_agent.py` | Agent | Live entity/location map via HA WebSocket |
| `agents/home_assistant_state_bridge_agent.py` | Agent | HA `state_changed` → MQTT bridge |
| `agents/home_assistant_actuator_agent.py` | Agent | Reactive MQTT→HA actuator — subscribes to topics, calls HA services |
| `interfaces/chat_interfaces.py` | I/O | CLI (streaming), REST, Discord, WhatsApp, Telegram — all call `process_user_input[_stream]` |
| `interfaces/mcp_server.py` | I/O | MCP server exposing Wactorz and Home Assistant tools to MCP-compatible clients |

---

## 3. Agent Types

### LLMAgent (base)

All LLM-backed agents inherit from `LLMAgent`, which inherits from `Actor`. It manages conversation history with automatic rolling summarization (persisted to disk), tracks token usage and cost across 5 providers, and supports both blocking and streaming responses.

**Supported LLM providers:**

| Provider | Key | Notes |
|----------|-----|-------|
| Anthropic Claude | `ANTHROPIC_API_KEY` | Default |
| OpenAI | `OPENAI_API_KEY` | `--llm openai` |
| Ollama | _(none)_ | Local models, `--llm ollama --ollama-model llama3` |
| NVIDIA NIM | `NIM_API_KEY` | Free tier 1000 req/month, `--llm nim --nim-model meta/llama-3.3-70b-instruct` |
| Google Gemini | `GEMINI_API_KEY` or `GOOGLE_API_KEY` | Free tier available, `--llm gemini --gemini-model gemini-3.5-flash-lite` |
| Amazon Bedrock | AWS credentials (see below) | Every model Bedrock serves, through the Converse API: `--llm bedrock` with `LLM_MODEL=global.amazon.ergo-1.0` |

**Amazon Bedrock** (`pip install 'wactorz[bedrock]'`, in `[all]`) reaches every model the account may call (Claude, Amazon's own, and the other vendors Bedrock serves) through one API, Converse. The model is named as Bedrock names it, and is sent as given: a base id (`amazon.nova-pro-v1:0`), an inference profile (`eu.anthropic.claude-haiku-5-5`, `global.moonshotai.kimi-k3.1`), or an ARN. There is no default model: with `LLM_PROVIDER=bedrock`, `LLM_MODEL` must name one, or Wactorz stops at start and says so. An agent asks for one as `bedrock:<model id>`.

- **Credentials** are AWS's standard chain, as every AWS SDK reads it: `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` (with `AWS_SESSION_TOKEN`), `AWS_PROFILE` and the shared files, SSO and `aws login`, a role (assumed, by web identity as on EKS, a container's as on ECS, or an instance's as on EC2), or a Bedrock API key in `AWS_BEARER_TOKEN_BEDROCK`, which is used over keys when both are set. `LLM_API_KEY` is never sent to Bedrock.
- **Region**: `BEDROCK_REGION`, else `AWS_REGION`, else `AWS_DEFAULT_REGION` or the profile's region. A model may be served in a region only through an inference profile, an id that starts with a geography.
- **Model ids**: AWS's [Models at a glance](https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards.html) has a card per model with its id, its inference profiles and the regions that serve it. What an account can call in a region: `aws bedrock list-inference-profiles --region <region>`, and `aws bedrock list-foundation-models --region <region>` for base ids.
- **Access**: a model must be enabled for the account in the Bedrock console; some vendors ask for a one-time use-case form first. A refusal says which of these it is.
- **Prices** come from LiteLLM's catalogue, which names Bedrock ids exactly. When it cannot be read, a Bedrock id is priced as the model it serves, 10 % more for a regional profile (`eu.`, `us.`, ...), as Bedrock charges; an ARN is not priced.
- **No reasoning**: a request that asks for none reaches Claude as the Anthropic provider sends it (thinking switched off, or the lowest effort for a model that cannot stop). Another vendor's model is asked the way its model card documents for Converse: Kimi K3 and K3.1, which reason at `max` by default, get `reasoning_effort: none` in `additionalModelRequestFields`. Ergo, which cannot stop reasoning, gets Converse's `outputConfig.effort` at `low`, its least; it still reasons a few dozen tokens before answering, so a very small `max_tokens` is refused with that reason. A model listed nowhere is sent nothing.
- **Reasoning models** spend their output budget on hidden reasoning first: a request that ends at its token limit before any answer is refused with that reason, not returned empty.

**OpenAI-compatible servers** (vLLM, llama.cpp's `llama-server`, Ollama's `/v1`, SGLang, LM Studio, Groq, Together...) take `--llm openai` with `OPENAI_URL` set to the server's `/v1` address, `LLM_MODEL` to the model as the server names it, and `OPENAI_API_KEY` to its key (any value for a server that asks none).

- **What is sent:** the output limit only when the call names one, since the server's model may have a smaller context than any default (a limit above it is refused on every call); "no reasoning" as the chat-template switch `chat_template_kwargs.enable_thinking: false`, which open models such as Qwen3 need (they otherwise think inside the answer), with `reasoning_effort` when a level is asked for; on a stream, `stream_options.include_usage` for its token counts.
- **A field the server does not take** is handled once and remembered for the model: `max_completion_tokens` is sent again as `max_tokens`, the name older servers know; the template switch and `stream_options` are dropped (a stream without it goes uncounted). A value it rejects (a limit over the model's context) is reported, not dropped.
- **vLLM** needs `--enable-auto-tool-choice --tool-call-parser <the model's>` (`hermes` for Qwen3) before it takes tools, which the Home Assistant agent and tool-calling agents use, and `--reasoning-parser <the model's>` (`qwen3`) to keep thinking, when asked for, out of the answer. Its `--max-model-len` bounds the largest output limit.
- Checked against vLLM 0.34 (Qwen3) and Ollama's `/v1`.

Ollama uses the native `/api/chat` endpoint. Wactorz sends `system_prompt` as the first `{"role": "system"}` chat message for both blocking and streaming requests, matching the chat message format used by modern Ollama models.

### DynamicAgent

The heart of Wactorz. When the LLM writes a spawn block, a `DynamicAgent` is created with that code compiled into its namespace. Three optional async functions can be defined:

```python
async def setup(agent):
    # Runs once at startup
    await agent.log('ready')

async def process(agent):
    # Runs in a loop every poll_interval seconds
    data = read_sensor()
    await agent.publish('sensors/temp', data)

async def handle_task(agent, payload):
    # Runs on demand when a task arrives
    city = payload.get('city', 'Athens')
    return {'temp': fetch_weather(city)}
```

**The `agent` API (available inside all three functions):**

| Method | Description |
|--------|-------------|
| `await agent.log(msg)` | Publish a log event |
| `await agent.publish(topic, data)` | Publish to an MQTT topic |
| `agent.persist(key, value)` / `agent.recall(key)` | Durable key-value state |
| `agent.artifact_path(key)` | Where a model the spawn names in `artifacts` is, on main or on a node |
| `agent.state["key"]` | In-memory dict (cleared on restart) |
| `agent.llm.chat(prompt)` | Call the LLM |
| `agent.llm.converse(text)` | Multi-turn chat. The conversation is kept in `agent.state["_chat_history"]`, persisted after each reply so it survives a restart and a migration, and limited to the last 32 exchanges |
| `agent.send_to(name, payload)` | Send a task to another agent by name |
| `agent.delegate(name, payload)` | Same, with cleaner syntax |
| `agent.send_to_many(tasks)` | Fan-out to multiple agents in parallel |
| `agent.agents()` | List all currently running agents |

### MainActor

The user-facing orchestrator. Every message you type is processed by main, which:

1. Intercepts slash-commands (`/rules`, `/memory`, `/webhook`, `/topics`, etc.) without any LLM call
2. Classifies intent with a single LLM call: `ACTUATE`, `HA`, `PIPELINE`, or `OTHER` (60s timeout, then `OTHER`)
3. Routes `ACTUATE` requests to an ephemeral `OneOffActuatorAgent`
4. Routes `HA` requests to `home-assistant-agent`
5. Routes `PIPELINE` requests to `PlannerAgent`
6. Handles `OTHER` with its own streaming LLM conversation
7. Extracts and persists user facts in the background after every response
8. Drains any pending monitor notifications and prepends them to the response
9. Parses `<spawn>` blocks in the LLM output and creates agents automatically

### PlannerAgent

Spawned on-demand for two distinct modes:

**Task planning mode** (complex multi-step tasks):
1. Check plan cache — reuse plan structure if the task is similar to a recent one (24h TTL)
2. Discover all running worker agents
3. Ask the LLM to decompose the task into a dependency graph of steps
4. Spawn any missing agents declared in the plan (with `spawn_config`)
5. Execute parallel steps with `asyncio.gather`, inject context into dependent steps
6. Synthesize all results into a clean user-facing answer
7. Cache the plan to disk, self-terminate after 2 seconds

**Pipeline mode** (reactive if/when/whenever rules):
1. Query `home-assistant-agent` for real entity IDs from your HA instance
2. Feasibility check — verifies required entity types exist, surfaces a clear error if not
3. LLM designs the agent wiring using canonical patterns (see Section 9)
4. In the default approval flow, return a pending proposal without spawning
5. After approval, spawn `scheduled`, `ha_actuator`, and `dynamic` agents as needed
6. Register each rule in main's pipeline registry for persistence and listing
7. Bootstrap HA state — re-publishes current state for all referenced entities over MQTT so freshly-spawned agents fire immediately instead of waiting for the next real HA state change

**Trigger the planner explicitly or automatically:**

```
coordinate: get the weather in Athens and search for AI news, then combine them
plan: load the Philips manual and answer the cleaning question
@planner   any complex multi-step task
if the door opens send me a Discord message    ← auto-detected as PIPELINE
```

---

## 4. Spawning Agents at Runtime

Simply describe what you want in the chat. The LLM will write the code and wrap it in a `<spawn>` block. You never need to write code yourself.

### The Spawn Block

```json
<spawn>
{
  "name": "weather-agent",
  "type": "dynamic",
  "description": "Fetches live weather from Open-Meteo",
  "install": ["httpx"],
  "poll_interval": 3600,
  "code": "
    async def setup(agent):
        await agent.log('Weather agent ready')

    async def handle_task(agent, payload):
        import httpx
        city = payload.get('city', 'Athens')
        async with httpx.AsyncClient() as c:
            r = await c.get(f'https://wttr.in/{city}?format=j1')
        return r.json()['current_condition'][0]
  "
}
</spawn>
```

### Spawn Options

| Field | Description |
|-------|-------------|
| `name` | Unique agent name. Use `"replace": true` to hot-swap a running agent |
| `type` | `"dynamic"` (runtime code), `"llm"` (pure conversation), `"manual"` (PDF search) |
| `node` | Remote node name to spawn on (e.g. `"rpi-kitchen"`). Omit to run locally |
| `install` | List of pip packages to install before spawning. Fast-path skips if already importable |
| `poll_interval` | Seconds between `process()` calls. Use `3600` for infrequent background tasks |
| `replace` | If `true`, stops the existing agent with this name before spawning the new one |
| `code` | The Python source. May define `setup()`, `process()`, and/or `handle_task()` |
| `system_prompt` | For `type: "llm"` agents — the LLM's persona and instructions |
| `description` | Human-readable description shown in the dashboard and used by the planner |

Agents with packages in `"install"` are spawned in the background. A fast-path checks whether packages are already importable first — if they are, spawning is instant. All spawned agents are saved to the spawn registry and automatically restored on the next startup.

---

## 5. Agent-to-Agent Communication

Agents can talk to each other directly — no LLM involved, pure actor messaging with futures for synchronous results.

### From inside a DynamicAgent

```python
async def handle_task(agent, payload):
    # Ask another agent and wait for the result
    weather = await agent.delegate('weather-agent', {'city': 'Athens'})

    # Fan-out to multiple agents in parallel
    results = await agent.send_to_many([
        ('weather-agent', {'city': 'Athens'}),
        ('news-agent',    {'query': 'AI today'}),
    ])

    # List all running agents
    workers = agent.agents()
    # [{'name': 'weather-agent', 'type': 'DynamicAgent', ...}, ...]
```

### Addressing Agents in Chat

```
@agent-name  your message here    — route directly to that agent
@main        your message here    — route to the main orchestrator
@planner     your complex task    — explicitly trigger the planner
```

---

## 6. Health Monitoring & Error Recovery

Wactorz has a four-layer error handling system. Errors are first-class events, not just log lines.

### Layer 1 — DynamicAgent: 5-Layer Self-Healing
 
See [Section 11 — Code Safety & Validation](#11-code-safety--validation) for the full breakdown. In summary:
 
1. **Prompt** — LLM is told which methods are sync vs async
2. **Sanitizer** — `await` on sync methods is stripped at compile time
3. **`_AwaitableNone`** — sync methods return an awaitable sentinel
4. **Callback wrapper** — `TypeError` in subscribe callbacks is caught and suppressed
5. **LLM self-correction** — runtime errors in `setup()` trigger automatic fix + retry (2x)
 
Additionally, a **pre-exec safety validator** blocks dangerous code patterns (shell execution, file deletion, eval), and **timeout guards** prevent runaway `process()` and `handle_task()` calls.


### Layer 2 — MonitorAgent: Error Registry & Recovery

The monitor subscribes to error events from all agents and maintains an error registry. Recovery decisions:

| Severity | Action |
|----------|--------|
| `warning` | Log it, let the agent recover on its own |
| `critical` / `degraded` | Attempt restart (up to 3 times) |
| `fatal` (compile/setup) | Do NOT restart — the code is broken. Notify user to fix it |

**Heartbeat liveness:** every actor publishes a heartbeat every 10 seconds. The monitor reads `metrics.last_heartbeat` directly, so even idle agents (installer, manual-agent) are never falsely flagged as unresponsive. Infrastructure agents (monitor, installer, main, code-agent, anomaly-detector, home-assistant-agent) are excluded from user-facing notifications.

### Layer 3 — MainActor: User Notification

Monitor notifications are queued and prepended to the user's next response with severity icons:

- 🔴 **critical** — agent is broken, needs attention
- 🟡 **warning** — agent had issues, monitor is handling it
- ✅ **recovered** — agent is running normally again

### Layer 4 — PlannerAgent: Graceful Fallback

If a worker agent returns an error during a planner step, the planner logs it and falls back to asking main's LLM directly for that step — so the user gets a partial answer rather than a silent failure.

---

## 7. Persistence & State

Every actor has access to a simple key-value persistence API. `persist()` and `recall()` are synchronous and cheap: an agent's state is held in memory, so a recall is a lookup, and a persist changes the copy in memory and returns.

```python
# Inside any agent
agent.persist('my_key', {'count': 42, 'data': [...]})   # write
value = agent.recall('my_key', default={})               # read
```

**When it reaches the disk.** The keys kept in SQLite (conversation history, user facts, the spawn registry and the like) are written as part of the call. Everything else — an agent's own keys, held in its `state.pkl`, or in its JSON file on a node — is written about a second later, from a worker thread, with the changes made in that second going out as one write. That keeps the disk off the event loop: forcing a file to an SD card takes tens of milliseconds, and done on every `persist()` it held every agent in the process each time.

What that means in practice:

- A stop, a restart of the agent, a migration and a clean shutdown (Ctrl+C included) all write what is waiting before they finish. Nothing is lost.
- A process that is killed outright, or a machine that loses power, can lose what was persisted in the last second.
- The keys kept in SQLite or in memory (the ones listed above) are stored as JSON. A value JSON cannot represent — a `datetime`, a numpy number, a `set` — raises a `TypeError` naming the key, and nothing is written; convert it first (`.isoformat()`, `.item()`, `list(...)`). An agent's own keys are pickled and take any Python object.
- `recall(key, default)` returns `default` for a key that was never set and for one set to `None`, so `recall("items", [])` can be appended to straight away.
- `recall()` returns the stored object itself, not a copy. Change it and call `persist()` again; do not rely on a recalled list or dict being private to the caller.
- A value that cannot be pickled (an open camera, a lambda) is kept in memory and left out of the file; the rest is written, and the log names the key once.
- Bytes, numpy arrays, torch tensors, `state_dict()`s and modules, and scikit-learn-family models are kept as files of their own under `blobs/` in the agent's directory, written when their key is persisted rather than with every other key. A value changed in place is saved by persisting it again. A blob that cannot be read back — its library not installed, its file gone — is missing at the next start like an unpicklable value, and kept for when it can be.
- Each value in `state.pkl` is pickled on its own. A value that no longer unpickles — a model object after a library upgrade, a class that was renamed — is missing at the next start while the agent's other keys come back, and the log names it with the reason. Its bytes stay in the file, so it returns once the code that reads it does; persisting that key again replaces it.

**Changing what an agent stores.** When a new version of an agent keeps its state in a different shape, it declares a version and how to upgrade to it, and the state is brought up to date when the agent starts, before its own code runs:

```python
STATE_VERSION = 2

def upgrade_state(state, from_version):
    if from_version == 0:
        state["celsius"] = state.pop("temp")       # renamed in version 1
    elif from_version == 1:
        state["fahrenheit"] = state["celsius"] * 9 / 5 + 32
    return state
```

A native `Actor` subclass sets `state_version = 2` and defines the same `upgrade_state(self, state, from_version)` method. The function is called once for each version still owed, in order, and may be `async`.

- The version is kept in the state, under `_state_version`, so it goes with the agent when it migrates. State without one is at version 0.
- Only the agent's own keys are passed in. The ones Wactorz keeps in SQLite or memory are not.
- The steps run on a copy, and the result is written once all of them have worked. A step that raises leaves the stored state as it was, and the agent does not start: a generated agent is marked failed with the step named, and a native one's `start()` raises `StateUpgradeError`.
- State newer than the code (after going back to an older version of the agent) is left alone, with a warning.

Used internally for:

- Conversation history (`LLMAgent`) — sanitized on every load, with rolling summarization
- Rolling summary (`LLMAgent`) — compressed history surviving beyond the context window
- User facts (`MainActor`) — durable facts extracted from every conversation exchange
- Pipeline rules (`MainActor`) — spawn registry for reactive rules, with agent lists
- Notification webhook URLs (`MainActor`) — auto-injected into pipeline prompts
- Plan cache (`PlannerAgent`) — 24h TTL, invalidated if required agents are gone
- Loaded PDF content (`ManualAgent`) — avoids re-downloading on repeated questions
- Spawn registry (`MainActor`) — restores all agents on startup

### Rolling Conversation History

`LLMAgent` keeps conversation history bounded and lossless via automatic rolling summarization:

- History is kept in RAM up to `summarize_threshold` messages (default: 30)
- When that threshold is exceeded, the **oldest half** is compressed into a dense factual summary using the LLM (~400 tokens)
- The summary is prepended as context to every subsequent LLM call — no facts are ever dropped
- A chain of summaries accumulates over time as the conversation grows
- Both `conversation_history` and `history_summary` are persisted after every exchange

Conversation history is sanitized on every load — any corrupted entries are stripped before the API is called. If you encounter a corrupted history from a previous session, run `fix_history.py` once to clean it up.

---

## 8. Memory & User Facts

Main automatically extracts and remembers durable facts from every conversation — no explicit commands needed.

### How It Works

After every response, main runs a background LLM task that scans the exchange for durable facts worth remembering long-term:

- Home Assistant URLs and entity IDs
- User name and preferences
- Webhook URLs and API keys
- Device names, locations, and areas
- Any explicit configuration or setup details mentioned by the user

These are stored in a persistent `_user_facts` dict and injected into main's system prompt on every startup, so main always knows who you are and what your setup looks like — even after a restart.

### Memory Commands

| Command | Description |
|---------|-------------|
| `/memory` | Show all stored user facts and the current conversation summary |
| `/memory clear` | Wipe all facts and the conversation summary |
| `/memory forget <key>` | Remove one specific fact by its key |

### Notification Webhooks

Webhook URLs for Discord, Slack, and Telegram are stored separately and automatically injected into pipeline prompts — so generated pipeline agents always use your real URL without you having to provide it again.

| Command | Description |
|---------|-------------|
| `/webhook` | List stored webhook URLs |
| `/webhook discord <url>` | Save a Discord webhook URL |
| `/webhook slack <url>` | Save a Slack webhook URL |
| `/webhook telegram <url>` | Save a Telegram webhook URL |

You can also paste a webhook URL directly into any message — it is detected automatically and saved.

### Packages installed without asking

A package an agent asks for is installed at once only when it is on the list: what the catalogue and the examples install, the packages the installer knows by their import names, those in `WACTORZ_PIP_ALLOW`, and those you have allowed. Anything else is asked about on the dashboard, and the agent is not started if you refuse.

| Command | Description |
|---------|-------------|
| `/packages` | Show the list: what you allowed, what `WACTORZ_PIP_ALLOW` adds, and what is built in |
| `/packages allow <name> …` | Allow packages from now on |
| `/packages forget <name> …` | Take packages you allowed off the list, for agents placed from then on; an agent already saved keeps the packages it was placed with |

---

## 9. Reactive Pipelines

Wactorz can set up persistent reactive rules that run continuously in the background. Any message describing a conditional or event-driven behavior is automatically routed to the pipeline builder via the `PIPELINE` intent.

### Natural Language Examples

```
if the door opens, send me a Discord message
when the temperature in the kitchen goes above 28 degrees, turn on the air conditioner
if a person is detected on my webcam, turn on the living room lights
whenever the lamp in the living room turns on, notify me on Discord
```

No prefix needed — the intent classifier recognises these automatically.

### How It Works

The `PlannerAgent` handles pipeline requests:

1. **Entity discovery** — queries `home-assistant-agent` for real entity IDs from your HA instance
2. **Feasibility check** — verifies the required entity types exist; surfaces a clear error if not
3. **Agent design** — LLM selects the correct wiring pattern and generates spawn configs with real entity IDs
4. **Proposal** — by default, the plan is returned for user approval without spawning
5. **Approved spawning** — after approval, agents are created and registered in the spawn registry (auto-restore on restart)
6. **Rule registration** — the rule is saved in main's pipeline registry with its agent list
7. **State bootstrap** — re-publishes current HA state for all referenced entities over MQTT so agents that subscribe to `homeassistant/state_changes/#` fire immediately without waiting for the next real HA event

### Wiring Patterns

The pipeline builder uses seven canonical patterns:

| Pattern | Trigger | Action | Agents spawned |
|---------|---------|--------|----------------|
| 1 | HA sensor state change | HA service call (light/switch/climate) | dynamic filter agent + `ha_actuator` |
| 2 | HA sensor state change | Discord/webhook notification | dynamic agent |
| 3 | Camera stream object detection (YOLO) | HA service call | dynamic YOLO agent + `ha_actuator` |
| 4 | Camera stream object detection (YOLO) | Discord/webhook notification | dynamic YOLO agent + dynamic notify agent |
| 5 | Timer/schedule | HA service call | `ScheduledAgent` + `ha_actuator` |
| 6 | MQTT sensor data + condition (e.g. temp > 20 AND lamp is on) | HA service call | dynamic monitor agent + `ha_actuator` |
| 7 | One-shot camera snapshot | Process/save still image (optionally feed HA action) | single dynamic agent (`httpx`) |

Pattern 1 requires a dynamic filter agent because HA state is nested under `new_state.state` — the `ha_actuator`'s `detection_filter` only matches top-level payload keys, so the filter agent extracts the state and re-publishes a clean trigger.

### Pipeline Commands

| Command | Description |
|---------|-------------|
| `/rules` | List all active pipeline rules with agent status (green/red) and creation time |
| `/rules delete <rule_id>` | Stop all agents for a rule and remove it from the registry |

### HomeAssistantActuatorAgent

The actuator end of every HA pipeline. Each instance subscribes to one or more MQTT topics, evaluates optional HA entity conditions, enforces a configurable cooldown, and calls HA services via a persistent WebSocket connection.

```
DynamicAgent (sensor/filter) → MQTT topic → HomeAssistantActuatorAgent → HA service call
```

One instance is spawned per automation, configured with an `ActuatorConfig`:

```python
ActuatorConfig(
    automation_id    = "person-light",
    mqtt_topics      = ["custom/detections/living-room"],
    detection_filter = {"detected": True},
    cooldown_seconds = 10.0,
    conditions       = [
        ActuatorCondition(entity_id="sun.sun", attribute="state", operator="eq", value="below_horizon")
    ],
    actions          = [
        ActuatorAction(domain="light", service="turn_on", entity_id="light.living_room")
    ],
)
```

Detection filter values can be plain literals (equality) or operator dicts such as `{"gte": 0.7}`. Supported operators: `eq`, `ne`, `gt`, `lt`, `gte`, `lte`. Conditions use AND logic and query live HA entity state via WebSocket.

---


## 10. TopicBus — Reactive Pub/Sub Coordination
 
The TopicBus is Wactorz's shift from name-based RPC to topic-based reactive coordination. Instead of the planner hardcoding which agent to call by name, agents declare what data they **produce** and **consume** — and the system wires them automatically by topic compatibility.
 
### Components
 
| Component | Role |
| --- | --- |
| `TopicContract` | What an agent declares it produces/consumes — topics, schemas, triggers |
| `TopicRegistry` | Global index of all live contracts, queryable by topic pattern or keyword |
| `SharedStateHub` | Retained MQTT topics for world state (HA entities, presence, energy) |
| `StreamWindow` | Sliding time window over a topic stream for temporal reasoning |
| `TopicBus` | Ties everything together — registry, state hub, auto-wiring |
 
### Topic Namespaces
 
| Topic Pattern | Description |
| --- | --- |
| `home/state/{domain}/{entity_id}` | HA entity states (retained, updated by bridge) |
| `home/presence/{zone}` | Occupancy/presence per zone (retained) |
| `home/energy/current` | Current energy consumption (retained) |
| `agents/{name}/data/{key}` | Agent-published data (retained world state) |
| `custom/{agent}/{stream}` | Agent-to-agent data streams |
| `wactorz/intents/{id}` | Planner-published task intents |
| `wactorz/results/{id}` | Agent-published results to planner intents |
 
### Observed Schema Introspection
 
The #1 failure mode when wiring LLM-generated agents together is the **vocabulary mismatch**: a producer publishes `{"temp": 30.5}` but the consumer reads `payload["temperature"]`. The field names are semantically identical but syntactically different — resulting in a `KeyError` at runtime.
 
Wactorz solves this with **observed_samples** — a first-class field on `TopicContract` that auto-captures the actual field names from real published messages:
 
**Auto-capture on publish:** Every time `agent.publish(topic, data)` is called with a dict payload, `TopicContract.update_observed()` records the real field names and types. This happens automatically — agents don't need to call anything extra.
 
```python
# Producer publishes:
await agent.publish('sensors/data', {'temp': 30.5, 'humidity': 47.7})
 
# TopicContract auto-captures:
# observed_samples = {
#   'sensors/data': {
#     'fields':  {'temp': 'float', 'humidity': 'float'},
#     'example': {'temp': 30.5, 'humidity': 47.7}
#   }
# }
```
 
**Planner reads before generating:** Before writing consumer code, the planner checks `observed_samples` on registered contracts. If none exist yet, it falls back to `_sample_live_topics()` — a single MQTT connection samples up to 10 known topics, with up to 5 publish topics per contract and a 15-second maximum wait.
 
The result is injected into the LLM prompt:
 
```
═══ LIVE TOPIC SAMPLES (use EXACTLY these field names in code!) ═══
  Topic: sensors/data  (published by temp-simulator)
    Fields: {'temp': 'float', 'humidity': 'float'}
    Example payload: {'temp': 30.5, 'humidity': 47.7}
 
CRITICAL: Use payload['temp'] — NOT payload['temperature'].
```
 
### TopicContract Safety Guards
 
| Guard | What It Catches |
| --- | --- |
| String → List coercion | `publishes="topic"` becomes `["topic"]` in `__post_init__`. Prevents char-by-char iteration that would register 32 single-character "topics" |
| Bogus topic filter | Strips entries like `"publishes"`, `"subscribes"` that leak from LLM kwarg name/value confusion |
| Kwarg aliases in `declare_contract()` | `schema=...` maps to `produces_schema`. Also accepts `output_schema`, `topics`, `subscribe`, etc. |
| Manifest propagation | `observed_samples` included in the agent's retained MQTT manifest so the planner has schema data even across restarts |
 
### Auto-Wiring
 
The TopicBus automatically detects wiring opportunities when contracts are registered:
 
```
[TopicBus] Auto-wiring opportunity: temp-simulator → mean-logger via sensors/data
```
 
The planner's `/bus` command shows the full registry:
 
```
TopicBus — Reactive Pub/Sub Registry
  agents with contracts : 2
  published topics      : 1
  subscribed topics     : 1
  auto-wiring pairs     : 1
 
  [temp-simulator]
    publishes : sensors/data
    OBSERVED on 'sensors/data': fields={'temp': 'float', 'humidity': 'float'}
  [mean-logger]
    subscribes: sensors/data
 
Auto-wiring opportunities:
  temp-simulator → mean-logger  via sensors/data
```
 
### StreamWindow
 
Agents can create sliding time windows over MQTT topic streams for temporal reasoning — without implementing their own ring buffers:
 
```python
async def setup(agent):
    agent.state['w'] = agent.window('sensors/temp', seconds=300)  # NO await
 
async def process(agent):
    w = agent.state['w']
    if w.rising(threshold=3.0):
        await agent.alert('Temperature rising fast!')
    if w.absent_for(60):
        await agent.alert('Sensor stopped publishing!')
    avg = w.mean('value')
```
 
Available methods: `mean`, `min`, `max`, `count`, `rising`, `falling`, `stable`, `absent_for`, `event_count`, `latest`, `values`.
 

## 11. Code Safety & Validation
 
LLM-generated code compiles but frequently fails at runtime. Wactorz uses a **5-layer defense** to catch and recover from these failures, plus a **pre-exec safety validator** and **timeout guards** to prevent dangerous or runaway code.
 
### 5-Layer Self-Healing Defense
 
Each layer catches what the previous one missed:
 
| Layer | Where It Runs | What It Does | Coverage |
| --- | --- | --- | --- |
| **1. Prompt Engineering** | Planner LLM prompt | Explicitly lists sync vs async methods with `(SYNC, NO await!)` labels | ~70% — LLM may ignore instructions |
| **2. Code Sanitizer** (`_sanitize_code`) | DynamicAgent compile time | Regex strips `await` from `agent.subscribe()`, `.persist()`, `.recall()`, etc. Also removes LLM self-setup blocks (openai/anthropic imports, API key assignments) | ~95% — misses dynamic patterns |
| **3. `_AwaitableNone` sentinel** | Every sync API method | Sync methods return a sentinel whose `__await__` completes immediately. `await agent.subscribe(...)` silently works instead of crashing | Catches anything the sanitizer missed |
| **4. Callback wrapper** (`_safe_invoke`) | Subscribe listener | Catches `TypeError` from `await None` inside callbacks, logs once, suppresses for all subsequent messages | Prevents infinite error spam |
| **5. LLM self-correction** (`_run_setup`) | Setup phase | If `setup()` raises a runtime error, the traceback + API docs are sent to the LLM, code is fixed, recompiled, and retried (up to 2 attempts) | Last resort — works for most fixable errors |
 
### What a repair may do

A repair is code the model wrote, whatever program it repairs, and the error it is asked to fix comes from the failing run, which can carry text the agent was processing. So, at start, in `setup()` and in `process()` alike:

- **It always meets the sanitizer and the safety validator**, a catalogue agent's included. An agent running a repair is no longer trusted, and neither is its spawn registry entry or the Supervisor's restart of it.
- **It imports nothing the agent's own program did not**, beyond standard modules that only compute (`json`, `math`, `datetime`, `re`, `collections` and their like). A repair that reaches for `subprocess`, `socket`, an HTTP client or any other new module is refused and counts as a failed round; when the rounds run out the agent falls to the Supervisor. The comparison is with the program the agent was given, never an earlier repair.
- **The failing run's report reaches the model as data.** The error, its traceback and what earlier repairs failed with are set between markers and named as data that is never to be followed, each error cut to a few hundred characters. The markers carry a token drawn for each prompt, so neither that text nor the program shown after it can end the block early.
- **The agent goes on from where it was.** A repair made while the agent runs swaps the program in place and starts it from its own `setup()`, which rebuilds what is not memory: subscriptions, a client, a camera. What the agent held is set aside first and given back once `setup()` has returned, so a `setup()` that starts from nothing (`agent.state["count"] = 0`, `count = 0` through `global count`, a list emptied in place) does not start the agent over: every plain value in `agent.state` and at module level is as it was, and what `setup()` adds that was not there is kept. Only data all the way down is given back (numbers, text, and lists, dicts, sets and tuples of them); an object, or a key `setup()` has put an object under, is the new program's. A `setup()` that never returns is given nothing back, and neither is an agent the Supervisor restarts, which starts with only what it saved with `agent.persist`.
- **What earlier repairs taught is kept.** The errors repairs of the agent were made for, and why any repair was refused, are kept in the agent's own state (`_repair_lessons`, the last ten, redacted), so a restart, a supervisor's restart or a move to another host does not forget them. Every repair is told them: at start, in `setup()`, in `process()` and in a callback alike, the errors inside the data block and the refusals outside it.

### Versions of an agent's program, and going back

A repair replaces the program the agent's spawn registry entry holds, but not the earlier ones: main keeps each program a generated agent has run as a numbered version, beside the spawn registry (never inside an entry, so none of it travels to a node). A version says where it came from (`spawn`, `repair` on main, `node_repair` once main has fetched a node's repair), when, the error that led to it, and how it went: `running`, `ran_cleanly` (on main, once the repaired program has run without an error), `failed` (another repair replaced it), or `replaced` (a person deployed another version, or the agent was spawned again with other code). An `active` pointer says which one the entry holds, and remembers the one it left, as a stored model's does. The last twenty versions are kept, never dropping the one in place, and a version's number is never given to another.

`/agents versions <agent>` lists them; `/agents rollback <agent>` goes back to the version the pointer left, and `/agents rollback <agent> <version>` deploys any kept one. The dashboard's **Code** view shows the same, with each version's changes, and deploys from there (`/api/code-versions`, see the API reference). A deploy rewrites the entry and puts the agent on it. An agent running on main has the version swapped in where it runs, as a repair is, and goes on with everything it holds: `agent.state`, its module-level values and what it saved with `agent.persist`. Its `setup()` runs again, and what that starts over is given back, as after a repair. With `--fresh` (in the dashboard, **Keep what it holds now** unticked) it is spawned again in its place instead, and keeps only what it persisted. An agent on a node is sent the version and started again there, so it too keeps only what it persisted. A stopped agent is only rewritten, and runs the version when started; a node that is not online keeps what it runs until the version is deployed again. A version keeps the trust its spawn had: a catalogue agent's own program goes back trusted, and a repair, or a version kept from one, meets the safety validator.

### Pre-Exec Safety Validator
 
`_validate_code_safety()` runs after sanitization but before `exec()`. It parses the code and reads each name through the code's own imports, so `os . system`, `import os as o; o.system`, `from os import system as run` and `getattr(os, "system")` are all `os.system`, and a blocked name is refused whether it is called or only referenced. Two tiers:
 
**Blocked (code won't run):**
 
| Name | Reason |
| --- | --- |
| `os.system()`, `os.popen()`, `os.exec*()` | Shell execution |
| `os.remove()`, `os.unlink()`, `os.rmdir()`, `shutil.rmtree()` | File/directory deletion |
| `subprocess` running `rm` | Destructive shell commands |
| `eval()`, `exec()`, `compile()`, `__import__()`, `importlib.import_module()` | Arbitrary code execution |
| Raw `socket.socket()` | Use httpx or `agent.publish` |
| `from os import *`, `getattr(os, name)`, `vars(os)`, `os.__dict__` (and the same for `builtins`, `importlib`, `shutil`, `socket`, `subprocess`) | Hides which function is used |
| `__builtins__`, `__globals__`, `__subclasses__`, `__code__` and similar | Reaches the interpreter's internals |
 
**Warned (runs but logged):**
 
| Pattern | Reason |
| --- | --- |
| `subprocess` usage | Ensure necessary |
| `ctypes` | Low-level C interface |
| `pickle.loads` | Deserialization risk if data is untrusted |
| `while True:` without `await` | May block event loop |
 
This is a best-effort blocklist, not a sandbox. A name the parser cannot follow — held in a variable, looked up in `sys.modules`, a subscript of `globals()` — passes, and so does anything a permitted module can do, such as deleting through `pathlib`. Writing a file is not refused at all: from the code alone a data export and an overwritten state file look the same. For true isolation in multi-tenant scenarios, run DynamicAgents in a subprocess with seccomp or Docker.
 
### Planner Code Validator
 
`_validate_pipeline_code()` runs on every plan right after the LLM generates it and before any agents are spawned:
 
| Check | Action |
| --- | --- |
| `await` on sync methods | Strips `await` from `agent.subscribe()`, `.persist()`, `.recall()`, etc. |
| Raw `aiomqtt.Client()` | Rewrites to `agent.subscribe()` pattern |
| Direct HA REST API calls | Flags `/api/services/` patterns — should use `ha_actuator` instead |
 
### Timeout Guards
 
| Guard | Timeout | What Happens on Timeout |
| --- | --- | --- |
| `process()` loop | 120 seconds | Logs "likely a blocking call without `run_in_executor`", publishes error, continues with backoff |
| `handle_task()` | 60 seconds | Returns error result to caller so the planner doesn't hang waiting |
 
---

## 12. LLM Cost Tracking

Every LLM call across every agent accumulates token usage into three counters: `total_input_tokens`, `total_output_tokens`, and `total_cost_usd`. These are visible per-agent in the dashboard and via `/cost` in the CLI.

Cost is tracked for every provider (Anthropic, OpenAI, Ollama free, NIM free/paid, Google Gemini, Amazon Bedrock). The `HomeAssistantAgent` tracks costs across all of its internal LLM calls: classification, hardware selection, correction retry, automation generation, delete confirmation, edit identification, edit generation, and the `other`-action tool-call loop (up to 3 rounds).

### Google Gemini Pricing (per 1M tokens, standard context ≤200K)

| Model | Input | Output | Notes |
|-------|-------|--------|-------|
| `gemini-3.1-flash-lite` | $0.25 | $1.50 | Cheaper than the default |
| `gemini-3.5-flash-lite` | $0.30 | $2.50 | The default |
| `gemini-3.6-flash` | $0.75 | $3.75 | Stronger; $1.50 / $7.50 from 2027-01-01 |
| `gemini-3.8-flash` | $0.75 | $3.75 | Stronger again; $1.50 / $7.50 from 2027-01-01 |
| `gemini-3.1-pro-preview` | $2.00 | $12.00 | Pro, in preview |
| `gemini-2.5-flash-lite` | $0.10 | $0.40 | Still served, with no shutdown date announced |

A Pro prompt over 200K tokens costs more: twice the input price and one and a half times the output price, for the whole request. From 2026-12-01 Google answers requests for `gemini-2.5-flash` with `gemini-3.5-flash-lite` and requests for `gemini-2.5-pro` with `gemini-3.8-flash`, and bills them at those models' prices. Wactorz counts the cost of either name at the price of the model that serves it. Get an API key at [aistudio.google.com](https://aistudio.google.com).

---
 

## 13. Interfaces

### CLI (Streaming)

```bash
python -m wactorz                                              # Anthropic Claude (default)
python -m wactorz --llm openai
python -m wactorz --llm ollama --ollama-model llama3
python -m wactorz --llm nim --nim-model meta/llama-3.3-70b-instruct
python -m wactorz --llm gemini                                         # gemini-3.5-flash-lite default
python -m wactorz --llm gemini --gemini-model gemini-3.8-flash
LLM_MODEL=global.amazon.ergo-1.0 python -m wactorz --llm bedrock     # AWS credentials, BEDROCK_REGION
python -m wactorz --interface discord                                # token: DISCORD_BOT_TOKEN in .env
```

**Chat commands.** What main answers, as its `/help` lists them; the terminal chat passes
them to main too. A social channel such as Discord runs only the everyday ones
([Interfaces](interfaces.md)).

<!-- commands:start: written by scripts/sync_command_docs.py from the commands' forms -->

#### Agents

| Command | What it does |
|---|---|
| `/agents` | List all known agents with descriptions and schemas |
| `/agents <keyword>` | Filter agents by capability keyword |
| `/agents copy <agent> <node>` | Run a second agent of that name, from its config, on another node (alongside) |
| `/agents delete <agent>` | The same as /delete |
| `/agents remove <agent>` | The same as /delete |
| `/agents restart <agent>` | Restart an agent, local or remote, state preserved |
| `/agents rollback <agent>` | Put a generated agent back on the program it ran before |
| `/agents rollback <agent> <version>` | Deploy that version of its program |
| `/agents rollback <agent> [version] --fresh` | The same, the agent starting again with only what it persisted |
| `/agents stop <agent>` | The same as /stop |
| `/agents versions <agent>` | Every kept version of a generated agent's program, and the one it runs |
| `/capabilities` | The same as /agents |
| `/delete <agent>` | Stop an agent and remove it from the spawn registry |
| `/packages` | List the packages agents may install without asking |
| `/packages allow <package> …` | Add packages to that list |
| `/packages forget <package> …` | Take off packages you added |
| `/start <agent>` | Start a stopped agent back up |
| `/stop <agent>` | Stop an agent, keeping its state (reversible) |
| `@agent-name <msg>` | Send a message directly to a named agent |
| `@catalog list` | List available catalog recipes |
| `@catalog spawn <name>` | Spawn a catalog agent |

#### Nodes

| Command | What it does |
|---|---|
| `/deploy <node>` | Deploy a node from DEPLOY_TARGETS; bare, list them (SSH credentials come from the environment, not chat) |
| `/migrate <agent> <node> [--force]` | Move an agent to a different node (state preserved) |
| `/nodes` | List local + remote nodes and their agents |
| `/nodes remove <node>` | Stop all agents on a node and remove it |
| `/nodes restart <node>` | Restart the runner process on a node |
| `/nodes run <node> <command>` | Run a shell command on a node over SSH, as typed |
| `/nodes shutdown <node>` | Stop all agents and shut down a node |

#### Models

| Command | What it does |
|---|---|
| `/artifacts` | List the models kept on main (wactorz-artifacts) |
| `/artifacts <name>` | Every version of one model |
| `/artifacts activate <name:version> [reason]` | Make a version the one agents serve |
| `/artifacts clear active\|shadow <name> [reason]` | Unset a pointer |
| `/artifacts judge <name:version> <value>[,<value>...] [label source]` | The label values that count as what a detector should flag (a classifier or regressor: wactorz-artifacts judge --kind ... --field ...) |
| `/artifacts judge <name:version> none` | Judge it on nothing |
| `/artifacts policy <name> <field>=<value> ...` | Metric, margin, min_days, min_labelled, significant, automatic |
| `/artifacts policy <name> none` | Unset the policy |
| `/artifacts promote <name> [reason]` | Make the shadow version active |
| `/artifacts shadow <name:version> [reason]` | Try a version beside the active one |

#### Pipelines & Plans

| Command | What it does |
|---|---|
| `/clear-plans` | Clear the plan cache |
| `/plans` | List pending pipeline proposals (dry-run) |
| `/plans approve <id>` | Execute a proposed pipeline |
| `/plans reject <id>` | Discard a proposed pipeline |
| `/plans show <id>` | Inspect a proposal's full code |
| `/rules` | List active pipeline rules |
| `/rules delete <id>` | Stop agents and remove a rule |
| `pipeline! <task>` | Bypass approval and execute immediately (power users) |

#### Memory

| Command | What it does |
|---|---|
| `/memory` | Show stored user facts and conversation summary |
| `/memory clear` | Wipe all memory |
| `/memory forget <key>` | Remove one stored fact |

#### Notifications

| Command | What it does |
|---|---|
| `/webhook` | List stored webhook URLs |
| `/webhook <service> <url>` | Store a webhook URL for a service, such as discord or telegram |

#### System & diagnostics

| Command | What it does |
|---|---|
| `/bus` | TopicBus registry: contracts, data flows, wiring pairs |
| `/help` | Show this help |
| `/mqtt` | MQTT publisher status (connected, queue depth, outbox) |
| `/registry` | Diagnostic: compare live registry, spawn registry, manifest cache |
| `/topics` | List MQTT topics published by known agents |
| `/topics <keyword>` | Filter topics by keyword |

<!-- commands:end -->

Beside the table:

- `/artifacts` names the models kept on main with `wactorz-artifacts`; main's model is told
  the same list, so an agent it writes names a model that is there. `activate` sets what a
  spawn naming the model without a version gets, and activating an earlier version is the
  rollback. `shadow` is refused for the active version itself. With `active` cleared, the
  bare name means the newest version again.
- `/migrate` is refused when an agent's state cannot travel as JSON; `--force` moves it
  without those keys.
- The terminal chat also takes `/deploy-pkg <node> <package> …`, which installs packages on
  a configured node, allowing them first, and `quit` or `exit`.

### REST API

Start with `--interface rest` (default port 8000). Send `POST` requests to `/chat` with `{"message": "..."}`. Responses are blocking (non-streaming). Suitable for integration with other services.

The Home Assistant map snapshot is also available at `GET /ha-map`. It returns the latest cached map payload from `HomeAssistantMapAgent`, or `404` if no snapshot has been fetched yet.

### MCP Server

Install the MCP extra and run `wactorz-mcp` as a separate stdio process from your MCP client. The server proxies to the Wactorz REST interface, so start Wactorz REST first.

```bash
pip install "wactorz[mcp]"
wactorz --interface rest --port 8000

# In an MCP client config, use either:
wactorz-mcp

# Or, for editable installs where the script is not present yet:
python -m wactorz.interfaces.mcp_server
```

MCP tools include `ask_wactorz`, `ask_agent`, `list_agents`, `list_capabilities`, `stop_agent`, `ha_list_entities`, `ha_get_state`, and `ha_call_service`. Resources include `wactorz://agents`, `wactorz://capabilities`, `wactorz://ha-map`, and `wactorz://config`.

Configure it with `WACTORZ_URL` and optional `WACTORZ_API_KEY`. Direct Home Assistant tools are enabled by `HA_URL` and `HA_TOKEN`.

Test with the MCP Inspector:

```bash
npx @modelcontextprotocol/inspector python -m wactorz.interfaces.mcp_server
```

Start with read-only tools such as `list_agents`, `ask_wactorz` with `/agents`, and `wactorz://config`. `ha_call_service` can change real devices, so use it only after confirming the target entity.

> **All three social channels run in restricted mode.** Conversation, Home Assistant queries and everyday device control (lights, switches, climate, covers, media players) work; spawning agents, deleting agents, running code, pipelines and admin slash commands do not, and device control is limited to everyday domains so it cannot reach `shell_command`, `python_script` or `hassio`. Each channel also requires a sender allow-list and applies a per-sender rate limit (`SOCIAL_RATE_LIMIT_PER_MIN`, default 12/min). Use the dashboard for anything the bots refuse.

### Discord

Set `DISCORD_BOT_TOKEN` and `DISCORD_ALLOWED_USER_IDS`, then start with `--interface discord` (or just set the token pair and the bot rides along beside whatever interface you run). The bot responds when **mentioned** (e.g. `@YourBot turn on the lights`). Make sure to enable the **Message Content Intent** in your Discord Developer Portal under Bot → Privileged Gateway Intents.

To find your user id: enable **Developer Mode** (Settings → Advanced), right-click your name, **Copy User ID**. Multiple ids are comma-separated. Without the allow-list the bot logs an error and does not log in.

```env
DISCORD_BOT_TOKEN=MTI4...
DISCORD_ALLOWED_USER_IDS=123456789012345678
```

### Telegram

Set `TELEGRAM_BOT_TOKEN` and start with `--interface telegram`. The bot responds to any direct message — no prefix needed. Each user runs their own bot with their own token, so it is self-hosted and independent.

```bash
python -m wactorz --interface telegram
```

**Setup steps:**
1. Create a bot via [@BotFather](https://t.me/BotFather) → `/newbot` → copy the token
2. Add `TELEGRAM_BOT_TOKEN=<token>` to your `.env`
3. Start wactorz and send `/start` to your bot — it replies with your numeric user ID. With no allow-list set the bot runs in **setup mode**: `/start` is the only thing it answers, so nobody can reach the LLM or your devices before you have locked it down.
4. Add `TELEGRAM_ALLOWED_USER_IDS=<id>` to your `.env` and restart. Comma-separate several ids for a household.

```env
TELEGRAM_BOT_TOKEN=7123456789:AAF...
TELEGRAM_ALLOWED_USER_IDS=123456789
```

`TELEGRAM_ALLOWED_USER_ID` (singular) still works and is folded into the list.

> **Privacy & security notes:**
> - Telegram bots are publicly discoverable by username, so the allow-list is required, not optional — without it the bot stays in setup mode and will not chat with anyone.
> - Your bot token is a secret — treat it like a password. Never commit it to git. Make sure `.env` is in your `.gitignore`.
> - Messages pass through Telegram's servers. If end-to-end privacy is a hard requirement, consider the REST or CLI interface instead.
> - If your token is ever exposed (e.g. accidentally shared), revoke it immediately via BotFather: `/mybots` → select your bot → API Token → Revoke.

### WhatsApp

Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_NUMBER` and `WHATSAPP_ALLOWED_NUMBERS`, then start with `--interface whatsapp`. Wactorz runs an aiohttp webhook server that receives incoming messages from Twilio.

The webhook is a public HTTP endpoint, so the allow-list is required: without it the interface refuses to start, and messages from numbers outside it are dropped without ever reaching the LLM. Numbers are matched with or without the `whatsapp:` prefix Twilio adds.

```env
WHATSAPP_ALLOWED_NUMBERS=+306912345678,+306987654321
```

### Live Dashboard

The dashboard starts alongside wactorz by default at `http://localhost:8888`; use `--monitor-port` to change it or `--no-monitor` to disable it. It shows real-time agent cards, log streams, token cost meters, spawn/stop controls, and error alerts.

---

## 14. MQTT Topic Reference

| Topic | Description |
|-------|-------------|
| `agents/{id}/heartbeat` | Liveness pulse every 10s — name, state, metrics |
| `agents/{id}/logs` | Log events, spawn notifications, user interactions |
| `agents/{id}/errors` | Structured error events with phase, severity, traceback |
| `agents/{id}/alert` | Alert events (heartbeat timeout or error escalation) |
| `agents/{id}/metrics` | Token usage, cost, tasks completed after each LLM call |
| `agents/{id}/completed` | Task completion notification with result preview |
| `agents/{id}/actuations` | Fired by `HomeAssistantActuatorAgent` on each HA service call |
| `agents/at/{node}/{name}/task` | A task for the agent called `name` on `node`; only that node subscribes |
| `agents/by-name/{name}/task` | A task for an agent by name alone, for a node from before tasks went by node; every node subscribes |
| `agents/{id}/manifest` | Retained capability manifest — publishes, subscribes, schemas, observed samples |
| `agents/{name}/data/{key}` | Agent-published world state (retained, via SharedStateHub) |
| `system/health` | Global health snapshot every 15s — running/stopped/failed counts |
| `homeassistant/state_changes/{domain}/{entity_id}` | HA state changes (published by StateBridgeAgent) |
| `homeassistant/map/entities_with_location` | Live entity/location map (published by MapAgent) |
| `custom/detections/{slug}` | Object detection events from YOLO pipeline agents |
| `custom/triggers/{slug}` | Filtered state triggers re-published by pipeline filter agents |
| `nodes/{name}/spawn` | Spawn a new agent on a remote node |
| `nodes/{name}/stop` | Stop a named agent on a remote node |
| `nodes/{name}/migrate` | Move an agent from this node to another |
| `nodes/{name}/list` | Request list of agents running on a node |
| `nodes/{name}/heartbeat` | Node liveness pulse — agent list, broker, timestamp |
| `nodes/{name}/migrate_result` | Migration success/failure notification |

---

## 15. Built-in Specialist Agents

### ManualAgent — PDF Specialist

Finds and extracts product manuals from the web using a 3-layer search strategy:

1. **Direct URL construction** — for known brands (e.g. Philips), tries manufacturer CDNs directly with a HEAD request
2. **DuckDuckGo search** — with multiple key name fallbacks (`href`, `url`, `link`)
3. **Bing HTML scrape** — parses HTML for PDF links and trusted manual site URLs

PDF content is extracted in memory (`pdfplumber` → `pymupdf` fallback) and stored in the agent's persistence so repeat questions don't require re-downloading.

### HomeAssistantAgent — HA Automation

Connects to your Home Assistant instance (set `HA_URL` and `HA_TOKEN`) and handles intents, classified by a cheap single-token LLM call:

| Intent | Description |
|--------|-------------|
| `recommend_hardware` | Suggests devices and entities for an automation request |
| `create_automation` | Generates and inserts a new automation via the HA REST API |
| `edit_automation` | Identifies which automation to change and applies the update |
| `delete_automation` | Finds and deletes an automation by name (fuzzy matching) |
| `list_automations` | Returns a formatted list of all automations |
| `list_areas` | Lists all Home Assistant areas |
| `list_devices` | Lists all devices |
| `list_entities` | Lists all entities |
| `other` | Open-ended HA questions via an LLM tool-call loop — current state, camera snapshots/streams, and entity history (`get_entity_history`) |
| `get_history` | Structured A2A operation: fetch entity state history for explicit entity IDs, returned as CSV |

Device and automation data is cached (30s TTL). The agent includes a self-correction loop for hardware selection — if the LLM returns `can_fulfill=true` with an empty hardware list, it prompts for a correction automatically.

### OneOffActuatorAgent — One-Shot HA Actuation

Spawned by `MainActor` only for `ACTUATE` intent requests: immediate device control where the whole user request is about acting on Home Assistant devices right now.

Examples:

- `turn on the living room light`
- `turn off the office light`
- `set heating to 23 degrees`
- `lock the front door`
- `turn on the hallway light and turn off the kitchen light`

Flow:

1. Fetch the full Home Assistant device/entity map with location context
2. Ask the configured LLM to resolve the natural-language request into a JSON array of Home Assistant service calls (120s timeout)
3. Execute those calls via the Home Assistant WebSocket API
4. Send the result back to `MainActor` (120s one-shot actuation timeout)
5. Publish metrics, unregister, stop, and delete its own persistence directory

The agent is ephemeral by design. Unlike `HomeAssistantAgent`, it does not handle listing, discovery, automation CRUD, or persistent rules.

### HomeAssistantMapAgent — Live Entity Map

Maintains a live, location-enriched map of every HA device and entity. On startup it fetches and caches the latest snapshot locally without dispatching it, then keeps a persistent WebSocket connection to Home Assistant and re-fetches the full device/entity/location dataset every time the entity registry changes. Event-driven and manual refreshes dispatch the result to MQTT or forward it directly to another actor by name.

**Published topic** (default): `homeassistant/map/entities_with_location`

**Task commands** (sent to agent mailbox):

| Command | Description |
|---------|-------------|
| `refresh` | Force an immediate rebuild and publish |
| `refresh simple` | Force an immediate rebuild and publish without entity states |
| `status` | Return connection state, event counter, and last error |

Configure with `HA_MAP_AGENT_OUTPUT_TOPIC` and optionally `HA_MAP_AGENT_TARGET_ACTOR` (routes the payload to another actor instead of MQTT).

The latest cached snapshot is exposed through the REST API at `GET /ha-map`.

When a map payload is too large for one MQTT message, the agent emits a `home_assistant_map_update_chunked` manifest first, followed by one or more `home_assistant_map_update_chunk` messages on the same topic carrying a base64-encoded JSON payload.

### HomeAssistantStateBridgeAgent — State Change Bridge

Bridges every Home Assistant `state_changed` event to MQTT. Used as the trigger source for all HA-based reactive pipelines.

**Published topic** (default): `homeassistant/state_changes/{domain}/{entity_id}`

Key options:
- `HA_STATE_BRIDGE_DOMAINS` — comma-separated allow-list (e.g. `light,switch,sensor`); empty = all domains
- `HA_STATE_BRIDGE_PER_ENTITY` — `1` splits into per-entity sub-topics; `0` (default) sends everything to one topic

**Task commands**: `status`

### HomeAssistantActuatorAgent — Reactive Actuator

See [Section 9 — Reactive Pipelines](#9-reactive-pipelines) for full documentation.

### CodeAgent & MLAgent

Pre-built agents for code execution and ML inference. `CodeAgent` runs arbitrary Python in a sandboxed subprocess. `MLAgent` wraps YOLO and anomaly detection models (`AnomalyDetectorAgent`) for computer vision tasks over MQTT — useful for smart building sensor streams.

---

## 16. Catalog Agent — Pre-built Recipe Library

The `CatalogAgent` is a built-in agent that starts with the system and holds a library of ready-made agent recipes. Instead of writing spawn code from scratch, you ask the catalog to spawn a named agent for you — it handles everything including injecting the code, schemas, and capabilities into main's existing spawn pipeline.

### Why It Exists

Some agents are too useful to re-invent every session but too specific to hardcode into `cli.py` as permanent agents. The catalog is the middle ground: recipes live in the `catalogue_agents/` folder as plain Python files, the catalog loads them at startup, and any agent — main, planner, or the user directly — can request a spawn by name.

### Usage

**Direct (from CLI):**

```text
@catalog spawn weather-agent
@catalog spawn doc-to-pptx-agent
@catalog list
@catalog info doc-to-pptx-agent
```

**Natural language via main:**

```text
"spawn the weather agent"
"what agents can you spawn for me?"
"I need to convert a PDF to PowerPoint"
```

Main discovers the catalog via `/capabilities` and routes through it automatically.

### Available Actions

| Action | Payload | Description |
|--------|---------|-------------|
| `list` | `{"action": "list"}` | Returns all available recipes with name, description, and capabilities |
| `info` | `{"action": "info", "agent": "name"}` | Returns full recipe metadata (without the code string) |
| `spawn` | `{"action": "spawn", "agent": "name"}` | Spawns the named agent via main's spawn pipeline; saves to spawn registry |

Spawned agents are registered in main's spawn registry — they survive restarts just like any manually spawned agent.

### Built-in Recipes

Every recipe, what it does and what it needs, is listed in [Catalogue agents](catalogue-agents.md), with a page per recipe.

### Adding New Recipes

Drop a Python module into `catalogue_agents/` holding the program itself (the same functions as any dynamic agent's code), then add its entry to `catalog_agent.py`. The module's source is what gets sent and exec'd:

```python
# In catalog_agent.py — _build_catalog()
code = _load_recipe("my_new_agent.py")
if code:
    catalog["my-new-agent"] = {
        "name":         "my-new-agent",
        "type":         "dynamic",
        "description":  "What this agent does",
        "capabilities": ["keyword1", "keyword2"],
        "input_schema":  { "param": "str — description" },
        "output_schema": { "result": "str" },
        "poll_interval": 3600,
        "code":          code,
    }
```

No changes to `cli.py` or any other file needed. On next restart the recipe is available system-wide.

### doc-to-pptx-agent

Converts a PDF or TXT document into a polished PowerPoint presentation in four steps:

1. **Read** — extracts text via `pdfplumber` (PDF) or plain read (TXT), from a document folder or a chat upload (see [Doc → PPTX agent](catalogue-doc-to-pptx.md))
2. **Extract images** — pulls real embedded images from the PDF using PyMuPDF; filters out small decorations (configurable minimum size); assigns images to slides by source-page proximity
3. **LLM outline** — calls the LLM to produce a structured JSON outline: slide titles, bullets, theme colors, and per-slide image prompts
4. **Build** — assembles the `.pptx` with `python-pptx`, with two-column layouts (text left, image right) for content slides

Slides that received a real PDF image skip NIM generation. Slides without one fall back to `image-gen-agent` (if running) or remain text-only.

**Task payload:**

```json
{
  "file_path": "C:/Users/you/Documents/report.pdf",
  "output_path": "C:/Users/you/Documents/report.pptx",
  "slide_count": 8,
  "theme": "dark executive",
  "nim_fallback": true,
  "min_img_width": 200,
  "min_img_height": 150
}
```

**Result:** `{ "pptx_path": "...", "slide_count": 8, "title": "...", "images_extracted": 5, "images_generated": 3, "error": null }`

---

## 17. Remote Nodes & Edge Deployment

Wactorz can run agents on any machine on your network — Raspberry Pi, VM, cloud server, or any device with Python 3.11+. An edge node runs the same package, started in a different role.

### How It Works

```
[Main machine]                        [Raspberry Pi / Edge node]
main_actor ──MQTT──► nodes/{name}/spawn ──► wactorz-node --node {name}
                                               │  compiles + runs agent
                                               │  heartbeats every 10s
dashboard  ◄──MQTT── agents/{id}/heartbeat ◄───┘
```

A node runs the real `DynamicAgent`, compiled from the same code against the same `agent` API and supervised by the same OTP supervisor — so an agent behaves the same whether it was spawned here or there. Agents on a node appear in the dashboard and respond to MQTT commands exactly like local ones.

### Edge Node Requirements

```bash
python3 -m venv ~/wactorz/venv
~/wactorz/venv/bin/pip install wactorz     # the same version main runs
~/wactorz/venv/bin/wactorz-node --node rpi-kitchen --mqtt-broker 192.168.1.10
```

No extra is needed — everything a node uses is a core dependency. Anything an agent itself imports goes in its spawn config's `install` list.

The broker address must be reachable **from the Pi** (your main machine's LAN IP, not `localhost`).

### Deploying a Node

The installer agent handles SSH deployment — no manual file copying needed.

**From the CLI:**

```
/deploy rpi-kitchen
```

`rpi-kitchen` must be a configured deploy target. Set it up in your environment first (see [Remote nodes](remote-nodes.md)):

```bash
DEPLOY_TARGETS=rpi-kitchen
DEPLOY_RPI_KITCHEN_HOST=192.168.1.50
DEPLOY_RPI_KITCHEN_USER=pi
DEPLOY_RPI_KITCHEN_KEY=/path/to/id_ed25519
DEPLOY_RPI_KITCHEN_BROKER=192.168.1.10
```

`/deploy` will then:

1. Use the configured host (or resolve `rpi-kitchen.local` over mDNS if no host is set)
2. Verify the SSH host key, recording it on first contact
3. Check from the Pi that the broker's port answers, and from the server that the broker accepts the account the Pi will use
4. Install `wactorz`, at main's own version, into a venv on the Pi
5. Write the node's environment (broker, credentials, signing key) to `~/wactorz/.env`
6. Start it under a systemd unit, so it survives a reboot
7. Wait for the node's first heartbeat; a node that sends none fails the deploy with the last lines of its log

**From the chat:**

```
set up my Raspberry Pi as a node called rpi-kitchen
```

The LLM will call `delegate_to_installer` with a `node_deploy` action automatically. It cannot supply credentials — the installer resolves them from the configured target, and refuses a host that has none.

> **⚠** `/deploy` takes a node name only. SSH credentials passed in chat are refused: chat is persisted to the conversation history and the chat log.

### Spawning Agents on a Remote Node

Add `"node"` to any spawn block:

```json
<spawn>
{
  "name": "temp-sensor",
  "node": "rpi-kitchen",
  "type": "dynamic",
  "description": "Reads temperature from DHT22 and publishes to MQTT",
  "poll_interval": 30,
  "code": "
async def setup(agent):
    await agent.log('Sensor ready on ' + agent.node)

async def process(agent):
    import random
    temp = round(20 + random.uniform(-2, 2), 1)
    await agent.publish('sensors/temperature', {'value': temp, 'unit': 'C', 'node': agent.node})
  "
}
</spawn>
```

Or just ask in chat: _"spawn a temperature sensor agent on rpi-kitchen"_

### Installing Packages on a Node

Before spawning an agent that needs hardware libraries:

```
/deploy-pkg rpi-kitchen adafruit-circuitpython-dht RPi.GPIO
```

The node name (or its configured address) identifies the target; the SSH credentials come from its `DEPLOY_<NODE>_*` block.

Or include `"install"` in the spawn block — the remote runner will pip-install them before starting the agent.

### Migrating Agents Between Nodes

Move a running agent to a different machine without stopping it manually:

```
/migrate temp-sensor rpi-bedroom
```

Or via chat: _"move temp-sensor to rpi-bedroom"_

The system stops the agent on its current node, starts it fresh on the target, and updates the spawn registry so it restores to the right machine on the next restart.

### Viewing Connected Nodes

```
/nodes
```

Output:

```
  local                online   @main @monitor @installer @home-assistant-agent
  rpi-kitchen          online   @temp-sensor
  rpi-bedroom          OFFLINE  (no agents)
```

A node is considered online if it sent a heartbeat in the last 30 seconds.

### Remote Agent API

Remote agents have the same `agent.*` API as local agents, with one addition and one limitation:

| Feature | Local | Remote |
|---------|-------|--------|
| `agent.publish(topic, data)` | YES | YES |
| `agent.log(msg)` / `agent.alert(msg)` | YES | YES |
| `agent.persist(key, val)` / `agent.recall(key)` | YES | YES (JSON file on the Pi) |
| `agent.send_to(name, payload)` | YES | YES (via MQTT round-trip) |
| `agent.node` | NO | YES (node name string) |
| `agent.llm.chat(prompt)` | YES | NO (no LLM provider on edge) |

For LLM reasoning from a remote agent, use `agent.send_to('main', {'text': prompt})` — main will call its LLM and return the result over MQTT.

### Installer Agent — Remote Actions

The installer agent handles these actions for node management:

| Action | Description |
|--------|-------------|
| `node_deploy` | Full bootstrap: upload runner + install aiomqtt + start process |
| `node_install` | Install pip packages on a running node via SSH |
| `node_op` | Run a named, read-only operation on a node (`uptime`, `disk`, `memory`, `temperature`, `os`, `network`, `python`, `packages`, `node-log`; see `wactorz.core.node_operations`) |
| `node_run` | Run a shell command on a node — sent only for `/nodes run`, typed by the operator; refused from a model's `<delegate>` |

`node_install` installs only packages on the list of packages installed without asking, or allowed by the operator when asked on the dashboard; the `packages_allow`, `packages_forget`, `packages_list` and `packages_clear` actions keep that list, and only main may send them. An agent main restores, on main or on a node, is installed with `install_restored` or `node_install_restored`, which ask nothing: its packages were cleared when it was placed. Neither is among the actions the model may send.

Each takes `node_name` or `host`. Only main may ask for any of them: another agent's request is refused, though any agent may ask for a local `install`. **None of them accepts SSH credentials in the payload** — the installer resolves the user, key or password from the node's configured deploy target (`DEPLOY_TARGETS` and the `DEPLOY_<NODE>_*` block) and refuses a host that has no target. A payload naming a credential is ignored, so neither a chat message nor LLM-authored code can direct an SSH connection with credentials of its own.

---

## 18. Installation & Configuration

The [installation guide](development.md) is the full version of this section, with upgrading, and [Windows](windows.md) covers Windows.

### Quick Start

Wactorz needs Python 3.11 or later.

```bash
git clone --depth 1 https://github.com/waldiez/wactorz
cd wactorz
python3 -m venv .venv

# Windows
.venv\Scripts\activate
# Mac/Linux
source .venv/bin/activate

pip install -e ".[all]"

# Set your LLM key (or set it in .env, copied from .env.template)
export LLM_API_KEY=sk-ant-...

# Optional: Home Assistant
export HA_URL=http://homeassistant.local:8123
export HA_TOKEN=your_long_lived_token

# Start
wactorz
```

### MQTT Broker

Wactorz requires an MQTT broker. For one on this machine only, run Mosquitto in Docker with the configuration its image ships for that:

```bash
docker run -d --name mosquitto -p 127.0.0.1:1883:1883 eclipse-mosquitto:2.1.4-alpine mosquitto -c /mosquitto-no-auth.conf
```

It accepts anonymous clients, so keep it on `127.0.0.1`. The repository's Docker Compose stack runs a broker with accounts instead (`docker compose up -d`, with `MQTT_PASSWORD` set in `.env`).

By default Wactorz connects to `localhost:1883`. Override with `--mqtt-broker` and `--mqtt-port`.

### Environment Variables

| Variable | Description |
|----------|-------------|
| `ANTHROPIC_API_KEY` | Claude API key (primary LLM) |
| `OPENAI_API_KEY` | OpenAI key (alternative LLM) |
| `NIM_API_KEY` | NVIDIA NIM key (free tier — get at build.nvidia.com) |
| `GEMINI_API_KEY` or `GOOGLE_API_KEY` | Google Gemini API key (free tier — get at aistudio.google.com) |
| `BEDROCK_REGION` | AWS region for Amazon Bedrock; unset, `AWS_REGION`, then `AWS_DEFAULT_REGION` or the profile's region. Credentials are AWS's standard chain, never a variable of Wactorz's |
| `HA_URL` / `HOME_ASSISTANT_URL` | Home Assistant base URL (e.g. `http://homeassistant.local:8123`) |
| `HA_TOKEN` / `HOME_ASSISTANT_TOKEN` | HA long-lived access token |
| `HA_MAP_AGENT_OUTPUT_TOPIC` | MQTT topic for `HomeAssistantMapAgent` (default: `homeassistant/map/entities_with_location`) |
| `HA_MAP_AGENT_TARGET_ACTOR` | Route map updates to a named actor instead of MQTT |
| `HA_STATE_BRIDGE_OUTPUT_TOPIC` | Base MQTT topic for `HomeAssistantStateBridgeAgent` (default: `homeassistant/state_changes`) |
| `HA_STATE_BRIDGE_DOMAINS` | Comma-separated domain allow-list for state bridge (e.g. `light,switch,sensor`; empty = all) |
| `HA_STATE_BRIDGE_PER_ENTITY` | `1` = per-entity sub-topics; `0` (default) = single shared topic |
| `DISCORD_BOT_TOKEN` | Discord bot token (for `--interface discord`, or to run it alongside another interface) |
| `DISCORD_ALLOWED_USER_IDS` | **Required with the token** — comma-separated Discord user IDs allowed to talk to the bot |
| `TELEGRAM_BOT_TOKEN` | Telegram bot token from BotFather (for `--interface telegram`, or alongside another interface) |
| `TELEGRAM_ALLOWED_USER_IDS` | **Required with the token** — comma-separated Telegram user IDs; without it the bot stays in setup mode |
| `TELEGRAM_ALLOWED_USER_ID` | Older single-ID form of the above; still honored |
| `SOCIAL_RATE_LIMIT_PER_MIN` | Max messages per minute per sender on social channels (default `12`; `0` disables) |
| `TWILIO_ACCOUNT_SID` | Twilio account SID (for `--interface whatsapp`) |
| `TWILIO_AUTH_TOKEN` | Twilio auth token |
| `TWILIO_WHATSAPP_NUMBER` | Twilio WhatsApp sender number |
| `WHATSAPP_ALLOWED_NUMBERS` | **Required with WhatsApp** — comma-separated numbers allowed to message the webhook |
| `WACTORZ_URL` | Wactorz REST base URL used by the MCP server (default `http://localhost:8000`) |
| `WACTORZ_API_KEY` | Optional MCP-to-REST API key; should match `API_KEY` when REST auth is enabled |
| `DEPLOY_TARGETS` | Comma-separated node names `/deploy` may bootstrap; each needs a `DEPLOY_<NODE>_*` block |
| `DEPLOY_<NODE>_HOST` | Target address; omit to resolve `<node>.local` over mDNS |
| `DEPLOY_<NODE>_USER` | SSH user (default `pi`) |
| `DEPLOY_<NODE>_KEY` | Path to the SSH private key — preferred over a password |
| `DEPLOY_<NODE>_PASSWORD` | SSH password, for nodes without key auth |
| `DEPLOY_<NODE>_BROKER` / `_BROKER_PORT` | MQTT broker as seen **from** the node (default port `1883`) |
| `DEPLOY_<NODE>_SSH_PORT` | SSH port (default `22`) |
| `DEPLOY_KNOWN_HOSTS` | Where learned SSH host keys are stored (default `<WACTORZ_STATE_DIR>/known_hosts`) |
| `DEPLOY_STRICT_HOST_KEYS` | `1` = never learn a host key on first contact; unknown hosts are refused |

---

## 19. Troubleshooting

### Conversation history corruption (400 Bad Request loop)

If you see repeated `400` errors from the Anthropic API with `"Input should be a valid dictionary"`, the persisted conversation history has been corrupted. Run the included cleanup script once:

```bash
python fix_history.py
```

Then restart Wactorz. The LLM agent also sanitizes history on every load and before every API call as a belt-and-suspenders guard.

### Spawned agent takes too long to appear

Wactorz checks whether required packages are already importable before calling the installer. If a package is already installed, the agent spawns instantly. If the installer is called, it echoes the `task_id` back in its reply so the waiting future resolves immediately rather than sitting at the timeout.

### Pipeline rule set up but not triggering

1. Check `/rules` — verify all agents show green status
2. Check that `HomeAssistantStateBridgeAgent` is running (look for it in `/agents`)
3. Verify the entity ID is correct — run `@home-assistant-agent list_entities` to check
4. For HA state triggers the dynamic filter agent must be subscribed to the correct MQTT topic

### False "unresponsive" alerts for healthy agents

The monitor uses two liveness signals: `STATUS_RESPONSE` messages and `metrics.last_heartbeat` (updated every 10 seconds automatically). Infrastructure agents (monitor, installer, main, code-agent, anomaly-detector, home-assistant-agent) are excluded from user-facing notifications even if they are temporarily quiet.

### Discord bot not responding

Ensure **Message Content Intent** is enabled in the Discord Developer Portal (Bot → Privileged Gateway Intents). The bot responds when mentioned — e.g. `@YourBot hello`.

### Telegram bot not responding

- Check that `TELEGRAM_BOT_TOKEN` is set correctly in `.env`
- If `TELEGRAM_ALLOWED_USER_ID` is set, send `/start` first to confirm your user ID matches
- The bot uses long polling — no public server or webhook needed

---

## Appendix: File Structure

```
wactorz/
├── __main__.py                                Entry point — runs `cli.app()` via `python -m wactorz`
├── cli.py                                     argparse, supervision tree wiring, interface dispatch
├── config.py                                  Env-driven `AppConfig` (LLM_*, MQTT_*, HA_*, …)
├── node/                                      Edge node runtime — `wactorz-node --node <name>`
├── remote_runner.py                           Shim: the module path the single-file runner had
├── reset.py                                   `wactorz-reset` CLI — clears persisted state
├── artifacts_cli.py                           `wactorz-artifacts` CLI — models kept on main, by name and version
├── data/                                      Readings as Parquet: the layout, the writer, the loader, retention, `wactorz-data`
├── train/                                     The `train` step: a recipe fitted in a child process, stored, moved by a margin, `wactorz-train`
│
├── core/
│   ├── actor.py                               Base Actor — mailbox, lifecycle, heartbeat, spawn, supervisor
│   ├── registry.py                            ActorSystem, ActorRegistry, Supervisor — routing & OTP restarts
│   ├── topic_bus.py                           TopicBus — TopicContract / TopicRegistry, schema introspection
│   ├── artifacts.py                           ArtifactStore — files kept once by SHA-256, named by version
│   └── persistence/                           SQLite + memory + Pickle three-tier persistence
│
├── agents/
│   ├── llm_agent.py                           LLMAgent — 5 providers, rolling summarization, cost tracking
│   ├── main/                                  MainActor package — actor.py plus its commands and collaborators
│   ├── dynamic/                               DynamicAgent package — agent.py plus api, streams, messaging, queries
│   ├── planner/                               PlannerAgent package — agent.py plus detection, parsing, cache, validation
│   ├── monitor_agent.py                       MonitorAgent — heartbeat, error registry, recovery
│   ├── installer_agent.py                     InstallerAgent — pip install locally + SSH deploy to remote nodes
│   ├── catalog_agent.py                       CatalogAgent — pre-built recipe library, spawns agents by name
│   ├── recorder_agent.py                      RecorderAgent — keeps readings of streams as Parquet, on main or on a node
│   ├── train_agent.py                         TrainAgent — trains a version of a model from recorded readings, on a task
│   ├── scheduled_agent.py                     ScheduledAgent — first-class time triggers (daily/weekly/cron/once)
│   ├── one_off_actuator_agent.py              OneOffActuatorAgent — ephemeral one-shot HA actuator
│   ├── home_assistant_agent.py                HomeAssistantAgent — HA automation CRUD (LLM-backed, intent routing)
│   ├── home_assistant_map_agent.py            HomeAssistantMapAgent — live entity/location map via HA WebSocket
│   ├── home_assistant_state_bridge_agent.py   HomeAssistantStateBridgeAgent — HA state_changed → MQTT bridge
│   └── home_assistant_actuator_agent.py       HomeAssistantActuatorAgent — reactive MQTT→HA service actuator
│
├── catalogue_agents/                          Pre-built recipe files (loaded by CatalogAgent at startup)
│   ├── anomaly_detector_agent.py              Statistical anomaly detection over HA + Sinergym streams
│   ├── doc_to_pptx_agent.py                   PDF/TXT → PowerPoint conversion with real image extraction
│   ├── flic_agent.py                          Flic 2 buttons over Bluetooth
│   ├── manual_agent.py                        Device-manual search + PDF Q&A
│   ├── reachy_mini_agent.py                   Reachy Mini robot: voice, gestures, camera
│   ├── smart_energy_agent.py                  Smart-plug power, energy and guarded power-down rules
│   ├── timeseries_collector_agent.py          Buffered MQTT → SQLite time-series tables
│   └── weather_agent.py                       Weather by place, no API key
│
└── interfaces/
    ├── chat_interfaces.py                     CLIInterface, RESTInterface, DiscordInterface, WhatsAppInterface, TelegramInterface
    └── mcp_server.py                          MCP tools/resources for compatible clients

state/                                         Persisted agent state (auto-created, never commit to git)
├── wactorz.db                                 SQLite — spawn registry, pipeline rules, user facts, conversation, time-series
├── mqtt_outbox.db                             SQLite — durable MQTT publish queue
└── {agent-name}/
    ├── state.pkl                              Per-agent pickle (the agent's own keys)
    └── blobs/                                 One file per model, array or bytes value
```

---

_Wactorz — the 24/7 agents built for the physical world._
