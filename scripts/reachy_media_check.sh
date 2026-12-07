#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Probe both remote media tracks without a camera, microphone, or robot.
set -eu
work=$(mktemp -d)
port=$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
uri="ws://127.0.0.1:$port"
GST_DEBUG=1 RUST_LOG=warn gst-launch-1.0 -q webrtcsink name=tx run-signalling-server=true \
    signalling-server-host=127.0.0.1 signalling-server-port="$port" signaller::uri="$uri" video-caps=video/x-vp8 \
    videotestsrc is-live=true ! video/x-raw,width=160,height=120 ! tx. \
    audiotestsrc is-live=true ! tx. >"$work/producer.log" 2>&1 &
producer=$!
trap 'kill "$producer" 2>/dev/null || true; wait "$producer" 2>/dev/null || true; rm -rf "$work"' EXIT
# The server opens its port before the producer finishes discovering its codecs.
# Ask for its actual ID before starting the consumer.
peer=$(python3 - "$uri" <<'PY'
import json
import sys
import time

from websockets.sync.client import connect

deadline = time.monotonic() + 15
while time.monotonic() < deadline:
    try:
        with connect(sys.argv[1], open_timeout=1, close_timeout=1) as conn:
            conn.send('{"type":"list"}')
            while time.monotonic() < deadline:
                reply = json.loads(conn.recv(timeout=1))
                if reply.get("type") == "list":
                    if reply["producers"]:
                        print(reply["producers"][0]["id"])
                        sys.exit(0)
                    break
    except (OSError, TimeoutError):
        pass
    time.sleep(0.1)
sys.exit("No local WebRTC producer registered within 15 seconds.")
PY
)
# Both clients stay live while the test checks that decoded buffers arrived.
# Give each dynamic pad a typed sink before the queue (a queue accepts any pad).
GST_DEBUG=1 gst-launch-1.0 -q webrtcsrc name=rx \
    signaller::uri="$uri" signaller::producer-peer-id="$peer" \
    rx. ! video/x-raw ! queue ! videoconvert ! video/x-raw,format=RGB ! filesink sync=false buffer-mode=unbuffered location="$work/video" \
    rx. ! audio/x-raw ! queue ! audioconvert ! audio/x-raw,format=S16LE ! filesink sync=false buffer-mode=unbuffered location="$work/audio" \
    >"$work/consumer.log" 2>&1 &
consumer=$!
trap 'kill "$consumer" "$producer" 2>/dev/null || true; wait "$consumer" "$producer" 2>/dev/null || true; rm -rf "$work"' EXIT
for _ in $(seq 1 150); do
    if [ -s "$work/video" ] && [ -s "$work/audio" ]; then
        wc -c "$work/video" "$work/audio"
        exit 0
    fi
    kill -0 "$consumer" 2>/dev/null || break
    sleep 0.2
done
grep -Ei 'error|failed' "$work/consumer.log" | cut -c1-220 >&2 || true
echo "Missing decoded video or audio after local WebRTC negotiation." >&2
exit 1
