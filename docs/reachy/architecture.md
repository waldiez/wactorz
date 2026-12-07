# Architecture

How a spoken sentence becomes robot behaviour, and which code does each part. For how to
change it, see the [Developer guide](developer-guide.md).

## The pieces

```text
 ┌──────────── computer running Wactorz ─────────────────────────────────────────────┐
 │                                                                                    │
 │  Dashboard (browser) ──WebSocket──► monitor server ──► main agent ──► other agents │
 │                                        │                  ▲   │       (HA, planner,│
 │                                        │ @reachy-mini      │   │        catalogue…) │
 │                                        ▼                  │   ▼                    │
 │  MQTT broker ◄──custom/reachy/*──► reachy-mini agent ─────┘  LLM provider (cloud   │
 │  (Mosquitto)                        (catalogue program)       or Ollama)           │
 │                                        │                                           │
 │                         reachy_mini SDK (Pollen Robotics, pinned 1.12.0)             │
 └────────────────────────────────────────┼───────────────────────────────────────────┘
                     HTTP + WebSocket (motion, status, logs) │ WebRTC (camera, mic, speaker)
                                         ▼
                      Reachy Mini daemon (on the Wireless robot, or on the
                      computer for a Lite) ──► motors, camera, mic array, speaker

 Cloud services used by the agent:  Microsoft Edge TTS (speech out, always)
                                    Deepgram or OpenAI (speech in, if selected)
```

- **Wactorz** is required. It supervises the agent, runs the broker connection, hosts the
  dashboard, routes questions to the main agent and the language model, and owns Home
  Assistant access.
- **`reachy-mini`** is a *catalogue agent*: a Python program stored as a string
  (`AGENT_CODE`) and run inside a Wactorz `DynamicAgent` when someone sends
  `@catalog spawn reachy-mini`. It is restored automatically after a restart.
- **The SDK** (`reachy_mini`, by Pollen Robotics) is a dependency, not part of this
  repository. The agent talks to it only through the `ReachyMini` object.
- **The daemon** is Pollen's server that drives the hardware. It runs on a Wireless robot,
  or on the computer for a Lite (`reachy-mini-daemon -p <port>`).

## The voice pipeline

```text
 Visitor speaks
   │
   ▼ WebRTC microphone stream (16 kHz), read in a worker thread
 Voice activity detection: reachy_vad.capture_utterance()
   │  WebRTC VAD + loudness floor; pre-roll so the first syllable is kept;
   │  rejects short mechanical clicks; ends the turn after silence_s
   │  (streaming: frames are also sent live to Deepgram as they arrive)
   ▼
 Speech recognition: reachy_stt
   │  Deepgram streaming result, or a prerecorded fallback on the same audio;
   │  or local faster-whisper / whisper; or OpenAI.
   │  Low-confidence or wrong-language results are retried or discarded silently.
   ▼
 Transcript shown in chat under Reachy
   │
   ├─ a stop phrase ("goodbye")  → session ends
   ├─ a speech request ("say X loudly") → spoken directly
   ├─ an embodied request ("nod", "what do you see") → robot command, no LLM
   └─ anything else → _bridge_to_main(): send_to("main", {_via_interface: True, …})
                        main classifies, may delegate to agents / Home Assistant,
                        answers text; may return a validated gesture action
   ▼
 Reply shown in chat, then spoken
   │  sanitised for speech (no emoji, links, entity ids), split into sentences;
   │  each sentence synthesised by edge-tts while the previous one plays
   ▼
 Robot speaker (daemon /api/media/play_sound) ── optional speech-matched motion
   │
   ▼
 Listen again (after cooldown_s), until a stop phrase, inactivity or errors
```

An optional PocketSphinx worker checks the SDK microphone locally. It releases capture before playback, conversation, push-to-talk and reconnect. A wake match opens a single bounded conversation turn.

Push-to-talk (`ask_voice`) is the same path with a fixed-length recording instead of
voice-activity detection and a single turn.

Main treats this bridge as restricted input. A reviewed robot program is not proof
that its text came from an authenticated operator: it also accepts actor tasks and
MQTT commands, and a microphone does not authenticate a person. Conversation, everyday
device control and bounded delegation remain available. Administrative commands,
plan approval, executable spawning/deletion and unrestricted delegation require the
existing operator entry points. `_via_interface` and source metadata describe the
turn; they cannot grant those privileges.

Typed chat enters at `handle_task()`. Fixed phrases map straight to commands. Ordered motion clauses such as “nod and dance” are validated in full and dispatched locally. Other robot
or home requests go to a small LLM planner (`_nl_to_commands`) that emits a JSON list of
commands, and everything else takes the same `_bridge_to_main()` route.

## Commands and state

Every command, whatever its source, goes through one dispatcher, `_dispatch(agent, cmd,
payload)`. Sources:

| Source | Entry |
| --- | --- |
| Dashboard chat, other agents (`send_to`) | `handle_task()` |
| MQTT `custom/reachy/cmd` and `custom/reachy/cmd/<verb>` | subscriptions made in `setup()` |
| Reactive bindings (`bind`) | a subscription per bound topic, persisted |
| Voice conversation | `_conversation_loop()` |

Each command publishes its outcome on `custom/reachy/events` (and
`custom/reachy/cmd_result/<id>` when the payload has an `id`). `process()` republishes
`custom/reachy/state` every 5 seconds (retained). Runtime configuration arrives on
`custom/reachy/config`.

## Concurrency model

- Everything runs on Wactorz's single asyncio event loop. **Every blocking SDK call** goes
  through a worker (`_do()` or the cancellation-aware `_motor_io()`), because a blocking call on the loop
  would stall every agent in the process, MQTT keep-alive included.
- Microphone capture and VAD run in a worker thread with a `threading.Event` for
  cancellation (`_conversation_blocking_worker`).
- A foreground command owns its complete motion sequence. A competing command gets a
  busy response. The motion lock serializes interpolated moves and ambient motion yields
  to foreground control. A stop advances the motion generation immediately. Each motor
  worker checks it before submitting a target, including after an earlier position read.
  A canceled request keeps its ownership until its in-flight SDK worker finishes.
- Background tasks (ambient life, attract beats, motor-link recovery, motor-fault log
  watch, the conversation loop) are started with `agent.run_in_background()`, which ties
  them to the agent's lifetime, and are cancelled in `cleanup()`.
- At most one conversation session exists at a time; starting a second is refused.
- The recipe's `task_timeout_s` applies on main and on nodes. Reachy uses 140 seconds;
  dynamic agents without an override keep the 60-second default.

## Connection and recovery

- `setup()` never raises for a missing robot: the agent stays alive "disconnected",
  answers help and Home Assistant requests, and retries the motor link in the background.
- `_open_robot()` tries an ordered list of connection attempts built from
  `connection_mode`, `robot_host` and `media_backend`. If the robot is reachable but this
  computer cannot build the WebRTC media link (Linux without `gst-plugins-rs`), it
  connects without media and refuses camera/microphone commands with an explanation.
- A motor-link failure (`Lost connection with the server`, task timeouts) marks the link
  down and starts `_motion_reconnect_loop()`, which waits for speech to end, tries a fast
  control-socket-only reconnect, then a full reconnect, with exponential backoff up to
  30 seconds. Recovery never replays the failed movement.
- A dropped WebRTC link during speech or listening triggers one full reconnect, at most
  every 15 seconds.

## Shutdown

`cleanup()` cancels ambient motion and recovery tasks, stops any conversation (which
cancels its capture thread through its event), closes the SDK handle, and saves reactive
bindings. It deliberately does not send the robot to sleep: doing so disables the motors
and the daemon may drop the next connection.

## Where the code is

| File | Responsibility |
| --- | --- |
| `wactorz/catalogue_agents/reachy_mini_agent.py` | The whole agent program (`AGENT_CODE`): connection, commands, speech, voice sessions, ambient motion, help. |
| `wactorz/catalogue_agents/reachy_stt.py` | Speech-recognition backends, configuration and the preflight check. |
| `wactorz/catalogue_agents/reachy_vad.py` | Microphone capture with voice-activity detection. |
| `wactorz/catalogue_agents/reachy_wake.py` | Optional PocketSphinx wake-phrase decoder and preemptible microphone capture. |
| `wactorz/agents/catalog_agent.py` | The `reachy-mini` catalogue entry: install list, docs, input schema, task timeout. |
| `wactorz/agents/main/` | Main agent; handles `_via_interface` requests from Reachy. |
| `scripts/reachy_sim_check.py` | Runs the agent against the SDK's simulated robot. |
| `tests/test_reachy_*.py` | Hardware-free tests (fakes for the SDK, network and speech services). |

## Running on the robot

The Wireless platform has a Wi-Fi Raspberry Pi Compute Module 4 with 4 GB RAM and
16 GB flash. Lite uses a USB-connected host for its daemon. Pollen's Wireless
firmware uses a custom Raspberry Pi OS image. Its daemon launches one managed app
at a time in a shared Python environment. The app receives the existing SDK handle and a stop event.
Wactorz's current catalogue actor opens, recovers and closes its own handle. Putting
that actor in the shared environment would give two components ownership of the
same connection and expose installed apps to package changes.
[Hardware datasheet](https://huggingface.co/docs/reachy_mini/v1.12.0/platforms/reachy_mini/hardware), [Wireless OS build](https://github.com/pollen-robotics/reachy-mini-os) and [daemon app lifecycle](https://huggingface.co/docs/reachy_mini/v1.12.0/SDK/apps).

The tested deployment keeps Wactorz on a separate host. For an on-device trial,
use a reviewed SDK app that accepts the supplied handle and its stop event.
Give it a per-device MQTT identity with certificate verification, access only to
the robot's command and reply topics, bounded non-retained commands, expiry and
duplicate detection. End capture and motion on stop or disconnect. Keep the existing
Wactorz node's remote inference model. Exclude package installation, arbitrary
program execution, dashboard, database and ML model weights from the device app.
Keep provider keys on the host. A device app that forwards microphone frames
requires a separately authorized transport and retention policy.

A Windows x64 Python 3.13 process measured 103.3 MiB RSS after importing the
Wactorz node, 126.2 MiB after the SDK, and 152.9 MiB after initializing the
English wake decoder. Feeding 30 seconds of silent 16 kHz PCM in 20 ms frames
used 0.266 seconds of process CPU. These measurements cover imports and a decoder
microbenchmark only. Firmware services, WebRTC, live capture and ARM performance
need an instrumented CM4. The full Ultra images also carry vision inference
dependencies a thin device app would never use.

Before deploying a device app, record the firmware image, `/etc/os-release`,
`uname -m`, Python ABI, disk space and the versions already in
`/venvs/apps_venv/`. Resolve the adapter in a disposable copy against the
firmware's SDK. The lock lists a pure-Python MQTT wheel and CPython-compatible
arm64 wheels for PocketSphinx, ONNX Runtime and the native kinematics library.
PyGObject 3.46.0 needs native libraries and a source build on this platform.
Confirm the device ABI and installed GI libraries before changing the shared environment. Measure daemon and app RSS, CPU, temperature, free flash, frame drops
and stop latency during a timed session with `pidstat` or `/proc`. Exercise broker
loss, credential rotation and daemon stop. Install a versioned local candidate,
revert to the previous package and verify another vendor app still starts. A
firmware-matched environment and a supervised Wireless robot are outstanding.
