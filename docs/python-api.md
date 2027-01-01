# Python API Reference

Full interactive docs are auto-generated via [pdoc](https://pdoc.dev) and available at
[`/docs/api/python/`](/docs/api/python/).

---

## Core

### `wactorz.core.actor.Actor`

Abstract base class for all actors. Override `handle_message(msg)` to receive messages.
Actors are identified by a deterministic `uuid5` of their name, so the same name always
maps to the same ID across restarts.

**Key methods:**

| Method | Description |
|---|---|
| `async handle_message(msg: Message)` | Handle messages not caught by default handlers; must be implemented |
| `async on_start()` | Called once when the actor starts — launch background tasks here |
| `async on_stop()` | Called on graceful shutdown — cleanup goes here. Given up on after `ON_STOP_TIMEOUT` seconds (30), a class attribute to raise for a longer cleanup |
| `async start()` | Start the message loop, heartbeat, and command listener |
| `async stop()` | Gracefully shut down the actor and save persistent state |
| `async send(target_id, msg_type, payload)` | Send a typed message to another actor by ID |
| `async broadcast(msg_type, payload)` | Send to all registered actors |
| `async spawn(actor_class, **kwargs)` | Spawn a child actor (inherits MQTT, registry, persistence) |
| `persist(key, value)` | Save a value (auto-routed to SQLite / memory / Pickle) |
| `recall(key, default=None)` | Load a persisted value |
| `persist_bytes(key, data)` | Save raw bytes as text, so a model travels with the state (JSON on a node and in a migration) |
| `recall_bytes(key)` | Load them back as `bytes`, or `None` when nothing is stored |
| `async publish_manifest(description="", publishes=None, capabilities=None, input_schema=None, output_schema=None)` | Publish a retained capability manifest so main can discover this actor |

**Key attributes:**

| Attribute | Type | Description |
|---|---|---|
| `actor_id` | `str` | Deterministic `uuid5` (named) or random `uuid4` |
| `name` | `str` | Human-readable name — also used as persistence folder |
| `state` | `ActorState` | Current lifecycle state |
| `metrics` | `ActorMetrics` | `messages_processed`, `errors`, `uptime`, etc. |
| `protected` | `bool` | If `True`, ignores `delete` — the agent is defined in code and cannot be recreated |
| `essential` | `bool` | If `True`, ignores `stop` as well — stopping it would remove the way to start it again |
| `AVATAR_KIND` | `str` (class) | Which of the dashboard's ready-made characters stands for agents of this class; `""` for one drawn from the agent's name |
| `avatar` | `dict[str, str \| int]` | What the heartbeat says of the agent's avatar: `{"kind": AVATAR_KIND}`, what a spawn's `avatar` gave, or `{}` |

**Enums:**

```python
class ActorState(str, Enum):
    IDLE = "idle"; RUNNING = "running"
    STOPPED = "stopped"; FAILED = "failed"

class MessageType(str, Enum):
    START = "start"; STOP = "stop"
    DELETE = "delete"; TASK = "task"; RESULT = "result"
    HEARTBEAT = "heartbeat"; SPAWN = "spawn"; TICK = "tick"
    STATUS_REQUEST = "status_request"; STATUS_RESPONSE = "status_response"

class SupervisorStrategy(str, Enum):
    ONE_FOR_ONE = "one_for_one"   # restart only the crashed actor
    ONE_FOR_ALL = "one_for_all"   # restart all siblings
    REST_FOR_ONE = "rest_for_one" # restart crashed actor + all registered after it
```

**Minimal custom actor:**

```python
import asyncio
import time

from wactorz.core.actor import Actor, Message, MessageType

class MyAgent(Actor):

    def __init__(self, **kwargs):
        kwargs.setdefault("name", "my-agent")
        super().__init__(**kwargs)

    async def on_start(self):
        asyncio.create_task(self._poll())

    async def handle_message(self, msg: Message):
        if msg.type != MessageType.TASK:
            return
        result = {"echo": msg.payload}
        target = msg.reply_to or msg.sender_id
        if target:
            await self.send(target, MessageType.RESULT, result)

    async def _poll(self):
        while True:
            await self.publish("custom/my-agent/tick", {"ts": time.time()})
            await asyncio.sleep(10)
```

---

### `wactorz.core.registry.ActorSystem`

The runtime container that owns the actor registry, MQTT publisher, and supervisor.

```python
from wactorz.core.registry import ActorSystem

system = ActorSystem(
    mqtt_broker="localhost",
    mqtt_port=1883,
)
await system.start()
```

Pass `state_dir` to override where durable state is written; omitted, it follows
`WACTORZ_STATE_DIR`, else `./state`.

**Key attributes:**

| Attribute | Description |
|---|---|
| `system.registry` | `ActorRegistry` — look up actors, deliver messages |
| `system.supervisor` | `Supervisor` — register factories, start/stop supervision |

---

### `wactorz.core.registry.Supervisor`

Erlang/OTP-style supervision tree. Each actor is registered with an async factory
function (called fresh on each restart), a strategy, and restart limits.

```python
from wactorz.core.actor import SupervisorStrategy

system.supervisor.supervise(
    "my-agent",
    make_my_agent,                             # zero-arg async factory
    strategy=SupervisorStrategy.ONE_FOR_ONE,
    max_restarts=5,
    restart_window=60.0,
    restart_delay=1.0,
)

await system.supervisor.start()
```

A crashed actor is restarted after `restart_delay`, doubled with each crash in a row up to
60 s. Once it stays up for `restart_window` the streak ends. After `max_restarts` crashes in a
row, restarts slow down — 5 minutes, doubling up to an hour — and main is told; the actor is
never given up on automatically. An actor counts as crashed when its state is `FAILED`, its
heartbeat goes silent, or it logs ten errors within a minute.

To intentionally stop an actor without triggering a restart, call
`supervisor.release(name)` before stopping it — the same pattern used by
`_handle_stop` and `_command_listener` internally.

---

### `wactorz.core.registry.ActorRegistry`

Central message router. Normally you don't instantiate this directly — it is
created by `ActorSystem` and injected into every actor.

| Method | Description |
|---|---|
| `await register(actor)` | Register an actor |
| `await unregister(actor_id)` | Unregister and clean up |
| `await deliver(target_id, msg)` | Deliver a `Message` to an actor's mailbox |
| `await broadcast(sender_id, msg_type, payload)` | Deliver to all registered actors |
| `find_by_name(name)` | Synchronously look up an actor by name |
| `all_actors()` | Returns a `list[Actor]` of all live actors |

---

## Agents

### `wactorz.agents.llm_agent.LLMAgent`

Base class for all LLM-backed agents. Manages conversation history, rolling
summarisation (triggers at 30 messages), and per-call cost tracking.

Providers (all implement `complete(messages, system)` and `stream(messages, system)`):

| Class | `--llm` flag | Primary env var | Universal fallback |
|---|---|---|---|
| `AnthropicProvider` | `anthropic` | `ANTHROPIC_API_KEY` | `LLM_API_KEY` |
| `OpenAIProvider` | `openai` | `OPENAI_API_KEY` | `LLM_API_KEY` |
| `OllamaProvider` | `ollama` | — (no key needed) | — |
| `NIMProvider` | `nim` | `NIM_API_KEY` | `LLM_API_KEY` |
| `GeminiProvider` | `gemini` | `GEMINI_API_KEY` or `GOOGLE_API_KEY` | `LLM_API_KEY` |
| `BedrockProvider` | `bedrock` | AWS's own (`AWS_PROFILE`, keys, a role, `AWS_BEARER_TOKEN_BEDROCK`) | — |

### `wactorz.agents.main.MainActor`

LLM orchestrator. Classifies every user message into `ACTUATE / HA / PIPELINE / OTHER`,
routes to the appropriate agent, and streams replies. Manages the spawn registry
(persisted to SQLite), pipeline rules, user facts, and conversation history.

### `wactorz.agents.dynamic.DynamicAgent`

Executes LLM-generated Python at runtime. Takes a `code` string defining
`setup(agent)`, `process(agent)`, `handle_task(agent, payload)` and runs them in an
async sandboxed loop. See [Agents reference](agents.md#dynamicagent) for the full
`agent` API surface.

### `wactorz.agents.monitor_agent.MonitorActor`

Tracks heartbeat timestamps for every registered actor. Publishes an alert and
notifies main when an actor's last heartbeat is older than `heartbeat_timeout` (default
60 s). Does **not** auto-restart actors — that is the Supervisor's job.

### `wactorz.agents.planner.PlannerAgent`

On-demand orchestrator. Spawned per `PIPELINE`-classified request. Discovers
available agents and generates a multi-step plan via LLM. By default MainActor
runs it in `plan_only` mode and stores a pending proposal; after approval, the
planner executes the approved plan, spawns required agents, and self-terminates.

---

## Library use

The supported surface for a program that uses Wactorz as a library is the table
at the end of [Using Wactorz as a library](library.md#stable-api); the rest of
this page documents internals that may change between releases.

### `wactorz.agent`

Declares a function as an agent; see [Bringing your own agents](agents.md#bringing-your-own-agents).
Returns the function unchanged with an `AgentSpec` attached, which `wactorz.plugins`
reads and `spec.build()` turns into a `FunctionAgent`.

| Argument | Meaning |
|---|---|
| `name` | Agent name; default from the function name (`detect_v2` → `detect-v2`) |
| `subscribes` | A topic filter or a list of them; the function is called per message |
| `publishes` | Topic the return value is published to (`None` publishes nothing) |
| `description`, `capabilities`, `input_schema`, `output_schema` | The manifest |
| `requires` | `{"ram_mb": ..., "packages": [...], ...}`, carried in the manifest and spawn record |
| `autostart` | `False` keeps the agent in the catalogue until asked for |
| `avatar` | The character the dashboard draws: a kind (`"monitor"`) or a dictionary of a kind and parts; a spawn's own `avatar` comes first |

### `wactorz.pipeline(name, steps=(), *, inputs=(), schedule=None, rules=(), description="")`

Declares a pipeline of agents and checks its wiring; see
[Pipelines](agents.md#pipelines). Returns a `Pipeline` whose `agent_names`,
`producers()`, `spawn_configs()` and `record()` describe it. Rules are
`wactorz.RuleConfig` objects, built from `RuleCondition` and `RuleAction` and
visible to the type checker, or the equivalent dicts.

### `wactorz.serve(agents=(), *, pipelines_=(), web=True, minimal=False, monitor_port=None, mqtt_broker=None, mqtt_port=None, llm=None, state_dir=None, handle_signals=False, configure_logging=False)`

A coroutine: runs the system on the caller's event loop with the given agents
(decorated functions or `Actor` subclasses) supervised beside the built-ins, for
a notebook, a web framework or any program that already has a loop. The host
keeps its signals and its logging configuration; cancelling the task stops the
system. `state_dir` is set for the run, not written to the environment.
`minimal=True` starts the monitor, the dashboard and the given agents only, and
builds no model unless `llm` names one. Raises `wactorz.StartupError` for a
configuration that cannot be started, with what it started undone; the host's
own tasks, whenever started, are left running at shutdown. Returns when the
system stops, and raises `CancelledError` when cancelled, once it has.

### `wactorz.run(...)`

`asyncio.run(serve(...))` with signal handling and the command's logging on,
for a script. Same arguments.

### `wactorz.system()`

The running `ActorSystem`, from the moment it is built until shutdown, or
`None` outside a run: `wactorz.system().registry.find_by_name("imu-anomaly")`.

### `wactorz.spec_of(fn)`

The `AgentSpec` a `@wactorz.agent` decorator recorded on `fn`: `name`,
`subscribes`, `publishes`, `options`, `build(**actor_kwargs)` for the
`FunctionAgent`. `None` for an undecorated function.

### `wactorz.schedules`

When a schedule fires, for an agent that acts on one itself (see *On a schedule
of your own* in the library guide). The spec is the dict a pipeline and a
scheduled agent take.

| Call | Description |
|---|---|
| `async for moment in ticks(spec, last=None, *, timezone=None)` | Sleep to each fire and yield its moment, in the schedule's zone; a `once` ends after its tick. `last` is the previous fire, which an interval counts from |
| `next_fire(spec, now, last=None, *, timezone=None)` | The next fire after `now` (which carries a zone), or `None` for a `once` that is done. An interval's may be past: overdue, due at once |
| `check_schedule(spec, *, timezone=None)` | Raise `ScheduleError` for a spec that cannot run |
| `ScheduleError` | A `ValueError`; also in `wactorz.errors` |

A zone that is not known is logged, naming the zone used instead, and not refused.

### `wactorz.StartupError`

A `RuntimeError` for a configuration that cannot start: an exposed bind address
without an API key, a broker certificate that cannot be loaded, a chat interface
whose token is missing. The `wactorz` command logs it and exits with status 1;
a host program catches it.

### `wactorz.errors`

Every exception the calls in this section raise, importable from one module
whichever module raises it: `StartupError`, `NoSystemError`, `NotFoundError`,
`NoAnswerError`, `ReplyError`, `AskError` and the rest. Each subclasses the
built-in a caller would catch (`LookupError`, `asyncio.TimeoutError`,
`ValueError`, `TypeError`, `RuntimeError`). The library guide's
[What to catch](library.md#what-to-catch) says which call raises which.

### `Actor.subscribe(topic, callback, *, concurrency=1, redeliver=False)`

Calls `callback(payload)` for every message matching the MQTT filter `topic`,
on one broker connection per actor. One message at a time, in order, unless
`concurrency` is above one, which runs that many at once, out of order. The
same `concurrency=` on `@wactorz.agent` covers a decorated function's
messages and tasks alike.

With `redeliver=True` the broker keeps each message until the callback has
returned, and sends it again if the actor stopped or died first, so the callback
may see one twice. See
[Messages that must not be lost](library.md#messages-that-must-not-be-lost).

### `Actor.state_dir`

The actor's own directory under the state directory, a `Path`, for files it
keeps: weights, checkpoints, a local experiment store. Exists from
construction, survives restarts, is removed with the actor on a delete. Not
migrated between nodes.

### `Actor.record_llm_cost(cost_usd, *, input_tokens=0, output_tokens=0, model="", provider="")`

Counts a model call made outside the system's providers on the actor's
dashboard counters and in the process-wide total the cost limit checks.
`wactorz.core.integrations.langchain.CostCallback` and `wactorz.core.integrations.ag2.record_reply` call
it for LangChain and AG2; `wactorz.core.integrations.ag2.model_config(me)` gives AG2's agents the
system's model.

### `Actor.publish(topic, payload, *, retain=False, qos=0)`

Publishes on the broker: a dict or list as JSON, bytes as they are, anything
else as text. The public name for what an actor sends; `_mqtt_publish` is the
implementation.

### `Actor.subscribe(topic, callback)` and `Actor.window(topic, seconds=300, max_size=1000)`

On every actor. `subscribe` calls `callback(payload)` for each message matching
the filter, on one shared broker connection; a plain function runs on a worker
thread, a coroutine function on the loop. `window` returns the
`StreamWindow` for a topic, one per topic, started on first use and stopped
with the actor.

### `wactorz.plugins`

`discover()` finds every agent the deployment brings — `wactorz.agents` entry
points of packages named in `WACTORZ_EXTENSIONS`, `WACTORZ_AGENTS`, and whatever `register()` was given — as `AgentPlugin`
objects with a `build(name=, persistence_dir=, llm_provider=, options=)` method.
`for_target("pkg.mod:attr")` is what a `type: "module"` spawn config resolves
through, and finds registered targets only.

---

## Persistence

### `wactorz.core.persistence`

Three-tier persistence layer routed automatically by key name:

| Store | Location | Used for |
|---|---|---|
| **SQLite** | `{state_dir}/wactorz.db` | Durable structured data: spawn registry, pipeline rules, user facts, contracts, time-series |
| **Process memory** | in-process, lost on restart | Ephemeral fast-access: observed samples, metrics, heartbeat state |
| **Pickle** | `{state_dir}/{actor_name}/state.pkl` | Arbitrary Python objects: custom agent state |
| **Blobs** | `{state_dir}/{actor_name}/blobs/` | Bytes, numpy arrays, torch tensors and modules, scikit-learn-family models |

`state_dir` defaults to `WACTORZ_STATE_DIR`, else `./state` — see
[Deployment](deployment.md#environment-variables).

```python
from wactorz.core.persistence import init_persistence, PersistenceAPI

db, pickle_store = init_persistence(
    run_migration=True,   # migrate existing .pkl files on first run
)

# Attach to an actor
actor._persistence_api = PersistenceAPI(db, pickle_store, actor.name)

# Then from the actor:
actor.persist("my_key", {"value": 42})
actor.recall("my_key")   # → {"value": 42}
```

---

## Config

### `wactorz.config.CONFIG`

Singleton `AppConfig` dataclass loaded from environment variables (`.env` file or
shell environment). Access directly:

```python
from wactorz.config import CONFIG

print(CONFIG.llm_provider)   # e.g. "anthropic"
print(CONFIG.mqtt_host)      # e.g. "localhost"
print(CONFIG.ha_url)         # e.g. "http://homeassistant.local:8123"
```

Key fields mirror the environment variable names in lowercase (e.g. `LLM_API_KEY` →
`CONFIG.llm_api_key`). See [deployment.md](deployment.md#environment-variables) for
the full variable reference.

---

> For full method signatures, parameter types, and docstrings see the
> [generated API reference](/docs/api/python/).
