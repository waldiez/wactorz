#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu

# Build the one client plugin required by the SDK. Both Ultra images use
# Debian trixie, so the resulting shared object uses the runtime's GStreamer ABI.
git clone --depth 1 --branch 0.14.5 https://github.com/GStreamer/gst-plugins-rs.git /tmp/gst-plugins-rs
cd /tmp/gst-plugins-rs
test "$(git rev-parse HEAD)" = a18c320043bc340db037df4171a8a896a6ba5e1d
cargo build --locked --release --no-default-features -p gst-plugin-webrtc
install -Dm755 target/release/libgstrswebrtc.so /opt/reachy/gst/libgstrswebrtc.so
GST_PLUGIN_PATH=/opt/reachy/gst gst-inspect-1.0 webrtcsrc >/dev/null
