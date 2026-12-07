<p align="center">
  <img src="https://raw.githubusercontent.com/waldiez/wactorz/dev/.github/assets/wactorz-mark.svg" width="120" alt="Wactorz" />
</p>
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)"  srcset="https://raw.githubusercontent.com/waldiez/wactorz/main/.github/assets/title-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/waldiez/wactorz/main/.github/assets/title-light.svg">
    <img src="https://raw.githubusercontent.com/waldiez/wactorz/main/.github/assets/title-light.svg" width="320" alt="Wactorz" />
  </picture>
</p>

<p align="center"><strong>Build AI agents that keep running — across your home, robots, and spare computers.</strong></p>

<p align="center">
<a href="https://docs.waldiez.io/wactorz/">Docs</a> |
<a href="https://docs.waldiez.io/wactorz/guide/deployment.html">Get started</a> |
<a href="https://docs.waldiez.io/wactorz/guide/architecture.html">Architecture</a> |
<a href="https://github.com/waldiez/wactorz/blob/main/ha-addon/DOCS.md">Home Assistant Addon</a> |
<a href="https://github.com/waldiez/wactorz/issues">Issues</a>
</p>

<p align="center">
<a href="https://github.com/waldiez/wactorz/actions/workflows/ci.yml"><img src="https://github.com/waldiez/wactorz/actions/workflows/ci.yml/badge.svg" alt="CI"/></a>
<a href="https://coveralls.io/github/waldiez/wactorz"><img src="https://coveralls.io/repos/github/waldiez/wactorz/badge.svg" alt="Coverage"/></a>
<a href="https://pypi.org/project/wactorz/"><img src="https://img.shields.io/pypi/v/wactorz.svg" alt="PyPI"/></a>
<a href="https://github.com/waldiez/wactorz/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-blue.svg" alt="License"/></a>
<a href="https://python.org"><img src="https://img.shields.io/badge/python-3.11%2B-blue.svg" alt="Python"/></a>
<a href="https://mosquitto.org"><img src="https://img.shields.io/badge/transport-MQTT-purple.svg" alt="MQTT"/></a>
<a href="https://github.com/waldiez/wactorz/blob/main/ha-addon/DOCS.md"><img src="https://img.shields.io/badge/Home%20Assistant-addon-41BDF5.svg" alt="Home Assistant"/></a>
<img src="https://img.shields.io/badge/status-beta-yellow.svg" alt="Status: beta"/>
</p>

---

Wactorz is a self-hosted runtime for AI that needs to do more than answer once.
Describe an automation in chat and its planner can write a Python agent, run it as
a supervised actor, and show you what it is doing in a live dashboard. Agents can
listen to sensors and MQTT topics, act through Home Assistant or other services,
keep state across restarts, and run on another machine when the job belongs closer
to the hardware.

Bring a hosted model from Anthropic, OpenAI, Gemini, Amazon Bedrock, or NVIDIA NIM, or keep model
inference local with Ollama. The runtime, agent state, dashboard, and MQTT control
plane remain on hardware you control.

https://github.com/user-attachments/assets/e832eed9-ba61-4872-8c20-5d0e8cfe14d5

---

## Who it is for

Wactorz is built first for **technical hobbyists and makers**: people connecting a
smart home, robot, camera, Raspberry Pi, or old laptop who are comfortable using a
terminal and editing a configuration file. It is also useful to **Python developers**
who want an extensible actor runtime instead of a one-shot agent script.

It is currently a beta, not a no-code consumer app or a multi-user hosted service.
Agents can execute generated Python, so use it on systems you control and review the
[security model](https://docs.waldiez.io/wactorz/guide/security.html) before exposing
it to a network.

## What you can build

- Persistent automations that react to sensor readings, schedules, and MQTT events.
- Home Assistant actions described in chat rather than hand-authored for every case.
- Robot and edge-device agents that run close to their cameras, microphones, or motors.
- Small groups of agents that keep state, restart independently, and move between nodes.
- Custom Python agents with REST, MCP, Discord, Telegram, or WhatsApp as an interface.

---

## Quick start

The most predictable first run uses Docker Compose. You need Git, Docker with the
Compose plugin, and an API key for your chosen model provider.

```bash
git clone --depth 1 https://github.com/waldiez/wactorz
cd wactorz
cp .env.template .env
```

`--depth 1` fetches the current version without the project's history, which is most
of a full clone's size; `git pull` still updates it, and `git fetch --unshallow` brings
the history in later if you want it.

Open `.env` and set at least these values:

```dotenv
MQTT_PASSWORD=choose-a-long-random-password
LLM_PROVIDER=anthropic
LLM_MODEL=claude-sonnet-4-6
LLM_API_KEY=your-key-here
```

Then start Wactorz:

```bash
docker compose --profile python up -d
```

Open the dashboard at [http://localhost:8888](http://localhost:8888). Follow the
logs with `docker compose logs -f wactorz-python` and stop everything with
`docker compose --profile python down`.

> [!IMPORTANT]
> Docker Compose publishes the dashboard to `127.0.0.1` and Wactorz agents execute
> code. **Set `API_KEY` before changing that binding or exposing it beyond loopback.**
> See [Security](#security) before deploying anywhere shared.

On Windows, use `Copy-Item .env.template .env` instead of `cp`. To install from
PyPI, use Ollama, or run inside Home Assistant, see the
[deployment guide](https://docs.waldiez.io/wactorz/guide/deployment.html). Repository
contributors should start with the
[development setup](https://docs.waldiez.io/wactorz/guide/development.html).

## Use it as a library

Bring an agent you already have — a trained model, a class with its own loop — and
Wactorz supervises it, restarts it, persists its state and shows it on the dashboard.
One decorator is enough:

```python
import wactorz

@wactorz.agent(subscribes="sensors/imu/#", publishes="anomalies/imu")
def detect(reading: dict) -> dict | None:
    return reading if MODEL.score(reading) > 4.0 else None

wactorz.run(agents=[detect], minimal=True)   # monitor + dashboard + your agent, no LLM needed
# or, inside a program that already has an event loop:  await wactorz.serve(agents=[detect], minimal=True)
```

Or name it in `WACTORZ_AGENTS=mypkg.agent:detect` for a normal `wactorz` start, or list it
as a `wactorz.agents` entry point in your package and name that package in `WACTORZ_EXTENSIONS`. `wactorz.pipeline(...)` groups several
such agents with a schedule and rules, wiring checked up front. The Home Assistant agents start only
when Home Assistant is configured. See [Using Wactorz as a library](https://docs.waldiez.io/wactorz/guide/library.html)
and [`examples/imu_anomaly/`](examples/imu_anomaly/README.md).

---

## Try an automation

Once the dashboard is connected to the services or devices named in a request, try:

```text
when a person is detected in my pc camera, open the office light
when the door opens, make reachy wakeup
when the light has been on for too long, send me a discord notification
```

---

## Architecture

```mermaid
flowchart LR
    User["User<br/>CLI, REST, Discord, Telegram, HA"] --> Main["MainActor<br/>intent routing"]

    Main --> Actuate["OneOffActuatorAgent<br/>direct service calls"]
    Main --> Planner["PlannerAgent<br/>pipeline planning"]
    Main --> HA["HomeAssistantAgent<br/>REST + WebSocket"]
    Main --> Chat["LLM reply<br/>streaming response"]

    Planner --> Dynamic["DynamicAgents<br/>LLM-generated runtime code"]
    Actuate --> Bus["MQTT broker"]
    HA --> Bus
    Dynamic --> Bus

    Bus --> Dashboard["Live dashboard<br/>agents, logs, cost, heartbeats"]
    Bus --> Remote["Remote nodes"]
    Bus --> External["Sensors, services, and IoT systems"]
```

---

## Interfaces

| Interface | How to use it |
|---|---|
| CLI | `python -m wactorz` |
| Live dashboard | `http://localhost:8888` |
| REST API | `python -m wactorz --interface rest` |
| Discord | `python -m wactorz --interface discord` |
| Telegram | `python -m wactorz --interface telegram` |
| WhatsApp | `python -m wactorz --interface whatsapp` |
| MCP server | `wactorz-mcp` |
| Home Assistant addon | One-click install inside the HA Supervisor |

---

## Choose a model

Set `LLM_PROVIDER`, `LLM_MODEL`, and `LLM_API_KEY` in `.env`. The generic key works
with every hosted provider, or you can use its provider-specific variable.

| Provider | `LLM_PROVIDER` | Example model | Provider-specific key |
|---|---|---|---|
| Anthropic | `anthropic` | `claude-sonnet-4-6` | `ANTHROPIC_API_KEY` |
| OpenAI | `openai` | `gpt-5.4-mini` | `OPENAI_API_KEY` |
| Google Gemini | `gemini` | `gemini-3.5-flash-lite` | `GEMINI_API_KEY` |
| NVIDIA NIM | `nim` | `meta/llama-3.3-70b-instruct` | `NIM_API_KEY` |
| Amazon Bedrock | `bedrock` | `global.amazon.ergo-1.0` | No key; AWS credentials and `BEDROCK_REGION` |
| Ollama | `ollama` | `llama3` | No key; configure `OLLAMA_URL` |

Wactorz logs the resolved provider and model at startup. Advanced setups can
[route different jobs to different models](https://docs.waldiez.io/wactorz/guide/architecture.html#per-call-site-overrides)
and use the [evaluation harness](https://github.com/waldiez/wactorz/blob/main/docs/evaluation.md)
before choosing them. Optional `LLM_TEMPERATURE`, `LLM_MAX_RETRIES`, and
`LLM_TIMEOUT_S` settings are described with every other setting in
[Configuration](https://docs.waldiez.io/wactorz/guide/configuration.html).

---

## Security

> Wactorz is under active development. The perimeter is closed by default; the
> remaining caveats below are about what an *authenticated* caller can do.

**What protects an install:**

- **The API and dashboard require a key.** Set `API_KEY` and every route, the WebSocket
  handshake, the Prometheus scrape, and the login flow are authenticated — constant-time
  comparison, session cookies that survive a restart, and sign-in throttling.
- **The server binds to `127.0.0.1`.** Reaching it from the network is deliberate: set
  `WACTORZ_BIND_HOST`, and startup refuses unless `API_KEY` is set too, or
  `WACTORZ_EXPOSED_OK=1` says the only way in is already authenticated. A key short
  enough to guess is warned about.
- **The broker requires credentials.** Anonymous MQTT is off, and remote nodes are given
  credentials rather than connecting openly.
- Origin and Host allow-lists guard the HTTP surface and the WebSocket handshake against
  cross-site requests and DNS rebinding.

**What to still assume:**

- **Agents execute code.** The planner generates and runs Python, and remote nodes run
  code delivered over MQTT. Anyone holding the API key or the broker credentials can run
  code on the host and on every connected node — treat both as root-equivalent, the same
  way you would an Ansible control node.
- Generated code is screened by a best-effort blocklist, **not a sandbox**.

**Deployment rules:**

- ✅ Set `API_KEY` before exposing anything beyond loopback.
- ✅ Prefer the **Home Assistant add-on**, which keeps the UI behind HA's ingress auth.
- ✅ Keep the broker on a network you control, with credentials set.
- ❌ **Do not** run it as a multi-user or multi-tenant service — there is one key, not
  per-user accounts, and no isolation between agents.
- If you reach it remotely, prefer a VPN or an authenticating reverse proxy over a bare
  port-forward, even with a key set.

More detail in [docs/security.md](https://github.com/waldiez/wactorz/blob/main/docs/security.md).
Found a security issue? Please see [SECURITY.md](https://github.com/waldiez/wactorz/blob/main/SECURITY.md)
rather than opening a public issue.

---

## Repository Map

| Path | What lives there |
|---|---|
| `wactorz/` | Python actor runtime, built-in agents, interfaces, monitoring, HA integration |
| `frontend/` | Vite + TypeScript card dashboard |
| `ha-addon/` | Home Assistant Supervisor addon |
| `docs/` | Markdown docs source |
| `infra/` | Mosquitto, Prometheus, nginx, and HA configs |
| `tests/` | Python test suite |

---

## Documentation

| Start here | For |
|---|---|
| [Installation](https://docs.waldiez.io/wactorz/guide/development.html) | Install with pip, configure, upgrade |
| [Windows](https://docs.waldiez.io/wactorz/guide/windows.html) | Windows and ARM64 setup |
| [Docker Hub](https://docs.waldiez.io/wactorz/guide/dockerhub.html) | Run from Docker without cloning the repo |
| [Architecture](https://docs.waldiez.io/wactorz/guide/architecture.html) | Actor system, supervision, MQTT flow |
| [Agents](https://docs.waldiez.io/wactorz/guide/agents.html) | Built-in agents, recipes, and dynamic agents |
| [Library](https://docs.waldiez.io/wactorz/guide/library.html) | Your own agents, pipelines and models, with examples |
| [Pipelines](https://docs.waldiez.io/wactorz/guide/pipelines.html) | Reactive automation patterns |
| [Remote nodes](https://docs.waldiez.io/wactorz/guide/remote-nodes.html) | Edge deployment over SSH |
| [Interfaces](https://docs.waldiez.io/wactorz/guide/interfaces.html) | CLI, REST, chat platforms, dashboard, MCP |
| [API reference](https://github.com/waldiez/wactorz/blob/main/docs/api.md) | REST endpoints and payloads |
| [Deployment](https://docs.waldiez.io/wactorz/guide/deployment.html) | Docker, Home Assistant add-on, environment setup |
| [Prometheus](https://docs.waldiez.io/wactorz/guide/prometheus.html) | Metrics and monitoring |
| [Security](https://docs.waldiez.io/wactorz/guide/security.html) | Auth, exposure, broker credentials, threat model |
| [Evaluation harness](https://github.com/waldiez/wactorz/blob/main/docs/evaluation.md) | Compare models per LLM call site |
| [Technical reference](https://github.com/waldiez/wactorz/blob/main/docs/reference.md) | Deeper internals |

---

## Contributors

<!-- ALL-CONTRIBUTORS-LIST:START - Do not remove or modify this section -->
<!-- prettier-ignore-start -->
<!-- markdownlint-disable -->
<table>
  <tbody>
    <tr>
      <td align="center" valign="top" width="14.28%">
        <a href="https://github.com/ounospanas">
          <img src="https://avatars.githubusercontent.com/u/29335277?v=4" width="100px;" alt="Panagiotis Kasnesis"/>
          <br /><sub><b>Panagiotis Kasnesis</b></sub>
        </a>
        <br />
        <a href="#projectManagement-ounospanas" title="Project Management">📆</a>
        <a href="https://github.com/waldiez/wactorz/commits?author=ounospanas" title="Code">💻</a>
      </td>
      <td align="center" valign="top" width="14.28%">
        <a href="https://github.com/lazToum">
          <img src="https://avatars.githubusercontent.com/u/4764837?v=4" width="100px;" alt="Lazaros Toumanidis"/>
          <br /><sub><b>Lazaros Toumanidis</b></sub>
        </a>
        <br />
        <a href="https://github.com/waldiez/wactorz/commits?author=lazToum" title="Code">💻</a>
        <a href="#design-lazToum" title="UI & Design">🎨</a>
      </td>
      <td align="center" valign="top" width="14.28%">
        <a href="https://github.com/hchris0">
          <img src="https://avatars.githubusercontent.com/u/23460824?v=4" width="100px;" alt="Chris"/>
          <br /><sub><b>Chris</b></sub>
        </a>
        <br />
        <a href="https://github.com/waldiez/wactorz/commits?author=hchris0" title="Code">💻</a>
        <a href="#userTesting-hchris0" title="User Testing">📓</a>
      </td>
      <td align="center" valign="top" width="14.28%">
        <a href="https://github.com/amaliacontiero">
          <img src="https://avatars.githubusercontent.com/u/29499343?v=4" width="100px;" alt="Amalia Contiero"/>
          <br /><sub><b>Amalia Contiero</b></sub>
        </a>
        <br />
        <a href="https://github.com/waldiez/wactorz/commits?author=amaliacontiero" title="Code">💻</a>
        <a href="#promotion-amaliacontiero" title="Promotion">📣</a>
      </td>
    </tr>
  </tbody>
</table>
<!-- markdownlint-restore -->
<!-- prettier-ignore-end -->
<!-- ALL-CONTRIBUTORS-LIST:END -->

Contributions of any kind are welcome. See [CONTRIBUTING.md](https://github.com/waldiez/wactorz/blob/main/CONTRIBUTING.md) to get started.

---

## Contributing

| What | How |
|---|---|
| Found a bug | [Open an issue](https://github.com/waldiez/wactorz/issues/new?template=bug_report.yml) |
| Found an accessibility barrier | [Tell us](https://github.com/waldiez/wactorz/issues/new?template=accessibility.yml); [ACCESSIBILITY.md](https://github.com/waldiez/wactorz/blob/main/ACCESSIBILITY.md) says what we aim for and what we know falls short |
| Have an idea | [Start a discussion](https://github.com/waldiez/wactorz/discussions) |
| Want to code | Fork, branch, and open a PR against `dev` (`main` is releases only) |
| Docs, tests, UI | Same drill, open a PR |
| New agent recipe | Add it in `wactorz/catalogue_agents/` and open a PR |
| Home Assistant | HA integrations and addon config PRs are very welcome |

Read [CONTRIBUTING.md](https://github.com/waldiez/wactorz/blob/main/CONTRIBUTING.md) for setup instructions, code style, and the PR process.

---

## License

[Apache 2.0](https://github.com/waldiez/wactorz/blob/main/LICENSE). Free to use, modify, and distribute.

---

## Paper

**[Wactorz: Self-Writing LLM Agents That Discover, Repair, and Migrate at the Edge](https://arxiv.org/abs/2611.29619)**
Panagiotis Kasnesis, Lazaros Toumanidis, Amalia Contiero Syropoulou, Christos Chatzigeorgiou
*Extended version of a paper accepted to the AAAI-27 Demonstrations Program.*

The paper covers the architecture, a recorded demo and the system's limitations. In the demo, one chat request builds a camera-to-lamp automation. A second agent with a deliberate bug repairs its own code, then live-migrates to a fresh Raspberry Pi, in under four minutes and for $0.13 of model usage. The paper also describes the Wiring view, using Wactorz as a library, model handling on nodes, and the security model.

If you use Wactorz in your research, please cite:

```bibtex
@misc{kasnesis2026wactorz,
  title         = {Wactorz: Self-Writing {LLM} Agents That Discover, Repair, and Migrate at the Edge},
  author        = {Kasnesis, Panagiotis and Toumanidis, Lazaros and Syropoulou, Amalia Contiero and Chatzigeorgiou, Christos},
  year          = {2026},
  eprint        = {2611.29619},
  archivePrefix = {arXiv},
  primaryClass  = {cs.AI},
  doi           = {10.48550/arXiv.2611.29619},
  url           = {https://arxiv.org/abs/2611.29619}
}
```
