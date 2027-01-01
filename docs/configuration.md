# Configuration

Wactorz is configured by environment variables. Most installs keep them in a `.env`
file: copy `.env.template` from the repository to `.env`, fill in its "Start here"
section, and start. Everything else in the template is optional and shown at its
default. This page describes every setting the template names and the other general
ones, grouped as the template groups them. A feature with many settings of its own keeps
its full reference beside it: [Reachy Mini](https://github.com/waldiez/wactorz/blob/main/docs/reachy/configuration.md),
and [which model each job uses](architecture.md#per-call-site-overrides) (`LLM_OVERRIDES`).

- **Where `.env` is read from.** The server looks for `.env` beside the installed
  package first, then searches upward from there; a variable already set in the
  environment always wins over the file. The compose stacks hand the same `.env` to
  their containers.
- **When a change applies.** Settings are read when a process starts: restart the
  server (or `docker compose up -d`) after editing `.env`.
- **Notes go above a setting.** A comment after an empty value on the same line is
  read as the value, so `BROKER_USER=   # default: ...` would set a login of
  `# default: ...`.
- **A node** (a machine `/deploy` set up) reads its own `~/wactorz/.env`, which
  `/deploy` writes; a setting marked "on each node" is read there.

---

- [Start here](#start-here)
- [Set by the template](#set-by-the-template)
- [Model provider](#model-provider)
- [Broker](#broker)
- [Server](#server)
- [Agents and extensions](#agents-and-extensions)
- [Limits and retention](#limits-and-retention)
- [Remote nodes](#remote-nodes)
- [Docker compose](#docker-compose)
- [Prometheus and alerts](#prometheus-and-alerts)
- [Home Assistant](#home-assistant)
- [Speech](#speech)
- [Catalogue agents](#catalogue-agents)
- [Chat platforms](#chat-platforms)

---

## Start here

| Variable | Default | Notes |
|---|---|---|
| `MQTT_PASSWORD` | _(none)_ | The broker's password. **Required by the compose stack**, which refuses to start without it rather than run a broker anyone can use: agent commands, chat and the code spawned agents run all cross the broker. The compose broker's password file is written from this at every start, so there is no `mosquitto_passwd` step. Leave it blank only for a broker of your own that takes anonymous connections |
| `LLM_PROVIDER` | `anthropic` | `anthropic`, `openai`, `gemini`, `nim`, `bedrock`, `ollama`, `fake` (canned replies, calls nothing) or `none` |
| `LLM_MODEL` | `claude-sonnet-4-6` (the template suggests `claude-sonnet-5-5`) | The model id, as the provider names it. For `bedrock`, a Bedrock model id |
| `LLM_API_KEY` | _(none)_ | The provider's key, for every provider that takes one. Not needed for `ollama`, nor for `bedrock`, which uses AWS's credentials |
| `API_KEY` | _(none)_ | The key for the dashboard and the REST API. Clients send it as `X-API-Key` or `Authorization: Bearer`; a browser signs in with it once. The compose stacks always run with one: left blank, a key is generated on the first start and kept in a volume (`docker compose exec wactorz-python cat /run/wactorz/api_key`, or the sign-in link in `docker compose logs wactorz-python`). Optional for a server on this host bound to `127.0.0.1`; see [Security](security.md) |
| `HA_URL` | _(none)_ | Home Assistant's address, such as `http://homeassistant.local:8123`. `HOME_ASSISTANT_URL` is read too |
| `HA_TOKEN` | _(none)_ | A long-lived access token (Home Assistant → Profile → Security). `HOME_ASSISTANT_TOKEN` is read too. With both set, the Home Assistant agents start; see `WACTORZ_HA_AGENTS` |

## Set by the template

The template sets these because each differs from what Wactorz does with it unset.

| Variable | Template | Unset | Notes |
|---|---|---|---|
| `INTERFACE` | `rest` | `cli` | The chat interface: `rest`, `cli`, `discord`, `telegram` or `whatsapp` |
| `MQTT_USERNAME` | `wactorz` | _(none)_ | The broker account. The compose broker creates it from this and `MQTT_PASSWORD` |
| `MQTT_BROKER_DIR` | `infra/mosquitto/generated` | _(none)_ | Where a server on this host writes the files the compose broker reads: its TLS certificate, the CA, and the node accounts with their access list. It writes nothing into a folder another install's files are in. Relative to where the server starts; the compose stack mounts the folder `MQTT_BROKER_MOUNT` names. See [one folder, one install](remote-nodes.md#one-folder-one-install) |
| `LLM_TEMPERATURE` | `0` | the provider's default | How varied replies are. Models that refuse a temperature (Claude from Opus 4.7, reasoning models) are sent none, once found |
| `TZ` | `UTC` | this machine's zone | The zone of log times and schedules. The compose stacks default to `UTC` too |
| `REACHY_STT_LANGUAGE` | `multi` | detected | Reachy Mini's speech recognition: `multi` takes several languages in one conversation |

## Model provider

| Variable | Default | Notes |
|---|---|---|
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `NIM_API_KEY`, `NVIDIA_API_KEY` | _(none)_ | A key for one provider, in place of `LLM_API_KEY` |
| `GEMINI_API_KEY` | _(none)_ | The same for Gemini; `GOOGLE_API_KEY` is read too |
| `OPENAI_URL` | _(none)_ | Sends the `openai` provider to an OpenAI-compatible server (vLLM, llama.cpp, Groq, Together, …); the [reference](https://github.com/waldiez/wactorz/blob/main/docs/reference.md)'s *OpenAI-compatible servers* says what is sent and what vLLM needs |
| `OLLAMA_URL` | `http://localhost:11434` | The Ollama server, for `LLM_PROVIDER=ollama` |
| `BEDROCK_REGION` | `AWS_REGION`, then `AWS_DEFAULT_REGION` or the profile's | The region for Amazon Bedrock. Credentials are AWS's standard chain: `AWS_PROFILE`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`, a role, or `AWS_BEARER_TOKEN_BEDROCK`. Model ids and their inference profiles are on AWS's [model cards](https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards.html); `aws bedrock list-inference-profiles --region <region>` lists what an account can call |
| `LLM_MAX_RETRIES` | `2` | How often a call that failed for a passing reason (429, 5xx, a timeout, a dropped connection) is tried again, with exponential backoff or the provider's own `Retry-After`. `0` makes the first failure the answer |
| `LLM_TIMEOUT_S` | `300` | Seconds one attempt may take before it is abandoned and retried; for a streamed reply, the wait for the first chunk. `0` leaves it to the provider's SDK |
| `LLM_COST_LIMIT_USD` | `0` (none) | A spend cap per period. A value set in the dashboard's Settings wins over this one |
| `LLM_COST_LIMIT_PERIOD` | `monthly` | `daily`, `weekly` or `monthly`; the cap resets at the start of each |
| `LLM_OVERRIDES` | _(none)_ | A different provider or model for particular jobs (the planner, summaries, …); see [per-call-site overrides](architecture.md#per-call-site-overrides) |
| `ANTHROPIC_AUTH_TOKEN` | _(none)_ | For Anthropic, a bearer token in place of an API key, such as a gateway's. Used when neither `ANTHROPIC_API_KEY` nor `LLM_API_KEY` is set |

## Broker

| Variable | Default | Notes |
|---|---|---|
| `MQTT_HOST` | `localhost` | The broker. Inside the compose stack it is `mosquitto`, which the stack sets |
| `MQTT_PORT` | `1883` | Its plain MQTT port |
| `MQTT_TLS` | `0` | `1` connects to the broker's TLS port, `MQTT_TLS_PORT`, instead. With the CA Wactorz generates, the server creates it and the broker's certificate at its first start and writes the broker's copy to `MQTT_BROKER_DIR`; restart the compose broker after that first start (`docker compose restart mosquitto`). See [Encrypted connections](remote-nodes.md#encrypted-connections-tls) |
| `MQTT_TLS_PORT` | `8883` | The broker's TLS port |
| `MQTT_TLS_CA` | _(none)_ | The CA the broker's certificate is checked against. Blank: the one Wactorz generates in `<WACTORZ_STATE_DIR>/mqtt_tls/`. A path: a CA of your own. `system`: the system's trust store, for a certificate from a public CA |
| `MQTT_TLS_CHECK_HOSTNAME` | not for the generated CA; yes for any other | Whether the host name in the broker's certificate is checked. The generated CA signs nothing but this broker, and a node should not lose its connection because the broker's LAN address changed |
| `WACTORZ_NAMESPACE` | _(none)_ | One word this install's own topics go under (`dev/agents/...`, `dev/nodes/...`), so that another Wactorz install on the same broker neither hears nor drives its agents and nodes. The world's topics (`sensors/`, `home/`, `custom/`, `schedule/`, `homeassistant/`) stay shared. No spaces, none of `/ + # $`. After setting or changing it, `/deploy` every node again |

## Server

| Variable | Default | Notes |
|---|---|---|
| `PORT` | `8000` | The REST API's port |
| `MONITOR_PORT` | `8888` | The dashboard's port. `WS_PORT` is read too |
| `WACTORZ_ENV_FILE` | _(unset)_ | The `.env` a process loads: a path is that file and no other, and empty is none, for a program that starts Wactorz and hands it every setting itself. Unset, the `.env` beside the package, or the first found searching upward from it. Set in the environment, not in a `.env` |
| `WACTORZ_STATE_DIR` | `./state` | Where all durable state lives: the database, each agent's state, uploads, the MQTT outbox, the broker's CA and the key node signing derives from. Relative to the working directory: set an absolute path when that is not durable. The Home Assistant add-on pins `/data/state`. `wactorz-reset` and `wactorz-state` read the same variable |
| `WACTORZ_TZ` | _(none)_ | The zone agents' date and time context uses, as an IANA name (`Europe/Athens`). Precedence: a user's `pref_timezone` fact, then this, then `TZ`, then the host's zone; a blank or unknown value falls through |
| `WACTORZ_LOG_FORMAT` | `text` | `json` writes each log record as one JSON object per line (JSON Lines), to the console and to `wactorz.log`, for a collector: fields `ts` (UTC), `level`, `logger`, `message`, and `exception` with the whole traceback. Redaction applies as in text, and the dashboard's log view is unaffected. Read on each node too |
| `WACTORZ_BIND_HOST` | `127.0.0.1` | The interface the dashboard, the REST API and the WhatsApp webhook listen on. `0.0.0.0` serves every interface, so anyone who can reach the machine reaches all three. Inside a container, a process bound to its own loopback cannot be reached through published ports, so the compose stacks set `0.0.0.0`. A server bound beyond loopback refuses to start without an API key, unless `WACTORZ_EXPOSED_OK=1` declares that something else guards the only way in; the compose stacks always have a key, so they need no such declaration |
| `WACTORZ_CORS_ORIGINS` | _(none)_ | Other browser origins allowed to call the API and open the WebSocket, comma separated (`https://dash.example.com`), for a dashboard hosted elsewhere. The page this server serves is always allowed. A request from anywhere else that would change something is refused, and a response is not readable by the calling page |
| `WACTORZ_ALLOWED_HOSTS` | _(none)_ | Other host names this server answers to, such as an mDNS name (`wactorz.local`). Loopback names and IP addresses are always accepted; any other name is refused even when it resolves here, since that is what a DNS rebinding attack looks like |
| `WACTORZ_TRUSTED_PROXIES` | _(none)_ | Reverse proxies whose `X-Forwarded-Host`, `-Proto` and `-For` headers are believed, as addresses or CIDRs (`172.18.0.2` for a proxy container). Needed for a Secure session cookie and a per-client sign-in throttle behind a proxy that terminates TLS. The proxy must *set* these headers, not append to the client's (nginx: `proxy_set_header`). Avoid `127.0.0.1`: a web page in a browser on this machine connects from there too, and could then pass the DNS rebinding check; have a proxy on the same host pass `Host` through instead |
| `WACTORZ_UPLOADS` | `1` | Whether files may be attached to chat messages. Attachments are written under `<WACTORZ_STATE_DIR>/uploads` and kept while a message refers to them; `0` turns them off, and the dashboard then shows no drop zone |
| `WACTORZ_UPLOAD_MAX_BYTES` | `26214400` (25 MiB) | The largest single attachment; the browser applies the same limit before sending |
| `WACTORZ_EXPOSED_OK` | _(off)_ | `1` lets a server bound beyond loopback start without an API key, declaring that something else (a proxy that signs users in) guards the only way in. Without a key or this, such a server refuses to start |
| `API_KEY_FILE` | _(none)_ | A file holding the API key, read when `API_KEY` is unset; the compose stacks point it at the key they generate |
| `WACTORZ_URL` | `http://localhost:8000` | The REST API the MCP server drives Wactorz through |
| `WACTORZ_API_KEY` | _(none)_ | The key the MCP server sends; the same as `API_KEY` when one is set |

## Agents and extensions

| Variable | Default | Notes |
|---|---|---|
| `WACTORZ_EXTENSIONS` | _(none)_ | Installed packages whose extensions, agents and pipelines are loaded: distribution names, comma separated, or `*` for all. Loading one runs its code in the server. Unset loads none, and each package left out is named once in the log and on the dashboard. What Wactorz ships always loads, and so do targets in `WACTORZ_AGENTS` and `WACTORZ_PIPELINES`. A node has its own list, `DEPLOY_<NODE>_EXTENSIONS`; see [Extensions](extensions.md) |
| `WACTORZ_AGENTS` | _(none)_ | Agents this deployment brings, as `package.module:attr` targets (an `Actor` subclass or a function declared with `@wactorz.agent`), comma separated, supervised at startup beside the built-ins; see [Bringing your own agents](agents.md#bringing-your-own-agents) |
| `WACTORZ_PIPELINES` | _(none)_ | Pipelines this deployment brings, as `package.module:attr` targets of what `wactorz.pipeline()` returned, comma separated; their steps, schedule and rules are supervised at startup |
| `WACTORZ_HA_AGENTS` | `auto` | Whether the Home Assistant agents start: `auto` starts them when `HA_URL` and `HA_TOKEN` are set; `on` and `off` decide outright |
| `WACTORZ_MINIMAL` | `0` | Start only the monitor, the dashboard and the agents this deployment brings: no orchestrator, catalogue or installer, so no model is needed. Same as `wactorz --minimal` |
| `WACTORZ_ORCHESTRATOR` | _(none)_ | What answers chat, as one `package.module:attr` target: an object implementing `wactorz.Orchestrator`, or a class or factory called with the actor registry to build one, in place of main. A target that cannot be loaded or is not an orchestrator refuses to start. See *Your own orchestrator* in the [library guide](library.md) |
| `WACTORZ_DOCUMENT_DIRS` | your Documents folder | The folders an agent that converts files (the doc-to-pptx agent) may read from and write to, separated like `PATH`. Anything under `WACTORZ_STATE_DIR` stays out of reach whatever is named here. See [Doc → PPTX agent](catalogue-doc-to-pptx.md) |
| `WACTORZ_PIP_ALLOW` | _(none)_ | Packages an agent may have installed without the operator being asked, separated by commas or spaces, beside the built-in list. Anything else is asked about on the dashboard first; `/packages` shows the whole list. See [the packages an agent installs](remote-nodes.md#the-packages-an-agent-installs) |
| `WACTORZ_PIP_INDEX_URL` | _(none)_ | The package index every install uses, such as a private mirror. Unset, pip uses PyPI |
| `WACTORZ_MODEL_CODE_NODE` | `sandbox` if there is one | The node code the model writes runs on when its spawn names none: the node named `sandbox` whenever one exists (see [a node on main's own machine](remote-nodes.md#a-node-on-mains-own-machine)), and main otherwise. `main` keeps such code on main |
| `WACTORZ_MODEL_CODE_ON_MAIN` | `ask` | While the model's code goes to a node, what happens to a spawn the model wrote that names main: `ask` on the dashboard, `allow`, or `never` |
| `WACTORZ_POLICY_CHECK_S` | `600` | How often main holds each shadow trial against its model's promotion policy, in seconds; the first check comes a minute after main starts. Set it short to watch a test promote |
| `WACTORZ_DRIFT_CHECK_S` | `600` | How often the `drift` agent reads a model's two windows and runs its tests, in seconds, unless it was spawned with its own `check_s`; the first check comes a minute after it starts |

## Limits and retention

| Variable | Default | Notes |
|---|---|---|
| `WACTORZ_RETENTION_CHAT_DAYS` | `365` | Days chat history is kept; `0` keeps it for ever. An attached file goes with the last message that refers to it, or a day after upload if it was never sent |
| `WACTORZ_RETENTION_TIMESERIES_DAYS` | `365` | Days sensor readings, detections, Home Assistant state changes and actuations are kept; `0` keeps them for ever. The time-series collector agent's own `retention_days` applies too, and the shorter window holds |
| `WACTORZ_RETENTION_OUTBOX_DAYS` | `7` | Days an MQTT message the broker never accepted stays in the outbox; `0` keeps it until delivered. Once expired it is not retried after a restart, and the log names its topic. A command (a non-retained message under `nodes/`, `agents/at/` or `agents/by-name/`, such as a spawn, a stop or a task) expires after 10 minutes whatever this says, since replaying one later would undo or repeat what has happened since; a node's retained `desired_state` follows this setting |
| `WACTORZ_RETENTION_METRICS_DAYS` | `7` | Days the per-minute metrics history of every agent and node is kept (`/api/history/...`); `0` keeps it for ever. A metrics reset clears it |
| `WACTORZ_DATA_RETENTION_DAYS` | `0` | Days of recorded readings main keeps under `<state>/data/`. Past it, an hour of a source is removed a few times a day, unless a stored model says it was trained on it. `0` keeps everything; `wactorz-data sweep --dry-run` says what a retention would remove |
| `WACTORZ_BRIDGE_CALLS_PER_MINUTE` | `60` | Model calls main answers for one node's agents a minute, after a burst of as many; past it a call is refused at once with an error saying why, so one node's agent in a loop cannot spend the budget alone. Read on main; `0` sets no limit |
| `WACTORZ_BRIDGE_HISTORY_PAGES_PER_MINUTE` | `600` | Pages of main's history (`query_ts` and the like on a node) main answers for one node a minute, after a burst of as many; past it a read fails, saying why. Read on main; `0` sets no limit |
| `WACTORZ_MIGRATION_MAX_STATE_BYTES` | `8388608` (8 MiB) | The largest agent state a `/migrate` ships, as JSON; a larger one is refused before the agent stops, and `--force` does not override it. Set on main; `0` sets no limit |
| `WACTORZ_MIGRATION_MAX_BLOB_BYTES` | `67108864` (64 MiB) | The largest total of an agent's blobs (models, arrays, bytes) a `/migrate` carries beside its state, and the largest blob a machine accepts from another; over it, the agent stays where it was. Read on main and on each node; `0` sets no limit |
| `WACTORZ_ARTIFACT_MAX_BYTES` | `268435456` (256 MiB) | The largest artifact (a model kept with `wactorz-artifacts`) main sends a node and a node accepts; a spawn naming a larger one is refused before it is sent. Read on main and on each node; `0` sets no limit |
| `WACTORZ_NODE_ARTIFACT_CACHE_BYTES` | `1073741824` (1 GiB) | How much of the artifacts it fetched a node keeps. Past it, those no agent on the node names are deleted, the least recently used first. Read on each node; `0` keeps everything |

## Remote nodes

`/deploy <name>` sets up a remote machine (a Raspberry Pi, a VM, an edge device) over
SSH; see [Remote nodes](remote-nodes.md). The machines it may connect to, and their
credentials, are listed here. Credentials never go in chat: chat messages are kept in
the conversation history and the chat log, so a password typed into `/deploy` stays on
disk long after the deploy.

A node's block is named after it in capitals, with every run of other characters as one
underscore: `rpi-kitchen` is `DEPLOY_RPI_KITCHEN_*`. A node name becomes one level of an
MQTT topic (`nodes/<name>/heartbeat`), so it cannot contain `#`, `+` or `/`; and `#` only
starts a comment in `.env` after a space, so `DEPLOY_TARGETS=rpi-kitchen#,rpi-garage`
names a node `rpi-kitchen#`, which `/deploy` refuses.

| Variable | Default | Notes |
|---|---|---|
| `DEPLOY_TARGETS` | _(none)_ | The node names `/deploy` may set up, comma separated |
| `DEPLOY_<NODE>_HOST` | `<name>.local` | The node's address; unset, it is found over mDNS |
| `DEPLOY_<NODE>_USER` | `pi` | The SSH user |
| `DEPLOY_<NODE>_KEY` | _(none)_ | The SSH private key: preferred to a password |
| `DEPLOY_<NODE>_PASSWORD` | _(none)_ | The SSH password, for a node without key login |
| `DEPLOY_<NODE>_SSH_PORT` | `22` | The SSH port |
| `DEPLOY_<NODE>_BROKER` / `DEPLOY_<NODE>_BROKER_PORT` | _(none)_ / `1883` | The broker as the node reaches it |
| `DEPLOY_<NODE>_BROKER_USER` / `DEPLOY_<NODE>_BROKER_PASSWORD` | the node's own account, or this server's | The node's broker login. Written to `~/wactorz/.env` on the node (mode 0600) and read when its runner starts, so it never appears on a command line. A node on this server's own account holds full broker access if it is stolen; node accounts (`WACTORZ_NODE_ACCOUNTS`) or a login of its own avoid that |
| `DEPLOY_<NODE>_BROKER_TLS` | TLS if the broker answers it from the node | `on` uses TLS even when the check fails (the broker may not be up yet); `off` never does |
| `DEPLOY_<NODE>_BROKER_TLS_PORT` | `8883` | The broker's TLS port as the node reaches it |
| `DEPLOY_<NODE>_EXTENSIONS` | _(none)_ | The node's own `WACTORZ_EXTENSIONS` |
| `DEPLOY_KNOWN_HOSTS` | `<WACTORZ_STATE_DIR>/known_hosts` | Where learned SSH host keys are kept. A machine never connected to has its key recorded on first contact, as `ssh` does; after that, a changed key fails the connection |
| `DEPLOY_STRICT_HOST_KEYS` | `0` | `1` never learns a key: every target's key must already be in the file (`ssh-keyscan <host> >> <file>` after checking the fingerprint), and an unknown host is refused |
| `WACTORZ_NODE_SIGNING` | `enforce` | What a node does with a command from main that is not signed for it: `enforce` refuses it; `warn` acts on it and reports it in chat, to find out what sent it before refusing. Each node gets its own signing key on `/deploy`, derived from `<WACTORZ_STATE_DIR>/node_signing.key`: back that file up |
| `WACTORZ_NODE_ACCOUNTS` | `0` (`1` in the compose stacks) | `1`: a deployed node logs in to the broker as itself, with a password derived from the same secret as its signing key, and Wactorz writes the accounts and an access list for the broker it configures (the compose broker's, and the add-on's). A node's account may then use its own `nodes/<name>/...`, the shared agent topics and the data topics below; this server's account keeps the whole broker; any other account has none. Turn it on for a broker of your own only once it has those accounts. A node keeps the shared account until its next `/deploy` |
| `WACTORZ_NODE_TOPICS` | _(none)_ | Data topics nodes' agents may use on that broker beyond `custom/`, `sensors/`, `home/`, `schedule/` and reading `homeassistant/state_changes/`: topic filters, comma separated, `read:` before one for read-only (`zigbee2mqtt/#, read:weather/#`). A publish outside them is dropped by the broker without an error |
| `WACTORZ_NODE_EXTENSION_TOPICS` | _(none)_ | Extensions whose own topics nodes' agents may read and publish on that broker: names, comma separated; `waldiez` opens `extensions/waldiez/#`. One name opens that extension's topics and no other's. A broker permission only: it loads nothing |
| `WACTORZ_BROKER_ACCOUNTS` | _(none)_ | Other accounts that keep the whole broker once node accounts are on, such as Home Assistant's and zigbee2mqtt's. `MQTT_USERNAME` is always one |

## Docker compose

Read by `compose.yaml` and `compose.dev.yaml`, not by Wactorz itself.

| Variable | Default | Notes |
|---|---|---|
| `MQTT_EXTERNAL_PORT` | `1883` | Where plain MQTT is published |
| `MQTT_EXTERNAL_BIND` | `127.0.0.1` | Plain MQTT carries the broker password in the clear, so it is published to this host only. `0.0.0.0` only for a node still on plain MQTT, until its next `/deploy` moves it to TLS |
| `MQTT_TLS_EXTERNAL_PORT` | `8883` | Where MQTT over TLS is published, once the stack has issued the broker a certificate |
| `REST_EXTERNAL_PORT` | `8000` | Where the REST API is published; the dashboard is published on `MONITOR_PORT` |
| `MQTT_BROKER_MOUNT` | `./infra/mosquitto/generated` | The folder the broker reads its certificate and node accounts from, and `mqtt-certs` writes them to. Relative to the compose file. Create it before `up`: Docker creates a missing one owned by root. A server on this host writes the same folder when `MQTT_BROKER_DIR` names it, so set both to the same absolute path |
| `HA_EXTERNAL_BIND` / `HA_EXTERNAL_PORT` | `127.0.0.1` / `8123` | Where Home Assistant (profile `full`) is published; `0.0.0.0` opens it to the network |
| `WACTORZ_FLAVOUR` | `default` | Which app image is built: `default`, or `ultra` with PyTorch, Ultralytics, OpenCV and what the Reachy Mini SDK needs (much larger; see [which image](dockerhub.md#which-image)). Rebuild after changing it |
| `WACTORZ_MEM_LIMIT` | `8g` | The app container's memory ceiling; raise it for agents that load large models |
| `WACTORZ_PIDS_LIMIT` | `4096` | The app container's ceiling on processes and threads |
| `WACTORZ_CPUS` | `0` | Cores the app container may use; `0` is no limit |
| `WACTORZ_SANDBOX_MEM_LIMIT` / `WACTORZ_SANDBOX_PIDS_LIMIT` | `2g` / `1024` | The same ceilings for the sandbox node's container; see [the sandbox node](deployment.md#the-sandbox-node) |

## Prometheus and alerts

Read by the compose stacks; see [Prometheus](prometheus.md).

| Variable | Default | Notes |
|---|---|---|
| `PROMETHEUS_EXTERNAL_PORT` | `9090` | Where Prometheus is published |
| `PROMETHEUS_SCRAPE_INTERVAL` | `15s` | How often it scrapes |
| `PROMETHEUS_PYTHON_TARGET` | the stack's own app | What it scrapes for Wactorz's metrics: `wactorz-python` in `compose.yaml`, `wactorz` in `compose.dev.yaml`; `host.docker.internal` for a server run in a terminal |
| `PROMETHEUS_MONITOR_MOSQUITTO` | `0` | `1` probes the broker through the Blackbox Exporter (a TCP connect to `mosquitto:1883`) |
| `ALERT_WEBHOOK_URL` | _(none)_ | Where Alertmanager POSTs alerts, as JSON. Unset, they are listed on its page and sent nowhere. For email, Slack or several receivers, write `infra/alertmanager/alertmanager.yml` instead |
| `ALERT_WEBHOOK_TOKEN` | _(none)_ | Sent to that webhook as a bearer token |
| `ALERTMANAGER_EXTERNAL_PORT` | `9093` | Where Alertmanager is published, to this host only |

## Home Assistant

`HA_URL` and `HA_TOKEN` are in [Start here](#start-here).

| Variable | Default | Notes |
|---|---|---|
| `HA_STATE_BRIDGE_DOMAINS` | _(all)_ | Which entity domains' state changes the state bridge forwards over MQTT, comma separated (`light,switch,sensor,binary_sensor`) |
| `HA_STATE_BRIDGE_OUTPUT_TOPIC` | `homeassistant/state_changes` | The topic they are published under |
| `HA_STATE_BRIDGE_PER_ENTITY` | `0` | `1` publishes each entity under its own topic (`{base}/{domain}/{entity_id}`); `0` sends all to the base topic |
| `HA_MAP_AGENT_OUTPUT_TOPIC` | `homeassistant/map/entities_with_location` | The topic the map agent publishes entities with a location to |
| `HA_MAP_AGENT_TARGET_ACTOR` | _(none)_ | Sends map updates to the named agent instead of MQTT |

The Home Assistant add-on sets `WACTORZ_INGRESS` and `WACTORZ_INGRESS_PEERS` itself, to
let a request Home Assistant has signed in skip the origin and host checks, and only from
Home Assistant's proxy. Anywhere else, leave them unset: without them that bypass does not
exist.

## Speech

| Variable | Default | Notes |
|---|---|---|
| `TTS_VOICE` | `en-US-JennyNeural` | The server's text-to-speech voice (`pip install 'wactorz[tts]'`); empty means the default. `GET /api/tts/voices` lists them |

## Catalogue agents

| Variable | Default | Notes |
|---|---|---|
| `WEATHER_DEFAULT_LOCATION` | `London` | The place the weather agent reports on when asked without one |
| `ENERGY_RATE` / `ENERGY_CURRENCY` | `0.138` / `EUR` | The electricity rate the smart-energy agent estimates costs with. Telling the agent "set rate to 0.25" changes it at run time; this sets the default for the install |
| `REACHY_CONNECTION_MODE` | _(detected)_ | `network` connects straight to a Wireless Reachy Mini over WiFi; `local` uses the desktop app, a Lite's daemon or the simulator on this computer; blank tries this computer first. These and Reachy's other settings (voices, language detection, idle motion, conversations) are described on [its own page](https://github.com/waldiez/wactorz/blob/main/docs/reachy/configuration.md) |
| `REACHY_ROBOT_HOST` | _(detected)_ | The robot's address with `REACHY_CONNECTION_MODE=network` (`192.168.1.42`, `reachy-mini.local`), which avoids mDNS |
| `REACHY_MEDIA_BACKEND` | _(this host)_ | `webrtc` speaks through the robot's speaker |
| `DEEPGRAM_API_KEY` | _(none)_ | For hosted speech recognition (Deepgram, `pip install 'deepgram-sdk>=3,<4'`): voice audio is sent to Deepgram |
| `REACHY_STT_BACKEND` | `deepgram` | `deepgram`, or `faster-whisper`, which keeps audio on this machine (`pip install faster-whisper`) |
| `REACHY_STT_MODEL` | `nova-3` for Deepgram | The recognition model; for faster-whisper, a size such as `base` |
| `REACHY_STT_STREAMING` / `REACHY_STT_STREAM_LANGUAGE` | `1` / `multi` | Streams recognition with Deepgram, in a fixed language |
| `REACHY_STT_HOTWORDS` | Reachy's name and Wactorz's | Words recognition favours, comma separated |
| `REACHY_STT_FALLBACK_LANGUAGE` | _(none)_ | A language to fall back to when one is not recognised, such as `el` |
| `REACHY_STT_TIMEOUT_S` | `60` | Seconds one recognition may take |
| `REACHY_STT_DEVICE` / `REACHY_STT_COMPUTE_TYPE` | `auto` / `default` | Where faster-whisper runs, and its precision |
| `CALENDAR_MCP_CLIENT_ID` / `CALENDAR_MCP_CLIENT_SECRET` | _(none)_ | The Google OAuth client for the calendar agent; blank turns it off. One *Web application* client serves both Google agents. Setup: [Google — setup & login](catalogue-google-setup.md) |
| `CALENDAR_MCP_URL` | `https://calendarmcp.googleapis.com/mcp/v1` | Google's hosted MCP for Calendar |
| `GMAIL_MCP_URL` | `https://gmailmcp.googleapis.com/mcp/v1` | The same for Gmail |
| `CALENDAR_MCP_REDIRECT_URI` / `GMAIL_MCP_REDIRECT_URI` | `http://localhost:8765/oauth/callback` | Add this exact address to the OAuth client |
| `CALENDAR_MCP_SCOPES` / `GMAIL_MCP_SCOPES` | what each agent needs | Override only if needed; Gmail's leave out `gmail.metadata`, which blocks free-text search |
| `CALENDAR_MCP_TOKEN_FILE` / `GMAIL_MCP_TOKEN_FILE` | `~/.wactorz/<agent>_mcp_token.json` | Where each keeps its login |
| `CALENDAR_MCP_TIMEZONE` | `TZ`, then the system's | The zone calendar times are read in |
| `GMAIL_MCP_CLIENT_ID` / `GMAIL_MCP_CLIENT_SECRET` | _(none)_ | The same for the Gmail agent, which drafts and never sends |
| `GOOGLE_MCP_TIMEOUT` | `20` | Seconds to wait on Google's hosted MCP before falling back to its REST API |

## Chat platforms

Discord, Telegram and WhatsApp are restricted channels: conversation, Home Assistant
queries and everyday device control, with no spawning, deleting, code, pipelines or admin
commands. Each needs an allow-list of who may talk to it, or it refuses to start: a bot
that answers strangers spends your model budget and controls your home. See
[Interfaces](interfaces.md).

| Variable | Default | Notes |
|---|---|---|
| `DISCORD_BOT_TOKEN` | _(none)_ | A bot from the [developer portal](https://discord.com/developers/applications), with "Message Content Intent" on. `DISCORD_TOKEN` is read too |
| `DISCORD_ALLOWED_USER_IDS` | _(none)_ | **Required with the token**: user ids, comma separated (Developer Mode → right-click your name → Copy User ID) |
| `DISCORD_WEBHOOK_URL` | _(none)_ | A webhook for notifications, instead of storing one with `/webhook discord <url>`. Set here, the address never enters a prompt or generated code: the code reads the variable at run time, so it must be set wherever that code runs, a node included |
| `TELEGRAM_BOT_TOKEN` | _(none)_ | A bot from @BotFather (`/newbot`). Set it, restart, and send the bot `/start` to learn your user id |
| `TELEGRAM_ALLOWED_USER_IDS` | _(none)_ | **Required with the token**: user ids, comma separated; without it the bot stays in setup mode. `TELEGRAM_ALLOWED_USER_ID` (one id) is read too |
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_NUMBER` | _(none)_ | WhatsApp through Twilio |
| `WHATSAPP_ALLOWED_NUMBERS` | _(none)_ | **Required with WhatsApp**, whose webhook is public: numbers allowed to message it, comma separated (`+306912345678`) |
| `SOCIAL_RATE_LIMIT_PER_MIN` | `12` | Messages a minute per sender across these channels; `0` turns the limit off |
