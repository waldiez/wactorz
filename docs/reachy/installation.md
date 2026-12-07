# Installation

[Getting started](getting-started.md) is the short path. This page covers the choices it
skips: which systems work, installing without cloning the repository, Linux preparation,
local speech recognition, and how to check an installation.

## Platform evidence

| Host | Evidence for the locked SDK 1.12.0 |
| --- | --- |
| Windows x64, CPython 3.13 | SDK mock daemon, recovery and local keyword recognition exercised. Robot microphones, cameras and speakers require the hardware checklist. |
| Debian trixie amd64, Python 3.13 | Ultra includes GStreamer, its Rust WebRTC plugin, ffmpeg and the SDK. Synthetic camera and microphone tracks negotiated and decoded in a container. |
| Home Assistant Ultra | Uses the same plugin and named robot settings. Validate LAN/ICE routing and the Supervisor-managed installation on the target host. |
| macOS | Upstream supplies media dependencies. A native Mac run is outstanding. Use Python 3.13 and the checks below. |
| Native Ubuntu, WSL and other VMs | Install the matching native libraries on the host. Pin the robot IP when multicast discovery cannot reach its LAN. Earlier Ubuntu observations used SDK 1.8.4. |

Record device and firmware evidence with the [hardware checklist](sdk-1.12-smoke-test.md).

| Robot | Connection | What you run |
| --- | --- | --- |
| Reachy Mini **Wireless** | Same Wi-Fi network as the computer | Nothing extra: the daemon runs on the robot. |
| Reachy Mini **Lite** | USB cable | `reachy-mini-daemon -p <serial_port>` on the computer, left running. |

Python: Wactorz and the robot SDK (pinned to `reachy-mini==1.12.0`) both need
Python 3.11 or newer. Prefer 3.13 for the robot.
SDK 1.12.0 declares the secure Starlette range for both pip and uv; no metadata
override is used. Linux also needs the native libraries below.

## Option A: from a clone, with the lock file (recommended)

This installs the exact locked versions. Both pip and uv use the SDK's published
secure Starlette requirements. The universal lock selects websockets 15 because
the SDK requires versions below 16, including for default locked installs without
Reachy. Installing with pip resolves only the requested extras and does not apply
the universal lock.

```bash
git clone --depth 1 https://github.com/waldiez/wactorz
cd wactorz
uv sync --python 3.13 --locked --extra anthropic --extra reachy
uv run --no-sync wactorz
```

Use the extra for your language-model provider in place of `anthropic`: `openai`,
`google` or `nim`. Ollama needs none. `.env` goes in the `wactorz` folder.

## Option B: from PyPI with pip

```bash
python -m venv .venv
```

Activate it (`.venv\Scripts\activate` on Windows, `source .venv/bin/activate` elsewhere),
then:

```bash
pip install 'wactorz[anthropic,reachy]'
wactorz
```

**Keep the virtual environment inside the folder that holds your `.env`.** An installed
Wactorz looks for `.env` starting from its own install location and walking up the
folders, not from the folder you start it in. A `.venv` inside your project folder puts
`.env` on that path.

## Adding Reachy to an existing Wactorz

Install the extra into the same environment and restart Wactorz once:

```bash
pip install 'wactorz[reachy]'
```

Without it, `@catalog spawn reachy-mini` installs the same packages on first use. That
works, takes a few minutes, and usually asks for one restart: the robot SDK needs an older
version of a library Wactorz has already loaded. Installing the extra first avoids both.

## Linux

The robot SDK compiles part of itself on Linux. On Debian or Ubuntu, install the build
tools and GStreamer first:

```bash
sudo apt install git ffmpeg libportaudio2 gstreamer1.0-tools gstreamer1.0-alsa \
  libssl-dev libgstreamer-plugins-bad1.0-dev python3-venv python3-dev build-essential pkg-config \
  libcairo2-dev libgirepository1.0-dev \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
  gstreamer1.0-nice gstreamer1.0-libav \
  gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gir1.2-gst-plugins-bad-1.0
```

Use CPython 3.13 on Linux. On 3.14, pip can successfully build and install the pinned
PyGObject 3.46.0 and SDK. Importing the GStreamer bindings then fails because
`gi.overrides` imports the removed `pkgutil.get_loader`. Recreate the environment
with `uv sync --python 3.13 --locked --extra reachy`. SDK 1.15.1 still specifies the
same upper bound. [Upstream dependency declaration](https://github.com/pollen-robotics/reachy_mini/blob/v1.15.1/pyproject.toml).

Check `gst-inspect-1.0 webrtcsrc` and `gst-inspect-1.0 webrtcsink`. The usual Debian
GStreamer packages supply `webrtcbin` but may lack these two elements. If missing,
build the SDK-recommended Rust plugin against the host's own GStreamer. The Ultra
build uses Rust 1.92.0, Debian trixie and the following pinned checkout. On a
native host with the prerequisites above and rustup installed:

```bash
rustup toolchain install 1.92.0
git clone --depth 1 --branch 0.14.5 https://github.com/GStreamer/gst-plugins-rs.git
cd gst-plugins-rs
test "$(git rev-parse HEAD)" = a18c320043bc340db037df4171a8a896a6ba5e1d
cargo +1.92.0 build --locked --release --no-default-features -p gst-plugin-webrtc
install -Dm755 target/release/libgstrswebrtc.so "$HOME/.local/lib/gstreamer-1.0/libgstrswebrtc.so"
export GST_PLUGIN_PATH="$HOME/.local/lib/gstreamer-1.0${GST_PLUGIN_PATH:+:$GST_PLUGIN_PATH}"
gst-inspect-1.0 webrtcsrc
gst-inspect-1.0 webrtcsink
```

On the Wireless device itself, Pollen also ships firmware-specific arm64 plugin builds. Use the firmware's copies on that device. [Upstream ARM release](https://github.com/pollen-robotics/reachy-mini-os/releases/tag/gst-plugins-rs-gstreamer-1.29.2).

Set `GST_PLUGIN_PATH` for the process that launches Wactorz. From the Wactorz checkout,
run `uv run --no-sync sh scripts/reachy_media_check.sh` with the Reachy extra installed to exercise local signaling and decode both test
tracks. Until the plugin is available the agent can fall back to motion and daemon
speech and explain failed microphone/camera commands. [Upstream GStreamer installation](https://huggingface.co/docs/reachy_mini/v1.12.0/SDK/gstreamer-installation).

## macOS validation

SDK 1.12.0 selects `gstreamer-bundle==1.28.3` outside Linux. The Wactorz lock
includes universal2 wheels for GStreamer and PocketSphinx on Python 3.13 and
separate Intel and Apple Silicon kinematics wheels. To check a specific Mac,
run from the feature checkout on the host:

```sh
sw_vers
uname -m
uv sync --python 3.13 --locked --extra reachy --extra reachy-wake
uv run --no-sync gst-inspect-1.0 webrtcsrc
uv run --no-sync gst-inspect-1.0 webrtcsink
uv run --no-sync python scripts/reachy_sim_check.py --recovery
uv run --no-sync sh scripts/reachy_media_check.sh
```

Record each command's result, then run the [hardware checklist](sdk-1.12-smoke-test.md#card-216-acceptance-run)
for the actual camera, microphone, speaker and robot. Native macOS results are outstanding.

## Docker and Home Assistant

Build the Ultra image from the feature checkout with
`docker build --build-arg FLAVOUR=ultra -t wactorz:reachy-v4 .`.
In the existing Wactorz deployment, select that image and supply
`REACHY_CONNECTION_MODE=network`, `REACHY_ROBOT_HOST` (the Wireless robot's
LAN address) and `REACHY_MEDIA_BACKEND=webrtc` to the app process. The Compose
app reads its existing environment file. Supply any Deepgram key through the
deployment's protected environment. Keep that file private and out of Git.
Container administrators can inspect its environment. Verify IP reachability
and the negotiated ICE path from the deployment. Broker/dashboard readiness
alone does not exercise the robot's media.

In the Ultra add-on, enter the robot address in `reachy_robot_host`. For hosted
voice input, enter the Deepgram key in the masked Supervisor field `deepgram_api_key`. Restart and spawn
`reachy-mini`. A fixed host avoids relying on multicast discovery.
The standard image and standard add-on retain their lightweight dependency sets.

## Optional extras

| Want | Install | Then set in `.env` |
| --- | --- | --- |
| Louder speech | `ffmpeg` on the computer running Wactorz: `winget install ffmpeg`, `brew install ffmpeg`, or `sudo apt install ffmpeg` | nothing; restart Wactorz |
| Voice input through Deepgram (default) | included in the `reachy` extra | `DEEPGRAM_API_KEY` |
| Voice input that never leaves the computer | `uv pip install faster-whisper` (or `pip install faster-whisper`) | `REACHY_STT_BACKEND=faster-whisper` |
| Voice input through OpenAI | the `openai` extra | `REACHY_STT_BACKEND=openai` and `OPENAI_API_KEY` |

The first local transcription downloads the Whisper model, which can take minutes and
several hundred megabytes. Do it once before a demonstration, not during one.

In an environment made by `uv sync`, a later `uv sync` removes packages that are not in
the lock, `faster-whisper` included. Install it again afterwards, or run
`uv sync --inexact` instead.

## The message broker

Wactorz needs an MQTT broker. From a clone, the bundled development broker runs in
Docker, listens only on this computer, and uses `MQTT_USERNAME` and `MQTT_PASSWORD`
from `.env`:

```bash
docker compose -f compose.dev.yaml up -d mosquitto
```

Any Mosquitto 2.x broker works instead: set `MQTT_HOST`, `MQTT_PORT`, `MQTT_USERNAME` and
`MQTT_PASSWORD` to match it.

## Checking the installation

Without a robot, the repository can run the agent against the SDK's simulated robot.
This checks that the agent and the SDK work together; it says nothing about motors,
audio or the camera:

```bash
uv run --no-sync python scripts/reachy_sim_check.py
```

Every line should say `PASS`. It needs port 8000 free for the duration of the run.

With the robot, spawn the agent and send `@reachy-mini health` (see
[Getting started](getting-started.md#6-add-reachy)).

## Updating

From a clone:

```bash
git pull
uv sync --python 3.13 --locked --extra anthropic --extra reachy
```

Then restart Wactorz. Reachy restarts with it.

## Restoring a saved recipe

Only recipes declaring `refresh_on_restore` refresh reviewed code. Instance settings,
placement, artifacts and state remain saved. If dependency pins change, restoration
stops for that agent and reports the reason in the server log; other agents still
restore. Send `@catalog spawn reachy-mini` for a fresh spawn through package approval.
Do not edit the registry to bypass approval. A repaired/untrusted recipe stays
untrusted and is never replaced with trusted code; review and recreate it manually
if it still requests an older SDK.
