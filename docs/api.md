# API Reference

Wactorz exposes four integration surfaces: a REST API, a WebSocket bridge, MQTT pub/sub, and an optional MCP server.

Two REST surfaces are available:

| Server | Port | Started by | Notes |
|---|---|---|---|
| **Monitor server** | `8888` | always-on (unless `--no-monitor`) | Powers the dashboard. Accepts both `/api/*` and bare paths. |
| **`--interface rest`** | `8000` | `wactorz --interface rest` | Generic chat HTTP gateway. Bare paths only (no `/api/` prefix). |

Both publish to the same MQTT broker, so external clients can mix and match.

---

## Monitor REST API (`:8888`)

Base URL: `http://localhost:8888/`. Most endpoints accept both `/api/<path>` and `/<path>`; `/api/tts` and `/api/reset` are `/api/`-only.

### `GET /health` · `/healthz` · `/livez`

Liveness probe. Returns `200 OK` with `{"status": "ok"}` whenever the process can
answer. It depends on nothing outside the process, so a broker or Home Assistant
outage never fails it: acting on a liveness failure means restarting, and a restart
would not bring the broker back.

### `GET /ready` · `/readyz`

Readiness probe. Returns `200 OK` once this process should be sent traffic, and
`503 Service Unavailable` until then, naming each check:

```json
{"status": "not ready", "checks": {"supervisor": "ok", "main": "ok", "broker": "disconnected", "database": "ok"}}
```

| Check | Passes when |
|---|---|
| `supervisor` | The supervision tree has started and shutdown has not begun (`not started`, `stopping`) |
| `main` | The `main` agent is running (`missing`, or its state: `failed`, `idle`, `stopped`) |
| `broker` | The connection to the MQTT broker is up (`disconnected`) |
| `database` | SQLite answers a query within 2 seconds (`not open`, `unavailable`) |

A monitor started on its own, with no agents in its process, reports only
`broker`, for the connection it listens on. Agents that depend on Home Assistant
or a device are not checked: the supervisor restarts them, and chat keeps working
while it does.

Every probe path is reachable without a key and under any host name, and is sent
with `Cache-Control: no-store`. The `z` spellings follow the Kubernetes
convention.

---

### `GET /api/actors`

List all registered actors with live metrics.

**Response** `200 OK`
```json
[
  {
    "id":                 "8070c998-1a59-510e-b64c-bc36b5522a19",
    "name":               "main",
    "state":              "running",
    "protected":          true,
    "essential":          false,
    "avatar":             {"kind": "main"},
    "mem":                69.9,
    "task":               "idle",
    "messagesProcessed":  42,
    "costUsd":            0.0156
  }
]
```

---

### `GET /api/actors/{actor_id}`

Get a single actor by ID. Returns the cached MQTT-derived payload from the monitor's state map (richer than the registry view).

**Response** `200 OK` — same shape as a single entry from `/api/actors`, plus metric history.
**Response** `404 Not Found` — actor not in monitor state.

---

### `GET /api/actors/{actor_id}/metrics`

Live metrics for one actor (LLM cost, tokens, messages, errors, restarts).

---

### `GET /api/actors/{actor_id}/history`

Conversation history for the actor (only useful for LLM-backed actors like `main`). Returns the persisted `conversation_history` filtered to `user` + `assistant` roles. Accepts either an `actor_id` (UUID) or a display name (e.g. `main`).

---

### `GET /api/code-versions`

Every generated agent main keeps a program for, with the version it runs. A program changes when the model repairs it, on main or on a node, and main keeps each one as a version (see *Versions of an agent's program, and going back* in the reference).

**Response** `200 OK`
```json
{"agents": [
  {"actorId": "…", "name": "collector", "node": "", "stopped": false, "description": "…",
   "active": {"version": 2, "source": "repair", "at": 1760000000.0, "outcome": "ran_cleanly",
              "error": "NameError: name 'boom' is not defined", "trusted": false,
              "sha256": "…", "lines": 42},
   "versions": 2}
]}
```

`503` when main is not running in this process.

---

### `GET /api/actors/{actor_id}/code-versions`

One agent's history: every kept version, oldest first, each with its program (`code`), where it came from (`source`: `spawn`, `repair` or `node_repair`), when (`at`), the error that led to it (`error`, redacted; null for a spawn) and how it went (`outcome`: `running`, `ran_cleanly`, `failed` or `replaced`); and `active`, the version the agent's entry holds, with the one it left (`previous`), who put it there (`by`: `spawn`, `repair`, `node_repair`, `chat` or `dashboard`) and why. `actor_id` is the agent's id or its name, `name@node` where the name is kept in more than one place. `404` for an agent main keeps no program for.

---

### `POST /api/actors/{actor_id}/code-versions/{version}/deploy` · `POST /api/actors/{actor_id}/code-versions/rollback`

Put the agent on a kept version, or back on the one the pointer last left. Body optional: `{"reason": "...", "keep_state": true}`. Recorded as made `by` `dashboard`.

The agent's entry is rewritten with the version's program and the agent is put on it. With `keep_state` true, the default, an agent running on main has the version swapped in where it runs and goes on with everything it holds (`agent.state`, its module-level values, its persisted keys); a version it cannot compile is refused with a `200` and `deployed` false, and nothing changes. With `keep_state` false it is spawned again in its place and keeps only what it persisted. An agent on a node is sent the version and started again there, keeping only what it persisted, whatever `keep_state` says. A stopped agent is only rewritten.

**Response** `200 OK`: the history as above, with `deployed` (false when the version was saved but did not reach the agent: its node is not online, or the spawn was refused) and `message`, which says which. `404` for a version not kept, `409` for the version already deployed or a rollback with nowhere to go, `400` for a version that is not a number, a reason that is not text, or a `keep_state` that is not true or false.

---

### `GET /api/nodes`

Every remote node main knows: whether it is online, its agents, its latest readings and what its machine is. `agents` are those its last heartbeat listed; `kept` is every agent that belongs to the node, also one that is starting, stopped, or away with an offline node. The readings are the node's last heartbeat; `manifest` is the retained manifest it publishes (`null` from a node that has not sent one). Empty when there is no main.

**Response** `200 OK`
```json
{
  "nodes": [
    {"node": "raspberrypi", "online": true, "agents": ["flic"], "kept": ["flic"], "last_seen": 1740000000.0,
     "version": "0.8.0", "runtime": "node", "pid": 1234, "uptime_s": 900.0,
     "cpu_pct": 3.1, "mem_used_mb": 808, "mem_free_mb": 7249, "swap_used_mb": 0,
     "load_1m": 0.1, "load_5m": 0.05, "disk_free_mb": 432492, "temp_c": 56.8, "throttled": [],
     "manifest": {"manifest_v": 1, "arch": "aarch64", "python": "3.13.5", "ram_total_mb": 8058,
                  "devices": ["bluetooth", "speaker", "gpio", "i2c"], "...": "..."}}
  ]
}
```

The fields of `manifest` are described with the `nodes/{node}/manifest` topic in [MQTT topics](mqtt_topics.md).

---

### `GET /api/history/agents/{name}` · `GET /api/history/nodes/{name}`

An agent's or a node's metrics history: one sample about every minute, oldest first, for the last `hours` (default `24`). Kept for `WACTORZ_RETENTION_METRICS_DAYS` (default `7`); an agent is sampled while the dashboard is hearing from it.

**Response** `200 OK`
```json
{
  "agent":          "weather",
  "hours":          24,
  "kept_days":      7,
  "sample_every_s": 60,
  "samples": [
    {"ts": 1740000000.0, "agent": "weather", "node": "", "state": "running",
     "memory_mb": 42.5, "messages_processed": 7, "errors": 0,
     "tasks_completed": 5, "tasks_failed": 0, "cost_usd": 0.0012,
     "queue_wait_p95_s": 0.01, "message_p95_s": 0.2, "task_p95_s": null}
  ]
}
```

A node's samples carry `node`, `online`, `cpu_pct`, `mem_used_mb`, `mem_free_mb`, `agents` (how many it ran), `swap_used_mb`, `load_1m`, `disk_free_mb`, `temp_c` and `throttled` (a list of flags, `[]` for none; `null` where the node could not tell, as for any reading it did not send). `400` when `hours` is not a finite number above 0; `503` when there is no database to keep the history in.

### `GET /api/history/agents`

One field of every agent's samples, in one request: what the dashboard draws each card's trend from. `field` is one of `memory_mb`, `messages_processed`, `errors`, `tasks_completed`, `tasks_failed`, `cost_usd`, `queue_wait_p95_s`, `message_p95_s`, `task_p95_s` (default `messages_processed`); `hours` defaults to `1`.

**Response** `200 OK`
```json
{
  "field": "messages_processed",
  "hours": 1,
  "sample_every_s": 60,
  "agents": {"weather": [[1740000000.0, 7], [1740000060.0, 9]]}
}
```

`400` for a field outside that list or a `hours` that is not a finite number above 0; `503` when there is no database.

---

### `POST /api/actors/{actor_id}/message`

Send a content message to an actor.

**Request body**
```json
{ "content": "what is the weather?" }
```

**Response** `200 OK` — `{"status": "sent"}`
**Response** `404` if not found, `400` if content missing.

---

### `DELETE /api/nodes/{node}`

Remove an offline node and every agent on it, as `/nodes remove` does. Nothing on the machine itself is erased. **Response** `200 OK` with `{"removed": ["cam"]}`, the names of the agents that went; `404` for a node main does not know, `409` for one that is online (`/nodes remove` removes that), `503` when there is no main.

---

### `DELETE /api/actors/{actor_id}`

Stop an actor, unregister it, and drop its spawn-registry entry so it is not restored on the next start. **Response** `200 OK` (`stopping ({routed})`), `404` if not found, `403` if the actor is protected.

---

### `POST /api/chat`

Send a chat message to a named agent.

**Request body**
```json
{ "message": "what is the weather?", "agent_name": "main" }
```

`agent_name` is optional and defaults to `main`, the orchestrator. It is a name or a full
address, `name@node` (see [Addressing an agent](agents.md#addressing-an-agent)).

**Response** `200 OK`
```json
{ "status": "sent", "agent": "main" }
```

`404` when no agent has the name; `409` when agents on more than one node have it, with an
`error` that lists their addresses, and when the address names one of them on a node from
before tasks went by node, which would share the task with the others (see
[Addressing an agent](agents.md#addressing-an-agent)).

The reply is delivered asynchronously over MQTT (`agents/{id}/chat`) and via the `/ws` WebSocket bridge.

---

### `GET /api/chats`

Query the persistent chat log table. Query parameters:

| Param | Description |
|---|---|
| `agent_id` | one agent's history, by its id |
| `agent` | filter by agent name: every agent that went by it |
| `role` | filter by role (`user` or `assistant`) |
| `since` | Unix timestamp float — only newer rows |
| `limit` | max rows, from 1 (default 200; more than 1000 sends 1000); anything else is refused with `400` |

An agent's question is stored as its words with the options numbered under them. A row that
is a question the ledger still knows (`GET /api/questions`) carries it, so the dashboard can
show it with its buttons, or with the pick once it is answered:

```json
{"id": 41, "ts": 1760000000.4, "agent_name": "hvac-watch", "agent_id": "…", "role": "assistant",
 "content": "Did something change at 14:02?\n\n1. maintenance\n2. real problem",
 "question": {"id": "3f2a…", "agent_id": "…", "text": "Did something change at 14:02?",
              "options": ["maintenance", "real problem"], "answer": null}}
```

The same words asked more than once are told apart by time: a row is the question asked
nearest it.

A row's `agent_id` is the id of the agent whose thread the turn is in, and the history is kept
by it: two agents may share a name, and `agent` returns the rows of both. A row stored before
ids were kept has the id its agent had then, derived from its name.

---

### `GET /api/commands`

The slash commands the chat can send, each way to type them, for the dashboard's chat box to offer as a person types `/`. They come from the orchestrator that answers the chat (main's commands, the model-free profile's few, or an orchestrator's own by name), and from the server for the few it answers itself before any orchestrator: `/agents` where nothing else does, `/deploy`, `/migrate` and `/clear-plans`.

**Response** `200 OK`
```json
{
  "commands": [
    {"usage": "/plans approve <id>", "typed": "/plans approve", "summary": "execute a proposed pipeline"}
  ]
}
```

`typed` is what goes in the box before the first argument. `/help` lists the same forms.

---

### `GET /api/cost`

Return current LLM spend, the active period, and the configured limit.

**Response** `200 OK`
```json
{
  "period":        "monthly",
  "period_key":    "2026-05",
  "spend_usd":     0.0067,
  "limit_usd":     0.70,
  "pct_used":      0.96,
  "limit_reached": false,
  "warning":       false
}
```

`limit_usd` and `pct_used` are `null` when no limit is set.

---

### `POST /api/cost/limit`

Set or update the spend limit at runtime. The override is persisted in SQLite and takes priority over the `LLM_COST_LIMIT_USD` env var.

**Request body**
```json
{ "limit_usd": 0.70, "period": "monthly" }
```

`period` must be `"daily"`, `"weekly"`, or `"monthly"`. Set `limit_usd` to `0` to disable enforcement.

**Response** `200 OK` with `{"ok": true, "limit_usd": 0.70, "period": "monthly"}`.

---

### `POST /api/cost/reset`

Clear accumulated spend for all periods.

**Response** `200 OK` with the reset cost info object.

---

### `POST /api/reset`

Clear stored state and broadcast a reset event over the dashboard WebSocket.

**Request body**
```json
{ "scope": "all", "agent": "optional-agent-name" }
```

`scope` must be one of `"chat"`, `"state"`, `"metrics"`, `"spawns"`, `"logs"`, or `"all"`.
`agent` is optional — when set, the reset is limited to that agent, by name or `name@node`, for `chat`, `state`, `metrics` and `spawns`. `logs` is this server's log files, which every agent shares, and `all` is a factory reset, which stops and wipes everything whatever agent is named; both ignore it. A `chat` reset for one agent deletes the uploaded files only that agent's thread referred to; a file another thread also shows is kept. A `state` reset also restarts each agent it covers on a node, and each on main that the supervisor runs, so the agent forgets what it read when it started as well as the file; the system's own agents (main, the monitor, the installer, the catalogue), and any the supervisor does not hold, keep running with their copies cleared.

`chat`, `state` and `metrics` also reach the agents on nodes: main asks each node concerned to clear its own copies, and waits up to 10 s for it to say so.

**Response** `200 OK` with `{"status": "ok", "scope": ..., "agent": ..., "nodes": {...}}`. `nodes` (empty for `all`, which deletes the agents on nodes rather than resetting them) says, for each node the reset concerned, `"cleared"`, `"no answer"`, `"offline"` (not asked: the request is not kept for it), or `"older release"` (a node that does not reset its agents; deploy it again). `400` if `scope` is missing or invalid; `404` if `agent` is an address and the name is not on that node; `409` if `agent` is a bare name in more than one place, main and nodes alike (the `error` lists the addresses), or an address whose agent's id cannot be found. An address of a name in more than one place resets that agent alone, and the others of the name keep everything. Also available as the `wactorz-reset` CLI for offline use.

---

### `GET /api/config`

Sanitized runtime configuration (no secrets).

---

### `GET /api/feed`

Recent activity feed events.

---

### `GET /api/models`

Every model kept with `wactorz-artifacts`: its newest version and where its pointers stand.

**Response** `200 OK`
```json
{
  "models": [
    {
      "name": "imu-detector",
      "newest": {"name": "imu-detector", "version": 4, "format": "npz", "size": 2048,
                 "sha256": "…", "metadata": {"caught": 0.92}, "reference": "imu-detector:4", "…": "…"},
      "versions": 4,
      "pointers": {
        "active": {"name": "imu-detector", "pointer": "active", "version": 3, "previous": 2,
                   "by": "dashboard", "reason": "auc 0.95", "moved_at": 1760000000.0,
                   "sha256": "…", "holds": true}
      }
    }
  ]
}
```

A pointer's `holds` is false when the version it names no longer holds the bytes it was set to, which happens once a removed version's number is reused: move the pointer.

---

### `GET /api/models/{name}`

One model: every version, oldest first, with what was said of it when it was stored (`metadata`), what it is judged on (`judged_on`, null when nothing says, and `judged_on_history`, what it was judged on before, each with who said so and when), its pointers as above, and `policy`, when its shadow may become active (below; null when nothing is set). `404` when no version of `name` is stored, `400` for a name that cannot be one (letters, digits, `.`, `_` and `-`, starting with a letter or digit).

---

### `PUT /api/models/{name}/policy` · `DELETE /api/models/{name}/policy`

When the model's shadow may become active (`docs/design/promotion-policy.md`). The policy is about the name, not a version, and holds across retrains.

**Request body** (any of the fields; the rest keep what was set, else the default)
```json
{"metric": "f1", "margin": 0.02, "min_days": 1, "min_labelled": 100,
 "significant": true, "automatic": false}
```

`metric` is one of `f1`, `precision`, `recall`, `mcc` or `false_positive_rate` (where less is better); `margin` is how much better the shadow must be on it; `min_days` how long the trial must have run, counted in the event time its pairs cover (the trial's `span`, so a replayed day is a day; `docs/design/event-time.md`); `min_labelled` how many labelled inputs it must hold; `significant` whether McNemar's test must say the difference is not chance; `automatic` whether main promotes when every term is met, or puts the promotion to the operator as a question in the Inbox, whose answer promotes or clears the shadow. Main holds every trial under way against its policy every few minutes, writes a `decision` node when the verdict changes, and says so on the feed. A trial that falls short is left running.

**Response** `200 OK`: `{"policy": {...}}` with `by` (`dashboard`) and `at`; `DELETE` answers `{"policy": null, "was": {...}}`. `400` for a field that cannot be, `404` for a model with no version.

---

### `GET /api/models/{name}/moves`

Every move of the model's pointers, newest first: who made it, why, and from which version to which. The store journals each change as it is made, whoever made it (the dashboard, the chat, the CLI beside the server), and main records the journal in the provenance graph on its next look. `limit` caps how many (default 200, at most 1000).

**Response** `200 OK`
```json
{"name": "imu-detector",
 "moves": [
   {"at": 1760000300.0, "pointer": "shadow", "change": "promoted", "version": null, "from": 4,
    "by": "dashboard", "reason": "won the trial"},
   {"at": 1760000300.0, "pointer": "active", "change": "moved", "version": 4, "from": 3,
    "by": "dashboard", "reason": "won the trial"}
 ]}
```

`change` is `moved` (set to `version`), `cleared` (unset, with the clear's own `reason`; `by` is empty for a pointer dropped by removing every version of the model), or `promoted` (the shadow cleared by a promotion, with the promotion's `by` and `reason`). Every change is kept, however quickly the next follows; one made while main was down is recorded when it starts. The history outlives the versions, so a model whose versions were all removed still has its moves. `400` for a bad `name` or `limit`, `503` when persistence is not running.

---

### `POST /api/models/{name}/active` · `POST /api/models/{name}/shadow`

Point `active`, the version agents serve, or `shadow`, the one on trial beside it, at a version.

**Request body**
```json
{"version": 3, "reason": "auc 0.95 on imu-2026"}
```

`reason` is optional. The move is recorded as made `by` `dashboard`, as the CLI's are `by` `cli`. Pointing `active` at the shadow version promotes it.

**Response** `200 OK`: `{"pointer": {...}}`, where the pointer stands now. Main publishes it on `models/{name}/{pointer}` within a few seconds.

---

### `POST /api/models/{name}/promote`

Make the shadow version active and end the trial. Body optional: `{"reason": "..."}`.

---

### `POST /api/models/{name}/rollback`

Move `active` back to the version it named before its last move. Only that one step is kept, so a second rollback returns to where the first started. Body optional: `{"reason": "..."}`.

---

### `DELETE /api/models/{name}/shadow`

End the trial: unset `shadow`. The body is optional: `{"reason": "..."}` is kept with the clear in the history.

---

### `GET /api/models/{name}/trial`

What the shadow trial shows: the pairs the serving agents kept, compared. By default the trial's own window, from when `shadow` was set to now; `since` and `until` (Unix seconds) choose another, and are the only way to read a trial that has ended. The window is when the pairs arrived, not their event time: a reading sent late, backfilled or replayed during the trial is part of it, with whatever event time it carries. Each pair is judged against the labels as the versions that answered it say they are judged (`wactorz-artifacts judge`): the shadow version the window's pairs name most often, else their active version, so a past window is judged as the versions that ran then; the pointers stand in only when the pairs name no version that says. Each pair is held against the labels of its own source (the device or topic its input came from), or of the one source the declaration names, as `GET /api/labels/effective` resolves them at the pair's event time. `positive` (label values, comma separated) judges the trial as a detector of those values instead, and `source` names the label source every pair is judged against, over the declaration's.

**Response** `200 OK`
```json
{"name": "imu-detector", "shadow": {"version": 4, "moved_at": 1760000000.0, "...": "..."},
 "since": 1760000000.0, "until": 1760086400.0, "source": "sensors/imu/left-wrist",
 "pairs": 8640, "span": {"since": 1760000000.0, "until": 1760086400.0},
 "agreement": 0.97, "flagged": {"active": 41, "shadow": 38}, "shadow_errors": 0,
 "versions": {"active": [3], "shadow": [4]},
 "latency": {"active": {"mean_ms": 1.2, "p95_ms": 2.9}, "shadow": {"mean_ms": 1.4, "p95_ms": 3.1}},
 "score": {"active_mean": 2.1, "shadow_mean": 2.0, "difference_mean": -0.1, "scored": 8640},
 "labels": {"kind": "detector", "from": "imu-detector:4",
            "judged_on": {"kind": "detector", "positive": ["fault"], "source": null, "by": "cli", "...": "..."},
            "positive": ["fault"], "labelled": 120, "positives": 9, "unlabelled": 8520,
            "sources": ["left-wrist"], "days": 1.0,
            "active": {"tp": 7, "fp": 3, "fn": 2, "tn": 108, "precision": 0.7, "recall": 0.78, "f1": 0.74,
                       "false_positive_rate": 0.027, "specificity": 0.973, "mcc": 0.72,
                       "intervals": {"precision": [0.4, 0.89], "recall": [0.45, 0.94], "false_positive_rate": [0.009, 0.077]},
                       "alarms_without_fault": 34, "alarms_per_day": 34.0,
                       "faults": {"seen": 3, "caught": 3, "recall": 1.0, "recall_interval": [0.44, 1.0],
                                  "delay_s": {"mean": 240.0, "median": 180.0, "max": 420.0}}},
            "shadow": {"...": "the same figures"},
            "mcnemar": {"active_only": 1, "shadow_only": 9, "p": 0.021, "better": "shadow"}}}
```

`policy` is where the trial stands against the model's policy, or null when none is set: `met`, each side's figure on the policy's `metric` and the shadow's `gain`, every `term` (`judged`, `margin`, `min_days`, `min_labelled`, `significant`) with what the policy wants, what the trial shows and whether that is enough, the policy itself, and `words`, the verdict as main says it. `metric` is the policy's, else the main figure of the `kind` the trial is judged as; `reported` is false when that kind reports no such figure, and the policy is then never met (`metrics` are the ones it does); `test` is `mcnemar`, or `sign` for a regressor's sign test.

`labels` is there when the trial is judged. Per input: `tp`, `fp`, `fn` and `tn` over the inputs a label covers, and the rates from them; `mcc` is the Matthews correlation, honest when faults are rare. Per fault: a fault is a stretch positive labels hold without a break (a fault labelled again inside itself stays one), `seen` when an input fell inside it, caught when anything inside it was flagged; `delay_s` is from its start to the first flag. Per day: `alarms_without_fault` are flags where no positive label held, labelled or not, and `alarms_per_day` divides them by the days of event time the inputs span (null under an hour). `intervals` and `recall_interval` are 95% Wilson intervals. `mcnemar` compares the sides over the inputs exactly one judged rightly; `better` names a side only when `p` is below 0.05. That is a detector's; `kind` says which kind the figures are.

A `classifier` (judged on the class in `judged_on.field`) has `labelled`, `unlabelled`, `sources`, `classes` (every class labelled or answered, in order), `mcnemar` as above, and per side `right`, `accuracy` with `accuracy_interval`, `no_answer` (labelled inputs it gave no class for, each counted wrong), `macro_f1`, `weighted_f1`, `per_class` (each class's `precision`, `recall`, `f1` and `support`) and `confusion`, a row per class as labelled and a column per class answered, in `classes` order, then one for no answer. A `regressor` (judged on the number in `judged_on.field`) has `labelled` (labels that are numbers), `not_numbers` (those left out), `unlabelled`, `sources`, per side `judged`, `no_answer` (labelled inputs it gave no number for), and `mae`, `rmse`, `bias` (the mean of the answer less the truth) and `worst`, all four over the `judged` inputs, the ones both sides answered, so a side is not measured on the easy inputs alone, and `closer`: on how many inputs each side was nearer the truth (an answer beats none), the `ties`, and an exact sign test's `p` and `better`.

`from` is the version whose declaration was used, or `request`. When a version says how to judge the trial but persistence is not running, `labels_unavailable` says so instead.

`agreement` is the share of pairs where both sides answered alike in what the version is judged on: both flagged or neither for a detector, the same class or number in the declared field for a classifier or a regressor, and the same output when nothing says how the version is judged; `flagged` how many inputs each side published something for; `score` is read from a `score` field in the outputs, over the pairs where both gave one. `404` when no shadow is set and no window is given, `400` for a bad `name`, `since` or `until`, `400` for `positive` values that are not label values, `503` when the pairs cannot be read because the `data` extra is not installed, or when `positive` is given and persistence is not running.

---

### `GET /api/models/{name}/trial/series`

The same pairs over time, for a chart: the pairs of the window as above, drawn at their event times, from the oldest to the newest cut into `points` stretches of equal length (120 unless said, at most 1000); with no pairs, the window itself.

**Response** `200 OK`
```json
{"name": "imu-detector", "since": 1760000000.0, "until": 1760086400.0,
 "buckets": [{"ts": 1760000360.0, "pairs": 72, "active_score": 2.1, "shadow_score": 2.0,
              "active_ms": 1.2, "shadow_ms": 1.4},
             {"ts": 1760001080.0, "pairs": 0, "active_score": null, "shadow_score": null,
              "active_ms": null, "shadow_ms": null}]}
```

Every stretch is there, with `pairs` 0 and nulls where no input came, so a chart can show the gap. `ts` is the middle of the stretch; each value is that side's mean over it. `400` for a bad `points`, and otherwise the same answers as `.../trial`.

---

### `GET /api/models/{name}/trials`

The outcomes of the model's trials that ended, newest first: how each ended (`promoted` or `cleared`), the versions on either side, the window, and the comparison above as it stood then, judged against the labels as they stood when it ended when a version said how (a label written later shows in `.../trial` with the trial's `since` and `until`, not here). `503` when persistence is not running.

---

### `GET /api/models/{name}/drift`

The drift alarms the `drift` agent raised about the model, newest first (`docs/design/drift.md`): each an `observation` in the provenance graph, with the `test` (`psi`, `ks` or `adwin`), the `column`, the `source` it was read from, the `statistic` and `threshold`, `p` for KS, `at` for the moment ADWIN found the scores changed, how many `rows` each side held, the `version` served, the current `window` and the `reference` it was compared against, and `by`, the agent. An alarm is an episode, written once when a test first crosses its threshold; the gauges `wactorz_model_drift{model,test,column}` carry the statistic as it moves.

**Response** `200 OK`
```json
{"name": "imu-detector",
 "alarms": [{"id": "…", "at": 1760086400.0, "by": "agent:drift", "what": "drift",
             "model": "imu-detector", "version": 3, "test": "psi", "column": "ay", "source": "sensors/imu",
             "statistic": 0.42, "threshold": 0.2, "alarmed": true, "p": null, "at": null,
             "rows": {"reference": 1008, "current": 288}, "detail": {},
             "window": {"source": "sensors/imu", "since": 1760000000.0, "until": 1760086400.0},
             "reference": {"source": "sensors/imu", "since": 1759395200.0, "until": 1760000000.0}}]}
```

`400` for a bad `name`, `503` when persistence is not running.

---

### `GET /api/data`

The sources with recorded readings under the state directory's `data/`: every source a recorder filed at least one hour of, and `shadow/<model>` and `serving/<model>` for pairs and serving logs (`docs/design/data-storage.md`). Each says what it holds, and the answer says the retention in force (`WACTORZ_DATA_RETENTION_DAYS`; `null` when everything is kept).

**Response** `200 OK`
```json
{"sources": [{"source": "sensors/imu/left-wrist", "hours": 312, "files": 320, "bytes": 48213990,
              "from": 1759000000.0, "to": 1760123600.0}],
 "retention_days": 30}
```

---

### `GET /api/data/{source}/series`

One `column` of `source` over a window, in `points` buckets of equal width (default 200, at most 2000), for a chart: each bucket's row count and, of the numbers in it, their mean, least and most; an empty bucket is a gap with nulls. `since` and `until` as for the profile.

**Response** `200 OK`
```json
{"source": "sensors/imu/left-wrist", "column": "ax", "since": 1760000000.0, "until": 1760086400.0, "points": 200,
 "buckets": [{"from": 1760000000.0, "to": 1760000432.0, "count": 43, "mean": 0.02, "min": -1.1, "max": 1.3}, "..."]}
```

`400` for a missing `column`, a bad source, window or `points`; `404` for a column the window's files lack; `503` without the `data` extra.

---

### `GET /api/data/{source}/profile`

The dataset card of a window of `source`: rows, span, rate, gaps, and each column described. `since` and `until` are Unix seconds; the last day ending now when unsaid. A number column reports count, missing, min, max, mean and the 5th, 50th and 95th percentiles; a text or bool column its distinct values and the most common.

**Response** `200 OK`
```json
{"source": "sensors/imu/left-wrist", "rows": 8640, "since": 1760000000.0, "until": 1760086400.0,
 "from": 1760000003.1, "to": 1760086398.7, "span_s": 86395.6, "rate_per_s": 0.1, "median_step_s": 10.0,
 "gaps": {"count": 2, "longest_s": 1800.0},
 "columns": {"ax": {"type": "number", "count": 8640, "missing": 0, "min": -3.1, "max": 12.4, "mean": 0.02,
                    "quantiles": {"0.05": -1.9, "0.5": 0.0, "0.95": 1.9}},
             "device": {"type": "text", "count": 8640, "missing": 0, "distinct": 1,
                        "top": [{"value": "left-wrist", "count": 8640}]}}}
```

`400` for a source that cannot name one or a bad window, `503` when the `data` extra is not installed. The same card from a terminal: `wactorz-data profile <source>`.

---

Every pointer move answers `200 OK` with `{"pointer": {...}}`, the pointer it moved as it stands now; for `DELETE .../shadow`, the shadow pointer as it was before it was cleared. Each answers `409` for a move the pointers do not allow now (already there, no shadow to promote, nothing to roll back to, a shadow on the active version), `404` for a name or version that is not stored, and `400` for a request that is not one; `{"error": "..."}` says which in the store's words.

---

### `GET /api/wiring`

Who publishes what, who reads it, and where the data stops: the agents and the topics between them, the topics fed from outside the system, and what looks wrong. Read from main's topic registry when asked, with no stream behind it: ask again when agents come or go. The dashboard's Wiring tab (`#/wiring`) draws it.

**Response** `200 OK`
```json
{
  "agents": [
    {"id": "…", "name": "ahu-1-scorer", "node": "ahu-edge-1", "description": "Scores AHU-1's air.",
     "publishes": ["anomalies/ahu-1"], "subscribes": ["sensors/ahu-1/#"], "reads_fields": ["temperature"],
     "models": [{"key": "model", "name": "ahu-scorer", "active": 7, "shadow": 8}],
     "asks": {"open": 1, "answered": 4, "channels": ["telegram"]}, "avatar": {"kind": "function"}}
  ],
  "topics": [
    {"topic": "anomalies/ahu-1", "producers": ["…"], "consumers": ["…"], "outside": false, "shadow": false,
     "dashboard": false, "sampled": true,
     "fields": {"ts": "float", "score": "float"}, "fields_from": "seen",
     "example": {"ts": 1760000000.0, "score": 0.2}, "seen_at": 1760000002.1},
    {"topic": "sensors/ahu-1/state", "producers": [], "consumers": ["…"], "outside": true, "shadow": false,
     "dashboard": false, "sampled": true,
     "fields": {"temp": "float", "fan": "float"}, "fields_from": "seen", "example": {"temp": 17.4, "fan": 0.62},
     "seen_at": 1760000001.0}
  ],
  "sources": [{"root": "sensors", "topics": ["sensors/ahu-1/state"]}],
  "warnings": [
    {"kind": "field_mismatch", "topic": "sensors/ahu-1/state", "consumer": "…", "missing": ["temperature"],
     "carried": ["fan", "temp"], "carried_from": "seen"},
    {"kind": "unread", "topic": "metrics/ahu-1/temp", "producers": ["…"]},
    {"kind": "no_producer", "topic": "drift/ahu-1", "consumers": ["…"]}
  ]
}
```

Agents are named by id in `producers`, `consumers` and the warnings. A topic is one an agent declares or was seen publishing (a declared pattern that seen topics fill is shown as those topics), one seen from outside that an agent reads, or a subscription nothing fills. `outside` marks a topic no agent publishes under the world's roots (`sensors/`, `home/`, `custom/`, `schedule/`, `homeassistant/`), where a sensor, Home Assistant or a script is expected to publish; `sources` groups them by root.

What a topic carries is the fields of the last payload seen on it, from its producer or from outside (`fields_from: "seen"`, with the payload as `example` and when it came as `seen_at`), or before anything is seen what its producer declares (`"declared"`). Main keeps payloads from outside only under `sensors/`, `custom/` and `agents/+/data/`, and only for topics an agent reads; any other is `sampled: false`, with nothing known of its fields. An example longer than 2,048 characters of JSON comes as `example_text`, cut, with `example_cut: true`.

`models` are the models an agent's manifest names, with where the store's `active` and `shadow` pointers stand (`null` when unset). `asks` is what the agent has asked a person, from `GET /api/questions`, or `null`. `avatar` is what the agent says of the character drawn for it, as in `GET /api/actors`; `{}` for one drawn from its name.

`shadow` marks what a model on trial publishes, under `shadow/` in front of the agent's own topic (see `GET /api/models/{name}/trial`).

`dashboard` marks a topic the dashboard itself reads: one this server relays to browsers, which is the activity feed's Home Assistant state changes (`homeassistant/state_changes`) and whatever an extension panel declares in its `topics`. The dashboard is a reader that holds no contract, so it is not among `consumers`.

The warnings: `unread`, a topic an agent publishes that no agent reads (a `shadow` topic is never one, nor is one the `dashboard` reads); `no_producer`, a subscription outside the world's roots that no agent publishes and nothing was seen on; `field_mismatch`, a field an agent declares it reads (`consumes_schema`) that the topic does not carry. A field declared as `any` names nothing, and a topic nothing is known about raises no mismatch.

`503` when no actor system runs in the monitor's process: the registry is main's.

---

### `GET /api/questions`

The questions agents have put to a person, on any channel, from main or a node: the open ones oldest first, and the newest answered ones.

**Response** `200 OK`
```json
{
  "open": [
    {"id": "3f2a…", "agent_id": "…", "agent": "hvac-watch",
     "text": "Did something change at 14:02?", "options": ["maintenance", "real problem"],
     "channel": "telegram", "user": "123456789", "asked_at": 1760000000.0,
     "answer": null, "answer_index": null, "answer_channel": "", "answered_at": 0.0,
     "answer_note": "", "fallen_back": false, "label": null,
     "context": "Supply air rose 6 degrees in ten minutes."}
  ],
  "answered": []
}
```

Read from the books agents publish on `agents/{id}/questions`. `label` is the label spec a question was asked with (`ask_operator(..., label=...)`), or `null`; see `GET /api/labels`. `context` is why the agent says it asks (`ask_operator(..., context=...)`), or empty; the dashboard's Inbox shows it, and chat channels are sent the question alone.

---

### `POST /api/questions/{agent_id}/{question_id}/answer`

Pick one of a question's options, as the dashboard's button does. The first pick on any channel is the answer.

**Request body**
```json
{"option": "maintenance", "note": "valve replaced at 14:02"}
```

`note` is optional: what the person adds in their own words, up to 500 characters. The agent keeps it with the answer as `answer_note`.

**Response** `200 OK`: `{"answer": {"id": "...", "option": "maintenance", "index": 0, "channel": "dashboard", ...}}`, the pick as it went to the agent on `agents/{agent_id}/answer`. `404` for a question that is not in `GET /api/questions`, `409` for one already answered, `400` for an option it did not offer, `503` when the broker is not connected.

A `200` says the pick was sent, not that it was first: the `409` is checked against the ledger, which learns of an answer only when the agent publishes its book again. Two picks sent at nearly the same moment can both be sent, and the agent keeps the one that reaches it first. `GET /api/questions` shows which.

The dashboard's button is checked the same way when the question is listed. A message sent with `notify_user` alone keeps no book, so its pick goes to the agent unchecked, for the agent to judge.

The installer's question about a package and main's about running model-written code are listed like any other, with `"permission": true`. They are settled only by a pick made here or on the dashboard, in the server's own process: one published on `agents/{agent_id}/answer` changes nothing. They close with `answer` set to what ended them when no pick came: `No answer in time`, `Allowed` or `The server restarted first`.

---

### `GET /api/labels`

Labels: what a source was doing over a period, as the operator, an agent or a rule said. Oldest recorded first. Query parameters, all optional:

| Parameter | Meaning |
| --- | --- |
| `source` | Only labels on this topic or entity |
| `since`, `until` | Only labels whose window touches this stretch of event time, in Unix seconds |
| `all` | `1` to include labels a later one has superseded entirely |
| `limit` | At most this many, up to 5000 (default 1000) |

**Response** `200 OK`
```json
{
  "labels": [
    {"id": "…", "source": "sensors/ahu-1", "start": 1760000000.0, "end": null,
     "value": "maintenance", "status": "partly_superseded", "recorded": 1760001860.0,
     "actor": "operator", "node": "rpi", "channel": "telegram", "note": "valve replaced",
     "question_id": "3f2a…", "model": "", "verified": false}
  ]
}
```

A label is written, never here, by an answer to a question asked with a label spec, by an agent's `agent.label(...)` on main, or by a rule's `label` action. A later label on the same source supersedes an earlier one where their windows overlap: the earlier one stays, `partly_superseded` or `superseded`. `verified` is `true` for a label from an answer the dashboard sent, from an agent or from a rule, and `false` for one from an answer heard on the broker, which anything there could have published. `400` for a parameter that is not what it should be, `503` when persistence is not running. See `docs/design/labels-and-provenance.md`.

---

### `GET /api/labels/effective`

What one `source` was doing, moment by moment: the newest label at each moment over `since` to `until` (Unix seconds, both optional). Adjacent stretches of one label are one interval, and a stretch no label covers is left out.

**Response** `200 OK`
```json
{
  "source": "sensors/ahu-1", "since": null, "until": null,
  "intervals": [
    {"start": 1760000000.0, "end": 1760003600.0, "value": "maintenance",
     "label_id": "…", "actor": "operator", "channel": "telegram", "verified": false},
    {"start": 1760003600.0, "end": null, "value": "fault",
     "label_id": "…", "actor": "operator", "channel": "dashboard", "verified": true}
  ]
}
```

`400` without a `source`, `503` when persistence is not running.

---

### `GET /api/provenance`

The provenance graph as it is (`docs/design/labels-and-provenance.md`): the nodes, oldest recorded first, filtered by `kind` (`observation`, `question`, `label`, `decision`, `action`, `model` or `outcome`), `source`, `actor` (`agent:drift`, `policy`, `operator`, ...), `status` (repeatable) and a window of event time (`since`, `until`, Unix seconds: the nodes whose window touches it), up to `limit` (1000 unless said, 5000 at most). With `edges=1` every edge into or out of a listed node comes with them. What a report of a run reads: the alarms, the retrains and the decisions, and which led to which.

**Response** `200 OK`
```json
{"nodes": [{"id": "…", "kind": "observation", "ts": 1760000000.0, "ts_end": 1760086400.0, "recorded": 1760086400.0,
            "status": "valid", "source": "sensors/imu", "actor": "agent:drift", "node": "",
            "payload": {"what": "drift", "model": "imu-detector", "test": "psi", "column": "ay", "…": "…"}},
           {"id": "…", "kind": "action", "status": "done", "source": "model:imu-detector", "actor": "agent:trainer",
            "payload": {"what": "train", "…": "…"}, "…": "…"}],
 "edges": [{"src": "…", "dst": "…", "relation": "led_to", "recorded": 1760086430.0}]}
```

`400` for a `kind`, time or `limit` that is not one, `503` when persistence is not running.

---

### `GET /api/provenance/{id}`

One node with every edge into or out of it. With `walk=down` it also carries everything that followed from the node, however far, as `nodes` (oldest first) and the edges among them as `walk_edges`; `walk=up` everything it followed from; `depth` bounds the walk.

**Response** `200 OK`
```json
{"node": {"id": "…", "kind": "observation", "…": "…"},
 "edges": [{"src": "…", "dst": "…", "relation": "led_to", "recorded": 1760086430.0}],
 "walk": "down",
 "nodes": [{"id": "…", "kind": "action", "…": "…"}, {"id": "…", "kind": "model", "…": "…"}],
 "walk_edges": [{"src": "…", "dst": "…", "relation": "led_to", "recorded": 1760086430.0},
                {"src": "…", "dst": "…", "relation": "produced", "recorded": 1760086460.0}]}
```

`404` for an id the graph does not hold, `400` for a `walk` that is not `down` or `up`, `503` when persistence is not running.

---

### `GET /api/logs`

Recent application log lines, oldest first, from an in-memory buffer of the last thousand or so; the same lines the dashboard's log view shows. Redacted on the way in.

Query, all optional: `limit` (default `200`, at most `500`), `level` (this level and above), `logger` (part of the logger's name), `turn` and `agent`.

A line written while a person's message was being answered names its `turn`: the id given to that message where it entered, which travels with everything done to answer it, through main, the planner and the agents it asks, their model and Home Assistant calls, and a task sent to an agent on a node. `?turn=` returns the lines of one answer. A line also names the `agent` that was at work when it was written, whatever logger wrote it; `?agent=` matches the name whole.

**Response** `200 OK`
```json
{
  "entries": [
    {"source": "app", "ts": 1740000000.0, "level": "INFO", "origin": "wactorz.agents.main.actor",
     "text": "[main] Intent: PIPELINE — …", "turn": "eea5bad62007", "agent": "main"}
  ],
  "capacity": 1000
}
```

An agent's own errors and log events carry the turn as well (`turn`, on `agents/{id}/errors` and `agents/{id}/logs`).

---

### `POST /api/chat/stop`

Cancel every in-flight generation. Takes no request body, and stops all of them
rather than one agent's — there is no per-agent targeting.

```bash
curl -X POST http://localhost:8888/api/chat/stop
```

```json
{ "status": "stopped", "cancelled": 2 }
```

`cancelled` is how many generations were running. Each cancelled stream
finalises and posts `⏹ Stopped.` over the WebSocket.

---

### TTS

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/tts/voices` | List available voices |
| `GET` | `/api/tts` | Synthesize speech (`?text=...&voice=...`) |

---

## RESTInterface (`:8000`)

Started with `wactorz --interface rest --port 8000`. Endpoints are at bare paths (no `/api/` prefix).

| Method | Path | Description |
|---|---|---|
| `GET` | `/health`, `/healthz`, `/livez` | Liveness: `{"status": "ok"}` |
| `GET` | `/ready`, `/readyz` | Readiness: `200` or `503`, same body as the monitor's |
| `GET` | `/metrics` | Prometheus format |
| `GET` | `/ha-map` | HA map snapshot |
| `GET` | `/actors` | List actors |
| `GET` | `/actors/{actor_id}` | Single actor |
| `POST` | `/actors/{actor_id}/message` | `{"content": "..."}` |
| `DELETE` | `/actors/{actor_id}` | Stop, unregister and forget |
| `GET` | `/actors/{actor_id}/metrics` | Metrics |
| `POST` | `/chat` | `{"message": "...", "agent_name": "main"}` |
| `GET` | `/agents` | Alias for `/actors` |
| `POST` | `/agents/command` | `{"target": "name", "command": "start|stop|delete"}` |

#### Chat response shape

```json
{ "status": "sent", "agent": "main", "response": "..." }
```

`agent_name` is optional and defaults to `main`. Any other name reaches that agent
the way typing `@<name> <message>` in chat does: main finds it running, spawns it
from the catalogue, or asks the node it runs on, and `response` is that agent's
reply. A name that is not a single word is refused with `400`.

#### Authentication

Set `API_KEY` in `.env` to require a key on **every** route except the probes. Both
`X-API-Key` and `Authorization: Bearer` are accepted. A wrong key is counted per address with the sign-in form's: a growing wait, then 15 minutes locked out, answered `429` with `Retry-After`, the right key included. With no key set the API is
open, which is why the default bind is loopback:

```bash
curl -X POST http://localhost:8000/chat \
  -H "X-API-Key: my-secret-key" \
  -H "Content-Type: application/json" \
  -d '{"message": "turn off the lights"}'
```

---

## WebSocket Bridge (`/ws`)

Connect: `ws://localhost:8888/ws`

After connection the server streams every MQTT message as a JSON object. Field names match the underlying MQTT payloads (snake_case).

```json
{
  "topic":   "agents/8070c998-1a59-510e-b64c-bc36b5522a19/heartbeat",
  "payload": {
    "actor_id":  "8070c998-1a59-510e-b64c-bc36b5522a19",
    "name":      "main",
    "state":     "running",
    "timestamp": 1709500000.0,
    "memory_mb": 69.9
  }
}
```

The dashboard also receives bespoke control frames (`delete_agent`, snapshot diffs, etc.) over the same socket, plus `server_event` frames — the live MQTT activity, relayed by the monitor so the browser never connects to the broker directly.

### Connecting from outside a browser

A program connects like any other client of this API: `X-API-Key` or `Authorization: Bearer` on the handshake, and no `Origin`. The stream is live state with no replay: after a reconnect the server sends `full_snapshot` again, and anything said in between is in `GET /api/chats`. A frame with a `type` a client does not know is safe to ignore.

`wactorz.client` is a Python client for this, and its surface is provisional:

```python
from wactorz.client import Client

async with Client.from_env() as wz:              # WACTORZ_URL, WACTORZ_API_KEY
    async for part in wz.chat.send("what is running?", to="catalog", attachments=["notes.txt"]):
        print(part.text, end="")
    for question in await wz.questions.open():
        await wz.questions.answer(question, question.options[0])
    print(await wz.request("GET", "/api/models"))  # any route without a helper
```

The monitor serves no TLS: across a network, put a proxy in front of it, or the key travels in clear. A server reached by a name of its own needs that name in `WACTORZ_ALLOWED_HOSTS`. Under Home Assistant a client cannot use ingress: it needs an `api_key` set and a published port.

### Chat frames

A chat turn is sent as `{"type": "chat", "content": "...", "agent_name": "main", "agent_id": "…", "id": "…"}`: the thread the page is in, by name and id, and the page's id for the message. Only `content` is required.

The server answers first with the agent the turn reached, which is the agent an `@mention` names when it can reach one, and otherwise the thread the page said:

```json
{"type": "turn", "agent_id": "…", "name": "catalog", "id": "…", "timestamp": 1760000000.4}
```

`id` is the message's own, so the page files the person's words in that agent's thread. Every reply frame that follows (`chat`, `stream_chunk`, `stream_end`) carries the same `from` (the agent's name) and `agent_id`.

Every reply frame of a turn also carries `turn_id`: the message's own `id`, or for a message sent without one an id the server chose, given on the `turn` frame. So turns that overlap can be told apart even when one agent answers both. A turn always closes with a `turn_end` frame, however it ended: finished, failed or stopped. A whole reply (`chat`) has no end of its own and a turn may send several, so `turn_end` is what says nothing more is coming:

```json
{"type": "turn_end", "from": "catalog", "agent_id": "…", "turn_id": "…", "timestamp": 1760000002.1}
```

A relayed `server_event` for an agent's chat message carries `thread_id`, the id of the agent whose thread it is in, when that is not the agent whose topic it came on: a voice surface relays the person's words to the agent that answers them, which it names only by name.

---

## MQTT

Broker: `mosquitto:1883` (TCP). The dashboard does not use MQTT directly — the monitor relays broker activity to the browser over `/ws` (see above).

All payloads are **snake_case JSON** with `timestamp` as a float (Unix seconds).

See [MQTT Topics](mqtt_topics.md) for the full reference. Key topics:

| Topic | Direction | Notes |
|---|---|---|
| `agents/{id}/heartbeat` | actor → all | Every 10 s. `{actor_id, name, state, memory_mb, task, protected, essential, timestamp, node, avatar}`. `avatar` is what the dashboard draws the agent from: `{}`, or a `kind` and parts (see the library guide's *The agent's avatar*). No CPU figure: agents share one process, whose CPU is on `system/host` |
| `agents/{id}/metrics` | actor → all | Same cadence. LLM agents add `input_tokens`, `output_tokens`, `cost_usd`. |
| `agents/{id}/status` | actor → all | On state change. |
| `agents/{id}/logs` | actor → dashboard | Log entries. |
| `agents/{id}/alert` | monitor / actor | Health / error alerts. Severity: `info|warning|error|critical`. |
| `agents/{id}/commands` | dashboard → actor | `{"command": "start|stop|delete"}`. Protected actors ignore delete; essential ones ignore stop. |
| `agents/{id}/spawned` | parent → all | `{child_id, child_name, timestamp}` when a parent spawns a child. |
| `agents/{id}/manifest` | actor → all | Retained capability manifest. |
| `agents/{id}/chat` | actor → UI | `{role, content, interface, ...}` |
| `system/health` | monitor → all | Every 15 s. `{timestamp, total_actors, running, stopped, failed, degraded, actors: [...]}` |
| `homeassistant/state_changes/#` | HA bridge → pipelines | HA state events. |
| `nodes/{name}/spawn` | main → runner | Remote node agent spawn. |
| `nodes/{name}/heartbeat` | runner → all | Remote node liveness. |

---

## Error handling

| HTTP status | Meaning |
|---|---|
| `200` | Success |
| `400` | Bad request (missing field, invalid period, etc.) |
| `403` | The command is not allowed for this actor — `delete` on a protected one, `stop` on an essential one |
| `404` | Actor not found |
| `503` | Registry not available |
| `500` | Internal server error |

MQTT errors are published as `agents/{id}/alert` with a `severity` field.

---

## MCP Server

The optional MCP server lives at `wactorz.interfaces.mcp_server` and is exposed by the `wactorz-mcp` console script when `wactorz[mcp]` is installed. It uses **stdio transport** and calls the Wactorz REST API configured by `WACTORZ_URL`.

```bash
wactorz --interface rest --port 8000
WACTORZ_URL=http://localhost:8000 wactorz-mcp
```

If the script is unavailable in an editable checkout:

```bash
python -m wactorz.interfaces.mcp_server
```

### Environment

| Variable | Description |
|---|---|
| `WACTORZ_URL` | Base URL for the Wactorz REST API. Default: `http://localhost:8000`. |
| `WACTORZ_API_KEY` | Optional API key sent to Wactorz REST as `X-API-Key`. |
| `HA_URL` | Optional Home Assistant base URL for direct HA tools. |
| `HA_TOKEN` | Optional Home Assistant long-lived access token. |

### Tools

| Tool | Backend |
|---|---|
| `ask_wactorz(message)` | `POST /chat` |
| `ask_agent(agent_name, message)` | `POST /chat` with `agent_name`: main hands it to that agent |
| `list_agents()` | `GET /agents` |
| `list_capabilities(keyword)` | `POST /chat` with `/capabilities` |
| `stop_agent(agent_id)` | `DELETE /actors/{agent_id}` |
| `ha_list_entities(domain)` | Home Assistant `GET /api/states` |
| `ha_get_state(entity_id)` | Home Assistant `GET /api/states/{entity_id}` |
| `ha_call_service(domain, service, entity_id, data_json)` | Home Assistant `POST /api/services/{domain}/{service}` |

### Resources

| Resource | Backend |
|---|---|
| `wactorz://agents` | `GET /agents` |
| `wactorz://capabilities` | `POST /chat` with `/capabilities` |
| `wactorz://ha-map` | `GET /ha-map` |
| `wactorz://config` | local sanitized config |
