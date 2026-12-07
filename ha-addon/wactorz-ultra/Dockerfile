ARG BUILD_FROM=ghcr.io/home-assistant/aarch64-base-debian:trixie
FROM rust:1.92-trixie@sha256:f58923369ba295ae1f60bc49d03f2c955a5c93a0b7d49acfb2b2a65bebaf350d AS reachy-webrtc
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgstreamer-plugins-bad1.0-dev gstreamer1.0-tools \
    && rm -rf /var/lib/apt/lists/*
COPY build-webrtc.sh /tmp/build-webrtc.sh
RUN sh /tmp/build-webrtc.sh

FROM $BUILD_FROM

ENV PYTHONUNBUFFERED=1
ENV DEBIAN_FRONTEND="noninteractive"
ENV DEBCONF_NONINTERACTIVE_SEEN=true
ENV PIP_BREAK_SYSTEM_PACKAGES=1

# Unpinned on purpose: a pinned Debian version stops resolving once a security
# update replaces it. The upgrade brings in Debian's security updates since the
# base was published; a release build takes no cache, so it runs fresh each time.
# hadolint ignore=DL3008
RUN apt-get update && apt-get -y upgrade --no-install-recommends \
    && apt-get install -y --no-install-recommends \
    curl git jq gcc linux-libc-dev libffi-dev libssl-dev python3-pip python3-dev python3-venv locales \
    gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
    gstreamer1.0-nice gstreamer1.0-libav gstreamer1.0-alsa libportaudio2 ffmpeg \
    gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gir1.2-gst-plugins-bad-1.0 \
    pkg-config libcairo2-dev libgirepository1.0-dev \
    mosquitto mosquitto-clients build-essential cmake libjpeg62-turbo-dev libpng-dev libopenblas-dev \
    libgl1 libglib2.0-0 libsm6 libxext6 libxrender1 libxcb1 libx11-6 libgomp1 \
    && sed -i -e 's/# en_US.UTF-8 UTF-8/en_US.UTF-8 UTF-8/' /etc/locale.gen \
    && locale-gen en_US.UTF-8 \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

COPY --from=reachy-webrtc /opt/reachy/gst /opt/reachy/gst
ENV GST_PLUGIN_PATH=/opt/reachy/gst
RUN gst-inspect-1.0 webrtcsrc >/dev/null && gst-inspect-1.0 webrtcsink >/dev/null

ENV LANG=en_US.UTF-8 \
    LANGUAGE=en_US.UTF-8 \
    LC_ALL=en_US.UTF-8 \
    LC_CTYPE=en_US.UTF-8 \
    TZ=Etc/UTC

# Python packages live in a virtual environment, not the system interpreter.
# The -dev packages above pull in Debian's own Python packages, and pip cannot
# upgrade one of those in place (it has no record of its files), so any install
# that needs a newer version of one fails. It is first on PATH, so `wactorz`,
# `python3` and `pip3` (the installer agent's `sys.executable -m pip` too) all
# resolve here.
# The user Wactorz runs as. run.sh starts as root, for what needs it, and hands
# over to this one.
RUN groupadd --system --gid 1000 wactorz \
    && useradd --system --uid 1000 --gid wactorz --no-create-home \
        --home-dir /data/state/home --shell /usr/sbin/nologin wactorz

# The user the sandbox node runs as, when sandbox_node is on: code the model
# writes runs there, and none of the add-on's data is open to it.
RUN groupadd --system --gid 1001 wactorz-sandbox \
    && useradd --system --uid 1001 --gid wactorz-sandbox --no-create-home \
        --home-dir /data/sandbox/home --shell /usr/sbin/nologin wactorz-sandbox

# The virtualenv is that user's, built by it from the start: agents install
# packages into it at runtime, and a virtualenv has no per-user directory to
# send those to instead. Built as the user rather than handed over afterwards,
# which would store every file in it a second time.
ENV VIRTUAL_ENV=/opt/venv
RUN install -d -o wactorz -g wactorz "$VIRTUAL_ENV"
# The wactorz user, by number: a name is only as good as the passwd file of
# whoever reads this line.
USER 1000:1000
# The user's home is under /data, which does not exist while the image is built.
ENV HOME=/tmp
RUN python3 -m venv "$VIRTUAL_ENV"
ENV PATH="$VIRTUAL_ENV/bin:$PATH"

# A layer of its own so its large download is cached apart from wactorz. The
# version is the one `wactorz[all,ml]` below accepts, which that install enforces.
# hadolint ignore=DL3013
RUN pip3 install --no-cache-dir ultralytics
# The wactorz tag, branch or sha to install. Required, with no default: a
# default would let a build quietly ship whatever that ref pointed at that day.
# The release workflow passes the tag, and build.yaml the release this add-on
# version belongs to.
ARG WACTORZ_REF
ARG BUILD_VERSION=local
RUN test -n "${WACTORZ_REF}" \
    || { echo "WACTORZ_REF is required: the wactorz tag, branch or sha to install" >&2; exit 1; }
RUN pip3 install --no-cache-dir \
    "wactorz[all,ml,reachy,reachy-wake] @ git+https://github.com/waldiez/wactorz.git@${WACTORZ_REF}" \
    && test "$(command -v wactorz)" = "$VIRTUAL_ENV/bin/wactorz" \
    && python3 -c "import wactorz" \
    && echo "wactorz addon ${BUILD_VERSION} (ref ${WACTORZ_REF}) installed"

# Back to root for the start script, which reads the options, starts the
# embedded broker and then drops to the user above. Deliberate, and the reason
# the image does not end as that user.
# hadolint ignore=DL3002
USER 0:0
ENV HOME=/root

COPY run.sh /run.sh
RUN chmod +x /run.sh

CMD ["/run.sh"]

# License of the source-built GStreamer WebRTC plugin.
COPY --from=reachy-webrtc /tmp/gst-plugins-rs/net/webrtc/LICENSE-MPL-2.0 /usr/share/doc/gst-plugin-webrtc/LICENSE
