# Changelog

## 0.8.3

- Generated agents that stop themselves finish shutting down and disappear from the dashboard. Agents that stop during a task still send their reply.
- The dashboard header wraps its connection status on narrow screens so Sign out and the other controls stay visible.

## 0.8.2

- Choose light, dark, or high-contrast dashboard themes and follow your device's appearance. Keyboard navigation and layouts on small screens are easier to use.
- Use Amazon Bedrock as the add-on's model provider with a Bedrock API key or AWS access keys.
- Review, compare, and roll back generated agent code from the Code view. Agents can close questions they no longer need answered.
- Redeploy edge nodes with `/deploy <node>` before sending chat attachments to agents on them.
- Extension MQTT topics are isolated per Wactorz namespace. Use `WACTORZ_NODE_EXTENSION_TOPICS` to grant node access by extension on a broker Wactorz configures.
- Fixed scheduled runs, drift alerts, and shadow trials. Safari can install the dashboard as a web app.

## 0.8.1

- Persistent Home Assistant actuators reconnect after an outage and resume MQTT-triggered automations. Failed or partial actions no longer count as completed.
- Changing an add-on's MQTT namespace starts a session for that namespace, and the add-on recognizes manifests from other installs on the same broker.
- Agents can ask for typed answers in the Inbox and resume named questions after a restart. Redeploy an edge node with `/deploy <node>` before using free-text questions there, with node signing enforced.
- Chat threads open with agent introductions, and Settings → Avatars enables characters that show each agent's state. The dashboard and add-on have a new Wactorz mark.
- OpenAI defaults to `gpt-5.4-mini` and Gemini to `gemini-3.5-flash-lite` when no model is set. Language-model cost tracking accounts for long prompts.
- A Telegram or Discord login failure leaves the dashboard and other agents running.

## 0.8.0

- Changed: **redeploy your edge nodes** after updating. Main and a node must run the same release series, so the add-on sends a node new agents or migrations only once it is deployed again with `/deploy <node>`. Each node needs Python 3.11 or later; the add-on itself already runs a newer Python and needs nothing.
- Changed: an installed package's agents, pipelines and extensions load only when the package is named in the `extensions` option (`*` loads everything installed, as before). A node reads its own list from `extensions` on its deploy target, at its next `/deploy`.
- Changed: a wrong API key sent in a header is throttled like one on the sign-in page, and the right key from that address is refused while the lockout lasts, so update scripts that hold an old key.
- Changed: the Reachy Mini catalogue agent, still opt-in, moves to SDK 1.12.0, with built-in help, clearer voice setup messages, and steadier audio and motors.
- Added: the model loop. Readings are recorded with the time they happened, a model is trained, judged against labels you give by answering its questions, tried in the shadow of the version served, and promoted by its policy. The Models tab shows it.
- Added: two agents may share a name on different hosts, addressed as `name@node` in chat, on the dashboard and in every command.
- Added: a Wiring tab that shows which agent publishes what and who reads it, and an Inbox for every question an agent is waiting on you for.
- Added: the `namespace` option, so two installs can share one broker.
- Fixed: an agent stopped on the add-on stays stopped across a restart, and an agent on a node can be stopped and started again.
- Fixed: the dashboard no longer waits forever on a server that stopped answering, and uploads, resets and the chat log no longer hold every agent while they use the disk.

## 0.7.2

- Changed: **redeploy your edge nodes.** Each node now signs what it publishes, and the add-on takes a node's replies, manifests and heartbeats only from the node they belong to. Until a node is deployed again with `/deploy <node>` it stays online but is sent no tasks, spawns or migrations, and the chat says it needs deploying.
- Added: `sandbox_node` option. With it on, the add-on runs a node of its own, as a second user, and code the model writes runs there rather than beside the add-on's secrets. It needs a broker account of its own: the embedded broker, or `node_accounts` with its login pasted into the Mosquitto add-on. Off by default, which changes nothing.
- Changed: a package not on the list is installed only once you press **Install** on the dashboard. An agent you already run that installs an uncommon package asks once, the next time it is spawned or moved. `/packages` shows and changes the list.
- Changed: the assistant checks on a node only by named operations that read, such as disk, memory and the node's log. To run a command of your own on a node, type `/nodes run <node> <command>`.
- Changed: the doc-to-pptx agent reads and writes only in your document folders and files attached in the chat.
- Added: agents can write to you first, on Telegram, Discord, WhatsApp or the dashboard, with options to pick, and can wait for your answer.
- Added: the dashboard's address names the open view, so a refresh or a bookmark returns to it, and the chat box completes slash commands as you type.
- Fixed: the embedded broker no longer locks the add-on out of its own broker once a deploy target is configured.
- Fixed: server speech works again, and the dashboard reads one reply aloud at a time.
- Fixed: `/agents restart`, `/agents stop`, `/agents delete` and `/agents <keyword>` typed in the dashboard's chat act as they do on the other channels.
- Fixed: a message in the activity feed can be selected and copied, and a node's routine reports are heartbeats rather than "node online" rows.
- Fixed: the sign-in page no longer follows a crafted link to another site after you sign in.

## 0.7.1

- Changed: **redeploy your edge nodes.** A node on 0.7.0 keeps working with this version, but most of this release's node changes ship in what the node runs, and a 0.7.0 node does not understand the models, arrays and bytes a migration now carries, so an agent holding any comes up there without them. Run `/deploy <node>` for each.
- Changed: **0.7.0 cannot read the agent state this version writes.** Each value an agent keeps is now stored on its own, so one that no longer loads after an update costs only that value rather than the agent's whole state. Going back to 0.7.0 afterwards starts each agent's own values afresh; restoring the backup Home Assistant offers to take before the update brings back both.
- Added: trends on the dashboard. Each agent card draws its messages per minute over the last hour, and its History button opens its messages, errors, waits, state size and spend over the last hour, day or week. Remote nodes are cards that say what the machine is, its devices and how close it is to running out, with their own history. The history is kept in the add-on's database for 7 days.
- Added: each row of the activity feed shows the chat turn it belongs to and the agent at work, and clicking either shows only its rows.
- Added: `/metrics` is served on port `8888` once you publish it, behind `api_key`, which a scraper sends as `Authorization: Bearer`.
- Changed: agent cards no longer show a CPU figure. Every agent runs in the add-on's one process, so it was the add-on's CPU, which the host bar still shows.
- Fixed: *Wipe everything* no longer shuts your nodes down until their next `/deploy`. Each node deletes its agents and stays connected.
- Fixed: agent cards no longer disappear and come back. A card stays until its agent is deleted, and its dot turns yellow, then red, when the agent goes quiet.
- Fixed: `/deploy` and `/migrate` typed in the dashboard answer in one message, with `/deploy`'s progress shown as it goes, and say when an install or move fails.
- Fixed: a slash command typed in an agent's thread is answered as a command instead of being sent to the agent as text.
- Fixed: migrations. What an agent writes as it stops goes with it; a rolled-back migration no longer loses the agent; an agent moved home no longer keeps running on its node too, and is started again there if it cannot start here; two copies of one agent no longer knock each other off the broker; and an agent a node cannot run, such as `flic`, is refused before anything stops.
- Fixed: a planner that reached its time limit no longer leaves its card behind, and an agent moved home from a node is listed under `local` again.
- Fixed: a chat agent built on `agent.llm.converse()` remembers its conversation across a restart and a migration.
- Fixed: the anomaly detector, time-series collector, smart-energy, manual and doc-to-pptx catalogue agents. Rate-of-change anomalies are detected, a failed database write no longer duplicates rows, a plug named "the hall lamp" no longer selects every plug, and the doc-to-pptx agent starts without Node.js.
- Changed: the add-on states that it contains Ultralytics, which is AGPL-3.0, in its documentation ("Licences") and its image label. Nothing installed changes.

## 0.7.0

- Changed: `/share/wactorz/mosquitto-logins.yaml` is written readable by its owner alone. It holds password hashes.
- Fixed: `/deploy` from the add-on failed with "The published wactorz cannot run as a node" when the add-on was built from a commit whose version is published without the node runtime. The node is now sent the copy of Wactorz the add-on is running.
- Fixed: a `/deploy` that failed part way had already rewritten the node's settings, so a node deployed from another server moved to the add-on's broker at its next restart. The settings are now written only once the install on the node has succeeded.
- Changed: **Wactorz no longer runs as root inside the addon, and Home Assistant's configuration folder is mapped read-only.** The start script still begins as root, for what needs it, then runs Wactorz as an ordinary user that cannot regain root. Agents run code a model wrote; as root that code could rewrite your Home Assistant configuration and read files private to root, such as Home Assistant's login storage. **Nothing in your options changes**: `/config/...` paths still work, and an SSH key for a deploy target can stay private to root, because Wactorz is handed a copy at start. Data left by the earlier root-run version is handed over on the first start. Packages agents install at runtime go into the addon's virtualenv as before, and are still lost on an update. **What stops working:** an agent that writes into `/config` or `/share` can no longer do so.
- Fixed: one deploy target whose name cannot be a broker account, one with a space in it for example, no longer turns off TLS and node accounts on the embedded broker for every node. That target is named in the log and left out; the rest are unaffected.
- Fixed: when Home Assistant cannot be reached at start, the log says so instead of `HA probe returned 000000`.
- Fixed: a deploy target left out of the node accounts because its name cannot be a broker account is now named in the add-on log at start. It was only mentioned when a deploy refused it.
- Fixed: with the embedded broker and no deploy targets, the log no longer warns that no node accounts were generated. There were none to generate.
- Changed: the start-up banner in the log points at the Wactorz panel instead of `localhost` addresses, and no longer prints a one-time sign-in link there.
- Changed: Debian packages the base image had waiting are now installed at every build, so each image carries the security fixes of the day it was built. Images are published only after the release's tests pass, and each is scanned for known vulnerabilities before it is tagged, so an update can no longer ship an image that failed either.
- Fixed: **other add-ons can no longer use Wactorz without a key.** Ports `8000` and `8888` are reachable from every add-on on Home Assistant's network, published or not, and with `api_key` blank anything there could spawn agents. The ingress shortcut was also accepted from that whole network rather than from the Supervisor alone. Now only the Supervisor's own address gets the shortcut, and with `api_key` blank the add-on generates a private key on first start and keeps it under `/data`. **The panel works exactly as before.** If you published port `8000` or `8888` and use it without a key, set `api_key` and send it as `X-API-Key` or `Authorization: Bearer`.
- Changed: the key and token options (`api_key`, `llm_api_key`, `mqtt_password`, `ha_token`, `discord_bot_token`, `telegram_bot_token`) are masked in the add-on's configuration screen. Their values are unchanged.
- Added: `node_signing` option. Every command the add-on sends an edge node is now signed with a key made for that node, which `/deploy` delivers with the node's broker credentials. With `enforce`, the default, a node refuses a command that is not signed for it -- the add-on signs everything it sends, so an unsigned command came from something else on the broker; with `warn` the node still acts on it and Wactorz tells you in chat. **Nothing changes for a node until you run `/deploy` for it again**, and the keys are derived from a secret kept under `/data/state`, which survives updates.
- Added: TLS for edge nodes, and the `mqtt_tls_ca` option. The add-on now creates its own certificate authority under `/data/state` and issues a broker certificate from it. `mosquitto_embedded` serves TLS on port `8883` — publish it for remote nodes — and for the official Mosquitto add-on Wactorz writes `wactorz-mqtt.crt` and `wactorz-mqtt.key` into `/ssl`, which the add-on now maps and where it writes nothing else: set that add-on's `certfile` and `keyfile` to them. `/deploy` switches a node to TLS only after checking from the node that the broker answers it, and `broker_tls` and `broker_tls_port` per deploy target override that. **A node uses TLS from its next `/deploy`**; Wactorz's own broker connection is unchanged.
- Changed: the embedded Mosquitto broker (`mosquitto_embedded`) saves its database every 5 minutes instead of every 30 seconds. It already saves whenever the add-on stops, restarts or updates, so this only changes what a crash or a power cut can lose, and it logs the "Saving in-memory database" line and rewrites the database on disk a tenth as often.
- Added: `node_accounts` option. A deployed node authenticates as itself instead of sharing this add-on's broker account, with a password derived for it rather than stored. With `mosquitto_embedded` it is on automatically, and that broker also loads an access list that names what a node may use -- its own topics, the shared agent traffic and the data topics agents publish under by convention -- and refuses it the rest. With the official Mosquitto add-on, turning it on writes `/share/wactorz/mosquitto-logins.yaml` for you to paste into that add-on's configuration -- accounts only, because its authentication plugin answers before any access list Wactorz could provide. **A node takes its account at its next `/deploy`**, so nothing changes until you redeploy; afterwards, change `mqtt_password` so the account they shared no longer opens anything.
- Added: `node_topics` and `broker_accounts` options, for the embedded broker's access list. `node_topics` opens more data topics to every node's agents, comma-separated, with `read:` in front of one a node may read and not write: `zigbee2mqtt/#, read:weather/#`. An agent on a node using a topic outside the list is refused silently, so add its prefix here if one goes quiet. `broker_accounts` names other accounts on the embedded broker that keep all of it. Both are empty by default, which changes nothing.

## 0.6.1

- Added: the image carries the build tools `reachy_mini` needs (Cairo and GObject headers), so it can be installed inside the add-on.
- Added: `retention_chat_days`, `retention_timeseries_days` and `retention_outbox_days` options. Old data is now deleted on a schedule, so a long-running install stops filling its disk: sensor and Home Assistant history after 365 days, broker messages still undelivered after 7 days, and attached files no message refers to any more. **Chat history is kept for ever unless you set `retention_chat_days`**, so updating deletes no conversation; set it to a number such as `365` to stop the history growing. `0` keeps any store for ever.
- Changed: **edge nodes should be redeployed.** A node deployed with `/deploy` now runs under systemd and comes back after a reboot, reports its Wactorz version in its heartbeat, and shares one broker connection per agent. All of this ships in the runner, which is copied to each machine, so an existing node keeps the old behaviour until `/deploy` runs again.
- Changed: deleting an agent asks for confirmation first, naming the agent.
- Changed: vision agents default to Ultralytics YOLO26 models.
- Fixed: when the dashboard can no longer reach Home Assistant through ingress, it says so and asks you to reopen Wactorz from the sidebar, instead of failing silently.
- Fixed: a dashboard left open while the add-on restarts reconnects on its own, instead of looking connected while nothing answers.
- Fixed: commands, chat messages and Home Assistant triggers sent while a connection is re-establishing are delivered when it comes back, instead of being lost.
- Fixed: a rate-limited or briefly unreachable model provider is retried, instead of failing the request outright.
- Fixed: an agent removed from a node no longer comes back when that node reboots, and a failed migration leaves the agent in exactly one place.
- Fixed: typing `@name` for an agent that does not exist answers in the conversation you are in, instead of leaving the chat waiting.
- Fixed: an agent whose code calls `sys.exit()` no longer stops the whole add-on; it is treated as that agent's error and repaired like any other, and an agent that has finished its work can end cleanly with `await agent.stop()`.
- Fixed: the application CPU meter no longer reads above 100%, and the audio device picker is readable in a light theme.

## 0.6.0.1

An add-on rebuild of 0.6.0 — the library is unchanged; these are dashboard fixes
that landed after the 0.6.0 image was built.

- Added: the header names which Wactorz is running. It is read from the server rather than baked into the bundle, so it names the version actually answering rather than the one the dashboard was built against.
- Fixed: the activity feed shows what the house *did*, not only what it measured. It listed the domains to keep, so a light turning on, a door opening or a switch firing could be missing while sensor readings filled the feed — and a domain Home Assistant added later was invisible with nothing to say so. It now names the noisy domains and shows everything else, so an unknown domain appears rather than disappears.
- Fixed: "hide heartbeats" no longer hides Home Assistant activity with it. The filter matched a CSS class that health rows also carried, so turning it on removed rows that were never heartbeats; it now matches what a row actually is.

## 0.6.0

- Added: `api_key` add-on option. It changes nothing for panel users — ingress means Home Assistant has already signed you in — but it is now required if you publish port `8000` or `8888` under Network settings, because Wactorz refuses an unauthenticated wide bind.
- Added: the application log is readable from the dashboard. Startup lines, errors and tracebacks appear in the activity feed alongside agent events, with source, level and search filters; known credential shapes are scrubbed before anything is stored.
- Added: files attached to a chat message now actually reach the model. Images go to every supported provider, PDFs are read inline by Anthropic and Gemini, text files are inlined, and a file that cannot be carried is named rather than dropped. Attachments cap at 25 MB.
- Added: the chat shows that an agent is working, so a slow reply is no longer indistinguishable from one that went nowhere.
- Added: `broker_user` / `broker_password` per entry in `deploy_targets`. `/deploy` now delivers broker credentials to the node over SSH, so a broker requiring authentication works — and `mosquitto_embedded` can serve remote nodes if you publish port `1883`. A node falls back to this add-on's broker account when given none of its own.
- Added: the dashboard reopens on the agent you were last talking to, instead of always starting at `main`.
- Changed: **pausing and resuming an agent are gone — an agent is either running or stopped.** Stopping already did what pausing was reached for, and starting brings it back.
- Changed: **the system agents can now be stopped.** `monitor`, `catalog` and `installer` previously refused every control; they can be stopped and started, and still cannot be deleted. `main` still refuses stop, since stopping it leaves chat unanswered.
- Changed: **edge nodes must be redeployed.** The broker-credential delivery and a package-name fix both ship in the runner, which is a file copied to each machine, so an old node keeps the old behaviour until `/deploy` runs again.
- Changed: the dashboard is sent only the broker topics it actually uses. If you wrote a custom agent whose own topics you were reading from the browser, they are no longer relayed.
- Removed: the OpenTelemetry options (`otel_endpoint`, `otel_service_name`) and the InfluxDB options (`influx_url`, `influx_token`, `influx_org`, `influx_bucket`). Both integrations are gone from Wactorz. Delete these from your add-on configuration if you had set them; point your own collector at `/metrics` instead of OTLP.
- Fixed: chat history reaches the persistent feed again. Every turn handled by an LLM agent was failing to store and the error was swallowed, so a restart came back to an empty conversation even though the agent still remembered it.
- Fixed: a reset now clears what it says it clears. A deleted conversation, fact or setting could be read back from an older state file and reappear — that fallback no longer outlives the reset.
- Fixed: leaving the TTS voice blank now gives you the default voice instead of failing every attempt to speak with `Invalid voice ''`.
- Fixed: an agent that cannot hold a conversation says so, instead of replying with a dump of its own internal state. Asking the Home Assistant actuator a question now gets a sentence.
- Fixed: a dashboard whose connection died is noticed and closed, rather than lingering and receiving broadcasts nobody reads.
- Fixed: a broker that is away no longer grows the outbound queue without limit. Telemetry gives way first; anything queued for guaranteed delivery is written to disk and never discarded.
- Fixed: a state file that cannot be read is moved aside as `<name>.corrupt.<timestamp>` instead of being overwritten by the next save.
- Fixed: a failed framework migration is retried on the next start instead of being recorded as done.
- Fixed: an unrecognised URL can no longer add a permanent new series to `/metrics` on every distinct path.
- Fixed: a port already in use is reported as one line naming the port, not an aiohttp traceback.
- Fixed: agents on a runner node accept lifecycle commands over the REST API instead of answering `404`.

## 0.5.3

- Added: `deploy_targets` add-on option — list the remote machines `/deploy <name>` may bootstrap as edge nodes over SSH. Credentials live in the add-on configuration, never in chat; private keys go under `/config` or `/share`. See "Remote edge nodes" in the documentation for the broker requirement — `mosquitto_embedded` cannot serve remote nodes.
- Changed: **the API and dashboard ports are no longer published to your network by default.** The dashboard is reached through the Wactorz panel (ingress), which is behind Home Assistant's own login. If you were reaching `8000` or `8888` directly from another machine, assign a host port for them again in the add-on's Network settings.
- Changed: **the embedded Mosquitto broker now requires authentication.** Credentials are generated once and kept under `/data`, so they survive restarts and updates; Wactorz is pointed at them automatically. Its WebSocket listener on `8083` is gone — the dashboard has used the add-on's own `/mqtt` proxy for some time.
- Changed: the add-on now requests the `default` Supervisor role instead of `admin`. It only reads its own options; `admin` additionally exposed every other add-on's configuration and secrets.
- Removed: the `mqtt_ws_port` option, which no longer had any effect. Delete it from your add-on configuration if you had set it.
- Fixed: dashboard cost and message totals now stay live during a conversation instead of only refreshing on reload.
- Fixed: Home Assistant entities that belong to no device are now visible to the planner and actuator, so agents can act on them.
- Fixed: Claude models that reject a `temperature` parameter no longer fail every request.
- Fixed: quoted values in LLM environment settings (e.g. `"sk-..."`) are now stripped rather than sent as-is, and an unknown override site is reported instead of silently ignored.
- Fixed: the planner no longer waits past its own lifetime cap, and the supervisor no longer restarts retired agents when a sibling crashes.
- Fixed: the REST API now requires its key on every route except `/health`, rejects request bodies that are not JSON objects, and reports real values from `/actors/{id}/metrics`.

## 0.5.2

- Added: `ha_connection` add-on option (`auto` / `supervisor` / `custom`) — explicit Home Assistant connection mode. `auto` keeps the previous token-presence inference, so existing installs are unaffected.
- Added: startup auth probe — the add-on log now shows one deterministic line with the HA connection mode, URL, and auth result (e.g. `HA connection OK — mode=supervisor ...` or `HA auth FAILED (401) ...`).
- Fixed: silent HA misconfiguration — a custom `ha_url` with a blank `ha_token` (or a token set in supervisor mode) now logs a loud warning explaining what is ignored and why, instead of failing quietly.
- Fixed: shellcheck hygiene in `run.sh` (declare-then-export, shebang directive).

## 0.5.1

- Added: `openai_url` add-on option — surfaces the existing OpenAI-compatible endpoint support in the settings UI, so the `openai` provider can be pointed at a LiteLLM proxy or any compatible API (Groq, Together, vLLM, LM Studio) without editing env vars.

## 0.5.0

- Added: optional MQTT broker authentication via `mqtt_username` / `mqtt_password`, wired into runtime MQTT clients and the dashboard MQTT WebSocket proxy without exposing credentials to the browser.
- Fixed: dashboard now binds before the supervisor starts, so slow, unreachable, or auth-rejecting MQTT brokers no longer leave the add-on serving a blank page during boot.
- Fixed: external broker startup now gets a short readiness probe before Wactorz launches, reducing churn when the configured broker is still unavailable.
- Fixed: TTS, agent avatar, and PWA manifest requests now stay inside the Home Assistant ingress prefix, restoring these assets under ingress.
- Fixed: cost totals now survive agent deletion and hard kills more reliably, with deleted-agent spend retained in the all-time total.
- Fixed: agent date/time context now uses the real current time with timezone override support through `WACTORZ_TZ`.
- Removed: remaining Fuseki/SPARQL surfaces and the dashboard Graph tab are gone from the add-on path.

## 0.4.4.2

- Removed: Apache Jena Fuseki / SPARQL entirely. Gone are the bundled JRE 17 + Fuseki tarball (~170 MB), the `fuseki_embedded` option, all `fuseki_url` / `fuseki_dataset` / `fuseki_user` / `fuseki_password` options, and addon port `3030`. The UI "Graph" tab has also been removed. Wactorz runs without a triplestore.

## 0.4.4

- Added: OpenAI-compatible endpoint support — set `OPENAI_URL` to redirect the `openai` provider to any compatible API (Groq, Together, vLLM, LM Studio, etc.).
- Added: `Actor.notify_user(text)` pushes messages directly to the chat panel.
- Added: `agent.run_in_background(coro)` for long work that shouldn't block `handle_task`.
- Added: `<delegate>` blocks — main agent can delegate tasks via structured blocks alongside `@mentions`.
- Changed: ManualAgent loads now run in the background and notify when ready (no longer blocked by the 60 s timeout).
- Fixed: Chat panel renders agent replies as a Markdown subset (bold, italic, inline code, links, lists).
- Fixed: Delegation via bare `@agent <task>` mentions now correctly dispatches instead of being streamed as prose.
- Fixed: DynamicAgent RESULT replies now echo `_task_id` so `delegate_task` no longer hangs until timeout.
- Fixed: Monitor UI — "Demo fallback" MQTT badge no longer appears when `MONITOR_PORT` differs from the default.
- Fixed: Monitor UI — MQTT WebSocket URL derived from `window.location` on every load, never stale-cached in `localStorage`.
- Fixed: Monitor UI — Service worker fetches `index.html` network-first so fresh JS bundles always load after a redeploy.
- Fixed: Monitor UI — HA / Fuseki config seeding tracks a baseline so `.env` changes (e.g. `HA_URL`) propagate on next load.
- Fixed: Cost tracking — period spend now accumulates even when no cap is configured; weekly period uses ISO week boundaries.
- Fixed: SQLite schema no longer uses `unixepoch('subsec')`, fixing write failures on older SQLite builds (e.g. python.org Windows).

## 0.4.3.2

- Fixed: add-on state now genuinely persists across updates — state directory pinned to an absolute `/data/state` (`WACTORZ_STATE_DIR`) instead of relying on the working directory, which let state fall into the container's ephemeral layer.
- Fixed: embedded Mosquitto retained messages (live overview/cost) now survive restarts and updates — `persistence true` under `/data/mosquitto`, broker pinned to `user root` so it can write the persistence DB.
- Added: developer guide for testing the add-on locally on real HA OS (`LOCAL_TESTING.md`).

## 0.4.3.1

- Fixed: addon state (agents, cost tracking, spawn registry) now persists to `/data` and survives addon updates and restarts.

## 0.4.3

- Fixed: HomeAssistantAgent no longer crashes on non-dict LLM responses in delete/edit flows.
- Fixed: hardware recommendation and entity extraction now read the correct `devices["data"]` key.
- Changed: `create_automation` intent temporarily disabled; requests route to hardware recommendations instead.

## 0.4.2

- Fixed: remote agents are now fully visible to the planner and wired correctly (manifest-driven contract registration).
- Fixed: remote agents now have full API parity with local agents (`subscribe`, `mqtt_get`, `declare_contract`, etc.).
- Fixed: heartbeat no longer overwrites freshly-arrived remote manifests with stale spawn-config contracts.

## 0.4.1

- Added: optional InfluxDB 2.x integration — set `influx_url` in addon config to enable time-series metrics export.
- Added: OpenTelemetry metrics support via `otel_endpoint` config option.
- Fixed: Gemini API key now correctly mapped to `GEMINI_API_KEY` in the container environment.
- Fixed: optional schema fields (`api_key`, `ha_token`, etc.) marked as `str?` so they can be left blank.

## 0.4.0

- Added: global LLM cost limit with configurable period (daily / weekly / monthly) and automatic reset.
- Added: embedded Mosquitto and Fuseki options — run without external addons.
- Added: Discord and Telegram bot token config options.
