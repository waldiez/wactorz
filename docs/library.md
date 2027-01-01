# Using Wactorz as a library

Wactorz is an application, the `wactorz` command with its dashboard, planner
and catalogue, and it is a library: the supervision, persistence, MQTT wiring
and dashboard underneath, for agents you write yourself. This guide is the
library side, from one function to a declared pipeline, with no Home Assistant
and no language model required.

Everything here is in `examples/imu_anomaly/`, runnable end to end.

## Install

```bash
pip install wactorz
docker compose up -d mosquitto     # or any MQTT broker on localhost:1883
```

## One function is an agent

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
    score = MODEL.score(reading)
    return {"score": score, "reading": reading} if score > 4.0 else None
```

`detect` is still a function: call it in a test, import it elsewhere. As an
agent it is called once per message on `sensors/imu/#` with the decoded
payload, and once per task sent to it by chat or by another agent. What it
returns is published to `anomalies/imu`; `None` publishes nothing. A task's
payload is untrusted input: on a node, any node on the broker may send one by
name, so check what the function acts on. A plain
function runs on a worker thread, so a slow model never holds the event loop
every other agent shares; a coroutine function runs on the loop.

A function that wants the actor takes it as a second parameter, for state,
options and publishing elsewhere:

```python
@wactorz.agent(subscribes="sensors/imu/#", publishes="anomalies/imu")
def detect(reading: dict, me: wactorz.FunctionAgent) -> dict | None:
    model = me.options.get("_model")           # loaded once, kept on the actor
    if model is None:
        model = load(me.options.get("model", "imu.onnx"))
        me.options["_model"] = model
    score = model.score(reading)
    if score < 4.0:
        return None
    me.persist("anomalies_total", int(me.recall("anomalies_total", 0)) + 1)
    return {"score": score, "reading": reading}
```

`persist` and `recall` keep small values across restarts and migrations:
counters, thresholds, calibration. Keep the model itself in a file and load it;
do not persist the model object.

## Start it

From a script, the dashboard on, nothing else:

```python
wactorz.run(agents=[detect], minimal=True)        # http://localhost:8888/
```

`minimal=True` starts the monitor, the dashboard and your agents: no
orchestrator, no catalogue, no installer, so no model, no API key and no
provider SDK; a plain `pip install wactorz` is enough. A model is built under
it only when one is named (`llm="ollama"`). Leave it out to
run beside the full system, where chat can ask your agent questions
(`@imu-anomaly {"ax": 9, "ay": 0, "az": 1}`) and the planner can wire new
agents to what it publishes.

Inside a program that already has an event loop, a notebook, a web framework,
a ROS node, await `serve` instead; the host keeps its signals, and cancelling
the task stops the system cleanly:

```python
# Jupyter: `serve` returns when the system stops, so it runs as a task, and the
# notebook's own server is on 8888, the dashboard's default, so pick another port.
system_task = asyncio.create_task(wactorz.serve(agents=[detect], minimal=True, monitor_port=8890))
await asyncio.sleep(4)  # the broker connection, the dashboard and the agent come up
actor = wactorz.system().registry.find_by_name("imu-anomaly")
...
system_task.cancel()  # to stop; the actors are stopped on the way out
```

```python
# FastAPI
from contextlib import asynccontextmanager, suppress

@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(wactorz.serve(agents=[detect], minimal=True))
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task  # the system is stopped, and its state written, before the host exits

app = FastAPI(lifespan=lifespan)
```

`run()` is `asyncio.run(serve(...))` with signal handling on; the two take the
same arguments: `web`, `minimal`, `monitor_port`, `mqtt_broker`, `mqtt_port`,
`llm`, `state_dir`. The dashboard's default port is 8888, which Jupyter also
uses; inside a notebook, or beside any other server on that port, pass
`monitor_port` or set `MONITOR_PORT`.

`serve` behaves as a library call inside someone else's program: it leaves the
host's logging configuration alone (`configure_logging=True` asks for the
command's console and file handlers, which `run()` does; a host that has
configured no logging at all still sees warnings and errors on stderr, as it
would without Wactorz), `state_dir` is set
for the run rather than written to the environment, and a configuration that
cannot be started, an exposed bind address with no API key, a chat interface
whose token is missing, a provider whose SDK is not installed, raises
`wactorz.StartupError` with the reason instead of exiting the process, and
leaves the process as it found it: no thread of ours left watching the loop,
no handler of ours on the root logger. The host's own tasks, started before
`serve` or while it runs, are left alone at shutdown: Wactorz marks the tasks
it creates and stops only those. Cancelling the `serve` task raises
`CancelledError` once the system has stopped, so a timeout or a task group
around it sees the cancellation as one.
`wactorz.system()` is the running `ActorSystem`, with the registry your actors
are in, and `None` outside a run.

On Windows the loop matters: the broker client needs a selector loop, and a
proactor loop, which uvicorn builds there by default, cannot serve it. `serve`
refuses to start on one with a `StartupError` that says what to do: start
uvicorn with `--loop asyncio:SelectorEventLoop`, or set
`asyncio.WindowsSelectorEventLoopPolicy()` before the loop is made. Jupyter's
kernel already uses the selector loop.

## Or register it, and start `wactorz` as usual

For a deployment that runs the `wactorz` command, name the agent instead of
writing a script:

| How | Where | For |
| --- | ----- | --- |
| `WACTORZ_AGENTS=mypkg.agents:detect,mypkg.agents:Sink` | the environment | a configured deployment |
| `[project.entry-points."wactorz.agents"]` in `pyproject.toml` | your package, named in `WACTORZ_EXTENSIONS` | an installed package |
| `[project.entry-points."wactorz.extensions"]` in `pyproject.toml` | your package, named in `WACTORZ_EXTENSIONS` | a server extension (routes, `/api/config` values) loaded like those in `wactorz/ext/`; see the extensions guide |
| `wactorz.run(agents=[...])` or `serve(...)` | a script | development |

A package's entry points load only once its distribution is in
`WACTORZ_EXTENSIONS` (`*` for all); installing it is not enough. The target must be
importable from where `wactorz` starts: a package that is
installed, or a folder on `PYTHONPATH`. One that is not is reported at startup
and left out. A registered agent is supervised, listed by `@catalog list`,
restored after a restart, and may be spawned under another name with a
`type: "module"` spawn config; only registered targets are accepted there,
because a spawn config can be written by the model.

## On a node, and moving between machines

A registered agent can run on a [node](remote-nodes.md) as well as on main,
and move between the two with `/migrate`. Main sends its code with it, so
nothing has to be copied to the node by hand, as long as the agent keeps to
one rule.

**An agent's own code lives in its own folder.** What main sends is the folder
its module is in -- every `.py` file in it and in the folders under it -- or,
for a module inside a package, the package. Everything else the agent imports
must be one of:

- the standard library, or `wactorz`;
- a package pip installs, listed in `requires={"packages": [...]}` on the
  decorator (or `REQUIRES` on a class), which the node installs before it
  builds the agent.

Code of your own from anywhere else -- a `mylab` package in another folder, on
`PYTHONPATH` or installed with `pip install -e` -- would not be on the node, so
the move is refused before anything stops, naming the import: move that code
into the agent's folder, or publish it and list it in `requires`. Only `.py`
files go, up to 1 MiB of them; a model goes as one of the agent's models
(`models=`, above), and a folder that is hidden, a cache or a virtual
environment is skipped. Two agents on one node cannot both have a module of
the same name, so give an agent's module a name of its own (`imu_detector.py`
rather than `agent.py`) when several will share a node.

A node that has the agent installed itself -- the package in its environment
and the target in `WACTORZ_AGENTS` there, or a `wactorz.agents` entry point of a package in the node's `WACTORZ_EXTENSIONS` --
builds it from that instead, and is sent no code; that is how to run code that
cannot follow the rule. A node from before this release takes no code from
main, and is refused the move until it is deployed again.

On the node the agent subscribes, publishes and persists as it does on main,
answers tasks sent to it by name, and keeps its state under the node's state
directory. It has no model there: `me.llm` is `None`, and `me.llm_for(...)`
raises `ProviderUnavailableError`, since a node makes no model calls.

```text
/migrate imu-anomaly rpi-kitchen      # its code, packages and models go with it
/migrate imu-anomaly local            # and back, with its state
```

What it persisted goes with it both ways, blobs included: a model, an array
or bytes an agent persists is kept as a file of its own beside its state and
travels beside the snapshot, so a detector that keeps its model with
`persist()` arrives with it. A pickled model, or a torch module, loads by
running code: main sends such a value to a node but does not take one from
a node, so an agent that must come home keeps a `state_dict()` or plain
bytes instead. On a restart of main, an agent the spawn registry places on a
node is not started on main as well.

## An `Actor` subclass

For an agent with its own lifecycle, subclass `Actor`. The base class
subscribes, keeps rolling windows and publishes for you, on one broker
connection per actor that closes when the actor stops:

```python
from wactorz import Actor, Message, MessageType

class PumpWatch(Actor):
    DESCRIPTION = "Watches the pump's flow."
    SUBSCRIBES = ["sensors/pump/#"]
    PUBLISHES = ["alerts/pump"]

    async def on_start(self) -> None:
        self.subscribe("sensors/pump/#", self.on_reading)        # plain or async callback
        self.flow = self.window("sensors/pump/flow", seconds=60)  # rolling window

    async def on_reading(self, payload: dict) -> None:
        if self.flow.falling(threshold=2.0):
            await self.publish("alerts/pump", {"flow": payload})

    async def handle_message(self, msg: Message) -> None:
        if msg.type != MessageType.TASK:
            return
        result = {"flow_mean": self.flow.mean("value")}
        if isinstance(msg.payload, dict) and "_task_id" in msg.payload:
            result["_task_id"] = msg.payload["_task_id"]
        await self.send(msg.reply_to or msg.sender_id, MessageType.RESULT, result)
```

`DESCRIPTION`, `CAPABILITIES`, `REQUIRES`, `SUBSCRIBES`, `PUBLISHES`,
`INPUT_SCHEMA` and `OUTPUT_SCHEMA` on the class become the catalogue entry and
the wiring a pipeline checks against; `AGENT_NAME` names it (default
`PumpWatch` → `pump-watch`); `AUTOSTART = False` keeps it in the catalogue
until asked for. A subclass whose constructor names `llm_provider` (its own,
or one it hands `**kwargs` on to) is given the system's model; spawn options
reach a constructor that names them or takes `**kwargs`.

A message on a subscribed topic arrives decoded: a dict or list when it was
JSON, `{"raw": text}` for text, `{"raw": bytes}` for anything else, such as a
camera frame. Messages on one topic are handled one at a time, in order,
unless the subscription says otherwise (below).

### The agent's avatar

The dashboard draws a small character for every agent, once Settings →
Avatars turns them on: on its card, in chat, on its Wiring box and on its
notifications. With nothing said, the character
is made up from the agent's name, so it is the same one after every restart.
A function agent holds an *f(x)* card; each differs a little by its name.

A class picks one of the ready-made characters with `AVATAR_KIND`:

```python
class PumpWatch(Actor):
    AVATAR_KIND = "monitor"
```

A decorated function picks one with `avatar`: a kind by name, or a dictionary
of a kind and parts (below). A mistake in it fails when the decorator runs,
with an `AvatarError` saying what is wrong:

```python
@wactorz.agent(subscribes="pumps/+/pressure", avatar="monitor")
def pump_watch(reading: dict) -> dict: ...

@wactorz.agent(avatar={"kind": "monitor", "accent": "#2bb3a3", "prop": "gear"})
def boiler_watch(reading: dict) -> dict: ...
```

The kinds are `main`, `planner`, `llm`, `monitor`, `home-assistant`,
`ha-actuator`, `ha-map`, `ha-state-bridge`, `installer`, `train`, `recorder`,
`rule`, `scheduled`, `function`, `dynamic` (an agent generated from code, holding a
screen of `</>`), `catalog`, and the catalogue's recipes by
name (`weather-agent`, `flic`, `gmail-agent`, `google-calendar-agent`,
`doc-to-pptx-agent`, `anomaly-detector`, `smart-energy`, `manual-agent`,
`reachy-mini`, `timeseries-collector`).

A spawn config may carry an `avatar` of its own, a kind or parts over one,
and it comes before what the class or the decorator gave:

```json
{"name": "pump-watch", "type": "dynamic", "code": "...",
 "avatar": {"kind": "monitor", "accent": "#2bb3a3", "top": "hardhat", "prop": "gear"}}
```

| Part | Values |
|---|---|
| `accent` | a colour, `#rrggbb` |
| `outfit` | `vest`, `suit`, `stripes` |
| `neck` | `gem`, `tie`, `bowtie`, `none` |
| `specs` | `round`, `square`, `shades`, `monocle`, `none` |
| `face` | `smile`, `blush`, `beard`, `mustache`, `open` |
| `top` | `""`, `gradcap`, `hardhat`, `tophat`, `captain`, `beanie`, `headset`, `refcap` |
| `ant` | `0`, `1`, `2`, `"left"`, `"right"` (antennae; a hat hides them) |
| `prop` | `""`, `whistle`, `envelope`, `calendar`, `clock`, `magnifier`, `gear`, `books`, `book`, `slides`, `button`, `mic`, `spike`, `pin`, `switch`, `sync`, `function`, `code`, `wave`, `sun`, `clipboard`, `thought`, `database`, `bolt`, `house`, `chart` |

An avatar is decoration: a kind or a part the dashboard does not know is
passed over, and one in a spawn config that is not a small dictionary of words
is left out with a warning in the log; neither stops the agent. The eyes show how the agent is
doing, which is the dashboard's to decide, not the agent's.

## More than one at a time

By default an agent handles one message of a topic at a time, in order, and
one task at a time, so a function that keeps state between calls is never run
against itself. That is right for a sensor stream and wrong for a function
that waits rather than computes: a model call, a training job, a graph with
three model calls in it, where a twenty-second step queues every message
behind it.

```python
@wactorz.agent(subscribes="tickets/new", publishes="tickets/triaged", concurrency=4)
async def triage(ticket: dict, me: wactorz.FunctionAgent) -> dict:
    return await GRAPH.ainvoke({"ticket": ticket})

class Trainer(Actor):
    async def on_start(self) -> None:
        self.subscribe("mlops/candidates", self.train, concurrency=2)
```

`concurrency=N` runs up to N messages of the topic, and N tasks, at once, on a
node as on main.
Order within the topic is then not kept, and the function runs against
itself, so what it shares between calls must cope with that; a model loaded
once and read by every call is fine, a counter updated with `persist` is a
race. A plain `def` under concurrency runs on that many worker threads.

A task keeps its place until it is answered. An agent whose task leads back to
itself, by asking itself or another agent that asks it, needs a `concurrency`
above one, or it waits for itself until the ask times out.

### Messages that must not be lost

What waits for its turn when an agent stops, or its process dies, is lost: the
broker was told of its arrival and has nothing left to send. A stop says in the
log how many messages that was. For a sensor the next reading is along in a
moment. For an order or a ticket, ask for `redeliver=True`:

```python
@wactorz.agent(subscribes="orders/new", redeliver=True)
async def take_order(order: dict, me: wactorz.FunctionAgent) -> None:
    if me.recall(f"order-{order['id']}"):
        return
    await book(order)
    me.persist(f"order-{order['id']}", True)

class Orders(Actor):
    async def on_start(self) -> None:
        self.subscribe("orders/new", self.take, redeliver=True)
```

The broker then keeps each message until the function has returned, and sends it
again if the agent stopped or died first.

- **A message can come twice.** One that was half handled is handled again from
  the start, so the function has to cope with that: look up what it has already
  done, as above, or do only what can be done twice. A plain `def` runs on a
  thread, which a stop cannot end, so it may still be at work on a message when
  that message comes again. Forget what you look up once it is old, or the
  agent's state only grows.
- **A message that fails is tried three times in all**, after two seconds and
  then fifteen. Then it is logged and given up, so that it does not hold up the
  rest. For a service that may be away for longer, wait for it in the function.
  One that fails for good can make way for the next five times in a row; then the
  agent is restarted, and what is left waits for it.
- **A message that takes the whole process down is given up too**, after it was
  in hand for several such ends. Messages that were only in hand beside it are
  kept apart from it, but the end of a process says nothing of its cause: a
  message that takes hours, on a machine that loses power each time, goes the
  same way.
- **Publish it at QoS 1** (`publish(topic, payload, qos=1)`). One sent at QoS 0
  can be lost before it reaches the agent, and is not kept.
- **The broker keeps messages for up to an hour** while the agent is away, and no
  more of them than its own limit (`max_queued_messages` in Mosquitto). A broker
  that is restarted has them only if it writes them to disk (`persistence`).
  They wait for the agent where it ran: one moved to another machine does not
  get them, and nor does one whose topic filter was changed.
- **Each such subscription is a connection to the broker** of its own, so that a
  slow topic does not hold up the others. Use it for the topics that need it.
- **The agent needs a name of its own**, which a decorated function has. Without
  one the broker would not know it again, and `subscribe` raises
  `RedeliveryError`.

Such a topic is never thinned out. An ordinary one drops its oldest messages when
the function falls far behind, and this one works through them all. `concurrency`
means the same on both. Tasks are not covered: whoever sent one is waiting for
the answer, and asks again.

## Models

A model kept with `wactorz-artifacts` (see the deployment guide) is named by the
agent that loads it, under a key of its own:

```python
@wactorz.agent(subscribes="sensors/imu/#", models={"model": "imu-detector:3"})
async def detect(reading: dict, me: wactorz.FunctionAgent) -> dict | None:
    model = await me.load_model("model")  # {"mean": array, "inverse_covariance": array}
    ...

class Watcher(wactorz.Actor):
    MODELS = {"detector": "yolo-onnx"}  # the newest, pinned when it starts

    async def on_start(self) -> None:
        self.session = onnxruntime.InferenceSession(self.artifact_path("detector"))
```

Each is found before `on_start`, and an agent whose model is not stored does
not start. `artifact_path(key)` is where the file is on this machine (for a
directory artifact, the directory it unpacks to), for whatever library reads
it. `await load_model(key)` reads the formats that need only a well-known
library, once, off the event loop, the way that runs no code from the file:

| Format | `load_model` gives |
| ------ | ------------------ |
| `npz` | a dict of numpy arrays (`allow_pickle=False`) |
| `npy` | the numpy array (`allow_pickle=False`) |
| `safetensors` | a dict of numpy arrays, through `safetensors.numpy` |
| `state_dict` | what the checkpoint holds, through `torch.load(weights_only=True)` on the CPU: tensors, numbers and containers, and numeric numpy arrays beside them |
| `onnx` | an `onnxruntime.InferenceSession` |
| `raw` | the bytes |

A pickle, a joblib file and a whole torch module run code when they load, so
`load_model` refuses them unless given `allow_code=True`. GGUF, TFLite, skops
and directories are opened through `artifact_path` by the library that reads
them. `me.artifacts` lists each model with its name, version, format and path,
and its `metadata`: what was said of the version when it was added
(`--meta k_sigma=5`), so a threshold or a calibration constant can live with
the version it belongs to. A version's metadata does not change once stored;
a different threshold is a new version, which a trial can then compare. On a
shadow pass, `me.artifacts` is the version on trial's, metadata included, and
what the function would send or write for good is not done a second time:
`me.notify_user`, `me.send`, `me.label` and `me.persist` do nothing there, and
`me.ask_operator` raises, since a version on trial has no answer to wait for.

## Training a version

A version can be trained inside the loop rather than by a script you run: the
`trainer` library agent, or `wactorz-train` from a terminal, runs a *recipe*
you write on a window of recorded readings (`docs/design/train-step.md`). A
recipe is a module, named by its importable name or its `.py` file (which may
import the modules beside it), with two functions and an optional third:

```python
# examples/imu_anomaly/recipe.py
import numpy as np


def train(frame, settings):
    """Fit on an Arrow table from the loader; settings is what the run was given."""
    rows = np.column_stack([frame.column(axis).to_pylist() for axis in ("ax", "ay", "az")])
    return fit(rows)                       # a mapping of numpy arrays


def score(model, frame):
    """Figures on rows the model was not fitted on: a mapping of numbers, each named."""
    ...
    return {"caught": caught, "false_alarms": false_alarms}


def save(model, directory):               # optional: without it, arrays go as model.npz
    path = directory / "model.npz"
    np.savez(path, **model)
    return path
```

The frame carries a `label` column, the effective label at each row's event
time, when the version compared against says what it is judged on, or when
the run asks for it. Spawn the agent with the recipe, the model's name, the
source and what a move depends on:

```text
@catalog spawn trainer {"recipe": "examples/imu_anomaly/recipe.py", "model": "imu-detector",
                        "source": "sensors/imu", "metric": "caught", "margin": 0.02}
```

A task to it runs one training: `{"since": ..., "until": ..., "split": {"kind":
"time_split", "at": ...}, "settings": {...}, "reason": "regime change at 14:02"}`,
from chat, from a rule's `task` action or from another agent. What the task does
not say takes the agent's options; the default window is the last week the
source has seen, ending at its newest recorded reading held back by `lateness_s`
(a minute), with its last fifth held out, and a split is `holdout`, `time_split`, `rolling_origin` or
`leave_k_out`, as the loader makes them. The fit runs in a child process with
the agent's `timeout_s` and `memory_mb`. The version is stored with the recipe's
hash, the seed, the settings, the window, the split's manifest and the figures,
and the pointer the agent is for (`pointer`, `shadow` unless said) moves only
when the new version beats the one served by the margin on the same held-out
rows, with the figures in the move's reason. `{"action": "status"}` says what is
running or what the last run came to. From a terminal:

```bash
wactorz-train check examples/imu_anomaly/recipe.py
wactorz-train run examples/imu_anomaly/recipe.py --model imu-detector --source sensors/imu \
    --metric caught --margin 0.02 --split time:1760050920 --reason "regime change at 14:02"
```

Each run is an `action` in the provenance graph and each version a `model`
node, with `produced`, `trained` and `led_to` edges, so `GET /api/labels` and
the model's history say what a version learned from and why it was tried. A
task that names an `observation`, the id of a drift alarm, has its run joined
`led_to` from it.

## Watching for drift

The `drift` library agent watches one model's recorded readings and says when
they no longer look like what the served version learned from
(`docs/design/drift.md`). Spawn it with the model, and the recorded source of
its inputs when the version does not say what it read:

```text
@catalog spawn drift {"model": "imu-detector", "source": "sensors/imu", "scores": "anomalies/imu"}
```

Every `check_s` seconds (`WACTORZ_DRIFT_CHECK_S`, ten minutes unless set) it
reads two windows through the loader, in event time: the current one, the last
`window_s` (a day) ending at the source's own now, its newest recorded reading
held back by `lateness_s` (a minute), so a replayed day is checked at the
replay's own moments; and the reference, the window the served version was
trained on when the `trainer` made it, else `reference` as spawned, else the
window of the same length before the current one. Over them it runs, on every numeric
column (or `columns`), PSI, which alarms at `0.2`, and the two-sample KS test,
which alarms at `D >= 0.1` with `p < 0.05`; and, when `scores` names a recorded
source of the model's scores (its `score_column`, `score` unless said), the same
on the scores and ADWIN over the current window, which says the moment the
scores changed. Each test runs only when both windows hold `min_rows` (100).
The thresholds are spawn options with these names. A `reference` given without
a `source` is a window of the source the check reads; a window that holds no
rows is said once on the feed and in the reply's `notes`.

A test over its threshold on a column raises an episode, once: an `observation`
node about the model, a line on the feed, a message on `models/<name>/drift`
with the observation's id, and the gauges `wactorz_model_drift{model,test,column}`
and `wactorz_model_drift_alarm`. The episode stays raised, the gauges following,
until a check finds the statistic back under its threshold; a promotion moves
the reference to the new version and starts afresh; after a restart the episodes
of the version served are read back from the graph. An episode is of a test on
a column of a source, so an input named `score` and the model's scores are two.
`GET /api/models/{name}/drift` lists the alarms, and `{"action": "check"}` as a
task runs a check now, after the scheduled one if that is running.

What follows from an alarm is a rule's, so the loop closes without a person: a
rule on the topic sends the trainer a task with the window and split it names
and the alarm's observation, and the policy decides the promotion.

```json
{"type": "rule", "name": "imu-retrain",
 "triggers": ["models/imu-detector/drift"],
 "conditions": [{"field": "test", "op": "in", "value": ["psi", "adwin"]}],
 "actions": [{"type": "task", "agent": "trainer",
              "payload": {"split": {"kind": "time_split", "at": "{at}"},
                          "observation": "{observation}",
                          "reason": "drift: {test} on {column} ({statistic})"}}],
 "cooldown_seconds": 86400}
```

A rule's placeholder that is a value on its own, `"at": "{at}"`, is the
trigger's value as it is, a number staying a number, and placeholders are filled
inside nested objects, so the split above reaches the trainer as it reads it.
The cooldown makes however many columns alarm at once one retrain; it counts
the alarms' own time, so a replayed day is a day.

## Your own files

`me.state_dir` (or `self.state_dir` in a subclass) is the agent's own
directory under the state directory: for model weights, a checkpoint store, a
local experiment log, anything too large or too un-JSON for `persist()`. It
exists from construction, survives restarts, and is removed with the agent on
a delete. What moves with a migration to another node is the persisted
state, not these files; an agent that needs a file on another machine ships
it, and a model it loads belongs among its models (above).

A value the agent learns -- bytes, a numpy array, a torch tensor or
`state_dict()`, a scikit-learn-family model -- is better persisted than written
here: `persist()` keeps each as a file of its own beside the state, written when
its key is persisted rather than with every counter, and a migration carries it.

```python
checkpointer = SqliteSaver.from_conn_string(str(me.state_dir / "graph.sqlite"))
```

## Spend made elsewhere

A call through `me.llm` is counted as it returns: tokens and cost on the
agent's card, and against the cost limit, with nothing to write in the
function. A model other than the system's is counted the same way when it
comes from `me.llm_for(provider, model)`, which answers just as `me.llm` does:

```python
@wactorz.agent(subscribes="sensors/+/reading")
async def classify(reading: dict, me: wactorz.FunctionAgent) -> dict:
    small = me.llm_for("anthropic", "claude-haiku-5-5")  # the system stays on its own model
    label, _usage = await small.complete([{"role": "user", "content": str(reading)}])
    return {"label": label}
```

Its key and endpoint are the ones the system reads for that provider
(`ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and `OPENAI_URL`, `GEMINI_API_KEY`,
`NIM_API_KEY`, `OLLAMA_URL`); the call names neither. `LLM_API_KEY` belongs to
the system's own provider and is used only when that is the one asked for.
Each provider and model is built once per agent, on the first call. One that
cannot be built here, for want of a key or of its extra, raises
`ProviderUnavailableError` with the reason, rather than answering on the
system's model at another price.

A model called another way, through LangChain, AG2 or an SDK
directly, is invisible until the agent says what it spent:

```python
me.record_llm_cost(0.0012, input_tokens=300, output_tokens=40, model="gpt-4o-mini")
```

That joins the agent's card and the process-wide total the cost limit is
checked against. Two helpers do it for the common cases:

- `wactorz.core.integrations.langchain.CostCallback(me)` is a LangChain
  callback handler: pass it in a chain's or a graph's `config`, and every
  model call is reported with its tokens and its cost, priced as Wactorz
  prices its own calls, a long-prompt tier included.
- `wactorz.core.integrations.ag2.record_reply(me, reply)` reads AG2's usage
  report for a reply, tokens by model, prices them and reports them. The
  report sums a whole run, so each model is priced at its base rate: no one
  request's prompt is known to decide a tier. `model_config(me)` in the same
  module gives AG2's agents the model the system runs on. AG2 1.x, `import
  ag2`, plus AG2's extra for the provider (`pip install 'ag2[anthropic]'`,
  `'ag2[openai]'`), which carries that provider's SDK at the version AG2 asks
  for.

Wactorz's prices come from the LiteLLM catalogue, else a table of its own. For
prices of yours, negotiated or self-hosted, both take `prices=`, dollars per
million input and output tokens by model name (`{"gpt-5.4-mini": (0.75,
4.50)}`), which wins for the models it names. A table is keyed by model family
and matches the resolved name a provider reports as a prefix. A model priced
nowhere is counted at no cost, its tokens still shown.

## LangGraph, LangChain and AG2

Wactorz does not compete with them. LangGraph and AG2 decide how an agent
thinks: the graph, the prompts, the conversation. Wactorz keeps that running,
wired to topics and events, restarted when it crashes, saved across restarts
and visible on a dashboard, which is what a graph you call and a chat you
start do not have on their own. An `async` function that invokes the graph
is the whole integration:

```python
@wactorz.agent(subscribes="tickets/new", publishes="tickets/triaged",
               requires={"packages": ["langgraph"]}, concurrency=4)
async def triage(ticket: dict, me: wactorz.FunctionAgent) -> dict:
    result = await GRAPH.ainvoke({"ticket": ticket}, config={"callbacks": [CostCallback(me)]})
    return result["decision"]
```

The graph's nodes can call the system's model through `me.llm`, so its spend
is counted and capped like every other call, or a LangChain model with the
callback above. `examples/langgraph_triage/` and `examples/ag2_review/` are
the two, runnable; `pip install 'wactorz[langgraph]'` and
`'wactorz[ag2]'` bring the libraries. Ray is the same shape: an always-on
agent at the edge awaits a Ray task's handle and publishes the result. Keep
Ray's actors and Wactorz's in separate roles, compute you call and the
control layer that calls it, rather than merging the two actor models.

## A pipeline

Steps that work together are declared together. Each step is still an agent
with its own card; the pipeline groups them, adds a schedule and rules, and is
recorded beside the planner's pipelines so `/rules` lists it:

```python
import wactorz
from wactorz import RuleAction, RuleCondition, RuleConfig

@wactorz.agent(subscribes="anomalies/imu")
async def notify(anomaly: dict, me: wactorz.FunctionAgent) -> None:
    await me.notify_user(f"IMU anomaly, score {anomaly['score']}")

@wactorz.agent(subscribes="pipelines/imu-watch/tick", publishes="reports/imu")
def report(tick: dict, me: wactorz.FunctionAgent) -> dict:
    return {"total": int(me.recall("anomalies_total", 0))}

alert = RuleConfig(
    triggers=("anomalies/imu",),
    conditions=(RuleCondition("score", "gt", 20),),
    actions=(RuleAction("publish", topic="alerts/imu", payload={"level": "high"}),),
    cooldown_seconds=30,
)

watch = wactorz.pipeline(
    "imu-watch",
    steps=[detect, notify, report],
    schedule={"type": "interval", "seconds": 300},
    rules=[alert],
)
```

The schedule becomes a scheduled agent ticking `pipelines/imu-watch/tick`,
which `report` listens to. The rule becomes a rule agent: when a message on
`anomalies/imu` has `score` above 20, it publishes to `alerts/imu`, at most
every thirty seconds. Rules are the typed dataclasses above or the equivalent
dicts, which are the spelling chat and JSON use:

```python
rules=[{"triggers": ["anomalies/imu"],
        "conditions": [{"field": "score", "op": "gt", "value": 20}],
        "actions": [{"type": "publish", "topic": "alerts/imu", "payload": {"level": "high"}}],
        "cooldown_seconds": 30}]
```

Actions are `publish`, `task` (sent to an agent by name), `webhook`,
`ask_operator` (a question to the person, with options, whose pick is published
when it comes; see *Asking and waiting* in the interfaces guide) and `label`
(a record that a source was doing something from the trigger's time on).
Conditions take `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `contains`,
`exists`, `absent`, with dotted fields such as `reading.ax`; an action's
payload may name trigger fields in braces and carries the trigger under
`trigger`.

Wiring is checked when the pipeline is declared: a step or rule listening on a
topic nothing in the pipeline publishes, and not named in `inputs`, raises
`ValueError` before anything starts. The first step may listen to the outside
world without saying so. A pipeline declared at module level is found through
`WACTORZ_PIPELINES=mypkg.flows:watch`, a `wactorz.pipelines` entry point (of a package named in `WACTORZ_EXTENSIONS`), or
`wactorz.run(pipelines_=[watch])`.

## On a schedule of your own

A pipeline's `schedule` is a scheduled agent ticking a topic. An agent that
acts on a schedule itself, a run per tick, waits for the ticks with
`wactorz.schedules` instead, in a task it owns:

```python
from datetime import datetime

from wactorz.schedules import ticks

class NightlyReport(wactorz.Actor):
    async def on_start(self) -> None:
        self.run_detached(self._nightly(), name="nightly")

    async def _nightly(self) -> None:
        schedule = {"type": "daily", "at": "02:00", "tz": "Europe/Athens"}
        async for moment in ticks(schedule, last=self._last()):
            await self.publish("reports/nightly", {"at": moment.isoformat()})
            self.persist("last_run", moment.isoformat())

    def _last(self) -> datetime | None:
        saved = self.recall("last_run")
        return datetime.fromisoformat(saved) if saved else None
```

The spec is the one a pipeline takes. `ticks` checks it first and raises
`ScheduleError` for one that cannot run, then sleeps to each fire and yields
its moment, in the schedule's zone. `last`, the previous fire saved before a
restart, is what an interval counts from; a recurring schedule never makes up
a fire missed while it was down, and a `once` ends after its one tick.
`run_detached` makes the task the actor's, so stopping the actor stops it.

Two calls go with it, for a schedule checked or shown before it runs:

- `check_schedule(spec, *, timezone=None)` raises `ScheduleError` saying what
  cannot run, a cron expression included.
- `next_fire(spec, now, last=None, *, timezone=None)` gives the next fire after
  `now`, or `None` for a `once` that is done.

A zone is the spec's `tz`, else `timezone`, else the system's. A name that is
not a zone is not refused: a warning names the zone used in its place, and the
schedule runs at that zone's hours. Check the name yourself first if a mistyped
one should be an error.

## From chat

A registered agent is a building block for main and the planner, with nothing
more to declare than the decorator already says.

**Ask it directly.** In the dashboard chat, the REST interface or the CLI,
address it by name with a JSON object matching its input schema, and the
function's return value is the reply:

```text
@imu-anomaly {"ax": 9, "ay": 0, "az": 1}
→ {"score": 12.4, "reading": {"ax": 9, "ay": 0, "az": 1}}
```

Plain text after the name travels as `{"text": "..."}`, for an agent that
reads natural language.

**Let main start it.** Main's system prompt lists the registered agents that
are not running, each with the one spawn config that starts it (`"type":
"module"` and its registered target), so "start the IMU detector" is a spawn
of yours rather than freshly written code. Registered targets only: a spawn
config can be model-written, and `type: "module"` refuses anything not in the
registry.

**Let the planner use it.** When the planner designs a pipeline, its prompt
carries a *registered agents* section: name, description, the topics each
listens to and writes to, its schemas, whether it is running, and the same
spawn config. The rules say to prefer one of yours over a dynamic agent that
does the same, to subscribe to what it publishes when it runs, and to spawn it
by that exact target when it does not. So "alert me when the IMU detector
scores above 20" proposes your detector as the first step, and a notifier
listening on `anomalies/imu` after it.

To see all of this with a real agent, run the IMU example with
`python run.py --with-main` and follow *Ask it from chat* in
`examples/imu_anomaly/README.md`.

## Asking an agent

An agent that needs another agent's answer, and a program that needs one from
the running system, use the same call:

```python
# inside an agent: the actor is the second parameter
@wactorz.agent(name="relay")
async def relay(payload: dict, me: wactorz.FunctionAgent) -> dict:
    score = await me.ask("imu-anomaly", {"ax": 9, "ay": 0, "az": 1})
    return {"score": score["score"]}

# beside the system: a notebook cell, a web handler, a test
score = await wactorz.ask("imu-anomaly", {"ax": 9, "ay": 0, "az": 1}, timeout=30)
```

The request goes to the agent as a task, the way chat or a pipeline step would
send it, and the reply is what the agent answered: a function's return value,
with a plain value wrapped as `{"result": ...}`. Three things go wrong loudly
rather than quietly. No agent of that name is running: `LookupError`. The
agent answered with an error, which is what a function that raised reports:
`RuntimeError` carrying the message, a `wactorz.errors.ReplyError` whose
`reply` holds the agent's whole answer. No reply within `timeout` seconds, 60
by default: `asyncio.TimeoutError`. In every case nothing is left waiting.

`wactorz.ask` needs a running system, from `run()` or `serve()`; it raises
`NoSystemError`, a `RuntimeError`, otherwise. Its reply address is a slot of the registry rather
than an actor, so nothing is registered, listed or supervised on the caller's
behalf.

## Your own orchestrator

What answers a chat message, in the dashboard, the REST interface, the
terminal, Discord, Telegram or WhatsApp, is an *orchestrator*. Main, the
model-driven one, is the default. Without a model, in the minimal profile, a
model-free one answers. And a deployment can supply its own: a LangGraph graph,
a rule engine, anything that implements three methods.

```python
from collections.abc import AsyncIterator

import wactorz


class Rules:
    async def handle_turn(self, text: str, *, channel: str, user: str | None = None) -> str:
        if text.startswith("score "):
            ax, ay, az = (float(v) for v in text[6:].split())
            verdict = await wactorz.ask("imu-anomaly", {"ax": ax, "ay": ay, "az": az})
            return f"score {verdict['score']}"
        return "Say: score <ax> <ay> <az>"

    async def handle_turn_stream(
        self, text: str, *, channel: str, user: str | None = None, attachments=None
    ) -> AsyncIterator[str]:
        yield await self.handle_turn(text, channel=channel, user=user)

    def commands(self) -> frozenset[str]:
        return frozenset()


wactorz.run(agents=[detect], minimal=True, orchestrator=Rules())
```

No base class: `wactorz.Orchestrator` is a protocol, and a class with these
three methods satisfies it. `handle_turn` answers a message in full;
`handle_turn_stream` answers it in pieces, for the surfaces that show words as
they arrive, and yields the whole answer once when there is nothing to stream;
`commands` names the slash commands the orchestrator answers, by first word
(`/help`), so a surface can say "unknown command" for the rest instead of
handing it over.

An orchestrator may also have a `command_forms()` method, returning a list of
`wactorz.orchestration.Form(usage, summary)`: each way to type one of its
commands, as `Form("/report <day>", "the readings for one day")`. The
dashboard's chat box offers them as a person types `/`. Without it the
dashboard offers each command by its name alone.

**The channel.** Every call says where the message came from: `"dashboard"`,
`"cli"` and `"rest"` are the operator's own surfaces; `"social"` is Discord,
Telegram or WhatsApp, a public endpoint that anyone who finds it can talk to,
and `user` is the sender's id there. Main answers a social message through its
restricted path (conversation and device control, no spawning, deleting or
code) and treats any channel it does not know as social, which is the safe
default; an orchestrator of your own should draw the same line.

**What stays with the agents and with main.** Naming an agent, `@imu-anomaly
{"ax": 9, "ay": 0, "az": 1}`, reaches that agent directly, whichever
orchestrator is installed, and a task sent to one on a node travels as before.
`/deploy`, `/migrate` and `/nodes` are main's, since the nodes are reached
through it; in a profile without main they say so.

**Choosing one.** From a script, `run(orchestrator=...)` or
`serve(orchestrator=...)`: an orchestrator object, or a class or factory that
is called with the actor registry, since most orchestrators need it to reach
the agents. From a deployment, `WACTORZ_ORCHESTRATOR=package.module:attr`,
loaded the way a `WACTORZ_AGENTS` entry is; the target may be any of the
three. Either wins over main and over the model-free one. A target that cannot
be imported, or is not an orchestrator, refuses to start with the target in the
message, since answering with main instead would be a silent substitution.

**Without a model.** In the minimal profile `wactorz.DirectOrchestrator`
answers: `@name {json}` sends the JSON to that agent as its task and shows the
reply, `@name words` sends `{"text": "words"}`, bare text is answered with the
running agents and how to address one, and `/agents`, `/topics`, `/nodes` and
`/help` are answered from the registry. The IMU example's README walks through
it. `wactorz.MainOrchestrator` is main behind the same seam, for a program that
wants to wrap or delegate to it.

## Profiles

Without Home Assistant configured (`HA_URL` and `HA_TOKEN`) its agents do not
start, and main and the planner are not told about it either: their prompts
are assembled from a core plus what each configured integration adds, so an
assistant for your agents never offers to dim the lights (see
[Prompt fragments](architecture.md#prompt-fragments)).
`WACTORZ_HA_AGENTS=on|off` decides outright. `wactorz --minimal`,
`WACTORZ_MINIMAL=1` or `minimal=True` starts the monitor, the dashboard and
your agents only. The minimal profile runs no planner, no generated code and
no runtime package install, which is the reproducible mode a pinned
environment wants. Its dashboard chat still reaches your agents, through the
model-free orchestrator described above.

## Examples

`examples/` in the repository holds complete programs, each with a README:

- `imu_anomaly/`: a trained model watching IMU readings, as a script, a
  pipeline, a notebook and inside a FastAPI app.
- `air_quality/`: a model of each room's usual air per hour, an agent that
  asks a person about the rest and keeps the answers as labels, and a
  dashboard tab, as one installable package.
- `household_energy/`: one power meter, a classifier naming the appliance
  behind each run, a person asked whether it was right, and a dashboard tab
  with its own icon, as one installable package.
- `llm_notes/`: an agent that calls the system's language model through
  `me.llm`, with the cost kept across restarts.
- `yolo_watch/`: a YOLO model as an agent, as a function answering snapshots
  on MQTT and as an `Actor` reading a camera itself.
- `langgraph_triage/`: a LangGraph graph as an agent, several tickets in
  flight at once, with the model's spend on the dashboard.
- `ag2_review/`: an AG2 1.x writer–critic conversation as an agent, on the
  system's model.

## Testing

A decorated function is tested as a function. The actor around it is built
without a broker and exercised directly:

```python
import wactorz

def test_a_jolt_is_flagged(tmp_path):
    actor = wactorz.spec_of(detect).build(persistence_dir=str(tmp_path))
    assert detect({"ax": 9.0, "ay": -7.5, "az": 1.0}, actor)["score"] > 4
    assert detect({"ax": 0.1, "ay": 0.0, "az": 1.0}, actor) is None
```

`actor.call(payload)` runs it the way a message would, on a thread for a plain
function; `actor.handle_message(...)` answers a task. Nothing connects until
`on_start`. `spec_of` is the `AgentSpec` the decorator recorded: `name`,
`subscribes`, `publishes`, `options`, and `build()` for the actor.

## What to catch

Every exception below can be imported from `wactorz.errors`, whichever module
raises it. Each one is also a kind of the built-in exception beside it, so
`except LookupError` catches a missing agent as surely as `except
NotFoundError` does. The message always says what went wrong.

```python
from wactorz.errors import NoAnswerError, NotFoundError, ReplyError

try:
    score = await wactorz.ask("imu-anomaly", reading, timeout=5)
except NotFoundError:
    score = None                       # not running here
except ReplyError as exc:
    log.warning("imu-anomaly: %s", exc.reply.get("error"))
except NoAnswerError:
    ...                                # it may still be working
```

| Raised by | Exception | A kind of | When |
| --------- | --------- | --------- | ---- |
| `wactorz.run`, `wactorz.serve` | `StartupError` | `RuntimeError` | the configuration cannot start; what had started is undone |
| `wactorz.run`, `wactorz.serve`, `wactorz.pipeline` | `NotAnAgentError` | `TypeError` | `agents=`, or a pipeline's `steps`, holds something that is neither a decorated function nor an `Actor` subclass |
| `wactorz.run`, `wactorz.serve` | `NotAPipelineError` | `TypeError` | `pipelines_=` holds something that is not a `Pipeline` |
| `wactorz.ask` | `NoSystemError` | `RuntimeError` | no system is running |
| `wactorz.ask`, `Actor.ask` | `NotFoundError` | `LookupError` | no agent of that name is running |
| `wactorz.ask`, `Actor.ask` | `NoAnswerError` | `asyncio.TimeoutError` | no reply within `timeout` seconds |
| `wactorz.ask`, `Actor.ask` | `ReplyError` | `RuntimeError` | the agent answered with an error; `reply` is its whole answer |
| `wactorz.ask`, `Actor.ask` | `AskError` | `RuntimeError` | the request could not be sent: the agent's mailbox is full, or the asking actor is in no system |
| `wactorz.agent`, `Actor.subscribe` | `ConcurrencyError` | `ValueError` | `concurrency` below one |
| `wactorz.agent`, `Actor.subscribe` | `RedeliveryError` | `ValueError` | `redeliver=True` for an actor with no name of its own, or a function that subscribes to nothing |
| `wactorz.agent` | `AvatarError` | `ValueError` | an `avatar` that is not a kind's name or a small dictionary of parts |
| `Actor.subscribe` | `NotCallableError` | `TypeError` | a callback that cannot be called with a payload |
| `wactorz.pipeline` | `PipelineError` | `ValueError` | no name, neither steps nor rules, or steps that do not connect, each problem named |
| `wactorz.pipeline` with rules as dicts, `RuleConfig.from_dict` and its parts' | `RuleError` | `ValueError` | a rule that cannot run as written |
| `wactorz.schedules.check_schedule`, `wactorz.schedules.next_fire`, `wactorz.schedules.ticks` | `ScheduleError` | `ValueError` | a schedule that cannot run: not a dict, an unknown type, a field missing or malformed, a cron expression without the `cron` extra; for `next_fire` and `ticks`, a time with no zone. An unknown `tz` is not refused: it is logged, naming the zone used instead |
| `notify_user`, `ask_operator` | `OptionsError` | `ValueError` | options a chat channel cannot show, a question with none and no `free_text=True`, one asked for words that offers options too, or one asked for words on a node that does not enforce main's signature |
| `notify_user`, `ask_operator` | `UnknownChannelError` | `ValueError` | a channel no interface is called |
| `wait_for_answer` | `NotFoundError` | `LookupError` | a question this agent did not ask |
| `ask_operator`, `wait_for_answer` | `QuestionClosedError` | `LookupError` | the question was closed by the agent that asked it (`close_question`), with `.reason`; not a `TimeoutError`, so code catching a person who never answered does not take a close for one |
| `ask_operator`, `wait_for_answer` | `NoAnswerError` | `asyncio.TimeoutError` | no answer within `timeout`; `ask_operator` waits once more on the dashboard first, for a question asked on a chat channel, and the question stays open |
| `ask_operator` | `LabelError` | `ValueError` | a `label=` that cannot be used, or one on a question asked for words, before anything is sent |
| `ask_operator` | `QuestionIdError` | `ValueError` | an `id=` that is not printable text of up to 128 characters, or that names a question this agent already asked about something else, before anything is sent |
| `label` | `LabelError` | `ValueError` | a label that cannot be taken as written, or from an agent that cannot reach main's database |
| `FunctionAgent.llm_for` | `ProviderUnavailableError` | `ValueError` | a provider that cannot be built here: unknown, no model named, no key, its extra not installed, or on a node |
| `artifact_path`, `load_model` | `UnnamedModelError` | `KeyError` | a key the agent's `models` does not declare |
| `load_model` | `ModelError` | `ArtifactError` | a format that runs code, without `allow_code=True`; one with no loader; a library the format needs that is not installed |
| `recall_bytes` | `NotBytesError` | `TypeError` | a key holding something `persist_bytes` did not write |
| `wactorz.core.integrations.ag2.model_config` | `AG2Error` | `RuntimeError` | AG2 is not installed, or its client cannot be built for the system's model |

What goes wrong inside an agent stays with that agent. A function that raises
answers an ask with an error, which reaches the asker as a `ReplyError`. One
that raises on a message is logged and goes on to the next, until it has failed
several times in a row; then it is marked failed, and its supervisor restarts
it. A
catalogue agent spawned from chat, such as the trainer or drift, reports what
it refuses in its reply in the same way.

## Where things go

- **Streams stay where they are produced.** An agent that watches a camera or
  a microphone reads it on the machine the device is attached to, with
  OpenCV, GStreamer, WebRTC or `sounddevice`, and publishes decisions. MQTT
  carries events; a `{"raw": bytes}` payload is for a snapshot or a clip, not
  a feed.
- **Models live in files.** Load `.pt`, `.onnx`, `.pkl` or anything else
  yourself, once, and keep the object on the actor. `persist()` is for what
  the agent learns or counts, in JSON-sized pieces.
- **State** lives under `WACTORZ_STATE_DIR` (default `./state`), one folder
  per agent, with the SQLite database beside them.

## Stable API

What this guide uses is the surface you can rely on:

| Name | Role |
| ---- | ---- |
| `wactorz.agent` | declare a function as an agent |
| `wactorz.pipeline` | declare steps, a schedule and rules together |
| `wactorz.schedules`: `ticks`, `next_fire`, `check_schedule`, `ScheduleError` | an agent's own schedule: wait for each fire, work out the next, check a spec |
| `wactorz.run`, `wactorz.serve` | start the system from a script, or on a running loop |
| `wactorz.system` | the running `ActorSystem` (`registry`, `supervisor`), `None` outside a run |
| `wactorz.ask`, `Actor.ask` | send an agent a task and wait for its reply, from host code or from another agent |
| `wactorz.Orchestrator` | what answers chat: `handle_turn`, `handle_turn_stream`, `commands`, with the channel named on every call |
| `orchestrator=` on `wactorz.run` and `wactorz.serve` | your own orchestrator, an object or a class or factory called with the registry |
| `wactorz.DirectOrchestrator`, `wactorz.MainOrchestrator` | the model-free orchestrator of the minimal profile, and main behind the same seam |
| `wactorz.spec_of` | the `AgentSpec` behind a decorated function, with `build()` for tests |
| `wactorz.StartupError` | what `serve` and `run` raise for a configuration that cannot start |
| `wactorz.errors` | every exception a call above raises, in one module (see *What to catch*) |
| `wactorz.Actor` with `subscribe`, `window`, `publish`, `persist`, `recall`, `send`, `notify_user`, `on_start`, `on_stop`, `handle_message`, `state_dir`, `record_llm_cost` | the base class |
| `notify_user(text, options=[...], channel=..., user=...)` and `agents/<id>/answer` | a message to the person on a chat channel, with a choice; the pick comes back on the agent's topic (see *Messages from an agent* in the interfaces guide) |
| `ask_operator(text, options=[...], channel=..., user=..., timeout=..., label=..., context=..., id=..., free_text=...)`, `wait_for_answer`, `close_question`, `questions`, `open_questions`, `on_operator_answer` | the same, waiting for the pick, or with `free_text=True` for words typed in the Inbox; a question outlives a restart, with `id=` is never asked twice, and with `label=` its answer becomes a label; `takes_words` says whether `free_text=True` may be asked here |
| `label(source, value, start=..., end=...)` | a label written as the agent's own, on main (see *Answers that become labels* in the interfaces guide) |
| `models=` on `wactorz.agent`, `MODELS` on an `Actor`, with `artifact_path`, `load_model` and `artifacts` | the models an agent loads |
| `concurrency=` on `wactorz.agent` and `Actor.subscribe` | messages and tasks at once |
| `redeliver=` on `wactorz.agent` and `Actor.subscribe` | messages kept by the broker until they are handled |
| `wactorz.core.integrations.langchain.CostCallback`, `wactorz.core.integrations.ag2.model_config` and `record_reply` | LangChain and AG2 beside the system |
| `wactorz.FunctionAgent` | the actor behind a decorated function: `call`, `options`, `log`, `llm`, `llm_for` |
| `wactorz.RuleConfig`, `RuleCondition`, `RuleAction`, `wactorz.RuleAgent` | typed rules |
| `wactorz.Message`, `MessageType` | what `handle_message` receives |
| `WACTORZ_AGENTS`, `WACTORZ_PIPELINES`, `WACTORZ_MINIMAL`, `WACTORZ_HA_AGENTS`, `WACTORZ_ORCHESTRATOR` | the settings above |

Other names the package exports, the built-in agents among them, are the
application's own and may change between releases.
