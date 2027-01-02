# Changelog

All notable changes to Wactorz are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

## [Unreleased]

### Added

- `redeliver=True` on `Actor.subscribe` and `@wactorz.agent`: the broker keeps each message until it has been handled, and
  sends it again if the agent stopped or its process died first. A message can then arrive twice.
- **Remove node** on the card of an offline node in the dashboard, which removes the node and its agents as
  `/nodes remove` does. `DELETE /api/nodes/{node}` is the same for a program.

### Changed

- An agent that stops with messages of a topic still waiting, or part-way through one, says in the log how many are lost.
- `import wactorz` loads each part of the package when it is first used. The commands that need little of it, such as
  `wactorz-reset`, and each training run start faster, as they no longer load every agent.

### Fixed

- A rule asked for with `pipeline:`, `plan:`, `coordinate:`, "create a rule" or "set up a rule" waits for approval like any
  other, and so does a task given with a prefix that needs an agent that is not running. Both started agents at once.
- `@planner` and `@planner!` reach the planner, from the dashboard and the CLI too. The reply was that no such agent
  exists.
- `pipeline!`, `coordinate!` and `@planner!` always go to the planner. A message the classifier did not take for a rule
  went elsewhere, marker included.
- A line starting with `@agent` in an agent's answer, or in code in main's reply, is no longer run as a task for that
  agent.
- Main no longer saves a policy, such as the one that turns plan approval off, from what someone writes on a social
  channel. One saved that way before stays: check `/memory`, and remove it with `/memory forget <key>`.
- Asking for a rule by referring to one you spoke of before, such as "I deleted it, let's re-add it" or "the same for the
  kitchen", no longer goes to the planner, which cannot see the conversation and refused. Main now writes the whole
  request out and proposes the plan for it, and remembers what a rule deleted with `/rules delete` was asked for as.
- Correcting a proposed plan twice no longer loses the first correction, and a rule is listed with the corrections it was
  approved with.
- An agent the model writes always meets the code safety check. A spawn config that called itself `trusted` skipped it on a
  node, and after a restart when it came from a pipeline plan.
- `/rules delete` deletes the rule's agents on nodes too, with the state they saved. They went on running there, and the
  reply said none were.
- `/rules delete` keeps an agent that was already running when the rule was made, and one that another rule uses, and says
  so. It stopped them. A copy made with `/agents copy` is not the rule's either.
- `/rules` shows a rule whose agents run on a node as running.
- A deploy over a running node is reported as done only when the new node has answered. It took the word of the old one,
  so a node that did not start again was said to be live.
- A node that is being deployed is not deployed again until that ends: the second `/deploy` is refused and says so.
- `/deploy` no longer says it failed when a slow board is still installing after two minutes. It says the deploy is still
  going, and posts the result when it ends.
- A repair that is empty, or that leaves out a function the agent's program has, such as `process()`, no longer replaces
  the program. The agent was left running with nothing to do, and was saved that way.
- When main does not answer an agent on a node, `agent.llm.complete` and `converse` raise a `TimeoutError` and
  `agent.llm.chat` returns an error text, not an empty answer, which a repair took for a program. A repair there waits
  four minutes for main, not one.
- `sys.exit()` in an agent's program no longer ends the server or the node when it is at module level, in work given to
  `agent.run_in_background`, or in a hook such as `cleanup()` that is a plain function. It is an error of that agent.
- A message of JSON nested too deep to read no longer ends an agent's connection to the broker. Its callback gets the
  text.
- Passwords, tokens and keys in an agent's errors, tracebacks, log lines and alerts are redacted on the broker too, not
  only in the log, and so are those in the text of a question an agent asks, one kept from before this release included.
- An agent made from a function runs no more tasks at once on a node than its `concurrency` allows, one unless it says
  otherwise, and its metrics count them. Every task sent to it there ran at the same time.
- `ANTHROPIC_AUTH_TOKEN` works on its own, for the system's model, an agent's and AG2's. Every request was refused, as an
  empty API key was sent in its place.
- `aiohttp` 3.14.4 or later is needed. Older ones have known vulnerabilities, and an upgrade with pip could keep one.
- Text with many private key headers in it no longer holds up the server while it is redacted for the log.
- Schedules keep to the wall clock when the clocks change. A daily, weekly or cron schedule that names no zone ran an
  hour early or late until the next restart. A weekly one at a time the clocks show twice fired without a pause for up
  to an hour, holding up everything else; daily and cron ones fired twice. A time that comes twice now fires once, and
  one that is skipped still fires that night.
- Calendar events on the other side of a clock change are no longer an hour out when neither `CALENDAR_MCP_TIMEZONE` nor
  `TZ` is set, and "now for 2 hours" lasts two hours across a change.
- The `cron` extra needs `croniter` 8.0.0 or later. Older ones miss a run or run an hour off when the clocks change.
- The recorder loses no readings to what a device sends or to a full disk. A field that was a number in one reading and
  text in another (`21.5`, then `"unavailable"`) lost the whole batch, and is now kept as text; a field the first reading
  of a batch did not have was left out, and is now kept. Readings that cannot be written wait for the next try, up to
  four batches; the recorder's `status` counts any lost beyond that.
- `wactorz-reset --state-dir DIR` clears that install and no other. It cleared the default install's database and logs,
  and left those of the one it was given. It refuses a directory that does not exist.
- `wactorz-state export` fails, and says why, when it cannot copy the database, instead of reporting success with an old
  or empty one. It makes the copy beside the archive, not in the temporary directory.
- Asking the time-series collector a question such as "do you store the last 24 hours?" no longer deletes everything
  older. A shorter retention asked for in words now says what it would delete, and waits for `confirm keep 24 hours`.
- A node that was away when the server restarted was listed nowhere until it came back, though its agents were kept. It
  is now shown as offline with them, a minute and a half after the start, and the chat says so.
- A node that goes offline keeps its agents. After a minute and a half of silence main deleted them, their programs
  included, so a node that rebooted, or a network or broker that was down for a while, lost them all. The node now shows
  as offline, the chat says when it goes and when it is back, and its agents start again with it. `/nodes remove` removes
  a node that is gone for good, now with its agents' cards.
- An agent on a node is no longer deleted while it is installing its packages after a restart, waiting to be restarted
  after a crash, or being moved.
- A node whose list of agents was lost by the broker is sent it again and starts them. If an agent still does not run on
  a node that is online, the chat says so. The Compose broker writes what it holds to disk every five minutes, as the
  add-ons' does.
- A task for an agent on an offline node is refused with the reason, instead of waiting and running when the node is back.
- Home Assistant: "lights" with a room named means the lights in that room. It took every light in the home.
- Home Assistant: lowering blinds or turning up the heating or the TV no longer changes a light instead, and the second
  half of "turn off the kitchen light and lock the front door" is no longer dropped with a "Done".
- Home Assistant: a colour goes only to lights that have colours, and the reply names those that do not. In a
  request for several lights, each is given the colour asked of it, and not that of another. A light called
  "Red Lamp" is no longer painted red when it is switched on, or switched on again when it is switched off.
- Home Assistant: disabling an automation switches it off and keeps it. It was deleted. Enabling one works too, and
  deleting one shows its configuration, so that it can be created again.
- Home Assistant: requests from social channels and from Reachy Mini can no longer create, change or delete automations,
  and Reachy Mini controls the same everyday devices as those channels. Use the dashboard for the rest.
- One agent that fails to start no longer stops Wactorz from starting. It is logged and tried again while the others run,
  and one still starting after a minute no longer holds the others up. Main failing to start still ends the startup.
- Stopping Wactorz lets every agent finish its cleanup and save. The stop request was repeated into the shutdown and could
  cut it short, and an agent whose `on_stop` ended in a cancellation of its own ended the shutdown for all the others.
- An agent whose `on_stop` hangs is given up on after 30 seconds, instead of holding up its restart or the shutdown for
  ever. Set `ON_STOP_TIMEOUT` on the class for a cleanup that needs longer.
- An agent stopped and started again handles each message once. Its old subscriptions were kept beside the new ones.
- Starting an agent while it is still stopping waits for the stop, instead of running both at once.
- Deleting an agent that has crashed and is waiting to be restarted deletes it, on a node and in a factory reset too. It
  came back at the restart.
- `/agents delete` and a delete by the model refuse an agent the dashboard calls protected, and say so. They deleted it.
- The OpenAI, Anthropic, NIM and Gemini providers close their connections when they are closed. They kept them open, and
  after many were made and dropped a later call could hang until `LLM_TIMEOUT_S`. The evaluation harness and Reachy's
  OpenAI transcription now close theirs too.
- Flic: buttons come back after a restart. The agent looked for a sleeping button only now and then, so the press meant to
  wake it was often missed; it now listens for as long as one is away. A connection left open by a Wactorz that was
  killed, which kept the button from being found at all, is closed at the next start.
- Flic: a pairing that failed kept reconnecting to the button in the background, in the way of the next attempt; it now
  stops. `pair` says when a button was pressed but not held long enough to pair, and `scan` lists buttons that were only
  pressed, which it left out.

## [0.8.3] - 2026-12-23

Wactorz 0.8.3 adds Python 3.15 support, fixes shutdown for generated agents that stop themselves, and keeps dashboard controls accessible on narrow screens.

### Added

- **Wactorz supports Python 3.15.** The Reachy Mini agent does not run on it yet, because the robot's SDK needs packages with no Python 3.15 build: keep to Python 3.13 for the robot.

### Fixed

- Generated agents that call `agent.stop()` finish shutting down and disappear from the dashboard. An agent that stops itself while handling a task still sends its reply.
- The dashboard header wraps its connection status when space is tight so Sign out and the other controls stay visible.

## [0.8.2] - 2026-12-12

Wactorz 0.8.2 adds dashboard themes, version history and rollback for generated agents, and Amazon Bedrock support in both Home Assistant add-ons. It also improves dashboard accessibility and makes schedules, drift alerts, and shadow trials more reliable.

### Before you upgrade

- **Redeploy edge nodes before sending them chat attachments.** Run `/deploy <node>` to enable file transfer to agents on each node.
- **Review extension MQTT settings if you use them.** `extensions` is now a reserved topic root. On a broker Wactorz configures, set `WACTORZ_NODE_EXTENSION_TOPICS` to grant nodes access by extension. See [MQTT accounts per node](https://docs.waldiez.io/wactorz/guide/remote-nodes.html#an-account-per-node).
- **Preserve state if you used the old Docker Hub quickstart.** If your deployment has no volume mounted at `/app/state`, copy out its state before replacing the container. See [Upgrading a setup without the state volume](https://docs.waldiez.io/wactorz/guide/dockerhub.html#upgrading-a-setup-without-the-state-volume).

### Highlights

- **Make the dashboard easier to use.** Pick among eight themes, follow your system appearance, or keep the header dark. Keyboard navigation, contrast, and small-screen layouts have improved, and Safari can install the dashboard as a web app.
- **Review and roll back an agent's code.** The Code view shows saved versions and their diffs. You can redeploy a version or roll back, and agents on main can keep their in-memory state when switching versions.
- **Use Amazon Bedrock.** Select Bedrock as a model provider in Wactorz or either Home Assistant add-on. Model integrations handle unsupported reasoning settings and output limits more consistently.
- **Run schedules and model checks reliably.** Interval schedules fire across long waits and clock changes. Drift checks avoid duplicate alerts, and shadow trials record outcomes and retry policy actions when needed.
- **Keep work moving across agents and nodes.** Agents can close operator questions they no longer need, and agents on updated nodes can read chat attachments.
- **Update the LangGraph extra.** It now uses LangGraph and LangChain Core releases that pull in MeteorJSON in place of orjson.

### Added

- **Themes, and Settings grouped.** Settings → Theme draws the dashboard in one of eight themes, each shown as a tile drawn in it: Navy (as before, and the default), Graphite, Black and Contrast dark; Cloud, Porcelain, Paper and Contrast light. *System* follows the device's light or dark setting and changes when it does, drawing the light theme and the dark one picked for it (Cloud and Navy unless others are). With a light theme, *Dark header* draws the bar at the top dark. The choices are kept in this browser and are on the page before it is first drawn, so a light page does not flash dark as it loads. Every theme passes the checks the dark one always has: text at 4.5:1 on every surface, the edges of fields and the focus ring at 3:1, and axe on every view in a real browser. The list of Settings is grouped under headings: Appearance (Theme, Avatars), Behaviour (Tabs, Notices, Sound) and, last, Server (Budget), which changes the server for everyone; `#/settings` now opens Theme. The browser's own parts (scrollbars, menus, form controls) now follow the theme everywhere, so on the default theme they are drawn dark in every view, not only in Chat. A section an extension adds is listed under More, unless it names a heading.

- **The Home Assistant add-ons run on Amazon Bedrock.** `llm_provider: bedrock`, with `llm_model` a Bedrock model id, `bedrock_region` the AWS region to call it in, and AWS credentials: a Bedrock API key as `llm_api_key`, or an access key pair in `aws_access_key_id` and `aws_secret_access_key` (masked in the add-on's settings). The start log says when the region or the credentials are missing, or when only half of a pair is set. The new options are blank by default and nothing is set from them unless they are filled in, so an existing install starts as it did. With another provider chosen, the region and the pair still let an agent name a Bedrock model.

- **Extensions publish under a root of their own, `extensions/<name>/`, and nodes are let in one extension at a time.** An extension's topics are built with `wactorz.core.topics.extension_topic(name, ...)` and treated like Wactorz's own: the install's namespace goes in front, so two installs on one broker keep their extensions' events apart, and a panel or agent program that writes the bare form gets it as it travels. On a broker Wactorz writes the access list for, nodes are kept out of `extensions/` unless `WACTORZ_NODE_EXTENSION_TOPICS` names the extension: `WACTORZ_NODE_EXTENSION_TOPICS=waldiez` lets every node read and publish `extensions/waldiez/#`, and no other extension's topics. Nothing is granted by default, and an install that grants none writes the same access list as before. See the settings in [an account per node](docs/remote-nodes.md).

- **A broker's folder belongs to one install, and no other install writes into it.** The folder the compose broker reads its certificate and node accounts from (`MQTT_BROKER_DIR` for a server on the host) now carries a marker naming the install that writes it, and every writer decides and writes under a lock on the folder, so two starting at once cannot both claim it. A second install given the same folder, such as a test run started with a copy of the real install's `.env`, writes nothing there and says so once in its log; before, it replaced the certificate with one from its own CA and the node passwords with its own, and the broker then served TLS that nothing trusted and refused every node. Existing folders are adopted when what they hold proves they are this install's (each `node_passwd` line, the certificate and the CA), so an upgrade needs nothing; a folder that cannot be shown to be this install's is taken over with `python -m wactorz.broker_certificates --take-over --export <folder>`, or `docker compose run --rm -e MQTT_CERTS_TAKE_OVER=1 mqtt-certs`. The folder also holds the CA's certificate, `ca.crt` (never its key), so a program sharing the broker can trust it with `MQTT_TLS_CA=<folder>/ca.crt`. The compose stacks read the folder from `MQTT_BROKER_MOUNT` (`./infra/mosquitto/generated` unless set), so it can live outside the checkout; existing `.env` files are untouched. `WACTORZ_ENV_FILE` chooses the `.env` a process loads, or none when empty, for a program that starts Wactorz with settings of its own. See [one folder, one install](docs/remote-nodes.md#one-folder-one-install).

- **Amazon Bedrock is a model provider: `--llm bedrock`, or `bedrock:<model id>` for one agent.** One provider reaches every model Bedrock serves (Claude, Amazon's own, and the other vendors there) through its Converse API, with tools, images and PDFs, streaming, and a model's reasoning sent back unchanged in a tool loop. The model is named as Bedrock names it and sent as given: a base id, an inference profile such as `eu.anthropic.claude-haiku-5-5` or `global.amazon.ergo-1.0`, or an ARN; `LLM_MODEL` must name one, since Bedrock has no default. Credentials are AWS's standard chain, as every AWS SDK reads it (`AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`, `AWS_PROFILE`, SSO, a role, or a Bedrock API key in `AWS_BEARER_TOKEN_BEDROCK`); the region is `BEDROCK_REGION`, else `AWS_REGION`, else `AWS_DEFAULT_REGION` or the profile's. A refusal says what to do (enable the model, use an inference profile, sign in again), and a reasoning model that runs out of tokens before any answer is refused with that reason rather than answering with nothing. Prices come from LiteLLM's catalogue; without it, a Bedrock id is priced as the model it serves, 10 % more for a regional profile. AG2 agents get the same model through AG2's Bedrock client. Install with `pip install 'wactorz[bedrock]'`; it is in `[all]`.

- **Every program a generated agent has run is kept, and a person can go back to one.** A repair, on main or on a node, used to overwrite the agent's saved program, so a fix that started but behaved worse was its code for good. Main now keeps each program as a numbered version beside the spawn registry: where it came from (the spawn, a repair on main, a repair on its node), when, the error that led to it, and how it went (running, ran cleanly, failed again, replaced), with an `active` pointer that remembers the version it left, as a stored model's does. The last twenty are kept. `/agents versions <agent>` lists them, `/agents rollback <agent>` goes back to the version before, and `/agents rollback <agent> <version>` deploys any of them. An agent running on main has the version swapped in where it runs, as a repair is, and goes on with everything it holds: `agent.state`, its module-level values and its persisted keys, so a counter counts on. `--fresh` (in the dashboard, unticking **Keep what it holds now**) starts it again on the version instead, with only what it saved with `agent.persist`. An agent on a node is sent the version and started again there, keeping what it persisted; a stopped agent is only rewritten, and runs that version when started. A catalogue agent's own program goes back trusted; a repair never does. `GET /api/code-versions`, `GET /api/actors/{id}/code-versions` and `POST /api/actors/{id}/code-versions/{version}/deploy` (or `/rollback`) do the same over the API, behind the same sign-in as the rest of it.

- **The dashboard has a Code view.** For each generated agent it shows the program it runs, every kept version with where it came from, the error that led to it and how it went, and what a version changes, line by line, against the one running. A version is deployed, or the one before rolled back to, from there, after a confirm that takes an optional reason and, for an agent on main, whether it keeps what it holds (ticked unless you untick it). Programs and errors are shown as text, never as markup.

- **What an agent's repairs taught outlives a restart.** The errors its repairs were made for, and why any repair was refused, are kept in the agent's own state (the last ten, redacted), where they were held in memory and dropped after the first clean run, a supervisor's restart or a restart of Wactorz. Every repair is told them: a repair of `setup()` and a repair of a syntax error now too, where before only an in-place repair of `process()` or a callback was told what the repair before it failed with. So the model is not handed the fix that already failed.

- **An agent can close a question it asked, once no answer is wanted.** `await me.close_question(question_id, reason)` (`agent.close_question` in a generated agent's program) closes a question asked with `ask_operator`, for a pick or for words, when what asked it has ended, was stopped, or will not resume. The book records it closed, every dashboard shows "Closed: <reason>" where the question was (the agent's chat, the Inbox and the feed) and takes its notice down; the Inbox's list of what was answered is now called Settled, since it holds these too, and a question that went to a chat channel is followed there by "No longer needed (<reason>)". Whoever waits for its answer gets `QuestionClosedError` (a `LookupError`, also in `wactorz.errors`), now or on asking for it later; a pick after it is ignored, and a question asked with `label=` makes no label, whatever its reason says. It returns whether it closed the question, so closing one already answered, already closed or never asked does nothing. A permission's close goes the same way, and the dashboard no longer shows a closed question's reason as though it were a person's answer. The Python client's `Question` says `closed`.

- **An agent can run on a schedule of its own: `wactorz.schedules`.** `async for moment in ticks(spec)` sleeps to each fire of a schedule and yields it, in the schedule's zone, so an agent that starts a run per tick needs no scheduled agent beside it to tick it. `next_fire(spec, now, last)` says when a schedule fires next and `check_schedule(spec)` refuses one that cannot run with a `ScheduleError` (also in `wactorz.errors`). The spec is the one pipelines and scheduled agents take, and the scheduled agent now runs on the same module. A zone that is not known is not refused: the warning names the zone used instead.

### Changed

- **`extensions` is a topic root Wactorz owns.** `WACTORZ_NAMESPACE=extensions` is refused at start, as every root's name is; a `WACTORZ_NODE_TOPICS` entry under `extensions/` is refused, with a message naming `WACTORZ_NODE_EXTENSION_TOPICS`; and with a namespace set, a topic someone else publishes under `extensions/` is read as this install's.

- **`.env.template` starts with what a first run needs.** A "Start here" section holds the broker password, the model and its key, the API key and Home Assistant's address; a "Set for you" section after it holds the few values the template sets on purpose, each saying what unset would do; after that every setting is commented out at its default, and a section that needs setting up first (Google's APIs, chat-platform allow-lists, the broker's TLS, remote nodes) says how in a few lines above its settings. It names every general setting, 160 where it named 141, in two thirds of the length. Each is described on a new [Configuration](docs/configuration.md) page, which takes over the deployment guide's table and the reference's; Reachy Mini keeps its own reference. Existing `.env` files are untouched. A new copy behaves as before except where the template was wrong: it no longer sets `HA_URL` to an example address the dashboard then linked to, `PROMETHEUS_PYTHON_TARGET` to `compose.yaml`'s app (so `compose.dev.yaml`'s Prometheus scraped a service that stack does not have), or `REACHY_STT_FALLBACK_LANGUAGE` to Greek. It says that the servers listen on `127.0.0.1` unless told otherwise, as they do, and leaves out `WACTORZ_INGRESS` and `WACTORZ_INGRESS_PEERS`, which the Home Assistant add-on sets itself.

- **The docs clone only what a reader needs.** Instructions for running Wactorz from the repository clone it with `--depth 1` (a few megabytes instead of the whole history), and those for working on it with `--filter=blob:none` (every commit and branch, older file contents fetched when read).

- **The dashboard's colours are named for their jobs, and every text keeps 4.5:1.** Each colour is one token in `frontend/src/styles/base.css` (`--af-text-muted`, `--af-warning-subtle`, `--af-surface-overlay`...), so a theme can change them in one place; near-identical shades are merged, which leaves most views a shade different at most. White text now sits only on fills that keep it readable: the send buttons darken on hover instead of lightening, the stop button is a deeper amber, a notification's initials are dark on the warm avatars and white on a slightly deeper gradient on the cool ones, and the chat's back button is no longer below the contrast floor. A test refuses a colour written outside the tokens, and checks every text colour against every surface.

- **A scheduled agent's manual trigger fires at once, and does not move the schedule.** `{"action": "trigger"}` publishes the fire (marked `manual`) before it replies "Manual trigger fired"; an interval still counts from the schedule's own last fire, as the trigger's description always said.

### Fixed

- **The drift agent says when a window holds nothing, raises a shift once, and keeps two sources' episodes apart.** A `reference` window given at spawn without a `source`, on a `drift` agent spawned without one so that it reads the source its served version names, was read from no source at all: every check read zero reference rows, no drift was measured, and nothing said so. Such a window is now of the source the check resolved. Any window that holds no rows is said once on the feed, and at every such check in `notes`, in the `check` task's reply and in `status`. A `check` task that overlapped the scheduled check could raise the same episode twice, with two observations and two messages on `models/<name>/drift`, so a retrain rule could fire twice; one check now runs at a time, and the second waits. An episode was keyed by test and column alone, so an input column named as the score column is (`score` by default) shared its episode with the model's scores: one could settle the other, or keep it from being raised. `Reading.key`, the keys `raised_episodes` returns and the entries of `status`'s `raised` now carry the source, and `observation_id` takes it as `source=`. Episodes already in the graph are read back with their source, so nothing is raised again after upgrading.

- **A shadow trial always ends with an outcome, and a trial that meets its policy is acted on until it is.** Moving `shadow` straight from one version to another started the second trial and left the first with no outcome in the graph, no line on the feed and its gauges standing; it now ends as clearing the pointer ends it, with the pairs that arrived before the move. A trial that had met its policy once was never acted on again: a promotion the store refused, a trial that fell short and met its policy a second time, or a restart of main before the operator answered each left the shadow on trial for good, with nothing saying so. Main now does what the verdict calls for at every check (`WACTORZ_POLICY_CHECK_S`) until it is done: the promotion is tried again and its refusal said once on the feed, and the question to the operator carries an id of the trial's, so after a restart it is the question already in the Inbox, not a second one, and an answer whose move did not go through is carried out later without asking again. One model whose check fails no longer stops the others being checked.

- **A shadow pass cannot repeat the served function's side effects.** The view of the agent a function is given on the shadow pass let everything it did not redefine through to the agent, so a served function that called `notify_user`, `send`, `label`, `ask_operator` or `spawn` did it twice per input. The view is now an allow-list: what a function reads (`options`, `llm`, `recall`, `window`, the name) is the agent's own; `notify_user`, `send`, `broadcast`, `label` and `persist` are counted (`shadow_withheld`) and not done; anything else of the actor's raises `ShadowPassError`, which the pair records as the shadow's error. What a subclass of `FunctionAgent` adds (the state a library agent keeps on itself, the methods it wrote) is its own and reaches the agent as before, so an agent built that way is tried as it was. A function that asks the operator on every input therefore cannot be compared in a trial.

- **A policy check no longer costs more the longer a trial runs.** Each check read every file of pairs since the trial began and judged them all again. It now reads only the files written since the last check, and judges the pairs again only when pairs or labels have arrived or the judgement has changed; the artifact store is opened once rather than at every read.

- **Google Calendar and Gmail setup is easier to verify.** The guide shows how to create the OAuth client, find the full client secret, sign in on Windows, and test a read in the dashboard. It also explains common sign-in errors and Google's hosted MCP requirements.

- **Reachy installation guidance uses Python 3.13.** The guide explains why the pinned SDK cannot install on Python 3.15 and shows how to create a compatible environment on Windows.

- **The calendar agent takes a title given on its own.** When a request named its times but no title, the agent asked "What should I call the event?" and then could not take the answer: "Gym" listed today's events without a model, and with one it asked for the time it already had. A short reply that is not another request (nothing asking what is on, or to show, list or delete something) now names the held event, and a model's reading of the reply as an event is completed with the held times before anything is asked for. A title given in words ("add an event called Gym") is no longer replaced with "New event" when the model reads it, or its times given next, as untitled. Fixes #290.

- **Redacting a long run of blank lines no longer stalls the server.** Every log record, chat message and MQTT input passes through secret redaction before it is cut to length, on the event loop, and the rule that hides a `/deploy` command's old positional credentials took time quadratic in a run of blank lines: tens of thousands of them, from an agent's output or a pasted message, held every agent in the process for seconds. It now takes time in proportion to the text, and redacts the same commands.

- **The Docker Hub quickstart keeps Wactorz's state.** Its `compose.yaml` and `docker run` gave the app no volume, so its database, agents, uploads and certificate authority lived inside the container, and the update the docs describe (`docker compose pull`, then `up -d`) replaced the container and lost them. Both now put `/app/state` in a `wactorz-state` volume. **If you started from that page**, follow "Upgrading a setup without the state volume" in the Docker Hub guide before your next update: it stops the container, copies the state out, adds the volume and copies the state into it.

- **The deployment guide's Home Assistant `rest_command` reaches Wactorz.** It sent no API key, which the compose stack always sets, and posted to `/api/chat` on port 8000: that path is the dashboard's, on its own port (8888), while port 8000, the REST interface, serves `/chat`. It now posts to `http://wactorz-python:8000/chat` with the key from Home Assistant's `secrets.yaml` and a timeout long enough for a reply, and escapes the message, so a quote in it no longer breaks the request.

- **OpenAI-compatible servers (`OPENAI_URL`) are sent what they take.** A call that named no output limit was sent OpenAI's default of 16384 tokens, which a server whose model has a smaller context refuses on every call (vLLM: "cannot be greater than max_model_len"); a compatible server now gets a limit only when the call names one. A server that predates `max_completion_tokens` gets the limit again as `max_tokens`, and one without `stream_options` streams without it, each found once and remembered. The reference has a section on these servers: what is sent, and the flags vLLM needs for tools and reasoning.

- **A setting a model refuses is dropped once and remembered, for every provider alike.** A model that does not take a setting, such as a reasoning model offered a `temperature` (`LLM_TEMPERATURE`), failed every call on OpenAI, NVIDIA NIM and Gemini; OpenAI and NIM retried a refused reasoning effort on every call, paying a failed request each time; NIM dropped its reasoning settings on any error that mentioned "reasoning"; and the switch that turns thinking off on an OpenAI-compatible server had no fallback at all. One shared rule (`wactorz.agents.llm.refusals`) now drops a setting the model refuses, asks once more without it, remembers the model for the rest of the process, and logs it once, a stream included when the refusal comes before its first word; a value the model rejects (one out of range, an effort it has no level for) is still reported and not remembered, since the model takes the setting. OpenAI's errors are read by the field and code the SDK gives, the others by their wording. Bedrock's temperature fallback runs on the same rule.

- **Claude on Bedrock asked for no reasoning is told so, as on Anthropic.** Bedrock sent no reasoning setting, so a Claude model that thinks by default (the 5 family) could spend a short answer's budget on thinking there. Bedrock now asks the same model the same way the Anthropic provider does, from the same rule: thinking switched off, or, for a model that cannot stop (Opus 5.5, Fable, Mythos), the lowest effort. Kimi K3 and K3.1, which reason at `max` by default, are switched off the way their model card documents for Converse (`reasoning_effort: none`); Ergo, which cannot stop reasoning, gets Converse's effort at `low`, its least; a model listed nowhere is sent nothing.

- **Gemini asked for no reasoning thinks as little as its model allows.** A request with `reasoning_effort="none"` was sent no thinking setting, so a model that thinks by default (3.6 Flash, 3.8 Flash, the Pros) could spend a short answer's whole budget on thinking, which counts against `max_output_tokens`. Gemini has no off switch: such a request now gets its model's lowest level, `minimal` where the model has it and `low` where it does not, on every path. A name Google serves with another model takes that model's level: `gemini-2.5-pro`, answered by 3.8 Flash, gets `low`. The Flash-Lites, already at their least (`gemini-2.5-flash` among them, answered by 3.5 Flash-Lite), and a model Google's table does not list, are sent none.

- **"No reasoning" reaches Ollama, and OpenAI and NVIDIA NIM when tools are offered.** A request that asks for no reasoning (`reasoning_effort="none"`, as routing, Gmail and Calendar do) now sends `think: false` to Ollama, on every path; a model that cannot think accepts it. The tool-calling path of OpenAI and NIM now sends the same reasoning settings as their other paths, the chat-template switch for an OpenAI-compatible server included, with the same retry when a model refuses an effort. A thinking model asked for a short answer no longer spends it on reasoning there.

- **The output limit a request asks for reaches Ollama, and Gemini's streamed answers.** Ollama takes it as `options.num_predict` and its default is no limit, so it was never sent and a classifier asking for one word got as many as the model liked; a Gemini stream was the one Gemini path without `max_output_tokens`. With no limit asked for, Ollama's own default still applies.

- **On Python 3.11, a deploy or a repair no longer leaves the old program running beside the new one.** A generated agent's `process()` ran under `asyncio.wait_for`, which on 3.11 loses a cancellation that arrives as the call finishes; a `process()` with nothing to wait on is almost always finishing, so the old loop could outlive the swap and go on calling the old program, and what it held could be copied one step out of date. It now runs under a bounded wait that hands every cancellation on, as the LLM calls already did.

- **An open model can be read in a short window.** At 400 % zoom (320 by 256 pixels) the Models view's title took the whole height and the open model's pane was squeezed to nothing. The view now keeps its columns readable and scrolls as a whole, as the Code view does.

- **A repaired agent goes on from where it was, whatever its `setup()` does.** A repair made while an agent runs starts the repaired program from its own `setup()`, and a `setup()` is written to start an agent from nothing: `agent.state["count"] = 0`, or `count = 0` through `global count`. So an agent whose `setup()` initialised its memory lost it at every repair, and a counter at 12 went back to 1, though a repair was meant to keep it. What the agent held is now set aside before that `setup()` runs and given back once it has returned: every plain value in `agent.state` and at module level is as it was, a list emptied in place included, and `setup()` still rebuilds what is not memory (a client, a camera, its subscriptions) and adds what was not there. A deploy of a kept version that keeps what the agent holds does the same. A `setup()` that never returns, because it runs a loop of its own, is not given anything back.

- **Safari can install the dashboard as an app.** The app manifest, `site.webmanifest`, and the icons it names were behind sign-in, and WebKit fetches a manifest without the session cookie, so it was refused and an error reported on every sign-in. They are now served without a key, as the favicon is: a name, colours and icons, nothing a stranger could use.

- **Every slider is large enough to press (WCAG 2.2 target size).** A slider, such as the Wiring view's zoom, was a 4 pixel line; it is now 24 pixels tall, its track drawn as before inside it, so a press anywhere on it moves the value. It looks the same in every browser.

- **The Inbox's lists can be scrolled from the keyboard (WCAG 2.2 keyboard).** On a short window, such as at 400 % zoom, the lists scroll, and with nothing waiting there was nothing in them to Tab to. They are now a region named Questions that takes focus and shows the focus ring.

- **On a phone, every entry in the bottom bar's More sheet can be reached (WCAG 2.2 reflow).** On a short window, such as at 400 % zoom, the sheet rose above the top of the window and its first entries could not be pressed. It is now kept to the room above the bar and scrolls inside itself.

- **Every control in the header stays in the window, whatever its width and whatever tabs it holds (WCAG 2.2 reflow).** From about 1030 pixels down to the phone layout, the header ran past the window and its last controls, Inbox, Settings, the speaker, reset and Sign out among them, could be neither seen nor pressed; that is 1280 pixels at 200 % zoom. The header now measures itself: when the view buttons' words do not fit, they show their icons alone, the words kept as their names and titles; when even the icons do not fit, as with many tabs from extensions, the last of them move into a More menu (⋯). The open view and the Inbox, with its count, always stay. It follows the tabs chosen in Settings and the ones extensions add, and the name, the connection and the health line keep their words on one line.

- **A notice fits a phone's width.** It stayed 330 pixels wide, so on a narrow phone, or at 400 % zoom, its right side, its time and its Close button were cut off.

- **The Feed's "Show the whole message" arrow is large enough to press (WCAG 2.2 target size).** It was 18 by 13 pixels beside other controls; it is now a 24 pixel square, and its rows are as tall as before.

- **Every notice can be closed from the keyboard (WCAG 2.2 keyboard).** A notice with nothing to press closed only when clicked, so one kept until closed (Settings > Notices) stayed until newer ones pushed it out. Each notice now has a Close button beside its time; closing a question's notice leaves the question in the Inbox. The Overview cards no longer show a hand cursor, since a card itself does nothing when clicked.

- **In Windows high-contrast mode, what is chosen still shows.** The browser drops the dashboard's fills and tints there, so the chosen view tab, Settings section, Wiring box, Group by and Code choices, chart modes, chat agent, an open row and a switch that is on looked like every other. Each is now filled with the theme's highlight colour, as Windows marks a selected item; the avatar colours keep their own colours, the chosen one ringed. A test fails on any new state left without its mark.

- **A Wiring box can be moved without dragging, and keeps its words whole under a reader's text spacing (WCAG 2.2 dragging movements and text spacing).** The Selected panel of a chosen box has arrows that move it a step at a time, as Alt and the arrow keys do, kept where it is put as a drag is; with the focus on one of them, or on the chosen box itself, the arrow keys move it too, no Alt needed. The chosen box is filled rather than ringed, so it is no longer mistaken for the box with the focus. With wider letter and line spacing, a box's name is no longer squeezed and cut at the bottom: the room above and below its lines gives way instead.

- **A field that refuses what was typed says why, beside it (WCAG 2.2 error identification).** Saving a spend limit below 0, or one that is not a number, no longer does nothing: the line under the field says what it takes, the field is marked invalid for a screen reader and focused, and the words go as it is put right. The Inbox's "Type an answer first" is tied to the answer box in the same way, and an extension's number setting says what it did not keep and the range it takes, rather than silently putting the old value back.

- **A notice waits while it is being read, and can be kept until closed (WCAG 2.2 timing).** A notice that closes by itself pauses while the pointer is over it or focus is in it, its bar standing still, and goes on with the time it had left once both have gone. Settings has a Notices section whose choice, Close by themselves (as before) or Stay until closed, this browser keeps; a notice kept so closes when it is pressed, as any notice does.

- **A chart can be read from the keyboard (WCAG 2.2).** On a focused chart the left and right arrows step through its samples, Home and End go to the first and the last, and a screen reader hears each value; Escape hides the readout, under the pointer as well, without closing a dialog the chart is in. The chart is announced by its name and the keys that read it rather than by its axis numbers. On Models, a narrow screen's versions table, which scrolls sideways, can be focused and scrolled with the keyboard.

- **Every field, switch and slider can be told from the panel it sits on, and a chosen option from the others (WCAG 2.2 non-text contrast).** The edges of the text boxes and selects (the chat's message box and target, the filters on Chat and Models, the Feed's search and select, the Inbox's answer and note, Settings' fields), a switch's outline and a slider's track are drawn at 3:1 or more against every surface, where they were about 1.3:1, and stay so while a field is focused. A chosen option (a chart's Line, Points or Joined, a choice in Settings) is filled with the primary blue and white text, as a switch that is on, rather than a fill too faint to see.

- **The dashboard's smallest controls are large enough to press (WCAG 2.2 target size).** A chart's zoom in and zoom out buttons are 24 pixels wide, so they no longer sit too close together to press one without the other. An agent's name and a turn in the Feed, and the agent's name on a question in the Inbox, can be pressed over 24 pixels of height, with the rows no taller than before. Wiring's Fit button is now an icon, still named Fit for screen readers and on hover. Every slider (Wiring's zoom, the ambient volume in Settings) has the same blue thumb, in Firefox as in Chromium and Safari: it was green in one place and a browser's own blue in another.

- **Gemini 2.5 Flash and 2.5 Pro are costed at what Google now bills for them.** From 2026-12-01 Google serves `gemini-2.5-flash` with Gemini 3.5 Flash-Lite and `gemini-2.5-pro` with Gemini 3.8 Flash, and bills each at the newer model's price. Wactorz now prices them the same way, ahead of the live price catalogue, which still lists their old prices. For 2.5 Pro that is $0.75 / $3.75 per million tokens instead of $1.25 / $10.00, with no higher price for a long prompt. `pricing_info` names the model a price comes from as `billed_as`. When the live catalogue cannot be read, `gpt-5.6-sol` is now costed at OpenAI's price now that its promotional price has ended: $5 / $30, and $10 / $45 for a prompt over 272K tokens.

- **An agent on a node can read a file attached in the chat.** When main hands such an agent an upload by its `file_id` (doc-to-pptx making a deck from an attached PDF, say), it sends a copy of the file with the task, and the node holds the task until the copy has arrived and matches its hash. The node keeps its copy until a day after a task last named it, so a second task naming the same file does not wait for it again, and clears it within the hour after that whether or not another task comes. A node deployed before this cannot take the file, and main says to deploy it again instead of sending a task the agent could not do. An upload an agent cannot find no longer says only that it may have been removed: it may be on another machine.

- **Wiring always has a way back from a warning shown alone.** Choosing a warning ("1 topic nobody reads") draws only what it concerns; when that warning went away while it was chosen, on a refresh or on coming back to Wiring, its button went with it and the drawing stayed empty until the page was reloaded. The button now stays, at nought, while it is chosen, a Show all button sits beside it, and a chosen warning is filled with its colour so it is plain which one the drawing is showing. From the keyboard, the focus stays in place when the button that had it goes.

- **A schedule's waits hold across a change to or from summer time.** An interval of an hour, across the night the clocks go back, waited two hours, and a wait was worked out from the wall clock rather than from the moments themselves. Both are now worked out in UTC.

- **An interval schedule longer than five minutes fires.** A scheduled agent or pipeline on `{"type": "interval", "seconds": 900}` never fired when it had not fired before, nor after a restart that missed a fire: the agent wakes at least every five minutes to check the clock, and each wake counted the interval from that moment again, so the next fire stayed ahead of it. An interval now counts from its last fire, or from when the agent started; a fire missed while it was down is still not caught up, and the next one comes a whole interval after the start.

### Security

- The `langgraph` extra requires LangGraph 1.3.2 and LangChain Core 1.9.4 or newer. These versions require SDKs that have moved off orjson, removing the affected package from the resolved dependencies.

## [0.8.1] - 2026-11-28

Wactorz 0.8.1 adds free-text questions in the Inbox, introductions and optional avatars in agent chat, and per-agent language-model choices. It also improves Home Assistant reconnection, MQTT namespace isolation, and language-model cost accounting.

### Before you upgrade

- **Check your model configuration if you rely on defaults.** OpenAI now defaults to `gpt-5.4-mini` and Gemini to `gemini-3.5-flash-lite`. An explicitly configured model still takes precedence.
- **Update edge nodes before using free-text questions on them.** Redeploy the node with `/deploy <node>` and keep node signing in enforcement mode.

### Highlights

- **Ask for typed answers in the Inbox.** Agents can use `ask_operator(..., free_text=True)` and give questions stable IDs so a restarted agent can resume an open question or reuse its answer.
- **Recognize agents across the dashboard.** Chat threads open with an introduction, and Settings → Avatars enables optional characters that show each agent's state. The dashboard and add-ons also carry the new Wactorz mark.
- **Choose and meter models per agent.** Decorated agents can use `me.llm_for(provider, model)`. Cost tracking covers long prompts and falls back to Wactorz pricing for AG2 and LangChain integrations.
- **Recover from outages.** Persistent Home Assistant actuators reconnect automatically and resume MQTT-triggered automations. Telegram or Discord login failures are isolated to the affected bot.
- **Strengthen isolation and logging.** MQTT sessions follow the configured namespace, option-based answers are validated, and logs redact GitHub's longer installation tokens.
- **Improve the Python API.** Public exceptions are available from `wactorz.errors`, and the top-level `run`, `serve`, `pipeline`, and `system` functions expose their full signatures.

### Added

- **An agent can ask a person for words, not only a pick: `ask_operator(text, free_text=True)`.** The person types the answer in the dashboard's Inbox, in a box under the question, and the call returns it, trimmed, cleaned of control characters, redacted best-effort and cut to 4,000 characters. The notice and the agent's thread show such a question with a link to the Inbox, and a chat channel sends it with a line saying it is answered there. The words are taken from the dashboard alone, handed to the agent in the server's process, never from the agent's answer topic, which anything on the broker can write to: an agent on a node is sent them by main over the node's signed control topic, so it can ask for words only while its node enforces main's signature, and every answer is checked again before it goes (where the agent is, that its node is up, takes words and still enforces the signature). An answer while the agent is being moved is refused, to be sent again once the move is done, and words sent on to a node leave the question open in the Inbox until the agent there has taken them. An agent waiting for words is not moved to a node that cannot take them. A generated agent asks the same way, `agent.ask_operator(text, free_text=True)`. `takes_words`, on an actor and on a generated agent, says beforehand whether it may ask for words, so a program can refuse its work at the start rather than be refused at the question.

- **A question can be named, so an agent that asks again never asks twice: `ask_operator(..., id="run-7-step-3")`.** An agent that replays its work after a restart asks again at the same step; when its book already holds a question by that id asking the same thing (the words, options, channel, person, label and context), nothing is sent, and the answer is returned, or waited for while the question is open. One that asks something else under the same id is refused with `QuestionIdError`, in `wactorz.errors`. Two calls naming one id at once make one question. Every question, permissions included, is now in the agent's book before it is sent, and sending it goes on when the call that asked is cancelled; one whose sending a stop or a crash cut short is sent when the agent starts, or asks it again. So a question reaches the person at least once, and twice under the same id if the agent stops between sending it and recording that it did. One answered in the Inbox before its message goes out is not sent, so no message offers a question already settled. `me.questions()[id]` reads a question back, the person's note included, and a generated agent has `agent.question(id)` for the same.

- **AG2 and LangChain calls are priced at Wactorz's own prices when the program gives none.** `record_reply` (AG2) and `CostCallback` (LangChain) priced only the models a program's own `prices` table named, and counted any other call at no cost, so it never reached `LLM_COST_LIMIT_USD`. A model the table does not name, or every model when there is no table, is now priced from the LiteLLM catalogue or Wactorz's built-in table; a table that names the model still wins. LangChain's calls are priced one by one, long-prompt tiers included; AG2 reports a whole run's tokens, which are priced at each model's base rate. The AG2 and LangGraph examples no longer keep price tables.

- **A decorated agent can call a model other than the system's, metered: `me.llm_for(provider, model)`.** It answers as `me.llm` does, and every call is charged to the agent and counts toward `LLM_COST_LIMIT_USD`, so a small model can classify each reading while the system stays on a large one. The key and endpoint come from the variables the system already reads for that provider, never from the call; `LLM_API_KEY` goes only to the system's own provider. A provider that cannot be built (unknown, no model named, no key, its extra missing, or on a node) raises `ProviderUnavailableError`, in `wactorz.errors`, with the reason, rather than falling back to the system's model.

- **A new mark, the WZ, everywhere Wactorz shows one.** The dashboard's header, the browser tab and the sign-in page show it; the installed app, the `.ico` and both Home Assistant add-ons show it on a dark rounded tile (a launcher that cuts its own shape gets a full square); the add-ons' store logo and the README show it with the name. A link to the documentation is now previewed with a card of the mark, the name and what Wactorz does. `scripts/gen_icons.py` draws every one of them from the mark's single definition.

- **A decorated function picks its avatar: `@wactorz.agent(avatar="monitor")`, or a dictionary of a kind and parts.** Every decorated function wore the same *f(x)* card unless its spawn config asked for another; a class could already choose with `AVATAR_KIND`. The avatar is checked when the decorator runs, so a mistake fails at import with an `AvatarError`, now in `wactorz.errors`. A spawn's own `avatar` still comes first.

- **Every agent has an avatar.** A small character stands for each agent on its overview card, in the chat's agent list, header and before each reply, on its Wiring box and details, on its notifications and in the Inbox. Its eyes show how the agent is doing: awake, starting, not heard from lately, stopped, or failed. The shipped agents and the catalogue's recipes each have a character of their own; an agent generated from code holds a small screen of `</>`, with its colour and a few parts from its name, and any other agent gets one made up from its name, the same after every restart. They are off until Settings → Avatars turns them on, for this browser, everywhere at once; it also chooses where they show, the disc behind them (purple by default, three more, any colour, or none), and whether the state shows as a dot on the avatar's corner, as the ring round the disc, or both; switched off, a place looks as it did. Overview cards now put the agent's name, node and state beside the avatar. For code that uses Wactorz: a class names a ready-made character with `AVATAR_KIND`, a spawn config may carry an `avatar` of a kind and parts, and the heartbeat, `GET /api/actors` and `GET /api/wiring` carry it as `avatar` (the library guide's *The agent's avatar*).

- **`wactorz.errors` holds every exception a library user can be handed, and the library guide's new *What to catch* says which call raises which.** `NoSystemError`, `ReplyError`, `NotFoundError`, `NoAnswerError` and the rest were raised from modules a program had no reason to know, and the guide named most of them only by the built-in they subclass. Each is still defined where it is raised, so existing imports keep working, and still subclasses that built-in, so `except LookupError` and the like keep catching what they did. A pipeline whose steps do not connect now raises `PipelineError`, a `ValueError` as before.

- **Every agent chat opens with an introduction.** The introduction sits above the conversation, with a description and examples when available. It is visible before the first message and after a restart.

### Changed

- **The `mcp` extra uses MCP Python SDK 2.3 or later within 2.x.** Upgrade with `pip install --upgrade 'wactorz[mcp]'`. The MCP server keeps its stdio command, tools, schemas and resources. Wactorz's environment variables and Google token files keep their format; SDK-level `MCP_*` settings and `.env` loading are no longer supported by the SDK. Google MCP calls use the SDK 2 HTTP and OAuth APIs and preserve structured results.

- **The `google` extra asks for `google-genai` 1.7.0 or later.** It asked for 1.0.0, but releases before 1.7.0 require a websockets older than Wactorz's own, so they could never be installed beside it. 1.7.0 is the earliest that can, and the Gemini provider's tests pass on it.

- **OpenAI's default model is `gpt-5.4-mini`, and Wactorz's own OpenAI prices are OpenAI's current ones.** It was `gpt-4o`, for `OpenAIProvider()` with no model named, and the OpenAI example in `.env.template`, the README and the docs. OpenAI shuts down the `gpt-4o` snapshots on 2027-01-14. `gpt-5.4-mini` has no shutdown announced and calls tools the way Wactorz asks for them. `gpt-6-luna`, which OpenAI suggests in place of `gpt-4o`, calls tools on Chat Completions only with reasoning turned off, which Wactorz does not ask for. The prices Wactorz uses when the LiteLLM price catalogue cannot be fetched are corrected:
  - The GPT-6 models had no price, so their calls never counted toward `LLM_COST_LIMIT_USD`.
  - `gpt-5.5`, `gpt-5.5-pro` and the `gpt-5.6` models were counted at `gpt-5`'s price, a fraction of theirs.
  - `gpt-4.1` and `gpt-4.1-mini` had no price.
  - `gpt-5-mini` and `gpt-5-nano` were counted about a tenth high.
  - A prompt over 272,000 tokens to a model that charges more for one (GPT-6, `gpt-5.6`, `gpt-5.5`, `gpt-5.4`) is now priced at that higher rate.
  - Rows for models OpenAI has shut down are gone.
  - The AG2 example prices `gpt-5.4-mini` too.

- **Gemini's default model is `gemini-3.5-flash-lite`**, for `GeminiProvider()` with no model named and for `LLM_PROVIDER=gemini` with `LLM_MODEL` explicitly empty. It was `gemini-2.5-flash`, which Google retires on 2026-12-01: from that day it answers requests for `gemini-2.5-flash` with `gemini-3.5-flash-lite`, at the same price, and requests for `gemini-2.5-pro` with `gemini-3.8-flash`, at that model's price. A setup that names `gemini-2.5-pro` keeps working but is counted at 2.5 Pro's price; name the model Google now serves to keep the cost Wactorz counts right. The models the provider and the reference list are Google's current ones, with their prices, and Wactorz's own prices for them, used when the LiteLLM catalogue cannot be fetched, now include them. `gemini-2.0-flash`, shut down by Google, is no longer listed, and the Pro and 3 Flash models are named by their real ids, `gemini-3.1-pro-preview` and `gemini-3-flash-preview`.

- **`wactorz.run`, `wactorz.serve`, `wactorz.pipeline` and `wactorz.system` are the real functions, with their full signatures and docstrings.** They were wrappers taking `*args, **kwargs`, so an editor offered no completions for their keyword arguments, and a type checker accepted a misspelled one (`monitor_prot=`) that then failed only when the script ran.

- **The Docker Hub guide names the image's version tags as they are published**: `waldiez/wactorz:v0.8.0` and `:v0.8.0-ultra`, with the `v`. It wrote them as `:<version>`, which reads as `:0.8.0`, a tag that does not exist.

### Fixed

- **An answer from the broker is one of the question's options, or answers nothing.** `ask_operator` returned whatever a frame on `agents/<id>/answer` named as the pick, of any length, and that is a topic any node, or on a broker with no node deployed any client, may write. An agent now takes only one of the options it offered, at that option's own place, and a frame naming anything else is ignored, the question staying open. The dashboard shows an answer, on its feed and by closing the question's card and buttons, only when it picks what the question offered, as the agent's book or, for a question with no book, its chat message says; one for a question it never saw asked is shown to nobody. A permission's closing ("No answer in time", "The server restarted first") still closes it everywhere, as the agent's book records it, and a frame claiming to close one that the book has not closed is shown to nobody. An answer's channel and user are cut to 128 characters.

- **A GitHub App installation token in its new, longer format is redacted from the log whole.** GitHub now issues installation tokens, the Actions `GITHUB_TOKEN` among them, as a `ghs_`-prefixed JWT of about 520 characters with dots, dashes and underscores. The log redaction recognised only the classic form, letters and digits up to 255 of them, so it masked the token up to its first dot and wrote the rest to the log. Both forms are now redacted whole. The repository's secret scan (`.gitleaks.toml`, read by the commit hook and `make lint-ci`) has a rule for the new form too: gitleaks' own rule finds one only when its first part is long enough.

- **A chat turn that fails over the REST interface is answered with the reason.** `POST /chat` let an error from the turn, a model provider's refusal among them, reach aiohttp, which answered a bare 500 ("Server got itself in trouble"). It now answers 502 with `{"error": "The turn failed: ...", "agent": ...}`, and logs the failure with its traceback.
- **An install that is given a namespace no longer goes on hearing the topics it heard without one.** Its connections to the broker keep their sessions across a restart, subscriptions included, and were named after the install alone, so an install that ran with no namespace and then with `WACTORZ_NAMESPACE` set resumed its old subscriptions beside the new ones: it heard another install's manifests on the same broker, and both mains could answer, and pay for, one model request. The namespace is now part of every connection's name, on main and on a node, so a session made under one namespace is never resumed under another. An install with no namespace keeps the names it had, and its sessions.

- **A namespaced install no longer takes another install's main for its own leftover.** Main has the same id in every install, so a second install with no namespace on the broker has its live manifest exactly where the namespaced install looks for its own from before, and the warning it gave suggested clearing it. Main's manifest now names its install (`install`): another install's is let be, this install's is reported as before, and one that names none, from an earlier release, is reported without the advice to clear it.

- **The manual agent downloads from the address it checked.** A manual's host was checked to resolve only to public addresses, then looked up again when connecting, so a name could answer with a public address for the check and a private one for the download. Each download, and each redirect, now connects to the checked address, on a connection of its own, and asks for the host by name, with TLS still verified against that name. Through a configured proxy the same holds: the proxy is asked for the checked address rather than the name, and the certificate is checked by the name inside its tunnel.

- **Persistent Home Assistant actuators reconnect after an outage.** A closed connection is detected even while no automation is firing, and readiness is cleared while reconnecting or stopping. MQTT-triggered automations resume after Home Assistant returns without restarting Wactorz. Failed or partially failed actuations no longer increase the completed count or publish a success record.

- **A spawn's `options` can no longer choose an agent's name, id, state folder or model.** A library agent spawned by its target, on main or on a node, was built with whatever its options said for `name`, `actor_id`, `persistence_dir` and `llm_provider`, in place of the values main had checked: a model-written spawn could build an agent named `main`, under main's id, keeping its state anywhere. A spawn whose options name one of them is now refused, saying which; decorated functions and classes are refused alike.

- **Promoting or clearing a model trial while another page reads it no longer logs browser 404s.** Trial reads identify the trial shown on the page and return an empty result if it has ended or changed.

- **Chat loads agent introductions together.** Switching threads after a server restart no longer makes requests for introductions from agents that have disappeared. Open threads update when their introduction becomes available. Failed or malformed responses preserve loaded text and retry with a bounded delay.
- **`wactorz.serve(pipelines_=...)` and `wactorz.run` refuse something that is not a pipeline by saying so.** They raised an `AttributeError` about a missing `name`; they now raise `NotAPipelineError`, a `TypeError` naming what was given, as `agents=` does with `NotAnAgentError`.

- **A deploy from a checkout stops, saying why, when the checkout's wheel cannot be built.** Deploying a node from a source tree builds a wheel of it to send. A build that failed made the deploy install the same version number from PyPI instead: other code, or none, sent with no word of it. A build that hung held the deploy for ever. The build now has a limit of 15 minutes, and a build that fails, runs past it, or makes no wheel of this version stops the deploy. The node's log says which, with pip's last lines when it failed, and the node keeps what it had.

- **Language-model calls cost what the provider charges for them, long prompts included.** This cost is what the dashboard shows and what `LLM_COST_LIMIT_USD` counts. Claude Haiku 5.5 counted as free whenever the LiteLLM price catalogue could not be fetched, and in the same case Claude Fable 5.2, Mythos 5.2, Opus 5.5, Sonnet 5 and Sonnet 5.5 were counted at older, higher prices. Models that charge more for a long prompt are now priced that way, from the catalogue and the built-in prices alike: Claude Haiku 5.5 above 100,000 prompt tokens, Gemini 2.5 Pro and 3.1 Pro above 200,000, and any other model the catalogue lists with such a price. These prompts were counted at the short-prompt price, Haiku 5.5's at a fifth of what it charges. `pricing_info` lists the long-prompt prices under `tiers`.

- **`GET /api/actors/{id}` answers for an agent that has just started.** In the seconds between an agent being registered and its first heartbeat, the route answered `404` for it, though `GET /api/actors` already listed it as starting. A chat opened on such an agent, right after a start or a restart, logged the error in the browser and showed no introduction until the thread was opened again. The route now answers with the agent as starting, and its introduction.

- **`python -m wactorz.broker_certificates` no longer warns that the module is already loaded**, which made it fail under `python -W error`. The server's own use of the broker files now lives in a module of its own, so the command compose and the add-on run before the broker starts is loaded only when it runs.

- **On Windows, Ctrl-Break stops Wactorz the way Ctrl-C does**, stopping the agents and saving their state, instead of ending the process on the spot. Unlike Ctrl-C, which reaches every program on the console, Ctrl-Break can be sent to Wactorz alone, so a supervisor or script on Windows can now ask it to shut down cleanly. This covers `wactorz`, not yet `wactorz-node`. The end-to-end suite (`make e2e`) uses it, and now runs on Windows.

- **A failed deploy shows the node's last log lines, or says why it cannot.** On a node set up with `sudo wactorz-node setup-local`, the node's account cannot read the system journal, so a deploy whose node never connected showed no log lines and gave no reason. `setup-local` now allows that account one read through sudo, the unit's last lines, beside the restart it already allowed: run it again on a node it set up before. A node deployed over passwordless sudo reads its journal through sudo too, and without it when sudo refuses. When no lines come back, the deploy says why and what to change. A node running a user unit now finds its lines on systems that keep no journal per user, as Raspberry Pi OS and Debian do by default.

- **Recorded readings stay readable when a field changes type, and late readings no longer make a file each.** A payload field that was a number in one hour and text in another made every read across those hours fail, so drift checks and shadow trial comparisons on that source stopped working. Such a field is now read as text in that window, every row kept, with a warning naming the field. A reading for an hour older than the newest one waiting was written straight away as a file of its own, so a backfill or a late burst left thousands of one-row files; it now waits with the others until its hour has a batch, a newer hour arrives, or the recorder's next flush.

- **A regressor's trial compares both versions on the same inputs.** Each side's `mae`, `rmse`, `bias` and `worst` were taken over the inputs that side answered, so a shadow that left the hard inputs unanswered was measured on the easy ones alone, could look the better of the two, and pass a promotion policy's margin. Both sides are now measured on the inputs both answered (`judged`), and what each left unanswered is still its `no_answer`.

- **Claude Haiku 5.5 and Claude Opus 5.5 are asked for no reasoning in a way they honour.** Haiku 5.5 was sent no `thinking`, which on it means thinking on, so a call with a small budget such as message routing could come back empty and send a message to the wrong place; it is now sent `thinking: {"type": "disabled"}`, and is given the effort a call asks for and no `temperature`. Opus 5.5 was sent `disabled`, which it refuses: like Claude Fable and Claude Mythos it cannot stop reasoning. A call that wants none of these three now asks for the lowest effort, `low`, rather than leaving the model at its default.

- **Claude Sonnet 5.5 answers.** With `LLM_MODEL=claude-sonnet-5-5`, every call failed with a 400: the model refuses `thinking: {"type": "disabled"}` and asks for `{"type": "between_tools"}` instead. The first such refusal is now retried with `between_tools`, and the model is asked that way for the rest of the process; a call site that asks for reasoning still gets it. A later model that refuses `disabled` the same way is handled too.

- **Asking main to spawn a catalogue agent by name starts it.** "spawn reachy mini", "start the anomaly detector" and other spellings of a recipe's name are handed to the catalog, the way `@catalog spawn reachy-mini` is, instead of main asking what code the new agent should run. A request with more in it reaches the model, whose prompt now lists the catalogue's recipes that are not running and how to have the catalog start one.

- **A Telegram or Discord bot that cannot log in no longer stops Wactorz.** A mistyped `TELEGRAM_BOT_TOKEN` or `DISCORD_BOT_TOKEN` made the bot's login fail at startup, and the failure took the dashboard, the REST API and every agent down with it. The bot now logs one error naming the setting to fix and stays off, and everything else keeps running. Any other failure of a bot running next to the dashboard (Telegram unreachable, say) stops that bot alone. A token that is only spaces counts as unset, so that channel is simply not started.

## [0.8.0] - 2026-11-15

Wactorz 0.8.0 closes the loop on models: readings are recorded with the time they happened, a model is trained, judged against labels and tried in the shadow of the one served, and a policy decides when it takes over. Two agents may now share a name on different hosts, addressed as `name@node`, and the dashboard gains a Wiring view, an Inbox and tabs that installed packages add. It requires Python 3.11 or later.

### Highlights

- **The model loop, end to end.** Readings are recorded as Parquet with their event time, and labelled from an operator's answers in a provenance graph. A model is trained inside the loop, judged against the labels, run as a shadow beside the version served, and promoted by its policy; drift on its readings can trigger retraining. The Models tab shows it all.
- **`name@node` addressing.** An agent keeps an id across restarts and moves, two hosts may each run an agent of the same name, and chat, the dashboard and every command take the full address.
- **See and answer what the agents are doing.** A Wiring tab (and `GET /api/wiring`) draws who publishes what and who reads it; an Inbox lists every question an agent is waiting on you for.
- **Packages extend the dashboard.** An installed package can add a tab with its own icon and settings, and it loads only when named in `WACTORZ_EXTENSIONS`.
- **For code that uses Wactorz.** The package is typed (`py.typed`), `wactorz.client` talks to a running server (provisional), and `WACTORZ_NAMESPACE` lets two installs share one broker.
- **Reachy Mini, still opt-in,** moves to SDK 1.12.0, with built-in help, clearer voice setup messages, and steadier audio and motors.
- **Installing on 0.8.** The guide has a Windows page, Installation has an Upgrading section, and the Windows start script works again.
- **Fixes** for a Windows crash that stopped Wactorz when an agent's packages were installed while it ran, stopping and restarting agents, file serving on Windows, routes and recording that waited on the disk, and many dashboard details.

### Before you upgrade

- **Wactorz now requires Python 3.11 or later; Python 3.10 is no longer supported.** Python 3.10 reached its end of life in October 2026. On 3.10, upgrade Python before you upgrade Wactorz: pip will not install this release there. Main and every edge node need 3.11 or later; the Docker images and Home Assistant add-ons already use a newer Python and need nothing. This also retires the Pillow 12.3 and filelock 4.0 advisories that had no fix on 3.10, so every locked install takes Pillow 13 and filelock 4.2.
- **opentelemetry-api 1.45.2** in the locked installs, which fixes slow parsing of a crafted `traceparent` header (GHSA-mf5v-w3w3-f6cg). It comes with the Anthropic SDK and the Reachy extra.
- **Redeploy every edge node** with `/deploy <node>`. Main and a node must run the same release series, so until a node is deployed again main sends it no new agents or migrations. Each node needs Python 3.11 or later too.
- **Packages that register agents, pipelines or extensions through entry points load only when named** in `WACTORZ_EXTENSIONS` (`*` loads everything installed, as before). A node reads its own list from `DEPLOY_<NODE>_EXTENSIONS` on main; under Home Assistant, set the `extensions` option. The full changelog's *Installed packages load only when named* has the details.
- **A wrong API key in a header is now throttled** like one on the sign-in form, and the right key from that address is refused while the lockout lasts, so update scripts that hold an old key.

### Changed

- **Reachy remains opt-in.** Its SDK is updated to 1.12.0 with upstream's secure Starlette requirements. General Greek entity-selection changes are deferred. Trusted recipe code refresh is opt-in and refuses dependency migrations until a fresh approved catalogue spawn.

- Reachy installation uses an opt-in strict recipe policy; other agents keep their existing best-effort startup and package approval controls.

- **The documentation covers installing and upgrading on 0.8.** The guide has a Windows page (Docker Compose, the Docker Hub image, pip, and frontend development), and Installation has an Upgrading section. The broker command it gives for a pip install now works with Mosquitto 2, published on loopback only. The Quickstart page's instructions for the Windows start script are consolidated into the Windows page, as its *Start script* section, and the separate page is gone.

- **The Windows launcher works on 0.8.** `scripts\start.bat` now only runs the `start.ps1` beside it and exits with its code. `start.ps1` uses the checkout it is in, and updates it only when given `-Update`; it no longer clones or pulls on its own. It requires Python 3.11 or later before it installs anything or starts Docker, and installs into the checkout's `.venv`, reused on later runs and never deleted for you. It asks for `MQTT_PASSWORD` when it is empty (Enter generates one, kept out of the output), asks for an API key only when the chosen `LLM_PROVIDER` needs one, starts the broker with the repository's authenticated Compose service, and prints the dashboard's real address, `http://localhost:8888` by default. Each failure stops with what to do. The *Start script* section of the Windows guide describes it.

- **A node's agents may use a pipeline's tick, a model's drift alarm and a trial's answers** under the node access
  list (`pipelines/#`, `models/+/drift`, `shadow/#`). A pipeline step or a drift agent placed on a node with its own
  broker account went unheard until now. `WACTORZ_NODE_TOPICS` now also refuses a filter that reaches `models/`,
  `pipelines/` or `shadow/`, or another install's tree (`other/agents/#`); `zigbee2mqtt/#` and the like are taken as
  before.

- **A wrong API key in a header is throttled like one on the sign-in form.** `X-API-Key` and `Authorization: Bearer` now spend
  the form's allowance per address: a growing wait, then 15 minutes locked out, answered `429` with `Retry-After`. While it
  lasts, the right key from that address is refused too, so check scripts holding an old key. `GET /login` no longer tests a
  header's key, and a key that is not ASCII is refused rather than answered with a 500.

- **Installed packages load only when named.** Extensions, agents and pipelines registered as
  entry points were loaded from anything installed, outside the safety check, and an agent's
  requirements install packages too. Now a package is loaded only when its distribution is in
  `WACTORZ_EXTENSIONS` (`WACTORZ_EXTENSIONS=wactorz-mlops,wactorz-tts`, or `*` for everything
  installed, as before). What Wactorz ships always loads, and so do targets in `WACTORZ_AGENTS`
  and `WACTORZ_PIPELINES`. A package left out is not imported, and is named once in the log, with
  the line to add, and on the Overview. **To upgrade:** if you rely on a package's entry points,
  add it to `WACTORZ_EXTENSIONS`; under Home Assistant, the `extensions` option. A node reads its
  own list: set `DEPLOY_<NODE>_EXTENSIONS` on main, or `extensions` on the add-on's deploy target,
  and run `/deploy` again.

### Added

- **The Wiring graph opens fitted to its frame, and can be zoomed and moved about.** It opens from its frame's
  corner, shown smaller when it is larger than the frame so the whole of it is seen, down to where its words can
  still be read, and is fitted again as agents come and go or the window changes size, though never under a box as
  it is moved. Its zoom stands over a corner of the frame: Zoom out, a slider, Zoom in, the percentage and Fit; the
  wheel, or a pinch on a trackpad, zooms about the pointer. The graph is moved about by a drag on its empty
  background, never out of sight, and a box can be put anywhere, left of and above where the graph began too. A
  view set by hand is kept in this browser for each grouping, whatever the graph becomes, until Fit or Reset
  layout, which is offered once a box was moved or the graph was zoomed or moved about. A box the keyboard gives
  the focus is brought into the frame. The choices above the graph are set apart by what they are about: how it is
  grouped, what is shown, and what can be done.
- **The Wiring graph centres its columns on each other.** A short column stands beside the middle of a long one
  instead of at its top, within its machine's band when grouped, so an agent sits level with what it publishes and
  reads and the lines between them run flatter. A box moved by hand stays where it was put.
- **The Wiring graph marks where each line starts and ends.** A line leaves a box at a filled dot and arrives at a
  ring, in the line's own colour, and a box's lines are spread along its side in the order of what they join, so
  they fan out instead of meeting at one point. Choosing a box lights its lines and the handles at both ends, in
  their own colours, while what it is not joined to steps back; pointing at a box, or moving the focus to it, lights
  its lines without choosing it.
- **A package's tab can have settings.** Its `Panel` declares them (`settings=(PanelSetting("temperature",
  "Temperature", kind="choice", choices=(("c", "°C"), ("f", "°F")), default="c"),)`: a switch, a choice among a few, or a
  number), and the dashboard draws them as a section of Settings named after the tab, at `#/settings/panel-<name>`. Each
  browser keeps its own values; the panel's script reads one with `host.setting(key)` and hears a change from another
  window with `host.onSetting(key, fn)`, both added within panel API version 1. A setting that cannot be drawn is left
  out and logged. The air-quality example uses one to show temperatures in °C or °F.

- **Two installs can share a broker.** `WACTORZ_NAMESPACE=dev` (the add-ons' `namespace` option) moves an install's
  own topics under one word of its own -- `dev/agents/...`, `dev/nodes/...` and the rest -- and the node access list
  with them, so another install on the same broker neither hears nor drives its agents and nodes. The world's topics
  (`sensors/`, `home/`, `custom/`, `schedule/`, `homeassistant/`) stay shared. Agent programs, panels and the dashboard
  keep writing topics bare. Main says in chat when another install shares its topics, and when one of its own nodes is
  on another namespace. Empty, the default, changes nothing. **After setting or changing it,** run `/deploy` for each
  node; retained topics from before are left on the broker.

- **Settings has sections, each at its own address, and the speaker in the header mutes.** `#/settings/budget`,
  `#/settings/tabs` and `#/settings/sound`; `#/settings` opens Budget, the spend limit, as it did. Each section says
  where its values are kept, beside its heading: in this browser, or on the server for everyone. Every setting is a
  row with its name, a line on what it does (read out with its control) and the control, on/off ones as switches.
  **Budget** shows the spend as a bar against the limit, amber from four fifths of it and red at it; the spend it
  shows is read again every half minute without redrawing the fields, so a limit being typed is no longer wiped
  out. An extension can add a section of its own (`af-register-settings`), and a link to it opens it once the
  extension has loaded. **Tabs** chooses which tabs the header
  and the phone's bar show in this browser: Overview, Chat, Inbox and Settings always do, while Feed, Wiring, Models,
  Devices and extension tabs can be hidden. A hidden tab still opens from a link to it; hiding is not access control.
  The view tabs can also be put in another order, by Move up and Move down buttons that work from the keyboard too, and
  the order is kept in this browser; the More sheet on a phone follows it. Settings stays last and the Devices link
  stays after the tabs, and "Default order" puts them back. That default now has Chat second, after Overview.
  **Sound** holds the beep, read-aloud, voice and ambient choices that were in the header's audio popover, and the voice
  list now says "Default voice" once the voices are in, rather than "loading voices…" for as long as none is chosen.
  The header's speaker is now a mute: one click silences the beep, read-aloud (a reply being read included) and the
  ambient track, and another brings back what Settings → Sound has chosen, without having changed it. It stays muted
  across a reload, turning a sound on in Settings → Sound ends it, and with no sound chosen at all the speaker opens
  Settings → Sound. Reset spend now asks in the dashboard's own dialog.
- **wactorz is typed for the code that uses it.** The package ships `py.typed`, so a type checker reads its
  annotations: every function in it says what it takes and returns, and `make verifytypes` scores the types it
  exports as a user's type checker reads them (100% complete; CI fails below that, or without the marker).
- **A model's readings are watched for drift, and a rule retrains on it.** The `drift` library agent
  (`@catalog spawn drift {"model": "imu-detector", "source": "sensors/imu", "scores": "anomalies/imu"}`)
  reads two windows of the model's recorded source through the loader on a cadence (`WACTORZ_DRIFT_CHECK_S`,
  ten minutes unless set): the last day, and what the served version was trained on when the trainer made
  it, else the day before. Over them it runs PSI and the two-sample KS test on every numeric column, and,
  when `scores` names a recorded source of the model's scores, the same on the scores and ADWIN over the day
  for the moment they changed, all in the standard library (`docs/design/drift.md`). A test over its
  threshold on a column raises an episode once: an `observation` in the provenance graph, a line on the
  feed, a message on `models/NAME/drift` with the observation's id, and the gauges `wactorz_model_drift` and
  `wactorz_model_drift_alarm`; it stays raised until the statistic comes back, a promotion starts the
  episodes afresh against the new version, and a restart reads them back. `GET /api/models/NAME/drift`
  lists the alarms. A rule on the topic closes the loop without a person: its `task` action sends the
  `trainer` the window and split it names and the alarm's `observation`, the run is joined `led_to` from
  it, and the policy decides the promotion. For that, a rule's payload value that is one placeholder is the
  trigger's value as it is (`"at": "{at}"` hands a number on) and placeholders are filled inside nested
  objects.
- **The model loop reads "now" from the data, not the machine's clock.** Where the loop needed
  now it read the wall clock, so a day of readings replayed in an hour fell outside the drift
  agent's "last day" and the trainer's "last week". Now each source has a now of its own
  (`wactorz.data.now_of`): the newest event time recorded for it, held back by a minute
  (`lateness_s`, an option of the agents that read it), and the wall clock while nothing is
  recorded for it, so a loop without a recorder behaves as before. The `drift` agent ends its
  current window there, the `trainer` ends its default window there, the promotion policy counts a
  trial's days as the event time its pairs cover (the trial's new `span`, in `GET /api/models/NAME/trial`),
  and a rule's cooldown counts the event time of the triggers it fires on. A replayed day is
  therefore a day however fast it is played, which is what the simulator needs
  (`docs/design/event-time.md`).
- **The provenance graph can be read.** `GET /api/provenance` lists its nodes by `kind`, `source`,
  `actor`, `status` and a window of event time, with the edges among them when asked, and
  `GET /api/provenance/{id}` is one node with its edges and, with `walk=down` or `walk=up`, everything
  that followed from it or that it followed from. A report of a run, the simulator's or a person's,
  reads the alarms, the retrains, the decisions and the moves, and which led to which, without
  reaching into main's database.
- **The air-quality example retrains on its own.** `examples/air_quality` now carries the loop's four
  library agents with their options set (`loop.py`), started with the system: `air-recorder` files the
  rooms' readings and the detector's scores apart, `air-drift` holds the last day against the healthy
  week the served version learned from, `air-trainer` fits the model as a recipe (`recipe.py`) on the
  recorded readings and sets the shadow when it is no worse, and `air-retrain` is the baseline rule of
  `docs/design/drift.md`, firing the trainer at the moment an alarm on the scores names, once a day.
  `python -m air_quality.publish --week` plays the healthy week first, so the recorder holds the
  reference; `train.py` stores the week as the version's `window`. It is the first scenario the
  simulator scores the baseline on.
- **The model loop reports to Prometheus.** `wactorz_model_score{model,side,metric}` and
  `wactorz_model_shadow_agreement{model}` are set at every check of every shadow trial under way, with or
  without a policy, and dropped when it ends; `wactorz_model_train_seconds{model}` and
  `wactorz_model_train_runs_total{model,outcome}` by the trainer; the drift gauges above by the `drift`
  agent.
- **A Wiring tab on the dashboard.** `#/wiring` draws `GET /api/wiring`: the agents and the topics between them, left to
  right as the data flows, with the topics fed from outside grouped by root, what a model on trial publishes dashed,
  a reader missing a field in red with the fields named on its box, and an Operator box joined to each agent waiting
  on an answer. A topic no agent reads says so on its box, or says that the dashboard reads it. The warnings are
  counted above it, each a button that shows only the topics with that warning and
  what is joined to them. It groups by machine or not, hides or shows outside sources and the system's own agents
  (hidden at first), and shows a list in place of the graph, which is what a phone shows. Choosing a box says what it
  publishes, reads and serves, the fields a topic carries and the last payload seen on it, and each warning as a
  sentence. A box can be dragged where it reads best, or moved with Alt and an arrow key; it stays there in this
  browser, across reloads and for each grouping, until Reset layout. It reads the wiring again when agents come or go,
  a model's pointer moves or an agent's questions change, every half minute while it shows, and on Refresh; a read
  that fails keeps what was shown and says it is stale.

- **`GET /api/wiring`: who publishes what, who reads it, and where the data stops.** The agents and the topics between
  them, from main's topic registry: each topic's producers and readers, the fields of the last payload seen on it with
  the payload and when it came, the topics fed from outside the system grouped by root, the models each agent serves
  with where their pointers stand, and what each agent has asked a person. It warns of a topic nobody reads (what
  the dashboard reads itself, such as Home Assistant's state changes for its feed or a panel's topics, is marked
  `dashboard` and is not one), a subscription nothing publishes outside the world's roots, and a field an agent declares it reads that its topic does
  not carry, including a topic a sensor or a bridge feeds: main now keeps the last payload on each topic under
  `sensors/`, `custom/` and `agents/+/data/` that an agent reads and none publishes. What an agent sends with
  `Actor.publish` is recorded on its contract too, as a generated agent's publishes are, so a topic it never declared
  is still shown as its, and an `Actor` subclass that declares `SUBSCRIBES` or `PUBLISHES` and publishes no manifest
  of its own now announces those, so it is in the registry at all. What a model on trial publishes, under `shadow/`, is
  marked `shadow` and is no warning. An agent's manifest names the models it serves (`models`), and every recorded
  sample says when it came (`at`). `503` with no actor system in the process.

- **A household-energy example.** `examples/household_energy/` finds each run of an appliance in one power meter's
  readings, names the appliance with a small classifier, and asks a person in the Inbox whether it was right; the answers
  become labels, and a second version that also looks at how long a run lasted is judged against them with
  `wactorz-artifacts judge appliances:2 --kind classifier --field appliance`. Its Energy tab shows the meter with each
  run marked, and ships its own icon.

- **A package's dashboard tab can bring its own icon.** `Panel(icon=Path(__file__).parent / "icon.svg")` ships an SVG
  drawn on the dashboard's 24 by 24 grid, beside naming one of the dashboard's icons as before. The page keeps only its
  shapes, as for any icon an extension registers; a file it cannot use leaves the tab on the default icon, with the
  reason in the log. `/api/config` sends the file's text as the panel's `icon_svg`.

- **A classifier and a regressor are judged against the labels too.** `wactorz-artifacts judge meter:2 --kind
  classifier --field appliance` judges a model by the class in that field of its output against the label's value:
  accuracy with its interval, precision, recall and F1 per class, their macro and weighted means, and the confusion of
  labels against answers, with an input it gave no class for counted wrong and shown as no answer. `--kind regressor
  --field co2_in_15m` holds the number in that field against the label's value: the mean absolute error, the RMS
  error, the bias and the worst error, and which side was nearer the truth more often, with a sign test; labels that
  are not numbers are left out and counted. The Models tab's trial card shows each kind's figures, and `GET
  /api/models/NAME/trial` returns them. Chat's `/artifacts judge` still sets a detector. A promotion policy compares a
  classifier on `macro_f1`, `weighted_f1` or `accuracy` and a regressor on `mae` or `rmse` (less is better), with
  the sign test for a regressor's significance; a policy that names no metric uses the main one of the trial's kind
  (`f1`, `macro_f1`, `mae`), and one the kind does not report is never met, saying which it does.
- **A model's policy says when its shadow becomes the version served.** `wactorz-artifacts policy NAME --metric f1
  --margin 0.02 --min-days 1 --min-labelled 100 --significant --manual` (`/artifacts policy NAME margin=0.02` in chat,
  `PUT /api/models/NAME/policy` from the dashboard's API) sets what a trial must show before the shadow may become
  active: the shadow's figure on the metric beating the active version's by the margin, over at least that many days
  and labelled inputs, with McNemar's test saying the difference is not chance. The policy is about the name, not a
  version, so it holds across retrains, and lives in the store's index beside the pointers. While a shadow is set,
  main holds the trial against the policy every few minutes; when every term is met it writes a `decision` node and,
  with `--automatic`, promotes as `policy` with the figures in the move's reason, or, by default, asks on the
  dashboard (Promote, Clear the shadow, Keep trying), whose answer promotes or clears as `operator`. A trial that
  falls short is left running, a verdict that changes is said on the feed, and a policy set anew is decided afresh.
  `WACTORZ_POLICY_CHECK_S` sets the cadence (ten minutes unless set). `GET /api/models/NAME/trial` and the
  Models tab's trial card show each term met or short, and what main will do. `docs/design/promotion-policy.md`
  records the decision.

- **A model is trained inside the loop, and the version it makes says what it learned from.** The `trainer`
  library agent (`@catalog spawn trainer {"recipe": "examples/imu_anomaly/recipe.py", "model": "imu-detector",
  "source": "sensors/imu", "metric": "f1", "margin": 0.02}`) runs your recipe, a module with
  `train(frame, settings)` and `score(model, frame)`, on a window of recorded readings when it is sent a task
  (`{"since": ..., "until": ..., "split": {...}, "reason": "..."}`) from chat, a rule or another agent; the
  default window is the last week with its last fifth held out, and `split` may be a cut at one moment, forward
  folds or segments held out, none of which shuffles rows. The fit runs in a child process with a timeout and a
  memory limit, so a recipe that hangs or grows is stopped without touching main. The version is stored with the
  recipe's hash, the seed and settings, the window, the split's manifest, the figures on the held-out rows and
  the version served scored on the same rows, and the `data` windows the retention sweep keeps; it inherits what
  the previous version is judged on. The pointer the run is for, `shadow` unless said, moves only when the new
  version beats the one served by the margin, with the figures in the move's reason; one that falls short is
  stored and not moved, and the feed says by how much. Each run is an `action` in the provenance graph and each
  version a `model` node, joined `produced` from the run, `trained` from every label the window held and
  `led_to` the move it made; a run that failed is a failed action with its reason. A shadow trial's outcome now
  reaches the model node of the version it tried. `wactorz-train run RECIPE --model NAME --source SOURCE
  --metric f1 [--split time:AT] [--set shadow]` does the same from a terminal, writing the graph when the state
  directory holds main's database, and `wactorz-train check RECIPE` says what a recipe defines.
  `docs/design/train-step.md` records the decision, and `docs/design/promotion-policy.md` the one it leaves to
  the next step: when a version on trial becomes the one served.

- **An agent reads what was said of the model version it serves.** `me.artifacts[key]["metadata"]` (and
  `agent.artifacts` in a program) holds the version's `--meta` values, on main and on a node alike, so a detector's
  threshold or a calibration constant can be kept with the version it belongs to; a shadow pass sees the version on
  trial's. `wactorz-artifacts add` refuses more than 64 KiB of metadata, since it travels with every spawn that names
  the version. A pointer moved between two versions that hold the same bytes now swaps the agents following it too,
  on main and on nodes, so they serve the new version's number and metadata.
- **Charts zoom, mark what matters, and draw as points or lines.** Every chart's axes now label round values and
  round local times, with faint gridlines, worked out again for a window zoomed into. The Models tab's trial charts and the
  Overview's history charts offer Line, Points and Joined (a mostly empty chart starts as points), and zoom: drag across
  a plot, or use the + / − / Reset buttons from a keyboard or on a phone; a double click goes back. A chart can also
  show thresholds, shaded bands of time and marked points, each named in its legend. A package's tab gets the same
  chart through `host.chart(series, options)`, which can ask the server for finer buckets of a window zoomed into.
- **A model version says what it is judged on, and a shadow trial is judged by it.** `wactorz-artifacts add ...
  --positive fault` (or `judge NAME:V --positive fault` for a version already stored, `/artifacts judge` in chat)
  names the label values that count as what the model should flag. A trial then holds each side's answers against the
  labels without being asked, each input against the labels of its own source unless `--label-source` names one, and
  shows precision, recall, F1, the false-positive rate, false alarms per day, the faults caught and how soon, and the
  Matthews correlation, each rate with its 95% interval, and whether the shadow is really better than the active
  version or the difference could be chance (McNemar's test). They are in the Models tab's trial card, which also
  says how to judge a model nothing says it of, in `GET /api/models/{name}/trial`, and in the outcome written when a
  trial ends; the versions table says what each version is judged on. A version stored without it takes the previous
  version's. `?positive=` judges a trial as asked, and `?source=` alone now replaces the declared source rather than
  needing `positive` beside it.
- **A package can add a tab to the dashboard.** An extension's optional `panel()` names an ES module
  in its package; the dashboard loads it when the tab opens and calls `mount(root, host)`, where
  `host` (version 1) reads and moves the tab's own place in the address, asks the server, listens to
  topics the panel declares and shows notices. A tab is offered only for an extension that loaded,
  which for a package means one named in `WACTORZ_EXTENSIONS`; on a phone it is in the More sheet.
  docs/extensions.md says how.

- **`wactorz.client`, a Python client for a running server (provisional).** Talks to the monitor's
  REST API and `/ws` from outside it: `Client.from_env()` reads `WACTORZ_URL` and `WACTORZ_API_KEY`,
  `chat.send()` follows a turn to its end with attachments, `files` stores and reads files,
  `questions` reads and answers the Inbox,
  `events()` keeps one socket connected and says what it missed, and `request()` reaches any route.
  Chat frames now carry `turn_id`, and every turn closes with a `turn_end` frame.
- **Recorded readings can be let go after a while, except what a model learned from.**
  `WACTORZ_DATA_RETENTION_DAYS` makes main remove hours of readings older than that from its
  data directory, a few times a day, keeping any hour a stored model says it was trained on
  (`data` windows in the version's metadata, which the train step writes); unset, everything
  is kept, as before. `wactorz-data sweep --days N --dry-run` says what a retention would
  remove, and without `--dry-run` removes it. `GET /api/data` and `wactorz-data sources` now
  say what each source holds, its hours, files and bytes and its first and last hour, and
  the retention in force; `GET /api/data/{source}/series` gives one column over a window in
  buckets, for a chart.
- **Readings are recorded as Parquet, where they are seen, and read back as frames.** A new
  `recorder` library agent in the catalogue (`@catalog spawn recorder {"topics": [...]}`, or a
  `module` spawn with `target: wactorz.agents.recorder_agent:RecorderAgent` on a node) keeps
  every reading of its topics as a row of its source, the payload's `device` or `source` or the
  topic, under the state directory's `data/<source>/<yyyy>/<mm>/<dd>/<hh>.parquet`, in event
  time with the arrival beside it. A node ships each closed file to main over the blob path and
  keeps its copy until main has answered and a week has passed. `wactorz.data` reads a window
  back as an Arrow frame and cuts it into segments (by gap, label, column or length), splits it
  without shuffling (`time_split`, `rolling_origin`, `leave_k_out`, each with a manifest a
  trainer stores), joins the effective labels, profiles it and exports it. `wactorz-data
  sources|profile|export` and `GET /api/data` and `/api/data/{source}/profile` show what was
  recorded. All of it needs the `data` extra (pyarrow). See `docs/design/data-storage.md`.
- **A reading keeps when it happened apart from when it arrived.** The collector files each
  row under the payload's event time (`ts`, then `timestamp`), and the readings table gains
  `arrived` and `time_source` by a migration; rows written before read as before. A stream
  window asked with `event_time=True` orders and trims by what the payloads say, ending at
  the newest entry, for a replay or a source on its own clock.
- **Swaps and shadow pairs name the agent's id**, beside its name, so a record outlives a rename
  and two agents of one name are told apart.
- **A model's shadow trial on its page.** While a shadow is set, the Models tab shows what the trial
  shows so far: how often the two versions agreed, what each flagged, the tried version's errors,
  each side's latency and, when outputs carry one, their scores, as figures and as charts over the
  trial, with a gap where no input came (`GET /api/models/{name}/trial/series`). It says so when
  there are no pairs yet, or why they cannot be read, and a Refresh button reads them again. Below,
  Past trials lists how earlier trials ended and what they showed.
- **An Inbox for what the agents wait on you for.** A new tab, `#/inbox`, lists every question still
  open, from main and from nodes, whatever channel it went to, with who asked and a link to their
  thread; `#/inbox/answered` lists the newest answered, with the pick, where it was made and the
  note. A question is answered from its card, with an optional note, and a refusal is said on the
  card. The tab counts what waits, in the header and in the phone's bar, and follows the agents'
  books live. The installer's question about a package and main's about running
  model-written code are there too, kept across a reload, and still take their answer only from the
  dashboard. A question an agent sends with `notify_user` alone keeps no book, so it
  stays a toast and a thread message. On a phone the bar is now Overview, Chat, Inbox, Devices and
  More, with Feed and Models under More.
- **An agent can say why it asks.** `ask_operator(..., context="...")`, and `context` on a rule's
  `ask_operator` action, where it may name trigger fields. It is kept in the question book and shown
  on the Inbox's card; chat channels are sent the question alone.

- **Where the model loop's data lives is decided, before it is built.** `docs/design/data-storage.md`
  records that readings from streams are recorded as Parquet files under the state directory, one
  file per source and hour, by a recorder that runs on main or on a node, with a node shipping each
  closed file to main over the blob path; that shadow pairs and serving logs are written the same
  way under their own prefixes; that SQLite keeps what is small and transactional, labels, the
  graph, questions, pointer moves, and a short live window of readings for the dashboard; that one
  loader, `wactorz.data`, reads frames, cuts them into segments, makes time-based and leave-k-out
  splits that never shuffle, joins the effective labels and profiles a source; that pyarrow is the
  data package's one dependency, as the `data` extra, with no DuckDB; and what was decided against.
- **A model's shadow version runs beside the one served, and the trial is compared and kept.**
  A function agent serving a model by its bare name takes the version the `shadow` pointer
  names as soon as it is set, from the Models tab, chat or `train.py --set shadow`: after
  each reading is answered with the active version, the same function runs once more with
  the shadow version, publishing under `shadow/` and never writing the agent's state, and
  the two answers are kept as a pair. A pass is skipped, never queued, while the last one
  runs, so a trial never slows what is served. `GET /api/models/{name}/trial` shows how
  often the two agree, how their scores differ, their latencies, and, given a source and
  which label values count as positive, each side's precision and recall against the labels.
  Clearing or promoting the shadow ends the trial, records its outcome in the provenance
  graph (`GET /api/models/{name}/trials`) and says what it showed on the feed. Pairs are
  Parquet files under the state directory's `data/shadow/<model>`, the layout
  `docs/design/data-storage.md` decided, written by the new `wactorz.data` package; the
  `data` extra now carries pyarrow for it. Function agents on main only in this step; a
  program written from chat, and an agent on a node, run no shadow yet.
- **A library agent the system started follows a moved pointer too.** The hot swap now finds
  the agents on main among those running, not only among those main spawned, so an agent
  brought by `WACTORZ_AGENTS` or `wactorz.run(agents=...)` swaps its model when its
  pointer moves.
- **A Models tab on the dashboard.** It lists every stored model, saying which serves
  a version, which is trying one beside it and which has none active, and opens one at
  `#/models/<name>`: its versions along a line with the active, the shadow and the
  previous active marked in words and colour, a table of versions with what was said of
  each, and the history of its pointer moves, each with who made it and why. From there
  a version is tried as shadow, the shadow promoted or cleared, and the active rolled
  back to the version it replaced, each after a question that takes an optional reason.
  A pointer moved anywhere else, by the CLI, chat or an agent, shows there within
  seconds. On a phone it is in the More sheet. Making a version active directly stays with the CLI and chat.
- **Agents written from chat know how to label.** Main's and the planner's prompts now say
  what `label=` on `ask_operator` does and when to use it, and that an agent on main can
  write a label itself with `agent.label(source, value, start=...)`, so a generated agent
  asks about a source in a way that trains the next model rather than only reporting.
- **How two agents can share a name is decided, before it is built.** `docs/design/agent-identity.md` records the following. A name is unique per node, and `name@node` is the full address, with a bare name working while it is unique. An agent's id is minted at spawn and kept across restarts and moves. An ambiguous bare name is answered with a question, never guessed. Tasks are routed by node. A spawn says whether it moves an agent or adds a second one. An optional `WACTORZ_NAMESPACE` puts an install's own control topics under a prefix, while the world topics stay shared. An upgrade changes nothing that is configured. The record also lists what was decided against. Nothing changes until it is built.
- **An operator's answer can become a label, and labels live in a provenance graph.** `ask_operator(..., label={"source": "sensors/ahu-1", "start": ts, "values": {"Maintenance": "maintenance", "Real problem": "fault"}})` makes the answer a record that the source was doing something from `start` (to `end`, open when unsaid), in event time; an option the spec leaves out, such as "Not sure", makes none, and a spec that cannot be used is refused before the question is sent. The agent keeps the spec in its question book, and main writes the label once the book says the question was answered, for an agent on main or on a node; it takes a book only from where its agent is, as it takes a manifest, so a node cannot answer for another node's agent. A later label on the same source supersedes an earlier one wherever their windows overlap, without editing it: the earlier one is kept, `partly_superseded` or `superseded`, and what held when is the newest label at each moment. A label from an answer the dashboard sent is marked verified; one heard on the broker, where anything can publish an answer, is not. An agent on main can write its own with `agent.label(source, value, start=...)`, and a rule with the new `label` action, from when its trigger says it happened. `GET /api/labels` lists labels by source and event-time window, and `GET /api/labels/effective` resolves a source into what held when. Labels are nodes of a new provenance graph in main's database, two tables of nodes and of edges from cause to effect, which the rest of the model loop will record its decisions and actions in; the database migrates to it at start. See `docs/design/labels-and-provenance.md`.

- **Event time, labels and the provenance graph are decided, before they are built.** `docs/design/event-time.md` records that the model loop reads when a thing happened, as the payload says (`ts`, then `timestamp`, then the arrival time marked as such), rather than when the message arrived; that clocks far in the future are reported rather than trusted; that "now" is per source; and what the collector and `StreamWindow` change for it. `docs/design/labels-and-provenance.md` records that a label covers a period of a source; that an answer becomes one when its question says how; that a later answer supersedes an earlier one over their overlap without editing it; that labels, questions, decisions, actions, model versions and outcomes are nodes of one graph in main's database, joined from cause to effect; that an overridden answer produces a plan for review rather than undoing what followed; who may write the graph; and what was decided against. The rest of the model loop builds on both; nothing changes until it is built.

- **Reachy now has built-in, topic-aware help.** Typed or spoken requests such as `help`,
  `what can you do?`, and `how do I use the camera?` return commands and keywords without
  an LLM call or robot connection. Focused guides cover movement, voice, camera, connection,
  volume, and Wactorz/Home Assistant.
- **Reachy says what voice input is missing before it listens.** Without a Deepgram key, or with the chosen recognizer not installed, `start conversation` and `listen and ask Wactorz` now refuse with the fix instead of failing after someone has spoken. A conversation that ends by itself (nobody spoke, repeated failures) says why in chat. New guides in `docs/reachy/` for users, developers and demonstrators, and `scripts/reachy_sim_check.py` runs the agent against the SDK's simulated robot.

- **The IMU example trains versions you can compare, and asks about what it finds.**
  `train.py --seed --samples` stores each version with how it did on the same held-out
  readings (`caught`, `false_alarms`), and `--set active` or `--set shadow` points at it;
  the agent serves the active one. A new `triage` agent asks on the dashboard whether a
  strong jolt was maintenance or a real problem, and with main running the answer is kept
  as a label of the device (`GET /api/labels`). `publish_imu.py` uses the broker settings
  and credentials Wactorz itself is configured with, so it reaches a broker with a password,
  and each reading carries its device and time.

- **A model keeps the history of its pointers.** Every move of `active` or `shadow` is
  recorded with who made it, why, and from which version to which, whether it was made on
  the dashboard, in chat or with `wactorz-artifacts`; `GET /api/models/{name}/moves` lists
  them, newest first. A clear says who cleared it and why, and a shadow ended by a
  promotion is recorded as part of it. Each change is journalled beside the store's index
  as it is made, and kept in the provenance graph in main's database once main has read
  it; the store's index format does not change. Both moves are listed when one follows
  another within seconds, as when a shadow is set and promoted at once, and so is a change
  made while main was down. Clearing a pointer takes a reason: `DELETE
  /api/models/{name}/shadow` with `{"reason": "..."}`, `/artifacts clear active|shadow <name>
  [reason]` in chat, `wactorz-artifacts clear --reason` and the Models tab's question.
- **A running agent follows its model's pointer, without a restart.** An agent whose
  spawn named a model by its bare name, or as `NAME:active` or `NAME:shadow`, serves the
  version that pointer moves to as soon as it has loaded: promote, roll back, point at a
  new version from `train.py --set active`, the dashboard or chat, and every agent that
  follows the pointer, on main or on a node, swaps in place. The old version is served
  until the new one is in memory, and one that will not load leaves the agent as it was,
  with the reason on the feed. An agent that named a version is left alone, and a
  pointer cleared moves nobody. Generated code that keeps what it loaded in `agent.state`
  can define `async def on_model(agent, key, model)` to take the new one; code that calls
  `await agent.load_model(key)` as it goes, like the IMU example's function, needs
  nothing. Each swap that landed is an `action` in the provenance graph, joined to the
  move that caused it, and one line on the feed. A node takes the new version only from
  a command main signed; the version is fetched the way the first was.
- **An agent can be named by its full address, `name@node`.** `@counter@pi-kitchen` in
  chat or the terminal, `send_to("counter@pi-kitchen", ...)`, `delegate_task`,
  `POST /api/chat`, `POST /api/reset` and `/agents restart|stop|delete`, `/start` and
  `/migrate` all take one; main is the node `main` (or `local`). A bare name works as
  before while one agent has it. When agents on more than one node report the same name,
  nothing is sent to either: a person is told the addresses (the dashboard offers them
  as buttons, and the one pressed is sent the message), and a program is refused with
  them (`409` from the REST routes). A task for an agent on a node goes on that
  node's own topic, `agents/at/<node>/<name>/task`, so the full address reaches that
  agent alone, from main or from an agent on another node (which learns where agents
  run from their retained manifests). A node says it takes tasks there with
  `"tasks_by_node": true` in its manifest; one from before that is still sent tasks by
  name, which every node running the name hears, so while another node runs the name a
  task for it is refused until it is deployed again. An agent whose manifest names no
  node, as main's own and those on older nodes do, is still sent tasks by name from a
  node. A reset of a name kept in more than one place is refused,
  since what it clears is kept by name. An address naming a node the agent is not on is
  refused rather than taken as the bare name. `@` is no longer allowed in the name of a
  new agent or a new node; an agent that already has one keeps it and is still reached
  by its whole name.
- **Two agents may share a name, one per host.** A spawn naming a node where the name
  does not run, while it runs on another host, says what it means: `"replace": true`
  moves the agent there, keeping its id, and `"alongside": true` runs a second agent of
  the name there, under an id of its own. One that says neither spawns nothing, and the
  chat says both; before, a spawn onto a node left the first agent running where it was
  and started another. `/agents copy <agent> <node>` runs a second one from chat, from the
  first one's config and with none of its state. A spawn, move or copy onto a host that
  already runs the name is refused, and so is a second agent of a name on a node from
  before ids were kept, which would give it the first one's id. A move whose spawn is
  refused puts the agent back where it was. `/agents restart|stop|delete`, `/start`,
  `/migrate`, `/agents copy`, a `<delete>` block and a delete from the dashboard each act
  on the one agent named, by its address; a bare name kept on more than one host acts on
  none and says the addresses. Main keeps each one's manifest, so `/agents` lists both.
  On the dashboard, the `@mention` suggestions offer each by its address, a message typed
  in one's thread goes to that one, and a turn, a streaming reply and the "is working"
  row each follow the agent's id, so a reply from the other one of the name neither ends
  the turn nor joins it.
  Main's spawn registry keeps each agent by its id: the
  registry by name is read once on upgrade, every agent keeping its id, and left as it
  was. A reset of a name kept in more than one place is still refused.

### Changed

- **An agent's card says which node it runs on, and two agents may share a name on the dashboard.**
  A card for an agent on a node reads "on <node>", and follows it when it moves. A second
  agent with a name already shown gets a card of its own, each called `name@node`, rather
  than replacing the first. The dashboard is ready for it, and the server lets two agents
  share a name, one per host (see Added). A heartbeat that changes an agent's state now shows on its card
  at once. The chat's agent picker no longer comes up blank when the agent you were talking
  to is not in the list. After a voice turn moves the chat to the agent spoken to (a
  robot), a reply the server does not name is credited to that agent in the notices and
  the activity feed too, not only in the chat.

- **A message sent while an agent is still answering waits its turn instead of being blocked.**
  It shows in the thread at once, marked "Waiting to send", and goes when the reply ends,
  one at a time and in order. One written while the dashboard's connection to the server is
  down, or that could not go out because it dropped, is kept the same way and goes once the
  connection is back; a broker outage alone holds nothing back, since main answers without
  it. Send and Enter both work during a turn; Stop shows while one is under way.

- **The Reachy documentation now starts with a beginner path.** Wireless and Lite setup,
  first-run installation, connection checks, first commands, and recovery steps are presented
  before the advanced MQTT, media, and motion reference. It says what to expect before
  starting, which systems Reachy works on and what each supports, how to prepare Linux,
  what the chat shows during a first install and what each outcome means, how to add voice
  input, and what to do about the common problems. It also corrects two claims: an edited
  `.env` needs Wactorz restarted, not just the agent; and streaming voice input handles
  English and Greek together by default. Reachy is not supported in the Docker image or the
  Home Assistant add-ons, whose images cannot install the robot SDK.
- **The Reachy template now includes its Deepgram setup.** A copied `.env` names the required
  API-key variable, Nova-3 bilingual English/Greek settings, streaming controls, and a local
  faster-whisper alternative without including any credential.
- **Reachy distinguishes working audio from failed motor commands.** A movement-task timeout now
  directs the user to reconnect instead of implying the robot is offline, animation presets say
  when they are only saved for later, and health reports whether its live motor-fault monitor is
  actually connected. “Overheating status” now reaches Reachy's local health check.
- **Reachy understands natural volume adjustments locally.** “Raise,” “increase,” “lower,” and
  “decrease” volume or voice wording now controls the robot speaker without falling through to
  the general chat agent.
- **The README now has a maker-first onboarding path.** It states the intended audience,
  removes product comparisons, and gives a Docker Compose quick start that includes the
  broker password required by current releases.
- **Reachy routes framework, health, and Home Assistant questions more reliably.** Questions about
  running Wactorz agents now bypass smart-home planning, natural connection-health wording reads
  live robot diagnostics, and device-state questions use Home Assistant's information path rather
  than an actuator. Reachy no longer claims to perform gestures with hands or arms it does not have,
  and dashboard-formatted answers are cleaned before speech.
- **Reachy's network media failures recover locally.** A dropped WebRTC microphone or speaker link
  gets one bounded reconnect-and-retry with a cooldown. Empty Deepgram results no longer trigger a
  second language request, Home Assistant status tables are reduced to their answer for speech,
  repeated verified unknown device requests use a short-lived negative cache, and health replies
  use conversational wording.
- **Long Reachy speech is no longer canceled at the generated-agent timeout.** A catalogue
  recipe can now declare its own `task_timeout_s`, and Reachy's allows for real-time playback
  while staying below the dashboard gateway's own deadline. Every other agent keeps the default
  limit.
- **Structured agent delegations remain structured end to end.** Dictionary payloads such as a
  weather city are no longer converted into JSON text before local or remote dispatch, preventing
  an agent from silently falling back to its default input.
- **Reachy's lifecycle messages are concise and actionable.** The startup log collapses
  connection, audio, and ambient-motion details into one ready message with the next voice
  action. Setup-only internals now stay in debug logs; a failed connection names the recovery
  action first.

- **Reachy voice input uses Deepgram Nova-3 by default on the experimental test branch.** Voice
  conversations stream Reachy's WebRTC microphone while local VAD guards speech onset, motor
  noise, cancellation, and timeouts; Deepgram endpointing closes a turn sooner and interim text is
  published as it arrives. A broken stream falls back to prerecorded transcription of the same
  captured audio. Set `DEEPGRAM_API_KEY` before using `ask_voice` or a conversation. Local
  `faster-whisper`, Whisper, and OpenAI transcription remain available through
  `REACHY_STT_BACKEND`.
- **Reachy's bilingual voice-control path is safer and more responsive.** Nova-3 streaming uses
  multilingual English/Greek recognition, explicitly flushes a locally-ended turn before closing
  the socket, and keeps prerecorded recognition as a same-audio fallback. A low-confidence
  multilingual result gets one Greek retry using the same recording, while confident English stays
  on the fast single-pass path.
  Raw delegation blocks are removed from durable conversation history, and an unrelated voice turn
  cannot replay an older Home Assistant action. Conversation state antenna cues can be enabled
  independently from continuous listening motion, which remains opt-in because servo noise can
  reach the live microphone.

- **An agent keeps an id of its own, across restarts and moves, and its chat history follows the id.**
  A new agent is given an id when it is first spawned, kept in main's spawn registry; a restart,
  a `replace` or a move to another node keeps it, and a node runs the agent under it. Deleting an
  agent and spawning one of the same name makes a new agent, whose history starts empty. Main's
  own agents, and every agent spawned before this, keep the id derived from their name, so an
  upgrade changes nothing: registry entries and stored chat turns read back with the id they
  already had. Chat history is kept by that id (`GET /api/chats?agent_id=`; `?agent=` still
  returns every agent that went by the name), and the dashboard's WebSocket frames carry it,
  with a `turn` frame naming the agent a turn reached. The dashboard keeps its chat threads by
  that id: two agents of one name have a thread each, the chat list and the target picker name
  them `name@node`, and a message whose `@mention` reaches another agent moves to that agent's
  thread, the view with it. The chat's address names the agent (`#/chat/<name>`, and
  `#/chat/<name>@<node>` where the name is shared, which the open conversation's header and
  address follow as another agent of its name comes or goes; a shared name alone opens
  neither and links both); the browser remembers the open conversation by id. A node says in its manifest that it
  honours the id (`actor_ids`); one deployed before this gives a new agent the id derived from
  its name, and main refuses to move an agent with an id of its own there until the node is
  deployed again. One restored onto such a node before its manifest arrived, as at a restart,
  runs there under the derived id: main says so in chat once the manifest comes, naming the
  agents and saying to deploy the node again.

### Fixed

- **On Windows, a socket closed under the event loop no longer stops Wactorz.** Spawning an agent whose packages are installed while Wactorz runs (the Reachy Mini agent's first spawn, for one) could leave a broker connection's socket closed while the loop still watched it, and Windows' `select()` then failed for every connection: the dashboard, the agents and the chat interfaces all stopped, and with Discord or Telegram running the process stayed up holding its ports. The loop now hands such a socket back to its owner, which reconnects. An agent whose `setup()` fails because a module is not installed is left failed instead of being restarted in a loop, since a restart in the same process fails the same way; its notice says to restart Wactorz when the packages were installed while it ran. A broker connection whose opener is cancelled while it connects is now closed once the connect completes, rather than left open.

- **An agent stopped on the server itself stays stopped when the server restarts.** A stop from the dashboard, the
  API, `/agents stop` or the agent's commands topic lasted only until the next start, which brought the agent back
  running; only a stop on a node was remembered. Main now remembers it for the agents it spawned, and at its next
  start puts such an agent back as it was left: listed as stopped, with its state kept and nothing of it run, until
  `/start <name>` or the Start button, which also puts it back under supervision. Rewriting a stopped agent's
  config keeps it stopped; spawning it again, or moving it in from a node, runs it. A stopped agent is not moved:
  `/migrate` says it is stopped on main and how to start it. An agent your own application passes to
  `wactorz.run(agents=[...])` or `wactorz.serve` is not one main spawned, and starts with the application as before.
  A generated agent's declared topics, which a stop takes out of the Wiring view and the planner's sight, are put
  back by every start, a restart after a crash included; before, only a fresh spawn declared them.

- **Deleting an agent that has only just started really deletes it.** An agent of the server's own process shows on
  the dashboard from the moment it is registered, a few seconds before its first heartbeat. Deleted in that time,
  from its card or with `DELETE /api/actors/{id}`, it was answered "stopping" and went on running: its card came
  back, and only its manifest had been withdrawn. It is now stopped and removed like any other. A protected agent
  deleted in that same time is refused, and `DELETE /api/actors/{id}` answers `403` whenever the delete was
  refused, instead of `200`.

- **An agent on a node can be stopped and started again.** A stop used to be a slow delete: the node forgot the agent,
  and a few heartbeats later the server took it for crashed and removed its config, so neither `/start` (which refused
  agents on nodes) nor `/agents restart` (which the node answered "not running here") could bring it back, and a node
  reboot in between started it again. With node accounts on, the dashboard's and the API's Stop and Start for such an
  agent did nothing at all and reported success. Now the server remembers the stop: the agent keeps its config, stays
  stopped through a node reboot and a server restart, and `/start`, `/agents restart`, the card's Start button and
  `POST /api/actors/<id>/start` send it to its node again, where it resumes from the state it kept. A start that cannot
  be sent (the node is away, or cannot take the agent) says why and leaves it stopped: the API answers 409 with the
  reason, and the dashboard shows it as a line in chat. Nodes need no redeploy.

- **A topic the broker refuses a node's agent is said.** With node accounts on, an agent on a node whose code picked a
  topic outside the access list ran, looked healthy, and nothing it published arrived: a broker answers nothing to a
  refused publish. The server now reads each such agent's topics from its manifest and says in chat and in the log, once
  per agent and topic, which one its node may not publish or subscribe to, with the entry to add to
  `WACTORZ_NODE_TOPICS`, or that it is a topic every node is kept from.

- **A library agent works under a namespace.** A rule, a recorder, a drift agent or a function agent given one of
  Wactorz's own topics bare -- `agents/<id>/data/...`, `models/<name>/drift` -- now publishes and subscribes under the
  namespace, as an agent program does, and a recorder or a trial files what it records under the bare name, so its
  data keeps its name and its history whatever the namespace.
- **What an agent subscribes to shows in the Wiring view and reaches the planner**, for an agent that subscribes with
  `agent.subscribe()` and declares no contract. Its manifest now names its subscriptions as it names what it
  publishes, and is sent again for each new one. On main such an agent dropped out of the view now and then; on a node
  its subscriptions never reached main at all.
- **On Windows, files are served whole.** Wactorz runs on the selector event loop there, whose `sendfile` falls back to a
  copy that sends wrong bytes to a reader slower than the disk: the dashboard failed to load on some refreshes
  (`Uncaught SyntaxError` in its bundle), and the docs, attachments and extension panels it serves as files could arrive
  damaged the same way. aiohttp now sends files by its own writes there (`AIOHTTP_NOSENDFILE`, which a value of your
  own still overrides). Other platforms are unchanged.

- **An agent's card goes only when its withdrawal stands.** An empty payload on an agent's manifest topic took its card
  off the dashboard and its questions out of the Inbox, whoever sent it, so anything that could publish there could make
  a running agent, main included, disappear. The dashboard now follows main's decision: refused for an agent running in
  main's process (main itself and every supervised agent included, which main also now protects, putting back the
  manifest the empty payload took off the broker), held for an agent its node still lists, and taken otherwise. A card
  goes once, however often its withdrawal is heard, and one heard while main restarts is handed to it once it is back.
- **A question in the Inbox is one its agent asked.** The dashboard took any question book published under an agent's
  topic as that agent's, name included, so anything that could publish there (a node's account, a client of an
  external broker, an agent's own code) could put a question in front of the operator in another agent's name, or
  clear one that was waiting. A book now counts as main's labels take it: one of main's own agents is read from the
  agent, and one on a node only from the node main places it on, signed (or with a warning under
  `WACTORZ_NODE_SIGNING=warn`). What the browsers are sent is the book as admitted. A book that is not, or a payload
  that is not a book, leaves the last one standing; books arriving while the server starts are held until it has.
- **An actor whose start fails is no longer left listed as running.** Spawned through `ActorSystem.spawn`, or given
  to `ActorSystem.start`, an actor whose `on_start` raised (or whose start was cancelled) stayed registered and
  reported running, with nothing running inside it. It is now stopped and taken out of the registry, and the error
  is raised as it was, as the supervisor already did. With several actors given to `start`, those started before
  the failing one keep running, for `stop_all`. `wactorz.core.registry.start_registered` is the one place this is done.
- **A device clock far ahead no longer breaks recording.** A reading whose own time is more than five minutes
  ahead of its arrival (a device sending milliseconds, or its local time as UTC) is filed at its arrival and marked
  `time_source: "arrival"`, and the recorder says once per source on the feed that its clock is ahead. One such
  reading used to make the recorder write a file per reading and then stop its timed flush, or move a source's
  "now" years ahead, so drift was never checked there again. "Now" also passes over any such time already on disk,
  and one source failing to flush no longer stops the others. The recorder's status counts these readings
  (`clock_ahead`).
- **doc-to-pptx says why it cannot outline a document without an LLM.** Spawned without one, it failed with
  "'NoneType' object has no attribute 'chat'"; now it says the agent was spawned without an LLM and the outline needs
  one.
- **The WhatsApp webhook refuses a form that is not all text.** Twilio posts only text; a request with an upload in it
  failed with a 500 while its signature was checked. It is now refused with a 403 before that, as an unsigned request
  is.
- **A migration whose local stop fails stops there.** Moving an agent from main to a node went ahead when the agent
  could not be stopped, leaving it running on main, unregistered, beside the copy started on the node. Now the move is
  refused with the reason, and the agent is registered and supervised again on main.
- **A slash command the server answers itself ends its turn.** An unknown command, and `/agents`, `/nodes` and
  `/clear-plans` where this server answers them, replied without closing the turn's stream, so a note about attachments
  not sent stayed open in the chat.
- **A chat to an agent on a node says so when the connection closes before it replies.** The turn ends with "The
  connection closed before @agent on node replied." rather than an empty reply.
- **`/agents restart` restarts an agent handed in by code.** An agent given to `run(agents=...)` or `serve(agents=...)`
  has no spawn config to rebuild it from, so restarting it was refused with "not found in spawn registry", though `/stop`
  told you to use `/agents restart` to resume it. Now it is stopped and started again in place, its state kept; one
  already stopped is started. Main does not restart itself, and an agent that refuses to stop is left running.

- **An agent whose start fails shows as stopped, not running.** Starting a stopped agent (`/start`, the dashboard's Start
  button, or a restart) whose own setup raised left it marked running with nothing running: no messages handled, no
  heartbeat. It is now wound back down, shows as stopped, says why, and can be started again.

- **The dashboard shows a failed agent as failed.** An agent that had failed never showed as failed: depending on which
  report reached the page last it showed as running, as stopped, or as "failed" in green. An agent built but not yet
  started showed as running too, and the card of one not yet heard from said "unknown". Now a failed agent's card says
  failed, in red, and a message to it says it cannot answer until it runs again, as for a stopped one; one not yet
  started shows as starting, and one listed but not yet heard from as running. And after a restart an agent no longer
  shows for a moment under the start of its id: the server names an agent of its own from the start, and the dashboard
  keeps a name it knows.
- **A trial's agreement counts what the version is judged on.** Two versions agreed only when their outputs were the
  same in every field, so a detector that publishes its score, or a classifier that publishes a confidence beside its
  class, showed little agreement where the two flagged, or named, alike. Now a detector's sides agree when both flagged
  an input or neither did, a classifier's when they give the same class in the declared field, and a regressor's the
  same number there; a model that declares nothing is compared on its whole output, as before. The ended trial's line
  on the feed and its recorded outcome count it the same way, with persistence running or not.

- **Training runs started within one second are let go oldest first.** A run's id held its start in whole seconds,
  so of two runs started in the same second, pruning the run directories kept either one, and could delete the newer.
  Ids now hold the start in microseconds; directories named before the change sort as older and go first.
- **A shadow on the version served starts no trial of it against itself.** With no version active, agents serve
  the newest, and a `shadow` on the newest (a first trained version, say) had them compare that version with itself:
  identical pairs and a verdict of no difference. They now keep no pairs for it, and the Models tab says that there is
  nothing to try it beside until another version is made active. The same holds when `active` moves onto the
  version on trial, and a shadow that cannot be loaded no longer makes a finished hot swap look failed.
- **The JSON after `@catalog spawn recorder` reaches the agent.** `@catalog spawn recorder {"topics":
  ["sensors/imu/#"], "source_field": "device"}`, and the same for `trainer`, built the agent with none of
  what was typed, so the recorder recorded nothing and the trainer refused every task. The object is now
  the library agent's options, kept in the spawn registry so a restart builds it as asked; a packaged
  recipe, which takes none, says so.

- **Every answer of a question fits in its notice.** The dashboard's notice for a question kept its answers on
  one row and hid what did not fit, so a question with more than three or four short answers, or a few long ones, lost
  some of its buttons there. They now go on as many rows as they need, and a long answer wraps inside its button.
- **An agent class handed to `serve` or `run` starts when it should, and builds when its constructor takes
  `**kwargs`.** A `RecorderAgent` subclass inherited the package's own recorder's `AUTOSTART = False`, so it was
  registered and never started; it now starts unless it says `AUTOSTART = False` itself, and the package's own
  recorder still waits in the catalogue. A constructor taking `**kwargs` was handed `llm_provider`, which
  `Actor.__init__` refuses, so it failed at start; the model is now given only to a constructor that names it, its
  own or one it passes `**kwargs` on to.
- **A judged trial counts a fault labelled again inside itself as one fault.** An operator's answer confirming a
  fault the site had already labelled split it into pieces, so `faults.seen` counted it two or three times and
  `delay_s` ran from the start of the piece holding the first flag. A fault is now a stretch positive labels hold
  without a break, whichever positive values they hold, and its delay runs from that stretch's start.
- **A shadow trial counts the readings that arrived while it ran, whatever their event time.** A trial was cut on its
  pairs' event time, from when `shadow` was set, so readings a node sent after being offline, a backfill or a replay
  of recorded data fell outside it and the trial showed none of them. It is now cut on when each pair arrived, in the
  Models tab, `GET /api/models/{name}/trial` and the outcome written when a trial ends; labels are still matched on
  each pair's event time, and the trial chart draws the pairs where they happened.
- **A torch checkpoint with numpy arrays in it loads as a `state_dict`.** A checkpoint that keeps a normalisation, a
  threshold or a loss as numpy arrays beside the weights was refused by `load_model`, so the agent naming it did not
  start. Plain numeric arrays and scalars are now read with the tensors, still without running anything from the file;
  an array of objects, strings or dates, or any other class, stays refused, and the refusal says what the file asked
  for. `wactorz-artifacts add --format state_dict` reads the file the same way where torch is installed and refuses one
  agents could not load; without torch it stores it and says it went in unread. The `ml` extra now asks for torch 2.5
  or later (torchvision 0.20), the first that can admit the arrays; on an older torch an agent's requirements bring, a
  checkpoint holding arrays is refused saying which torch reads it.
- **A reset no longer holds every agent while it clears the disk.** The dashboard's reset cleared the chat log, metrics,
  spawns, state, logs or everything inside the request, pausing every actor for as long as the disk took; it now runs on
  a thread. The agents running here forget their copies first, so one writing while the disk is cleared writes nothing
  the reset meant to remove, and chat turns still queued for the log are written before the chat is cleared, not after.
- **The anomaly detector lists entities off the event loop and through the database's lock.** It read the time-series
  tables on the agent's loop, straight from the shared connection, which could also run in the middle of another
  thread's write.
- **Two turns of one agent no longer run together on the page.** After the page gave up on a turn that had gone
  quiet, the next message to the same agent could start while the first was still answering; the late reply was merged
  into the new one's bubble, and its end let the next queued message go too early. Each reply now belongs to the
  message it answers, as the server already says on every frame.
- **A broker message no longer waits on the disk.** The chat log rows kept for every chat turn, from the page and from
  agents, and the lifetime cost ledger saved on every metrics message, were written inside the message's handling,
  pausing every actor; one writer now keeps them, in order, on a thread, with chat turns written in batches. A reset
  of the spend is ordered after any save already queued, so neither is lost or undone. Under a flood the writer keeps
  up to a set number and size of chat rows; past that a turn is shown but not kept, counted as
  `wactorz_chat_log_rows_dropped_total` and said in the log. At shutdown it writes what is queued for up to ten seconds. The
  headline totals are read on a thread too, refreshed on chat, every 15 seconds and before a reset or a deletion is
  shown, and turns with one time are read back in the order they were written.
- **The dashboard's routes read and write the database off the event loop.** The chat log, the feed, an agent's
  history and the agent list, the spend figures, its limit and its reset, and signing in and out all touched SQLite
  or the sessions file inside the request handler, pausing every actor while the disk answered; they now run on a
  thread. Reads that went straight to the shared connection, past its lock, now take it, so they no longer run in the
  middle of another thread's write.
- **An upload no longer holds every agent while it is written.** The attachment routes wrote and read the disk
  inside the request handler, so a large file on a slow disk paused every actor in the process, the broker's keepalive
  included. Every disk step now runs on a thread.
- **Blobs arriving at once keep within their shared disk cap.** A node or main receiving blobs checked what had
  arrived so far, so a second blob could start while the first was still small, and the two could end up holding up
  to twice the cap. Each blob now holds what it announced from its first chunk, one that would not fit is refused, and a
  chunk larger than the protocol's, or a blob growing past what it announced, is dropped.
- **Query values outside their range are refused, not obeyed or crashed on.** `/api/chats?limit=-1` sent the whole chat
  log, since SQLite reads a negative limit as none, and a `limit` or `since` that was not a number answered `500`; both
  now answer `400` saying which value. A time past the year 9999 on the data and trial routes (`until=1e20`) answered
  `500` from a date overflow; it is now a `400` too, and reading data refuses such a window wherever it is asked for.
- **The browser keeps only the dashboard's shell for offline use.** Its service worker stored every page it
  saw except under `/api/`, so chat history and settings fetched by their bare names (`/chats`, `/config`) stayed in
  the browser's cache, which no sign-out clears. It now stores only the page, its assets and its icons, and the
  first load after this update deletes what it kept before. The docs are no longer available offline.
- **A directory artifact cannot write outside its folder on Windows.** Unpacking refused `..` and absolute
  paths only as Linux reads them, so a crafted archive naming `..\x` or `C:\x` could land outside the folder on
  Windows. A name with a backslash or a `:` is now refused when unpacked, and when a directory is stored, so an
  artifact that could not be unpacked everywhere is not kept; rename such a file before adding its directory.
- **A speech service that never answers no longer holds the server's start.** The voice list is read as
  the server starts, and now gives up after 30 seconds, leaving the list empty as when the service is
  unreachable.
- **A page that could not read its settings still finds its voices.** It used what an earlier visit
  stored, so a browser that had never loaded them stayed silent; now it asks the server. The page
  also reads `/api/config` once, and no longer shows "disconnected" for a moment while connecting.
- **The attach button follows the server from the first visit.** A browser that had never opened
  the dashboard got no attach button until it reloaded, which on a phone was the only way to attach
  a file; a server that turned uploads off kept showing one.
- **Replies that overlap on one dashboard stay with the agent that gave them.** While one agent was
  still answering, a message to another took over the first one's reply: the rest of it showed
  under the second agent, and it was stored in that agent's history, mixed into its answer. A turn
  the dashboard gave up on after a minute of silence was enough to cause it. Each turn now keeps its
  own reply. History stored before this is not repaired.
- **The dashboard no longer waits forever on a server that has stopped answering.** Every request
  has a timeout now: most give up after 15 seconds, a reset after two minutes and an upload after
  five. A change that timed out is shown as unconfirmed, not failed, since the server may be
  finishing it, and the Models page reads the model again to show what happened. Speech that takes
  over a minute is said in the browser's voice for that reply only. Refusals show the
  server's own words instead of a status code.
- **One of two agents of a name can be reset.** A reset of `tally@pi` was refused while `tally`
  also ran elsewhere. Now it clears that agent alone, in every scope; a bare `tally` is still
  refused, with the addresses to choose from.
- **The planner sees both agents of a shared name.** It kept one contract per name, so with
  `tally` on main and on a node it saw whichever was heard last, and one stopping took the
  other's contract with it. Each is now kept by its id and shown as `tally@main` and
  `tally@pi`; `/bus` lists both.
- **The catalog asks before starting an agent that already runs on a node.** `@catalog spawn x`
  started a second `x` on main without a word. It now says where `x` runs and spawns nothing;
  `@catalog spawn x replace` moves it to main, and `@catalog spawn x alongside` adds a second.
- **No empty space at the bottom of the dashboard on a phone.** The message box sits at
  the bottom of the screen, with the phone bar right above it; on an iPhone, the room
  kept for the home indicator is under the message box only.
- **An agent is moved once at a time.** From the moment a move is asked for until the agent is
  confirmed where it went, or put back where it was, another `/migrate` of it is refused, saying
  where it is going, including one asked at the same moment: the agent may already run there
  while main still places it where it left, and a second move would start from the wrong one.
  An agent of the same name on another host moves freely, unless it would arrive where the
  first is leaving or going.

- **A node shows on the dashboard from the first heartbeat main takes.** After a start, the first
  heartbeat could reach main before the dashboard was listening for what main took from it, so
  a node appeared one heartbeat later than it should, and one heard before the dashboard began
  listening was not shown until its next. The dashboard now listens from the moment it connects
  to the broker, and shows the nodes main already knows when it begins.

- **Moving an agent that runs on main moves it.** When the agent had once run on a node, `/migrate`
  could take that node's old record for where it is now: it asked the node to hand back an agent
  it no longer had and reported the move as under way, while the agent stayed on main and never
  reached the target. Main now goes by its own record of where the agent runs. `/migrate <agent>
  local` for an agent already on main is refused as such, rather than taken as a move to a node
  named `local`.

- **A link into the dashboard leads there after signing in.** A link such as
  `#/models/imu-detector`, opened in a browser that is not signed in, now opens that view once
  the key is accepted, rather than the dashboard's start. The sign-in page is served with the
  dashboard's Content-Security-Policy.

- **Two package checks at once no longer fail with a `KeyError`.** Checking or installing packages for two agents at the same time could fail inside Python's import system, which is not safe to refresh from two threads at once; Wactorz now refreshes it from one thread at a time.

- **Reachy cannot promote forwarded text to operator authority.** Main processes actor-forwarded interface turns through its existing restricted entry point. Package approval, node administration, executable spawn/delete actions, plan approval, and unrestricted delegation remain on the existing operator interfaces; payload labels and the robot microphone do not authenticate a person. Conversation, everyday device control and bounded delegation remain available.

- **A required package restart cannot be bypassed by retrying a spawn.** Replacements of loaded packages remain recorded for the lifetime of the Python process, including when catalogue or installer actors are recreated. Strict recipes check this state even when all packages are installed; a fresh process clears it. Ordinary recipes retain best-effort installation.

- **Node-hosted dynamic agents honor their configured task timeout.** Reachy receives the same 140-second limit locally and on a node; agents without an override retain the 60-second default.

- `stop` holds the head where it is instead of snapping it to neutral in a tenth of a second.
- `REACHY_IDLE_LIFE=1`, `{"idle_life": true}` and `{"cmd": "life", "enabled": true}` now move the robot (the `alive` mood) instead of reporting motion on while it stays still.
- `health` reports the IMU temperature with the pinned SDK.
- Motion commands over MQTT while Reachy is offline say it is not connected, not `'NoneType' object has no attribute`.
- Speech synthesis gives up after 20 s without data instead of hanging a reply or conversation; OpenAI transcription honours `REACHY_STT_TIMEOUT_S`; shutdown closes the robot link off the event loop.
- **Reachy has opt-in ambient life and speech-matched gestures.** The `life` command provides
  `calm`, `antennas`, `alive`, and `showtime` presets, additive breathing and gaze motion,
  occasional attract beats, and word-timed movement while speaking. Ambient motion remains off
  until explicitly enabled so motor noise cannot interfere with microphone capture.

- Structured delegations - keep agent fields and supply JSON text when no prompt is provided.
- Home Assistant history - remove delegation blocks while preserving surrounding conversation and outcomes.

- Fix Reachy Mini presenter deployments getting stuck after a transient motor-link failure: failed animations now trigger continuous automatic reconnection with backoff, use a fast motion-only recovery while preserving live WebRTC media, health no longer reports a stale motor connection as live, and common presenter-volume phrasing is handled locally.

- **Reachy moves and speaks when Wactorz runs on Linux.** The robot SDK streams Reachy's camera and microphone over WebRTC through a GStreamer plugin that Linux distributions do not package, so on Linux every connection attempt failed and Reachy did nothing at all. The agent now connects without the camera and microphone when that plugin is what is missing, says so once, and speaks through the robot daemon's own HTTP API, which needs no GStreamer. Movement, speech, volume and health work, and waking plays its chime through the daemon too; listening, conversation and the camera are refused up front with what is missing, rather than a conversation that announces itself and then ends. Earlier hardware testing covered Ubuntu 26.04 with Python 3.13 and SDK 1.8.4; movement and media on SDK 1.12.0 still need hardware validation. The SDK itself needs Python 3.13 or older on Linux.

- **Every Reachy command answers in a sentence.** Commands that returned no text, `go to sleep` among them, reached chat as a raw dictionary, and so did any command that failed. A dropped motor link now says Reachy is already reconnecting instead of asking for a reconnect, and a planned move that wakes the robot first no longer answers "I'm awake."

- **`pip install 'wactorz[reachy]'` installs Reachy with Wactorz, and its first spawn needs no restart.** The Reachy Mini SDK requires an older `websockets` than the one Wactorz loads at startup, so installing its packages from a running Wactorz meant one restart before Reachy could start. The new `reachy` extra lists the same packages the catalogue installs, so they resolve together with Wactorz's own before it starts; the first spawn then finds nothing to install. It stays out of `all`, because the Docker image and the Home Assistant add-ons cannot build the robot SDK. A spawn that does install at runtime says how to avoid it next time, and the Reachy guide now installs this way.

- **Agents can install packages into an environment made by `uv venv`.** Such an environment has no pip, so every install an agent asked for failed, once per package, with pip's own error. Wactorz now installs with `uv` when the environment has no pip and `uv` is on the `PATH`; with neither, it says once how to add pip.

- **A reply to `@agent` in chat shows the answer, not the dictionary it came in.** Asked through main, as the REST API, Discord and Telegram do, an agent's reply was shown only when it put its text in `result` or `response`; the catalog and most built-in agents use `message`, so `@catalog spawn` answered with a Python dictionary. Main now reads the same fields in the same order as the dashboard. `@catalog list` names the agents in its text, and `@catalog info` gives the agent's description and, for Reachy, its setup steps. Reachy answers `wake up` with "I'm awake.", understands `start listening`, which its own ready message suggests, and no longer shows an internal reason code when a conversation stops.

- **A package an agent installs in the Docker image can be imported straight away.** The image points pip at a user site-packages folder in the state directory, and Python adds that folder to its path at startup only if it already exists. On a new container it did not, so the first agent to install anything got a successful install it could not import until Wactorz restarted. The folder is now added once an install creates it. Where a package is installed both there and in the image, the copy Python imports is the one Wactorz reports.

- **Reachy explains a quiet voice, and is louder without ffmpeg.** Reachy's loudness boost needs the `ffmpeg` program, and when it was missing the only sign was one line in the log. Reachy now says once in chat, the first time it speaks, that its voice is quieter and why, with the install command for the system Wactorz runs on, the reminder to restart, and on the Home Assistant add-on, which cannot install it, how to turn Reachy up instead. `health` reports whether the boost is on. Without `ffmpeg`, speech is also synthesized at the loudest level the speech service offers, so it is louder than before even without the boost.

- **Opted-in trusted catalogue recipes pick up reviewed code after an update.** Reachy refreshes its code on restore while retaining saved settings, state and placement. A changed dependency list requires a fresh approved catalogue spawn. Other recipes and model-written programs retain their saved code.

- **Reachy no longer stops talking when its motor link recovers.** An automatic recovery from a dropped motor link ended by waking the robot, and waking plays a sound on the robot; the robot stops whatever it is playing to start a new sound, so a recovery that landed mid-sentence cut Reachy off with a chime and a head jerk. Recovery now waits for the current speech to end and brings the head and antennas to rest without the sound. Saying `wake up` or `reconnect` still plays it.

- **A first `@catalog spawn reachy-mini` no longer needs a mystery restart, and says what it is doing.** Spawning an agent that declares packages waited two minutes for the installer and then started the agent regardless, but the Reachy Mini SDK alone takes about 2.5 minutes to install on a fast connection with no pip cache, and the installer gave each package only 3 minutes. The agent started against a half-finished install and crashed, while the chat stayed silent and then reported that the catalog did not respond. Installing the SDK also downgrades `websockets` (it requires `<16`), which Wactorz has already loaded, so even a finished install left Deepgram voice input failing with `cannot import name 'Proxy' from 'websockets.uri'` until a restart. Now the catalog replies at once that it is installing, the installer posts each package to chat as it starts, and spawning waits for the installer's actual answer: a package that failed is named with pip's error, and an install that replaced a package this process had loaded asks for one restart and keeps the agent, so it starts by itself afterwards. Each package may take up to 15 minutes. Installed packages are recognised by their metadata, version pins and ranges included, so `reachy-mini==1.12.0` and `pillow` are no longer sent to pip on every spawn and restore. A trusted catalogue agent whose `setup()` fails because a module is not installed reports the missing module instead of asking the model to rewrite its reviewed code. Untrusted programs retain validated repair.

- **The docs list the chat commands `/help` lists.** The reference's command table is now
  written from the commands themselves, so it names every command main answers and no
  others (it listed `/cost` and `/clear`, which no chat answers). The agents and interfaces
  pages point at it instead of keeping shorter lists of their own.

- **A question asked before the dashboard was open is no longer lost.** When the
  dashboard connects it shows each question still waiting as its toast, with the buttons
  to answer it, once per page: one closed unanswered stays closed through a reconnect, and
  stays open in the Inbox and its thread. An agent's thread shows a question it asked earlier with its
  buttons, or with the pick once answered. The thread no longer says "Reply with the
  number." under a question: on the dashboard an answer is a button, and a typed reply
  goes to the agent as a message. Discord and WhatsApp keep the hint.

- **The Activity view keeps showing the server's log as it happens after you leave it and
  come back.** It stopped taking pushed lines once left, and only its five-second refresh
  brought new ones in.
- **A message that could not be sent no longer leaves the chat box locked.** Send stayed
  off and Stop stayed up for up to a minute after the dashboard reported it disconnected.
- **A dashboard opened after its session ended asks you to sign in at once.** Its first
  requests went out before it watched for a refused session, so the sign-in page waited
  for a later poll.
- **Heartbeats no longer push real events out of the Activity view.** They are held under a
  cap of their own, so with a few agents running an event no longer disappears within
  minutes; the newest beats are still there when heartbeats are shown.

- **The chat keeps every thread whole and in order.** A question listed when the dashboard
  connects goes where its time is in the agent's thread, not below everything since. A busy
  agent no longer pushes another agent's restored history out of that agent's thread: each
  thread keeps its own last 500 messages. A message delivered twice shows once.
- **Questions settle when the dashboard reconnects.** One answered on another channel while
  the dashboard was away shows its answer and loses its notice; one its agent no longer
  lists goes from the thread and its notice with it.
- **A notice being closed is no longer read out or reachable with Tab while it fades.**

- **Speaking to an agent through a voice surface opens its conversation as typing to it does.**
  The address names it and a reload opens there; before, the thread switched but the address
  stayed on the previous agent, and outside the chat view so did the composer.
- **The attachment tray's remove buttons say what they remove** ("Remove notes.txt") to a
  screen reader, which read each one as "times".
- **The activity feed shows a message to you as its words, the same from every channel.** The
  `→ user:` prefix is gone from agents' own messages; one an agent sends to another still
  says whom it was to.

## [0.7.2] - 2026-10-25

Wactorz 0.7.2 keeps the code a model writes away from what it should not reach: it runs on a sandbox node, a node can speak only for its own agents, and nothing is installed or run on a node unless you say so. It also keeps your models on main by name and version, sends them and library agents to nodes, and lets agents write to you first and wait for your answer.

### Highlights

- **A sandbox for the model's code.** Agents the model writes run on a `sandbox` node that holds none of main's credentials: `sudo wactorz-node setup-local` on Linux, a container in the compose stack, or `sandbox_node: true` in the Home Assistant add-ons.
- **Nodes sign what they publish.** Main takes a reply, a manifest or a heartbeat only from the node it belongs to, and one node can no longer answer for, or delete, another's agents.
- **You approve new packages.** A package not on the list waits for **Install** on the dashboard, and `/packages` manages the list.
- **The assistant only reads on a node.** It checks a node by named operations; a command of your own is `/nodes run <node> <command>`.
- **Agents talk to you first.** `notify_user` writes on Telegram, Discord, WhatsApp or the dashboard, with options to pick, and `ask_operator` waits for the answer across restarts.
- **Models kept on main, by name and version.** `wactorz-artifacts add` stores a model; an agent names it with `models=` or `"artifacts"`, opens it with `load_model` or `artifact_path`, and a node fetches it once, checked by hash. Mark the `active` version agents serve and trial a `shadow` beside it, from the command, `/artifacts` or the API.
- **Library agents on nodes.** An `@wactorz.agent` function or an `Actor` runs on a node and moves there and back with `/migrate`, its code sent with it.
- **A dashboard you can link to.** The address names the open view, and the chat box completes slash commands.
- **Fixes** for migrations, the chat, speech, the activity feed, the add-ons' embedded broker, and the sign-in page's redirect.

### Before you upgrade

- **Redeploy every edge node** with `/deploy <node>`. Until you do, a node stays online but is sent no tasks, spawns or migrations.
- **Migrations change.** A `/migrate`, spawn or plan step sent to a node not yet redeployed is refused at once, saying so. An agent leaving a node starts from main's own copy of its program, never the one the node hands back. A move is completed only by the node it was sent to, and one whose agent never starts on the target is undone at once.
- **Known security advisories.** The images and locked installs take certifi 2026.10.19, which drops the compromised emSign roots (GHSA-6q48-6c7w-9gw2), pip 26.2.2, Pillow 13.0.0, filelock 4.2.4 and setuptools 84.2.1. **On Python 3.10, Pillow stays at 12.3 and filelock at 4.0, which have advisories with no fix for 3.10.** Run on Python 3.11 or later if Wactorz opens images you did not make. filelock comes only with torch, an optional dependency.
- **An agent that installs an uncommon package asks once**, on the dashboard, the next time it is spawned or moved.
- **Compose: a client of your own with its own broker account** needs it listed in `WACTORZ_BROKER_ACCOUNTS`.
- **The doc-to-pptx agent reads and writes only in your document folders** (`WACTORZ_DOCUMENT_DIRS`, by default Documents) and attached files.

The full changelog has the rest, including the new settings for the sandbox, node signing and per-node rate limits.

### Added

- **The monitor's API moves a model's pointers and lists what agents are asking.** `GET /api/models` and `GET /api/models/{name}` give each model's versions, with what was said of each when it was stored, and where `active` and `shadow` stand. `POST /api/models/{name}/active` and `.../shadow` with `{"version": 3, "reason": "..."}`, `.../promote`, `.../rollback` (active back to the version it left) and `DELETE .../shadow` move them, recorded as made by `dashboard`; a move the pointers do not allow now answers `409`, in the store's words. `GET /api/questions` lists the questions every agent has put to a person, on main or on a node, open and lately answered, and `POST /api/questions/{agent_id}/{question_id}/answer` with `{"option": "..."}` answers one as the dashboard's button does, with an optional `note` in the person's own words that the agent keeps beside the answer as `answer_note`. Both that and the button now refuse an answer to a question already answered, or an option it did not offer, saying so; a message sent with `notify_user` alone, which keeps no book, is answered as before. For it each agent publishes its question book, retained, on `agents/{id}/questions`, when it asks, when it is answered and when it starts, so a question asked while the monitor was down is still listed when it comes back; deleting the agent clears it. The monitor also follows `models/+/+`, for the dashboard to show pointer moves as they happen. Nothing on the dashboard uses these yet.

- **The dashboard's address names the open view.** `#/feed`, `#/chat/weather` and so on: a refresh returns to the view you were on rather than the overview, a link or a bookmark opens the view or the conversation it names, and Back and Forward step through the views you visited. Where the address has none (Home Assistant rebuilding its panel on a refresh, the page after signing in) the view last open in that browser opens. Nothing changes on the server.

- **Code the model writes runs in the sandbox, once there is one.** With `WACTORZ_MODEL_CODE_NODE` unset, a node named `sandbox` (set up with `wactorz-node setup-local`, the compose stack's container, or the add-on's `sandbox_node`) now takes the model's code without another setting, and main keeps it only where there is no such node, as before. The model's agents already on main move there the first time it reports after a start; one that reads the history without `await`, or whose move is refused, stays, and the chat says which and why. `WACTORZ_MODEL_CODE_NODE=main` keeps the code on main.

- **The Home Assistant add-ons can run a sandbox node.** With `sandbox_node: true`, an add-on runs a node of its own in its container, as a second user, `wactorz-sandbox`, and code the model writes runs there rather than beside the add-on's secrets. The node's environment holds only what `/deploy` gives any node, and the add-on's state, options and API key are closed to it; it keeps its own state and packages in `/data/sandbox`. It needs a broker account of its own: the embedded broker, or `node_accounts` on with its login pasted into the Mosquitto add-on. Without one the add-on says why and starts no node. Off by default, which changes nothing.

- **The compose stack has a sandbox node.** A `wactorz-sandbox` container takes the code the model writes. A one-shot `sandbox-env` container writes it what `/deploy` writes any node, into a volume only the sandbox mounts. The sandbox mounts neither `.env` nor `./state`, shares a network with the broker alone, and installs its agents' packages into its own volume. It is limited by `WACTORZ_SANDBOX_MEM_LIMIT` and `WACTORZ_SANDBOX_PIDS_LIMIT`. The node `WACTORZ_MODEL_CODE_NODE` names now gets a broker account without being a deploy target, and model-written code may go to a node main has heard from even when it is not one.

- **Code the model writes can run off main.** With `WACTORZ_MODEL_CODE_NODE=sandbox`, a spawn whose code the model wrote and that names no node runs on the sandbox node, which holds none of main's credentials, rather than in main's process; the chat says where it went. A spawn the model wrote that names main asks you on the dashboard first (`WACTORZ_MODEL_CODE_ON_MAIN=ask`, the default; `allow` and `never` decide without asking), and only the dashboard's button counts. A refusal, or no answer within two minutes, stands for ten minutes, so the model trying again does not ask again. The agents the planner spawns for a plan go the same way, and its steps reach one on the node through main. An agent that runs main's own classes (LLM, rule, schedule, catalogue, library) stays on main, and so do agents restored at start and moves made with `/migrate`. Unset, nothing changes. A spawn sent to a node now says so in the chat ("Spawned 'x' on node 'y'"), where before it said nothing.

- **A node on main's own machine, for the code main should not run.** `sudo wactorz-node setup-local`, run once, makes a system user `wactorz-node` and a key main deploys it with, accepted from this machine only. It also lets that user restart its own unit and nothing else, installs a sandboxed systemd unit for it, and prints the `DEPLOY_SANDBOX_*` lines for main's `.env`; then `/deploy sandbox` deploys it like any node. It is called `sandbox` because `local` and `main` already mean main itself, and `/deploy` now refuses both as a node's name. Code running there can write only to its state directory, cannot see main's `.env` or state, and has no devices, capabilities or way to gain privilege. A deploy restarts that unit and never rewrites it. Setup stops while main's `.env` or state directory is readable by the node's user; `--fix-permissions` makes them readable by main's user alone. Linux with systemd only. Nothing sends model-written code there by itself yet: you place an agent on it as on any node, by naming `sandbox` as its node.

- **An agent on a node can read main's history.** `agent.query_ts`, `query_detections`, `query_ha_states` and `ts_stats` returned nothing on a node, because the readings, detections and Home Assistant state changes are kept in main's database. On a node they now read it from main over the broker, signed like an LLM request and a page at a time, and must be awaited: write `rows = await agent.query_ts(hours=24, field="temp")`, and the same code runs on main and on a node. On main the call without `await` still works, so existing agents are unchanged; on a node that form fails when its result is used, saying to add `await`. Main answers only the queries the API offers, with the filters each takes. A broker whose access list was written by an older release drops these reads, and the node says so in its log; restarting main writes the list again. If you write a broker's access list yourself, give each node `topic write main/history_request`.

- **An installed package can add a server extension.** A package that registers a module, or a `module:object`, under the `wactorz.extensions` entry point group is loaded like a module under `wactorz/ext/`, after the built-ins: its `setup(app)` adds routes, its `public_config(app)` values reach the dashboard on `/api/config` under the entry point's name, and `on_ready`, `__deps__` and `actor_decorator` work the same. A package that fails to import or has no `setup()` is logged and skipped, and one that takes a built-in extension's name is refused, so nothing installed can stand in for a built-in. This is the seam a separate package, free or commercial, plugs into without a change to Wactorz.

- **An agent can ask the operator a question and wait for the answer.** `answer = await me.ask_operator("Did something change at 14:02?", options=[...], channel="telegram", user="123456789", timeout=3600)` sends the question as `notify_user` does and returns the option the person picks, on whichever channel they answer. The question is kept in the agent's state until it is answered, so a restart loses nothing: the agent listens again when it starts, and a pick that arrives while nothing waits for it reaches `on_operator_answer(question, option)` on an `Actor`, or `on_answer(agent, question, option)` in a generated agent's program; `open_questions()` lists what is still open and `wait_for_answer(id)` waits for one by id. When `timeout` passes on a question sent to a chat channel, the question is shown again on the dashboard, saying where it was asked, and waited for once more; then `asyncio.TimeoutError` is raised and the question stays open. A rule can ask without code: the `ask_operator` action takes `text` (with trigger fields in braces), `options`, `channel`, `user`, `timeout` and a `topic`, and publishes `{"question", "option", "index", "trigger"}` there, or on `answers/<rule name>`, when the person picks. Generated agents are told about the call.

- **An agent can write to a person first, and offer a choice.** `await me.notify_user(text, options=[...], channel="telegram", user="123456789")` sends a message on Telegram, Discord or WhatsApp, or on the dashboard when no channel is named, from an agent on main or on a node, outside any chat turn. Telegram and the dashboard show the options as buttons; Discord and WhatsApp show them numbered, and the person replies with the number or the option's words. The pick comes back on the agent's own `agents/<id>/answer` topic as `{"id", "option", "index", "channel"}`, naming the id `notify_user` returns, from whichever channel the person answered on; every open dashboard marks the question answered and the activity feed records the pick. The message goes out on `agents/<id>/chat` as before, with `id`, `options`, `channel` and `user` beside the text, so the dashboard shows every one, and a channel that is not running logs the message's words rather than losing them. Each chat channel also has `send(user, text, options)` for a host program that holds one. Generated agents are told about the call. WhatsApp lets a business write first only within a day of the person's last message or through an approved template, and a numbered reply is matched to a question sent since the last restart; the dashboard card answers either way.
- **A model has an `active` version, which agents serve, and a `shadow` version on trial beside it.** `wactorz-artifacts activate imu-detector:3 --reason "auc 0.95"` marks the version a spawn gets when it names the model without a version; until one is marked, the bare name means the newest, as before, so nothing changes for a store without pointers. A new version stored after that changes nothing until it is activated, and activating an earlier one is the rollback. `shadow imu-detector:4` marks one to run on the same input, acted on by nobody; `promote imu-detector` makes it active and clears `shadow`; `clear active|shadow NAME` unsets one. `NAME:active`, `NAME:shadow` and `NAME:latest` name those versions in any reference. Each move records who and why, and `list` and `show` say where the pointers stand; a move to where a pointer is, or a shadow on the active version, is refused, and a version a pointer names cannot be removed until the pointer is moved. The same verbs work in chat as `/artifacts activate|shadow|promote|clear`, from an admin channel. An agent that named the model, or `NAME:active`, follows the pointer and is pinned to where it stands when restarted; one that named a version keeps it. Main publishes where every pointer stands, retained, on `models/<name>/active` and `models/<name>/shadow`, at start and within seconds of a move made by the command beside it, at once for one made in chat, and each move is a line on the feed. The store's index is now format 2; format 1 is read as having no pointers and written back as 2. `docs/design/model-pointers.md` records the decision, and the rest of the model loop builds on it.

- **The dashboard's chat box completes slash commands.** Typing `/` lists the commands the chat answers, each with how to type it and what it does, narrowed as you type; ↑ and ↓ move through the list, Tab or Enter completes the highlighted one (with a space when arguments follow), and Esc closes it. Enter on a command you have typed out in full sends it, as before. The list comes from the new `GET /api/commands`, which asks the orchestrator answering the chat, so it holds what will be answered: an orchestrator of your own can describe its commands with a `command_forms()` method. `/help` is now built from the same descriptions, so the two cannot drift; it lists `/packages`, `/nodes run`, `/agents restart` and the `/artifacts` verbs it used to leave out or put under another heading.

- **A library agent's code goes with it to a node.** `/migrate imu-anomaly rpi-kitchen` no longer needs the agent's code copied to the node, `PYTHONPATH` or `WACTORZ_AGENTS` there: main sends the folder the agent's module is in (its `.py` files, or the package for a module inside one) inside the signed spawn, the node checks it against its SHA-256, writes it under `<state>/..bundles/` and builds the agent from it, after installing the packages the agent lists in `requires={"packages": [...]}`. The rule this rests on is stated in the library guide, and in what main and the planner are told about the code they write: **an agent's own code lives in its own folder**, and everything else it imports is the standard library, `wactorz` or a package pip installs. A folder that imports code of the main machine's from anywhere else is refused before anything stops, naming the import; so is one over 1 MiB of Python, or a module whose name another agent on the node already uses. Changed code sent again replaces the old on the node. A node with the agent installed itself is sent no code, and a node from before this release, whose manifest does not say `code_bundles`, is refused the move with the advice to deploy it again.

- **Library agents run on nodes, and move there and back.** A function declared with `@wactorz.agent` or an `Actor` subclass registered with the system can be spawned on a node with a `type: "module"` spawn config naming its target, and `/migrate <agent> <node>` moves one that started with the system, with its state and its blobs — a model it persisted among them. The node builds it from the package installed there, so it needs the code on its path and the target named in `WACTORZ_AGENTS` in the runner's environment or as a `wactorz.agents` entry point; a node reports the targets it can build in its manifest (`agents`), and main places a library agent only on a node that names the target, refusing any other with what to install. On the node the agent subscribes, publishes, persists and answers tasks as on main, and has no model (`me.llm` is `None`). An agent the spawn registry places on a node is not started on main at a restart as well. `AgentPlugin.build(mixin=...)` and `AgentSpec.build(actor_class=...)` are how a host puts its own class in front of an agent's. The models a library agent names with `models=` or `MODELS` go with it as artifacts: main pins them when it sends the agent, and the node fetches them by hash before it builds the agent, so `examples/imu_anomaly/` moves with `imu-detector` and nothing is copied by hand. `persist_bytes` and `recall_bytes` keep raw bytes as text in an agent's state, for one that has nothing else to store them with.

- **The IMU example keeps its model on main, and loads it by name.** `examples/imu_anomaly/train.py` now saves the model as two named arrays in `imu_model.npz` (`mean` and `inverse_covariance`) and stores it as `imu-detector` with the artifacts store, in the `state/` folder beside the scripts, which every script of the example now runs with wherever it is started from (`--state-dir` stores it elsewhere). The agent names it with `models={"model": "imu-detector"}` and reads it with `await me.load_model("model")`: no pickle and no model class to import, so loading it runs nothing from the file and a node can fetch it by name. An agent built with `spec.build()` and called as a function, outside a running system, now finds its declared models on its first `load_model` too, so the notebook and tests call the detector without starting it.

- **Main knows which models are kept, and uses them in the agents it writes.** `/artifacts` lists the models kept with `wactorz-artifacts`, the newest version of each with its format, size and what was said of it, and `/artifacts <name>` every version of one. Main's model is given the same list before each turn, with how a spawn names one (`"artifacts": {"model": "imu-detector"}`) and reads it (`agent.artifact_path`, `await agent.load_model`), so asking for an agent that uses a model gets one that names a model that is there. Main's prompt also no longer says that numpy arrays are dropped when an agent moves: they go with it.

- **A library agent names its models, and loads them safely.** `@wactorz.agent(..., models={"model": "imu-detector:3"})` and `MODELS = {...}` on an `Actor` name artifacts kept with `wactorz-artifacts`; each is found in main's store before `on_start`, and an agent whose model is not stored does not start. `me.artifact_path("model")` gives where the file is, `await me.load_model("model")` reads it once, off the event loop, the way that runs no code from the file (`npz` and `npy` with `allow_pickle=False`, `safetensors` as numpy arrays, a `state_dict` with `weights_only=True`, ONNX as an `onnxruntime.InferenceSession`, `raw` as bytes), and refuses a pickle, joblib file or whole torch module unless given `allow_code=True`. Generated agents have the same `await agent.load_model(...)`. Main's `ArtifactService` is now `main.artifact_service`, so every actor's `artifacts` reads the same.

- **An agent opens the models its spawn names: `agent.artifact_path("model")`.** A generated or catalogue agent whose spawn config says `"artifacts": {"model": "imu-detector:3"}` gets the path of that model on the host it runs on, on main as on a node, and loads it with whatever reads it: `onnxruntime.InferenceSession(agent.artifact_path("model"))`, `np.load(...)`, `YOLO(...)`. A directory artifact, such as a model with its tokenizer, is unpacked once into `<state>/..unpacked-artifacts/`, taking only files and directories and nothing that would land outside it; `wactorz-state export` leaves the unpacked copy out. `agent.artifacts` lists what the spawn named. A spawn on main is pinned to the version it means and refused when an artifact is not stored, as one sent to a node already was.

- **`wactorz-artifacts add` says which file it refused and how to store it anyway.** Adding a pickle, a joblib file or a whole torch module without `--allow-code` now names the file and ends with `Add --allow-code to store it anyway.`

- **A node fetches the models its agents name, once, and keeps them.** An agent spawned on a node can name artifacts kept with `wactorz-artifacts` in its config, `"artifacts": {"model": "imu-detector:3"}`. Main pins each to the version and the bytes it means when the spawn goes out, and keeps that, so a restart or a move later runs the same model rather than whatever is newest by then. The node keeps what it fetches in `<state>/..artifact-cache/` across reboots, asks main on `nodes/<node>/artifact_request` only for what it lacks, and starts the agent once every file is there and matches the SHA-256 the signed spawn names; a cached file that no longer matches is fetched again. Main answers in chunks on `nodes/<node>/blob/<sha256>`, reading the file a chunk at a time, and only for artifacts an agent placed on that node names. A spawn naming an artifact that is not stored, or one over `WACTORZ_ARTIFACT_MAX_BYTES` (256 MiB), is refused before it is sent; one that never arrives leaves the agent unstarted, and a migration is put back where it was. `WACTORZ_NODE_ARTIFACT_CACHE_BYTES` (1 GiB) bounds what a node keeps of models no agent there names any more.

- **Models kept on main, by name and version: `wactorz-artifacts`.** `wactorz-artifacts add detector.onnx imu-detector` keeps a model as `imu-detector:1`, the next add as `imu-detector:2`, and `imu-detector` or `imu-detector:latest` names the newest. Each file is kept once, under its SHA-256, in `<state>/..artifacts/`, which `wactorz-state export` includes; `list`, `show`, `remove` and `verify` look after them, and work while the server runs. The format comes from the file's ending (ONNX, safetensors, numpy, GGUF, TFLite, skops) or `--format` (`state_dict`, `raw`); a directory, such as a model with its tokenizer, is kept as one archive that hashes the same on every machine. A pickle, a joblib file or a whole torch module runs code when it loads and is refused unless `--allow-code` is given. `--meta key=value` records where a model came from and how good it is.

### Changed

- **One node's agents can no longer take main's model to themselves.** Main answered model calls and history reads from nodes one at a time, so an agent on a node calling in a loop, such as model-written code in the sandbox, spent main's budget as fast as the provider answered and held every other node's calls behind its own. Main now answers several at once, a few per node, with history reads beside model calls rather than behind them, and each node gets so many a minute: `WACTORZ_BRIDGE_CALLS_PER_MINUTE` (60) and `WACTORZ_BRIDGE_HISTORY_PAGES_PER_MINUTE` (600), `0` for no limit. Past the rate, or with too many already waiting, a request is refused at once: a model call comes back as `[LLM error: ...]` saying why, a history read fails and the node's log says so, and the dashboard says it the first time for each node, naming the setting.

- **Main takes a node's word only from that node.** Every node may publish under any agent's topics, so the first reply on a task's reply topic answered the task, whichever node sent it, and a manifest published under any agent's name became what the planner read about that agent. Code on one node, the sandbox included, could answer for another node's agents and write what the planner was told. A node now signs everything it publishes with its node key, and main checks the signature against where its own records place the agent: a task's reply, an agent's manifest and the data samples recorded for the planner count only from that agent's node, and a node's heartbeat and reports only from that node. A reply from anything else is passed over, and main goes on waiting for the real one. Main now reads its own agents' manifests from the agents, never from the broker. A task goes to the node main placed the agent on, not to whichever node's heartbeat lists it. Each heartbeat is taken once. **After upgrading, deploy every node again: `/deploy <node>`.** With `WACTORZ_NODE_SIGNING=enforce`, the default, a node deployed before this is sent no tasks and has its manifests and replies refused until then, and a spawn, a plan's step or a `/migrate` to it is refused at once, saying so. Its heartbeats still keep it online, so its agents are not removed, and the chat says it needs deploying again; a notice still waiting when the node is deployed again is dropped. While main runs, the dashboard shows a node's agents as main took them from its heartbeat, not as the heartbeat claims. With `warn` everything is taken as before, and the chat and the log say so.

- **The compose stack runs the sandbox node with the app.** `docker compose --profile python up -d` now also starts `sandbox-env` and `wactorz-sandbox`, and code the model writes runs there. With a node account on the broker, the broker's access list names who may use it: **a client of your own that connects to the compose broker with an account of its own, other than Wactorz's, needs it listed in `WACTORZ_BROKER_ACCOUNTS`**, or it loses access. `WACTORZ_MODEL_CODE_NODE=main` in `.env` keeps the code on main and leaves the sandbox idle, with no account.

- **A package not on the list is installed only when you say yes.** The packages an agent installs are usually named by the model, and a plausible guess at a name is what a typosquat is published to catch; whatever it was, it was installed on main and on every node the agent went to. Now a package is installed at once only when it is on the list: what the catalogue and the examples install, the packages the installer knows by their import names, those in the new `WACTORZ_PIP_ALLOW`, and those you have allowed. For anything else the dashboard shows a notice naming the agent and the packages, with **Install** and **Refuse**, which stays until you answer; the question is also in the installer's thread in Chat, which opens while it asks. **Install** allows them from then on; **Refuse**, or no answer within two minutes, means the agent is not started or sent, and the dashboard says why, and a question nobody answered closes as "No answer in time". For ten minutes after either, the same package is refused without asking again, so a model retrying the spawn does not repeat the question; allowing it lifts that. Only a press on the dashboard counts, never an answer published on the broker. **`/packages`** shows the list, `/packages allow <name> …` adds to it and `/packages forget <name> …` takes off what you added, for agents placed from then on, since one already saved is restored with the packages it was placed with; `/deploy-pkg` in the terminal allows what it names. A move to a node with `/migrate` clears the agent's packages before it stops; an agent restored at start is not asked about again, so an unattended restart never waits on you or drops an agent. **An agent you already run that installs an uncommon package asks once, the next time it is spawned or moved somewhere new.** Any agent's question with options now stays up as a notice with its buttons until it is answered, and an agent that cannot be messaged opens in Chat while it is asking something; typing to it there is refused. Also: `WACTORZ_PIP_INDEX_URL` sends every install to one index, such as a private mirror, and an install on a node over SSH is refused, rather than made into the system Python, when the node has no virtualenv and none can be made.

- **The assistant checks on a node by named operation, and a command for a node is yours to type.** Main's model could send any shell command to every configured node, so one crafted email, web page or device name it read could run commands there. It now asks for one of a fixed set of operations that only read — `uptime`, `disk`, `memory`, `temperature`, `os`, `network`, `python`, `packages` and `node-log` — and a request for a command of its own is refused with the way to run one. **To run a command on a node, type `/nodes run <node> <command>`**; it uses the node's deploy target as `/deploy` does, and logs the whole command. Only main may now send the installer to a node: another agent asking is refused, where before any agent in the process could. A command is no longer run when none is given, and one that does not finish within five minutes is no longer waited on for ever.

- **The check on generated code reads names, not spellings.** Before a model-written agent runs, its code is now parsed and each name read through the code's own imports, so `os . system`, `import os as o; o.system`, `from os import system as run`, `getattr(os, "system")` and `f = os.system` are all refused as `os.system`, where a pattern over the text let each of them through. `exec()`, `compile()`, `importlib.import_module()` and `os.unlink()` join the blocked list; so do reaching into `os`, `builtins`, `importlib`, `shutil`, `socket` or `subprocess` by a name the check cannot read (`from os import *`, `getattr(os, name)`, `vars(os)`, `os.__dict__`) and the attributes that lead into the interpreter (`__builtins__`, `__globals__`, `__subclasses__`, `__code__` and their like). A blocked name inside a string no longer refuses anything. Catalogue agents, which skip the check, are unaffected.

- **The doc-to-pptx agent builds its deck in Python and keeps to your documents.** The deck is assembled with `python-pptx`, installed with the agent, so Node.js, `npm` and `pptxgenjs` are no longer needed and nothing is fetched or run in a shell while converting. The file to convert and the deck written were any paths a request named, and requests are written by a model from whatever it was reading, so a crafted email or page could have a file's text sent to the model or a deck written over another file. The agent now reads only inside the *document folders*, those named in `WACTORZ_DOCUMENT_DIRS` (separated like `PATH`) or, when unset, your Documents folder, and files attached in the chat; and it writes only a `.pptx` file inside a document folder, or to a private temp folder when no `output_path` is given. Nothing under the state directory is reachable, symlinks are followed before the check, and a refusal says which folders are allowed. An attached file is passed on by its upload id (`file_id`): the model is now told each attachment's id beside its name, `[attachment: report.pdf (upload <id>)]`. A path outside the folders that used to work is refused: move the file into Documents, attach it, or name its folder in `WACTORZ_DOCUMENT_DIRS`.

### Fixed

- **A page opened on the chat shows the conversation it opens on.** Opening the dashboard on the chat -- a fresh run's sign-in link, or a refresh -- drew the chat before any agent had arrived, and when the agents did, the conversation it settled on was highlighted in the list but the chat itself kept showing nobody's, a bare `@` with no messages. It now shows that conversation, with its history.

- **The stop button goes once a command typed in an agent's thread is answered.** A command such as `/agents` typed in the `catalog` thread is answered by main, under main's name, but the dashboard waited for a reply from `catalog`, so the stop button stayed up and Send stayed disabled for a minute after the answer had arrived. A command's turn now waits on main.

- **Settings scrolls from the edge of the window.** The view was capped at a reading width and scrolled inside that width, so on a wide window its scrollbar sat in the middle of the page and the space beside it did not scroll. The cards keep their width; the view now spans the page.

- **Server speech works again.** Microsoft's read-aloud service, which edge-tts speaks to, began refusing the edge-tts release the lock took, so every reply meant to be spoken failed with `403` and the browser fell back to its own voice. `wactorz[tts]` now needs edge-tts 7.3.1 or later, which it accepts, so an install that already had an older one is upgraded rather than kept.

- **`/agents` with anything after it works in the dashboard's chat.** `/agents restart <name>`, `/agents stop <name>`, `/agents delete <name>` and `/agents <keyword>` were answered by the server's own list of running agents, so the agent was not restarted, stopped or deleted, and the list was not filtered. Main answers them now, as it does on the other channels; `/stop` and `/delete` already worked. Where nothing else answers `/agents` (the minimal profile, or an orchestrator of your own that does not), the dashboard still lists the running agents.

- **A message in the feed can be copied.** A long or multi-line row opened or closed on every click, including the one that ends dragging to select its text, so selecting it closed it again. Selecting text no longer toggles the row, a click inside its opened text leaves it open, and an opened row has a Copy button for the whole message (where the browser allows the clipboard: over HTTPS, or on `localhost`). The row now opens from a ▸ toggle of its own, at the end of its line; a click elsewhere on it still opens it. A row too short to open shows all of its text, wrapping where the line is too narrow, instead of ending in an ellipsis that hid the rest. On a phone each row's text takes a line under its time and agent, and the feed's controls wrap onto a second line instead of running off the edge.

- **A node's routine reports are heartbeats in the feed.** Every report from a remote node added a "node online · n agents" row. Only a node coming online, heard for the first time or again after going quiet, is shown that way now; its other reports are heartbeats, hidden with the agents' heartbeats unless "heartbeats" is switched on.

- **The dashboard's small text is readable, and keyboard focus shows everywhere.** Times, hints, small labels and placeholders were white at as little as 18% opacity, below the 4.5:1 contrast WCAG asks of text; they are now at the dimmest that meets it, one colour for all of them. Every text field shows a ring when it has keyboard focus, as the buttons do, where some showed only a faint change of border. The chat's conversation and the feed take focus, so the keyboard can scroll them. Opening the audio or the "Clear stored state" popover moves focus into it, so the keyboard reaches its entries (it sits at the end of the page); Escape brings focus back. Shift+Tab from outside a dialog lands on its last control, as Tab lands on its first, where it could land on another; and a disabled button is no longer a stop in a dialog's Tab order. The host bar's CPU and memory bars and the spend-limit bar are no longer read out beside the values that say the same.

- **The dashboard says more to screen readers.** An agent's card is an item of a list named "Agents", named after its agent, and its buttons say which agent they act on ("Stop weather", "History of weather"); the nodes panel is a list of nodes the same way. The view buttons are a navigation landmark, the open view is the page's main content, and the chat is a conversation log, so new messages are read out. The connection badge is read out when it changes, so losing the server is heard as well as seen. A toast that asks a question is a group named after the agent asking. The header's popovers no longer claim to be menus, which promised arrow-key navigation they do not have; they are named after the button that opens them. The confirm dialog reads out what it is about to do along with its question.

- **Main's streamed replies no longer show the blocks it acts on.** When main's model starts, deletes or asks an agent, it writes a `<spawn>`, `<delete>` or `<delegate>` block holding JSON into its reply. Replies through the API had them removed, but a streamed reply, as the dashboard, the CLI and the chat stream route get it, showed each block as raw JSON before the line saying what was done. The stream now leaves them out as it goes, and the dashboard also removes them from replies recorded with them.

- **The dashboard says "Disconnected…" when it has lost the server or the broker.** The header badge read "◎ Demo fallback" then, though the dashboard has no demo mode.

- **The sign-in page no longer sends you to another site.** Its `next` address had to start with a single `/`, but a tab or newline after that slash got through: a browser drops those characters before reading an address, and so does the server's redirect, so a link to `/login?next=/%09/elsewhere.example` led whoever signed in, or was already signed in, to `elsewhere.example`. Any control character in `next` now sends you to the dashboard instead.

- **Reading a reply to an agent's question takes time in proportion to the reply.** A choice sent on Telegram, Discord or WhatsApp is read as a number when it looks like one, and the pattern that checked took time in the square of the reply's length on a long run of spaces, while every agent waited. The channels' own limit on a message's length kept that short; it is now linear whatever the length.

- **An agent described by a prompt alone is an LLM agent everywhere.** A spawn with a `system_prompt`, no `code` and no `type` ran as an LLM agent when main started it directly, but a spawn the model wrote in chat was skipped as "dynamic agent has no code", a spawn of one on a node or a move there was refused as having no program, and one named like a catalogue agent got the catalogue's agent instead. Each of them now reads it as an LLM agent, as if it said `"type": "llm"`: it runs, on main or on a node, and a plan's summary calls it one.

- **An agent spawned under a catalogue agent's name runs as the kind it was asked to be.** A spawn named like a catalogue agent, such as `weather-agent`, started the catalogue's agent in its place whatever its `type`, so an LLM, rule, scheduled, Home Assistant or module agent of that name never ran. The catalogue's agent now stands in only for code the model wrote (`dynamic`, the default) and for a `native` spawn, so that a maintained agent is still not rewritten every time it is asked for; any other kind runs as written. `"replace": true` still spawns it as written, whatever its type.

- **The images and locked installs take certifi 2026.10.19, pip 26.2.2 and Pillow 13.0.0.** certifi drops the emSign root certificates whose intermediate keys were compromised (GHSA-6q48-6c7w-9gw2), pip carries that certifi for its own downloads, and Pillow 13 fixes out-of-bounds reads and writes in its GIF, TIFF, JPEG, EPS and PDF handling. Pillow 13 needs Python 3.11, so an install on Python 3.10 keeps Pillow 12.3, for which no fix exists.

- **The manual agent judges a link by its host.** A search result counted as ManualsLib's, or as one of the trusted manual sites, when the site's name appeared anywhere in its URL, so `https://elsewhere.example/?r=manualslib.com` was ranked as a trusted source and had `/download.pdf` added to it, and a link that merely mentioned a search engine was dropped. The agent now compares the link's host, or a subdomain of it, with each site. Every download was and still is checked to reach a public address only.

- **The planner can put an agent on the node you name, and knows a machine measures itself.** Asked to "spawn a CPU monitor agent on raspberrypi", it looked only for an MQTT topic or a Home Assistant entity publishing the CPU, found none, planned an agent whose only job was to ask you for one, and placed it on the sandbox, since its step named no node. Both of its prompts now list the nodes: what each machine is, what it runs, which one takes code the model writes, and which cannot take an agent now and why. A step may name one of them as its `node`. They also say that an agent reads the machine it runs on with `psutil`, which every node has, so a request about a machine's own CPU, memory or disk is planned as an agent there; when the request names a node, Home Assistant is not searched for it. A plan that cannot be built now says what is missing, instead of spawning an agent to ask.

- **The add-ons' embedded broker no longer locks the add-on out once a node has an account.** Its access list was generated before the add-on's own broker account was named, so it gave the whole broker only to clients with no account, and the add-on, which connects with one, could reach nothing on its own broker as soon as a deploy target was configured. The account is now named first.

- **A message to an agent on a node is delivered just after the server restarts.** For the first few seconds, until the node next reported, `@agent` for an agent running on a node got "Agent @agent not found.", though the node had kept it running. Until a node reports after a start, main now routes to it the agents it placed there.

- **Deeply nested generated code no longer takes the process down on Windows.** The safety check parses an agent's code before it runs, and CPython's parser recurses once per level of nesting, stopping itself with an error only if the stack lasts that long. A thread on Windows gets a megabyte, which code nested thousands of levels deep uses up first, and the overflow killed the whole process, every actor in it. The parse now runs on a thread with room enough to reach the parser's own guard, and whatever parses is measured: deeper than the tokenizer's own bracket limit, it is refused as nested too deeply, so the compile that would follow on the ordinary stack never sees it.

- **A node whose heartbeat cannot be built or sent now says why.** The failure was retried silently, so a node missing from the dashboard was a silence with nothing to read; it is logged once per distinct reason.

- **An agent on main can no longer type commands as you.** A task marked as coming from an interface, as the Reachy robot marks what it hears, is answered as your own message: slash commands run, and spawn and delegate blocks in the reply are acted on. Main took that mark from any agent in its process, so code the model wrote could send `/nodes run`, `/packages allow` or `/deploy` and have them run, getting round the checks that keep a command for a node and an unlisted package yours to decide. Main now takes it only from a catalogue agent still running the catalogue's own program, and answers anyone else with an error saying why; the Reachy agent running on main is unaffected unless it is running a repair of its program. (On a node it has no route to main's full path, before or after this: main does not take tasks from nodes.)

- **A node can no longer make main forget another agent.** Every node may publish under `agents/#`, and an empty retained manifest there was taken as the agent saying it had gone: main removed it from its spawn registry and from its node's desired state, so a node could delete any agent, on main or on another node, and it would not come back at the next start. Now a withdrawal for an agent still running on main is ignored, and one for an agent on a node waits for that node's next heartbeat, which only that node can publish, and is taken only if the heartbeat no longer lists the agent; a node that has gone quiet holds it until it speaks again or main gives up on the node, which removes its agents anyway. Only for a node main does not know at all, such as one that was down when main started, is a withdrawal taken at once. An agent that ends itself is removed as before, a heartbeat later on a node.

- **What the assistant asks the installer for reaches it.** A request the assistant wrote for the installer — to install or check a package, or to check on a node — was sent as text, which the installer read as an install with no packages, so every one failed with "No packages specified". The installer now receives the request as written.

- **A repair is the model's code, wherever it runs.** When a crashing agent asked the model to repair it, a catalogue agent's repair was compiled past the safety validator, as the catalogue's own code is, and kept that trust in the spawn registry and in the Supervisor's restart, so the model's code ran unscanned on main from then on. A repair now always meets the validator, and an agent running one is no longer trusted, there or after a restart. A repair also may not import a module the agent's own program did not, beyond standard modules that only compute such as `json` or `math`: one that reaches for `subprocess`, a socket, an HTTP client or `asyncio`, which starts processes and opens connections of its own, is refused and counts as a failed round, and the model's next attempt is told why. And the error a repair is asked to fix, which can carry text the agent was processing, now reaches the model set apart and named as data, never instructions. **A catalogue agent whose repair needs what the validator refuses now fails instead, and says why;** respawning it from the catalogue restores its own code.

- **An agent leaving a node runs main's program, not the node's.** When an agent came back from a node, or moved from one node to another, main started it from the config the node handed back, program included — generated code, or a library agent's bundle: a node that had been compromised only had to wait for one of its agents to be moved to have its own code run on main — past the safety scanner, for a catalogue agent, whose trust main restores from its own records — or on another node, signed by main. Main now takes only the agent's state from the node and places the agent from its spawn registry entry, or for a library agent from its own copy of the code; a program that differs is discarded, and the announcement of the move says so. A repair the node made reaches that entry through the existing code refresh, which now also drops a catalogue agent's trust, since the repaired program is the model's. An agent main holds no program for can no longer be moved off its node, and `/migrate` says so before anything stops. A move from one node to another is now checked before the source stops the agent, as a move from main is: a target that cannot take the agent or its models refuses it while it still runs.

- **The dashboard reads one reply aloud at a time, and stops when asked.** A reply spoken by the server started over the one still playing, so two answers talked over each other; turning speech off silenced only the browser's own voice, and a reply already on its way began anyway; and Stop ended the turn while the page went on reading it. New speech now stops the old, audio that arrives after newer speech or a stop is dropped, and both the speech toggle and Stop silence either voice. The ambient sound stays down from one reply to the next instead of rising between them.

- **A reset reaches the agents on nodes, and one agent's chat reset takes its files.** Resetting chat history, agent state or metrics cleared main's records and the agents in main's own process; an agent on a node kept its conversation, its state and its counters there, and its next turn or heartbeat put them back. Main now asks each node concerned to clear its own copies, over a signed command the node answers, and `POST /api/reset` says which nodes did (`nodes`: cleared, no answer, offline, or older release — a node from before this release needs deploying again). A chat reset for one agent also deletes the uploaded files only that agent's thread referred to, where it used to leave every upload in place. A state reset also restarts each agent it covers on a node, and each the supervisor runs on main, the system's own agents excepted: one that keeps working values in memory read them from the file at start, and went on with them, writing them straight back.
- **Storing the same model twice at once keeps both versions on Windows.** Two `wactorz-artifacts add` of the same bytes at the same moment each wrote a copy and renamed it onto the same stored name; on Windows the second rename was refused while the first still held the file, and that add was lost. The second now finds the file in place and drops its own copy, as the bytes are the same.
- **A migration that cannot send the agent's model refuses before the stop.** The models an agent names were pinned by the spawn, after main had stopped the agent, so a model removed from the store since the agent started left `/migrate` reporting "waiting for it to confirm" over an agent that was running nowhere. They are now pinned with the other checks, before anything stops, and a missing one refuses the move with the agent still running on main.
- **A failed put-back is said, and does not stop the sweep.** When the target never confirmed and main could not start the agent on its source again, the error stayed in the log: the dashboard heard nothing, and every other agent due in the same sweep was skipped. The failure is now announced on the dashboard, with the reason and where the agent's state is kept, and the sweep goes on to the next agent.
- **A library agent that came home is started once.** After a move to a node and back, main restored the agent from its record and the plugin's own supervision started it again a moment later, the first copy only to be stopped. A plugin with a record in the spawn registry is now left to that record.
- **`publish_imu.py` publishes to the broker `MQTT_HOST` and `MQTT_PORT` name**, as the system does, instead of `localhost:1883` always.
- **A node starts an agent once, however many messages ask for it.** Main sends a spawn and the node's desired state, which lists the agent, at the same moment. A start that installs packages or fetches a model takes a while, and the desired state arriving meanwhile started the agent a second time: the two waited on the same model, only one received it, and the other reported `Did not start '…': its artifacts did not arrive` a minute later, over an agent that was running. A spawn for an agent the node is already starting is now ignored.
- **A pipeline reads a sensor by the fields it really sends, and a model by the arrays it really holds.** The planner sampled live payloads only from topics an agent declares, so a device or script publishing straight to the broker — `examples/imu_anomaly/publish_imu.py` on `sensors/imu/left-wrist` — was never sampled, and the agent it wrote read `accel_x` from payloads that carry `ax`: it ran, and did nothing. The planner now also samples, for a few seconds, the topics the request names (`sensors/imu/#` included) and shows their fields. `/artifacts`, main's prompt and the planner's list each model's arrays with their shapes, read from the file's header without loading it (npz, npy and safetensors: `imu-detector:1 (npz, 1.2 KB); arrays mean[3], inverse_covariance[3x3]`), and both are told to read a model by exactly those names. A generated agent whose fields were guessed logs a payload's keys the first time they do not match, rather than staying silent. And a step whose code loads its one model by a key other than the one its spawn names it under (`load_model("imu_model")` beside `"artifacts": {"model": ...}`) has the model named under both, rather than failing in `setup()`.
- **A pipeline's agents can use the stored models too.** A request that becomes a pipeline is designed by the planner, whose prompt listed the only methods a generated agent has, and did not list the model ones: an agent asked to flag IMU readings with `imu-detector` came out without the model, and published nothing. The planner is now told about `await agent.load_model(...)`, `agent.artifact_path(...)` and the `artifacts` field, and is shown which models are kept, as main is. A step whose code reads a model its spawn does not name is reported with the plan.
- **`wactorz-artifacts` says which store it used.** Its default is `./state` in the folder it runs from, so run from another folder it kept models where Wactorz never looks, and `/artifacts` listed none. `add` and `list` now print the store's path, and `add` warns when it had to make a new state directory, naming `--state-dir` and `WACTORZ_STATE_DIR`.
- **A Wactorz command typed into chat is answered as one, and never said to have run.** `wactorz-artifacts add model.npz yolo-model` typed into chat reached main's model, which has no way to run it and answered that the model was now stored, though nothing was: the file did not even exist. Text that starts with `wactorz-artifacts`, `wactorz-state`, `wactorz-reset` or `wactorz-node` is now answered before any model sees it, on the dashboard, while streaming and on chat channels alike: it says the command is for a terminal on the machine Wactorz runs on, that nothing was run, and, for `wactorz-artifacts`, which models are kept now. Main's prompt also says it cannot add, remove or change a stored model and must never say one was.
- **Dates, sets and tuples go with an agent, and come back as they were.** A node keeps an agent's state as JSON, and a migration carries it as JSON in both directions. A `datetime`, `date`, `time` or `timedelta`, and a `set` or `frozenset`, has no JSON form, so it was dropped from a node's state file with a warning, and a migration refused to move an agent holding one unless forced, then left it behind. A tuple and a dict keyed by numbers did travel, but came back as a list and as a dict keyed by strings, so an agent counting per hour found its keys changed after a move or a node restart. Each of these is now written in a marked form and read back into the value itself: on a node's state file, in the snapshot main sends a node, and in the one a node hands back. Plain JSON is written exactly as before, so existing state files read the same. A timezone travels as its offset from UTC, and a named tuple comes back as a plain tuple.
- **A migration whose agent does not start on the target is undone at once.** A node confirmed an agent it was handed as soon as its process started, even when its program had not compiled, or its state could not be upgraded, and so never ran. Main took that as a finished move and deleted the source's copy, leaving the agent nowhere. When the program did not start, or the node refused the install list, did not receive the agent's models and other blobs, or could not start the agent at all, nothing was sent, and the agent stayed down until the migration timed out. The node now answers each of these with a refusal that says why, stops a program that never ran instead of restarting it, and main puts the agent back on its source straight away and says why the move failed. An agent that starts and crashes later is still a matter for supervision, as before; a spawn that is not a migration is unchanged.
- **A migration is completed only by the node it was sent to.** Main took an agent back from a node, or counted a move as finished, on the strength of the migration's token alone. The token crosses the broker in the clear, so a node that could read it could hand back an agent main never asked it for, under another agent's name, or confirm a start on a node that had not started anything, after which the source's copy was deleted. The answer must now come on the topics of the node main asked, and name the agent it asked about; with each node on an account of its own, the broker lets a node write only to its own topics. An answer that does not match is logged and dropped without using up the token, so the real answer still completes the migration.

## [0.7.1] - 2026-10-13

Wactorz 0.7.1 makes Wactorz something you build on: bring your own agents, pipelines and orchestrator, run with or without a model or Home Assistant, and watch every agent and node over time.

### Highlights

- **Wactorz as a library.** Turn a function into a supervised agent with `@wactorz.agent`, declare pipelines in code, and start it all from a script, a notebook or a web app. Main and the planner build with your agents too.
- **No model required.** `wactorz --minimal` runs your agents and the dashboard alone, and the chat still answers `@agent` messages.
- **Your own orchestrator.** Swap what answers the chat for your own, a LangGraph graph for example.
- **Models travel with their agent.** Arrays, tensors and trained models are saved beside its state and move with it, checked by hash.
- **History on the dashboard.** Every agent and node card draws its trend, with the full history one click away.
- **Follow one answer.** Each chat turn carries an id through every agent and node it touches, straight into the logs.
- **Back up and move an install** with `wactorz-state export` and `wactorz-state import`.
- **Fixes** for migrations, agent cards, *Wipe everything* and five catalogue agents.

### Before you upgrade

- **Redeploy your edge nodes** with `/deploy <node>` to bring them this release's node changes.
- **0.7.0 cannot read the agent state 0.7.1 writes.** Keep a copy of your state directory if you might go back.

Scripts and dashboards that read metrics or the agent heartbeat should check the full changelog: `cpu` is gone from agents, HTTP metrics gain a `server` label, and the compose stacks move to Prometheus 3.

### Added

- **One seam between the chat and whatever answers it.** What answers a message typed into the dashboard is now an *orchestrator*, an object with three methods (`handle_turn`, `handle_turn_stream`, `commands`) defined in `wactorz.orchestration.Orchestrator`, and main is the first implementation of it: `MainOrchestrator` wraps main's existing entry points, sends a message from the dashboard, the command line or the REST API to the full one and a message from any other channel (Discord, Telegram, WhatsApp, or a channel the seam has never heard of) to the restricted one, and looks main up on every turn, so a main the supervisor has restarted is the one that answers. The dashboard's chat goes through it: a message that names no agent is the orchestrator's, and a slash command the dashboard does not answer itself goes to the orchestrator when it says it serves that command (`/dance` is now "Unknown command" at once rather than a question for the model). Naming an agent, `@main` included, still reaches that agent, and the lifecycle commands that need main itself (`/deploy`, `/migrate`, `/nodes`, the beta banner) still go to main. `wactorz_chat_first_reply_seconds` and `wactorz_chat_turn_duration_seconds` gain `kind="orchestrator"` for such a turn. Nothing a user sees changes with main running; this is the ground the next steps stand on: chat in the minimal profile without a model, and an orchestrator of your own, a LangGraph graph say, selected with `run(orchestrator=...)` or `WACTORZ_ORCHESTRATOR`.

- **Chat without a model, and an orchestrator of your own.** Every chat surface now goes through the orchestrator seam: the command line and the REST chat as the operator's own channels, Discord, Telegram and WhatsApp as a social channel that also says who is asking, so an orchestrator learns where a message came from and main keeps answering a bot through its restricted path. In the minimal profile, where no main runs, the dashboard chat used to answer everything with "Agent @main not found"; a model-free orchestrator now answers it: `@imu-anomaly {"ax": 9, "ay": -7.5, "az": 1}` sends the JSON to that agent as its task and shows the reply, `@name words` sends `{"text": "words"}`, bare text is answered with the running agents and how to address one, and `/agents`, `/topics`, `/nodes` and `/help` are answered from the registry; `/deploy` and `/migrate` say that there is no main and so no remote node. Discord, Telegram and WhatsApp run in the minimal profile too, as the interface or beside the dashboard; the command line and the REST interface, which answer lifecycle commands through main, do not, and such a run is headless instead. A deployment supplies its own orchestrator with `wactorz.run(orchestrator=...)` or `serve(orchestrator=...)`, an object or a class or factory called with the registry, or with `WACTORZ_ORCHESTRATOR=package.module:attr`, loaded the way a `WACTORZ_AGENTS` entry is; either wins over main and over the model-free one, and a target that cannot be loaded or is not an orchestrator refuses to start with the target in the message. `wactorz.Orchestrator`, `wactorz.DirectOrchestrator` and `wactorz.MainOrchestrator` are exported. The library guide has a new section, *Your own orchestrator*; the IMU example's README shows the minimal-profile chat.

- **Back up and move an install.** `wactorz-state export` writes a state directory to one archive — the database, each agent's state and blobs, uploads, the install's id and, unless `--no-secrets`, its keys (the node signing key and the broker's TLS keys) — and `wactorz-state import` puts one back. Export works while the system runs; import refuses while a server or node is running on the directory, refuses one with anything in it unless `--replace` (which keeps the old one beside it), and accepts only an archive holding exactly the files it lists, each matching its SHA-256, at paths inside the directory. Logs, the MQTT outbox and sign-in sessions are left out. An archive is code, since agents' state files are unpickled at start: import only your own. See *Backing up and moving an install* in the deployment guide.

- **Models, arrays and bytes are kept as files of their own.** A value an agent persists that is bytes, a numpy array, a torch tensor, `state_dict()` or module, or a scikit-learn, XGBoost, LightGBM or CatBoost model now goes to `<state>/<agent>/blobs/`, one file per key, with a marker in the state file where it was. It is written when its key is persisted rather than with every other key, so a model no longer rewrites itself each time a counter beside it changes. On a node, whose state file is JSON, such a value used to be dropped with a warning; it is now kept. A value changed in place is saved by persisting it again. A migration carries them: each blob goes beside the agent's state in chunks on `nodes/<node>/blob/<sha256>` (to a node) or `nodes/<node>/blob_return/<sha256>` (back to main), and is used only if its bytes match the SHA-256 the spawn or hand-back names. A value that runs code when it loads — a torch module, a joblib-saved model — goes from main to a node but never from a node, so such an agent on a node is refused unless forced, and keeping a `state_dict()` instead lets it travel. `WACTORZ_MIGRATION_MAX_BLOB_BYTES` (64 MiB) bounds what one migration carries.

- **One answer's log lines, together.** Each message a person sends — from the dashboard, the REST API, the command line, Discord, Telegram or WhatsApp — is given a turn id where it enters, and the id goes with everything done to answer it: main, the planner and the agents it asks, their model and Home Assistant calls, and a task sent to an agent on a node. Every log line written meanwhile names the turn and the agent at work, so `GET /api/logs?turn=<id>` returns the lines of one slow or failed answer, and `?agent=<name>` one agent's. An agent's error and log events carry the turn too. Loops an agent keeps running are outside any turn, so a turn ends with its answer. On the dashboard, each row of the activity feed shows its turn and the agent at work; clicking either shows only its rows, and the chip it leaves in the feed's toolbar shows everything again.

- **Alerts for failing agents, crash loops and spend.** Three more rules ship in `infra/prometheus/alerts.yml`: an agent recording more than ten errors in fifteen minutes; an agent its supervisor has slowed down after repeated crashes, on the server or on a node; and model spend past 80% of its limit, then critical once the limit is reached and model requests pause. Two new metrics feed them: `wactorz_actor_slow_restarts{actor_name,node}`, and `wactorz_llm_spend_usd` / `wactorz_llm_spend_limit_usd` by period, read off the event loop before each scrape is answered.

- **Trends on the dashboard.** Each agent card draws its messages per minute over the last hour, and its History button opens its history: messages and errors per minute, how long its messages wait and take at the 95th percentile, the size of its state and, for an agent that spends, its spend per hour, over the last hour, day or week, with a crosshair that reads every line at once and a table of the latest samples. Remote nodes are cards now rather than one line each: what the machine is (from its manifest), its devices, how it is doing now, a warning with the reason when it is throttled, and its CPU and free memory over the last hour; a node's history shows its CPU, memory, load, free disk, temperature and agents, and how often it was throttled. A node the page has not heard a heartbeat from yet is shown from the server's listing. `GET /api/history/agents?field=...` serves one field of every agent in one request, so the cards cost one request a minute however many agents there are.

- **A node says what its machine is.** Each node publishes a retained manifest on `nodes/<name>/manifest` when it starts and after an install: its architecture (one name per CPU on every system), operating system, Python, board or machine model, whether it runs in a container, its CPUs and memory within any container or unit limit, the disk where it keeps state and where its packages go, its accelerators (NVIDIA, Hailo, Coral, Apple silicon), the devices an agent can use (Bluetooth where BlueZ is reachable, a camera by its driver rather than any video node, microphone, speaker, serial, GPIO, I²C) and its installed packages. `/nodes` shows it beneath each node, `GET /api/nodes` serves it with the node's readings, for a placement check to read. `/nodes remove` clears it.

- **A node says how close it is to running out.** Each node's heartbeat now carries its swap, its one- and five-minute load, the free disk where it keeps agent state, its CPU's temperature and, on a Raspberry Pi, whether it is under-voltage, frequency-capped or throttled (from `vcgencmd`). Memory is read within the node's own limit: in a container, or under a systemd unit with `MemoryMax=`, a node used to report the whole machine's free memory, gigabytes where it had megabytes. `/nodes` shows the readings beside each online node (the dashboard's chat now answers `/nodes` with that same listing), the metrics history keeps them per minute, and they are what a placement check will read. A reading a node cannot take is reported as unknown, never as zero.

- **One way to ask an agent and wait for its answer.** Agents that needed another agent's reply each did the same thing by hand: mint an id, park a future, send a task carrying the id, wait, clean up. `Actor.ask(target, payload, timeout=60)` is that, once, on every actor, and `wactorz.ask(...)` is the same from host code beside the running system, a notebook cell, a web handler or a test. Both return what the agent answered, a decorated function's return value with a plain value wrapped as `{"result": ...}` and the correlation id stripped, and fail loudly where the hand-rolled copies returned `None` or an error dict: `LookupError` when no agent of that name is running, `RuntimeError` when the agent answered with an error or is not taking messages, `asyncio.TimeoutError` after the timeout. Nothing is left waiting in any case. A reply an actor is waiting for is now settled as it is received rather than from the mailbox, so an agent can ask another from inside its own handler, where the mailbox loop is busy with that very handler, and get the answer. `wactorz.ask` answers through a reply slot of the registry rather than an actor, so nothing is registered, listed or supervised on the caller's behalf. The dashboard chat answers a message-passing agent the same way: it used to replace the agent's `send` method with an interceptor to catch the reply, installed for the life of the agent; it now opens a reply slot for the turn and closes it after, and nothing of the agent is touched. Inside the package, main, the planner, the catalogue, the spawning code and the dynamic agents' `send_to` ask through the same call, where each kept a copy of the futures convention; what they return to their callers is unchanged, an error reply included, which `ask` raises as a `ReplyError` carrying the reply. The paths that key a reply by broker topic, a task sent to a node and a planner or actuator spawned to answer, keep their own futures, since no task message is sent for them. The library guide has a new section, *Asking an agent*, and the IMU example asks its detector this way from a script (`ask.py`), from its FastAPI route and from its notebook.

- **A metrics history that outlives a restart.** Every agent and node is sampled about once a minute into the database — an agent's state, memory, messages, errors, tasks, cost and its recent p95 waits and handling times; a node's CPU, memory and agent count — and `GET /api/history/agents/{name}` and `/api/history/nodes/{name}` return it. The samples are what the dashboard already knows, so nothing new crosses the broker, and an install without Prometheus, the Home Assistant add-on among them, now has trends at all. Kept for `WACTORZ_RETENTION_METRICS_DAYS` (7 by default) and pruned by the retention job; a metrics reset clears it.

- **How Home Assistant answers, and how a node agent's model requests travel.** Home Assistant WebSocket requests are counted by command and outcome and timed (`wactorz_ha_requests_total`, `wactorz_ha_request_duration_seconds`), and so is connecting to it, with failed attempts counted (`wactorz_ha_connect_duration_seconds`, `wactorz_ha_connect_failures_total`): a slow or failing Home Assistant showed only as slow agents. An agent on a node reports, in its metrics frame, what its model requests take there through main and back how many main never answered in time, and how many could not be sent at all (`llm_round_trip_p50_s`/`p95_s`, `llm_timeouts`, `llm_unsent`); the model's own time was already measured on main.

- **How long an actor's messages wait, and how long it takes over them.** Every actor takes its messages one at a time, so a slow handler holds up everything behind it. Each message's wait in the mailbox (`wactorz_actor_queue_wait_seconds`) and its handler's time (`wactorz_actor_message_duration_seconds`) are now recorded per actor, leaving out heartbeats and status pings, and an actor's metrics frame carries their recent p50 and p95, so actors on a node report them too.

- **Your registered agents are building blocks for main and the planner.** An agent declared with `@wactorz.agent` or registered as an actor class was run, supervised and shown on the dashboard, but main did not know it could start one that was not running, and the planner's prompt never offered it, so a pipeline that needed what it does got a freshly written dynamic agent instead. Main's system prompt now lists the registered agents that are not running, each with the one spawn config that starts it (`"type": "module"` and its registered target), and the planner's prompt carries a *registered agents* section with each one's description, topics, schemas, whether it is running and that same spawn config, with the rule to prefer one of yours over a dynamic agent that does the same, to subscribe to what it publishes when it runs and to spawn it by that exact target when it does not. Registered targets only, as before: a spawn config can be model-written, and `type: "module"` refuses anything not in the registry. In chat, a JSON object typed after an agent's name (`@imu-anomaly {"ax": 9, "ay": 0, "az": 1}`) is now handed to a message-passing agent as the payload itself, the way another agent's `send_to` delivers it, so a function's return value is the reply; plain text still travels as `{"text": ...}`. The library guide has a new section, *From chat*, and the IMU example's `run.py --with-main` starts main, the planner and the catalogue around the detector so its README can walk through the discovery step by step, with `--llm fake` for a run that needs no API key.

- **The evaluation harness measures each profile, and the planner's real prompt.** `python -m wactorz.evalharness --profile minimal` assembles the prompts as an installation without Home Assistant sends them, where `--profile ha`, the default, is one with it; the `ha` and `actuator` call sites are skipped on `minimal`, since they exist only with Home Assistant, and a benchmark case may carry `expected_minimal` for a prompt whose right answer differs there, as the built-in intent cases now do. The `planner` category runs against the production pipeline-design preamble with the output format the planner appends at runtime, where it ran against a condensed stand-in, and its output budget is the planner's own, so a comparison between models, or between the two profiles, measures the prompt the system actually sends.

- **How long a person waits in the chat.** Every chat turn from the dashboard is timed on the server, until the first words of its reply (`wactorz_chat_first_reply_seconds`) and until it is complete (`wactorz_chat_turn_duration_seconds`), labelled by where it went: a command, an agent in this process, one on a node, or a name nothing answers to. A turn the person stops is not counted.

- **`/metrics` is served however Wactorz is started.** It was served only by the REST interface, which runs only with `INTERFACE=rest`: started from the CLI, from a library call or as the Home Assistant add-on, Wactorz had metrics and nowhere to read them. The dashboard's server, which always runs, now serves the same page at `/metrics` (port 8888 by default), behind the same key check as the rest of it; a scraper presents the key as `Authorization: Bearer`. The compose stacks keep scraping the REST port.

- **The dashboard's server shows in `/metrics`.** Its requests, the chat among them, were not counted anywhere: only the REST interface recorded its own. Both now record into the same `wactorz_http_*` metrics, told apart by a new `server` label (`rest` or `dashboard`), and `wactorz_ws_connections` says how many dashboard WebSockets are open. A WebSocket is counted but not timed, since it lasts as long as the connection. A query or alert on `wactorz_http_*` that should cover only the REST interface adds `server="rest"`.

- **What a generated agent's work takes, and how it ends.** Each `handle_task` is timed into `wactorz_agent_task_duration_seconds{agent,outcome}` and counted as completed, failed or timed out, and each `process()` cycle into `wactorz_agent_process_duration_seconds{agent}`, with `wactorz_agent_process_timeouts_total{agent}` for cycles that ran out of time. An agent's metrics frame carries the p50 and p95 of its recent tasks and cycles, so an agent on a node, which serves no `/metrics`, reports them too. The task counters were true only for a few built-in agents: a generated agent now counts its tasks, a task that times out is a failure, and `tasks_timed_out` (`wactorz_actor_tasks_timed_out_total`) says how many of the failures were timeouts.

- **Agents can version what they store.** An agent whose new version keeps its state in a different shape declares `STATE_VERSION` and an `upgrade_state(state, from_version)` function (a native actor: `state_version` and an `upgrade_state` method), and its state is brought up to date when it starts, before its own code runs, one version at a time. The version is kept in the state, so it moves with the agent between machines. The steps run on a copy and are written only once all of them have worked; one that fails leaves the stored state as it was and the agent does not start, with the step named. State newer than the code is left alone. Agents that declare no version are unaffected.

- **Wactorz as a library: bring your own agents.** An agent you already have runs supervised beside the built-in ones, with persistence, heartbeats and a dashboard card, without forking `app.py`. A function becomes an agent with one decorator, `@wactorz.agent(name=..., subscribes=..., publishes=...)`: it is called once per message on the topics it subscribes to and once per task chat or another agent sends it, what it returns is published, a plain function runs on a worker thread so a slow model never holds the event loop, and the function stays a function. An `Actor` subclass works as it always did, and the base class now has `subscribe(topic, callback)` and `window(topic, seconds)` of its own, on one shared broker connection closed when the actor stops, so a native agent no longer opens a connection per topic. Either is registered by passing it to `wactorz.run(agents=[...])` from a script, or awaiting `wactorz.serve(...)` inside a program that already has an event loop (a notebook, a web framework, a ROS node), where the host keeps its signals and its logging, `state_dir` is set for the run rather than written to the environment, a configuration that cannot start (a provider whose SDK is not installed among them) raises `wactorz.StartupError` instead of exiting the process and leaves the process as it was found, the host's own tasks are left running at shutdown whenever they were started (Wactorz marks its own and stops only those), cancelling it raises `CancelledError` once the system has stopped, a host with no logging configured still sees warnings on stderr, a loop that cannot watch sockets (Windows' proactor loop, uvicorn's default there) is refused with the flag that fixes it, the minimal profile builds no model unless one is named, `wactorz.system()` is the running system and `wactorz.spec_of(fn)` the declaration behind a decorated function, and cancelling the task stops the system; `Actor.publish(topic, payload)` is the public name for what an actor sends, naming it in `WACTORZ_AGENTS` as a `package.module:attr` target, or listing it as a `wactorz.agents` entry point in its package; a registered agent is supervised at startup, listed by `@catalog list`, restored after a restart, and may be spawned under another name with a `type: "module"` spawn config — for registered targets only, since a spawn config can be model-authored. The Home Assistant agents start only when `HA_URL` and `HA_TOKEN` are set (`WACTORZ_HA_AGENTS=on|off` decides outright), and `wactorz --minimal` (`WACTORZ_MINIMAL=1`, `wactorz.run(..., minimal=True)`) starts the monitor, the dashboard and your agents with no orchestrator, catalogue or installer, so no model API key is needed. `serve` runs no chat interface unless given one (`interface=`), so it never reads the host's stdin, and registers the agents and pipelines it is given for that run only; an agent named like a built-in (`main`, `monitor`, `installer`, `catalog`, the Home Assistant agents) is refused with an error instead of replacing it; a function's second parameter receives the actor only when it has no default or is annotated `FunctionAgent`, so `def detect(reading, threshold=4.0)` keeps its threshold; and a callback that returns a coroutine without being a coroutine function (a lambda, an object with an async `__call__`, an async function behind a plain decorator) has it awaited instead of dropped. `examples/imu_anomaly/` shows a trained model watching IMU readings on MQTT end to end, also inside a FastAPI app; `examples/llm_notes/` an agent calling the system's language model; `examples/yolo_watch/` a YOLO model as a snapshot-answering function and as a camera-reading actor. **Nothing changes for an installation with Home Assistant configured.**

- **Room for a LangGraph graph, an AG2 conversation or a training job inside an agent.** `concurrency=N` on `@wactorz.agent` and on `Actor.subscribe` runs that many messages of a topic, and that many tasks, at once, for a function that waits on a model or a job rather than computes; the default stays one at a time, in order. `Actor.state_dir` is the agent's own directory for the files `persist()` is not for: weights, a checkpointer's database, an experiment store. a decorated function's calls through `me.llm` are counted on its card and against the cost limit as they return, `Actor.record_llm_cost(...)` does the same for a model call made outside the system's providers, and two helpers do it for the common cases: `wactorz.core.integrations.langchain.CostCallback` for a LangChain chain or LangGraph graph, `wactorz.core.integrations.ag2.record_reply` for an AG2 1.x reply, with `model_config` giving AG2's agents the system's model (`pip install 'wactorz[langgraph]'` / `'wactorz[ag2]'`). `examples/langgraph_triage/` and `examples/ag2_review/` run each as an agent.

- **Pipelines declared in code, and a rule agent for the glue.** `wactorz.pipeline(name, steps=[...], schedule=..., rules=[...])` declares what the planner otherwise builds from a request: each step is an agent of its own, a schedule becomes a scheduled agent ticking `pipelines/<name>/tick`, and each rule becomes a rule agent. Wiring is checked when the pipeline is declared, so a step listening on a topic nothing publishes is refused before anything starts. A declared pipeline is found through `WACTORZ_PIPELINES`, a `wactorz.pipelines` entry point or `wactorz.run(pipelines_=[...])`, its agents are supervised at startup, and it is recorded beside the planner's pipelines so `/rules` lists it and `/rules delete` stops it. The new `rule` agent type acts when a message on a trigger topic satisfies its conditions: publish a message, send a task to an agent, or call a webhook, with a cooldown, and with the trigger's fields available to the action's payload. A Home Assistant service call stays with `ha_actuator`. `examples/imu_anomaly/pipeline.py` shows the detector as one stage with a notifier, a scheduled report and an alert rule. Rules are `wactorz.RuleConfig`, `RuleCondition` and `RuleAction` dataclasses the type checker sees, or the equivalent dicts. A new guide, *Using Wactorz as a library*, walks through all of it with examples and names the supported surface.

### Changed

- **Agents no longer report a CPU figure of their own.** Every agent runs in the same process, so the per-agent `cpu` was that process's CPU, measured once per agent and shown under each agent's name. It is gone from the agent heartbeat (`agents/{id}/heartbeat`) and from `/api/actors`; the process's CPU is still published once, by the monitor, on `system/host`, which is what the dashboard's host bar shows. **A script that read `cpu` from either should read `system/host` instead.** Each agent also stops holding a process handle of its own.

- **A plugin or pipeline that fails to load says where.** A module named in `WACTORZ_AGENTS` or `WACTORZ_PIPELINES`, or registered as an entry point, that is found but fails to import is now logged with its traceback, not only the exception's message, so the line in the module that failed is in the log.

- **Catalogue programs are ordinary Python modules.** The anomaly detector, doc-to-pptx, manual, smart-energy and timeseries-collector agents are each a module of `wactorz.catalogue_agents` holding the program itself, rather than a program quoted in an `AGENT_CODE` string. The catalogue sends the module's source as before, so spawning, nodes and saved agents are unaffected; the linters, the type checker and coverage now read the code. A new recipe is written the same way — see [Catalogue agents](docs/catalogue-agents.md). Along the way, failures these agents swallowed silently are logged: a time-series flush that cannot write says how many rows it kept for the next attempt, and the smart-energy agent says when the LLM could not map a reply to plugs. Reachy Mini still holds its program in a string.

- **One process per state directory.** A server or node now holds a lock on its state directory while it runs, and a second one started on the same directory refuses to start, naming the process that holds it, instead of both writing over each other's state. The lock ends with the process, however it ends.

- **A system without Home Assistant is no longer told about it.** Main's system prompt, its intent classifier, its fact extraction and the planner's prompts were written for a Home Assistant installation and sent as they were to every installation, so a developer running their own agents had an assistant that offered to dim the lights and a planner that proposed `ha_actuator` steps. The prompts are now assembled per installation from a core and the fragments of the integrations present, decided once at startup by the same test that decides whether the Home Assistant agents start (`HA_URL` and `HA_TOKEN`, or `WACTORZ_HA_AGENTS=on|off` outright) and handed to main and to every planner it spawns. Without Home Assistant: main never mentions it, the classifier offers and the router accepts only `PIPELINE` and `OTHER`, so a turn can no longer be classified as `HA` and then refused for want of a configuration, the planner designs from MQTT topics and the live data flows with no `ha_actuator` type, no state-bridge patterns and no "HOME ASSISTANT ENTITIES" or camera sections, and the fact extractor's examples name no Home Assistant URL or entity id. **With Home Assistant configured nothing changes: the prompts are byte for byte what they were**, which `tests/test_prompts_are_pinned.py` checks. A `MainActor` or `PlannerAgent` built directly, outside `build_system`, still speaks of every integration, so library code and tests that construct one see no change.

- **The planner's prompts, and main's fact extraction, follow the same split.** The pipeline-design preamble was written around Home Assistant: its state bridge, the `ha_actuator` type, wiring patterns that end in a service call or read a camera through it, and the rules that keep device control out of generated code. Those are now Home Assistant's fragment, and the core keeps what holds on any installation: the scheduled and dynamic agent types, a sensor-to-notification pattern, a webcam-to-notification pattern and the time-based pattern, with MQTT topics from the live data flows as the triggers. The decomposition prompt's Home Assistant actions block, the rule-conflict review's "home-automation" wording and the fact-extraction examples that name a Home Assistant URL or an entity id move the same way. A new `wactorz/agents/prompts/fragments.py` holds the list of every fragment, and the rule-conflict prompt joins the pinned ones. As before, every fragment is still included wherever these prompts are read, so nothing changes for any installation until the choice is made from the configuration.

- **Main's prompts are a core plus what each integration adds.** Main's system prompt and its intent classifier were one text each, written for a Home Assistant installation: the smart-home abilities, the `ha_actuator` agent type, the rule that keeps device control out of generated code and the `ACTUATE` and `HA` intents were in them whether or not Home Assistant was configured. Each is now a template with slots, rendered from the fragments of the integrations present (`wactorz/agents/prompts/assemble.py`); Home Assistant's fragment lives beside its other prompts, and the classifier's accepted tokens come from the same fragments, so an installation without one of them can neither be offered its intents nor have a turn classified as one. With every fragment the result is the prompt as it was, word for word, which `tests/test_prompts_are_pinned.py` checks; with none, neither prompt mentions Home Assistant, which `tests/test_prompt_fragments.py` checks. Every fragment is still included wherever main is built, so nothing changes for any installation until the choice is made from the configuration.

- **The prompts a Home Assistant installation sends are pinned.** Main and the planner are being reworked so that an installation without Home Assistant gets prompts that never mention it. The guard for that work is that an installation *with* Home Assistant keeps exactly the prompts it has today. Main's system prompt as it is built before each turn, the intent classifier, fact extraction and the planner's two design prompts are kept word for word under `tests/parity_fixtures/prompts/`, and a test compares each with what the code produces. A prompt change now shows up as a readable fixture diff in the pull request that makes it, regenerated with `WACTORZ_UPDATE_PROMPT_FIXTURES=1 pytest tests/test_prompts_are_pinned.py`. Nothing changes in what any installation sends.

- **The fake model provider recognises its call sites by how a prompt opens.** `LLM_PROVIDER=fake` answers the intent classifier with a routing token and fact extraction with empty JSON, and it told those two call sites apart by comparing the whole prompt with the constant. A prompt assembled per installation would have failed that comparison silently, and every scripted run would have gone to ordinary conversation instead of the planner or the actuator it was meant to drive. It now recognises each by the words the prompt is defined to begin with, exported beside the prompts themselves, and the four intent tokens are defined once, where the router reads them. Scripted runs answer exactly as before.

- **Six database tables nothing ever wrote are no longer created.** `spawn_registry`, `pipeline_rules`, `user_facts`, `topic_contracts`, `webhook_urls` and `plan_cache` stayed empty in every install: what they were for is kept in `kv_store`, under `_spawned_agents`, `_pipeline_rules`, `_user_facts`, `_topic_contracts`, `_notification_urls` and `_plan_cache`. The startup check that read the spawn registry table, and so never found anything, is gone with them. A database that already has the tables keeps them as they are; nothing is dropped.

- **The ultra image and the ultra add-on say they contain AGPL-3.0 code.** Both install [Ultralytics](https://github.com/ultralytics/ultralytics), which is licensed under the AGPL-3.0, so they are distributed under its terms as well as Wactorz's Apache-2.0. Their image labels now read `Apache-2.0 AND AGPL-3.0-only`, "Which image" in the Docker Hub guide and the ultra add-on's documentation explain what that means for a closed-source product or a hosted service and where the corresponding source is, and `examples/yolo_watch/` is marked AGPL-3.0. Nothing changes in what is installed. The default image, the standard add-on and the Python package contain no AGPL code and stay Apache-2.0.

- **The compose stacks run Prometheus 3.** Prometheus moves from v2.54.1 to v3.15.0 and the blackbox exporter from v0.25.0 to v0.28.0, both now pinned by digest like the other images. The configuration and the alert rules carry over unchanged. Prometheus 3 no longer ships the old console pages, so the two flags that pointed at them are gone. **Prometheus 3 rewrites the data in the `prometheus-data` volume, and only Prometheus 2.55 or later can read it back:** going back to the earlier version afterwards means removing that volume (`docker volume rm`), losing the history it held.

### Fixed

- **A slash command typed in an agent's thread is a command.** The dashboard addressed everything typed in an agent's thread to that agent, a command included, so `/help` in the `imu-anomaly` thread reached the detector as the text `/help` and was scored. A command now goes out as typed and is answered as every command is, in the main thread.

- **Wiping everything keeps the nodes.** *Wipe everything* (`POST /api/reset` with `scope: "all"`) told every node it knew of to shut down, so each stayed down until it was deployed again, though the machine was still set up for it. It now has each node delete the agents it runs, their state and retained topics included, and the node stays connected and listed, running nothing. A node that is away is told when it returns. Removing a node is still `/nodes remove`, and stopping one `/nodes shutdown`.

- **`/deploy` and `/migrate` from the dashboard answer as main does.** A `/deploy` or `/migrate` typed in main's thread was answered by a second copy of each command in the dashboard's server: its `/deploy` said a node was live without saying that its first heartbeat had arrived, and stopped without a word when the install raised; its `/migrate` sent `[migrating] @counter → local...` and the outcome as two separate messages. Both are now main's own commands, as from every other channel: one message, `/deploy`'s progress shown as it goes, and an install or move that fails says so.

- **The dashboard after an agent moves home, and after a planner ends.** An agent moved from a node back to this server is listed under `local` in the overview's nodes panel again, rather than under no row at all: the server kept the node it had left in every snapshot. A planner that reached its lifetime cap left its card behind, marked stopped, because ending itself from its own watchdog cut off the step that withdraws the card; it now leaves the dashboard, and a planner ends a couple of seconds after answering on every path rather than waiting out its cap. A model that answers a planner without a plan in it is logged as a warning rather than an error with a traceback, since the planner then answers directly.

- **The Docker Hub quickstart starts.** Followed as written, it left the server refusing to start (it listens on the network inside its container and the page set no `API_KEY`) and ran Mosquitto open to anyone, on every interface. Both options now have you make an API key and a broker password with one `docker run` (the same on Linux, macOS and Windows), run the broker pinned to the release `compose.yaml` uses with anonymous clients refused and its password file written from `.env` at start, and publish the ports on this machine only.

- **Doc-to-pptx agent.** It starts on a machine without Node.js and says so in its missing-dependencies alert, rather than failing to start; each conversion removes its working directory (extracted images, the build script and a local `pptxgenjs` install) instead of leaving it in the temp directory; and a `slide_count` or image size that is not a whole number gets an answer instead of an error.

- **Manual agent, without a model.** When it routes by keywords (no LLM configured, or the LLM's answer cannot be used), a question that mentions resetting or dropping something ("how do I reset the filter counter?") no longer discards the loaded manual, and a question about it that says "get" and "instructions" no longer starts a search for a device of that name; both are answered from the manual. A request that is only "clear", "forget it" or "reset the manual" still clears it.

- **Anomaly detector.** Rate-of-change detection works: each live reading was recorded as the latest before it was scored, so its time since the previous reading was always zero and a value changing too fast was never flagged. `configure` now applies `learning_period_hours`, `rebuild_interval_hours` and `entities` at once rather than after a restart, and refuses a setting that is not a number; a Home Assistant state with no value no longer stops baselines being built for every other entity; and a report count that is not a positive number, or a request sent as a bare string, gets an answer instead of an error.

- **Time-series collector.** A database write that fails partway through no longer leaves part of the batch written to be written again on the next flush, so a transient error cannot duplicate detections or Home Assistant state changes; a failed retention pass no longer ends pruning until the next restart; a prune interval set with `configure` takes effect without one; and a value that is not a number, or a request sent as a bare string, gets an answer instead of an error.

- **Smart-energy agent.** Answering an import with a plug's name no longer selects every plug when the name contains "all" ("the hall lamp", "the wall heater"); two rules added within the same second no longer replace one another; and a plug without an energy meter whose power sensor stops reporting is no longer charged for at its last wattage until it reports again.

- **An agent that could not start on main after a move home is started again on its node.** The node had stopped it and kept its state, and it stayed stopped, running nowhere, until someone noticed. The announcement now says the move failed and that the agent is running on the node again. Not when the failed start left a copy running on main, which would make two.

- **The Devices link goes when Home Assistant does.** The dashboard keeps the Home Assistant address it is given in the browser, and an empty one from the server was ignored, so a browser that had once used the dashboard with Home Assistant kept showing a Devices link to it after the server started running without — the minimal profile, or another install on the same address. The address is only ever the server's to give, so an empty one now clears it and the link is hidden.

- **A new install no longer reports a database upgrade it never made.** A database created from today's schema was recorded as the first release's and walked through every migration on empty tables at the first start, logging "Upgrading framework v1 → v4". It is now created current. An agent that keeps too much in the database's key-value store, which nothing prunes, is warned about once, as one with a large pickle already was, and the maintenance log names the agents keeping the most. Building an actor or a pickle store no longer creates directories; they are made when the actor starts or something is first written. The docs no longer list recipes that do not exist (`image-gen-agent`, `sinergym-collector`, `sinergym-optimizer`), name the right files and paths for the time-series collector and a node's agent state, or say a scheduled agent's state goes to SQLite (it goes to its pickle).

- **Agent cards no longer come and go.** The dashboard removed a card whenever one of its sources stopped listing the agent — the server's list of its own agents every fifteen seconds, or a node's heartbeat — and the agent's next heartbeat put it back. It showed most with two installs on one broker, where each page hears the other's agents but its server never lists them, and around an agent that ends itself. A card now goes when the agent is deleted, which every ending already announces; one whose deletion never arrived is let go after a long silence. Until then its dot says how long it has been quiet: yellow after thirty seconds without a heartbeat, red after three minutes, and grey as before for a stopped agent. Wiping everything takes away the cards of the agents it removed for good, though it sends no delete for each. ([#215](https://github.com/waldiez/wactorz/issues/215))

- **A rolled-back migration no longer loses the agent it restores.** When a target node never confirmed a migration, main stopped and deleted the agent there, and the node cleared the agent's retained topics. An agent's id comes from its name, so those were the topics of the copy main was putting back too, and its emptied manifest read as that copy withdrawing: main dropped it from the spawn registry, and it was gone at the next restart. The rollback's delete now keeps the topics.

- **An agent moved back to main no longer stays on its node.** Moving an agent home left it in the node's retained desired state, so the node started it again the next time it reconnected, and nothing stopped it: the node only ever started agents from that list. Main now takes the agent out of the list once it is running at home, and a node stops (keeping its state) any agent it runs that the list leaves out, except one a migration has placed there and main has not confirmed yet. The delete that ends a migration also now removes the state file the node kept, which it skipped because the agent had already stopped.

- **Two copies of one agent no longer knock each other off the broker.** An agent's connections were named after its id alone, and the id comes from its name, so the same agent on main and on a node took each other's connection in a loop, reconnecting every few seconds. Each is now scoped to where it runs, the install on main and the node's name on a node, as every other connection already was. An agent with a broker session starts a fresh one once, under its new name.

- **An agent a node cannot run is no longer sent to one.** A node runs generated code, or an LLM agent whose code main writes for it. A native catalogue agent (such as `flic`), a Home Assistant actuator, or a scheduled, rule or module agent is a class built into the server with no program in its config: migrated or spawned onto a node, it started there as an empty agent that answered every message with "has no handle_task function", while the move was reported as done and the working copy on main was purged. Both are now refused before anything stops, with the reason, and the agent stays where it was. An agent already moved this way comes back with `/migrate <agent> local`.

- **`io-gateway` no longer appears as an agent.** It is the transport the dashboard's messages arrive through, but the server announced it as an agent each time it reconnected to the broker, so after a broker outage it sat in the dashboard's agent list, and among the chat targets, until the next sync. Choosing it opened a thread nobody answered. The server no longer announces it, and the dashboard keeps it out of the chat targets whatever it is told.

- **Main says when an agent's state has grown expensive to save.** Every persist rewrites an agent's whole state file, and the pickling runs on the event loop every agent shares. Once an agent's state passes 512 KB the log says so, once, with its size, as a node already did for its own agents.

- **`agent.llm.converse()` remembers across a restart and a migration.** The conversation was kept only in `agent.state`, so a chat agent built on it forgot everything when it restarted or moved to another machine, and the history it sent grew with every turn. It is now persisted after each reply, read back on the first call after a start, and limited to the last 32 exchanges, the same limit an LLM agent on a node has. A call that fails leaves the history as it was, rather than ending in a question with no answer.

- **Home Assistant state history is indexed by time.** `ha_state_changes` had no index on its timestamp alone, so each batch of the retention prune, and each query for recent changes not narrowed to an entity or a domain, read the whole table. The index is created the next time the database is opened, which takes a moment once on a large existing table.

- **A value the JSON-backed stores cannot hold is refused instead of turned into text.** The keys Wactorz keeps in SQLite or in memory (conversation history, user facts, the spawn registry, agent metrics and the like) stored a `datetime`, a numpy number or a `set` as its `str()`, so it came back as a string after the next read and failed far from where it was written. Such a write now raises a `TypeError` that names the key and how to convert the value, and leaves the stored value as it was. An agent's own keys are pickled and are unaffected. The one-time import of pre-SQLite pickle state leaves such a value in the pickle and names it, rather than stopping.

- **One value that no longer loads no longer costs an agent its whole state.** Each value in an agent's `state.pkl` is now pickled on its own. A model object that will not unpickle after a library upgrade, or an object whose class was renamed, is missing at the next start while the counters and settings stored beside it come back, and the log names it with the reason; before, the whole file was moved aside and the agent started with nothing. Its bytes stay in the file, so the value returns once the code that reads it does, and persisting that key again replaces it. A value that cannot be pickled at all is left out of the file and named once, where before it kept every other key from being written. Existing files are read as they are and written the new way on the next save. **A state file written by this release cannot be read by an earlier one**, so going back to one starts each agent's own keys afresh. With a persistence store, `recall` now reads the store alone, and an actor no longer keeps a second copy of its state file that could return a value the store had dropped.

- **A migration no longer loses state.** What an agent writes while stopping, such as a final counter or an LLM agent's last turn, now goes with it: the state is taken after the agent stops, where it was taken before and the last writes stayed behind in a copy deleted once the move completed. A migration that would leave keys behind because they cannot be written as JSON (a numpy array, a model object) is refused, names them, and leaves the agent running where it is; `/migrate <agent> <node> --force` moves it without them, and the announcement when it arrives names what was left. A state larger than `WACTORZ_MIGRATION_MAX_STATE_BYTES` (8 MiB by default) is refused too. The record main keeps of a migration in progress no longer holds a copy of the agent's state. One migration now gives one notice, sent when the agent is running at its destination, where a move back to main gave two.

## [0.7.0] - 2026-10-03

Wactorz 0.7.0 is about trust and visibility: edge nodes now run the real Wactorz package over an authenticated, encrypted link, every install is locked down by default, and an operator can see when something is stuck, down or failing. A short summary comes first; the full account of each change follows it.

### Before you upgrade

- **Redeploy every edge node.** A node must now run the same release series as the server: the server refuses to spawn an agent on, or migrate one to, a 0.6 node, and says to run `/deploy <node>`. The redeploy is also what brings a node signed commands, TLS, its own broker account, signed model requests and the systemd watchdog. Agents already running on a node are left alone until then, and their state carries over.
- **Compose: rebuild with `docker compose --profile python up -d --build`.** The stacks no longer run without an API key: one is generated on first start when `.env` sets none (`docker compose exec wactorz-python cat /run/wactorz/api_key`). Plain MQTT on `1883` and Home Assistant's `8123` are now published to the host only; set `MQTT_EXTERNAL_BIND=0.0.0.0` while a node is still on plain MQTT, and `HA_EXTERNAL_BIND=0.0.0.0` if you open Home Assistant from another machine.
- **Other clients on the broker need listing once a node is deployed with its own account.** On the compose broker and the add-ons' embedded one, an account the access list does not name loses access: add Home Assistant's, zigbee2mqtt's or any other in `WACTORZ_BROKER_ACCOUNTS` (`broker_accounts` in the add-ons).
- **Home Assistant add-ons no longer run Wactorz as root, and map `/config` read-only.** An agent that writes into `/config` or `/share` can no longer do so. If you published port `8000` or `8888` without an `api_key`, set one: a key is now generated when it is blank.
- **Behind a reverse proxy that relies on `X-Forwarded-Host`**, set `WACTORZ_TRUSTED_PROXIES` to the proxy's address; forwarded headers from anyone else are now ignored.
- **The WhatsApp webhook needs `TWILIO_AUTH_TOKEN`** and refuses to start without it.
- **Agent state is written about a second after `persist()`**, off the event loop. A stop, a migration and a clean shutdown still save everything; a killed process can lose the last second.

### Highlights

- **Edge nodes you can trust.** Commands to a node are signed, its broker link uses TLS, each node gets its own broker account limited by an access list, and main's model answers only signed requests from the nodes it deployed.
- **Nodes run the real Wactorz.** `/deploy` installs the package itself, starts it with `wactorz-node`, and reports success only once the node has reached the broker and sent a heartbeat. Redeploying no longer deletes a node's agents.
- **Locked down by default.** Compose and the add-ons always have an API key, the add-ons drop root, ingress trusts the Supervisor alone, and the REST API refuses other sites when it has no key.
- **See what is wrong.** `/ready` and Kubernetes-style probes, metrics for the broker, nodes, LLM requests, mailboxes and a blocked event loop, Alertmanager in the compose stack, and JSON logs for a collector.
- **Agents that keep going.** A crashing agent is restarted more slowly instead of given up on, a full mailbox no longer stalls its senders, and saving state no longer holds every agent while the disk catches up.
- **A second image, `ultra`,** with PyTorch, Ultralytics, OpenCV and GStreamer for vision agents and the Reachy Mini SDK.
- **Flic buttons as triggers,** paired from chat with the new `flic` catalogue agent.
- **Releases you can verify.** Dependencies come from a lockfile, images are published only after the tests pass and a vulnerability scan, and each image lists the third-party packages and licenses it carries.

### Added

- **There is an end-to-end test suite.** `make e2e` runs what a person does with Wactorz, in order, against a real install it starts itself: the development stack's broker with TLS and an account per node, the application as a process behind its API key, a node deployed with `/deploy` to a machine reached over SSH, and a browser. A scripted model answers, so each journey states what an agent says word for word, and after every journey a guard fails it on anything nobody asked for: an agent message no journey claimed, an error in the server's log, on the page's console or in a toast. It needs Docker and `make e2e-setup` once, reads nothing of a developer's `.env` or state, and is not part of `make test`. See `e2e/README.md`.

- **A second app image, `ultra`, for vision agents and the Reachy Mini agent.** The Docker image has no libGL, no GStreamer and no compiler, so an agent that imports `cv2` or `ultralytics` failed in it, and the Reachy Mini SDK could not be installed at all; only the `wactorz-ultra` Home Assistant add-on carried those. The same Dockerfile now builds two flavours, and each release publishes both: `waldiez/wactorz:<version>` and `:latest` are the image as it was, and `waldiez/wactorz:<version>-ultra` and `:ultra` add PyTorch, Ultralytics and OpenCV, the system libraries they load, build tools, and GStreamer with its introspection data. The `ultra` image runs Python 3.13, which the Reachy Mini SDK needs, and its PyTorch is the CPU build. Nothing changes for an existing setup: a build or a pull that names no flavour gets the image it got before. From a checkout, `WACTORZ_FLAVOUR=ultra` in `.env` makes compose build the larger one, and `make image FLAVOUR=ultra` builds it for the checks. CI builds, starts and scans both on every push, and the `ultra` one is also made to import what it carries and to build PyGObject. See [Which image](docs/dockerhub.md#which-image).

- **The images say what they carry and under which licenses.** An image passes on every Python package installed in it. Each app image now holds `/app/THIRD_PARTY.txt`, one line per installed package with its version, its declared license and the names of the license texts pip installed with it, written at build time from the packages' own metadata by `scripts/third_party.py`; beside it are Wactorz's `LICENSE` and `NOTICE.md`, which the image's copy of Wactorz was built without. The wheel on PyPI now carries `NOTICE.md` with its `LICENSE`. It needs no such list of its own: it bundles no third-party code, since the dashboard has no runtime dependencies and Python dependencies are installed, not included.

- **The lockfile takes PyTorch's CPU build on Linux.** The `torch` on PyPI is the CUDA build there and brings every NVIDIA library with it, several gigabytes no container without a GPU can use. `uv.lock` now resolves `torch` and `torchvision` from PyTorch's own CPU index on Linux, which is what the `ultra` image installs, every file checked against its hash like the rest. This reaches development installs made with uv and the images only: `pip install "wactorz[ml]"` resolves as it always did, CUDA build included.

- **Development and CI install from a lockfile.** `uv.lock` pins every dependency, for every extra, for contributors and CI; `pyproject.toml` keeps its ranges, so installing Wactorz with pip is unchanged, and one CI job still installs that way to catch a dependency release that breaks it. `make install-dev` uses uv from the lockfile when uv is installed and pip otherwise, and removes nothing already in the environment; `make lock` re-resolves the lockfile and `make audit` checks it for known vulnerabilities, which CI also does. Wactorz now lists `pip` among its dependencies: agents install the packages they need at runtime with it, and an environment made by uv has none otherwise. Those installs, and everything `/deploy` puts on an edge node, keep using pip.

- **The Docker image installs exactly the locked dependencies.** Each build resolved `pyproject.toml`'s ranges afresh, so two builds of the same commit could differ, and neither had to match what CI had tested. The image now installs the versions `uv.lock` pins, each checked against its hash, so a package altered on its way to the build fails it. uv is used for that step only and is not in the image; pip still is, and agents install what they need at runtime with it, into the state directory, as before.

- **A readiness probe, and the Kubernetes spellings of both probes.** `/health` answered 200 whenever the server could answer, which is the right answer for liveness and the wrong one for deciding whether to send traffic: it said "ok" while the agents were still starting, while the broker was down, and part-way through shutdown. `/ready` (also `/readyz`) now answers `503` until the supervision tree has started, `main` is running, the broker connection is up and the database answers, and names each check in its body; it goes back to `503` as soon as shutdown begins. `/health` stays a liveness probe that depends on nothing outside the process, so a broker outage never restarts a healthy container, and is now also served as `/healthz` and `/livez`. Both the dashboard's server (`8888`) and the REST API (`8000`) answer all of them, without a key, under any host name, and uncached. Agents that depend on Home Assistant or a device are not part of readiness: the supervisor restarts them, and chat keeps working while it does.

- **A node must run the same release series as the server, and is started through a command of its own.** Every node heartbeat names its version; the server now refuses to spawn an agent on, or migrate one to, a node on another series -- another major or minor number -- and says which command brings it level (`/deploy <node>`). Versions that differ in the patch number alone work together, so a patch release of the server does not mean deploying every node again. The node checks too: the server states its version on every command it sends a node, and a node refuses a new agent from a server on another series, with an error in the dashboard's log, which covers a server that has not yet heard the node's version. The agents a node is already running are left alone and come back after a reboot, and a stop is always obeyed. A node that reports no version at all is a runtime from before the field, and is left to the signing and runtime handling that already covers it. The systemd unit and the unsupervised launcher now start a node with `wactorz-node`, a console script that only releases carrying the node runtime install: on an older release the unit fails with "command not found", where `wactorz --node` used to start that release's *server* because its parser dropped a flag it did not know. `/deploy` checks the command is installed before it starts the unit. `wactorz --node <name>` keeps working for hand-written launchers. `/nodes` now shows each node's version beside its status, and marks one the server cannot work with.

- **`/deploy` proves the node can reach the broker before it reports success.** It used to end at "Runner started", which meant only that the service had been told to start. A node given the wrong broker address, a port a firewall on the broker's host dropped, or a password that was really a comment from `.env.template`, was reported as deployed while it retried every few seconds with the reason in a journal nobody was reading. Now the node opens the broker's port itself before anything is written, the server presents the exact account the node is about to receive and fails if the broker refuses it, and after the node starts the deploy waits for its first heartbeat; if none arrives, the deploy fails and brings back the last lines the node logged. `.env.template` no longer puts a note after an empty deploy setting on the same line, which is what turned one into a password.

- **An edge node runs the Wactorz package, installed on it, rather than a copy of one file.** `/deploy` now installs `wactorz` into the node's venv — at the version main is running, from PyPI, falling back to a wheel built on the main machine and uploaded when that version is not published *or cannot run as a node* — and starts it with `wactorz --node <name>`. That second condition matters while upgrading: a release published before this change answers to its own version number and has no node runtime in it, and an older CLI ignores flags it does not know, so accepting one would have brought the node up as a second server. The deploy asks the install whether it can be a node rather than trusting its version, and reports a failure instead of starting a unit against one that cannot. No extra is needed; everything a node uses is already a core dependency. A node therefore runs the real `DynamicAgent`, compiled from the same code against the same `agent` API and supervised by the same OTP supervisor, instead of a lightweight retelling of that contract that had to be kept in step by hand. Generated code no longer has to be written for one host or the other: `agent.run_in_background`, `agent.send_to_many`, `agent.notify_user` and the time-series queries now work on a node, and `agent.ask_llm` and `agent.set_status` now work on main. `agent.llm` on a node still routes the call through main, so no API key is deployed to an edge device. The node's heartbeat reports `runtime: node`. **A node keeps working as it is until it is deployed again** — main reads an older one's heartbeat as `runtime: runner` — and agent state files are read and written unchanged either way, so no agent loses its memory in the upgrade. `python -m wactorz.remote_runner` and the `--name`/`--broker`/`--port` flags still work, so a unit written against them survives.

- **Commands to an edge node are signed, and a node can refuse one that is not.** A node runs the code a spawn carries, and until now anything that could publish to the broker — any client holding its account, another node included — could send it one. Main now signs every command it sends a node (spawn, desired state, stop, stop all, restart, restart an agent, migrate) with a key derived for that node. `/deploy` writes the key to the node over SSH, and the signature travels in MQTT v5 user properties, so payloads are unchanged. `WACTORZ_NODE_SIGNING` — the `node_signing` option in the add-ons — sets what a node does with a command not signed for it: `enforce`, the default, refuses it, since main signs everything it sends and an unsigned command came from something else on the broker; `warn` acts on it and reports it, with main saying so in chat, for finding out what sends unsigned commands before refusing them. **Nothing changes for a node until it is deployed again**: one deployed before this holds no key and checks nothing. A node also refuses a command it has already accepted, or one published before its latest deploy, and main republishes a node's desired state signed once the node reports that it checks. The keys are derived from a secret kept in the state directory as `node_signing.key`; losing it means deploying every node again.

- **Edge nodes reach the broker over TLS.** A node's broker connection carried its account's password and the code of every agent spawned on it in clear text. Wactorz now keeps a private certificate authority in `<WACTORZ_STATE_DIR>/mqtt_tls/` and issues the broker's certificate from it, reissuing it before it expires. The compose broker — from `infra/mosquitto/generated/`, filled under the `python` and `full` profiles or by a run on the host — and the add-ons' embedded broker serve TLS on `8883` beside plain `1883`, and the add-ons write the certificate to `/ssl` for the official Mosquitto add-on. `/deploy` copies the CA to the node and switches it to TLS only after checking, from the node, that the broker answers TLS, so a broker without it leaves the node on plain MQTT; `DEPLOY_<NODE>_BROKER_TLS=on|off` overrides the check, and `DEPLOY_<NODE>_BROKER_TLS_PORT` the port. **A node uses TLS from its next deploy.** `MQTT_TLS_CA` names a CA of your own, or `system` for a certificate from a public CA, and `MQTT_TLS=1` puts the server's own connections on TLS too, on `MQTT_TLS_PORT` (8883): the server creates the CA and certificate at startup when they are missing, writes the broker's copy to `MQTT_BROKER_DIR`, and refuses to start, naming the file, if the CA cannot be loaded. `make mqtt-certs` writes the certificate for the compose broker by hand. A runner told to use TLS that cannot load its CA refuses to start rather than connecting unverified, and a node's heartbeat says whether it uses TLS. `cryptography` is now a direct dependency.

- **Each edge node can have its own broker account.** A node held the server's own broker credentials, so a stolen one could publish anything the server could -- another node's spawn included. With `WACTORZ_NODE_ACCOUNTS=1` — on by default in the compose files and for the add-ons' embedded broker (their `node_accounts`), off elsewhere, since another broker would not know the accounts — every deployed node gets an account named after it, its password derived from the same secret the signing keys come from, so nothing new is stored and a leaked password file says nothing about a signing key. For the brokers Wactorz configures -- compose's and the add-ons' embedded one -- it also generates an access list that names what a node may use, and refuses the rest: its own `nodes/<name>/...`; the agent traffic every host shares (`agents/#`, without `agents/+/commands`); `main/llm_request` and `main/reply/#` to write and not read; and the data topics agents use by convention (`custom/#`, `sensors/#`, `home/#`, `schedule/#`, and `homeassistant/state_changes/#` to read). Every other node's topics, `system/`, and whatever else shares the broker are closed to it. `WACTORZ_NODE_TOPICS` (`node_topics` in the add-ons) opens more data topics to every node -- an agent on a node using a topic outside the list is refused silently, as MQTT refuses. **Once a node is deployed, an account the list does not name has no access**: list Home Assistant's, zigbee2mqtt's or any other that shares the broker in `WACTORZ_BROKER_ACCOUNTS` (`broker_accounts`). The server's own account always keeps the whole broker, and with no node deployed every account does. The compose broker reloads when a node is added, and restarts itself when an access list or certificate first appears, which mosquitto reads only at startup. For the official Mosquitto add-on, `/share/wactorz/mosquitto-logins.yaml` is written to paste into its configuration -- accounts only, since its own plugin answers before any access list. **A node keeps the shared account until its next `/deploy`**; rotate that account once the last node has moved, or set `WACTORZ_NODE_ACCOUNTS=0` in `.env` to keep compose's nodes on it. `MQTT_TLS_EXPORT` is now `MQTT_BROKER_DIR`, since that folder carries the accounts as well as the certificate. `/deploy` also clears whatever is retained on the node's control topics before starting it: main never retains those, a node acts on what it finds there the moment it subscribes, and an access list can only name the nodes that already exist.

- **Flic buttons as triggers.** A new catalog agent, `flic` (`@catalog spawn flic`), pairs Flic 2 buttons over Bluetooth from chat and publishes every press on a topic of its own, `custom/flic/<serial>/<click|double_click|hold>`, so a button is wired to an action like any other trigger. `@flic pair` says to hold the button down and waits for it; `list`, `rename`, `forget`, `listen`, `stop` and `status` do what they say. Topics are keyed by the serial number printed on the button, so renaming one never breaks what is wired to it; a name keeps the capitals and spaces it was given, and the manifest tells the planner which name is which serial. Each button also keeps a retained `custom/flic/<serial>/state` saying whether it is connected and its battery voltage. The pairing keys are written to a private file in the agent's state folder, and deleting the agent — or a factory reset — deletes them and takes back the retained state. A disconnected Flic sleeps until pressed, so after a restart each button needs one press to wake it, which `listen` and `status` say when a button is not connected. That press is not published unless `@flic late presses on`; a press made while a button was disconnected then arrives when it reconnects, up to a minute late, marked `"late": true`. Needs Python 3.12 or newer, a Bluetooth adapter, and the `flic` extra: `pip install "wactorz[flic]"`. It is not part of `all`.

- **Chat turns show on the console.** Every message the dashboard's chat carries — what was asked, and what the agent answered — is logged under `wactorz.chat` at INFO, redacted as the stored chat log is and cut short after 500 characters. The server keeps `wactorz.web` at warnings, which is why these never showed before.

- **The planner sees what each agent says about itself.** Every agent's manifest carries a description, and the planner was shown only its topics and payload fields — so two agents, or two devices of one agent, whose topics differ only by an id were a guess. The description now travels with the agent's topic contract into the planner's view of live data flows, cut short if it runs long. The Flic agent uses it to say which button name is which serial.

- **An agent can remove what a delete should not leave behind.** `Actor.on_delete` runs before the stop that ends a deletion — main's delete, an agent's own `delete` command, and a factory reset forgetting it — for the files an agent keeps of its own and retained messages outside `agents/<id>/`, which the purge that follows does not know about. A failure in it is logged and the deletion carries on. A node's runner does not call it, because its delete also drops the copy a migrated agent leaves behind.

- **Metrics for the broker connection, the edge nodes and LLM requests.** `/metrics` covered actors, HTTP and token counts, which says nothing about the failures an operator is called for. It now also reports whether the server's broker connection is up and what is waiting behind it (`wactorz_mqtt_connected`, the outbox's queue and on-disk backlog, publish failures, and messages dropped or given up on); each edge node's state, heartbeat age, agent count and version (`wactorz_node_up` and friends, with the nodes in your deploy targets reported as down rather than missing); and LLM requests by provider and outcome with their duration (`wactorz_llm_requests_total`, `wactorz_llm_request_duration_seconds`). The compose stack's alert rules gain five on them: broker lost, outbox backlog, messages discarded, node down, and most LLM requests failing. `docs/prometheus.md` lists every metric.

- **Alerts can be delivered: the compose stack runs Alertmanager.** Prometheus evaluated the alert rules and showed them on its own page, and that was where they stopped. The `python` profile (`app` in `compose.dev.yaml`) now starts Alertmanager beside it, on `127.0.0.1:9093`. Set `ALERT_WEBHOOK_URL` in `.env` and every alert and its resolution is POSTed there as Alertmanager's JSON, with `ALERT_WEBHOOK_TOKEN` as a bearer token when set. **With no address nothing is sent anywhere**: alerts are only listed on Alertmanager's page. The address and the token are kept in files in the container's memory and never appear in the configuration Alertmanager shows. For email, Slack, several receivers or custom headers, write `infra/alertmanager/alertmanager.yml` and it is used as it is. `docs/prometheus.md` has the details.

- **Logs as JSON, for a collector.** `WACTORZ_LOG_FORMAT=json` writes every log record as one JSON object on one line (JSON Lines) -- `ts` in UTC, `level`, `logger`, `message`, and `exception` with the whole traceback -- to the console and to `wactorz.log`. The text format spreads a traceback over a line per frame, which a collector reads as that many separate events, and leaves the level and the logger to be matched out of the line. Secrets are redacted exactly as in text. The default is unchanged, the dashboard's log view is unaffected, and a node honours the setting from its own environment.

- **A stuck agent, a blocked event loop and a frozen node are now seen.** Each looked alive to what watched it. An agent waiting for ever on one message kept sending heartbeats, which come from a task of their own; `/metrics` now reports how long each agent has been on its current message (`wactorz_actor_handling_seconds`). Code that blocks the event loop stops every agent in the process at once, and nothing on the loop could say so; a thread now times the loop (`wactorz_event_loop_lag_seconds`) and, when it has not run for five seconds, logs the stack it is stuck in -- the line of code holding it -- under `[loop]`, on the server and on a node. And a node frozen that way was a process systemd saw as running: a deployed node now answers systemd's watchdog from its event loop and is restarted after five minutes of silence (`WatchdogSec=300` in its unit, from its next `/deploy`). Two alert rules cover the first two.

### Changed

- **The compose broker is Mosquitto 2.1, pinned.** `compose.yaml` and `compose.dev.yaml` ran `eclipse-mosquitto:2.0`, whichever build of it the host had last pulled. Both now name one release by digest, which Dependabot proposes updates to, and the release is the 2.1 line the add-ons' embedded broker already runs. Nothing in `.env` or `infra/mosquitto/` changes, and the broker's stored messages carry over. Mosquitto 2.1 refuses to create a password file that already exists, so the broker removes its own before writing it again on each start and each time the node accounts change.

- **Compose publishes Home Assistant to this host only, and caps every container.** With profile `full`, Home Assistant's `8123` was published on every interface; it is now on `127.0.0.1`, like the dashboard and the API. **If you open that Home Assistant from a phone or another machine, set `HA_EXTERNAL_BIND=0.0.0.0` in `.env`** (`HA_EXTERNAL_PORT` moves the port). Wactorz itself reaches it over the compose network and is unaffected. `compose.dev.yaml`'s Prometheus moves to loopback too. Every container except Home Assistant's now has a memory and a process-id ceiling, so a leak or a runaway agent ends with that container restarted rather than the host out of memory. The ceilings sit far above what the services use; the app's are `WACTORZ_MEM_LIMIT` (default `8g`), `WACTORZ_PIDS_LIMIT` (`4096`) and `WACTORZ_CPUS` (no limit by default) -- raise the first if an agent that loads large models gets the container killed.

- **The Home Assistant add-ons no longer run Wactorz as root, and map Home Assistant's configuration read-only.** The start script keeps root for what needs it -- reading the options, starting the embedded broker, writing the broker certificate into `/ssl` -- and then runs Wactorz as an unprivileged user, with no way back to root. Home Assistant's configuration folder is mapped read-only at the same `/config` path, using the Supervisor's current mapping syntax in place of the deprecated `config:rw`. Agents run code a model wrote; as root, with that folder writable, it could rewrite the Home Assistant configuration and read what Home Assistant keeps private to root. No option changes: `/config/...` paths keep working, and a deploy target's SSH key can stay private to root because Wactorz is handed a copy at start. Data from a root-run install is handed over on first start; in the standard add-on, packages agents install now go under `/data` and survive updates. **An agent that writes into `/config` or `/share` can no longer do so.** In the add-ons the start-up banner now points at the panel and prints no sign-in link, since what it prints there lands in a log Home Assistant keeps.

### Fixed

- **A node's log is redacted like the server's.** A node is handed a broker password and a signing key and runs agent code that logs what it likes, and its console went to its journal or its log file as written. It now goes through the same redaction as the server's log. The redaction also recognises three more keys by their shape, with no name beside them: Google API keys, NVIDIA API keys and Discord bot tokens.

- **An unsigned request can no longer use up a node's own.** Main remembers which model requests from nodes it has answered, so that a redelivered one is not paid for twice. It remembered a request before it had checked who sent it, so anything on the broker could send an unsigned one naming a node's reply topic and have the node's real request for that topic dropped as a repeat. A request is now remembered only once it is one main will answer.

- **A message to an agent on a node while the broker is down is logged as the outage it is.** The user was told the agent could not be reached, which is right, and the server logged an error with a traceback, as for a fault of its own. It is now a warning with the reason, like every other line an outage produces.

- **`MONITOR_PORT` and `WS_PORT` give one answer.** The command line read `MONITOR_PORT` and fell back to `WS_PORT`; the configuration read only `WS_PORT`. Both now read `MONITOR_PORT`, then `WS_PORT`, then 8888.

- **Starting no longer holds the event loop while a model SDK is imported.** On a small machine with a cold disk the first import of a provider's SDK took seconds, on the loop, and every start logged a warning with a stack for it. The provider is now built in a thread.

- **The deploy reply's two sentences are on two lines**: "...while packages install on the remote machine)" ran straight into "[OK] Node ... is live".

- **Closing a dashboard tab no longer logs an error.** When a browser left while the server was writing a large frame to it, the server cancelled its writer in the middle of that write. The write of a compressed frame runs in a task of the socket's own that a cancellation does not reach: it went on alone, failed against the closing socket, and was logged by the event loop as an error with a traceback. A frame that is being written is now given a moment to end before the writer is stopped, and a write that fails because the client has gone is not reported.

- **An agent's replies are no longer shown twice after it is moved or comes back.** The dashboard fetches an agent's chat history again when the agent goes and reappears under its name, which is what moving it to another machine does. It reconciled the user's own messages with their stored copies and not the agent's replies, so every reply already on screen appeared a second time. Replies are now paired with their stored copies the same way.

- **`/deploy` works from a server installed from a branch or a commit.** A server installed with `pip install "wactorz @ git+..."` -- the Home Assistant add-ons built from this repository, among others -- has no source tree to build a node's wheel from, and the version it answers to may be published in a form that has no node runtime. The deploy then failed with "there is nothing else to try". It now packs a wheel from the copy that is installed and running, and sends that, so the node gets the code the server has. A server installed from PyPI still installs the published release on the node, and a checkout still builds its own wheel.

- **A deploy that fails no longer redirects a node that was already running.** `/deploy` wrote the node's `~/wactorz/.env` and the broker's CA before it installed anything. When the install then failed, the node kept running on its old settings, and took the new ones at its next restart or reboot: a failed deploy from a second server moved the node to that server's broker some time later, with nothing to connect the two. The environment and the CA are now put in place after the install has succeeded, immediately before the node is restarted; the CA is uploaded beside the one in use for the TLS check and moved over it only then.

- **Failures that were carried on from in silence are now logged.** An agent's stop swallowed whatever its `on_stop` or its state save raised, so an agent that lost its state at shutdown left no trace of why; both are now logged with the agent's name, and the stop still completes. An agent's command listener and a stream window retried a lost broker connection for ever without a word; each now says so once when the connection goes and once when it is back. The dashboard's clean-up after a delete ran as a task nothing held, which the event loop may drop part-way; it is now held until it ends, and a failure in it is logged.

- **Broker reconnects are spread out.** Every agent holds a broker connection of its own, and all of them retried on the same fixed interval, so a broker that restarted was met by every agent at once, again at each retry. Each wait is now the same interval plus up to half as much again, differently for each connection: agents, stream windows, the publisher, the dashboard and the node runner.

- **`LLM_TIMEOUT_S` is the timeout the provider SDKs use too.** The Anthropic and OpenAI clients kept their own default of ten minutes underneath it, so `LLM_TIMEOUT_S=0`, documented as no limit for a model that thinks for a long time, was still cut off there. The clients are now given the configured value, and none when it is `0`.

- **A calendar event you were asked to finish is finished by your answer.** After "add an event called Gym" the calendar agent asks for a time. Answering "tomorrow 6pm to 7pm" listed tomorrow's events instead, because on its own that reads as a request to show a day, and the event stayed unfinished. An answer that supplies a time or a title now completes the event whichever day it names. The opposite mistake is fixed too: while an event was waiting, anything at all you typed was taken as its answer, so asking "what's on today?" only got the question repeated. A new request is now treated as one, and the waiting event can still be finished afterwards.

- **The weather agent finds the place when the model says more than its name.** When it asks the model which place a question is about, it took the quotes off the whole reply before taking its first line. A reply of `"Paris"` followed by anything else left the closing quote on the name, and `Paris"` is not a place the geocoder knows.

- **`/deploy` on a machine without `python3-venv` says so.** On Debian, Ubuntu and Raspberry Pi OS, Python's `venv` module is a separate package. Without it, creating the node's virtualenv failed, that failure was only logged, and the deploy went on to fail at installing Wactorz with an error about pip. The deploy now stops at that step and names the package to install. A virtualenv directory left half-made by an earlier attempt is also made again; it used to count as a virtualenv from then on, so the deploy kept failing after the package had been installed.

- **An agent whose name would escape the state directory is refused before anything is written.** A name such as `..` was only rejected when the agent was built, by which point a state shipped with a migration had already been partly written under it.

- **One node name a broker cannot use no longer turns off TLS for every node.** With node accounts on, as they always are for the compose broker and the add-ons' embedded one, a deploy target whose name cannot be a broker account -- one with a space in it -- made the step that writes the broker's files fail outright. The certificate had been issued, but the failure was read as there being none: the broker served plain MQTT only and no node got an account of its own. That node is now named in the log and left out, a data topic that cannot be used costs the accounts and not the certificate, and `/deploy` still refuses the node until it is renamed. The add-ons also reported an unreachable Home Assistant at start as `HA probe returned 000000`; they now say it is unreachable.

- **Saving agent state no longer holds every agent while the disk catches up.** `persist()` is called from the event loop, and for any key not kept in SQLite it read and unpickled the agent's whole state file, wrote it back, forced it to disk and renamed it, with every other agent in the process waiting; `recall()` read and unpickled the whole file each time. On a Raspberry Pi 5's SD card, an agent persisting one key every 20 ms cost the loop 5 ms per call with 9 KB of state and 37 ms with 1.7 MB, with single stalls of up to 260 ms. Each agent's state is now kept in memory once read: a recall is a lookup, a persist changes the copy in memory, and the file is written about a second later from a worker thread, the changes made in that second going out as one write. The same workload now costs 0.13 ms per call whatever the size, and the longest stall is 1 ms at 9 KB and 15 ms at 1.7 MB. A node's JSON state files work the same way. **What changes for agent code:** a stop, a migration and a clean shutdown still leave nothing unwritten, but a killed process or a power cut can lose what was persisted in the last second; `recall()` returns the stored object rather than a fresh copy; and a value that cannot be pickled is reported in the log instead of by the store's return value. A reset through the dashboard, and the startup migration, now go through the same in-memory copy, so what they remove is not written back.

- **A full mailbox no longer holds its sender without limit.** An agent reads its mailbox one message at a time, and a message that ends in a model call can take minutes. Anything sent to it meanwhile waited for room for as long as it took, and the sender was usually another agent in the middle of a message of its own, so one busy agent could stall the agents that wrote to it -- and the supervisor, reporting a restart to a busy main. A mailbox with no room now refuses: a notification (a heartbeat, a status exchange, an alert for main) is dropped at once, anything else waits up to 30 seconds and is then refused, and the sender is told. The supervisor's own reports are kept instead of dropped, and handed to main once it has room, so it is neither held up nor silent about a restart. `send_to` answers with an error instead of waiting out its timeout, the first refusal is logged with the agent's name, and `/metrics` gains `wactorz_actor_mailbox_depth` and `wactorz_actor_messages_refused_total`.

- **A failing model request is retried by one policy, not two.** The Anthropic and OpenAI clients retry twice on their own, underneath the retries `LLM_MAX_RETRIES` configures, so a provider that kept failing was tried up to nine times with the defaults and held the agent for all of them. The clients' own retries are now off (NVIDIA NIM's included), and `LLM_MAX_RETRIES` and `LLM_TIMEOUT_S` say what they mean.

- **An agent migrated to a node, or replaced by one whose spawn fails, is no longer stopped a second time at shutdown.** Both stopped the agent without telling the supervisor, whose entry kept the stopped agent, so shutting Wactorz down stopped it again and ran its `on_stop` and state saves a second time. The entry is now forgotten first, as a delete does; an agent that comes back from a failed migration, or a replacement that does start, gets an entry of its own. Replacing an agent while a restart of the old one is waiting out its delay also cancels that restart, instead of leaving it to run out where shutdown could no longer reach it. And an agent now stops once per run however many parts of Wactorz ask it to: a second stop waits for the first to finish instead of running `on_stop` and the saves again, which also covers the ways to reach it twice that are harder to see, such as an agent replaced while a restart of its group is under way.

- **An agent's `send_to` another agent on a node no longer misses a quick answer.** It sent the task first and only then listened for the reply, so a node that answered at once answered into nothing: the broker drops a message nobody is listening for, and the caller waited out its whole timeout, 60 seconds by default, for work that had succeeded. It now listens first, as main's own delegation does. And when the reply cannot be listened for at all -- the broker refusing the connection -- `send_to` returns an error, as it does on a timeout, instead of raising it into the agent's code; the task is still sent.

- **Release images are published only once tested, and exactly as tested.** A release tag started the image builds at once, beside the checks rather than after them, so an image could be published from a tag whose tests failed, and nothing started or scanned what was pushed. The images are now built by the release itself, after its tests pass and the package is on PyPI: each is built once and pushed with no tag, that exact image is smoke-tested (the app image) and scanned for fixable CRITICAL and HIGH vulnerabilities for every architecture, and only then do the version tags point at it. The app image also carries an SBOM and build provenance. The release checks that the built wheel installs and imports at the tag's version. The Home Assistant add-ons are built on bases pinned by digest and kept current by Dependabot, and install the release's tag: a build without an explicit wactorz ref now stops instead of taking `main`. The `wactorz` add-on moves to Python 3.14 on Alpine 3.24, Home Assistant's current base; see its changelog.

- **A crashed agent is stopped before its restart wait, not after it.** The supervisor waited out the restart delay first and only then stopped the old actor. With the delays that now grow with each crash in a row, that left an agent marked failed — its message loop over, but its subscriptions, stream windows and command listener still running and still acting on what arrived — for up to a minute, and for minutes to an hour once restarts had slowed down. An agent that had stopped answering was left the same way. The old actor is now stopped as soon as the crash is seen, and the wait runs with nothing of it left behind. An agent started again during that wait, from the dashboard or with a command, is left running rather than replaced when the wait ends.

- **The dashboard comes up even when the broker is not there yet.** Its server checked the broker before starting and, finding it unreachable, did not start at all, while the REST API and the agents carried on and connected once the broker arrived. A broker that came up a few seconds after Wactorz, which compose and a Home Assistant restart can both produce, left port `8888` answering nothing until Wactorz itself was restarted. The server now starts regardless and connects to the broker in the background, retrying as the rest of Wactorz does; until then `/ready` answers `503` naming the broker, and `/health` stays `200`. The standalone `wactorz-monitor` command behaves the same way instead of exiting. A port already in use still stops it.

- **The Docker image carries Debian's security updates from the day it is built.** Its base image, `python:3.14-slim`, is published every few weeks, and fixes Debian ships in between reached the image only with the next base: a build could carry dozens of fixable CRITICAL and HIGH vulnerabilities in packages such as OpenSSL, util-linux and perl. The image now upgrades its Debian packages in a last step that CI and release builds never take from a cache, and clears the set-id bits an upgrade can restore. Every push now builds the image, starts it beside a broker, requires `/health` and `/ready` to answer on both servers with the app no longer running as root, and fails on any fixable CRITICAL or HIGH finding that is not accepted, with a reason and an expiry date, in `.trivyignore.yaml`. The base is pinned by digest and kept current by Dependabot. A failure while creating the runtime user is also no longer ignored during the build.

- **The REST API's `agent_name` reaches the agent it names, and the docs say what the code does.** `POST /chat` on port `8000` accepted `agent_name` and echoed it back, but every message went to main, so the MCP tool `ask_agent`, which promised to bypass the orchestrator, was `ask_wactorz` under another name. A name other than `main` now reaches that agent the way typing `@<name>` in chat does: main finds it running, spawns it from the catalogue, or asks the node it runs on, and the reply is that agent's. A name that is not a single word is refused with `400`. The docs had drifted from the code in several places, now corrected. The Docker Hub guide told Windows users with port `8888` taken to change `WS_PORT`, which does nothing once `.env` comes from `.env.template`: that file sets `MONITOR_PORT`, which is read first. The guide now says `MONITOR_PORT`. The WhatsApp sender is `TWILIO_WHATSAPP_NUMBER`, not `TWILIO_WHATSAPP_FROM`. The README says exposing the server without a key refuses to start, rather than warns. `SECURITY.md` no longer says uploads are never pruned, that the broker has no per-topic authorization, that the REST API has no origin check, or that nothing uses TLS. The security guide now says `/deploy` trusts a node's SSH host key the first time it connects, and how to require known keys instead. The Home Assistant state bridge's per-entity topics are off unless `HA_STATE_BRIDGE_PER_ENTITY` is set, as they always were; the docs said on. The bridge now reads that variable the way the rest of the configuration does, so a value such as `maybe` or an empty string means off in both places.

- **Agents clean up what they start, and a migration can no longer lose an agent's state.** Work agents hand to the background -- main's fact extraction after each turn, the package install behind a background spawn, `agent.run_in_background`, a one-shot actuation, a planner's report, the workers of the anomaly detector and time-series collector -- ran as tasks nothing held, so it could be dropped part-way through and went on running after its agent stopped; an install finishing after a shutdown still spawned its agent into the stopped system. It now belongs to its agent, which cancels it when it stops, and a failure in it is logged by name. A spawned agent whose start fails or is cancelled is no longer left registered but never started. Each `agent.window()` holds a broker connection that reconnects for as long as it is open, and stopping or restarting the agent left it open; stopping the agent now closes it. Two threads saving the same state file shared one temporary file, so one save could replace the file with the other's half-written copy; each write now has its own. And a migrated agent's state was wiped on arrival before the migrated copy was written, so a crash in between left it with none; the copy is now written first, and only then is anything it leaves out removed.

- **The MQTT outbox sends what did not fit, keeps sending without its database, and no longer replays old commands to nodes.** QoS 1 messages published while the in-memory queue was full were kept on disk but reloaded only at startup, so on a server that stayed up they were never sent; they are now reloaded as soon as the queue has room, in the order they were published. An outbox database that could not be opened -- a read-only or full disk, a corrupt file -- left the publisher sending nothing at all, heartbeats, commands and chat included, for as long as the process ran; it now delivers from memory, says at startup that unsent messages are lost if the process exits, and keeps trying to open the outbox, storing messages again once it can. And a command -- a spawn, stop, restart or migrate for a node, or a task for an agent -- stored because the broker was unreachable was replayed after a restart for up to seven days, and a node accepted it; one stored for more than 10 minutes now expires instead. A node's retained desired state keeps the ordinary expiry (`WACTORZ_RETENTION_OUTBOX_DAYS`).

- **An agent that keeps crashing is restarted more slowly, not given up on.** After `max_restarts` restarts within a minute the supervisor stopped the agent for good, so one whose broker, device or API was down for a few minutes stayed down after it came back, until someone deleted and spawned it again. Restarts now wait `restart_delay`, doubled with each crash in a row up to a minute; after `max_restarts` crashes in a row they slow to every 5 minutes, doubling up to an hour, and never stop. Main says so in chat when an agent slows down, and again when it has stayed up long enough to count as recovered -- for an agent on an edge node too, which the node now reports in its heartbeat. A restart waiting out its delay no longer holds up the supervision of every other agent. Ten errors now restart an agent only when they come within a minute, not over its whole life, so the odd handled error no longer restarts it sooner or later. The supervisor's status reports `crash_streak` and `slow_retry` in place of `exhausted`.

- **The WhatsApp webhook no longer starts without `TWILIO_AUTH_TOKEN`, and a slow reply is no longer sent twice.** It checks that each request is signed by Twilio, and a signature made with an empty token is one anybody can make, so with the token unset any sender on the allow-list could be impersonated; it now refuses to start, as it does without `WHATSAPP_ALLOWED_NUMBERS`. It also answered Twilio only once the model had, and Twilio gives up after about fifteen seconds and delivers the message again -- so a slow turn was answered, and paid for, twice. It now answers Twilio at once and sends the reply when it is ready, and ignores a message it has already taken in.

- **The manual agent fetches only public web addresses, and at most 50 MB.** Its URLs come from search results and from links in the pages it fetches, and it followed redirects anywhere and read a response whole, so a result could send it to a router's admin page or a cloud metadata address on its own network, or stream until it ran out of memory. Every hop is now checked before it is fetched, and a download stops at 50 MB. A manual on your own network can no longer be loaded by URL.

- **More secrets are kept out of the log.** A Telegram bot token reached the log inside the URL of every Bot API request whenever the HTTP client logged at INFO -- which `POST /api/logs/capture` can set -- and a Home Assistant token or an API key reached it whenever something wrote one out without a name beside it. Tokens are now also recognised by their own shape: Telegram bot tokens in URLs, JSON web tokens (the form of Home Assistant's), and `sk-`, `ghp_`, `github_pat_` and `xox?-` keys.

- **The REST API on port 8000 refuses other sites when it has no key.** It had neither the Host nor the Origin check the dashboard has, and with no `API_KEY` it answers anyone, so a web page could reach it by rebinding a name of its own to this machine, or post to it from another site. With no key it now applies the same checks as the dashboard, to everything but `/health`; with a key, which the compose stacks and the add-ons always have, a page cannot present the key and nothing changes.

- **Main's LLM answers only the edge nodes it deployed, and only on their own topics.** An agent on a node asks main's model over the broker, and main answered anything that published a request: any client on the broker could spend main's LLM budget, and name any topic for the answer, which main then published with an account the broker lets write anywhere -- a way for a node to write where its access list forbids it. A request must now name the node it comes from, be signed with that node's key, and ask for its reply on one of that node's own reply topics. A reply topic anywhere else gets nothing. An unsigned request follows `WACTORZ_NODE_SIGNING`: with `enforce`, the default, the agent is told it was refused; with `warn` it is answered and main says so in chat. **A node signs its requests from its next `/deploy`**, which upgrading main already calls for.

- **An agent spawned again under a name used before is supervised, and restarts when it crashes.** Stopping, deleting, replacing an agent's code or migrating it home left its supervisor entry retired, and an agent spawned later under the same name inherited that entry and ran unwatched: a crash left it down, with nothing said. "Delete it and spawn a new one", which the retirement message itself suggests, was one of those paths. An agent spawned again now takes the entry over with its own restart budget. Entries for agents that are gone for good -- deleted, ended by themselves, cleared by a reset, or a planner that has finished -- are now freed rather than kept, which each planner request used to add one of. Shutdown no longer stops part-way on an entry it cannot find, which left every agent after it running and its state unsaved. And a crash restart no longer brings back an agent deleted, reset or stopped while the restart was waiting to run.

- **A long agent message in the feed can be read in full anywhere.** Agent rows cut a message at 120 characters and kept the rest in a hover tooltip, which a touchscreen or the keyboard never shows and which flattened the message onto one line. They now open in place like log records: click the row, or press Enter or Space on it, to show the whole message with its line breaks. The text past the cut is also found by the feed's search now.

- **A pipeline triggered by an agent's topic is no longer refused as impossible.** Before designing a pipeline, the planner checks that what it needs exists, and that check was shown only Home Assistant's entities. A trigger that comes from a running agent instead — a Flic button, a sensor on a node — has no entity, so "when the Desk button is double-clicked, toggle the lamp" could be refused as "no Flic button entity". The check is now shown what the running agents publish as well, and judges only the Home Assistant targets against the entity list.

- **A refreshed Google access token no longer leaves the token file readable by other users.** The Calendar and Gmail integrations write their OAuth tokens to a file only its owner can read, but a token refresh wrote the file on its own, at the default permissions when it was the one creating it, and in place, so a crash mid-write could truncate it. Both now go through the same private write: created at 0600, and replaced whole.

- **Redeploying a node no longer deletes its agents.** A deploy kills the node's old process and starts the new one, and from the server that looked like a crash: the last heartbeats before the kill could already have gone quiet on an agent, and the new process's first heartbeats list no agents until it has reconciled against the desired state. The server counted those as the agent vanishing, removed it from the registry and rewrote the node's desired state without it, so the new node was told to run nothing — a quarter of a second after the deploy's `pkill`. The deploy now tells the server the node is being redeployed: until the node's first heartbeat after the restart, its missing agents are not pruned and its silence does not count as the node going away, and the miss counters are reset when the flag lifts. Agent state on the node was never touched, so an agent lost this way comes back with its memory once spawned again.

- **The compose stacks no longer run the app without an API key.** They declared `WACTORZ_EXPOSED_OK`, which is honest only while the ports stay on `127.0.0.1` — and the file's own comment said to drop that prefix to expose them, which then served an open API, agent spawning included, with nothing refusing it. Every container on `wactorz-net` could reach it regardless, Home Assistant under the `full` profile among them. Now a one-shot `api-key` service generates a key on first start when `.env` sets none, keeps it in a volume, and the app and Prometheus both read it; `API_KEY` in `.env` still wins. Read the generated key with `docker compose exec wactorz-python cat /run/wactorz/api_key`, or follow the one-time sign-in link in the app's log. The server reads a key from the file `API_KEY_FILE` names when `API_KEY` is unset, which also suits Docker and Kubernetes secrets. **Plain MQTT on `1883` is now published to the compose host only**, since it carries the broker password in the clear; remote nodes use TLS on `8883`, and a node still on plain MQTT needs `MQTT_EXTERNAL_BIND=0.0.0.0` in `.env` until it is deployed again. `.env.template` no longer lists `MONITOR_EXTERNAL_PORT`, which nothing read: the monitor is published on `MONITOR_PORT`. **Upgrade with `docker compose --profile python up -d --build`**: an image built before this ignores the generated key, and the app then refuses to start rather than run without one.

- **The Home Assistant add-ons no longer trust every other add-on.** The ingress bypass was accepted from the whole Supervisor network, `172.30.32.0/23`, where every add-on lives and any of them can set the ingress header. It is now accepted from the Supervisor's own address, `172.30.32.2`, the one Home Assistant tells add-ons to trust; `WACTORZ_INGRESS_PEERS` still overrides it. The add-ons also no longer run without an API key: with `api_key` blank, one is generated on first start, kept in `/data` and never shown, so another add-on can no longer reach ports `8000` and `8888` unguarded and spawn agents, and the add-ons stop declaring `WACTORZ_EXPOSED_OK`. The panel is unaffected, since ingress never consults the key. **If you published port `8000` or `8888` without an `api_key`**, set one; until you do, those ports answer only with a sign-in page or 401. Secret options are now masked in the add-on configuration screen.

- **`X-Forwarded-*` headers are believed only from a proxy you list.** The host check that stops DNS rebinding read `X-Forwarded-Host` from any caller, and a rebound page can send that header on its own same-origin requests without a preflight — so on a loopback install with no key, a web page could name `localhost` and drive the API, spawning agents included. `WACTORZ_TRUSTED_PROXIES` (addresses or CIDRs, empty by default) now names the proxies whose forwarded headers count; from anyone else they are ignored, and the first ignored one from each address is logged. The host check, the origin check, the session cookie's `Secure` flag and the sign-in throttle all read through that one rule, so behind a listed TLS-terminating proxy the cookie is now marked `Secure` and one guesser no longer locks every user out. **A setup behind a reverse proxy that relies on `X-Forwarded-Host`** needs `WACTORZ_TRUSTED_PROXIES` set to the proxy's address, or the proxy must pass the original `Host` through. Home Assistant ingress is unaffected.

- **One value an agent cannot store no longer costs it everything else it remembers.** A node keeps an agent's state as JSON, and the save streamed straight into the opened file — which truncates it first and then stops at the first value that will not serialise. A single `agent.persist('seen_at', datetime.now())` left invalid JSON where a good file had been, and the next start read that as unreadable and began empty, so the agent lost its counters, its calibration and its history at once. The state is now encoded before anything is written and the file replaced in one step, so an interrupted save leaves the previous contents; a value that cannot be written as JSON is dropped on its own and named in the log, as it already was when an agent migrates.

- **A program a node repaired stays repaired.** An agent whose code fails can be fixed by the LLM in place, and every route that rebuilt it used to hand back the program that failed — so a repaired agent was broken again by the next restart, by `/nodes restart-agent`, by being migrated home, or by the node rebooting, and was repaired over again each time. The node now keeps the running program where the first three read it, and main's spawn registry is brought up to date for the fourth. That last step is deliberately indirect: the node publishes a *notice* that a program changed, carrying no code, and main then asks for it on a signed topic quoting a token it minted and spends on use. Main acts on code a node sent only in answer to a question main asked — the same rule a migration follows — because code a node could volunteer would be filed for any agent it hosts and would then run wherever that agent went next. A forged notice costs one question and one answer.

- **Generated code that opens its own broker connection now dials the real broker.** `agent._mqtt_broker` and `agent._mqtt_port` — which the agent API exposes so a program can create an `aiomqtt` client of its own — were copied when the agent was built, and every agent is told its broker just *after* that: by the parent it was spawned from, or by the node running it. So they read `localhost:1883` for every agent, whatever the install actually used. Unnoticed wherever the broker really is local; wrong for the Home Assistant add-ons, a broker on another machine, and every agent on a node. They now read through to the agent itself, so there is no copy to go stale.

- **`agent.window()` no longer opens a broker connection every time it is called.** Generated code calls it from a process loop as readily as from `setup()`, and each call built a new window on a new connection — so the buffer being read was always the empty one just created, and the connections accumulated. A window is now created once per topic per agent, and starting one twice runs a single listener.

- **A contract an agent declares no longer discards what an earlier call declared.** An agent that declared its outputs and its inputs in two `declare_contract` calls — which models write often — kept only the second. Each call now adds to what is already known. On a node, where the spawn config's `publishes`, `subscribes`, schemas and `capabilities` now reach the agent, they are folded in as well and carried in its manifest, so the planner sees what an agent is for before it has published anything.

- **An agent withdrawn while its node is offline no longer starts when the node returns.** A spawn published to a node that was away waits in its broker session, and was delivered when the node came back even if the agent had been withdrawn in the meantime — by clearing spawns in a reset, or by main giving up on a node silent for longer than 90 seconds. Main now also queues a stop for each such agent, which the node receives after the spawn and which undoes it. The same stop reaches agents still running on a node that was silent that long: main has already removed them, and on the node's return they now stop instead of carrying on unsupervised.

- **Stopping Wactorz with one Ctrl-C or `docker stop` no longer occasionally hangs on Python 3.10 and 3.11.** On those interpreters a wait that completes in the same instant it is cancelled discards the cancellation, and both the MQTT client and the Home Assistant client wait that way. A stop request that arrived at that moment was lost: during startup the process carried on starting and then simply ran, and once it was running the dashboard's broker connection or the publisher went on waiting, so the process did not exit until something killed it. A stop request is now asked again until shutdown has begun, and shutdown asks each part again if its first request does not take — the agents, the publisher, the dashboard server, and any task still running at the end — instead of cancelling once and waiting without a limit. A stop that arrives while Wactorz is still starting goes through the same shutdown and stops whatever had started by then. Python 3.12 and later were not affected.

## [0.6.1] - 2026-09-14

Wactorz 0.6.1 is about staying up: agents and nodes now come through restarts, reconnects and their own bugs, and a long-running install stops filling its disk. A short summary comes first; the full account of each change follows it.

### Before you upgrade

- **Chat history older than a year is now deleted automatically.** Set `WACTORZ_RETENTION_CHAT_DAYS=0` before upgrading to keep all of it. Sensor history, attached files no message refers to and undelivered broker messages are pruned on their own windows too. The Home Assistant add-on offers each window as an option, and keeps chat for ever unless `retention_chat_days` is set, so updating the add-on deletes no conversation.
- **Redeploy your edge nodes.** Supervision under systemd, version reporting and shared broker connections all ship in the runner, which is copied to each machine, so an existing node keeps the old behaviour until `/deploy` runs again.
- **Vision agents need an `ultralytics` release that knows YOLO26**, now the default model family. Older releases fail with `FileNotFoundError` on the weights file.

### Highlights

- **Nodes come back after a reboot.** `/deploy` installs a systemd unit, and every heartbeat reports the Wactorz version the node runs.
- **Nothing is lost while reconnecting.** Commands, chat messages and Home Assistant triggers sent during a restart or a network blip are delivered once the connection returns, and a dashboard that lost the server reconnects on its own.
- **Moving an agent between machines is safe.** The move goes through the server, and the original is removed only after the new copy confirms it is running, even if the server restarts part-way.
- **One faulty agent stays contained.** `sys.exit()` in agent code no longer stops the whole application, and an agent that has finished its work can end cleanly with `await agent.stop()`.
- **Busy model providers are retried.** Rate limits, server errors, timeouts and dropped connections are retried with backoff for every provider, tuned by `LLM_MAX_RETRIES` and `LLM_TIMEOUT_S`.
- **Fewer stalls.** Database housekeeping runs on a background thread, and an agent shares one broker connection however many topics it watches.
- **Dashboard polish.** Deleting an agent asks first, the CPU meter no longer reads above 100%, the audio device picker is readable in a light theme, and an `@mention` of an agent that does not exist is answered in the conversation you are in.

### Added

- **Old data is now deleted on a schedule, so a long-running install stops filling its disk — which means chat history older than a year is deleted by default.** Nothing was ever pruned before: the chat history, the sensor and Home Assistant history and attached files grew for the life of the install, and a message the MQTT broker never accepted was kept and retried on every start, for ever. The server now deletes chat turns and time-series rows older than 365 days, and any attached file no remaining message refers to — or a day after it was uploaded, if it was never sent. A message still undelivered after 7 days is removed from the outbox, so it is no longer retried after a restart, and the log names its topic. Each window is a setting, `WACTORZ_RETENTION_CHAT_DAYS`, `WACTORZ_RETENTION_TIMESERIES_DAYS` and `WACTORZ_RETENTION_OUTBOX_DAYS`, where 0 keeps that store for ever — **set `WACTORZ_RETENTION_CHAT_DAYS=0` before upgrading to keep all of your chat history.** A deleted file frees its space at once; the two database files stop growing but do not shrink, because SQLite reuses the space it frees rather than returning it to the disk. A message whose file is gone still shows what was attached. The time-series collector agent keeps pruning by its own window, and with both in force the shorter one holds.

- **A node's heartbeat now says which version of Wactorz it runs, and what kind of process is answering.** Every heartbeat on `nodes/<name>/heartbeat` carries `version` and `runtime`, and the node list on the dashboard API and in `/nodes` shows both. A node deployed before this change sends neither; the server records it as the single-file runner at an unknown version rather than treating the silence as an error. This is the first step towards nodes that run the Wactorz package instead of a copied script: the server can now tell the two apart, and warn about a node that is behind. The contract between server and node — the topics, the heartbeat and spawn fields, and the state file a node keeps — is now pinned by a test, so a runtime that replaces the runner is held to the same one.

- **A deployed node now runs under systemd, so it comes back after a reboot.** The runner was launched with `nohup`, which meant a power cut left the node gone until someone redeployed it by hand, and a crash left it gone until someone noticed. A deploy now installs a `wactorz-node` unit, choosing the least privilege the machine actually offers: root if the deploy user is root, otherwise a user unit when lingering is enabled, otherwise passwordless sudo. When a machine offers none of those the old `nohup` launch still happens, but the deploy result now says `nohup — unsupervised` rather than reporting the same success as a supervised install — the two used to be indistinguishable until the power blinked. Redeploying an existing node stops its old runner first, and clears any unit left at a location an earlier deploy chose, so a node whose privileges changed does not end up starting two runners after a reboot. `~/wactorz/.env` now also carries the node's name, broker and port, so the unit needs no per-node text. The deploy also asks the node where the deploy user's home directory is rather than assuming `/home/<user>`, which is wrong for root and for homes not laid out under `/home` — uploads landed in one place while the virtualenv was built in another, so deploying as root could never work.

### Changed

- **An agent now shares one connection to the broker across all its subscriptions, instead of opening one each.** An agent that watched twenty topics held twenty separate broker connections, each authenticating and each costing the broker a session. Since agent code is written by a model, nothing stopped a generated loop from opening as many as it liked. Such an agent now costs one connection however many topics it watches, and a slow callback on one topic no longer delays the others. Messages on any single topic are still handled one at a time, in the order they arrived, and a topic whose callback cannot keep up now discards its oldest waiting messages rather than growing without limit. Agents running on remote nodes are changed the same way.

- **Moving an agent between two remote machines now goes through the server, and the agent is not removed from where it started until the new machine confirms it is running.** Previously the source machine handed the agent directly to the target and deleted its own copy immediately: if anything was lost in between, the agent was gone from both. It also meant one machine could tell another to start code, which is a capability no edge device should have. The server now asks the source to hand the agent back, places it on the target itself, waits to be told it started, and only then tells the source to delete its copy. If the target never confirms, the agent is put back where it was — it was stopped there, never deleted, so nothing has to be reconstructed. Migrating an agent back to the server works the same way, and a migration that cannot be completed locally no longer deletes the remote copy.

- **Vision agents default to Ultralytics YOLO26.** The planner and orchestrator prompts now name the model per task (`yolo26n.pt`, `yolo26n-pose.pt`, `yolo26n-seg.pt`, `yolo26n-cls.pt`, `yolo26n-depth.pt`) and rule out MediaPipe, torchvision and older YOLO releases. Left to its own knowledge the model reached for `yolov8n.pt`, or `yolov26n.pt` (which does not exist), or MediaPipe for pose. **Requires an `ultralytics` release that knows YOLO26** — older versions fail with `FileNotFoundError` on the weights file.

- **`/nodes shutdown` no longer claims the node will come back on its own.** The unit restarts the runner after a failure, and a shutdown is a clean exit — so the node stays down until it is redeployed, and the command now says that. Under the previously documented `Restart=always` unit the old wording was true but the command was unusable, because shutting a node down simply restarted it.

- **Deleting an agent now asks first, and names the agent it is about to remove.** Delete is the one thing you can do to a card that has no way back, and it happened on a single click with nothing in between — the button beside it, Stop, is undone by pressing Start again. A confirmation now opens naming the agent; cancelling it, pressing Escape or clicking outside it sends nothing. It is drawn as part of the dashboard rather than by the browser, so it matches the rest of the page and does not freeze everything else on it while it waits for an answer.

### Fixed

- **A message addressed to an agent name that does not exist no longer leaves the dashboard waiting.** Typing `@weather` where the agent is called `weather-agent` left the thinking dots up and the send button disabled for a minute, and the answer — "Agent @weather not found." — arrived only as a notification, in no conversation at all. The dashboard treats a mention it does not recognise as ordinary text and keeps you in the conversation you are in, while the server answered as the agent that had been named: a reply from an agent that does not exist, which the dashboard has no conversation to show it in and cannot match to the turn it is waiting on. Such a turn now belongs to the conversation it was sent from, so the refusal arrives there as a reply and ends the turn at once. Both halves of the exchange are kept in that conversation's history too, where before they were filed under the name that was not found and never shown again. A message to an agent that does exist, including one running on a remote machine, is unchanged.

- **One MQTT message the server cannot send no longer stops every message behind it.** The server sends its messages one at a time, in order, and sent a failed one again before anything else — for ever, if it could never succeed. One such message held up everything queued after it: spawns, stops, the acknowledgements that finish a migration. A message it had stored came back after a restart and held them up again. A topic containing `+` or `#`, or an empty one, was enough, and agents choose their own topics. Such a topic is now refused when it is published, with a warning naming it; a message the MQTT library refuses is dropped instead of retried; and a message that fails five times in a row on a working connection is dropped as one the broker will not take, with a warning naming its topic. An agent can no longer be given a name with `+` or `#` in it, or an empty one, since every topic it uses would carry it; one saved under such a name before is not brought back after a restart, and the log says why.

- **A conversation with the main agent from outside the dashboard is now kept in the chat history as it was actually had.** From Telegram, Discord, WhatsApp, the REST interface or the command line, main kept only the turns its model answered, and kept them wrong: the message was stored with an internal block listing the running agents in front of it, and the reply was the model's raw output — on a social channel, even a reply that was withheld and replaced before it was sent. Answers main gives without asking its model — controlling a device, a Home Assistant question, a pipeline, the planner, a refusal — were not kept at all. Every one of these is now kept once, as the words typed and the reply that was sent. A voice conversation through Reachy, which Reachy already shows in the chat, is no longer stored a second time under main. Turns held on the dashboard are unchanged, and rows already stored are left as they are.

- **A conversation with an LLM agent is now kept in the chat history whichever model provider it uses.** An agent wrote its conversations to the history the dashboard shows only when its model returned the answer all at once. When the answer streamed in — the usual case — the agent still kept the conversation in its own memory but never wrote it to that history, so anything that did not come through the dashboard itself, such as a message sent through the API, was missing from the feed after a reload. A streamed answer is now recorded the same way, once it has finished; an answer interrupted part-way is not, just as before for the non-streamed kind. Conversations held on the dashboard are still recorded once.

- **A message sent from the dashboard to the Home Assistant, Gmail or Calendar agent no longer appears twice.** The dashboard stores every conversation turn it carries, and those three agents stored their own turns as well, so each exchange with them was saved twice and shown twice in both the chat and the feed. The second copy also skipped the step that hides passwords and tokens typed into a message, which the dashboard's copy applies. The agents now leave a turn alone when the dashboard has already stored it, and still store it themselves when it arrives any other way — through the API, where theirs is the only record — with secrets hidden the same way. Turns already saved twice are left as they are.

- **Restarting the server in the middle of moving an agent no longer risks ending up with two of it.** Moving an agent to another machine finishes when that machine confirms it has started, and until then the move is remembered so it can be completed or undone. That memory was held only for as long as the process ran. Restart during the handful of minutes a move is open and it was lost, so the confirmation arriving afterwards matched nothing and was ignored, and the timeout that would have put the agent back never fired — leaving the agent restored here while the other machine may well have been running it too, both under one name and drifting apart from the same starting point. Moves in flight are now written down and picked back up on startup, so whichever way the move was going to end, it still ends that way. An agent moving *away from* this machine had a second trap: because the move was not yet confirmed, startup had already brought the agent back here, and the confirmation arriving afterwards left that copy running beside the one on the other machine. That copy is now stopped when the confirmation arrives, and its old state cleared. A move that ran out its time while the server was down is also undone as soon as the server starts, rather than a couple of minutes later.

- **The pause that used to interrupt everything now happens quietly in the background, for the main database too.** Agent state and the chat log are written to a database that batches its writes and folds them back into the main file later. That fold is the expensive moment — around seventy milliseconds on the memory card a Raspberry Pi runs from — and it was left to the database to decide when, which meant it happened in the middle of whichever agent was unlucky enough to trigger it, with everything else in the process waiting. The server now has a housekeeping task that does it on a schedule, on a background thread, and the point at which the database would do it itself is raised so the scheduled one normally gets there first. Raised rather than switched off: if the housekeeping ever stopped, switching it off would let the file grow until the disk filled.

- **Spawning, stopping and chatting no longer stall every agent in the process for a moment each.** A message that must not be lost is written to a small database before it is sent, and that write opened, committed and closed a connection of its own — twice per message, once to record it and once to tick it off. On the SD card a Raspberry Pi runs from, that pair of writes takes about sixteen milliseconds, and for every one of them the whole system stops: not just the agent that sent the message, but every other agent, and the keepalive that tells the broker this machine is still alive. It is paid on exactly the operations a person is waiting for, because commands to nodes and tasks to agents are the traffic that must not be lost — sensor readings and heartbeats are allowed to be, and never touch it. The connection is now opened once and kept, which is also what makes it possible to tell the database it need not force every write to the card immediately. Both halves are needed: keeping the connection alone saves almost nothing, and the setting alone is *slower* than before. Together they take those sixteen milliseconds to under a tenth of one. A connection that goes bad is dropped and reopened on the next write, so a passing fault stays passing.

  Not forcing every write to the card immediately means they accumulate, and folding them back in is itself a pause — a longer one, about sixty milliseconds, which the database would otherwise take on whichever message happened to cross its threshold. That would have replaced a stall on every message with a worse one now and then, so it now happens on a background thread while nothing is being sent, and the point at which the database would do it itself is raised to a level the scheduled one normally reaches first. Raised rather than switched off: if the background work ever stopped, switching it off would let the file grow until the disk filled, which is a worse failure than the pause it avoids.

- **An agent removed from a node no longer comes back the next time that node reboots.** The message that tells a node to run an agent was retained on the broker, which means it is handed to the node again every time it reconnects — long after the decision that produced it stopped being true. Anything that withdrew the agent afterwards, a migration rolled back or a delete, was a one-time instruction competing with a standing one, so the agent reappeared on the next reboot and ran alongside whatever had replaced it, two copies under one name drifting apart from the same starting state. Withdrawing that message was not possible either: it is addressed to the node rather than to the agent, so clearing it would have discarded whatever instruction was waiting in that slot, which may have been for something else entirely. Reaching a node that was switched off is the job of the retained description of what a node should be running — which is kept up to date, and which a rollback now empties — so the instruction itself no longer needs to outlive its delivery. A node that is merely offline for a while still receives it when it returns, along with anything that came after it.

- **The retry policy added for busy and unreachable providers now actually engages.** It was written to wait out rate limits, dropped connections and timeouts, and in practice almost none of them reached it. A refused or dropped connection arrives from the hosted SDKs as a class of their own that is neither a timeout nor an operating-system error and carries no HTTP status, so it was classified as a request that would fail identically however many times it was sent; the socket error underneath is now found by following what the exception was raised from, including the link that survives when a library deliberately discards the one before it. Matching on that rather than on the HTTP library's own classes also keeps this working when an SDK ships a private copy of that library, which is not the one this process imports and would not have matched. Two providers hid their failures in ways of their own. NIM answered every failed tool call with the same advice about the model not supporting tools, which turned a rate limit into a sentence about something else and dropped the status the policy reads — it is now passed through untouched when another attempt could help, and still explained when it could not. Gemini's streaming never raised at all: a failure was turned into text and delivered as though the answer had finished, so nothing was ever asked whether to try again, and a rate limit reached the user as an error message. It now raises while nothing has been read yet, which is the only point where a second attempt is safe; once part of an answer has been delivered the failure is still reported alongside it, because retrying then would repeat text the reader has already seen. A stream that goes silent before saying anything is treated the same way.

- **A migrated agent now keeps what it learns, and a migration that fails leaves it in exactly one place.** Three things went wrong once an agent had been moved. The state snapshot handed over during a migration is applied by taking the agent's state file away and writing the snapshot in its place — right on arrival, because the source held the authoritative copy at that moment, and wrong every time afterwards, because the agent has been living and accumulating on the target ever since; that snapshot was being kept in both of the records a node reads back, so a reboot reconciled the agent, found it still attached, and rolled the agent back to the moment it arrived, losing more the longer it had been there. Those records now describe what the agent *is*, and the snapshot rides only on the spawn message it belongs to, which the runner already clears once it has been consumed — upgrading is enough to fix an agent already in this state, since a snapshot left behind by an older version is dropped as the entry is read. Moving an agent from this machine out to a node also deleted the local copy before the node had it: it snapshotted the state, stopped the agent, wiped everything it had persisted, and only then sent it out, so a spawn that failed on the node for a compile error or a missing package left the agent in neither place. That copy is now kept until the node confirms the agent is running, and nothing is written to the spawn registry until then either, so a restart mid-migration brings the agent back rather than recording it somewhere it never arrived. Finally, a migration that timed out told the target to stop the agent but left it in that node's standing orders, so the node's next reboot started a second copy beside the one the rollback had just restored; the rollback now withdraws it there too.

- **A busy or unresponsive model no longer fails the request outright, or ties up an agent until the provider library gives up.** A rate limit answered the user with an error, even though waiting a moment and asking again is what the provider was asking for, and a request that hung held the calling agent until the provider library gave up on its own — a default that nothing here had chosen. Transient failures — rate limits, server errors, timeouts and dropped connections — are now retried with exponential backoff, and an attempt that runs longer than `LLM_TIMEOUT_S` is abandoned and retried. Errors that another attempt cannot fix, such as a rejected key or a malformed request, still fail immediately rather than costing three times the latency to say the same thing. A streamed reply is retried only while nothing has reached the reader, since a second attempt part-way through would repeat text they have already seen; the timeout there bounds the wait for the first chunk, so a connection the service never answers is let go while a long answer still runs to the end. When a provider says how long to wait, that number is used instead of our own backoff — it knows when its limit resets and we are guessing — unless it asks for longer than a minute, at which point failing is kinder than holding an agent. A request that runs out of attempts now fails with a message saying the provider was unavailable or rate-limiting us, so it no longer reads like the request was malformed. The spend cap is checked once per call rather than once per attempt: retries that were rate-limited cost nothing, and counting them would let a rate-limit storm trip a cap it never spent against. This sits in the same place as the spend cap, so it covers every provider — hosted and local alike — and a new one inherits it without carrying any retry code of its own. `LLM_MAX_RETRIES` and `LLM_TIMEOUT_S` set the policy; either can be set to 0 to turn its half off.

- **An agent whose code the model repaired at run time now actually runs the repaired code.** When `process()` kept crashing, the model was asked for a fix, the fix compiled and was saved for restarts, and the log said the agent was resuming with the patched version, but the loop went on calling the function it had before the repair, so the same crash continued until the Supervisor restarted the agent and only then picked up the fix. A repair now stops the old program (its process loop, its subscription listeners, anything it left open), then starts the repaired one from its own `setup()`, so module state the new code expects is built. The same stale-function mistake in the `setup()` repair path is fixed too. A crash gets a bounded number of repair rounds before the Supervisor takes over, the follow-up prompt tells the model what its previous fix still failed with, and every repair prompt carries the agent's description so the fix serves what the agent is for.

- **A node that has stopped responding is no longer reported as online.** Nodes send a heartbeat every few seconds, and the server records the moment each one arrives. Since heartbeats were being sent in a mode that asks the broker to hold undelivered messages, a server that had been disconnected received a backlog of old heartbeats on reconnect and treated each as proof the node was alive right then — so a machine that had been dead for hours appeared online, and the server would agree to move an agent onto it. Heartbeats and other routine status are now sent without that guarantee, so nothing is held and replayed; commands and results, where late delivery is still better than none, keep it.

- **Commands sent to an agent on another machine are no longer silently lost.** Stopping, deleting or restarting an agent that runs on a remote node is delivered over the broker, and both ends were asking for the cheapest, least reliable mode: a command issued while the agent was briefly reconnecting simply vanished, leaving the dashboard reporting it stopped while it carried on. The same applied to clearing an agent's stored setup, where a lost message could bring a deleted agent back on the node's next check. Both now use at-least-once delivery.

- **Chat and error messages from an agent survive a dashboard reconnect.** They were sent in the mode used for routine metrics, so anything an agent said while the dashboard's connection was re-establishing was gone — the agent had spoken and nobody saw it.

- **An agent that reacts to Home Assistant triggers no longer misses one while reconnecting.** Its listener kept no session with the broker, so a request to switch a light or a device that arrived during a reconnect was dropped, and nothing recorded that it had been.

- **A node no longer runs out of memory when the broker is unreachable.** Everything a node publishes — heartbeats, logs, agent results — waits in memory until the broker accepts it, and that queue had no limit: a broker that went away while agents kept working grew it until the machine, often a Raspberry Pi, ran out. The queue is now capped. When it fills, the oldest telemetry is discarded first, because the next heartbeat replaces it anyway and the freshest reading is the useful one; results, errors and the replies that decide where an agent lives are kept in preference to it. Publishing never waits for room, since making it wait would stall the agent that called it every time the broker was slow. Discards are counted and reported.

- **Messages sent to the server or to a node while it was reconnecting are no longer lost.** The server's listeners and each node's control channel asked the broker for messages at "at most once" and told it to forget them the moment the connection dropped, so anything published during a restart or a network blip was discarded rather than delivered. Only messages the broker had been asked to retain survived, which covered agent spawning and little else -- a stop, a restart, a migration or a delegated task issued at the wrong moment simply never arrived. Those connections now keep their subscriptions registered with the broker and ask for at-least-once delivery, so the broker holds what it could not deliver and hands it over on reconnect. Every kept session names how long it may be kept — a day for the server and its nodes — so an installation that is retired, or a node that never comes back, stops costing the broker memory instead of being remembered indefinitely. A named agent's subscriptions are covered too, and are held for an hour after it goes away — long enough to cover a restart or a reboot, short enough that an agent which is deleted, or a node that never comes back, does not leave the broker holding state for ever. An agent with no name of its own is not covered, because it is given a new identity each time it starts and could never reclaim what was held for the old one.

- **Two Wactorz servers sharing one MQTT broker no longer disconnect each other in a loop.** The publisher identified itself to the broker as `wactorz-publisher`, a fixed name with nothing to say which install it was. MQTT allows one connection per name, so a second server — a development instance pointed at the same broker was enough — took the name, the first reconnected and took it back, and neither stayed connected. Every long-lived connection now carries a name built from a per-install identifier written to the state directory on first run, so installs no longer collide and a reconnecting connection is recognised as the same one rather than as a stranger. The six long-lived listeners inside the server are named separately too; they previously connected anonymously, which worked only because the broker assigned each a random name. On a remote node the runner's two connections are now named after the node rather than randomly, which makes a duplicate runner visible instead of silent: two runners started under one node name now disconnect each other in a loop rather than both staying connected and both acting on the same commands. A node deployed twice by accident announces itself instead of quietly doubling up.

- **A dashboard tab that can no longer reach Home Assistant now says so, instead of failing silently.** Behind Home Assistant ingress, the dashboard watches for requests that keep coming back 503 -- three or more in a row, over at least a minute -- and treats that as a link it cannot recover. It stops reconnecting the socket and shows a blocking notice asking you to reopen Wactorz from the Home Assistant sidebar. Shorter runs are ignored: a restarting add-on answers 503 for a few seconds and comes back on its own, and any successful response clears the count. A 401 still redirects to sign-in, and deployments not behind ingress are unaffected.

- **A pipeline plan whose generated code contains a Python backslash escape no longer fails to parse.** The planner now repairs backslashes that are not valid JSON escapes before parsing, instead of falling back to a direct answer.

- **The main assistant now knows it speaks as Wactorz** and answers "who are you" and "what can you do" in user terms rather than reciting its internal manual.

- **A dashboard that has lost the server now reconnects instead of waiting for ever.** The connection carries a heartbeat, but the browser answers it in its own protocol handling and never tells the page, so an open socket proved nothing about whether anything was still listening at the other end. Behind a proxy the near half can outlive the far half -- the add-on restarting on a saved setting is enough -- and the page then looked connected while being connected to nothing: sending a message reported success, no reconnect was attempted because the close never came, and the reply never arrived. The dashboard now asks the server to say something every thirty seconds, and gives up on a connection that has carried nothing for seventy-five, closing it so the reconnect that already existed can run. Not specific to Home Assistant: a laptop that slept or a router that dropped the connection went the same way.

- **An agent that ends by itself now leaves the dashboard, instead of its card flickering in and out.** Agents that finish on their own — a planner that has answered, a one-off action that has been carried out, a schedule set to fire once — took themselves down but left the server still holding a record of them. The page then rebuilt its grid from two sources that disagreed: the list of running agents no longer named the agent, so every refresh dropped the card, while the running update the server pushes still carried it, so it reappeared. An agent that ends now withdraws the announcement it published when it started. That withdrawal is the one message every ending already sends, including from an agent running on another machine, so the dashboard can read it wherever the agent lived, and it takes it as the agent being gone. An agent that was retired after crashing past its restart budget is deliberately left on screen — that card is the thing the notification about it is asking you to look at.

- **The application CPU meter no longer reads above 100%.** It reported the figure `top` would give, which is a share of a single core: a process keeping two and a half cores busy read 263%, while the bar beside it was drawn on a scale that stops at 100, so the bar sat pegged at full and disagreed with its own label. The figure is now a share of the whole machine, so the two agree and the meter means what it appears to mean. On a machine where the number of cores cannot be determined the reading is left as it was.

- **The audio device picker is readable when the browser or the system prefers a light theme.** The list a dropdown opens is drawn by the platform rather than by the page, so it took the picker's pale text without the dark background behind it and the entries came out white on white — a menu that looked empty. The entries now carry their own colours, as the dashboard's other dropdowns already did.

- **An agent can no longer take the whole application down with it.** An agent's program is written by a model, and a model asked for an agent that stops after a while reaches for `sys.exit()` — there is nothing else in the agent API to reach for. That ends the process rather than the agent: every other agent stops, the dashboard goes away, and on a machine that restarts the service automatically it happens again on the next run. It needed no mistake beyond taking the request literally. A program that exits this way is now treated as what it is — a bug in that program — and goes through the same counting, reporting and automatic repair as any other error it could raise, leaving every other agent running. This covers all four places a program runs: its main loop, its setup, a task another agent sends it, and a callback for a topic it subscribed to — and the same guard runs on a node, which has no host to fall back on. Shutting the application down, and interrupting it from the keyboard, are unaffected.

- **Stopping the application while an agent is mid-shutdown no longer hangs on Python 3.10 and 3.11.** A stop cancels the supervisor's watch loop even while it is waiting for an agent's tasks to wind down, and the wait there could answer the cancellation with the result it had just finished collecting — the cancellation vanished, the loop went back to polling, and whatever was stopping it waited for ever. It showed up as an occasional sixty-second test timeout on the older interpreters; on a shutdown unlucky enough to land in the same instant it was the whole process that did not stop. The wait now reports the tasks that refused to stop and lets the cancellation through, on every version.

- **An agent can now be asked to stop when its work is done, and it goes away properly.** There was no way for an agent's program to say it had finished. Asked for something that runs for a while and then stops, the model wrote the only thing available — the Python call that ends a program — which the framework could only read as a crash: it would be rewritten by the model, restarted, and eventually reported as needing someone to look at it, having done exactly what it was asked. A repaired version would then run for ever doing nothing. Agent code can now say `await agent.stop()`. The agent leaves the dashboard, is not brought back on the next restart, and its cleanup runs; anything it was in the middle of answering is still answered first. Agents running on a separate machine end the same way, over the same route the rest of the system already uses to notice an agent is gone.

## [0.6.0] - 2026-08-31

### Removed — breaking

- **Pausing and resuming an agent are gone; an agent is either running or stopped.** Two ways to
  make an agent quiet is one more than the interface can explain, and the pair carried its own
  failure: a paused agent stayed registered and supervised, so it looked available to everything
  except the message loop. Stopping already does what pausing was reached for, and starting brings
  it back. **If you call `POST /api/actors/{id}/pause` or `/resume`** (or the un-prefixed
  `/actors/{id}/pause`), use `/stop` and `/start` instead — the four routes are removed. The
  `pause_agent` and `resume_agent` MCP tools, the `/pause`, `/resume` and `/agents pause` chat
  commands, and the `pause`/`resume` WebSocket commands go with them. `ActorState.PAUSED`,
  `MessageType.PAUSE`, `MessageType.RESUME`, `Actor.pause()` and `Actor.resume()` are removed from
  the public API, and `paused` is no longer a state the dashboard can report. Nothing persisted a
  paused agent, so no stored state needs migrating.

- **The `io-agent` and its `io/chat` MQTT topics are gone.** It was supervised in every deployment and subscribed to `io/chat` and `io/chat/control`, but nothing had published to them for some time: chat moved to the WebSocket, and the browser stopped speaking MQTT entirely. It was also the one inbound path that reached the *unrestricted* orchestrator, where Discord, Telegram and WhatsApp all go through the restricted surface — so it was a side door as well as a dead one. **If you publish to `io/chat` from an automation or a script**, that path is closed: send chat over `POST /api/chat` instead, or have an agent subscribe to a topic of its own, which is how the shipped integrations already work (`custom/reachy/*` is the worked example). Outbound telemetry is unaffected — every topic the system *publishes* is unchanged, which is the part the README's MQTT claim is about. `wactorz.IOAgent` and `wactorz.agents.IOAgent` are removed from the public API.

- **The OpenTelemetry integration is gone**, along with the `wactorz[otel]` extra, its two `opentelemetry-*` dependencies, the `otel` Compose profile and collector service, `infra/otelcol/`, the `OTEL_*` variables, the optional `otelcol` Prometheus scrape target, and the add-on's `otel_endpoint` / `otel_service_name` options. It exported metrics only — the same per-actor values `/metrics` already serves — so it duplicated a surface that is more portable without it. **If you were exporting to an OTLP collector**, run that collector with a `prometheus` receiver pointed at `/metrics` instead; it does the same translation with nothing to maintain here.
- **The InfluxDB integration is gone**, along with the `wactorz[influx]` extra, the `influx` Compose profile and service, the `INFLUX_*` environment variables, and the add-on's four `influx_*` options. It wrote one measurement — a point per chat turn — and nothing in the project ever read it back: there was no query path, no dashboard and no Grafana. What it did do was send message bodies to a store that is routinely another machine, which was the only path that took conversation text off the host. **If you were using it**, the chat log in SQLite holds the same turns and is unaffected; point your own collector at that instead. Nothing else changes — Prometheus and the chat log are untouched.

### Changed — breaking

- **A protected agent can now be stopped; it still cannot be deleted.** Protection covered both,
  which left the system agents with no controls at all once pausing went away. The two are
  different questions: these agents are defined in code rather than spawned, so deleting one drops
  a registry entry nothing can recreate, while stopping one is reversible and the card offers Start
  immediately. `main` is the exception and refuses stop as well, because stopping it leaves chat
  unanswered — the surface a user would reach for to start it again. Actors carry a new `essential`
  flag for that, reported alongside `protected` in agent payloads. **If you relied on
  `POST /api/actors/{id}/stop` returning 403 for `monitor`, `catalog` or `installer`**, it now
  stops them.

- **The bundled MQTT broker no longer accepts anonymous connections, and `docker compose` will not start without `MQTT_PASSWORD`.** The broker is the control plane — agent commands, chat, and the code spawned agents run all cross it — and its port is published to the host, so anonymous access was publish access to all of it from anywhere that could reach the port. **Set `MQTT_PASSWORD` in `.env`** (`MQTT_USERNAME` defaults to `wactorz`); compose stops with a message naming the variable rather than coming up open. There is no `mosquitto_passwd` step: the broker's password file is written at container start from those variables, so an existing deployment needs only the `.env` line, and changing the credential later is an edit and a restart. The development stack (`compose.dev.yaml`) needs no setup — it defaults to `wactorz` / `wactorz-dev` and now binds its broker to loopback, because a known password on a network-reachable broker is barely better than the anonymous one it replaces. **If you run your own broker**, nothing here applies; these are the settings the bundled one is configured from.
- **Edge nodes are given broker credentials by `/deploy`, and need redeploying.** The runner reads `MQTT_USERNAME` / `MQTT_PASSWORD` from its environment and nothing ever delivered them, so every deployed node connected anonymously — meaning the change above would have orphaned all of them, retrying forever with nothing useful in the log. A deploy now writes them to `~/wactorz/.env` on the node (mode `0600`) and the runner sources them at start, so they appear in no command line. A node uses `DEPLOY_<NODE>_BROKER_USER` / `_BROKER_PASSWORD` when set and this server's credentials otherwise; sharing the server's account is the workable default, at the cost that a stolen node holds full broker access. **Redeploy each node** — this and the package-name fix below both ship in the runner, which is a file copied to each machine.

- **The dashboard and API now listen on `127.0.0.1` by default.** They listened on every interface, so a fresh install served the dashboard, the whole API and the chat log to everything on the network without being asked to. **If you reach Wactorz from another machine**, set `WACTORZ_BIND_HOST=0.0.0.0` and read the next entry — you will also need to say why that is safe. The supplied Compose file and both Home Assistant add-ons already set it, so those are unaffected.
- **Binding to a reachable address with no `API_KEY` now refuses to start.** Previously it started and served everything to anyone who could reach the port; a warning was considered and rejected, because a warning scrolls past in a container log while the operator believes they merely changed an address. Three ways forward, and the refusal names all three: set `API_KEY`, bind to `127.0.0.1`, or set `WACTORZ_EXPOSED_OK=1` when the only route in is already authenticated — behind Home Assistant ingress, or a reverse proxy you control. A process cannot see its own port mappings, which is why a container has to declare this rather than have it inferred. **Running the plain image** — `docker run -p 8888:8888 …` — now needs one of those too: the image binds wide because a published port cannot reach a container's own loopback, but it cannot know whether you published to a loopback mapping or to the world, so it refuses until you say. **When Wactorz is started as a whole**, the refusal stops the process; when only the dashboard is embedded in a larger app, it logs and returns, so agents keep running and the dashboard simply never appears — one log line is the only sign, and it names the fix.
- **`API_KEY`, once set, is required on every monitor route except `/health`.** It was read by nothing there before. `X-API-Key` or `Authorization: Bearer` both work; `/health` stays open so container and uptime probes keep working. A browser cannot attach a header to its own navigation, so **setting a key means signing in** — see the sign-in entry below. Scripts, probes and integrations keep using the key directly and are unaffected by anyone signing out.

### Added

- **The dashboard header says which Wactorz is answering it.** Finding the running version meant
  reaching the machine, because nothing on the page named it. It is read from the server rather than
  built into the bundle: `static/app` is committed and can lag the wheel, so a version baked in at
  build time would name the wrong one exactly when someone is looking to find out what they are
  running. It sits beside the name and deliberately quieter than it — something to find when looked
  for, not something to read every time the page is open.

- **The chat shows that an agent is working.** Nothing appeared between sending a message and the
  first word of the reply, so a slow answer was indistinguishable from one that had gone nowhere. A
  row now stands in the agent's place until it replies, in that agent's own conversation only. It
  clears on the first word, on any ending -- including one that produces no text, such as a stop or
  an error -- and on a send that never left or a connection that dropped. Commands do not raise it,
  since they are answered before any agent sees them.

- **Reachy Mini v2 expands the opt-in experimental catalogue agent into an embodied voice
  interface.** It adds bounded camera and microphone capture, local or explicitly hosted STT,
  multi-turn VAD conversation, speech and interruption controls, sound localisation, health and
  reconnect diagnostics, and safer expressive motion. Reachy remains hidden from the normal
  catalogue list, installs its robot/media dependencies only when explicitly spawned, and keeps
  always-on listening, barge-in, and background motion disabled by default. Voice turns can route
  through Main using a gated interface envelope while staying in Reachy's dashboard thread.

- **The optional packages the code already reaches for are now installable by name.** Three features degrade quietly when a package is absent: cron schedules refuse with a hint, query results come back as dicts instead of a DataFrame, and the camera shim returns nothing. All three were reachable only by installing the package yourself, and none of them was declared, so there was nothing to install *by name* — the cron error even told you to `pip install croniter`, a package this project never mentioned. There are now `wactorz[cron]`, `wactorz[data]` and `wactorz[vision]` extras for them. `cron` and `data` join `wactorz[all]`; `vision` stays out because OpenCV is large and the shim degrades cleanly without it, so `all` continues to mean "everything but the heavy stacks".

- **Stopping an agent has a REST route, and every lifecycle command now says what it did.** `start`, `pause` and `resume` had routes; `stop` was reachable only over the dashboard's WebSocket, so anything scripted could start an agent and not stop it. `POST /actors/{id}/stop` fills that gap — it parks the agent and leaves it registered, which is what `DELETE /actors/{id}` has always done *and then removed*, so the two are now distinct rather than one verb wearing both names. **The bookkeeping that only the dashboard used to do is now shared by both paths**: a command records a feed entry, updates the state the API reports, and patches every open dashboard. Previously a command over REST executed and then said nothing, so `GET /actors` reported the old state until the agent's next heartbeat — and with the broker down, indefinitely: the response said the agent had stopped while every subsequent read said it was running. **Agents on a runner node can be commanded over REST too.** They are absent from the local registry by design, which made them indistinguishable from a typo, so a request the dashboard handled fine came back `404`; they are now reached over the broker as the dashboard reaches them, and a command that has no broker to travel through reports `503` rather than a hollow `200`.

- **A dashboard whose session has ended says so, instead of quietly freezing.** Sessions do not last forever, and one can be ended from another browser. That used to leave the page on screen and polling into refusals: cards stopped changing, the feed stopped, and nothing explained why — a page that looks alive and is not. It now returns to the sign-in page, and brings you back where you were once you are in. There is a sign-out control in the header too, which appears only when there is a session to end: an install with no key never had one, and under Home Assistant ingress you were signed in by Home Assistant, so ending a session here would end nothing.

- **Guessing the key through the sign-in form gets expensive fast.** The form compared whatever it was given, as often as it was given it, so a key short enough to type was a key worth guessing at network speed. A wrong key now costs a second before the next attempt from that address is even looked at, doubling each time, and five failures close the door for fifteen minutes. Signing in successfully forgets the count, so a typo before the right key leaves nothing behind. The wait is on the address that asked, and cross-site attempts are refused before they are counted at all — otherwise a page somewhere else could spend your allowance and lock you out of your own dashboard. **Behind a reverse proxy** every request arrives from the proxy, so the wait is shared rather than per visitor: forwarded headers are set by whoever is closest to the server and would let a guesser hand themselves a fresh allowance each time. Startup also now says so when the configured `API_KEY` is short enough to be worth replacing.

- **A guarded install has a dashboard again: sign in with the key, browse with a session.** Setting `API_KEY` protected the API and locked the browser out with it, because a page cannot attach a header to its own navigation. There is now a sign-in page: enter the key once and the browser holds a session cookie instead. **The cookie carries a random session id and never the key** — so it can be revoked on its own, and signing out does not disturb the scripts, probes and integrations that use the key directly. **On startup, with a key set, the terminal prints a one-time sign-in link** that skips typing the key; it works once, expires in fifteen minutes, and is printed rather than logged, so it never reaches the log file or the dashboard's log view. Sign out from this browser, or from everywhere at once. **Nothing changes for an install with no key** — that is still the default, still open, still protected by listening on `127.0.0.1` rather than by a credential. Home Assistant add-on users see no sign-in at all: the panel is already behind Home Assistant's own login.

- **The dashboard reopens on the agent you were last talking to.** The chat always started on `main` (or the first agent alphabetically) however many times you had picked someone else, so every reload put you back at the beginning. The agent you pick is remembered, and so is one you reach by `@mention`, since the conversation follows the message there. What is not remembered is a move the dashboard made *for* you, because the agent went away. The remembered name is checked against the agents that actually exist before it is used, so one that has since been deleted quietly falls back to the usual default. An agent that is merely stopped is still reopened, as it would be without a reload.

- **The application log is readable from the dashboard.** Startup lines, errors and tracebacks — the lines that explain a failure — used to exist only on the machine, reachable by SSH and `tail`. The activity feed now shows them alongside agent events, with a source filter (agents / application / both), a level filter and a search box, and a log row expands in place for the full text. Records come from a bounded in-memory buffer (~1000 entries, newest kept) over a new `GET /api/logs` endpoint, redacted as they are written — the filter scrubs known credential shapes before anything is stored. That redaction is a floor, not a guarantee, so treat the view as shareable-with-care: a log can carry what nobody chose to write into it.
- **Files can be attached to a chat message, and the agent reads them.** The composer has accepted attachments for a while, but nothing was ever sent with the message. Images now reach every supported provider, PDFs are read inline by Anthropic and Gemini (elsewhere the file is named and its contents omitted, as those formats have no document part), text files of any kind are inlined under their name, and audio is named but not transcribed. What a file is gets decided by its content, not by what the upload claimed, and a file that cannot be carried is named rather than silently dropped. Storage is on by default and turns off with `WACTORZ_UPLOADS=0`; uploads are capped at 25 MB, and clearing the chat history (or wiping everything) deletes the stored files with it.
- **`WACTORZ_BIND_HOST` chooses which network interface the servers listen on.** The dashboard, the REST API and the WhatsApp webhook all read it, so one setting moves all three rather than three hardcoded addresses. See the breaking entry above for the new default and what it means for an install reached from another machine. Not useful inside a container: a published port cannot reach a process bound to the container's own loopback, which is why the supplied Compose file and both add-ons set it explicitly. The REST API also now logs the address it actually bound rather than a fixed one.

### Changed

- **Catalogue dependency checks now respect exact version pins and distribution/import-name
  differences.** A recipe no longer reuses an importable but incompatible pinned version, and
  packages such as `webrtcvad-wheels` are recognised by the module they actually install.
- **One-off light commands now resolve common colour, brightness and follow-up requests
  deterministically.** Singular requests choose one best-matching light instead of fanning out,
  explicit plural requests still affect all matching lights, and malformed resolver output
  produces a safe no-match response.
- **Home Assistant automation requests now state explicitly when no automation was created.**
  Hardware recommendations remain available, but the response can no longer be mistaken for a
  successful write while automation creation is disabled.

- **Signing in survives a restart.** Sessions were held in memory, so every restart — an update, a crash, a `docker compose up -d` — signed every browser out and asked for the key again. They are now kept in the state directory and last the full thirty days, which is what the window always claimed. **A stolen file is not a way in**: what is stored cannot be turned back into a cookie, and it is written readable only by the account running Wactorz. **Changing `API_KEY` still ends every session**, with nothing extra to do — the stored sessions stop matching the moment the key does. Signing out, here or everywhere, still means it, and now stays meant after a restart. **Wiping agents does not sign you out**, and an install with no key writes no file at all, since there is nothing there to guard. If the file is ever unreadable, the worst that happens is you sign in again.
- **The dashboard is sent only the broker messages it uses.** The server subscribes to whole topic subtrees because agents publish freely within them, and forwarded every message inside them to every open browser — so whatever any agent happened to publish crossed the wire, including topics nothing on the page reads. Only the topics the dashboard acts on are forwarded now. Nothing on screen changes, and this does not affect what the server itself takes in: an agent's metrics update the dashboard exactly as before. **If you have written a custom agent whose own topics you were reading from the browser**, they are no longer relayed.
- **A web page on another site can no longer act on your Wactorz.** Every response carried `Access-Control-Allow-Origin: *` and every preflight was approved, so any page you visited while Wactorz was running could delete your agents, reset your system, or read your agent names, chat log and spend. Requests from another origin are now refused when they would change something, and responses to them are no longer readable by the calling page. The WebSocket is checked the same way — it is exempt from CORS entirely, so without this a page could still open it, watch the live feed and send commands. Requests carrying no `Origin` at all are unaffected, so `curl`, scripts and the Python client keep working. A dashboard hosted on another origin needs `WACTORZ_CORS_ORIGINS`.
- **A host name nobody configured is refused, closing DNS rebinding.** Checking the origin alone cannot see that attack: the attacker's page and the address it resolves to share a name, so they agree while the request reaches a server on your own machine. Loopback names and IP addresses are always accepted, so `localhost` and `192.168.1.5` are unaffected. **If you reach the dashboard by an mDNS or LAN name** such as `wactorz.local`, add it to `WACTORZ_ALLOWED_HOSTS`; the refusal is logged with the name to add. The Home Assistant add-on is unaffected — requests arriving through its panel are recognised as such.

### Fixed

- **Leaving `TTS_VOICE` empty now gives you the default voice, as `.env.template` says it should.** The template ships the setting blank under the line "Leave TTS_VOICE empty for the default", but the code asked for it with `os.getenv("TTS_VOICE", default)` — and a default argument applies only when a name is *absent*, not when it is present and empty. `.env` made it present and empty, so `""` travelled all the way to the speech synthesiser, which refused it: every attempt to speak failed with `Invalid voice ''` and nothing else to go on. **Anyone who copied the template and left that line alone had no speech at all**, while anyone without a `.env` was unaffected, which is why it survived. Whitespace is treated the same way now, since a `.env` line keeps trailing spaces more often than anyone intends.

- **Agents that cannot hold a conversation now say so, instead of replying with a dump of their own state.** Asking an actuator "how warm is the nursery?" returned `{'automation_id': ..., 'actuations_count': 1, ...}` — and asking it anything else returned the identical text, because the question was never read. The chat surface builds a reply by looking for a `reply`, `message`, `text`, `content` or `result` field and falling back to printing the raw payload; the Home Assistant actuator, the entity-map agent and the state bridge all answered with dicts that had none of them, as did a dynamic agent's three failure paths. Each now answers in a sentence that says what it is for and, where it applies, that it cannot answer questions — an actuator waits on a topic and calls a service, and telling you that is more use than telling you its actuation count. **Nothing changes for callers**: the structured fields are still there for the agents that delegate to these and read them, with the sentence added alongside. The two ways a reply reaches the chat also read it the same way now — an agent answering in this process was read `reply` first while one answering from a runner node was read `result` first, so moving an agent onto a node could have changed what it appeared to say, with nothing to point at. Both take `result` first, which is the field the prompts tell an agent to fill.

- **Scheduled agents on Windows no longer ignore the time zone they were given.** Windows ships no IANA time zone database, so `ZoneInfo("Europe/Athens")` found nothing there and resolution fell through its candidates to the machine's local time — quietly, because falling through is also what a genuine typo does. A schedule set for 08:00 in a named zone therefore fired at 08:00 local instead, and the only trace was a warning that read as if the zone name were wrong. The database now installs with the package on Windows, so a named zone resolves the way it already did on Linux and macOS. **If you run scheduled agents on Windows**, reinstall to pick it up and check any schedule whose zone differs from the machine's; nothing else changes, and no other platform is affected.

- **A subscribe callback that cannot receive the message is now refused when the agent starts, not when the first message arrives.** `agent.subscribe(topic, callback)` checks that the callback can accept the payload, but the check raised its error inside a `try` that caught it again, so it never reached anyone: an agent written with `def on_message():` instead of `def on_message(payload):` started cleanly and then failed on every message, logging a callback error each time with nothing to say the shape was wrong. The mistake is now reported at `setup()` with the line to write instead. **If you have an agent that subscribes with a no-argument callback**, it will fail to start rather than run and drop every message — the fix is to give the callback its `payload` parameter.

- **A dashboard whose connection dies is noticed instead of lingering.** The WebSocket was opened with no heartbeat, so a peer that went away without closing — a laptop suspended, a network dropped, a proxy that stopped forwarding — left a socket the server still believed was live, holding its share of resources and receiving broadcasts nobody would read. The server now pings an idle socket and closes it when the pings stop being answered.

- **A port already in use is reported as one line, not a traceback.** Startup checks the port first, but that check binds and releases, so something else can still take it in the moment before the real bind — and when it did, the failure surfaced as an aiohttp traceback with the actual cause several frames down. The bind that matters now reports for itself, names the port, and exits; the half-built server is torn down on the way out rather than left holding its listener. The earlier check remains as what it always was — a way to fail sooner and more clearly in the common case, not a guarantee.

- **An unrecognised URL can no longer inflate the metrics.** `/metrics` labels each request with the route it matched, but a request that matched nothing was labelled with the path as typed. Anything that walks a server looking for URLs — a scanner, a stray crawler, a broken link followed repeatedly — therefore added a permanent new series per distinct path, growing the metrics endpoint without bound and taking the scrape and its storage with it. Unmatched requests now share one label and are still counted.

- **Chat history reaches the persistent feed again.** Every turn handled by an LLM agent was written to the chat log by calling a method that does not exist, so each write raised and was swallowed by a handler that reported it at debug level — the turn was lost and nothing said so. Restarting therefore came back to an empty feed for those conversations even though the agent's own memory of them survived. The turns are now stored, and a write that genuinely fails is reported as a warning instead of disappearing.

- **A remote agent that answers quickly is heard.** Delegating a task to an agent on another machine published the request and only then started listening for the answer, so a fast reply arrived before anything was there to receive it and was dropped. The caller then waited out its full timeout and reported a failure for work that had actually been done — which looks like an unreliable node rather than a bug. The reply channel is opened before the request goes out now.

- **A broker that is away no longer costs memory without limit.** Messages waiting to be published were held in a queue with no ceiling, so a broker that was slow or absent grew it until the process ran out of memory. The queue is capped, and what gives way is telemetry — heartbeats, metrics and status, where the next sample replaces the last, so the newest is kept. Anything queued for guaranteed delivery is written to disk before it is queued and is never discarded to make room; at worst it waits for the reconnect that reloads it. Discards are reported, not silent.

- **An agent cannot keep its state outside the state directory.** Agent names become directory names, and while `/` and `\` were replaced, `..` contains neither — so an agent called `..` stored its state one level up, and a reset naming it reached the same place. It is refused now, at every store that turns a name into a path. Nothing changes for ordinary names: an existing directory keeps exactly the name it has, because renaming one would silently orphan that agent's state.

- **A failing request no longer answers with the exception it hit.** Errors from the database and from the speech service were returned verbatim, which meant a caller could be handed the state file's path or a third-party URL by asking for something that fails. The reply now says what went wrong in the service's own words, and the detail goes to the log where an operator can see it.

- **A reset now clears what it says it clears.** Agent state used to be one pickle file per agent; it is stored per key now, and the old file is still read at startup so nothing was lost in the move. What nobody noticed is that it was read *back* whenever the new store had no answer — so a reset emptied the store, the next read found it empty, fell through to the old file, and returned the very thing that had just been deleted. That lasted as long as the process ran, and on the old write path it put the deleted file back on disk. Clearing the chat only appeared to work: it leaves an empty conversation behind, and an empty conversation is still an answer, so the old file was never consulted — while a full wipe leaves nothing at all, which is what let it through. **If a conversation, a fact or a setting kept coming back after a reset, this is why.** Resets now reach the old file too, in the running process and on disk.

- **The composer names the agent it will send to as soon as the page loads.** It said a plain "Message…" until you picked someone yourself, because the input is built with the rest of the shell — before the chat view exists and so before there is an agent to name — and nothing refreshed it once there was one.

- **Edge nodes install packages by name only, and without a shell.** The runner built its `pip install` as a single string and handed it to a shell, with the package names taken straight from the spawn payload — so a name carrying `;` or backticks ran commands on the node, and one shaped like `--index-url=…` pointed the install at somebody else's package index. Names are now checked against what a package name may look like and passed as separate arguments, with no shell involved. A request naming anything else is refused whole rather than partly installed, the agent is not started, and the reason — naming the rejected values — is reported to the dashboard instead of being left in the node's own log, where nobody is looking when an agent fails to appear. **Edge nodes must be redeployed** to pick this up — the runner is a file copied to each node, so an old node keeps the old behaviour until it is updated.

- **A spawn config can no longer exempt its own code from the safety checks.** Agent configs carry a `trusted` flag that skips both the code sanitizer and the validator; it exists for the packaged catalog agents, whose code is written by us and does not have to pass a check aimed at generated code. But the flag was honoured on any config, and spawn configs are routinely written by a model — so a request that asked for an agent could ask for an unexamined one, and the flag was then saved and restored on every start afterwards. It is now accepted only for agents being restored from the spawn registry; anywhere else it is dropped, logged, and the code is validated as usual. Catalog agents are unaffected.

- **A state file that cannot be read is kept instead of overwritten.** Every load path treated an unreadable file as absent — log it, start empty, carry on — which is the right call for keeping an agent running, but the agent's next save then wrote straight over the file. The only copy of whatever it remembered was destroyed moments after the single log line about it scrolled past, so an agent that had quietly lost everything looked perfectly healthy. Such a file is now moved aside first, to `<name>.corrupt.<timestamp>` beside the original, and the failure is reported with the path it was kept at. The remote node runner did this worst of all: it discarded the error silently, leaving no record anywhere that anything had been lost.
- **A framework migration that failed is retried on the next start.** The stored version stood for two separate things — that the database schema was at version N, and that agent state data had been migrated to N — so when a schema migration succeeded and its paired data migration failed, the version was stamped anyway. The following start saw an up-to-date version, skipped everything, and the half-migrated data stayed that way permanently, with the one warning about it never appearing again. Data migrations are now tracked by what has actually completed, so a failed one is attempted on every start until it succeeds, and it no longer holds back the schema version, which is genuinely up to date. The schema version now also records how far the schema really got rather than assuming a run that stopped part-way finished.

- **The activity feed shows what the house did, not only what it measured.** It named the Home
  Assistant domains to keep, so a light turning on, a door opening or a switch firing could be
  missing while sensor readings filled the feed — and a domain Home Assistant added later was
  absent with nothing to indicate it, leaving a feed that looked quiet and was in fact blind. The
  noisy domains are named instead and everything else is shown, so an unknown domain appears rather
  than disappears. Noise can at least be seen and named; silence cannot.
- **"Hide heartbeats" no longer hides Home Assistant activity with it.** The filter matched a CSS
  class that health rows also carried, so turning it on removed rows that were never heartbeats. A
  row now records what it is, and the filter reads that rather than how the row was made to look.

## [0.5.3] - 2026-08-10

### Added

- **Images in an agent's reply are shown as images.** An agent answering with a camera snapshot or a generated chart sends it inline, and the chat rendered that as a wall of base64 text. Such images now appear in the message, bounded so a full-resolution frame cannot stretch the conversation, and clicking one opens it full size. Only real image formats are accepted — PNG, JPEG, GIF, WebP and AVIF, whether inline or fetched over http(s) — and anything else is left as the text it was rather than silently dropped. SVG is excluded on purpose, because it can carry scripts.
- **A stopped agent can be started again.** Stopping one left deleting it as the only remaining action, so stopping was effectively permanent. Agent cards now offer **Start** for a stopped agent, `/start <agent>` does the same from chat, and the agent goes back under supervision — without that it would run unwatched, crashing and staying down. This is not the same as `/agents restart`, which re-creates an agent from its saved spawn configuration; Start resumes the one that is already there, including built-in agents that were never spawned from chat.

### Changed

- **The device-control prompt carried ~2.4x more data than the model could use.** Every actuation sent the full dashboard payload to the LLM — `unique_id`, `platform`, `swid`, icons, entity pictures and feature bitmasks — none of which any prompt in the codebase mentions. On a real home that is ~24k tokens per request, of which `unique_id` alone was the single largest field. The resolver now receives only what it reasons over (entity id, names, area, state, and the colour attributes), roughly halving the prompt: 24.3k -> 10.3k tokens on one setup, 26.3k -> 12.1k on another. Post-processing still sees the full payload, so colour repair is unchanged. This matters most for small local models, where the noise both competes for attention and can overflow a short context window.

- **The LLM spend limit now applies to every call.** `LLM_COST_LIMIT_USD` was checked only on the main chat paths, so the roughly 46 places that call a provider directly — the planner, dynamic agents, the actuator, fact extraction — kept spending after the cap was reached. The check now lives on the provider itself and covers completions, tool calls and streaming alike, so a path added later inherits it. **If you set a limit:** it will now stop work it previously let through.
- **The REST API key guards every route except `/health`.** Only `POST /chat` checked it, so deleting an actor, sending it a message, and pausing or resuming it were open even on an install that had set a key. The check moved into middleware, so a route added later is covered without anyone remembering to guard it, and the comparison is now constant-time. `Authorization: Bearer <key>` is accepted alongside `X-API-Key`. `/health` stays open so container and uptime probes keep working. **Installs with no API key set are unaffected — every route stays open, exactly as before.** **If you set one:** scripts calling anything other than `/chat` must now send it, and a Prometheus scrape of `/metrics` needs an `authorization` block in its scrape config.
- **The WhatsApp webhook verifies Twilio's signature.** It checked the sender number against the allow-list, but a forged request can name any sender it likes — so the allow-list was authorising callers it had never authenticated, and anyone who found the URL could spend LLM budget and make the bot send messages. Requests are now validated against your Twilio auth token, and one that is unsigned or wrongly signed is refused. `X-Forwarded-Proto` and `X-Forwarded-Host` are honoured, so a reverse-proxied deployment validates against its public address rather than the internal one. **If WhatsApp runs behind an unusual proxy chain:** validation depends on the request URL matching the address Twilio signed.
- **`/actors/{id}/metrics` reports real numbers.** `messages_received`, `heartbeats` and the three LLM token and cost fields were hardcoded to zero. Actors that do no LLM work still report zero spend, because they have none.
- **Remote nodes are deployed from configured targets, and SSH credentials no longer travel through chat.** `/deploy` accepted a host, user and password as chat arguments — an unauthenticated request could hand the server a live credential and have it connect anywhere, and because chat is written to the conversation history and the chat log, the password stayed on disk long after the deploy finished. The machines Wactorz may connect to are now listed in the environment, each with its own credentials: `DEPLOY_TARGETS=rpi-kitchen` plus a `DEPLOY_RPI_KITCHEN_*` block for the host, user, key or password and broker (see `.env.template`), or a `deploy_targets` list in the Home Assistant add-on's options. `/deploy` takes a node name and nothing else; run it bare to list the configured targets. Leaving a target's host unset resolves `<name>.local` over mDNS. The installer agent resolves credentials for itself and ignores any a task payload carries, so a request phrased as ordinary conversation cannot supply them either, and it no longer stores an SSH password in its own state — passwords written there by earlier versions are deleted on first start. **If you deploy remote nodes:** add a target block before upgrading, or `/deploy` will have nothing to offer. `/deploy-pkg` likewise takes a node name and no longer prompts for a password.
- **Remote nodes are configurable from the Home Assistant add-on, with their broker requirement documented.** A `deploy_targets` list in the add-on options maps to the same environment variables the standalone app reads, defaulting to empty so nothing changes for an existing install. What it cannot yet do is now written down rather than discovered: a remote node runs on its own machine and dials the broker over the network, so it needs one it can both reach and connect to anonymously. The add-on's embedded broker is not published to the network and cannot serve a node at all, and broker credentials are not delivered to a node yet, so the Home Assistant Mosquitto add-on cannot serve one either — an external broker accepting anonymous connections is the supported arrangement for now.
- **A node name that cannot be an MQTT topic is refused instead of deployed.** The name becomes one level of every topic the runner uses — `nodes/<name>/heartbeat` to publish, `nodes/<name>/spawn` to subscribe — so a `#` or `+` in it left a node that connected to the broker, was refused on every publish and every subscribe, and reconnected every three seconds forever while the deploy that started it reported success and the node never appeared in `/nodes`. A `/` was quieter still: it added a topic level, so the runner worked but published where nothing was listening. Deploy now refuses such a name before it touches the network, and the runner exits with an explanation rather than retrying if it is started with one anyway. Worth knowing when writing `DEPLOY_TARGETS`: in a `.env` file `#` only begins a comment when a space precedes it, so `DEPLOY_TARGETS=rpi-kitchen#,rpi-garage` names a node `rpi-kitchen#`.
- **SSH host keys are verified when Wactorz connects to a remote node.** Every connection passed `known_hosts=None`, which accepts whatever key answers — so anything that could win the race for a node's address on the local network collected the SSH credentials sent to it. A machine that has not been connected to before now has its key recorded on first contact, the same trust-on-first-use that interactive `ssh` performs, and a later change to that key fails the connection instead of being accepted silently. Learned keys live in `<WACTORZ_STATE_DIR>/known_hosts` unless `DEPLOY_KNOWN_HOSTS` points elsewhere. Set `DEPLOY_STRICT_HOST_KEYS=1` to turn off first-use learning entirely, after which an unknown host is refused until its key is added by hand.
- **Credentials are redacted from the log file and the console, and `wactorz.log` now rotates.** Broker URLs like `mqtt://user:password@host`, `Authorization` headers, `password=`/`api_key=` pairs and private keys were written verbatim to a file that grew without bound. Known patterns are replaced with `[redacted]`; the log rolls at 10 MB keeping 5 backups, and `wactorz-reset` deletes those backups. Known shapes only — not a guarantee that no secret ever reaches disk. Logging is now configured at startup rather than on import, so importing Wactorz as a library no longer overrides your own logging setup; call `wactorz.monitoring.log_setup.setup_logging()` for the old behaviour.
- **The dashboard address is printed when startup finishes, rather than when the web server binds.** It used to appear early and scroll out of view under the agents starting up.
- **The Home Assistant add-on no longer publishes its ports to your network.** The dashboard and REST API were mapped to host ports `8888`/`8000`, so anything on the network could reach them directly, bypassing the Home Assistant login that protects the add-on panel. Nothing is published by default now — open Wactorz from its panel, or assign a host port under the add-on's Network section if you deliberately want access from outside Home Assistant.
- **The add-on asks for less authority over Home Assistant.** It requested the Supervisor `admin` role — full Supervisor API access, including every other add-on's configuration and secrets — and used none of it. It now runs with the default role; the Home Assistant core API it actually calls is unaffected.
- **The add-on's embedded MQTT broker requires credentials and no longer runs as root.** It accepted anonymous connections from anything that could reach it on the Home Assistant container network, and stayed root in order to write its own persistence directory. It now generates a credential on first start, keeps it under `/data` so it survives restarts and updates, authenticates every connection, and runs as the unprivileged `mosquitto` user.
- **The Docker image runs as an unprivileged user.** Previously everything ran as root. The container now drops to a dedicated user after preparing the state directory, gives up every Linux capability except the three that preparation needs, mounts its root filesystem read-only, and forbids acquiring new privileges. Packages that agents install at runtime now live in the state directory rather than inside the image, so they survive the container being recreated instead of vanishing with it.
- **Stopping the container is graceful.** Nothing installed a signal handler, and the kernel does not deliver default signal actions to process 1, so every `docker stop` was ignored until the timeout expired and the process was killed outright — losing the agents' shutdown, a clean broker disconnect, and anything still to be written. An init process now runs at process 1, so agents shut down properly and stopping is immediate.
- **Docker Compose binds the dashboard, REST API, Prometheus and InfluxDB to localhost.** They were published on every interface, so a development stack was reachable from the whole network by default; they are now reachable from the host only. Remove the `127.0.0.1:` prefix on any port you mean to expose deliberately. The MQTT broker is unchanged — remote nodes connect to it across the network by design.
- **InfluxDB no longer ships with default credentials.** The compose service seeded a real admin account and API token from hardcoded values. Set `INFLUX_USERNAME`, `INFLUX_PASSWORD` and `INFLUX_TOKEN` in `.env` before enabling the `influx` profile; there are no fallbacks.
- **The broker's configuration is mounted read-only.** The Mosquitto image chowns everything under its config directory at startup, which travelled back through the bind mount and rewrote the ownership of a file tracked in this repository — invisible to Git, which does not track ownership, and enough to break the broker under rootless Podman afterwards.
- **The broker no longer logs every health check.** The compose health check reconnects every ten seconds, and each probe produced three lines that buried everything else.

### Removed

- **The local network scan `/deploy` ran when it was given no host.** Discovery fell back to probing port 22 across the whole local `/24`, so a single chat message swept the operator's network for SSH servers and reported what it found — the sort of thing intrusion detection exists to catch, and on an unauthenticated chat endpoint it was available to anyone who could reach the port. Discovery is now a single mDNS lookup of `<node>.local`, which asks about one machine and learns nothing about any other. Set the node's host explicitly if mDNS is not available on your network.
- **The devops-agent example in the orchestrator's prompt.** It was a template for generated code that took an SSH password out of a task payload and connected with host-key checking disabled, so an agent written from it bypassed the credential and host-key handling everywhere else. The prompt already directed the model to the installer agent, which handles SSH deploys natively; it is now the only supported route to a remote machine.
- **The unused `NAUTILUS_SSH_KEY` and `NAUTILUS_STRICT_HOST_KEYS` settings.** Both were read from the environment and never used by anything — leftovers from NautilusAgent, which went with the `wactorz/experimental_agents/` package. The deployment and Windows guides documented them anyway, walking through generating a key and then setting a variable that did nothing; those pages now describe the deploy-target settings that actually apply.
- **Redis support.** It held three values — observed samples, agent metrics, heartbeat state — each of which normal operation rebuilds, so nothing durable was stored there. It was also optional only at startup: connectivity was checked once, and a Redis that died mid-run turned every persistence call into an error that fed the agent-restart path. Those values now live in process memory, which is what every deployment was already using, since the default URL pointed at the application's own container. `REDIS_URL` is no longer read. **If you embed Wactorz:** `init_persistence()` no longer takes `redis_url` and returns `(db, pickle_store)`; `PersistenceAPI(db, pickle_store, name)` drops its middle argument; and hand-written migrations change from `migrate_state_N(db, redis, pickle_store)` to `migrate_state_N(db, pickle_store)`.
- **The `wactorz-monitor` command.** It started the dashboard as a standalone process, separate from the agents, and chat then had to travel to them over MQTT and back. Every supported way of running Wactorz — `wactorz`, the container, the Home Assistant add-on — starts the dashboard in the same process as the agents, so that second path had no users and simply doubled the code every chat message could take. Run `wactorz` instead. As part of this, `POST /chat/stop` no longer returns the `published` field, which only ever reported whether the stop request had been forwarded over MQTT.
- **The MQTT WebSocket listener, on both brokers, and the `mqtt_ws_port` add-on option.** The listener existed for a browser MQTT client the dashboard no longer has — real-time updates arrive over the monitor's own WebSocket — so it was an open endpoint with no consumer, and in the Compose stack it was published to every interface. The add-on's listener on `8083` and the Compose broker's on `9001` are both gone, along with the `mqtt_ws_port` option, `MQTT_WS_EXTERNAL_PORT`, and `--mqtt-ws-port` on `wactorz-monitor`. **If you connect anything else to the broker over WebSockets** — an MQTT client in a browser, Node-RED, a dashboard of your own — add the listener back to `infra/mosquitto/mosquitto.conf` and republish the port. Existing add-on installations may log a one-time "not in schema" notice for the removed option until their configuration is saved again.

### Fixed

- **Entities without a device were invisible to device control and planning.** `fetch_devices_entities_with_location` grouped the entity registry by `device_id` and skipped anything without one, so entities created outside the device registry — SmartIR and template climate, manually configured Local Tuya devices, helpers — never reached the actuator or the planner. They are visible on the user's own dashboard, so "turn on the air conditioner" simply found nothing to act on. Such entities are now emitted as area-grouped pseudo-devices, keeping the output shape (a list of devices) unchanged for every consumer. Disabled entities are now skipped as well: they have no state and cannot be actuated, so offering them to the model can only produce service calls that silently fail.

- **A quoted `LLM_OVERRIDES`, `LLM_PROVIDER` or `LLM_MODEL` no longer sends a model name that does not exist.** Several ways of setting an environment variable keep the quotes as part of the value — Windows `set VAR="…"`, Docker's `env_file`, an unbalanced quote in a hand-edited `.env`. In `LLM_OVERRIDES` those quotes then land on the first site name and the last model name once the value is split on `,` and `=`: the site silently matches nothing and falls back to the global provider, while the model becomes one character away from real and every call for that site fails with `404 … model: claude-sonnet-4-6"` — a planner that 404s its way to a degraded answer while the rest of the system carries on normally. Surrounding quotes are now stripped from the value as a whole and from each site and model, and from `LLM_PROVIDER` and `LLM_MODEL` as well, where the same mistake fails every call rather than one site's.
- **An `LLM_OVERRIDES` entry for a site nothing reads is reported rather than ignored.** Only malformed entries warned; one that parsed cleanly but named a site the code never asks for — a typo like `plannr=`, or a site that has since been renamed — was accepted into the table and then never consulted, which looks exactly like an override that was applied and had no effect. Such an entry is now skipped with a warning naming the known sites. The startup line also logs the parsed overrides rather than the raw string, so what each site actually resolved to is visible, and an entry that was dropped is visible by its absence.
- **`LLM_TEMPERATURE` no longer breaks every Claude call on a current model.** Anthropic removed the sampling parameters with Claude Opus 4.7 and has kept them out of every model since, so a request carrying `temperature` is refused outright — `400 … 'temperature' is deprecated for this model` — and with the setting present in the environment that was every chat, plan and tool call, not an occasional one. The Anthropic provider now omits the parameter for the models that dropped it, and if a model too new to be named refuses it anyway, that request is retried once without it and the parameter is left off for the rest of the run rather than failing again. Providers that still take a temperature are unaffected, and a temperature that is merely out of range is still reported as the configuration error it is. Fallback prices for the newer Claude models were added alongside, so a run on one is costed rather than recorded as free when the price catalogue cannot be fetched.
- **A malformed request body is answered with 400 rather than 500.** The REST endpoints that read named fields off a JSON body raised when handed a list, a bare string or invalid JSON, reporting a server fault for what was a caller's mistake.
- **A paused or stopped agent no longer answers chat.** Pausing and stopping suspend the agent's message queue, but messages sent from the chat view reach an agent directly rather than through that queue — so a paused agent kept replying as though nothing had happened, and a stopped one kept answering after it had been shut down. Both now decline, as does an agent that has failed and is waiting to be restarted. Pausing, resuming, stopping and deleting also behave the same whichever route they arrive by: the dashboard, chat commands, the REST interface, or another agent. Two of those routes previously skipped telling the supervisor that the stop was deliberate, so the agent was restarted moments later, and neither respected protected agents.
- **Pause, resume, stop and delete reach the agent even when the broker is unreachable.** Commands from the dashboard were always sent over MQTT, including to agents running inside the same process — so with the broker down nothing happened, while the dashboard reported that it had and went on showing the agent in its old state until the next heartbeat. Agents running locally are now acted on directly; MQTT is still how agents on other nodes are reached, and a command that could not be delivered is reported as a failure instead of a success. Deleting an agent also releases it from supervision on this path, which it previously did not — the watchdog noticed the silence and restarted the agent that had just been deleted.
- **The document-to-slides agent no longer freezes everything else while it builds.** Installing its Node dependency and running the slide builder were called in a way that stopped the whole process for as long as they took — up to three minutes between them — so no other agent ran, no broker messages were read, and the timeout meant to bound those very steps could not fire. They now run alongside everything else.
- **An interrupted save no longer discards an agent's stored state.** State files were written in place, which empties the file before the new contents are written, so a crash or a full disk partway through left a file that could not be read back. An unreadable state file is treated as an absent one, so the agent restarted with nothing rather than with the previous save. State is now written alongside and swapped in once complete, leaving the last good version untouched if the write fails — and a save that fails is reported rather than noted in debug logs.
- **The dashboard no longer slows the system down as agents are added.** Every message from the broker rebuilt the whole dashboard state and pushed it to each connected browser in turn — and rebuilding it queried the database once per agent, so the cost grew with the number of agents while sitting between the broker and everything waiting on it. A browser on a slow connection made it worse: the server waited for that one client before reading the next message, so one stalled tab held up the others and the agents' own traffic. Live updates now carry only what changed, each browser is served independently, and one that falls too far behind is resent the full picture rather than a partial one.
- **Several defects in how state was stored.** Sensor readings written one at a time were never committed, so anything not going through the batch writer was silently lost. Database connections were opened and never closed, which left the file locked after a `wactorz-reset` and could block cleanup. An agent whose name contained `..` wrote its state file outside the state directory — those files are loaded back with `pickle`, so a name from an untrusted source could place executable content somewhere it would later be run. And agent state ignored a blank `WACTORZ_STATE_DIR`, landing in a directory literally named from the whitespace while the database and logs went elsewhere. Shutting the storage layer down now also discards its short-lived values, so an agent restarted under a name used earlier no longer recalls the previous run's metrics. The layer is split into one module per store, with everything process-wide in one place, so a change to one no longer means reading a thousand lines.
- **Stopping Wactorz took three interrupts, and `docker stop` never worked at all.** The first interrupt did shut the agents down cleanly, but the command-line interface read your typing on a thread that could not be interrupted, and the interpreter then waited for that thread twice more on the way out. Separately nothing listened for the signal a service manager sends, and a process running as the container's first process is given no default handling for it — so `docker stop` and `systemctl stop` waited out their timeout and killed Wactorz mid-write, losing the agents' shutdown and anything not yet saved. One interrupt, or one stop, now shuts everything down in well under a second and reports success rather than failure.
- **The log file assumed the working directory was writable.** `wactorz.log` was opened at a path relative to wherever the process happened to start, while the rest of the state resolved from `WACTORZ_STATE_DIR` — so a service started from a directory it could not write to failed immediately at startup, and clearing the logs could look for them somewhere the application never wrote. The log now sits with the rest of the durable state, and `wactorz-reset` truncates it there.
- **A configured `WACTORZ_STATE_DIR` only moved part of the state.** The central stores honoured it, but every agent was still created with a working-directory-relative `./state`, so a deployment that pinned an absolute durable location — the Home Assistant add-on, or any container with a mounted volume — had agents writing beside the process instead, and the one-time migration of pre-upgrade pickle state looked in the wrong place. The path now resolves in exactly one place for the whole system: an explicit setting first, then `WACTORZ_STATE_DIR`, then `./state`. A blank `WACTORZ_STATE_DIR=` left in a `.env` file counts as unset rather than resolving to the working directory, and `wactorz-reset` still targets the same location the app writes to without creating it just by being imported.
- **GitHub releases no longer paste the entire changelog into the release body.** The release
  workflow used `CHANGELOG.md` verbatim, so every release page carried `[Unreleased]` plus every
  past version — an endless scroll. It now extracts only the section matching the tag, and fails
  the job if no section for that version exists rather than publishing empty notes.

## [0.5.2] - 2026-07-30

### Added
- **Per-call-site LLM overrides (`LLM_OVERRIDES`).** Route individual call sites to different
  providers/models — e.g. `LLM_OVERRIDES="intent=ollama:qwen3:4b,planner=anthropic:claude-sonnet-4-6"`
  runs intent classification on a local model while the planner stays on a hosted one. Sites:
  `main`, `intent`, `planner`, `actuator`, `ha`, `dynamic`; unlisted sites keep the global
  `LLM_PROVIDER`, and a malformed entry falls back to it with a warning instead of failing startup.
- **`LLM_TEMPERATURE`.** Sets the sampling temperature for every LLM call across all five providers
  (Anthropic, OpenAI, Ollama, NIM, Gemini) — `0` for deterministic classification and device
  control. Unset keeps each provider's own default, so existing installs are unaffected.
- **Call-site evaluation harness (`python -m wactorz.evalharness`).** Benchmarks any set of
  `provider:model` specs across the framework's LLM call sites using the production system prompts,
  with automatic scoring (label match, JSON action match, plan validity, codegen compile + required
  functions), latency and cost capture, JSONL records and a CSV/console summary. Takes
  `--temperature` and records it with every result.
- **Startup line naming the active LLM.** Boot now logs `LLM: <provider>/<model> | temperature=…`
  (plus any overrides), so the effective model configuration is visible without external dashboards.
- **Social channels (Discord/Telegram) as capability-restricted companions.** They now run
  *alongside* the primary interface (e.g. the HA add-on dashboard) whenever their token is set,
  instead of only as a standalone `--interface`. Messages reach the main agent in a **restricted
  mode**: full conversation, Home Assistant queries, and device control are allowed, but spawning
  agents, deleting agents, running code, pipelines/automations, and admin (slash) commands are all
  unreachable — enforced at the actions (intent routing, `<spawn>`/`<delete>` execution) rather than
  by guessing intent from the text, so it can't be talked around. Delegation is limited to an
  allow-list of safe native agents (fails closed), so it can't be used to launder code execution
  through a running `DynamicAgent`/`code-agent`. These channels previously routed straight to the
  unrestricted orchestrator. A channel whose token is set but whose
  library is missing is now skipped with a clear warning naming the pip package, instead of failing
  silently. Both `discord.py` and `python-telegram-bot` now ship in `wactorz[all]` (new `telegram`
  extra), so the Home Assistant add-on includes them out of the box. The add-on now also exposes
  `discord_bot_token`, `telegram_bot_token`, and `telegram_allowed_user_id` as configurable options
  (both variants), so users can enter their tokens from the add-on UI.
- **Device control from a social channel is limited to everyday domains.** The one-off actuator
  executes the Home Assistant `domain.service` the model resolved, so "control my devices" used to
  reach `shell_command` and `python_script` (arbitrary code on the HA host), `hassio`, and
  `homeassistant.stop`. Restricted callers now pass an allow-list - lights, switches, fans, covers,
  climate, media players, vacuums, humidifiers, water heaters, input booleans and scenes - enforced
  at the call site, not in the resolver prompt. Out-of-policy calls are dropped, logged, and named
  in the reply so a partly-blocked request never reads as if it all went through. The dashboard and
  CLI are unaffected and keep full access.
- **Sender allow-lists are required on every social channel.** `DISCORD_ALLOWED_USER_IDS`,
  `TELEGRAM_ALLOWED_USER_IDS` and `WHATSAPP_ALLOWED_NUMBERS` (comma-separated) decide who may talk
  to a bot at all. A channel with a token but no allow-list refuses to start rather than answering
  whoever finds it - the exception being Telegram, which runs in **setup mode**: it answers `/start`
  with the sender's user id and nothing else, so the id needed to fill the allow-list is still
  discoverable without exposing the LLM or the user's home. `TELEGRAM_ALLOWED_USER_ID` (singular)
  is still honored. WhatsApp, whose webhook is a public HTTP endpoint, now also runs in restricted
  mode like the other two.
- **Per-sender rate limit on social channels.** Each inbound message costs at least an intent
  classification plus a completion, so `SOCIAL_RATE_LIMIT_PER_MIN` (default 12, `0` disables) caps
  messages per sender per minute, and a sender's next message is refused while their previous turn
  is still generating. Both limits reply with a short explanation instead of going quiet.
- **Catalog recognises experimental/beta agents.** Catalog recipes can be tagged
  `stability: beta` with a warning; `reachy-mini` is the first one. Beta agents are **hidden by
  default** in `@catalog list` (shown behind a hint; reveal with `list experimental`), the catalog
  warns before spawning one, and the first message to a running beta agent shows a one-time
  instability warning.
- **`ha_connection` add-on option** (`auto` / `supervisor` / `custom`) — explicit Home Assistant connection mode for both add-on variants. `auto` keeps the previous token-presence inference, so existing installs are unaffected. Startup now also logs one deterministic line with the resolved mode, URL, and auth result (e.g. `HA connection OK — mode=supervisor ...` or `HA auth FAILED (401) ...`).
- **Extension seam (`wactorz/ext/`).** Optional features live in self-contained folders that expose a
  `setup(app)` hook; the monitor auto-discovers and wires them at startup, and each may contribute
  non-secret browser config to `/api/config`. Text-to-speech is now packaged as the first such
  extension (`wactorz/ext/tts/` + `frontend/src/ext/tts/`), with no change to its behavior.
- **Frontend extension registries.** Extensions can now add dashboard tabs
  (`CardDashboard.registerView`), custom icons (`registerIcon`), and `/api/config`-seeded settings
  (`registerConfigEntry` in the new `config/serverConfig.ts`) without touching core files. The HA
  URL seeding moved into the same mechanism; TTS availability is now read from the server config
  instead of always probing.

### Changed

- **`--interface discord` / `--interface telegram` / `--interface whatsapp` are now restricted
  too.** The guarantees above live in the interface classes, not in the companion wiring, so a
  social channel is capability-restricted whether it runs alongside the dashboard or as the primary
  interface. There is no longer a way to drive spawning, deletion or code execution from a chat bot;
  that surface is the dashboard, the CLI and the authenticated REST interface. **Action required:**
  a deployment that sets a bot token must now also set the matching allow-list, or that channel will
  not start.
- **Dashboard uses a single WebSocket transport.** Live agent/system/node data and Home Assistant
  activity now stream to the browser as server-push over `/ws`; the dashboard no longer opens its own
  MQTT connection to the broker, and the browser receives no broker credentials.
- **Home Assistant add-on split into two variants.** The store now offers **Wactorz** (slim, Alpine,
  ~200 MB) and **Wactorz Ultra** (Debian + ML/`ultralytics`, ~3 GB) as separate cards; both share the
  same options and entrypoint. CI builds and pushes both variants across `aarch64`/`amd64`.

### Removed

- **`main.run_pipeline()`.** It imported a `task_manager` module that does not exist, so every call raised `ImportError` — while the orchestrator's prompt actively advertised it as a capability for multi-agent tasks. Both the method and the prompt section are gone; delegation to named agents is unaffected.
- **`wactorz/experimental_agents/` package.** The ten scratch agents in it (`code`, `news`, `qa`,
  `tick`, `wif`, `wiz`, `ml`, `nautilus`, `udx`, `weather`) were test scaffolding, were never
  reachable from the catalog, and nothing outside the folder imported them. `reachy-mini` is now the
  only agent carrying experimental/beta status, and it lives in `catalogue_agents/` like every other
  recipe.

### Fixed

- **The `mcp` extra now excludes the incompatible 2.x line (`mcp>=1.0.0,<2`).** `mcp` 2.0.0 removed
  `mcp.server.fastmcp`, so a fresh `pip install wactorz[mcp]` picked up a release the MCP interface
  cannot import. The pin restores installability while the 2.x migration is worked out separately.
- **An unresponsive Ollama server hung the conversation indefinitely.** None of the three calls to it had a time limit, so a wedged or half-started server left the turn waiting with no error and no way out short of a restart. They are now bounded — generously, because a large prompt on a local machine legitimately takes minutes, and for streaming replies the limit applies to the gap between chunks rather than the whole reply, so a long answer is never cut short. HTTP errors from Ollama were also being read as an empty reply rather than raised, which turned a server-side failure into a silently blank answer.
- **A task that failed never told whoever asked for it.** Only one specific kind of failure sent a reply; everything else — including a missing or misconfigured LLM provider — was logged locally and dropped, leaving the caller waiting out its own timeout with no idea what happened. Every outcome now answers, so a failed task reports the reason instead of looking like a slow one.
- **A Gemini reply that stopped early looked like it had finished.** When the stream stalled, the partial answer was delivered with an ordinary completion marker, so nothing downstream — the chat log, the activity feed, or any retry logic — could distinguish half an answer from a whole one. The text that did arrive is still delivered, and the tokens are still billed, but the result now says the reply is incomplete, and the truncation is logged.
- **Home Assistant commands could wait forever.** A Home Assistant instance that stays connected but stops answering left every command — turning on a light, reading a device's state, listing the registry — waiting indefinitely, since only a dropped connection was detected. Commands now give up after a generous interval and are retried by the agents that hold a connection open. Waiting for the next event from a subscription is deliberately still unlimited: silence there is normal.
- **WhatsApp replies briefly froze the entire system.** Sending a reply used a blocking call, so every agent in the process stopped for the length of a network round-trip to Twilio, on every message received. Looking for a device on the local network did the same thing for several seconds per attempt. Both now run without holding everything else up.
- **`run.sh` refused to start after copying `.env.template` to `.env`, as the setup instructions say to do.** The launcher loaded the file by word-splitting it, which chokes on the inline comments and quoted values the template itself ships — and because the script aborts on error, the launch died there. It now sources the file, so comments, quoted values and empty settings are all read the way a shell reads them.
- **Clearing the logs could wedge all logging until restart.** If truncating a log file failed part-way, the lock protecting that file was never released. The failure was caught and reported as a warning, so the reset looked like it worked, while every subsequent log call blocked forever — and nothing appeared in the log to explain it, because logging was what had stopped.
- **The documented chat API didn't work when copied.** The `POST /api/chat` examples named an agent that doesn't exist, so following them produced a 404, and the Home Assistant `rest_command` example sent fields the endpoint never reads (`to`/`content` rather than `message`), so that integration had never worked at all. Both now match the endpoint.
- **Changelog housekeeping.** Two different releases were both labelled `0.4.2`; the later block also carried several hundred lines of engineering notes that were never release notes. Its actual entries have moved to `0.4.3`, where they shipped, and version headings now use one consistent date separator.
- **Building a wheel could bundle a dashboard that didn't match its source.** The packaging hook decided whether to rebuild the frontend from the *age* of the built output, so an edit made within ten minutes of the last build was treated as already built and the wheel shipped the previous bundle. The same rule rebuilt after any idle period even when nothing had changed, rewriting the committed `static/app` and leaving a dirty working tree. It now compares a content hash of the frontend inputs, so a rebuild happens when — and only when — something that affects the bundle actually changed. Release builds, which force a rebuild unconditionally, were never affected.
- **Clearing one agent's chat deleted your messages to every other agent.** The scoped reset dropped the named agent's replies *and* every message you had ever sent, across all threads — only the other agents' replies survived, leaving conversations that read as one-sided. It now removes just that thread: the agent's replies and the messages addressed to it.
- **Two agents replying at once merged into a single bubble** attributed to whichever started first, because stream text accumulated in one shared buffer. Buffers are now kept per agent, so concurrent replies stay separate and attributed correctly.
- **A message that failed to send stayed in the thread looking delivered.** The bubble is drawn before the send is attempted; when the send failed you got a warning but the bubble remained. It is now withdrawn. (The previous release fixed the same thing in the activity feed; the thread still lied.)
- **A chat history that failed to load stayed empty for the rest of the session.** A network failure was indistinguishable from an agent with genuinely no history, and either way the agent was marked as loaded — so reopening the thread never retried. Only a successful fetch marks it loaded now.
- **The bottom navigation and audio settings leaked listeners on every rebuild**, each one left holding a detached element. Rebuilds now retire the previous set. This is the same defect as the popover leak fixed in the previous release, in the two places that fix didn't reach.
- **Header popovers and the mobile "More" sheet ignored Escape** and left focus stranded. Both now close on Escape and return focus to the button that opened them.
- **The chat composer got stuck, or freed itself during someone else's turn.** The send/stop toggle reacted to any chat frame at all, so unrelated agent-to-agent traffic re-enabled Send and hid Stop while the user's own reply was still streaming. Conversely, the only ways out of the busy state were a stream-end or a reply frame, so if the backend went away mid-turn neither arrived: Send stayed disabled and Stop stayed visible but did nothing — its request went to the dead backend and the failure was discarded — leaving no working control until the backend came back or the page was reloaded. A turn now belongs to the agent it was sent to (keyed on the sender, since a genuine reply is addressed to the user just as a bystander's message may be), and it releases itself if the transport stops being live or the turn goes silent, without cutting off a slow model that is still sending. A stop that does not get through now says so.
- **A message that failed to send still appeared in the feed** as though it had been delivered, then vanished on the next refresh because nothing had persisted it. Only messages the transport accepted are shown now. Repeated backend failures are also reported once at warning level instead of only at debug, which production builds discard.
- **A rejected spend-limit change looked like it had worked.** Saving a limit or resetting spend ignored the response status and then re-rendered from the server, redisplaying the unchanged value as if it were the new one. Both now report a failure and leave the old value visible.
- **The image lightbox was a keyboard trap in the wrong direction.** It announced itself as a modal dialog but never moved focus into itself, so Tab walked into the page behind it and a keyboard user had no way to reach the only control that dismissed it. It now takes focus, keeps Tab within it, returns focus to whatever opened it, and has a visible close button. Opening a second preview no longer leaves the first still listening for keystrokes.
- **The header leaked a popover and a document listener on every rebuild.** The audio and reset popovers are attached to the page body rather than the header, so replacing the header (which happens whenever an extension registers a view) left the old ones behind, accumulating. Long-gone remote nodes are likewise no longer kept forever — nodes that merely went quiet are still shown as offline.
- **`gpt-4o-mini` was billed at `gpt-4o` rates** — model pricing falls back to a table keyed by name prefix, and the shorter `gpt-4o` key matched first, so the cheaper model was costed ~17x too high whenever the live price catalogue was unavailable (notably at startup, and offline). The same number drives reported spend, the budget check and the spend cap, so a limit could fire early. The lookup now prefers the longest matching prefix, and `pricing_info()` — which carried its own copy of the same lookup — shares it, so the reported rate always matches the rate charged. Dated variants such as `gpt-4o-2024-08-06` still inherit their family's price.
- **`POST /api/chat` was unusable** — the default agent name did not match the registered orchestrator, so a request without an explicit `agent_name` returned 404. Requests that did name a valid agent got further and then failed silently: the reply callback was a plain lambda where a coroutine was awaited, so the stream was abandoned after the tokens were billed and no reply was delivered.
- **Gemini completions froze every agent** — `GeminiProvider.complete` and `complete_with_tools` called the *synchronous* google-genai surface from inside `async def`, blocking the single shared event loop for the entire model round-trip. With a Gemini provider configured, one agent's LLM call stalled every other actor, delayed MQTT keepalive, and could trip the 35 s heartbeat watchdog into force-restarting healthy agents as "presumed crashed". Both paths now `await client.aio.…` instead. Streaming was already off-loop and is unchanged.
- **Silent HA misconfiguration in the add-on** — a custom `ha_url` with a blank `ha_token` (or a token set in supervisor mode) used to fail quietly: the Supervisor proxy only accepts the injected Supervisor token, so the custom URL was silently discarded. The add-on now logs a loud warning explaining what is ignored and why, in both `run.sh` variants.
- **Devices nav link dead in add-on supervisor mode** — `/api/config` exposes the backend's HA URL verbatim, which in supervisor mode is the container-internal `http://supervisor/core`; the browser cannot resolve it. The dashboard now rewrites container-internal HA URLs to the page's own origin (which under ingress *is* the Home Assistant UI).
- **Migration to a non-existent node made the agent disappear** — `migrate_agent` accepted any target name blindly: the source stopped the agent (deleting its state) and shipped it to a node topic nobody was listening on, so a typo'd or offline target destroyed the agent. The target node is now validated against live heartbeats before anything destructive happens; if it is unknown or offline the migration is refused with a message listing the nodes that are online, and the agent stays where it is.
- **Native catalog agents vanished after a restart** — `weather-agent`, `gmail-agent`, and `google-calendar-agent` (the `type: native` catalog agents) were spawned but never written to the spawn registry, so a process restart dropped them while code-recipe agents survived. They are now persisted on spawn (as a JSON-safe descriptor) and re-resolved to their class and restored on startup.
- **Remote agent vanish-detection** — a remote agent missing from a single node heartbeat is no longer pruned from the registry (which broke delete and node-reboot recovery); pruning now needs several consecutive misses, and never touches an agent that hasn't appeared yet or has migrated away.
- **Chat input** — up-arrow history recall now grows the textarea to fit a multi-line message instead of clipping it to one line.
- **Nodes panel** — remote-runner agents no longer also appear under the local node; each agent is listed only on the node it runs on.
- **Remote agent delete** — deleting an agent that runs on a remote node now stops it on the node instead of only clearing the server's records, so it no longer keeps running and reappearing.
- **Remote agents flicker / chat misroutes to main** — the dashboard dropped the `node` field when mapping WS state patches, so the 15s /api/actors reconcile (local-only) repeatedly evicted remote agents. They now keep their node marker and survive the reconcile.

## [0.5.1] - 2026-07-06

### Added

- **`openai_url` add-on option** — surfaces the existing OpenAI-compatible endpoint support in the
  Home Assistant add-on settings, so the `openai` provider can be pointed at a LiteLLM proxy or any
  compatible API (Groq, Together, vLLM, LM Studio) without editing env vars.
- **Named volume presets for reachy** - `whisper` (70), `normal` (85), `louder` (93)
  and `presenter` (100) speaking modes, mapped to the robot speaker's usable loudness band.
  Deterministic "whisper X" / "say X softly|loudly" set the level and speak aloud.
- **`wactorz-google-login` command** — one-time interactive OAuth login for the Calendar and
  Gmail agents (`wactorz-google-login [calendar|gmail|both]`). Mints/refreshes the token with
  the scopes Wactorz needs (no `gmail.metadata`) so the agents work without hand-running a
  snippet. `.env.template` now documents the `CALENDAR_MCP_*` / `GMAIL_MCP_*` keys.
- **Docs: "Catalogue agents" section** — a new documentation section with an overview and a
  per-agent page for every catalogue recipe (Google Calendar, Gmail, Weather, Smart Energy,
  Anomaly Detector, Device Manuals, Doc → PPTX, Time-Series Collector), plus a shared Google
  setup/login page. Replaces the old standalone Calendar MCP page.
- **Global error surfacing** — uncaught exceptions and unhandled promise rejections
  now log with context and raise a toast, instead of failing silently to the console.
- **Content-Security-Policy on the dashboard** — the monitor server sends an enforcing
  CSP with a per-request nonce for inline scripts and `frame-ancestors 'self'`, restricting
  script/connect/worker/style/img sources. Works behind Home Assistant ingress (the header is
  forwarded and framing is same-origin); rolled out via a report-only pass verified on both
  standalone and ingress before enforcing.
- **Per-agent token counts** — LLM agents' cumulative input/output tokens now show on
  their card next to cost (compact `12.5k↑ 900↓`); non-LLM agents show nothing, as
  before. The counts were already on the wire but previously parsed and dropped.
- **More activity-feed sources** — the dashboard feed now surfaces agent actuations
  (what an agent actually changed) and anomaly events, via an extensible topic
  registry so further feed-only topics are a one-line addition.
- **Pipeline-rule conflict advisory** — planner now semantically checks a new rule
  against active ones and flags duplicates and contradictions (e.g. "over 25° AC off"
  vs "AC on") as a non-blocking "⚠️ Heads up" note at approval.
- **Weather catalog agent** — `@catalog spawn weather-agent` adds an optional manual weather helper backed by Open-Meteo for current conditions, forecasts, historical weather, default locations, and weather-related natural-language questions.
- **Smart energy catalog agent** — `@catalog spawn smart-energy` adds an optional Home Assistant smart-plug helper for plug discovery, live wattage, kWh/cost tracking, and guarded user-requested auto-off rules.
- **Calendar & Gmail are optional catalogue agents** — `google-calendar-agent` and `gmail-agent` are spawned on demand from the catalogue and reached through normal agent delegation (so the main actor can combine them with other agents), not wired into the core message loop. Installs that don't add them are unaffected: everyday words like "meeting", "event", or "agenda" no longer get intercepted and routed to a Google agent that isn't there.
- **Tests** — `test_spawning.py` (23) covering spawn routing, idempotency/replace,
  both install models, the `trusted` flag and TopicContract wiring; `test_memory.py`
  (12) covering fact extraction/namespacing and system-prompt assembly.
- **Home Assistant entity history** — `home-assistant-agent` can now answer questions
  about past entity states (e.g. "what was the office temperature yesterday at 17:00?"),
  backed by a new `get_entity_history` helper against HA's `/api/history/period` REST
  endpoint. The current local datetime is injected into the LLM prompt so relative
  times resolve correctly, and returned timestamps are localised to the server's
  timezone. Also available as a structured `get_history` A2A operation for peer agents,
  which returns the history as CSV alongside the raw JSON.
- **Gmail agent (`gmail-agent`)** — new catalog-backed native agent that searches/reads
  mail, lists labels and drafts, and creates drafts. Draft-first by design (like Google's
  hosted Gmail MCP, it never sends). Hosted Gmail MCP primary with a Gmail REST v1 fallback
  on `PERMISSION_DENIED`, mirroring the calendar agent.
- **Gmail: read an email's full contents** — new `read` action opens one message (by id, or the
  top match of a topic query) and returns its readable body — text/plain, or HTML stripped to
  text — so "what does the trello one say?" / "content of the latest vodafone bill" return the
  actual message instead of a search snippet list.
- **Gmail read answers your question** — when an LLM is configured, `read` now returns a
  concise answer to the asked question (or a short summary), quoting exact amounts/dates,
  instead of dumping the raw email; bodies are also de-noised (tracking URLs → `[link]`,
  collapsed blank lines). Without an LLM it returns the cleaned body.
- **Direct OAuth login** (`GoogleMcpClient.authorize_direct`) — mints a REST token via a
  direct Google OAuth flow with caller-chosen scopes, bypassing the MCP server's scope set.
  Used to get a Gmail token **without** `gmail.metadata` (which blocks free-text `q` search),
  so `find invoices` / `from:…` work; also guarantees a refresh token.
- **Shared Google-MCP base** (`core/integrations/google_mcp.py`) — `GoogleMcpClient` +
  `GoogleMcpConfig` factor out the OAuth token storage, MCP call, and REST-fallback plumbing;
  Calendar and Gmail are now thin subclasses. MCP auth during tool calls is **non-interactive**
  (silent refresh only, with a timeout) so a server-side agent fails fast to REST instead of
  blocking on a browser OAuth window; interactive login is an explicit `login()`.
- **Calendar REST fallback** — `GoogleCalendarMcpClient` now falls back to the
  Google Calendar REST API (v3) with the same OAuth token when the hosted Calendar
  MCP (`calendarmcp.googleapis.com`) returns `PERMISSION_DENIED` (it is access-gated
  and denies tool execution even for fully-scoped tokens) or the `mcp` extra isn't
  installed. MCP stays the primary path and resumes automatically once the project
  is allowlisted. Events are rendered as readable lines instead of raw JSON.
  which returns the history as CSV alongside the raw JSON.

### Changed

- **Reachy agent renamed `reachy-body` → `reachy-mini`** — the catalogue agent, its
  recipe file, spawn command (`@catalog spawn reachy-mini`), planner references, and
  documentation all use the new name. MQTT topics (`custom/reachy/*`) are unchanged.
- **Reachy Home Assistant routed through the HA agent** - reachy-mini delegates all
  device control and automations to `home-assistant-agent` (natural-language
  `{cmd:ha, request}`) instead of calling HA's REST API directly; entity discovery for
  reactive binds is routed through the HA agent too.
- **Home Assistant "Devices" → direct link** — the dashboard's embedded device
  list/control panel was replaced with a "Devices" button that opens Home
  Assistant's own UI in a new tab (using the URL from `/api/config`). HA entity
  activity still appears in the activity feed via the MQTT state bridge.
- **`main_actor.py` decomposed** (6113 → ~4400 lines) with no behaviour change:
  prompts → `agents/prompts/main_actor_prompts.py`, constants + pure helpers →
  `agents/helpers/main_actor_helpers.py`, and two behaviour mixins →
  `agents/mixins/{spawning,memory}.py`. `planner_agent.py` lost ~200 lines of
  duplicated spawn code. New `agents/mixins/` and `agents/helpers/` subpackages
  keep `agents/` to actual agents only.
- **Unified planner JSON parsing** — both decomposition paths share
  `_extract_json_array` instead of fragile fence-stripping.
- **Continuous agents declarable** — `_ensure_agents` honours
  `spawn_config["continuous"]` before falling back to code substring-matching.
- **ha_actuator name collisions** now keyed on agent name (was `automation_id`);
  a colliding actuator may get a different suffixed name.
- **`type: "manual"` spawn configs** now route correctly through `MainActor`
  (previously fell through to a no-op).
- **`_is_pipeline_request`** is now a proper `@staticmethod`.

### Removed

- **Flutter companion app** — the `mobile/` Flutter project (iOS/Android companion
  app) and its `test-mobile` CI job were removed. The web dashboard and REST/WS
  API remain the supported clients.

### Fixed

- **Agent chat no longer appears twice** — in `direct_ws` mode the dashboard was rendering
  every `notify_user` frame (e.g. reachy's spoken replies) twice: once from the monitor's
  WebSocket relay and once from the browser's own `agents/#` MQTT subscription. The browser
  now honours the single-transport-per-mode invariant and ignores the redundant MQTT copy.
- **Reachy no longer echoes unparsed input** - when the planner can't turn a message
  into a robot action, reachy returns a helpful hint instead of repeating the user's words.
- **Frontend minor fixes** — synthesised chat/WS message ids now use collision-free
  WIDs instead of `<prefix>-<ms>` (two messages in the same millisecond could collide and
  be dedupe-dropped); the dashboard now asks not to be indexed (`robots: noindex, nofollow`
  — it is an ops control surface); chat-history params renamed `agentId` to `agentName` to
  match what they actually receive; a11y attributes added (lightbox `role="dialog"`/
  `aria-modal`, popover `aria-haspopup`/`aria-expanded`/`aria-controls`, view tabs
  `aria-current="page"`).
- **Dashboard could fail to load in private-mode / storage-disabled browsers** —
  `localStorage` access during startup threw (Safari private mode, storage disabled,
  quota exceeded), aborting bootstrap with a blank page. All access now routes through
  a `safeStorage` wrapper that degrades to `null`/no-ops, so the dashboard loads and
  persistence is best-effort.
- **Dashboard reliability nits** — the live-actor refresh now times out after 10s (a
  hung request could otherwise wedge every later refresh); chat/upload message ids use
  collision-free WIDs instead of `Date.now()`; loaded chat history is capped like the
  live feed; and the service worker no longer skips caching sibling paths like `/wsfoo`.
- **@mention could silently fail to switch target** — the mention list offered every
  agent, but only messageable agents are in the target picker, so mentioning a
  non-messageable one left the placeholder claiming a target that was never set.
  Suggestions now mirror the picker (messageable only), and accepting an untargetable
  name is a clean no-op.
- **Planners leaked until restart** — proposal/pipeline planners never stopped and
  stayed pinned by both the registry and the Supervisor. Added a lifetime watchdog
  (`max_lifetime_s`, 10 min) + idempotent `_terminate()` doing `release()` →
  `unregister()` → `stop()`.
- **Plan steps silently dropped** — bad/cyclic `depends_on` aborted the plan with no
  trace; references are now validated and failures surfaced per-step.
- **`plan_only` could spawn agents** — `approved_plan` was checked first despite the
  docs; precedence is now enforced in `on_start`.
- **Planner-spawned agents silently missing setup** — `PlannerAgent` carried its
  own drifted copy of the spawn logic, so dynamic agents it spawned skipped
  migrated-state injection, TopicContract auto-wiring, and the `trusted` flag
  (catalog agents were needlessly re-run through the safety validator). Spawn and
  install logic for `MainActor` and `PlannerAgent` is now a single shared
  `SpawnMixin`, so an agent behaves identically regardless of which one spawns it.
  ~550 lines of duplication removed.
- **Headless `cli` interface self-shutdown** — `wactorz --interface cli` with no TTY (piped, Docker without `-it`, systemd) booted fully then tore the whole system down ~1s later: `input()` raised `EOFError` immediately, finishing the interactive loop, and with `run_forever()` already a no-op there was nothing left keeping the process alive. The `cli` interface now detects a non-interactive stdin and stays up via `run_forever()` instead of starting the interactive loop.
- **Calendar agent "No time zone found with key UTC"** — every read (`today`,
  `week`, `list_events`) crashed on systems without the IANA tz database (e.g.
  Windows without `tzdata`), where even `ZoneInfo("UTC")` raises. Timezone
  resolution now falls back to the system-local offset and only sends Google a
  `timeZone` key when it's a valid IANA zone (a bare `UTC` is rejected too).
- **OAuth refresh token wiped on first refresh** — the MCP token storage replaced the whole
  token blob on every refresh, but Google omits `refresh_token` from refresh responses, so the
  first silent refresh dropped it and permanently broke re-auth (surfaced once an access token
  expired). Storage now preserves the initial refresh token. Affects Calendar and Gmail.
- **Calendar "show events" flooded with recurring instances** — the upcoming-events list had no
  time bound, so a yearly recurring event (e.g. a birthday) returned many past/future copies that
  looked identical. It's now bounded to now → +1 year, and cross-year dates include the year.
- **Gmail HTML entities not decoded** — message subjects and snippets showed raw entities
  (`didn&#39;t`, `&quot;`, `&amp;`); they're now unescaped to real characters.
- **Gmail draft follow-up dropped bare replies** — after "make an email to X" the agent asked
  "what should the email say?" but a plain reply (e.g. "Bloop") wasn't captured as the body. It
  now fills whichever field it just asked for (body if the recipient is known, or the recipient
  if the reply is an email address). "make an email/draft …" phrasings are also recognised.

---

## [0.5.0] - 2026-06-22

### Added

- **`WACTORZ_TZ` env var** — optional override for the timezone used in agents' date/time context. Precedence: a user's `pref_timezone` fact > `WACTORZ_TZ` > standard `TZ` env var > host local zone. Blank = unchanged (falls through to `TZ` / system local), and any unknown zone value falls through to the next candidate rather than erroring.
- **MQTT broker authentication** — optional `MQTT_USERNAME` / `MQTT_PASSWORD` (add-on options `mqtt_username` / `mqtt_password`) inject broker credentials into every in-process MQTT connection via a central `mqtt_client()` factory. Blank = anonymous, so the embedded/anonymous broker is unchanged; auth only engages when set. Fixes external brokers with `allow_anonymous false` — e.g. the official Home Assistant Mosquitto add-on — which previously rejected every connection. The dashboard's MQTT WebSocket proxy injects the same credentials into the browser's CONNECT server-side, so the live monitor keeps working under an authenticated broker without exposing credentials to the browser.

### Changed

- **TimeSeriesCollector** — moved from an auto-started supervised actor to an on-demand catalog agent (`@catalog spawn timeseries-collector`); no longer started at boot.

### Removed

- **Rust, Node, and Tauri backend surfaces** — removed the Rust workspace/backend, Node backend, Tauri desktop shell, native packaging scripts, desktop release workflow, and backend parity harness. Wactorz now ships the Python runtime, web dashboard, Docker/Compose paths, and Home Assistant add-on path.
- **Apache Jena Fuseki / SPARQL — removed entirely** across the whole product. Gone are: the Python `fuseki.py` / `fuseki_proxy.py` / `fuseki_agent.py` / `sparql_context.py` / `smart_cities_agent.py` and their wiring (HA→Fuseki bridge, `/api/fuseki` proxy, `/api/ha/sync`, planner SPARQL enrichment, `config.py` fuseki fields, `wactorz-fuseki` entry point); the Rust `FusekiAgent`, the `/api/fuseki` proxy + its tests, the `--fuseki-*` CLI args, and the Fuseki RDF writes in the HA→state bridge (now HA→MQTT only); the Node `FusekiAgent`; the UI **Graph** tab + its HUD link/CSS; the embedded Fuseki in the HA add-on; the `fuseki` Docker services (`compose.yaml` / `compose.dev.yaml`) + image (`config/fuseki-container/`), the ontology (`infra/fuseki/`), the nginx `/fuseki/` proxy, the Prometheus Fuseki probe, and all `FUSEKI_*` env/docs. Wactorz no longer ships or depends on a triplestore.
- **Stale `wactorz/main.py`** — removed the unused 5.6k-line embedded entry point (no longer importable, referenced nowhere). Internal cleanup; no runtime behaviour change.
- **Babylon.js 3D dashboard layer** — removed the unused 3D scene engine and the disabled social/theme-switcher (graph/galaxy themes, `SocialDashboard`, `ThemeSwitcher`). The dashboard is cards-only; this drops the `@babylonjs/*` dependencies and the 6 MB `babylon-core` bundle, cutting the frontend from 2204 → 27 modules and the cold build from ~19s → ~2s. `SceneManager` is retained as a plain agent-state/dashboard coordinator (public API unchanged).

### Fixed

- **Agents now anchored to the real current date/time** — every LLM-backed agent receives a live "current date & time" block at the top of its system prompt on each turn, so requests like "notify me tomorrow at 3pm" resolve against today's actual date instead of the model's training-cutoff guess (which defaulted to 2025 and silently produced wrong schedule dates). Injected in three previously-static spots: `LLMAgent`'s `complete`/`stream` calls (covers main and every base-class agent), `PlannerAgent`'s feasibility / pipeline-architect / task-planner calls (where a request is decomposed into a `schedule_spec`), and the synthesized remote LLM-agent bridge. The timezone resolves from the user's `pref_timezone` fact — the same source `ScheduledAgent` already fires against — for main and the planner, so what the model thinks "tomorrow" means now matches what actually gets scheduled.
- **HA add-on blank page on boot** — the monitor web UI now binds *before* the supervisor starts, so a slow, unreachable, or auth-rejecting MQTT broker no longer leaves the add-on serving a blank page; the dashboard is reachable immediately and the overview fills in as agents register. `run.sh` also probes an external (non-embedded) broker for up to 15s before launch so wactorz doesn't churn against an unreachable broker at boot.
- **Headline cost total** — the dashboard's total no longer drops below the visible cards. It now resolves each agent's cost from the same three sources the cards use (MQTT state → live actor → persisted `_final_cost`), and a durable, monotonic per-`actor_id` ledger (fed by each agent's heartbeat `cost_usd`, persisted under `_system`) keeps deletions and hard kills from ever lowering the total. A full metrics reset clears the ledger so the total can still be zeroed deliberately.
- **Headline cost total drops on agent deletion** — follow-up to the headline-total fix above. The total could still read *lower* than the "this period" spend shown beside it (an impossible state) because it derived from delete-fragile sources: per-agent `_final_cost` rows are purged on delete, and the heartbeat-fed per-`actor_id` lifetime ledger can miss/lose short-lived agents. A new durable `_global_cost_alltime` counter is accrued at call time via the same path as the per-period spend buckets — so it is never reduced by a single agent's deletion or per-agent metrics reset — and is used as a third floor for the headline total (`max(live + historical, lifetime ledger, all-time counter)`). Deleted agents' spend is now retained and `this period ≤ all-time` always holds. The counter is seeded once from existing durable totals on upgrade and zeroed by a full cost/metrics reset; cap enforcement is unchanged (it still reads the per-period counter).
- **HA add-on ingress URL escaping** — TTS, agent-avatar, and PWA-manifest requests now stay inside HA's `/api/hassio_ingress/<token>/` prefix. `TTSManager` fetched bare `/api/tts/voices` and `/api/tts`, and `AgentImageGen` returned root-absolute `/avatars/*.webp` — all of which resolve against HA core and 404 under ingress (server edge-tts silently fell back to browser voices; agent avatars failed to load). TTS now uses the same ingress-aware `_apiBase` as the rest of the UI, avatars use relative `./avatars/*` paths, and the `<link rel="manifest">` gained `crossorigin="use-credentials"` so the browser sends the ingress auth cookie (was a 401 on `site.webmanifest`).
- **Dashboard XSS hardening** — agent names, tasks, and bios (set by spawned/LLM agents over MQTT) were interpolated raw into `innerHTML` in the social-card and chat-list views. A new `escapeHtml()` helper now escapes them, so an agent named `<img onerror=…>` can no longer execute script in the dashboard.
- **Duplicate user message after history load** — a user's chat message could render twice: the optimistic echo used id `user-<ts>` while the persisted copy from `/api/chats` used `hist-<agent>-<rowid>`, so `_loadHistory`'s id-based de-dup never matched them. The persisted copy is now reconciled with its pending optimistic echo (same target + content + a tight timestamp window), adopting the persisted id instead of appending a second bubble. The window avoids collapsing a new message that merely repeats an older identical one, and when no optimistic copy exists the persisted message is still added — so a message that wasn't on screen is never hidden.

---

## [0.4.4] - 2026-06-08

### Added

- **OpenAI-compatible endpoint support** — set `OPENAI_URL` to redirect the `openai` provider to any compatible API (Groq, Together, vLLM, LM Studio, llama.cpp server, etc.) without a separate provider choice. `OpenAIProvider` now accepts an optional `base_url`; `OPENAI_URL` in `.env` feeds it automatically. When unset, behaviour is identical to before.
- **Agent → UI notifications** — `Actor.notify_user(text)` pushes a message to the chat panel (via `agents/{id}/chat`); the monitor bridges it to a live chat frame. Previously agent messages only hit the dashboard.
- **`agent.run_in_background(coro)`** — schedules a coroutine tracked on the actor, for long work that shouldn't block `handle_task`.
- **`<delegate>` blocks** — `main` can delegate via `<delegate>{"agent": "...", "task": "..."}</delegate>`, alongside `@mentions`.
- **HomeAssistantAgent — camera tools** — three new tools exposed to the LLM tool-call loop and to A2A structured dispatch:
  - `list_camera_entities` — returns all `camera.*` entities with their current state and friendly name.
  - `get_camera_snapshot` — fetches a JPEG from `/api/camera_proxy/{entity_id}`, returns it base64-encoded; the agent appends an inline `![…](data:image/jpeg;base64,…)` markdown tag to the final reply so the chat panel renders the image.
  - `get_camera_stream_url` — aggregates stream URLs from three sources: the always-available MJPEG proxy (`/api/camera_proxy_stream/{entity_id}`), the [Expose Camera Stream Source](https://github.com/felipecrs/hass-expose-camera-stream-source) custom integration if installed (`/api/camera_stream_source/{entity_id}`, returns plain-text URL, silently skipped on 404), and HLS/other formats via HA WebSocket `camera/capabilities` + `camera/stream` (relative URLs are resolved to absolute).
- **HomeAssistantAgent — A2A camera dispatch** — a peer agent can send a structured payload to `home-assistant-agent` without triggering any LLM call: `{"operation": "list_cameras"}`, `{"operation": "get_camera_snapshot", "camera_entity_id": "camera.x"}`, `{"operation": "get_camera_stream_url", "camera_entity_id": "camera.x"}`, or `{"operation": "get_camera_snapshot_url", "camera_entity_id": "camera.x"}` (returns only the URL, no HTTP fetch).
- **ha_helper — camera helpers** — five new functions: `get_camera_entities`, `get_camera_snapshot`, `get_camera_stream_url` (sync, MJPEG proxy URL only), `get_camera_stream_urls` (async, all sources), `get_camera_snapshot_url` (sync, returns `/api/camera_proxy/{entity_id}` URL without fetching).
- **PlannerAgent — camera URL resolution** — before generating a plan, the planner resolves real stream and snapshot URLs for camera entities mentioned in the task via A2A requests to `home-assistant-agent`. Resolved URLs are injected into the LLM prompt so generated agents never guess `/dev/video0` or invent proxy paths. MJPEG proxy URLs require a Bearer token; the planner injects an `OPENCV_FFMPEG_CAPTURE_OPTIONS` hint into PATTERN 3 so OpenCV passes the header automatically.
- **PlannerAgent — PATTERN 7** — new plan pattern for one-shot camera snapshots (e.g. "take a snapshot of the office camera"). Uses `httpx` to fetch the snapshot URL with an `Authorization: Bearer` header rather than opening a continuous `cv2.VideoCapture` stream.

### Changed

- **ManualAgent** — user-facing loads now ack immediately and run search/download/extract in the background, notifying when ready (no longer blocked by the 60 s `handle_task` timeout). Programmatic `action: load_manual` stays synchronous.
- **Orchestrator prompt** — added a "HOW TO DELEGATE" section and removed the contradictory "NEVER PROXY" guidance.

### Fixed

- **HA add-on persistence** — state (chat, agents, cost, spawn registry) now reliably survives add-on **updates**, not just restarts. The state directory resolves from `WACTORZ_STATE_DIR` (absolute `/data/state` in the add-on) instead of a CWD-relative `./state`, so it no longer lands in the container's ephemeral layer; `wactorz-reset` honours the same path.
- **HA add-on embedded Mosquitto** — retained messages (live overview/cost) now persist across restarts and updates: `persistence true` under `/data/mosquitto`, with the broker pinned to `user root` so it can actually write there.
- **Delegation never dispatched** — bare `@agent <task>` mentions in `main`'s output were streamed as prose, not dispatched. `_execute_llm_delegations` now matches them (line/sentence-anchored).
- **Recipe-agent replies dropped** — `DynamicAgent` RESULT replies didn't echo `_task_id`, so `delegate_task` hung until timeout. They now echo it, matching `LLMAgent`.
- **Monitor UI** — "Demo fallback" MQTT badge no longer appears when `MONITOR_PORT` differs from the default 8888. `config_handler` was advertising a hardcoded `:8888` WebSocket URL to the frontend; it now uses the actual bound port (`WS_PORT`).
- **Monitor UI** — MQTT WebSocket URL is derived from `window.location` on every load and never cached in `localStorage`. Existing browsers with a stale cached URL (e.g. `ws://…:8888/mqtt`) self-heal automatically on next page load — no manual `localStorage` clearing required.
- **Monitor UI** — Service worker now fetches `index.html` network-first so fresh content-hashed JS bundles always load after a redeploy (fixes stale-SW Demo fallback in normal vs incognito browsing).
- **Monitor UI** — HA / Fuseki config seeding now tracks a `__server` baseline so `.env` changes (e.g. `HA_URL`) propagate to the browser on next load instead of being permanently shadowed by the first-seen value.
- **Cost limit** — Period spend now accumulates even when no cap is configured. Previously `_accumulate_global_cost` skipped bookkeeping unless a limit was set, so enabling a cap mid-period gave false protection (spend already incurred this period was never recorded and the cap could be silently overshot), and the "Current spend (no limit set)" readout was permanently `$0`.
- **Cost limit** — Weekly budget period now keys on the ISO week (`%G-W%V`) instead of `%Y-W%W`, which produced a partial `W00` bucket at the start of January and week boundaries that didn't align with Mon–Sun.
- **Monitor UI** — "Reset spend" button now states explicitly that it clears only the current period's budget counter and leaves the lifetime "Cost" total unchanged (use `wactorz-reset --metrics` for that), removing confusion between the two separate accumulators.
- **Persistence** — SQLite schema no longer uses `unixepoch('subsec')` (requires SQLite ≥ 3.42, 2023) for column DEFAULTs. SQLite resolves a DEFAULT's functions when compiling *any* write to the table, so on older bundled SQLite (e.g. python.org Windows builds) every write to `kv_store`, `spawn_registry`, and other config tables failed with `unknown function: unixepoch` — silently breaking cost tracking and agent persistence. Replaced with a portable `julianday()`-based expression (core since SQLite 3.0), keeping sub-second precision. Deploy images and CI were unaffected; this fixes local/dev pip installs on any platform.

### Tests

- **Tests** — `mqtt.test.ts`: updated stale assertion for the 6 s disconnect-debounce introduced in a prior PR.
- **Tests** — `test_persistence_writes.py`: new coverage for the real `WactorzDB` write path (the suite previously only used an in-memory fake), including a guard against reintroducing version-gated SQLite functions in the schema.
- **Tests** — `test_ha_helper.py`: 17 new tests in `HomeAssistantHelperCameraTest` covering all four camera helper functions, including URL normalisation, relative-URL resolution, silent 404 skip, web_rtc stream-call exclusion, and exception fallbacks.
- **Tests** — `test_home_assistant_agent.py`: 23 new tests in `HomeAssistantAgentCameraTest` covering the LLM tool loop, A2A structured dispatch, heuristic routing, and snapshot image appending for all three camera tools (plus the `get_camera_snapshot_url` A2A operation added in the follow-up commit).

## [0.4.3] - 2026-06-01

### Added

- **LLM spend limit enforcement** - hard cap on LLM API spend per period (daily, weekly, or monthly). Set via `LLM_COST_LIMIT_USD` / `LLM_COST_LIMIT_PERIOD` env vars or at runtime from the dashboard Settings tab without restart. When the limit is reached, further LLM calls are blocked and a "limit reached" message is delivered as a chat reply. Spend accumulates into all three period keys simultaneously so switching periods always shows real data. New REST endpoints: `GET /api/cost`, `POST /api/cost/limit`, `POST /api/cost/reset`. Env-var values are the startup default; GUI override persists in SQLite and takes priority.

### Changed

- **HomeAssistantAgent** — `create_automation` intent is temporarily disabled; requests are routed to `_recommend_hardware` instead.
- **HomeAssistantAgent** — Edit automation flow refactored into three focused helpers (`_identify_automation`, `_get_automation_config`, `_generate_modified_automation_config`) with `AutomationEditError` for internal error propagation.
- **HomeAssistantAgent** — All LLM system prompts extracted to `wactorz/agents/prompts/home_assistant_prompts.py`.
- **ha_helper** — Type hints modernised (`Optional[str]` → `str | None`, `List[Dict]` → `list[dict]`); URL helpers reorganised; `get_automations` rewritten.

### Fixed

- **HomeAssistantAgent** — Non-dict LLM response no longer crashes the delete/edit path (guard ordering corrected).
- **HomeAssistantAgent** — Stale `devices["devices"]` key corrected to `devices["data"]` throughout hardware recommendation and entity extraction helpers.
- **`monitor_server` stdio wrapping under pytest** - `monitor_server` no longer re-wraps `sys.stdout` / `sys.stderr` at import time when they have already been replaced by a test capture harness. Prevents `ValueError: I/O operation on closed file` during pytest teardown on Python 3.13 + Windows.

### Tests

- Comprehensive test suite added for `ha_helper` (`tests/test_ha_helper.py`) and `HomeAssistantAgent` (`tests/test_home_assistant_agent.py`).

## [0.4.2] - 2026-05-14

### Added

- **Dynamic LLM pricing** - `LLMAgent` now fetches live model prices from the [LiteLLM model catalogue](https://github.com/BerriAI/litellm/blob/main/model_prices_and_context_window.json) on startup and caches them for 24 hours. Falls back to a hardcoded table if the fetch fails or the model is not found. `pricing_info(model)` helper added for debugging (reports source, rates, and cache age).
- **`HomeAssistantAgent` tool call loop** - Agent now runs a structured LLM tool-call loop for actions that require live HA data, replacing single-shot prompts and improving reliability for multi-step queries.
- **`HomeAssistantAgent` `other` action** - A new `other` action handles open-ended HA questions ("Do I have any thermometers?", "What is the state of my thermostat?") that do not map cleanly to `list_*` or `call_service`. The agent runs a short LLM tool-call loop (up to 3 rounds) using `get_simplified_ha_data` to answer the question without over-classifying inventory requests or listing every entity. A `ha_context_terms` heuristic ensures common HA-related questions are routed here instead of falling through to `unknown`.
- **`HomeAssistantAgent` `get_entities_state` action** - Accepts one or more explicit entity IDs, fetches their current states from HA, and re-publishes each state to `homeassistant/state_changes/{entity_id}` over MQTT. This lets callers query live state and simultaneously bootstrap any MQTT subscriber that is waiting for a change event.
- **`ha_helper.get_full_ha_data()`** - New async helper that returns raw registry dumps for floors, areas, devices, entities, and states in a single WebSocket session, without transforming or filtering any field.
- **`ha_helper.get_simplified_ha_data()`** - New async helper that returns a compact, null-stripped snapshot suitable for LLM prompts. Resolves entity display names from live states, excludes `hassio` platform entities, and drops icon/picture fields. Used by `HomeAssistantAgent` to replace the older `fetch_devices_entities_with_location` call, significantly reducing token usage in device-discovery prompts.
- **`PlannerAgent` HA entity state bootstrap** - After spawning a pipeline, the planner now calls `_bootstrap_ha_entity_states()` as a background task. It extracts entity IDs from the plan's generated code, `ha_actuator` actions, MQTT topics, and the enriched task string, then sends a `get_entities_state` request to `home-assistant-agent`. This re-publishes current HA state to `homeassistant/state_changes/{entity_id}` so freshly-spawned agents that subscribe to that topic fire immediately, instead of waiting for the next real HA state change to arrive.
- **Remote runner self-bootstrap** - `RemoteRunnerAgent` nodes now self-install `aiomqtt` / `paho-mqtt` on first start without requiring pre-installed dependencies. Heartbeat begins immediately; dependency installation runs in the background so the node appears on the overview before pip finishes.
- **Live remote node tracking** - the overview panel tracks remote runner nodes in real time; deleted-agent ghost entries no longer re-appear after removal.
- **OpenTelemetry Collector** - `otelcol` service added to Docker Compose with a Prometheus remote-write scrape target; healthcheck included and a commented debug exporter option for local tracing.
- **`watch-costs.ps1`** - PowerShell script for live LLM cost monitoring from the terminal.

### Changed

- **`HomeAssistantAgent` device-discovery token reduction** - Prompt schema for hardware-recommendation requests now uses the flattened `get_simplified_ha_data` structure (separate `floors`, `areas`, `devices`, `entities` lists) instead of the deeply nested `fetch_devices_entities_with_location` format. This cuts the context size and matches the real HA registry field names (`id`, `area_id`, `domain`, etc.).
- **`HomeAssistantAgent` `list_*` classification tightened** - The `list_automations`, `list_areas`, `list_devices`, and `list_entities` actions now only fire on explicit inventory requests ("list all automations"). Existence, count, lookup, and state questions ("do I have a thermostat?", "what is the state of X?") are correctly routed to the new `other` action.
- **`HomeAssistantAgent` MQTT state-change payload** - `get_entities_state` now publishes the canonical state-change payload (`event_type`, `entity_id`, `new_state`, `old_state`) to `homeassistant/state_changes/{entity_id}`, matching the format emitted by `HomeAssistantStateBridgeAgent` on real HA state changes.
- **Slash commands** - all slash commands now route through a single source of truth in `MainActor`, eliminating inconsistencies across entry points.

### Fixed

- **LLM cost persistence** - Five places where token usage was accumulated in memory but never written to SQLite, causing cost data to be lost on restart or crash: `LLMAgent._handle_task` silently discarded all usage from TASK-type messages; `LLMAgent._maybe_summarize` did not persist summarization tokens; `HomeAssistantAgent` never persisted lifetime spend (entirely lost on restart); `MainActor._classify_intent` dropped tokens for PIPELINE/ACTUATE/HA routes where no `chat()` follows; `MainActor._extract_durable_facts` left facts-extraction tokens unpersisted until the next turn.
- **Cost tracking in `PlannerAgent` and `MainActor`** - planner and main actor now persist spend after every LLM call.
- **Gemini API key mapping** - `LLM_API_KEY` now correctly mapped to `GEMINI_API_KEY` in the HA addon `run.sh`.
- **NIM documentation** - `LLM_API_KEY` is always required for NVIDIA NIM calls; docs corrected.
- **HA addon optional fields** - `discord_bot_token`, `telegram_bot_token`, `ha_token`, and `api_key` declared as `str?` in `config.yaml` schema so the addon validates when these fields are left blank.
- **Agent delete blink** - deleted agents are marked immediately on delete command, preventing ghost re-appearance in the UI.
- **NIM fallback pricing** - deprecated NVIDIA NIM model entries removed from the hardcoded fallback price table.
- **OTel Collector healthcheck** - `otelcol` healthcheck corrected; debug exporter added as commented option.
- **Remote runner async bootstrap** - heartbeat now starts before pip completes so the node appears in the overview immediately.
- **UI non-streaming agent communication** - messages from non-streaming agents now display correctly in the chat interface.
- **Catalog agent spawning** - timeout issue resolved; agents spawn reliably under load.
- **Fuseki Python 3.10 compatibility** - `fuseki.py` now runs on Python 3.10.

### Tests

- Added `tests/test_home_assistant_agent.py` - covers `other` tool-call loop, `get_entities_state` action, MQTT publish payloads, and bootstrap entity ID extraction.
- Added `tests/test_llm_provider_tools.py` - covers `complete_with_tools` for all LLM providers.

---

## [0.4.1] - 2026-05-06

### Added

- **Flutter companion app** -- iOS/Android mobile app with agents list, chat interface, and activity feed. Connects to the Wactorz REST + WebSocket API.
- **PWA / service worker** -- installable progressive web app with `sw.js`; `icon.png` added; bottom tab bar for mobile browsers.
- **Persistent chat log** -- conversation history persisted to SQLite on every message; optionally mirrored to InfluxDB 2.x. Chat panel restores full history on page load.
- **InfluxDB 2.x integration** -- optional `influx_url`, `influx_token`, `influx_org`, `influx_bucket` config added to the HA addon and `.env.template`; `wactorz[influx]` bundled in the `[all]` extras group.
- **Server-side TTS via `edge-tts`** -- text-to-speech synthesised server-side with browser speech-synthesis fallback. Voice selector populated from server or browser voices; audio delivered via `AudioContext`.
- **Procedural ambient soundscapes** -- rain / forest / beach / cafe audio modes; `🔊` button popover replaces inline header controls.
- **Scheduled agents** -- new `ScheduledAgent` for cron-style recurring tasks. Planner and `MainActor` prompts updated to support scheduling intents.
- **User approval before spawning** -- planner generates a dry-run plan and requests explicit user confirmation before spawning agents. `approved` flag added to the plan payload.
- **Activity feed: HA state changes** -- real-time Home Assistant device state changes now appear in the activity feed, routed through `HomeAssistantStateBridgeAgent`, with domain-based filtering and WebSocket + MQTT deduplication.
- **REST: `/api/actors/{id}/history`** -- actor message history endpoint.
- **REST: `/api/chats`** -- chat log endpoint (all persisted messages, paginated).
- **Rust: `/api/feed`, `/feed`, `/config`** -- feed and config alias endpoints added to the Rust server; `MonitorState` wired to REST for consistent snapshots.
- **Desktop SQLite persistence** -- Rust backend now persists actor and message state to SQLite with auto-resume on restart.
- **OpenTelemetry metrics** -- OTel metrics integration; Fuseki triplestore bloat fixed alongside.
- **Docker Hub + GHCR CI image workflow** -- automated multi-registry image publishing on tag push.
- **Frontend test suite** -- comprehensive test suite with 95%+ coverage.
- **SPARQL planner integration** -- planner agent can query the Fuseki triplestore for context via `sparql_context.py` helper.
- **Staging Docker Compose** -- `compose.staging.yaml` for VM staging deployments.
- **Activity feed hover popover** -- styled hover popover for feed messages replaces native `title` tooltip.
- **Overview: message count persistence** -- message and cost stats survive restarts; seeded from SQLite on startup; backend totals shown before the first MQTT heartbeat.
- **Help menu** -- `/migrate` and `/nodes` commands now listed in `/help` output.

### Changed

- **Erlang-style supervision overhaul** -- full rewrite of the `Supervisor` with per-actor restart policies, configurable backoff, and max-restart caps across ONE_FOR_ONE / ONE_FOR_ALL / REST_FOR_ONE strategies.
- **Sound / TTS / voice controls** -- moved from the HUD (unreachable on small screens) to the header bar.

### Fixed

- **LLM API key provider mapping** -- `LLM_API_KEY` now mapped to the correct provider-specific env var (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `NIM_API_KEY`) in the HA addon `run.sh` and CLI.
- **NIM fallback** -- CLI and `MainActor` now fall back to `LLM_API_KEY` when the provider-specific variable is unset.
- **Compose port mapping** -- `MONITOR_PORT` used consistently on both sides of the port mapping.
- **Cost persistence** -- LLM cost written durably to SQLite; deleted agents included in the lifetime total; partial streaming responses persisted on interruption; user message persisted before the LLM call to avoid data loss on crash.
- **Activity feed** -- real persisted timestamps used for `/api/feed`; `log_feed` flood on WebSocket connect fixed; feed truncation removed from `IOManager`; spawn/alert timestamp normalisation prevents "Invalid Date" in the UI.
- **Deleted agents re-appearing** after delete action due to stale registry state.
- **Camera agents restart** and double-notification issues resolved.
- **HA amnesia** -- agent no longer forgets Home Assistant context across restarts.
- **Catalog timeout and null safety** -- catalog agent spawning timeout fixed; null guards added throughout `CardDashboard`.
- **Persistence layer** -- SQLite data no longer overwritten by stale pickle on restart.
- **`actor.stop()` cancellation** -- shielded from `asyncio.CancelledError` so shutdown completes cleanly.
- **MQTT paho `__del__` `RuntimeError`** -- suppressed on event loop close.
- **TTS voice cache** -- warmed at startup to avoid an executor-shutdown race.
- **Frontend** -- undefined `agentName` / `message` guard in alert handler; feed label hover; various null-safety fixes.
- **Chat history timestamps** -- chat panel now uses real persisted timestamps from the `chat_log` SQLite table.

### Tests

- Added `tests/test_cost_persistence.py` -- cost persistence and chat history API coverage.

---

## [0.4.0] - 2026-04-25

### Added

- **Home Assistant addon** -- full HA Supervisor addon (`ha-addon/`) supporting HAOS and Supervised installs. Configurable LLM provider, MQTT, HA token, Fuseki, Discord/Telegram integrations. Optional embedded Mosquitto (`mosquitto_embedded`) and Fuseki (`fuseki_embedded`) services bundle broker and triplestore inside the addon container -- no external addons required. Data persisted to `/share/mosquitto` and `/share/fuseki`. Ingress-compatible with relative asset paths and `X-Ingress-Path` header support.
- **MCP server** -- `wactorz/mcp_server.py` exposes the actor system as an MCP (Model Context Protocol) server. Tools: `send_message`, `list_actors`, `get_actor_status`, `spawn_agent`, `stop_agent`. Resources: `wactorz://actors`, `wactorz://topics`. Configurable via `WACTORZ_MCP_*` env vars. Documented in `docs/interfaces.md`.
- **Unified persistence layer** -- `wactorz/core/persistence.py` introduces a 3-tier architecture replacing pickle-only storage: SQLite (`state/wactorz.db`) for durable structured data (spawn registry, pipeline rules, user facts, topic contracts, time-series), Redis for ephemeral fast-access data (falls back to in-memory), and Pickle for arbitrary Python objects (agent state dicts, ML models). `PersistenceAPI` provides backward-compatible `persist()`/`recall()` with automatic key-based routing. `migrate_from_pickle()` runs once on first startup to migrate existing state.
- **Time-series SQLite tables** -- `sensor_readings`, `detections`, `ha_state_changes`, and `actuations` tables with full-text and time-range query helpers (`query_sensor`, `query_detections`, `query_ha_states`, `query_actuations`). Automatic retention pruning via `prune_old_data(days=30)`.
- **Fuseki Channel ontology and MetricsBridge** -- `infra/fuseki/ontology/wactorz.ttl` extended with `af:Channel` class (`channelTopic`, `declaredSchema`, `observedSchema`, `triggersWhen`) and agent metrics properties. `FusekiClient.replace_agent_channels()` persists pub/sub topology to `urn:wactorz:channels`. `MetricsBridge` subscribes to `agents/+/metrics` MQTT and continuously updates agent metrics in the RDF graph via `upsert_agent_metrics()`.
- **Activity feed cap** -- UI activity feed is capped at 500 entries; an overflow banner appears when the limit is reached.
- **Cost metrics persistence and final publish** -- LLM cost and token metrics are persisted across restarts and published in the final heartbeat on actor stop.

### Changed

- **One-shot Home Assistant actuation timeouts** -- intent classification now allows up to 60 seconds, while the ephemeral `OneOffActuatorAgent` resolver and main actuation wait allow up to 120 seconds for slower local models such as Ollama.
- **Versioning** -- `wactorz/_version.py` remains the single source of truth; version handling unified across CLI, pyproject.toml, and the HA addon.

### Fixed

- **Ollama system prompts** -- `OllamaProvider` now sends `system_prompt` as the first `role=system` chat message for both blocking and streaming `/api/chat` calls, instead of relying on an undocumented top-level `system` payload field.
- **HA addon ingress** -- corrected `X-Ingress-Path` header name; relative paths used for favicon and manifest so the base tag resolves correctly behind the HA proxy; SPARQL proxy URLs now prepend the ingress path.
- **HA addon embedded Fuseki startup** -- `shiro.ini` is regenerated on every boot so credential changes apply immediately; correct dataset config and readiness wait added.
- **HA addon Docker layer cache** -- `BUILD_VERSION` arg now busts the Docker cache on version bumps; deprecated `build.yaml` removed; base image fixed to `ghcr.io/home-assistant/aarch64-base-python:3.12-alpine3.20`.
- **Catalog agent persistence** -- fixed catalog agent spawning and persistence after the persistence layer migration.
- **HA map agent `CancelledError`** -- handled `asyncio.CancelledError` in `HomeAssistantMapAgent` to prevent noisy tracebacks on shutdown.
- **Resource cleanup on stop** -- `Actor.on_stop()` now cancels background tasks and cleans up open resources more reliably.
- **Frontend URL resolution** -- unified backend URL resolution across Tauri desktop, HA addon, and plain browser: checks `window.__WACTORZ_API_PORT`, then `window.__WACTORZ_API_BASE`, then falls back to `window.location`.
- **CI: Linux system deps** -- added missing Linux system dependencies to the Rust test job.

### Tests

- Added focused `OllamaProvider` payload tests covering non-streaming and streaming system-prompt delivery.
- Added MCP server contract tests (`tests/test_mcp_server.py`); contract tests skip gracefully when optional MCP dependency is absent.

---

## [0.3.0] - 2026-04-18

### Added

- **Telegram interface** -- new `--interface telegram` mode using `python-telegram-bot`; users self-host their own bot via a BotFather token. Supports `TELEGRAM_ALLOWED_USER_ID` to restrict access to a single user. The `/start` command replies with the user's numeric Telegram ID for easy setup.
- **`TELEGRAM_BOT_TOKEN` / `TELEGRAM_ALLOWED_USER_ID`** env vars added to `config.py` and `.env.example`
- **One-shot Home Assistant actuation** -- `MainActor` now classifies immediate device-control requests as `ACTUATE` and routes them to a new ephemeral `OneOffActuatorAgent` that resolves natural language to HA service calls, executes them, reports the result, tracks LLM cost, then unregisters, stops, and deletes its own persistence directory.
- **Prometheus monitoring for the Python runtime** -- the REST interface now exposes `GET /metrics` with Prometheus-formatted HTTP, actor, process, and LLM usage metrics via a shared `PrometheusMonitor` collector in `wactorz/monitoring/prometheus.py`.
- **Prometheus Compose services** -- `prometheus` and `blackbox-exporter` services added to `compose.yaml` and `compose.dev.yaml` for Python-stack monitoring. Optional Mosquitto and Fuseki availability probes are controlled via `PROMETHEUS_MONITOR_MOSQUITTO` and `PROMETHEUS_MONITOR_FUSEKI`.
- **Prometheus configuration assets** -- added templated config generation in `infra/prometheus/` including `prometheus.yml`, `render-config.sh`, `blackbox.yml`, and starter alert rules in `alerts.yml`.
- **Prometheus docs and tests** -- added `docs/prometheus.md`, linked it in the docs navigation, documented `GET /api/metrics`, and added focused tests for collector output, config generation, and REST content type handling.

### Changed

- **Discord interface** -- bot now responds to `@mention` instead of the `!` prefix for a more natural UX. Long responses are automatically split into 2000-character chunks to avoid Discord's message length limit.
- **Documentation** -- added README and agent reference coverage for `ACTUATE` intent routing and the new `OneOffActuatorAgent`.

---

## [0.2.0] - 2026-03-13

### Added

- **IOAgent** -- MQTT gateway routing `io/chat` messages to the correct actor; replaces direct topic publishing
- **MQTT TCP bridge** in `monitor_server.py` -- `/mqtt` WebSocket endpoint now falls back to raw TCP (port 1883) when Mosquitto's WS listener (port 9001) is unavailable
- **Web UI auto-start** -- `wactorz` CLI spawns the monitor server as a quiet background asyncio task (`--no-monitor` to opt out, `--monitor-port` to override port 8888)
- **`/api/actors` REST endpoint** on Python monitor server -- returns live agent state from MQTT-derived in-memory store
- **`wactorz[all]` wheel** now bundles `static/app/` via hatchling `force-include`; custom build hook rebuilds frontend when stale
- **`wactorz/_version.py`** -- single source of version truth, imported by `__init__.py` and `pyproject.toml`
- **Rust WS bridge** -- `/mqtt` proxy route added alongside `/ws`; `WsBridge` now tracks MonitorState and broadcasts `full_snapshot`/`patch`/`delete_agent` to `/ws` clients
- **`scripts/build.py`** -- clean build script (hatchling + twine) with `--upload` flag for PyPI

### Fixed

- **`RangeError: invalid date`** -- Python heartbeat uses epoch seconds (`timestamp`); TypeScript normaliser now converts to ms automatically for both Python (snake_case) and Rust (camelCase) payloads
- **MQTT disconnect on listener error** -- `emit()` now wraps each listener call in try/catch; a throwing handler no longer crashes the MQTT connection
- **Chat infinite typing indicator** -- fixed key mismatch between `showTyping("main-actor")` and `hideTyping("io-agent")`; `IOManager` tracks `_lastTypingKey` and clears it on any reply
- **`llm_agent._handle_task`** -- `complete()` returns `(text, usage)` tuple; was incorrectly storing the whole tuple as message `content`, causing Anthropic 400 errors on the second conversation turn
- **CI test failures** -- `wactorz/` package was accidentally gitignored; restored source tracking and fixed test import paths for the new package layout
- **`/api/actors` 404** -- Python monitor server now serves actor list at this endpoint

### Changed

- `wactorz/__init__.py` -- optional agent imports (LLM, HA, ML) now wrapped in `try/except ImportError` so importing any submodule works without all optional deps installed
- Python payload normalisers centralised in `MQTTClient.ts` -- `normaliseHeartbeat`, `normaliseChat`, `normaliseStatus`
- Monitor server `_find_dir()` helper resolves `static/app` for both editable and installed-wheel layouts

---

## [0.1.0] - 2025-11-01

### Added

- Initial open-source release
- Python actor model core: `Actor`, `ActorSystem`, `Supervisor` with ONE_FOR_ONE / ONE_FOR_ALL / REST_FOR_ONE strategies
- Built-in agents: `MainActor`, `MonitorActor`, `CodeAgent`, `ManualAgent`, `IOAgent`, `InstallerAgent`, `AnomalyDetectorAgent`
- LLM providers: Anthropic Claude, OpenAI, Ollama, NVIDIA NIM
- MQTT pub/sub telemetry (heartbeat, metrics, status, alert, chat, spawn, logs, completed)
- Babylon.js 3D web dashboard (graph, galaxy, cards, social, fin themes)
- CLI interface (`wactorz --interface cli`)
- REST interface with API key auth
- Discord and WhatsApp interfaces
- Python monitor server (aiohttp) serving dashboard + WebSocket bridge
- Rust axum server with WebSocket bridge and REST API
- Home Assistant integration agents
- Docker Compose stacks (dev and production)
- `pyproject.toml` with optional dependency groups

[Unreleased]: https://github.com/waldiez/wactorz/compare/v0.8.3...HEAD
[0.8.3]: https://github.com/waldiez/wactorz/compare/v0.8.2...v0.8.3
[0.8.2]: https://github.com/waldiez/wactorz/compare/v0.8.1...v0.8.2
[0.8.1]: https://github.com/waldiez/wactorz/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/waldiez/wactorz/compare/v0.7.2...v0.8.0
[0.7.2]: https://github.com/waldiez/wactorz/compare/v0.7.1...v0.7.2
[0.7.1]: https://github.com/waldiez/wactorz/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/waldiez/wactorz/compare/v0.6.1...v0.7.0
[0.6.1]: https://github.com/waldiez/wactorz/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/waldiez/wactorz/compare/v0.5.3...v0.6.0
[0.5.3]: https://github.com/waldiez/wactorz/compare/v0.5.2...v0.5.3
[0.5.2]: https://github.com/waldiez/wactorz/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/waldiez/wactorz/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/waldiez/wactorz/compare/v0.4.4...v0.5.0
[0.4.4]: https://github.com/waldiez/wactorz/compare/v0.4.3...v0.4.4
[0.4.3]: https://github.com/waldiez/wactorz/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/waldiez/wactorz/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/waldiez/wactorz/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/waldiez/wactorz/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/waldiez/wactorz/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/waldiez/wactorz/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/waldiez/wactorz/releases/tag/v0.1.0
