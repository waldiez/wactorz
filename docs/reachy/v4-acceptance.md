# Reachy Mini v4 acceptance record

**Decision for card 216:** ready for supervised hardware acceptance. Windows and Debian amd64 have software evidence. Production deployment still depends on the physical and platform checks below. The base is `93e7938c` on `origin/dev`. The SDK under test is `reachy-mini==1.12.0`. No physical robot, native Mac, ARM64 host or Home Assistant Supervisor took part.

## Acceptance matrix

| Requirement | Status | Evidence and remaining work |
| --- | --- | --- |
| A · Single and sequential intent, including repeated actions | Implemented and verified | “Nod and dance”, reversed order, repeated nod and a directional turn use deterministic local handlers. Chat, push-to-talk and conversation tests check ordered dispatch. Both SDK mock daemons returned completed steps. |
| A · Ambiguity, unsupported clauses, conflicts and asynchronous failure | Implemented and verified | The complete sequence is checked before motion. Alternatives, negation, overlong/unsupported sequences and conflicting stop instructions are refused. Foreground contention, stop during a sequence and a failed second step have negative receipts and preserve completed work. Mixed home/robot instructions continue to the planner. |
| A · Trusted catalogue integrity and intentional edits | Implemented and verified | Trusted compile, setup and execution failures keep reviewed code intact. Missing-package diagnostics survive. Existing explicit deployment, rollback, safety scan and untrusted repair paths have regression coverage. |
| B · Wake phrase, opt-in, push-to-talk and cloud boundary | Implemented and verified | PocketSphinx uses the bundled English model before activation. A match opens one bounded normal recognition turn. Default off, invalid setting, chat enable/disable, manual recording, failure and cancellation were tested. Synthesized positive and negative English samples exercised the real decoder. |
| B · Speaker feedback, room acoustics and audibility | Implemented, pending physical validation | Playback preempts the detector, waits for mic release and discards buffered input. Tests cover a late positive during preemption. Measure false wakes, missed wakes, first-word capture and feedback using the intended speaker and microphone. |
| B · Speech duration, interruption and provider failures | Implemented and verified | Missing/early boundary metadata can end a wait before the MP3 ends. Duration now includes encoded audio. Playback ownership spans overlapping calls. Stop invalidates speech already preparing or queued. Empty clips, stalled services, failed transcription and network recovery have explicit failure paths. Hosted provider quality and speaker timing need a live trial. |
| C · Linux WebRTC prerequisites and reproducible native build | Implemented and verified | Debian's ordinary GStreamer elements were insufficient. The pinned Rust plugin builds from the source commit with its Cargo lock. Both final Linux Ultra runtimes loaded both elements and decoded synthetic audio and video. Native setup steps are in [installation](installation.md#linux). |
| C · Linux CPython 3.14 | Blocked by an external dependency or unavailable environment | SDK 1.12.0 and PyGObject 3.46.0 install. Importing GI's repository then fails on the removed `pkgutil.get_loader`. The actor explains how to select 3.13. SDK 1.15.1 retains the dependency cap. No dependency override or monkey patch is shipped. |
| D · Docker Ultra, robot host, credentials and ordinary deployments | Implemented and verified | App Ultra carries the SDK, ffmpeg, decoder and WebRTC elements. App readiness, non-root process, default-image dependency isolation, both add-on schemas and environment export were tested. Credentials use protected deployment configuration. A generic environment editor would grant control of unrelated process settings. |
| D · Home Assistant Ultra and actual Supervisor installation | Implemented, pending physical validation | A local feature wheel installed into the pinned HA base. The native add-on entrypoint started the embedded broker and both HTTP servers. The option reader preserves existing settings when blank. Real Supervisor ingress, secrets UI, LAN media and ARM64 installation still require target-system acceptance. |
| E · Load, motor ownership, failures, retries and stale commands | Implemented and verified | Blocking SDK calls run on workers. Every SDK motor call checks the stop generation before submission from its worker. Repeated cancellation retains the lease until the SDK worker returns. Foreground motion, idle motion and reconnect coordinate access. Recovery uses one task with capped backoff and restores the old control handle on failed replacement. The mock robot recovered under CPU contention without replay. |
| E · Root cause of field motor disconnects under load | Implemented, pending physical validation | The application-level races and event-loop work are addressed. No SDK-only firmware fault was demonstrated. A matched real-daemon trace, fault codes and host metrics are required for an upstream report. |
| F · Cold start, cached gestures, offline behavior and startup logs | Implemented and verified | Startup never constructs RecordedMoves on the catalogue path. First use shares one background load. Offline failure can be retried explicitly. Built-in motion and startup run offline. Disconnected startup and unavailable media get separate diagnostics. The SDK USB probe remains diagnostic for Lite. Real-broker tests exercised clean starts and broker loss. The historical MQTT warning has no captured message or reproducible failure; retain its text and timestamp if it recurs. |
| G · Windows and Linux integration software | Implemented and verified | Native Windows x64 and Debian amd64 containers ran the installed SDK, catalogue and recovery tests on Python 3.13. Debian also exercised the real media plugin. |
| G · macOS, native Ubuntu, ARM and real devices | Blocked by an external dependency or unavailable environment | Use the [platform and hardware checklist](sdk-1.12-smoke-test.md#card-216-acceptance-run) with the actual deployment and record versions. No native macOS, Ubuntu host with a robot or ARM machine was available. |
| H · On-device architecture evaluation | Implemented and verified | The [on-device proposal](architecture.md#running-on-the-robot) documents the CM4, OS and SDK app lifecycle, dependency evidence, measured desktop footprint, MQTT permissions, inference placement, updates and rollback. |
| H · Supported on-device runtime | Blocked by an external dependency or unavailable environment | The SDK app owns one supplied robot handle in a shared firmware environment. The existing Wactorz actor owns its own client. A minimal fixed-command adapter needs a firmware-matched environment and a supervised Wireless robot to validate lifecycle, memory and thermal behavior. |
| I · Optional SDK tests, broader regressions and physical handoff | Implemented and verified | The two real-SDK contract tests and the recorded-move accessor test ran with the SDK installed. The suites below cover malformed input, missing optional packages, cancellation, connection loss, backwards compatibility and both deployment paths. The dedicated manual checklist defines observable pass criteria. |

## Root causes and fixes

| Observation | Cause found in Wactorz or its dependencies | Change |
| --- | --- | --- |
| A second gesture disappeared | A substring match returned one robot command and replaced the entire utterance. The existing mixed-domain guard only recognized joiners next to home-automation terms. | Validate every motion clause before dispatch. Await each step and return the completed sequence or the first failed action. |
| A trusted recipe could change after failure | The dynamic runtime protected a missing module during setup, but other setup, compile and execution errors could still invoke automatic repair. | Check trust at each automatic repair entry point. Keep explicit, safety-checked deployment and rollback available. |
| A speech reply could end early | Edge boundary events describe spoken words. Missing events and trailing audio made the estimated duration shorter than the encoded clip. Concurrent playback or a queued synthesis could also interrupt or restart speech. | Use encoded MP3 duration as a lower bound. Keep a single playback owner and invalidate pending speech on stop. |
| Control could stall or issue a late target | Blocking SDK calls occupied the event loop. Canceling a waiter did not necessarily stop its worker. A stop could land during a position read before the next SDK target was submitted. | Run blocking IO on workers, retain motion ownership through cancellation and check the stop generation at SDK submission. Recover without replay. Physical motor-link failures still need a daemon trace. |
| First start depended on network access | Constructing the optional RecordedMoves library during setup could fetch a dataset before built-in commands became available. | Load it on first use in a shared worker. A user can prewarm the cache explicitly and retry after a failed download. |
| Linux could move without camera or microphone | Base plugins supplied the low-level WebRTC element but lacked the source and sink the SDK loads. On CPython 3.14 its pinned GI bindings also fail at import. | Bundle both elements in Ultra, document a pinned native build and give a tested Python 3.13 recovery path. |

## Verification

From the feature checkout, install the locked Python environment with
`uv sync --python 3.13 --locked --extra dev --extra docs --extra all --extra vision --extra reachy --extra reachy-wake`.
Activate it before running the commands below. On PowerShell, pass the Reachy test glob
to pytest as `(Get-ChildItem tests/test_reachy*.py).FullName`. The full suite uses temporary state. Where the host exports incomplete Git configuration, run the tests with `GIT_CONFIG_COUNT=0` in the test process. Separate runs overlap in coverage.

| Check | Reproduction and observation |
| --- | --- |
| Windows backend | `python -m pytest -q -rs --tb=short`. 12,706 passed, 214 skipped, 145 subtests passed and zero failures (533.93 s). Of the skips, 97 require real brokers, namespace or soak settings, 103 are platform/permissions specific and 14 need other optional packages (Torch, AG2 or Playwright). The full run includes the stop-during-position-read regression and all ten wake checks. |
| Reachy, trust and packaging | `python -m pytest -q tests/test_reachy*.py tests/test_dynamic_agent_self_repair.py tests/test_addon_reachy_options.py tests/test_addon_unprivileged.py tests/test_image_flavours.py`. Final Windows run 1,148 passed, 14 Linux-only checks skipped and 92 subtests passed. Final Linux run 1,162 passed and 92 subtests passed. These include stop during a position read, repeated cancellation and all ten wake checks. |
| Linux platform paths | Run the 23 test files that contained platform or permission skips in the Windows suite, on Debian amd64 with the same checkout. They passed all 843 tests, including the add-on shell, filesystem permissions, symlinks, Unix sockets and local-node startup. |
| SDK and load | `python scripts/reachy_sim_check.py --recovery`. Windows, Linux and Linux with a one-CPU quota shared with a busy process each passed 16/16. For the load trial run `yes >/dev/null` in the disposable simulator container while the test runs. No physical devices or ports are mapped into it. |
| Frontend | From `frontend/`, `bun run test` and `bun run lint`. 2,740 tests passed in 144 files. TypeScript, Prettier, ESLint and Markdown lint passed. |
| App images | Build `docker build --build-arg FLAVOUR=ultra -t wactorz:reachy-v4 .` and repeat for `default`. Run `scripts/image-smoke.sh IMAGE BROKER_IMAGE` using the Mosquitto reference in `compose.yaml`. Both servers were ready in two seconds in both images. Runtime UID was 1000, and the default image lacked both the SDK and decoder. |
| HA image | Build the Ultra Dockerfile with the matching amd64 base from `ha-addon/bases/Dockerfile`. For this local test the release Git requirement was replaced only in the build fixture by the wheel from `python -m hatchling build -t wheel`, with the same extras. Start it with an ephemeral `/data` and `options.json` containing `mosquitto_embedded=true` and a test hostname. Both `/health` and `/ready` on ports 8000 and 8888 returned HTTP 200 after five seconds in the rebuilt add-on. Its Supervisor API was unavailable in this isolated test. |
| Media | Mount `scripts/reachy_media_check.sh` into each image, start `sh` as its entrypoint and use a private bridge created with `docker network create --internal`. A TCP-only startup probe raced producer registration. The revised check waits for a registered producer ID. Three consecutive sessions in each image decoded both tracks. On app Ultra these produced 691,200–806,400 video bytes and 38,400–44,160 audio bytes. On rebuilt HA Ultra the corresponding ranges were 633,600–691,200 and 36,480–38,400. Both images passed `pip check`. |
| Quality and security | Ruff lint/format, basedpyright, source licenses, full docs build and clean comparison passed. Public types scored 100.00%, with 6,965 known symbols. ShellCheck and Hadolint passed. `uv audit --locked --preview-features audit-command` found no known vulnerability or adverse project status across 255 packages. Gitleaks found no secrets in the tracked tree. See the image findings below. |
| Broker | `make test-broker` runs the plain and namespaced access-list configurations. On this Windows host the fixture ran the same test files in a Linux test container beside three isolated Mosquitto instances. Plain broker: 93 passed, 4 skipped (three namespace-only assertions and the opt-in soak). Namespaced broker: 96 passed, 1 skipped (soak). Running `make soak DURATION=300` through the same fixture passed separately (306.57 s including setup and teardown). |

### Image vulnerability scans

The repository's Trivy gate checks fixable High and Critical vulnerabilities using
its existing ignore file. App Ultra passed both an image-archive scan and a scan of
the installed root filesystem. For Home Assistant Ultra the full, read-only filesystem
scan reported 23 High findings in `/usr/bin/tempio`, 11 for its embedded
`golang.org/x/crypto` and 12 for its Go standard library. The binary's SHA-256
matched the pinned Home Assistant base. No Critical findings or fixable High/Critical
findings in the OS or Python packages were reported. The add-on release workflow
already excludes this one base-supplied init helper. A repeat with that exact exclusion returned zero findings. Track it until the base image
supplies a rebuilt binary. The local archive scan for this much larger image timed
out, so its installed filesystem was scanned directly.

Reproduce with `make image-scan IMAGE=<local-image>`. To reproduce the existing
add-on release policy, also set `SCAN_ARGS="--skip-files /usr/bin/tempio"`. Run without
that option to retain the upstream findings. No exceptions were added for this feature.

## Draft upstream report: Linux SDK media import fails on CPython 3.14

In a disposable `python:3.14-slim` Debian container with `build-essential`,
`pkg-config`, `libcairo2-dev`, `libgirepository1.0-dev` and
`gir1.2-gstreamer-1.0` installed, run:

```sh
python -m pip install 'reachy-mini==1.12.0'
python -c "import gi; gi.require_version('Gst', '1.0'); from gi.repository import Gst; Gst.init(None)"
```

Expected: after a successful install, the SDK can import and initialize its GStreamer dependencies. Observed: the install finishes, but GI 3.46.0 raises `ImportError: cannot import name 'get_loader' from 'pkgutil'` in `gi/overrides/__init__.py`. The same import works in the Python 3.13 Ultra runtime. The actor's startup probe was also exercised against the real failing binding and gives the 3.13 installation command. This isolates an upstream Python dependency failure without a robot. Field motor disconnections remain a separate, unconfirmed issue.

## Measurements and interpretation

| Measurement | Result | Interpretation |
| --- | --- | --- |
| One built-in nod, SDK mock on Windows | 2.627 s before removal of duplicate waits, 1.229 s in the final run | The pinned SDK already waits for each target task. Removing the second wait preserves target durations and travel limits. |
| “Nod and dance”, SDK mock | 3.082 s Windows, 3.086 s Linux, 3.098 s under one-CPU contention | The simulator requires a receipt listing both completed actions. |
| Automatic recovery after mock daemon restart | 4 s Windows, 2 s Linux, 2 s in the CPU-limited Linux run | These are single-run observations. Wireless firmware, LAN congestion and actual motor loads can differ. |
| Offline setup | 6.385 s Windows, 3.149 s Linux, 3.855 s under CPU contention | Built-in commands bypass the optional gesture dataset. The reported historical 30 s cost was not reproduced as a controlled cold-network benchmark. |
| Decoder | An offline Windows synthesized “hey reach ee” matched and “it is time for lunch” did not. The 30 s silent-input CPU sample took 0.266 s. | Two synthetic clips cannot establish a false-accept rate or an operating distance. Record these on the deployed robot. |

## Changed files and ownership

- The trusted-program policy and lifecycle regressions live in `wactorz/agents/dynamic/agent.py` and `tests/test_dynamic_agent_self_repair.py`.
- The robot catalogue routes commands and owns the SDK, motion, media and recovery. The optional decoder is in `wactorz/catalogue_agents/reachy_wake.py`. Its dependency is isolated in `pyproject.toml` and `uv.lock`.
- The app and add-on Ultra Dockerfiles use `ha-addon/wactorz-ultra/build-webrtc.sh`. The add-on configuration and shared startup script export two named options. `scripts/image-smoke.sh`, `scripts/reachy_media_check.sh` and `scripts/reachy_sim_check.py` exercise the product and media paths. `Makefile` includes the new shell scripts in linting.
- The Reachy compound-request, conversation, emotion, media, safety and wake tests cover the agent changes. The add-on option, unprivileged runtime and image-flavour tests cover packaging. `git diff --name-status origin/dev...HEAD` gives the complete manifest including docs, changelog and generated catalogue HTML.

### Local commits

| Commit | Change |
| --- | --- |
| `f8787053` | Protect trusted catalogue programs throughout the agent lifecycle. |
| `ac2dd364` | Coordinate robot motion, voice activation, optional gestures and recovery. |
| `3d738d12` | Package the native media plugin and configure Docker and Home Assistant Ultra. |
| `82735b3c` | Invalidate SDK targets when a stop arrives during an in-flight operation. |
| `0f742b92` | Wait for the producer to register before running the media probe. |

The subsequent documentation commit contains this record, installation instructions,
changelog and manual acceptance tests. Run `git log --reverse --oneline origin/dev..HEAD`
for the complete local history.

## Proposed Trello update

Implemented compound motion, trusted-agent repair protection, local opt-in wake activation, playback timing and cancellation, lazy gesture loading and Linux media support on the feature branch. Windows and Linux mock-daemon recovery passed, including a CPU-contention trial. Both amd64 Ultra runtimes decoded synthetic video and audio. The remaining release gates are supervised Wireless/Lite testing, live speech services, real room acoustics and LAN media, native macOS/Ubuntu/ARM and a real Home Assistant Supervisor. CPython 3.13 is the verified Linux path. The Home Assistant base still embeds the tempio binary flagged by the unfiltered scan. The CM4 proposal identifies the SDK lifecycle and resource checks required before an on-device release.
