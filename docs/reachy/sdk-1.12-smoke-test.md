# SDK 1.12 hardware smoke test

**Physical validation is pending.** Windows and Linux automated runs used the SDK
mock daemon. The Linux media test used generated video and a tone. An operator
with the intended robot and firmware must record the checks below. The [v4 acceptance record](v4-acceptance.md) lists the automated evidence and outstanding release gates.

Record the Wactorz commit, SDK version, operating system, Python version, Wireless/Lite
model, daemon version and connection/media backend. Use a clear table and keep an
operator at the controls. Check that `health` reports the expected configuration.

- [ ] **Connection:** start Wactorz, spawn `reachy-mini`, connect to the intended robot,
      and confirm initialization completes without repeated errors or unintended motion.
- [ ] **Movement:** test wake, look left/right, antenna motion, a gesture, and stop.
      Confirm controlled movement and that stop interrupts it.
- [ ] **Speech:** say a short phrase and a longer reply; check playback, volume and stop.
- [ ] **Microphone:** test push-to-talk and a short conversation. Check transcription,
      reply playback, stop-listening behavior and absence of microphone feedback loops.
      Confirm an administrative request is refused by the robot bridge; perform any
      actual administrative work only through the existing operator interface.
- [ ] **Camera/media:** capture a frame and, where supported, ask what Reachy sees.
      Check media recovery and an actionable refusal where the backend lacks media.
- [ ] **Recovery:** disconnect or power off the robot during an ordinary request,
      reconnect it, and confirm bounded failure messages and recovery without duplicate
      sessions, stuck speech, or continued motion after stop.
- [ ] **Restart:** restart the agent, then Wactorz. Confirm connection, saved settings,
      movement, speech and microphone behavior remain normal afterward.

Record pass/fail/not-supported for each item, with relevant logs and recovery steps.
An untested platform or missing media backend must remain documented as such. A failure
affecting claimed support blocks that hardware release; do not infer a pass from an
SDK import, fake-device test or CI result.

## Card 216 acceptance run

Use one robot with clear space, a stationary base, low speaker volume and an operator
within reach of its power switch. Stop at unexpected movement, repeated fault messages,
an overheated unit or loss of control. Run the SDK mock check first on each intended
host, including macOS and native Ubuntu, with
`uv run --no-sync python scripts/reachy_sim_check.py --recovery`.

| Check | Procedure | Pass observation |
| --- | --- | --- |
| Identity and route | Record OS, architecture, Python, SDK, firmware, model, host, backend and UTC time. Send `health` and take one photo. | Status names the intended robot. The frame changes when the operator covers and uncovers its camera. |
| Motion and competing commands | From neutral send `nod and dance`. Repeat with `nod or dance`. During a third sequence send a conflicting small turn, then `stop` through the per-verb MQTT channel. | The original two actions occur once in order. The ambiguous request leaves the robot still. The competing turn is refused and no later queued step starts after stop. Record the event receipts. |
| Push-to-talk and wake | With wake off, speak the phrase, then use `listen and ask Wactorz`. Enable the detector, say “Hey Reachy”, pause, and say “nod and dance”. Repeat ten times at a recorded distance. Try ten unrelated phrases. | Off produces no wake turn. Push-to-talk works. Record hits, misses, false activations and transcript. One wake produces at most one turn. Silence ends it. |
| Acoustic feedback and speech | Ask Reachy to say its wake phrase and a multi-sentence reply containing numbered endings. Listen for every ending. Interrupt synthesis and active playback separately with `be quiet`. | Playback cannot open a wake turn. No later sentence plays after stop. Log the voice, boost setting and any missing words. |
| Network and provider loss | With the robot stationary, temporarily remove the STT credential in a test deployment or select an unavailable local model. Restore the configuration. Stop the test daemon or briefly disconnect its LAN link, issue one small motion, then restore the link. | STT reports its prerequisite. The failed motion has a negative receipt, recovery has one owner, and its quiet neutral bring-up is followed by no replay of the failed motion. Keep live credentials out of evidence. |
| Performance and load | Start with an empty gesture cache and network unavailable. Measure time to `health` and one built-in nod. Restore network, run `list emotions` twice and repeat offline with the populated cache. On the host, record CPU, RSS, network latency and the daemon log at idle and under a bounded workload. | The agent starts without a gesture download. Recorded moves use the cache on repeat. Report cold/warm times separately. Correlate any control timeout with host and daemon timestamps before attributing it to firmware. |
| Ultra and macOS | On the target add-on set the robot host and masked Deepgram key, restart and verify ingress readiness, camera, microphone and speaker. On macOS use the native Python environment and allow OS microphone/camera access if prompted. Repeat media, wake and recovery checks. | Both directions of media reach the intended Wireless robot on the actual LAN. Record IPv4/IPv6, bridge/host routing and any ICE failure. Repeat on each architecture claimed. |

For a reproducible SDK-only failure, retain a minimal bounded command, hardware revision,
daemon and client versions, capture timestamps, motion receipt, fault codes and host-load
metrics. Redact network identifiers, credentials, transcripts and WebRTC session secrets.
Upstream attribution requires reproduction outside Wactorz.
