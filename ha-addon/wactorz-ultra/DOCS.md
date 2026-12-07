# Wactorz — Home Assistant Addon

Actor-model multi-agent AI framework. Spawn, coordinate, and monitor AI agents that can read and control your Home Assistant.

> **Requires Home Assistant OS or Supervised.**
> The Supervisor (which runs addons) is not available on Home Assistant Container or Core installs.
> If you are running Home Assistant in Docker, use the [Docker deployment](https://hub.docker.com/r/waldiez/wactorz) instead.

## Installation

1. In Home Assistant go to **Settings → Add-ons → Add-on Store**.
2. Click **⋮ (menu) → Repositories** and add `https://github.com/waldiez/wactorz`, then click **Add**.
3. Find **Wactorz** in the store and click **Install**.
4. Start the addon and open the Web UI from the addon page.
5. Configure your LLM key under **Options** (see below).

## Options

| Option | Default | Description |
| --- | --- | --- |
| `api_key` | *(blank)* | The key for everything except the panel. Blank generates a private one; set your own before publishing a port (see below). The Wactorz panel does not use it. |
| `llm_provider` | `anthropic` | LLM backend: `anthropic`, `openai`, `gemini`, `ollama`, `nim`, `bedrock` |
| `llm_model` | `claude-sonnet-4-6` | Model name for the chosen provider. For `bedrock`, a Bedrock model id, such as `eu.anthropic.claude-haiku-5-5` |
| `llm_api_key` | *(blank)* | API key for the chosen provider. For `bedrock`, a Bedrock API key, or leave it blank and set the AWS key pair below |
| `llm_cost_limit_usd` | `0` | Spend cap in USD. `0` disables enforcement; resets automatically each period. |
| `llm_cost_limit_period` | `monthly` | Period for the spend cap: `daily`, `weekly`, or `monthly`. |
| `ollama_url` | `http://localhost:11434` | Ollama base URL (only used when `llm_provider: ollama`) |
| `openai_url` | *(blank)* | OpenAI-compatible base URL (only used when `llm_provider: openai`). Leave blank for the real OpenAI API, or point to a LiteLLM proxy, Groq, Together, vLLM, LM Studio, etc. |
| `bedrock_region` | *(blank)* | The AWS region Amazon Bedrock is called in, such as `eu-central-1` (only used with Bedrock, and needed for it) |
| `aws_access_key_id` | *(blank)* | An AWS access key's id, for Bedrock without a Bedrock API key. Set with `aws_secret_access_key`; one alone is not used |
| `aws_secret_access_key` | *(blank)* | That access key's secret |
| `reachy_robot_host` | *(blank)* | Ultra only. Robot daemon IP or DNS hostname. Enables network/WebRTC defaults for the Reachy catalogue agent. Spawn the agent to connect. |
| `deepgram_api_key` | *(blank)* | Ultra only. Masked Deepgram credential for voice recognition. Enter it in the add-on settings and restart. |
| `mqtt_host` | `core-mosquitto` | MQTT broker hostname — use `core-mosquitto` for the official Mosquitto addon |
| `mqtt_port` | `1883` | MQTT broker port |
| `mqtt_username` | *(blank)* | Broker username (optional). Leave blank for an anonymous broker; **required for the official Mosquitto addon** (it disables anonymous access). |
| `mqtt_password` | *(blank)* | Broker password (optional). |
| `mqtt_tls_ca` | *(blank)* | The CA a remote node verifies the broker's TLS certificate with. Blank uses the one this addon generates; a path uses your own; `system` uses public CAs. See [Encrypted connections to nodes](#encrypted-connections-to-nodes-tls). |
| `mosquitto_embedded` | `false` | Start a bundled Mosquitto broker inside the addon (no external addon needed) |
| `ha_connection` | `auto` | `auto`: use the Supervisor proxy when `ha_token` is blank, your `ha_url` otherwise. `supervisor`/`custom`: force a mode explicitly. |
| `ha_url` | `http://homeassistant.local:8123` | Home Assistant base URL seen from inside the addon container (only used in `custom` mode) |
| `ha_token` | *(blank)* | Long-lived access token (HA → Profile → Security → Long-Lived Access Tokens). Blank = Supervisor proxy mode, `ha_url` ignored |
| `discord_bot_token` | *(blank)* | Discord bot token (optional). Requires `discord_allowed_user_ids`. |
| `discord_allowed_user_ids` | *(blank)* | **Required with the token** — comma-separated Discord user IDs allowed to talk to the bot. Without it the bot will not start. Enable Developer Mode, right-click your name, Copy User ID. |
| `telegram_bot_token` | *(blank)* | Telegram bot token (optional). Requires `telegram_allowed_user_ids`. |
| `telegram_allowed_user_ids` | *(blank)* | **Required with the token** — comma-separated Telegram user IDs. Without it the bot only answers `/start` with your user ID, so you can fill this in and restart. |
| `telegram_allowed_user_id` | `0` | Older single-ID form of the above; still honoured. `0` means unset. |
| `social_rate_limit_per_min` | `12` | Max messages per minute per sender on the bots. `0` disables the limit. |
| `retention_chat_days` | `0` | Days chat history is kept; `0` keeps it for ever. An attached file is deleted with the last message that refers to it. Off by default in the add-on so updating never deletes a conversation; set a number such as `365` to stop the history growing without limit. |
| `retention_timeseries_days` | `365` | Days sensor readings, detections and Home Assistant state history are kept; `0` keeps them for ever. |
| `retention_outbox_days` | `7` | Days a message the MQTT broker never accepted is kept and retried before it is dropped; `0` keeps retrying for ever. |
| `deploy_targets` | `[]` | Remote machines `/deploy <name>` may bootstrap over SSH. A list of objects; each node needs a broker it can reach over the network — see [Remote edge nodes](#remote-edge-nodes) below. |
| `node_accounts` | `false` | Give each deployed node its own broker account instead of sharing this addon's. On automatically with `mosquitto_embedded`; with the official Mosquitto addon it writes a `logins:` block for you to paste. See [An account per node](#an-account-per-node). |
| `sandbox_node` | `false` | Run a node of the add-on's own, as a second user, where code the model writes runs instead of beside the add-on's secrets. Needs `node_accounts` or `mosquitto_embedded`. See [A sandbox for code the model writes](#a-sandbox-for-code-the-model-writes). |
| `node_topics` | *(empty)* | Extra data topics every node's agents may use on the embedded broker, beyond `custom/`, `sensors/`, `home/`, `schedule/` and reading `homeassistant/state_changes/`. Comma-separated topic filters; `read:` before one makes it read-only, e.g. `zigbee2mqtt/#, read:weather/#`. |
| `broker_accounts` | *(empty)* | Other accounts on the embedded broker that keep all of it once a node is deployed, comma-separated. An account not named there, other than this addon's own, then has no access. |
| `namespace` | *(empty)* | One word, such as `house`, that this add-on's own topics go under (`house/agents/...`), so that another Wactorz install on the same broker does not see or drive its agents and nodes. Topics that describe the world (`sensors/`, `home/`, `custom/`, `schedule/`, `homeassistant/`) are shared either way. Empty uses no namespace. After setting or changing it, run `/deploy` for each node; retained topics from before are left on the broker. |
| `extensions` | (empty) | Installed packages whose extensions, agents and pipelines are loaded: their distribution names, comma separated, or `*` for all. Blank loads none; what the add-on ships always loads. A deploy target has its own `extensions`, for what that node loads. |
| `node_signing` | `enforce` | What a deployed node does with a command that is not signed for it: `enforce` refuses it, `warn` acts on it and tells you in chat. Applies to a node from its next `/deploy` — see [Signed commands](#signed-commands). |

> **`api_key` and publishing a port.** Nothing is published to your network by
> default: the panel reaches Wactorz through ingress, where Home Assistant has
> already signed you in and the request is verified as coming from the
> Supervisor. On that path the key is never consulted, which is why setting one
> changes nothing for panel users.
>
> Everything else needs it. Other add-ons on the Home Assistant network can reach
> ports `8000` and `8888` even when no host port is published, and a host port
> puts them on your network too — and anything that can reach them unguarded can
> spawn agents, which run code, read the chat log and spend your LLM budget. So
> the add-on always has a key: yours if you set one, otherwise a random one it
> generates once, keeps under `/data`, and never shows. **Set `api_key` before
> publishing a port**, and reach the API with `X-API-Key: <your key>` or
> `Authorization: Bearer <your key>`. Something like `openssl rand -hex 32` gives
> a key nobody has to remember.
>
> **The bots are capability-restricted.** Discord and Telegram allow conversation, Home Assistant
> questions, and everyday device control (lights, switches, climate, covers, media players). They
> cannot spawn or delete agents, run code, create automations, or reach Home Assistant service
> domains like `shell_command`, `python_script` or `hassio` — use the dashboard for those. The
> allow-lists are required because a bot that answers strangers would let them control your home
> and spend your LLM budget.

## What the addon can reach

Wactorz runs code that a model wrote, so the addon keeps it to its own data.

- **It runs as an ordinary user, not root.** The start script does what needs root — reading your options, starting the embedded broker, writing the broker certificate into `/ssl` — and then hands over to an unprivileged user that cannot regain it.
- **Home Assistant's configuration folder is mapped read-only**, at `/config`. Agents can read `configuration.yaml`; they cannot change anything there, and files Home Assistant keeps private to root, such as its login storage, cannot be read at all.
- **`/share` and `/ssl` are written by the start script only**: `/share/wactorz/mosquitto-logins.yaml`, and `wactorz-mqtt.crt` / `wactorz-mqtt.key` in `/ssl`. Wactorz itself can write neither folder.
- **Everything Wactorz keeps is under `/data`**, which is private to the addon and survives updates: its state, its home directory, and the Python packages agents install at runtime.

An agent that used to write into `/config` or `/share` — a snapshot into `/config/www`, say — can no longer do so. Have it keep the file in its own state instead, or publish it over MQTT.

### A sandbox for code the model writes

Running as an ordinary user keeps the code away from the rest of Home Assistant,
but not from the addon's own secrets: the model's API key, Home Assistant's
token and your nodes' SSH keys are all in the addon. With `sandbox_node: true`
the addon also runs a node of its own, under a second user, and code the model
writes runs there instead.

- The node, `sandbox`, runs as the user `wactorz-sandbox`. Its environment holds
  only what `/deploy` gives any node: its name, the broker, its signing key and
  its broker account.
- Everything else in `/data` is closed to it. The addon's state, options and API
  key are readable by their owners alone, and the node keeps its own state and
  installed packages in `/data/sandbox`.
- It needs a broker account of its own. Use the embedded broker, or turn
  `node_accounts` on and paste the `sandbox` login from
  `/share/wactorz/mosquitto-logins.yaml` into the Mosquitto add-on. Without
  one, the addon says so in its log and leaves model-written code where it was.
- An agent that runs the addon's own classes stays in the addon: LLM agents,
  rules, schedules and catalogue agents. Agents restored after a restart stay
  where they were placed. A spawn the model writes that asks for the addon
  itself waits for your yes in the panel.

## Remote edge nodes

Wactorz can bootstrap a Raspberry Pi or other machine as an edge node over SSH, running agents there that appear in the dashboard alongside local ones. The machines it may connect to are listed in `deploy_targets`, and each entry carries its own credentials:

```yaml
deploy_targets:
  - name: rpi-kitchen
    host: 192.168.1.50
    user: pi
    key: /config/ssh/rpi_kitchen      # preferred over a password
    broker: 192.168.1.10              # broker address as seen FROM the Pi
  - name: rpi-garage
    host: 192.168.1.51
    user: pi
    password: "…"                     # only if the node has no key auth
    broker: 192.168.1.10
```

Per-entry fields: `name` and `host` (omit `host` to resolve `<name>.local` over mDNS), plus optional `user` (default `pi`), `key`, `password`, `broker`, `broker_port` (default `1883`), `broker_user`, `broker_password`, `broker_tls` (`auto`, `on` or `off`; see [Encrypted connections to nodes](#encrypted-connections-to-nodes-tls)), `broker_tls_port` (default `8883`), `ssh_port` (default `22`) and `extensions` (the node's own list of packages to load).

`user`, `key` and `password` are the **SSH** login. `broker_user` and
`broker_password` are the node's **broker** account, and are separate on
purpose — see below.

Private keys go under `/config` or `/share` — both are mapped into the addon — and the path is given as the addon sees it, e.g. `/config/ssh/rpi_kitchen`. Keep the key private to root, as Home Assistant leaves it: Wactorz runs as an ordinary user inside the addon and is handed a copy of each key at start, so the original never has to be readable by it. Then, from the chat:

```text
/deploy rpi-kitchen
```

### The broker has to be reachable from the node

A remote node is not inside the addon — it runs on its own machine and connects
back over the network. It therefore needs an MQTT broker it can both **reach**
and **connect to**, and not every setup provides one:

| `mqtt_host` setting | Remote nodes |
| --- | --- |
| `mosquitto_embedded: true` | **Supported, but only if you publish port `1883`, or `8883` for TLS.** The broker runs inside the addon container, so nothing outside can reach it until you assign a host port under the addon's **Network** settings. It requires a password, which is generated once, kept across restarts and updates, and delivered to each node by `/deploy`. |
| `core-mosquitto` (official Mosquitto addon) | **Supported.** Set `mqtt_username` and `mqtt_password` to an account that addon accepts; `/deploy` delivers them to the node. |
| An external broker on your network | **Supported**, with or without credentials. Set `mqtt_host` to its address, and set each target's `broker` to the address the *node* should use to reach it. |

Credentials reach a node out of band. `/deploy` writes them to `~/wactorz/.env`
there (mode `0600`) over the SSH connection it already has, and the node's
runner sources that file rather than taking them on a command line — so they
appear in no process listing. They cannot travel over the broker itself, which
is the one channel that is unauthenticated until they arrive.

A node uses its own `broker_user` / `broker_password` when you set them, and
this addon's own broker account otherwise. That default is the workable one for
a single broker with one account, but it means **a stolen edge device holds full
broker access** — and the broker carries the code spawned agents run. Give a
node its own account when that matters:

```yaml
deploy_targets:
  - name: rpi-garage
    host: 192.168.1.51
    key: /config/ssh/rpi_garage
    broker: 192.168.1.10
    broker_user: rpi-garage
    broker_password: "…"
```

The account has to exist on the broker already — this sets what the node
presents, it does not create anything. Or let Wactorz issue one per node:

### An account per node

Set `node_accounts: true` and every deployed node authenticates as itself, with
a password derived for it rather than stored anywhere.

- **`mosquitto_embedded: true`** — on automatically, since that broker is
  configured here. Once a node is deployed it also loads an access list. A node
  may use its own `nodes/<name>/...`, the agent traffic every host shares, and
  the data topics agents use by convention: `custom/`, `sensors/`, `home/`,
  `schedule/`, and `homeassistant/state_changes/` to read. It may write to main's
  request and reply topics and not read them, and everything else on the broker
  is closed to it — another node's topics, `agents/+/commands`, and any other
  system's, such as `zigbee2mqtt/`. An agent on a node that uses a topic outside
  those is refused by the broker without an error: add the prefix to
  `node_topics`. This addon's own account keeps the whole broker; **any other
  account on the embedded broker has no access unless `broker_accounts` names
  it.**
- **Official Mosquitto addon** — Wactorz writes
  `/share/wactorz/mosquitto-logins.yaml`. Paste its `logins:` entries into that
  addon's configuration, keeping any already there, and restart it. Accounts
  only: that addon's authentication plugin answers before any access list Wactorz
  could provide, so it cannot keep one node out of another's topics. Signed
  commands and TLS still apply there.

A node takes its account at its next `/deploy` and keeps the shared one until
then, so nothing changes for a node you have not redeployed. Once they all have,
change the addon's own `mqtt_password` (and the account on your broker) so the
one they shared no longer opens anything.

If your broker accepts anonymous connections, nothing is sent and nothing needs
to be. If you only need agents on the machine running Home Assistant, leave
`deploy_targets` empty — everything else works unchanged.

> **Credentials never go through chat.** `/deploy` takes a node name and nothing else, and the installer ignores credentials supplied in a task payload. Anything typed into chat is written to the conversation history and the chat log, where it stays long after the deploy finished.

SSH host keys are verified. A machine that has not been connected to before has its key recorded on first contact (stored under `/data/state/known_hosts`, which survives addon updates); a later change to that key fails the connection instead of being accepted silently.

### Signed commands

Every command the addon sends a node — spawn an agent, stop it, restart the node —
is signed with a key made for that node, which `/deploy` writes to the node with its
broker credentials. With `node_signing: enforce` (the default) a node refuses a
command that is not signed for it: the addon signs everything it sends, so an
unsigned command came from something else on the broker. With
`node_signing: warn` the node still acts on it, and Wactorz tells you in chat when
one arrives — the way to find out what sends unsigned commands before refusing
them. A node takes the mode at its next `/deploy`, and one deployed before signing
holds no key and checks nothing until then. After updating, redeploy your nodes.

The keys are derived from a secret kept under `/data/state`, which survives addon
updates. Signing works whichever broker you use, the official Mosquitto addon
included.

### Encrypted connections to nodes (TLS)

The addon creates a private certificate authority under `/data/state` the first
time it starts, and issues a broker certificate from it. There is nothing to buy
or renew: the certificate is issued again before it expires, and the authority
stays, so deployed nodes keep trusting it.

- **`mosquitto_embedded: true`** serves TLS on port `8883` beside `1883`. Publish
  `8883` under **Network** for nodes to reach it.
- **Official Mosquitto addon:** on every start Wactorz writes `wactorz-mqtt.crt`
  and `wactorz-mqtt.key` into Home Assistant's `/ssl` folder, and touches nothing
  else there. In the Mosquitto addon's configuration set
  `certfile: wactorz-mqtt.crt` and `keyfile: wactorz-mqtt.key`, then restart it;
  it serves TLS on `8883` from then on. If it already uses a certificate of your
  own (`fullchain.pem`, by default), keep it and set `mqtt_tls_ca` instead — see
  below.

`/deploy` copies the authority to the node and tries a TLS connection to the
broker on `8883` from the node itself. If that works, the node uses TLS from then
on; if not, it stays on plain MQTT and the deploy log says why. Per target,
`broker_tls: on` uses TLS even when the check fails, `off` never does, and
`broker_tls_port` changes the port. A node deployed before this update keeps
plain MQTT until you deploy it again.

With a certificate of your own — a Let's Encrypt one, say — set `mqtt_tls_ca` to
`system`, or to the path of the CA that signed it, and give each target a
`broker` name the certificate carries: the host name is then checked, which it is
not with the addon's own authority.

Wactorz's own connection to the broker stays plain: it does not cross your
network.

## MQTT

**Option A — use the official Mosquitto addon:**
Install the [Mosquitto broker addon](https://github.com/home-assistant/addons/tree/master/mosquitto), leave `mqtt_host` as `core-mosquitto` and `mqtt_port` as `1883`.

**Option B — embedded broker (no extra addon):**
Set `mosquitto_embedded: true`. Wactorz starts its own Mosquitto instance inside the container. Change `mqtt_host` to `localhost`. MQTT data is persisted to `/data/mosquitto`.

## Embedded services

Setting `mosquitto_embedded` to `true` bundles a Mosquitto broker inside the Wactorz container — no separate addon required.

| Option | Port | Data path |
| --- | --- | --- |
| `mosquitto_embedded: true` | `1883` TCP and `8883` TLS (exposed as addon ports) | `/data/mosquitto` |

## Home Assistant integration

Two connection modes exist — the Supervisor token only authenticates against the internal proxy, so no other combinations are valid:

- **Supervisor proxy (default, zero-config):** leave `ha_token` blank (and `ha_connection: auto`). Wactorz connects through `http://supervisor/core` with the injected Supervisor token. `ha_url` is **ignored** in this mode — the add-on logs a warning if you set a custom one without a token.
- **Custom URL:** set `ha_url` to your HA instance (e.g. `http://homeassistant.local:8123`) **and** generate a long-lived access token in HA → Profile → Security → Long-Lived Access Tokens, then paste it into `ha_token`.

Set `ha_connection` to `supervisor` or `custom` only if you want to force a mode explicitly; `auto` infers it from `ha_token` presence as above.

On startup the add-on probes the connection and logs one line with the mode, URL, and auth result (e.g. `HA connection OK — mode=supervisor ...` or `HA auth FAILED (401) ...`) — check the add-on log first if HA integration misbehaves.

## Licences

Wactorz is Apache-2.0. This add-on also contains
[Ultralytics](https://github.com/ultralytics/ultralytics), used by vision agents, which is
licensed under the **AGPL-3.0**: the add-on as a whole is distributed under its terms.
Building a closed-source product or a hosted service on it means meeting the AGPL-3.0 or
holding an [Ultralytics licence](https://www.ultralytics.com/license). The standard
**Wactorz** add-on contains no such component.

The corresponding source is the source of this release at <https://github.com/waldiez/wactorz> (its tag, with the files in `ha-addon/wactorz-ultra/` that build this add-on) and Ultralytics' own at <https://github.com/ultralytics/ultralytics>.

## Support

- Documentation: <https://docs.waldiez.io/wactorz/>
- Issues: <https://github.com/waldiez/wactorz/issues>
