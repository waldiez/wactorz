# Agents

All agents are Python classes that extend `Actor`. They communicate exclusively via MQTT — no direct calls between agents at runtime.

---

## Core agents

Core agents are started by the Supervisor on launch and managed with `ONE_FOR_ONE` restart policies. They are **protected** — they cannot be deleted, since nothing could recreate them. They can be stopped and started again, except for `main`, which is also **essential**: stopping it would leave chat unanswered, which is where a user would go to start it again.

---

### MainActor `[core]` `[LLM]`

**File:** `wactorz/agents/main/actor.py` (the `wactorz/agents/main/` package)

| | |
|---|---|
| **name** | `main` |
| **restarts** | 10 |
| **persists** | `_spawned_agents`, `_pipeline_rules`, `_user_facts`, `_notification_urls`, `conversation_history`, `history_summary` → SQLite |

The LLM brain of the system. Every user message — from any interface — passes through MainActor. It classifies intent with a single LLM call (`PIPELINE` / `OTHER`, plus `ACTUATE` / `HA` where Home Assistant is configured), routes to the right agent, and streams replies back. Intent classification has a 60s timeout; if it expires, MainActor falls back to `OTHER`.

Its prompts are assembled for the installation: a core every installation shares, plus what each configured integration adds — see [Prompt fragments](architecture.md#prompt-fragments). Without Home Assistant, main is never told about devices, and a turn cannot be classified as `ACTUATE` or `HA`.

#### Intent routing

| Intent | Routed to | Example |
|--------|-----------|---------|
| `ACTUATE` | `OneOffActuatorAgent` (ephemeral) — Home Assistant only | "turn off the lamp" |
| `HA` | `home-assistant-agent` — Home Assistant only | "list all automations" |
| `PIPELINE` | a new `PlannerAgent` | "notify me on Discord when the door opens" |
| `OTHER` | `main.chat()` | "what's the weather like?", "re-add it" |
| `@mention` | named actor directly | `@my-agent {"action": "status"}` |

The classifier is given the message, so `PIPELINE` is for one that states a whole rule: what triggers it and what then
happens. One that leans on the conversation goes to `main.chat()`, where the model writes the full request in a `<plan>`
block and main hands that to the planner. The plan waits for approval as any other does, a bypass prefix written by the
model is ignored, and the block is refused on social channels.

Main's model can also hand a task to an agent from its reply, with a `<delegate>` block or a line that starts with
`@agent`. Only what the model wrote counts: such a line in an agent's answer, or in a code block, is shown and not run.

A fact about a policy, such as the one that turns plan approval off, is never saved from a social channel or a voice
interface. `/memory` lists the policies main keeps.

#### Addressing an agent

An agent's full address is `name@node`: `@counter@pi-kitchen`, `@weather@main` (main is the
node `main`, also spelled `local`). A bare name is enough while one agent has it. When agents
on more than one node have the name, nothing is sent: a person is told the addresses, and a
program (`send_to`, `delegate_task`, `POST /api/chat`, `POST /api/reset`) is refused with
them. Main never picks one. The dashboard offers the addresses as buttons, and sends the
message again to the one pressed; it calls each agent of a shared name by its address, in
the chat list, the target picker and the `@mention` suggestions, and `#/chat/<name>@<node>`
opens that one's conversation. The same address works in the terminal chat and in
`/agents restart|stop|delete`, `/start` and `/migrate`, and one naming a node the agent is
not on is refused. `@` is not allowed in a new agent's name or a new node's name.

A task for an agent on a node goes on that node's own topic, `agents/at/<node>/<name>/task`,
so it reaches that agent alone. A node from before that takes tasks only by name, and every
node running the name hears a task sent by name, so while another node runs the name, a task
for the agent on such a node is refused even by its full address; deploying the node again
lifts it. A reset of a name kept in more than one place is refused too, since main keeps what
a reset clears by name.

#### Two agents of one name

A name is unique on one host, so two hosts may each run an agent of the same name. A spawn
naming a node where the name does not run, while it runs on another host, says what it
means: `"replace": true` moves that agent there, keeping its id, and `"alongside": true`
runs a second agent of the name there, under an id of its own. A spawn that says neither
spawns nothing, and you are told both. `/agents copy <agent> <node>` does the second from
chat: `/agents copy counter pi-kitchen` leaves `counter@main` running and starts
`counter@pi-kitchen` from the same config, with none of its state.

Two agents of one name on one host would share an address, so a spawn, a move or a copy
onto a host that already runs the name is refused, and so is a second agent of a name on a
node from before ids were kept, which would give it the first one's id; deploy that node
again first. `"replace"` with the name on more than one host does not say which one moves:
move one with `/migrate <agent>@<node> <node>`. Every command that acts on one agent —
`/agents restart|stop|delete`, `/start`, `/migrate`, `/agents copy`, a `<delete>` block —
takes the address, and a bare name kept on more than one host acts on none of them.

#### Memory

After every exchange, a background LLM task extracts durable facts (HA URLs, entity IDs, webhook URLs, preferences) into `_user_facts`, which are injected into the system prompt on the next call. Rolling summarisation kicks in when conversation history exceeds 30 messages. Both conversation history and user facts are stored in SQLite and survive restarts.

#### Spawn registry

Every DynamicAgent spawned during the session is saved to the spawn registry in SQLite, one entry per agent, kept by its id (`_spawned_agents_by_id`). On restart, MainActor re-spawns every entry so pipelines survive reboots. A registry from before entries were kept by id (`_spawned_agents`, by name) is read once and left as it was. A fast-path import check skips dependency installation for packages that are already available, ensuring catalog agents restore instantly.

#### Commands

Main answers slash commands without a model call: agents, nodes, models, pipelines and
plans, memory, notifications, diagnostics. `/help` on the dashboard lists them all, and the
[reference's command table](reference.md#13-interfaces) is written from the same source.

---

### PlannerAgent `[core]` `[LLM]`

**File:** `wactorz/agents/planner/` (`agent.py` plus its extracted concerns)

| | |
|---|---|
| **name** | `planner-{hash}` (ephemeral) |
| **lifetime** | per-request |

Spawned by MainActor for every `PIPELINE`-classified request. The planner samples live topic schemas from the TopicBus and, where Home Assistant is configured, queries `home-assistant-agent` for the full list of real entity IDs and resolves camera URLs, then asks the LLM to produce a multi-agent plan as a JSON array. Each step is one of three types: an `ha_actuator` agent (declarative HA service call, offered only where Home Assistant is configured), a `scheduled` agent (first-class time trigger — see [ScheduledAgent](#scheduledagent-spawned)), or a `dynamic` agent (Python code string). The planner spawns all agents, registers the pipeline rule with main, and exits. Its prompts follow the same [fragments](architecture.md#prompt-fragments) main's do, inherited from the main that spawned it.

After spawning, the planner fires a background `_bootstrap_ha_entity_states()` task that extracts HA entity IDs from the plan (generated code, `ha_actuator` actions, MQTT topics, and the enriched task string) and sends a `get_entities_state` request to `home-assistant-agent`. This re-publishes the current HA state over MQTT so freshly-spawned agents that subscribe to `homeassistant/state_changes/#` fire immediately — without waiting for the next real HA state change.

#### Camera URL resolution

Before generating the plan, the planner resolves real stream and snapshot URLs for any camera entities mentioned in the task by sending `get_camera_stream_url` and `get_camera_snapshot_url` A2A requests to `home-assistant-agent`. Resolved URLs are injected into the LLM prompt so generated agents use exact, working URLs rather than guessing `/dev/video0` or inventing proxy paths.

MJPEG proxy URLs (`/api/camera_proxy_stream/…`) require an `Authorization: Bearer` header; the planner injects an `OPENCV_FFMPEG_CAPTURE_OPTIONS` hint into the PATTERN 3 template so OpenCV passes the header automatically.

#### Supported patterns

| Pattern | Trigger | Action | Agents spawned |
|---------|---------|--------|----------------|
| 1 | HA sensor state change | HA service call | dynamic filter + `ha_actuator` |
| 2 | HA sensor state change | Discord/webhook notification | dynamic agent |
| 3 | Webcam detection (YOLO) | HA service call | dynamic YOLO + `ha_actuator` |
| 4 | Webcam detection (YOLO) | Discord/webhook notification | dynamic YOLO + dynamic notify |
| 5 | Timer/schedule | HA service call OR notification | `scheduled` + `ha_actuator` (or `scheduled` + `dynamic` notify) |
| 6 | MQTT sensor + condition | HA service call | dynamic monitor + `ha_actuator` |
| 7 | One-shot camera snapshot | Process/save still image | single dynamic agent (`httpx`) |

#### Code validation

After the LLM generates code, `_validate_pipeline_code()` scans each dynamic agent's code for common mistakes: strips `await` from synchronous agent methods, rewrites raw `aiomqtt.Client()` usage to `agent.subscribe()`, and flags direct HA REST API calls that should use `ha_actuator` instead.

#### TopicBus integration

Before generating code, the planner calls `prune_stale()` on the TopicBus registry to remove contracts from stopped agents, then reads `observed_samples` to inject real field names into the LLM prompt. This solves the vocabulary mismatch problem — the LLM writes `payload["temp"]` instead of guessing `payload["temperature"]`.

> **ℹ MQTT topic rule** — All generated agents always subscribe to `homeassistant/state_changes/#` (wildcard) and filter by `entity_id` in the payload — never by topic path. This works regardless of the `HA_STATE_BRIDGE_PER_ENTITY` setting.

---

### MonitorAgent `[core]`

**File:** `wactorz/agents/monitor_agent.py`

| | |
|---|---|
| **name** | `monitor` |
| **check interval** | 15 s |
| **heartbeat timeout** | 60 s |

Tracks heartbeat timestamps from every registered actor. If an actor's last heartbeat is older than `heartbeat_timeout` seconds it publishes an alert to `agents/{monitor_id}/alert` and notifies MainActor directly. Does _not_ auto-restart actors — restart policy belongs to the Supervisor. Infrastructure agents (`monitor`, `installer`, `main`, `home-assistant-agent`, `code-agent`, `anomaly-detector`) are excluded from user-facing notifications.

---

### InstallerAgent `[core]`

**File:** `wactorz/agents/installer_agent.py`

| | |
|---|---|
| **name** | `installer` |
| **restarts** | 3 |

Runs `pip install` in a subprocess on request. Called automatically by `CatalogAgent` before spawning a recipe that declares an `"install": [...]` list. A package not on the list of packages installed without asking (the catalogue's, the examples', `WACTORZ_PIP_ALLOW`, and what the operator has allowed with `/packages allow` or the dashboard) is asked about on the dashboard first, and not installed if the operator refuses or does not answer. Also handles remote nodes over SSH (`node_deploy`, `node_install`, `node_op` — a named read-only operation — and `node_run` — a command typed as `/nodes run`), for machines listed in `DEPLOY_TARGETS`, and takes those only from main — SSH credentials come from the environment, never from the task payload. Replies with a result dict so the caller can gate on success before proceeding.

```
@installer {"action": "install", "packages": ["httpx", "aiomqtt"]}
```

---

### CatalogAgent `[core]` `[catalog]`

**File:** `wactorz/agents/catalog_agent.py`

| | |
|---|---|
| **name** | `catalog` |
| **restarts** | 10 |
| **recipes dir** | `wactorz/catalogue_agents/` |

Pre-built agent recipe library. On startup it reads every recipe's program from `wactorz/catalogue_agents/` and injects a manifest for each recipe into MainActor so the LLM is aware of what can be spawned. When asked to spawn a recipe it first asks InstallerAgent to install any declared dependencies, then creates a DynamicAgent with the recipe code and `trusted=True` — bypassing the code safety validator since catalog agents are pre-built and tested.

#### Usage

```
@catalog list
@catalog info anomaly-detector
@catalog spawn anomaly-detector
```

A recipe starts on main. If an agent of its name already runs on a node, nothing is spawned and the catalog says so: `@catalog spawn anomaly-detector replace` moves that agent to main, keeping its id, and `@catalog spawn anomaly-detector alongside` starts a second one on main.

See the [Catalog recipes](#catalog-recipes) section below for available recipes.

---

### HomeAssistantAgent `[core]` `[LLM]`

**File:** `wactorz/agents/home_assistant_agent.py`

| | |
|---|---|
| **name** | `home-assistant-agent` |
| **restarts** | 5 |

Wraps the Home Assistant REST API. Uses multiple internal LLM calls to classify the user's intent and generate the appropriate API call.

#### Supported actions

| Action | Description |
|--------|-------------|
| `list_entities` | Fetch all entities (used by Planner and OneOffActuator) |
| `list_automations` | List all automations |
| `list_areas` | List all areas |
| `list_devices` | List all devices |
| `recommend_hardware` | Hardware recommendations using compact `get_simplified_ha_data` snapshot |
| `create_automation` | **Temporarily disabled** — currently routed to `recommend_hardware` instead of generating an automation |
| `edit_automation` | Identify and update an existing automation |
| `disable_automation`, `enable_automation` | Switch an automation off or on, keeping it |
| `delete_automation` | Remove an automation. The reply holds its configuration, to create it again from |
| `get_entities_state` | Fetch current state for explicit entity IDs and re-publish to MQTT — used by PlannerAgent bootstrap |
| `other` | Answer open-ended HA questions via a short LLM tool-call loop backed by `get_simplified_ha_data`, plus camera and history tools (see below) |
| `get_history` | Structured A2A fetch of entity state history for explicit entity IDs, returned as CSV — see [History tool](#history-tool) |

A task with `restricted: true` may look but not change: it is refused any action that creates, edits, switches or deletes an automation. MainActor sets it for social channels and the Reachy Mini bridge.

#### Camera tools

Camera requests route through the `other` intent path. The LLM tool-call loop has access to three camera-specific tools:

| Tool | Description |
|------|-------------|
| `list_camera_entities` | Returns all `camera.*` entities with state and friendly name |
| `get_camera_snapshot` | Fetches a JPEG from `/api/camera_proxy/{entity_id}` and returns it base64-encoded. The agent appends an inline markdown image tag (`![…](data:image/jpeg;base64,…)`) so the chat panel renders it. |
| `get_camera_stream_url` | Aggregates stream URLs from three sources: MJPEG proxy (always present), [Expose Camera Stream Source](https://github.com/felipecrs/hass-expose-camera-stream-source) custom integration (skipped silently if 404), and HLS/other formats via HA WebSocket `camera/capabilities` + `camera/stream`. |

Camera tools also support **A2A structured dispatch** — a peer agent can send a payload directly to `home-assistant-agent` without any LLM call:

```json
{"operation": "list_cameras"}
{"operation": "get_camera_snapshot", "camera_entity_id": "camera.front_door"}
{"operation": "get_camera_stream_url", "camera_entity_id": "camera.backyard"}
{"operation": "get_camera_snapshot_url", "camera_entity_id": "camera.backyard"}
```

`get_camera_snapshot_url` returns only the URL (no HTTP fetch) — useful when a peer agent (e.g. PlannerAgent) needs to embed the URL in generated code rather than fetch the image itself. The response `data.snapshot_url` is the `/api/camera_proxy/{entity_id}` path and requires an `Authorization: Bearer <HA_TOKEN>` header to fetch.

#### History tool

Also available through the `other` intent's LLM tool-call loop is `get_entity_history`, backed by `get_entity_history()` in `ha_helper.py` (calls HA's `/api/history/period` REST endpoint). The system prompt tells the LLM to first call `get_simplified_ha_data` to resolve friendly names to `entity_id`s, then call `get_entity_history` with those IDs. The user message is prefixed with the current local datetime so the LLM can convert relative times ("yesterday midnight", "Saturday at 17:00") into ISO-8601 timestamps with UTC offset; returned timestamps are localised back to the server's timezone (`localise_history_timestamps`) so they line up with what the user asked for.

Like the camera tools, history also supports **A2A structured dispatch**:

```json
{"operation": "get_history", "entity_ids": ["sensor.office_temperature"], "start_time": "2026-06-28T00:00:00", "end_time": "2026-06-29T00:00:00"}
```

This path skips the LLM entirely and returns the raw history alongside a flattened CSV (`entity_id,last_changed,state,unit_of_measurement`) via `history_to_csv()`, for peer agents that want tabular data rather than JSON.

#### Prompts

All LLM system prompts used by this agent live in `wactorz/agents/prompts/home_assistant_prompts.py`.

#### Configuration

```bash
HA_URL=http://homeassistant.local:8123
HA_TOKEN=eyJ...   # Long-lived access token
```

---

### OneOffActuatorAgent `[core]`

**File:** `wactorz/agents/one_off_actuator_agent.py`

| | |
|---|---|
| **name** | `one-off-actuator-{hash}` (ephemeral) |
| **lifetime** | single request |

Spawned by MainActor for `ACTUATE` intent requests — immediate one-shot device control. Before spawning, MainActor fetches the full HA entity list via `home-assistant-agent` and appends it to the request text so the actuator's LLM can resolve natural language device names ("the lamp") to specific entity IDs (`light.wiz_rgbw_tunable_02cba0`).

An ordinary light command ("turn off the kitchen lights", "dim the bedroom lamp") is resolved without the LLM, when every word of it is part of the command or a name of the light or its room. Anything else goes to the LLM: another device, a second command, or a choice between two lights that fit equally well.

The agent resolves the request to HA service calls, executes them via the HA WebSocket API, sends the result back to MainActor, then deletes itself. The resolver LLM call and the one-shot actuation wait both allow up to 120s, which gives local Ollama models enough time to respond without prematurely timing out.

Examples: "turn on the living room light", "set heating to 23 degrees", "lock the front door".

---

### HomeAssistantActuatorAgent `[core]`

**File:** `wactorz/agents/home_assistant_actuator_agent.py`

| | |
|---|---|
| **name** | set at spawn time |
| **spawned by** | PlannerAgent |

The reactive action end of every HA pipeline. Subscribes to one or more MQTT topics, evaluates an optional detection filter and HA entity conditions, enforces a configurable cooldown, and calls HA services via a persistent WebSocket connection.

```
DynamicAgent (sensor/filter) → MQTT topic → HomeAssistantActuatorAgent → HA service call
```

Configured with an `ActuatorConfig` specifying `mqtt_topics`, `detection_filter`, `conditions`, `actions`, and `cooldown_seconds`. Detection filter supports equality and operator dicts (`{"gte": 0.7}`).

---

### HomeAssistantStateBridgeAgent `[core]`

**File:** `wactorz/agents/home_assistant_state_bridge_agent.py`

| | |
|---|---|
| **name** | `home-assistant-state-bridge` |
| **restarts** | 5 |

Subscribes to the Home Assistant WebSocket API and republishes every state-change event to MQTT so pipeline agents can react to device events without polling HA directly.

#### Topic format

| Config | Topic published |
|--------|-----------------|
| `HA_STATE_BRIDGE_PER_ENTITY=0` (default) | `homeassistant/state_changes` — all entities on one flat topic |
| `HA_STATE_BRIDGE_PER_ENTITY=1` | `homeassistant/state_changes/{domain}/{entity_id}` |

> **⚠ Always use the wildcard** — Subscribe to `homeassistant/state_changes/#` and filter by `entity_id` in the payload. Never hardcode the per-entity topic path — it may not exist depending on configuration.

#### Payload

```json
{
  "entity_id": "light.wiz_rgbw_tunable_02cba0",
  "domain":    "light",
  "new_state": {"state": "on", "attributes": {}},
  "old_state": {"state": "off", "attributes": {}}
}
```

---

### HomeAssistantMapAgent `[core]`

**File:** `wactorz/agents/home_assistant_map_agent.py`

| | |
|---|---|
| **name** | `home-assistant-map-agent` |
| **restarts** | 5 |

Maintains a live map of entity IDs to friendly names and domains. Used by PlannerAgent and OneOffActuatorAgent to resolve user-friendly device names ("the living room lamp") to actual HA entity IDs before generating pipeline code or executing service calls.

---

### ScheduledAgent `[spawned]`

**File:** `wactorz/agents/scheduled_agent.py`

| | |
|---|---|
| **name** | set at spawn time (e.g. `evening-lights-trigger`) |
| **spawned by** | PlannerAgent (pattern 5 — scheduled trigger) |
| **persists** | `_schedule_state` (last fire time, fire count) → the agent's `state.pkl` |

First-class scheduled trigger primitive. Sleeps until the next fire time, publishes to its topic, then loops. Replaces the broken `while True: if datetime.now()…` patterns that LLM-generated dynamic agents kept producing for time-based rules.

#### Schedule spec

```python
{"type": "daily",    "at": "17:00"}
{"type": "weekly",   "at": "07:00", "days": ["mon", "tue", "wed", "thu", "fri"]}
{"type": "interval", "seconds": 1800}
{"type": "once",     "at": "2026-05-02T17:00:00"}    # ISO-8601 local time
{"type": "cron",     "expr": "0 17 * * *"}            # escape hatch
```

Day names: `mon|tue|wed|thu|fri|sat|sun` (full names also accepted).

#### Fire topic

Publishes to `schedule/{name}/fired` with payload:

```json
{"fired_at": "<ISO-8601 UTC>", "schedule_type": "daily", "agent": "evening-lights-trigger"}
```

A downstream `ha_actuator` or `dynamic` agent subscribes to this topic and performs the actual action.

#### Timezone resolution

1. Schedule spec's optional `"tz"` field (e.g. `"Europe/Athens"`)
2. `timezone` kwarg injected by MainActor from the user's `pref_timezone` fact
3. System local timezone

A name that is not a zone is passed over with a warning naming the zone used instead; the status reply's `tz` shows it too.

#### Catch-up behaviour on restart

- **`once` schedules** — fire if missed within the last 5 minutes; otherwise the agent self-deletes silently.
- **Recurring schedules** — never catch up. Resume from the next fire time.

#### When the clocks change

A time of day keeps to the wall clock, also in the system's own zone: `17:00` stays 17:00 in summer and in winter. On the night the clocks go back, a time that comes twice fires the first time only; on the night they go forward, a time that is skipped fires as much later as the clocks moved, and a cron one as they move. An interval, and a cron expression for every hour, runs through both of the repeated hours.

The internal sleep is bounded to 5 minutes so DST transitions, system clock jumps, and laptop sleep don't strand the agent.

When it fires is worked out by `wactorz.schedules`, which an agent of your own can use the same way (see *On a schedule of your own* in the library guide).

---

### TimeSeriesCollector `[core]`

**File:** `wactorz/catalogue_agents/timeseries_collector_agent.py`

| | |
|---|---|
| **name** | `timeseries-collector` |
| **restarts** | 5 |
| **persists** | `sensor_readings`, `detections`, `ha_state_changes`, `actuations` → SQLite |

Background data collector that subscribes to MQTT topics and writes every message to SQLite time-series tables. No LLM involved — pure append-only data collection for historical queries and ML training.

#### Subscriptions

| Topic pattern | Data type |
|---------------|-----------|
| `sensors/#` | Sensor readings (temp, humidity, energy, etc.) |
| `custom/sensors/#` | Custom agent sensor data |
| `custom/detections/#` | YOLO/camera detection events |
| `homeassistant/state_changes/#` | HA state change events |
| `sinergym/env/+/observation` | Sinergym simulation step data |
| `sinergym/env/+/episode` | Sinergym episode start/end events |

#### Write strategy

Messages are buffered in memory and flushed to SQLite every `batch_interval` seconds (default: 5s) or when the buffer reaches `batch_size` (default: 200 messages). A final flush runs on agent stop. Data older than `retention_days` (default: 90) is pruned automatically every 6 hours.

#### Sinergym data handling

Sinergym observations are flattened into individual field rows: each `obs_i` dimension, each `action_i` dimension, `reward`, `step`, `episode`, and every numeric field from the `info` dict (`info_total_power_demand`, `info_total_temperature_violation`, etc.). Episode end events are stored as summary rows (`ep_total_reward`, `ep_mean_reward`, `ep_steps`, etc.).

#### Commands

```
@timeseries-collector stats     — show received/written counts and table row counts
@timeseries-collector prune     — force immediate data pruning
```

#### Configuration (environment variables)

```bash
TS_RETENTION_DAYS=90       # auto-prune data older than this (default: 90)
TS_BATCH_INTERVAL=5.0      # flush to SQLite every N seconds (default: 5)
```

---

## DynamicAgent

**File:** `wactorz/agents/dynamic/` (`agent.py` plus its extracted concerns)

| | |
|---|---|
| **name** | set at spawn time |
| **spawned by** | MainActor, PlannerAgent, CatalogAgent |

The core extensibility primitive. DynamicAgent compiles and runs a Python code string at runtime — the LLM writes the code, Wactorz executes it. Three optional functions can be defined:

| Function | When called | Notes |
|----------|-------------|-------|
| `async def setup(agent)` | Once at start | Always runs as a background `asyncio.create_task` — never blocks the heartbeat loop. Long-running MQTT subscription loops go here. |
| `async def process(agent)` | Every `poll_interval` seconds | For periodic work. Timeout: 120s per call. Only started after `setup()` returns (or immediately if no setup). |
| `async def handle_task(agent, payload)` | On every inbound TASK message | Must return a dict. Timeout: 60s per call. Used for command/response interactions. |

> **A task's payload is untrusted input.** On main, any agent may send one; on a node, any node on the broker may, on its node's topic (`agents/at/<node>/<name>/task`) or by name (`agents/by-name/<name>/task`); and a person's text, or a page another agent fetched, may carry instructions meant for a model. Check what `handle_task` acts on, and never run, install or fetch what a payload names without checking it.

#### Agent API (`agent` object inside generated code)

| Method | Sync/Async | Description |
|--------|------------|-------------|
| `await agent.publish(topic, payload)` | async | Publish a dict to any MQTT topic |
| `agent.subscribe(topic, callback)` | **sync** | Subscribe to MQTT topic; callback is `async def cb(payload)`. Returns immediately. |
| `await agent.send_to(name, payload)` | async | Send a TASK message to another actor by name |
| `await agent.log(message)` | async | Publish to the agent's log stream |
| `await agent.alert(message, level)` | async | Publish an alert (`info`, `warning`, `error`) |
| `agent.persist(key, value)` | **sync** | Write a value (routes to SQLite/memory/Pickle based on key) |
| `agent.recall(key)` | **sync** | Read a persisted value |
| `agent.artifact_path(key)` | **sync** | Where the artifact the spawn names as `key` is on this host — `"artifacts": {"model": "imu-detector:3"}` in the spawn, then `onnxruntime.InferenceSession(agent.artifact_path("model"))`. A file, or for a directory artifact the directory it unpacks to; a `str`. `KeyError` naming the keys the spawn gave for any other |
| `await agent.load_model(key)` | async | The artifact named `key`, loaded once: a dict of numpy arrays for `npz` and `safetensors`, an array for `npy`, an `onnxruntime.InferenceSession` for `onnx`, the checkpoint for a `state_dict` (tensors, and numeric numpy arrays beside them), bytes for `raw`. A pickle, joblib file or whole torch module only with `allow_code=True` |
| `agent.artifacts` | — | Each artifact the spawn names: name, version, format, size and path |
| `agent.state` | — | In-memory dict (not persisted) |
| `agent.window(topic, seconds)` | **sync** | Create a sliding time window over an MQTT topic stream |
| `agent.declare_contract(...)` | **sync** | Register a TopicBus contract for auto-wiring |
| `await agent.query_ts(hours, field, ...)` | async | Query historical sensor data from main's SQLite |
| `await agent.query_detections(hours, ...)` | async | Query historical YOLO detections from main's SQLite |
| `await agent.query_ha_states(hours, ...)` | async | Query historical HA state changes from main's SQLite |
| `await agent.ts_stats()` | async | Row counts for all time-series tables |
| `agent.agents()` | **sync** | List all currently running agents |
| `agent.topics(keyword)` | **sync** | List known MQTT topics |

#### Time-series queries

Any dynamic agent can query historical data collected by the TimeSeriesCollector:

```python
async def handle_task(agent, payload):
    # Get last 24h of temperature readings
    rows = await agent.query_ts(hours=24, field='temp')

    # Get as pandas DataFrame for ML training
    df = await agent.query_ts(hours=168, entity_id='sensor.kitchen_temp', as_dataframe=True)

    # Query YOLO detections
    df = await agent.query_detections(hours=12, class_name='person', as_dataframe=True)

    # Check available data volume
    stats = await agent.ts_stats()
    # {'sensor_readings': 145230, 'detections': 8920, ...}
```

The history lives in main's database. On a node, a query reads it from main
over the broker, a page at a time, so there it must be awaited; written with
`await`, the same code runs on main and on a node. On main the call without
`await` works too, as it always has. On a node that form fails as soon as
its result is used, and the error says to add `await`. If main does not answer
a read, the agent gets no rows (`None` for a DataFrame) and the node logs why.

#### Code safety

LLM-generated agents go through a 5-layer defense:

1. **Prompt engineering** — LLM prompt lists sync vs async methods
2. **Code sanitizer** — regex strips `await` from sync methods, removes LLM self-setup blocks
3. **Safety validator** — blocks `os.system`, `eval`, `__import__`, file writes, raw sockets
4. **Callback wrapper** — catches `TypeError` from accidental `await None` in subscribe callbacks
5. **LLM self-correction** — if `setup()` crashes, traceback is sent to LLM for fix (2 attempts)

Catalog agents spawn with `trusted=True` and bypass layers 2-3 (sanitizer + safety validator), since their code is pre-built and may legitimately use `__import__`, `subprocess`, etc.

#### Example — MQTT subscription

```python
async def setup(agent):
    async def on_state(payload):
        if payload.get("entity_id") != "light.my_lamp":
            return
        if payload.get("new_state", {}).get("state") == "on":
            import httpx
            async with httpx.AsyncClient() as c:
                await c.post(
                    "https://discord.com/api/webhooks/...",
                    json={"content": "Lamp turned on!"}
                )
            await agent.log("Discord notification sent")

    agent.subscribe("homeassistant/state_changes/#", on_state)
```

#### Example — periodic polling

```python
async def setup(agent):
    agent.state["count"] = int(agent.recall("count") or 0)

async def process(agent):
    agent.state["count"] += 1
    agent.persist("count", agent.state["count"])
    await agent.publish("custom/counter", {"count": agent.state["count"]})
```

---

## LLMAgent base class

**File:** `wactorz/agents/llm_agent.py`

Base class for all LLM-backed agents. Manages conversation history, rolling summarisation (compresses the oldest half of history when the message count exceeds `summarize_threshold=30`), and cost tracking. Conversation history and summary are persisted to SQLite and restored on startup.

#### Providers

| Class | Flag | Env var | Notes |
|-------|------|---------|-------|
| `AnthropicProvider` | `--llm anthropic` | `ANTHROPIC_API_KEY` | Default. Streaming supported. |
| `OpenAIProvider` | `--llm openai` | `OPENAI_API_KEY` | Any OpenAI-compatible endpoint. |
| `OllamaProvider` | `--llm ollama --ollama-model llama3` | — | Local. No cost tracking. |
| `NIMProvider` | `--llm nim --nim-model meta/llama-3.3-70b-instruct` | `NIM_API_KEY` | NVIDIA NIM. Free tier: 1000 req/month per model. |
| `GeminiProvider` | `--llm gemini --gemini-model gemini-3.5-flash-lite` | `GEMINI_API_KEY` | Google Gemini via the `google-genai` SDK. Free tier available. |
| `BedrockProvider` | `--llm bedrock` (model in `LLM_MODEL`) | AWS credentials | Amazon Bedrock, every model it serves, through the Converse API. |

All providers receive the same `complete(messages, system)` and `stream(messages, system)` calls. Ollama sends the system prompt as the first `{"role": "system"}` message in the native `/api/chat` payload, so local models receive the same persona/instructions as hosted providers.

#### Cost tracking

All providers track token usage and compute cost in USD per call. Costs are accumulated in `LLMAgent.metrics` and published with every heartbeat.

Pricing is resolved dynamically: on startup, `LLMAgent` fetches live per-token rates from the [LiteLLM model catalogue](https://github.com/BerriAI/litellm/blob/main/model_prices_and_context_window.json) and caches them for 24 hours. If the fetch fails or the model isn't listed, it falls back to the hardcoded `_FALLBACK_PRICING` table in `llm_agent.py`. To debug which source a model is using, call `pricing_info(model_name)` — it returns `source` (`"live"` or `"fallback"`), rates, and cache age.

#### Spend limit

A hard cap on LLM API spend can be set per period. When the limit is reached, further LLM calls are blocked and the agent replies with a "limit reached" message instead of calling the API.

Configure via env vars (startup default):

```
LLM_COST_LIMIT_USD=0.70
LLM_COST_LIMIT_PERIOD=daily   # daily | weekly | monthly | total
```

The limit can also be updated at runtime from the dashboard Settings tab or via `POST /api/cost/limit` — the runtime value persists in SQLite and takes priority over the env var. Spend resets automatically at period boundaries (midnight UTC for daily, Monday for weekly, first of the month for monthly). To reset manually, call `POST /api/cost/reset`.

The dashboard COST tile shows a progress bar: yellow at 80% of the limit, red at 100%.

See [API reference](api.md#cost-management) for the full endpoint spec.

---

## Catalog recipes

Recipes live in `wactorz/catalogue_agents/` as plain Python modules, each one the program itself; the module's source is what gets sent. They are loaded by `CatalogAgent` at startup and spawned on demand as DynamicAgents with `trusted=True` (safety validator bypassed).

| Recipe name | File | Description | Deps |
|-------------|------|-------------|------|
| `doc-to-pptx-agent` | `doc_to_pptx_agent.py` | Converts PDF or TXT documents into PowerPoint presentations. Extracts embedded images from PDF; optionally uses NIM FLUX for slides without images. | `pymupdf`, `pdfplumber`, `pillow` |
| `anomaly-detector` | `anomaly_detector_agent.py` | Learns normal patterns from time-series data (HA sensors and Sinergym), detects anomalies in real-time. Statistical z-score, percentile range, rate-of-change, and absence detection. Works with both real-world HA devices and simulated building data. | `aiomqtt`, `numpy` |
| `smart-energy` | `smart_energy_agent.py` | Conversational Home Assistant smart-plug helper. Imports power-reporting plugs, tracks live watts plus kWh/cost, publishes energy summaries, and only powers down plugs through explicit guarded rules. | none |
| `manual-agent` | `manual_agent.py` | Searches the web for device manuals, downloads PDFs, extracts text, and answers questions about them using the agent's LLM. | `httpx`, `pdfplumber`, `duckduckgo_search` |

> **💡 Adding a recipe** — Write the program as `wactorz/catalogue_agents/my_agent.py` (`setup`, `process`, `handle_task`, `cleanup`, as any dynamic agent's code), then add an entry to `_build_catalog()` in `wactorz/agents/catalog_agent.py`. The recipe is available on the next restart without any other changes.

---

## Bringing your own agents

Wactorz is a library as much as an application: an agent you already have — a
trained model, a class with its own loop — runs supervised beside the built-in
ones, with persistence, heartbeats and a dashboard card, without forking
`app.py`. The full walkthrough with examples is [Using Wactorz as a library](library.md);
this section is the reference.

### One function, one decorator

The smallest agent is a function. `@wactorz.agent` gives it a name, topics and
a manifest, and leaves it a plain function you can still call and test:

```python
import wactorz

@wactorz.agent(
    name="imu-anomaly",
    subscribes="sensors/imu/#",
    publishes="anomalies/imu",
    description="Flags IMU readings the trained model calls abnormal.",
    requires={"ram_mb": 128, "packages": ["numpy"]},
)
def detect(reading: dict) -> dict | None:
    return reading if MODEL.score(reading) > 4.0 else None
```

The function is called once per message with the decoded payload, and once per
task sent to the agent by chat (`@imu-anomaly {...}`) or by another agent.
What it returns is published to `publishes`, or sent back as the task's
result; `None` publishes nothing. A plain function runs on a worker thread, so
a slow model never holds the event loop; a coroutine function runs on the
loop. A function that takes a second parameter is given the actor, for
`persist`, `recall`, `publish` and the `options` a spawn config passed it.

### An `Actor` subclass

For an agent with its own lifecycle, subclass `Actor`. The base class now
subscribes and keeps windows for you, on one shared broker connection that is
closed when the actor stops:

```python
from wactorz.core.actor import Actor, Message, MessageType

class MyAgent(Actor):
    DESCRIPTION = "Watches the pump."
    CAPABILITIES = ["pump"]

    async def on_start(self):
        self.subscribe("sensors/pump/#", self.on_reading)        # async or plain callback
        self.flow = self.window("sensors/pump/flow", seconds=60)  # rolling window

    async def on_reading(self, payload: dict):
        if self.flow.falling(threshold=2.0):
            await self.publish("alerts/pump", {"flow": payload})

    async def handle_message(self, msg: Message):
        if msg.type != MessageType.TASK:
            return
        result = {"flow_mean": self.flow.mean("value")}
        if isinstance(msg.payload, dict):
            result["_task_id"] = msg.payload.get("_task_id")
        await self.send(msg.reply_to or msg.sender_id, MessageType.RESULT, result)
```

`DESCRIPTION`, `CAPABILITIES`, `REQUIRES`, `INPUT_SCHEMA` and `OUTPUT_SCHEMA` on
the class are read into the catalogue entry; `AGENT_NAME` names the agent
(default: the class name, `MyAgent` → `my-agent`); `AUTOSTART = False` keeps it
in the catalogue until asked for.

### Registering it

Three ways in, all equivalent once the system is up (a package's entry points load once it is named in `WACTORZ_EXTENSIONS`):

| How | Where | For |
| --- | ----- | --- |
| `wactorz.run(agents=[detect, MyAgent], web=True)` | a script | development, a single deployment |
| `WACTORZ_AGENTS=mypkg.agents:detect,mypkg.agents:MyAgent wactorz` | the environment | a configured deployment |
| `[project.entry-points."wactorz.agents"]` in your package's `pyproject.toml` | the package, named in `WACTORZ_EXTENSIONS` | an installed package |

A registered agent is supervised at startup, listed by `@catalog list`, and
restored from the spawn registry after a restart. A spawn config may also name
it by path, `{"type": "module", "target": "mypkg.agents:detect", "name":
"imu-left", "options": {...}}`, which is how one function runs under several
names — but only a registered target is accepted, because a spawn config can be
model-authored. For the same reason its `options` may not name `name`,
`actor_id`, `persistence_dir` or `llm_provider`: those are the system's to
choose, and a spawn whose options name one is refused, saying which.

### Profiles

Without Home Assistant configured (`HA_URL` and `HA_TOKEN`) the Home Assistant
agents do not start; `WACTORZ_HA_AGENTS=on|off` decides outright.
`wactorz --minimal` (or `WACTORZ_MINIMAL=1`, or `wactorz.run(..., minimal=True)`)
starts the monitor, the dashboard and your agents only — no orchestrator,
catalogue or installer, so no model API key is needed.

### Pipelines

Steps that work together are declared together. Each step stays an agent of
its own; the pipeline groups them, adds a schedule and rules, and records
itself beside the planner's pipelines so `/rules` lists it and `/rules delete`
deletes the whole of it, until the next start:

```python
watch = wactorz.pipeline(
    "imu-watch",
    steps=[detect, notify, report],              # decorated functions, Actor classes or targets
    inputs=["sensors/imu/#"],                    # what comes from outside (the first step may omit it)
    schedule={"type": "interval", "seconds": 300},   # a scheduled agent ticking pipelines/imu-watch/tick
    rules=[{"triggers": ["anomalies/imu"],
            "conditions": [{"field": "score", "op": "gt", "value": 20}],
            "actions": [{"type": "publish", "topic": "alerts/imu", "payload": {"level": "high"}}],
            "cooldown_seconds": 30}],
)
```

Wiring is checked when the pipeline is declared: a step or rule listening on a
topic nothing in the pipeline publishes, and not named in `inputs`, is a
`ValueError` before anything starts. A pipeline declared at module level is
found through `WACTORZ_PIPELINES=mypkg.flows:watch`, a `wactorz.pipelines`
entry point, or `wactorz.run(pipelines_=[watch])`; its agents are supervised
at startup like any plugin. The schedule takes every form `ScheduledAgent`
accepts. In the minimal profile there is no main, so the rule record is
skipped and the agents simply run.

### RuleAgent `[spawned]`

The glue between stages without a program per rule: trigger topics, conditions
on the payload, a cooldown, and actions. Spawnable on its own with
`"type": "rule"`:

```json
{"type": "rule", "name": "imu-alert",
 "triggers": ["anomalies/imu"],
 "conditions": [{"field": "score", "op": "gt", "value": 10}],
 "actions": [{"type": "publish", "topic": "alerts/imu", "payload": {"level": "high"}},
             {"type": "task", "agent": "notify", "payload": {"text": "IMU anomaly {score}"}},
             {"type": "webhook", "url": "https://hooks.example/imu"}],
 "cooldown_seconds": 30}
```

Conditions take `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `contains`,
`exists` and `absent` (or `==`, `>`, and so on), with dotted fields such as
`reading.ax`. An action's payload may name trigger fields in braces and carries
the trigger payload under `trigger` unless `include_trigger` is false. A task
sent to a rule is a trial run: the payload is judged as a trigger and the
verdict returned. Home Assistant service calls stay with `ha_actuator`.

A complete example, a trained model over IMU readings on MQTT, is in
[`examples/imu_anomaly/`](https://github.com/waldiez/wactorz/tree/main/examples/imu_anomaly).
