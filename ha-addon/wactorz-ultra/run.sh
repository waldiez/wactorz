#!/usr/bin/with-contenv bashio
# SPDX-License-Identifier: Apache-2.0
# shellcheck disable=SC1008

bashio::log.info "Starting Wactorz addon..."

# Helper to get config with multiple fallbacks:
# 1. bashio::config (API call)
# 2. /data/options.json (Direct file read via jq)
# 3. Provided default value
get_config_safe() {
    local key="$1"
    local default="$2"
    local val=""

    # Attempt 1: Direct read from options.json (FAST & SILENT).
    # OPTIONS_PATH overrides the location so the add-on can be run outside
    # Home Assistant against a sample file; unset it is the Supervisor's path,
    # which is what runs in production.
    local options_file="${OPTIONS_PATH:-/data/options.json}"
    if [ -f "$options_file" ]; then
        val=$(jq -r ".$key" "$options_file" 2>/dev/null)
    fi

    # Attempt 2: Fallback to bashio if not in file
    if [ -z "$val" ] || [ "$val" == "null" ]; then
        if bashio::config.has_value "$key" 2>/dev/null; then
            val=$(bashio::config "$key" 2>/dev/null)
        fi
    fi

    # Fallback to default
    if [ -z "$val" ] || [ "$val" == "null" ]; then
        echo "$default"
    else
        echo "$val"
    fi
}

# --- Export Environment Variables ---

# The Ultra schema supplies these options. Preserve environment configuration
# when the Supervisor omits an option, including in the standard add-on.
reachy_host=$(get_config_safe 'reachy_robot_host' '')
if [ -n "$reachy_host" ]; then
    export REACHY_ROBOT_HOST="$reachy_host"
    export REACHY_CONNECTION_MODE=network
    export REACHY_MEDIA_BACKEND=webrtc
fi
deepgram_key=$(get_config_safe 'deepgram_api_key' '')
if [ -n "$deepgram_key" ]; then
    export DEEPGRAM_API_KEY="$deepgram_key"
fi

# LLM Config
LLM_PROVIDER=$(get_config_safe 'llm_provider' 'anthropic')
export LLM_PROVIDER="${LLM_PROVIDER}"
LLM_MODEL=$(get_config_safe 'llm_model' 'claude-sonnet-4-6')
export LLM_MODEL="${LLM_MODEL}"
LLM_API_KEY=$(get_config_safe 'llm_api_key' '')
export LLM_API_KEY="${LLM_API_KEY}"
OLLAMA_URL=$(get_config_safe 'ollama_url' 'http://localhost:11434')
export OLLAMA_URL="${OLLAMA_URL}"
OPENAI_URL=$(get_config_safe 'openai_url' '')
export OPENAI_URL="${OPENAI_URL}"
LLM_COST_LIMIT_USD=$(get_config_safe 'llm_cost_limit_usd' '0')
export LLM_COST_LIMIT_USD="${LLM_COST_LIMIT_USD}"
LLM_COST_LIMIT_PERIOD=$(get_config_safe 'llm_cost_limit_period' 'monthly')
export LLM_COST_LIMIT_PERIOD="${LLM_COST_LIMIT_PERIOD}"

# Map generic LLM_API_KEY to provider-specific env vars expected by the Python app
case "$LLM_PROVIDER" in
    nim)      export NIM_API_KEY="$LLM_API_KEY" ;;
    openai)   export OPENAI_API_KEY="$LLM_API_KEY" ;;
    anthropic) export ANTHROPIC_API_KEY="$LLM_API_KEY" ;;
    gemini)   export GEMINI_API_KEY="$LLM_API_KEY" ;;
    # Bedrock takes AWS's credentials, not a provider key: llm_api_key, when
    # set, is a Bedrock API key, and the access key pair below is the other way in.
    bedrock)
        if [ -n "$LLM_API_KEY" ]; then
            export AWS_BEARER_TOKEN_BEDROCK="$LLM_API_KEY"
        fi
        ;;
esac

# Amazon Bedrock: the region it is called in and an AWS access key pair. Each is
# exported only when set, so an install that does not use Bedrock starts as it
# did; an agent may still name a Bedrock model with another provider chosen.
BEDROCK_REGION=$(get_config_safe 'bedrock_region' '')
if [ -n "$BEDROCK_REGION" ]; then
    export BEDROCK_REGION
fi
AWS_ACCESS_KEY_ID=$(get_config_safe 'aws_access_key_id' '')
AWS_SECRET_ACCESS_KEY=$(get_config_safe 'aws_secret_access_key' '')
AWS_KEY_PAIR=""
if [ -n "$AWS_ACCESS_KEY_ID" ] && [ -n "$AWS_SECRET_ACCESS_KEY" ]; then
    export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
    AWS_KEY_PAIR=1
elif [ -n "$AWS_ACCESS_KEY_ID" ] || [ -n "$AWS_SECRET_ACCESS_KEY" ]; then
    bashio::log.warning "Only one of aws_access_key_id and aws_secret_access_key is set; Bedrock needs both, so neither is used."
fi
if [ "$LLM_PROVIDER" = "bedrock" ]; then
    # An add-on has no AWS profile to fall back on: without these, every call fails.
    if [ -z "$BEDROCK_REGION" ]; then
        bashio::log.warning "llm_provider is bedrock but bedrock_region is blank: set the AWS region Bedrock is called in, such as eu-central-1."
    fi
    if [ -z "$LLM_API_KEY" ] && [ -z "$AWS_KEY_PAIR" ]; then
        bashio::log.warning "llm_provider is bedrock but no AWS credentials are set: give a Bedrock API key as llm_api_key, or aws_access_key_id and aws_secret_access_key."
    fi
fi

# MQTT Config (CRITICAL: ensure never empty)
MQTT_HOST=$(get_config_safe 'mqtt_host' 'core-mosquitto')
export MQTT_HOST="${MQTT_HOST}"
MQTT_PORT=$(get_config_safe 'mqtt_port' '1883')
export MQTT_PORT="${MQTT_PORT}"
# Optional broker credentials (blank = anonymous). Needed for the official
# Mosquitto addon and any broker with allow_anonymous false.
MQTT_USERNAME=$(get_config_safe 'mqtt_username' '')
export MQTT_USERNAME="${MQTT_USERNAME}"
MQTT_PASSWORD=$(get_config_safe 'mqtt_password' '')
export MQTT_PASSWORD="${MQTT_PASSWORD}"
# The CA a node is given by /deploy to verify the broker's TLS certificate: blank
# for the one generated below, a path for your own, or `system`.
MQTT_TLS_CA=$(get_config_safe 'mqtt_tls_ca' '')
export MQTT_TLS_CA="${MQTT_TLS_CA}"

# Home Assistant Config
HA_URL=$(get_config_safe 'ha_url' '')
HA_TOKEN=$(get_config_safe 'ha_token' '')
# Must match the ha_url default in config.yaml:
HA_DEFAULT_URL="http://homeassistant.local:8123"

# Exactly two combinations are valid:
#   supervisor | http://supervisor/core | injected SUPERVISOR_TOKEN
#   custom     | your URL/IP (:8123)    | your long-lived token
# The Supervisor token ONLY authenticates against http://supervisor/core — a
# normal HA URL (:8123) rejects it.
# ha_connection: auto (default) infers the mode from token presence, exactly as
# before this option existed; supervisor/custom are explicit escape hatches.
HA_MODE=$(get_config_safe 'ha_connection' 'auto')
if [ "$HA_MODE" == "auto" ]; then
    if [ -z "$HA_TOKEN" ] || [ "$HA_TOKEN" == "null" ]; then
        HA_MODE="supervisor"
    else
        HA_MODE="custom"
    fi
fi

if [ "$HA_MODE" == "supervisor" ]; then
    # Supervisor mode MUST use the proxy URL + injected token; a custom ha_url
    # or ha_token is ignored (loudly, not silently).
    if [ -n "$HA_URL" ] && [ "$HA_URL" != "$HA_DEFAULT_URL" ]; then
        bashio::log.warning "ha_url='${HA_URL}' is IGNORED: mode=supervisor uses the Supervisor proxy (http://supervisor/core), which only accepts the Supervisor token. To use your own URL, set ha_connection: custom and a long-lived ha_token."
    fi
    if [ -n "$HA_TOKEN" ] && [ "$HA_TOKEN" != "null" ]; then
        bashio::log.warning "ha_token is IGNORED: mode=supervisor uses the injected Supervisor token."
    fi
    export HA_URL="http://supervisor/core"
    export HA_TOKEN="${SUPERVISOR_TOKEN:-}"
    bashio::log.info "Using internal Supervisor proxy for Home Assistant connection."
else
    # Custom mode: the user's URL (or the standard fallback) + their long-lived token.
    export HA_URL="${HA_URL:-$HA_DEFAULT_URL}"
    if [ -z "$HA_TOKEN" ] || [ "$HA_TOKEN" == "null" ]; then
        bashio::log.warning "ha_connection=custom but ha_token is empty — HA calls will fail auth. Set a long-lived token, or use ha_connection: auto / supervisor."
        export HA_TOKEN=""
    else
        export HA_TOKEN="$HA_TOKEN"
    fi
    if [ "$HA_URL" == "http://supervisor/core" ] || [ "$HA_URL" == "http://supervisor/core/" ]; then
        bashio::log.warning "ha_url points at the Supervisor proxy, which only accepts the injected Supervisor token — it will not work with mode=custom. Use ha_connection: supervisor (or auto with an empty ha_token)."
    fi
    bashio::log.info "Using custom Home Assistant URL: ${HA_URL}"
fi
export HOME_ASSISTANT_URL="$HA_URL"
export HOME_ASSISTANT_TOKEN="$HA_TOKEN"

# Startup auth probe: one deterministic line stating mode + URL + auth result.
# Non-fatal — HA may still be booting, and the agents already no-op on bad config.
# curl prints 000 itself when it gets no answer, and also exits non-zero: the
# status is taken from what it printed, and a fallback is only for no output.
ha_probe=$(curl -s -o /dev/null -m 5 -w '%{http_code}' \
    -H "Authorization: Bearer ${HA_TOKEN}" "${HA_URL}/api/" 2>/dev/null) || true
ha_probe="${ha_probe:-000}"
case "$ha_probe" in
    200)     bashio::log.info "HA connection OK — mode=${HA_MODE} url=${HA_URL} (auth 200)";;
    401|403) bashio::log.warning "HA auth FAILED (${ha_probe}) — mode=${HA_MODE} url=${HA_URL}. Check ha_token: long-lived token for a custom URL, empty for supervisor mode.";;
    000)     bashio::log.warning "HA unreachable — mode=${HA_MODE} url=${HA_URL} (HA may still be booting; wactorz keeps retrying).";;
    *)       bashio::log.warning "HA probe returned ${ha_probe} — mode=${HA_MODE} url=${HA_URL}.";;
esac

# ── API key ───────────────────────────────────────────────────────────────────
# The panel never needs one: a request through ingress is recognised as the
# Supervisor's and let through. Everything else does. Another add-on on the Home
# Assistant network reaches both ports whether or not a host port is published,
# and an open API lets it spawn agents, which run code. So a key is always set:
# yours if you gave one, otherwise a random one generated once and kept in /data,
# which survives restarts and updates, and signed-in sessions with it. It is
# never logged; set api_key to choose one you can use.
API_KEY=$(get_config_safe 'api_key' '')
if [ -z "$API_KEY" ]; then
    api_key_file="${API_KEY_FILE:-/data/api_key}"
    if [ ! -s "$api_key_file" ]; then
        if (umask 077 && head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$api_key_file") 2>/dev/null; then
            bashio::log.info "No api_key set: generated one for connections that do not come through the panel."
        fi
    fi
    API_KEY=$(cat "$api_key_file" 2>/dev/null || true)
    if [ -z "$API_KEY" ]; then
        # A key for this start alone still closes the ports. What it costs is
        # that dashboard sessions end at the next restart.
        API_KEY=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
        bashio::log.warning "Could not keep a generated api_key in ${api_key_file}; using one for this start only."
    fi
fi
export API_KEY="${API_KEY}"

# Other Integrations

DISCORD_BOT_TOKEN=$(get_config_safe 'discord_bot_token' '')
export DISCORD_BOT_TOKEN="${DISCORD_BOT_TOKEN}"
DISCORD_ALLOWED_USER_IDS=$(get_config_safe 'discord_allowed_user_ids' '')
export DISCORD_ALLOWED_USER_IDS="${DISCORD_ALLOWED_USER_IDS}"
TELEGRAM_BOT_TOKEN=$(get_config_safe 'telegram_bot_token' '')
export TELEGRAM_BOT_TOKEN="${TELEGRAM_BOT_TOKEN}"
TELEGRAM_ALLOWED_USER_IDS=$(get_config_safe 'telegram_allowed_user_ids' '')
export TELEGRAM_ALLOWED_USER_IDS="${TELEGRAM_ALLOWED_USER_IDS}"
TELEGRAM_ALLOWED_USER_ID=$(get_config_safe 'telegram_allowed_user_id' '0')
export TELEGRAM_ALLOWED_USER_ID="${TELEGRAM_ALLOWED_USER_ID}"
SOCIAL_RATE_LIMIT_PER_MIN=$(get_config_safe 'social_rate_limit_per_min' '12')
export SOCIAL_RATE_LIMIT_PER_MIN="${SOCIAL_RATE_LIMIT_PER_MIN}"

# Data retention: days before old entries are deleted, 0 keeps them for ever.
# The fallbacks must match the config.yaml defaults. Chat is exported as 0 rather
# than left unset, because unset means Wactorz's own default, which deletes.
WACTORZ_RETENTION_CHAT_DAYS=$(get_config_safe 'retention_chat_days' '0')
export WACTORZ_RETENTION_CHAT_DAYS="${WACTORZ_RETENTION_CHAT_DAYS}"
WACTORZ_RETENTION_TIMESERIES_DAYS=$(get_config_safe 'retention_timeseries_days' '365')
export WACTORZ_RETENTION_TIMESERIES_DAYS="${WACTORZ_RETENTION_TIMESERIES_DAYS}"
WACTORZ_RETENTION_OUTBOX_DAYS=$(get_config_safe 'retention_outbox_days' '7')
export WACTORZ_RETENTION_OUTBOX_DAYS="${WACTORZ_RETENTION_OUTBOX_DAYS}"

# What a deployed node does with a control message not signed for it: warn or enforce.
WACTORZ_NODE_SIGNING=$(get_config_safe 'node_signing' 'enforce')
export WACTORZ_NODE_SIGNING="${WACTORZ_NODE_SIGNING}"

# The installed packages whose extensions, agents and pipelines are loaded: their
# distribution names, comma separated, or `*` for all.
WACTORZ_EXTENSIONS=$(get_config_safe 'extensions' '')
export WACTORZ_EXTENSIONS="${WACTORZ_EXTENSIONS}"

# ── Remote deploy targets ─────────────────────────────────────────────────────
# A list of objects in options.json, flattened into the DEPLOY_TARGETS +
# DEPLOY_<NAME>_* variables wactorz/config.py reads. SSH credentials are
# deliberately configuration and not chat input: anything typed into chat is
# recorded in the conversation history. Absent or empty leaves DEPLOY_TARGETS
# unset, which simply means `/deploy` has nothing to offer.
DEPLOY_TARGETS=""
# Same override as get_config_safe: the documented local-test invocation
# must reach deploy targets too, or it silently loads none of them.
options_file="${OPTIONS_PATH:-/data/options.json}"
if [ -f "$options_file" ]; then
    deploy_count=$(jq -r '(.deploy_targets // []) | length' "$options_file" 2>/dev/null || echo 0)
    deploy_i=0
    while [ "$deploy_i" -lt "$deploy_count" ]; do
        deploy_name=$(jq -r ".deploy_targets[$deploy_i].name // \"\"" "$options_file")
        if [ -n "$deploy_name" ]; then
            # Same slug rule as config.py's _env_slug: upper-case, and every run
            # of non-alphanumerics becomes a single underscore.
            deploy_slug=$(echo "$deploy_name" | tr '[:lower:]' '[:upper:]' \
                | sed -e 's/[^A-Z0-9]\+/_/g' -e 's/^_//' -e 's/_$//')
            for deploy_field in host user key password broker broker_port ssh_port broker_user broker_password broker_tls broker_tls_port extensions; do
                deploy_value=$(jq -r ".deploy_targets[$deploy_i].$deploy_field // \"\"" "$options_file")
                if [ -n "$deploy_value" ]; then
                    deploy_var="DEPLOY_${deploy_slug}_$(echo "$deploy_field" | tr '[:lower:]' '[:upper:]')"
                    export "$deploy_var=$deploy_value"
                fi
            done
            if [ -z "$DEPLOY_TARGETS" ]; then
                DEPLOY_TARGETS="$deploy_name"
            else
                DEPLOY_TARGETS="$DEPLOY_TARGETS,$deploy_name"
            fi
        fi
        deploy_i=$((deploy_i + 1))
    done
fi
export DEPLOY_TARGETS
if [ -n "$DEPLOY_TARGETS" ]; then
    bashio::log.info "Deploy targets configured: ${DEPLOY_TARGETS}"
fi

# Embedded services
MOSQUITTO_EMBEDDED=$(get_config_safe 'mosquitto_embedded' 'false')

# Application Settings
export INTERFACE=rest
export PORT=8000

# Durable state directory. /data is addon-private and survives addon updates,
# so chat history / pickle / SQLite state is not lost on rebuild. Pinned here
# as an absolute path instead of relying on CWD.
# Ingress reaches the add-on over the container network, so it must listen on
# every interface. No port is published (see config.yaml), so this is not a
# route in from outside Home Assistant.
export WACTORZ_BIND_HOST=0.0.0.0
# No WACTORZ_EXPOSED_OK: an API key is always set above, so the wide bind passes
# the fail-closed check on its own. Were that ever to stop being true, the add-on
# would refuse to start rather than serve an open API to the network.
# This deployment sits behind Home Assistant's ingress, which signs the user in
# before proxying — so a request it forwards is allowed to skip the origin and
# host checks. Nothing else may claim that: a plain Docker or bare install never
# sets this, so the bypass does not exist there whatever headers arrive.
export WACTORZ_INGRESS=1
# The name Supervisor reaches this container under, so a request it forwards is
# answered rather than refused as an unrecognised host. This is a backstop:
# ingress requests are recognised by the header Supervisor sets on them, and
# that is what the panel actually relies on. `hostname` is used rather than
# $HOSTNAME so an empty value is a missing command and not an unexported shell
# variable, and the result is logged — a backstop that silently resolves to
# nothing is worse than none, because it reads as protection that is not there.
WACTORZ_ALLOWED_HOSTS="$(hostname 2>/dev/null || true)"
export WACTORZ_ALLOWED_HOSTS
if bashio::var.has_value "${WACTORZ_ALLOWED_HOSTS}"; then
    bashio::log.info "Answering to host name: ${WACTORZ_ALLOWED_HOSTS}"
else
    bashio::log.warning "Could not determine this container's host name; relying on ingress detection alone."
fi
export WACTORZ_STATE_DIR=/data/state
mkdir -p "$WACTORZ_STATE_DIR"

# Logging
if [ -n "$HA_TOKEN" ]; then ha_token_state="set"; else ha_token_state="empty"; fi
bashio::log.info "Configured: mqtt_host='${MQTT_HOST}' mqtt_port='${MQTT_PORT}' ha_url='${HA_URL}' ha_token=${ha_token_state}"

# Final safety check: if LLM provider is missing, default it here
if [ -z "$LLM_PROVIDER" ] || [ "$LLM_PROVIDER" == "null" ]; then
    export LLM_PROVIDER="anthropic"
fi

# ── Node broker accounts ──────────────────────────────────────────────────────
# A deployed node authenticates as itself rather than as this add-on. Only where
# the broker has those accounts: the embedded broker below is generated here, so
# it turns this on for itself. With the official Mosquitto add-on, or any broker
# of your own, you add the accounts there -- a logins: block is written to /share
# when this option is on -- and nothing changes until you do.
WACTORZ_NODE_ACCOUNTS=$(get_config_safe 'node_accounts' 'false')
if [ "$MOSQUITTO_EMBEDDED" = "true" ]; then
    # On before the accounts are generated below, because that is what generates
    # them -- and off again further down if they did not appear, so a deploy never
    # hands a node an account its broker has never heard of.
    WACTORZ_NODE_ACCOUNTS=true
fi
export WACTORZ_NODE_ACCOUNTS

# ── Sandbox node ──────────────────────────────────────────────────────────────
# A node in this container, under a user of its own, where code the model writes
# runs instead of beside every secret the add-on holds. Off unless asked for.
# It needs a broker account of its own: without node accounts it would be handed
# this add-on's, which reaches the whole broker. Named before the broker's files
# are generated below, so its account is among them.
SANDBOX_NODE=$(get_config_safe 'sandbox_node' 'false')
SANDBOX_NAME=sandbox
SANDBOX_HOME=/data/sandbox
sandbox_on=false
if [ "$SANDBOX_NODE" = "true" ]; then
    if [ "$WACTORZ_NODE_ACCOUNTS" = "true" ]; then
        sandbox_on=true
        export WACTORZ_MODEL_CODE_NODE="$SANDBOX_NAME"
    else
        bashio::log.warning "sandbox_node is on, but node_accounts is off: the sandbox would get this add-on's own broker account. Turn node_accounts on (and paste its logins into the Mosquitto add-on), or use the embedded broker. Code the model writes stays in the add-on until then."
    fi
fi
# What the embedded broker's access list adds for nodes, and the other accounts
# that keep the whole broker. Empty leaves the list as generated.
WACTORZ_NODE_TOPICS=$(get_config_safe 'node_topics' '')
export WACTORZ_NODE_TOPICS
WACTORZ_BROKER_ACCOUNTS=$(get_config_safe 'broker_accounts' '')
export WACTORZ_BROKER_ACCOUNTS
# The namespace this add-on's own topics go under. Empty, as an options file
# written before the option has it, is none, and changes nothing.
WACTORZ_NAMESPACE=$(get_config_safe 'namespace' '')
export WACTORZ_NAMESPACE

# ── Broker TLS certificate ────────────────────────────────────────────────────
# Issued from a CA generated once and kept in the state directory, which /deploy
# hands to a node so it can reach the broker over TLS. The certificate is issued
# again only when it nears expiry or stops naming the broker's addresses; the CA
# stays, so deployed nodes keep trusting it. Never fatal: without a certificate
# every broker serves plain MQTT on 1883, as before.
# What the step below had to say about the node accounts, when it succeeded: a
# deploy target whose name cannot be a broker account is left out, and this is
# where its owner hears of it before a deploy refuses it.
say_account_warnings() {
    printf '%s\n' "$1" | grep -F '[mqtt-accounts]' | while IFS= read -r line; do
        bashio::log.warning "$line"
    done || true
}

MQTT_BROKER_FILES=/tmp/mosquitto-tls
mqtt_tls_ready=false
# The embedded broker's account for the add-on itself, named before the access
# list is generated below: the list gives the whole broker to the accounts it
# names, and to clients with no account only when it names none. Named after,
# the add-on would connect as an account the list does not know, and reach
# nothing on its own broker once any node had an account.
if [ "$MOSQUITTO_EMBEDDED" = "true" ]; then
    export MQTT_USERNAME="wactorz"
fi
if mqtt_tls_log=$(python3 -m wactorz.broker_certificates --export "$MQTT_BROKER_FILES" 2>&1); then
    mqtt_tls_ready=true
    bashio::log.info "Broker TLS certificate ready (CA: ${WACTORZ_STATE_DIR}/mqtt_tls/ca.crt)."
    say_account_warnings "$mqtt_tls_log"
else
    bashio::log.warning "Could not issue the broker TLS certificate; brokers serve plain MQTT only. ${mqtt_tls_log}"
fi

# For the official Mosquitto add-on, which serves TLS on 8883 once its certfile
# and keyfile name files in /ssl. Written under names of Wactorz's own:
# fullchain.pem and privkey.pem are that add-on's defaults, and what a Let's
# Encrypt certificate is usually called, so those are never touched.
if [ "$mqtt_tls_ready" = true ] && [ "$MOSQUITTO_EMBEDDED" != "true" ] && [ -d /ssl ] && [ -w /ssl ]; then
    if install -m 0644 "$MQTT_BROKER_FILES/broker.crt" /ssl/wactorz-mqtt.crt \
        && install -m 0600 "$MQTT_BROKER_FILES/broker.key" /ssl/wactorz-mqtt.key; then
        bashio::log.info "Wrote /ssl/wactorz-mqtt.crt and /ssl/wactorz-mqtt.key. For TLS from the Mosquitto add-on, set its certfile to wactorz-mqtt.crt and keyfile to wactorz-mqtt.key, then restart it."
    else
        bashio::log.warning "Could not write the broker TLS certificate to /ssl."
    fi
fi

# For the official Mosquitto add-on, and any other broker you run: its accounts
# are its own, and no add-on may edit another's configuration, so they are written
# where you can paste them. Accounts only -- that add-on's authentication plugin
# answers before any access list Wactorz could provide, so it cannot pen a node in.
if [ "$WACTORZ_NODE_ACCOUNTS" = "true" ] && [ "$MOSQUITTO_EMBEDDED" != "true" ] && [ -d /share ] && [ -w /share ]; then
    if logins_log=$(python3 -m wactorz.broker_certificates --logins /share/wactorz/mosquitto-logins.yaml 2>&1); then
        bashio::log.info "Wrote /share/wactorz/mosquitto-logins.yaml. Paste its logins: entries into the Mosquitto add-on's configuration, keeping any already there, and restart it."
        say_account_warnings "$logins_log"
    else
        bashio::log.warning "Could not write the node accounts for the Mosquitto add-on. ${logins_log}"
    fi
fi

# ── Embedded Mosquitto ────────────────────────────────────────────────────────
if [ "$MOSQUITTO_EMBEDDED" = "true" ]; then
    bashio::log.info "Starting embedded Mosquitto MQTT broker..."

    # Persist retained messages under /data so the live overview (agents grid,
    # cost, state) survives addon restarts AND updates. /data is addon-private
    # and preserved across image rebuilds.
    mkdir -p /data/mosquitto
    # Hand the persistence directory to the unprivileged user the broker drops
    # to when started as root, so it no longer has to stay root to write it.
    # Order matters: chown first, or mosquitto starts and cannot write its DB.
    chown -R mosquitto:mosquitto /data/mosquitto

    # Broker credentials. Generated once and kept under /data (which survives
    # restarts AND updates) rather than regenerated per boot: the port is not
    # published by default, but an operator who maps 1883 for edge nodes would
    # otherwise have every node's stored password invalidated on each restart.
    MQTT_CREDS=/data/mosquitto/credentials
    if [ ! -s "$MQTT_CREDS" ]; then
        head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$MQTT_CREDS"
        chmod 600 "$MQTT_CREDS"
        bashio::log.info "Generated embedded broker credentials."
    fi
    MQTT_PW=$(cat "$MQTT_CREDS")
    # The broker reads this file after dropping privileges, so it must be
    # readable by the mosquitto user and by nobody else. Removed first: it
    # outlives a restart of the add-on, and mosquitto_passwd will not create a
    # file that is already there.
    rm -f /tmp/mosquitto.passwd
    mosquitto_passwd -b -c /tmp/mosquitto.passwd wactorz "$MQTT_PW"
    # The node accounts go in here, before the file changes hands: /tmp is sticky
    # and world-writable, where a kernel with fs.protected_regular set refuses even
    # root a write to a file owned by someone else.
    if [ -s "$MQTT_BROKER_FILES/node_passwd" ]; then
        cat "$MQTT_BROKER_FILES/node_passwd" >> /tmp/mosquitto.passwd
        bashio::log.info "Embedded Mosquitto: node accounts loaded."
    elif [ "$WACTORZ_NODE_ACCOUNTS" = "true" ]; then
        # None were generated -- the step above says why. This broker knows no such
        # account, so a node deployed with one could not connect and nothing would
        # say why. Back to the shared account until a start generates them.
        WACTORZ_NODE_ACCOUNTS=false
        export WACTORZ_NODE_ACCOUNTS
        # The sandbox's account was among those, so it cannot connect either.
        if [ "$sandbox_on" = true ]; then
            sandbox_on=false
            unset WACTORZ_MODEL_CODE_NODE
            bashio::log.warning "No node accounts were generated, so the sandbox node is not started; code the model writes stays in the add-on."
        fi
        # Worth saying only where there is a node to deploy: with none
        # configured there was nothing to generate, and nothing went wrong.
        if [ -n "$DEPLOY_TARGETS" ]; then
            bashio::log.warning "No node accounts were generated; deployed nodes will use this add-on's own broker account."
        fi
    fi
    chown mosquitto:mosquitto /tmp/mosquitto.passwd
    chmod 600 /tmp/mosquitto.passwd

    cat > /tmp/mosquitto.conf << 'MQTTEOF'
# No `user` directive: started as root, mosquitto drops to the unprivileged
# "mosquitto" user by default, and the persistence directory is chowned to it
# above.

# Authentication applies to both listeners below. The add-on publishes no
# broker port by default, so the reachable set is other containers on the
# Home Assistant network — which is exactly who this keeps out.
allow_anonymous false
password_file /tmp/mosquitto.passwd
MQTTEOF

    # The access list that pens each node into its own topics, generated beside
    # the certificate above. A setting for the broker as a whole, so it goes in
    # before any listener. (The accounts themselves were appended further up,
    # while the password file was still this script's to write.)
    if [ -s "$MQTT_BROKER_FILES/acl" ]; then
        chown mosquitto:mosquitto "$MQTT_BROKER_FILES/acl"
        echo "acl_file ${MQTT_BROKER_FILES}/acl" >> /tmp/mosquitto.conf
        bashio::log.info "Embedded Mosquitto: node access list loaded."
    fi

    cat >> /tmp/mosquitto.conf << 'MQTTEOF'

# TCP listener only.
listener 1883

persistence true
persistence_location /data/mosquitto
# On a clean stop s6 signals every process and mosquitto saves as it exits, so this
# interval only bounds what a crash or a power cut loses. Each save rewrites the
# whole database and logs a line, which is why it is not shorter.
autosave_interval 300
MQTTEOF

    # A TLS listener beside it, for remote nodes, when the certificate above was
    # issued. Same accounts. Unpublished like 1883 until you assign it a port.
    if [ "$mqtt_tls_ready" = true ]; then
        chown -R mosquitto:mosquitto "$MQTT_BROKER_FILES"
        cat >> /tmp/mosquitto.conf << MQTTTLSEOF

listener 8883
certfile ${MQTT_BROKER_FILES}/broker.crt
keyfile ${MQTT_BROKER_FILES}/broker.key
MQTTTLSEOF
    fi

    mosquitto -c /tmp/mosquitto.conf &

    # Point wactorz at the local broker with the credentials above.
    export MQTT_HOST="localhost"
    export MQTT_PORT="1883"
    export MQTT_USERNAME="wactorz"
    export MQTT_PASSWORD="$MQTT_PW"

    # Wait until Mosquitto is accepting connections (up to 15 s). This must
    # authenticate: an anonymous probe against the config above always fails,
    # so the loop would burn its full timeout on every boot.
    i=0
    while [ $i -lt 15 ]; do
        if mosquitto_pub -h localhost -p 1883 -u "wactorz" -P "$MQTT_PW" \
            -t "wactorz/probe" -m "" -q 0 2>/dev/null; then
            break
        fi
        sleep 1
        i=$((i+1))
    done
    bashio::log.info "Embedded Mosquitto ready on 1883 (authenticated)"
    if [ "$mqtt_tls_ready" = true ]; then
        if mosquitto_pub -h localhost -p 8883 --cafile "${WACTORZ_STATE_DIR}/mqtt_tls/ca.crt" \
            -u "wactorz" -P "$MQTT_PW" -t "wactorz/probe" -m "" -q 0 2>/dev/null; then
            bashio::log.info "Embedded Mosquitto serving TLS on 8883 (publish 8883 under Network settings for remote nodes)"
        else
            bashio::log.warning "Embedded Mosquitto did not answer TLS on 8883; nodes will be deployed on plain MQTT."
        fi
    fi
fi

# ── External broker readiness (non-embedded) ─────────────────────────────────
# The embedded paths above already wait for their local broker. When pointing at
# an EXTERNAL broker there was no wait, so wactorz could launch into a broker
# that wasn't reachable yet (or rejected its anonymous connect) and stall agent
# startup — which left the addon serving a blank page on boot. Probe briefly so
# agents connect cleanly. Bounded: we proceed regardless (wactorz retries MQTT).
if [ "$MOSQUITTO_EMBEDDED" != "true" ]; then
    mqtt_auth=()
    if [ -n "${MQTT_USERNAME:-}" ]; then
        mqtt_auth=(-u "$MQTT_USERNAME" -P "$MQTT_PASSWORD")
    fi
    bashio::log.info "Waiting for MQTT broker at ${MQTT_HOST}:${MQTT_PORT} (up to 15s)..."
    i=0
    while [ $i -lt 15 ]; do
        if mosquitto_pub -h "$MQTT_HOST" -p "$MQTT_PORT" "${mqtt_auth[@]}" \
               -t "wactorz/probe" -m "" -q 0 2>/dev/null; then
            bashio::log.info "MQTT broker reachable at ${MQTT_HOST}:${MQTT_PORT}"
            break
        fi
        sleep 1
        i=$((i+1))
    done
    if [ $i -ge 15 ]; then
        bashio::log.warning "MQTT broker ${MQTT_HOST}:${MQTT_PORT} not reachable after 15s — starting anyway (wactorz keeps retrying; the UI is up regardless)."
    fi
fi

# ── Run as an unprivileged user ───────────────────────────────────────────────
# Everything above needed root: reading the options, writing the broker's
# certificate where the Mosquitto add-on reads it, starting the embedded broker.
# Wactorz itself does not, and it runs code an LLM wrote. As root in this
# container that code could rewrite anything mapped in and read every secret
# file beside it; as an ordinary user it is held to the add-on's own data.
run_as=""
if [ "$(id -u)" = "0" ] && id wactorz > /dev/null 2>&1; then
    run_as=wactorz

    # A home under the state directory: the one place this user may write that
    # also survives an update. What agents install at runtime goes there too.
    export HOME="${WACTORZ_STATE_DIR}/home"
    export PYTHONUSERBASE="${WACTORZ_STATE_DIR}/.python"
    export PIP_CACHE_DIR=/tmp/pip-cache
    mkdir -p "$HOME"
    # Made now, so the interpreter puts it on its path at start: a directory
    # that first appears with the first install is not looked in until a restart.
    user_site=$(python3 -c 'import site; print(site.getusersitepackages())' 2> /dev/null || true)
    if [ -n "$user_site" ]; then
        mkdir -p "$user_site"
    fi

    # A deploy target's SSH key is a file under /config or /share, which belong
    # to root and are private to it, as a key should be. The unprivileged user
    # is given a copy of its own, outside anything mapped in or backed up, and
    # the target is pointed at the copy.
    install -d -m 0700 -o wactorz -g wactorz /run/wactorz /run/wactorz/keys
    for key_var in $(compgen -e | grep -E '^DEPLOY_[A-Z0-9_]+_KEY$' || true); do
        key_file="${!key_var}"
        if [ -f "$key_file" ]; then
            if install -m 0600 -o wactorz -g wactorz "$key_file" "/run/wactorz/keys/${key_var}"; then
                export "${key_var}=/run/wactorz/keys/${key_var}"
            else
                bashio::log.warning "Could not make the SSH key ${key_file} readable to Wactorz; that deploy target will fail to authenticate."
            fi
        fi
    done
    # The same for a CA of your own that the unprivileged user cannot read.
    if [ -f "${MQTT_TLS_CA:-}" ] && ! s6-setuidgid wactorz test -r "$MQTT_TLS_CA"; then
        if install -m 0644 -o wactorz -g wactorz "$MQTT_TLS_CA" /run/wactorz/mqtt-ca.crt; then
            export MQTT_TLS_CA=/run/wactorz/mqtt-ca.crt
        else
            bashio::log.warning "Could not make the CA ${MQTT_TLS_CA} readable to Wactorz; the broker's certificate cannot be verified."
        fi
    fi

    # The add-on's data becomes this user's, where it is not already: an install
    # that ran as root left it root's. Four things stay as they are. The options
    # and the generated API key hold secrets the app is handed through its
    # environment and has no reason to read back; the broker's directory belongs
    # to the broker's own user, and the sandbox node's to the sandbox's.
    chown wactorz:wactorz /data 2> /dev/null || true
    for entry in /data/* /data/.[!.]*; do
        case "$entry" in
            /data/options.json | /data/api_key | /data/mosquitto | "$SANDBOX_HOME") continue ;;
        esac
        if [ -e "$entry" ]; then
            find "$entry" \( ! -user wactorz -o ! -group wactorz \) -exec chown -h wactorz:wactorz {} + 2> /dev/null \
                || bashio::log.warning "Could not hand ${entry} to the wactorz user."
        fi
    done
fi

# ── Start the sandbox node ────────────────────────────────────────────────────
# Under a user of its own, with nothing of the add-on's: its settings are what
# /deploy writes any node, its environment holds those alone, and the add-on's
# data is closed to it. Restarted when it stops, as a unit would.
start_sandbox() {
    install -d -m 0700 -o wactorz-sandbox -g wactorz-sandbox "$SANDBOX_HOME" "$SANDBOX_HOME/home"

    # /data stays traversable, so the sandbox reaches its own directory, and
    # everything else in it becomes its owner's alone. Each entry's owner keeps
    # what it had: the broker its directory, the add-on its state.
    chmod 0711 /data
    for entry in /data/* /data/.[!.]*; do
        if [ -e "$entry" ] && [ "$entry" != "$SANDBOX_HOME" ]; then
            chmod go-rwx "$entry" 2> /dev/null \
                || bashio::log.warning "Could not close ${entry} to the sandbox node."
        fi
    done

    # Written by the add-on's own user, which holds what they are made from, and
    # then handed over.
    install -d -m 0700 -o wactorz -g wactorz /run/wactorz-sandbox
    if ! s6-setuidgid wactorz python3 -m wactorz.node.compose_env \
            --out /run/wactorz-sandbox --broker "$MQTT_HOST"; then
        bashio::log.warning "Could not write the sandbox node's settings; it is not started, and code the model writes cannot be placed until it is."
        return
    fi
    chown -R wactorz-sandbox:wactorz-sandbox /run/wactorz-sandbox

    # Restarted after 5 seconds, doubling to a minute while it keeps stopping,
    # and back to 5 once it has run for a minute: a node that cannot start
    # does not fill the log, and one that stops now and then comes back fast.
    (
        delay=5
        while true; do
            started=$(date +%s)
            env -i PATH="$PATH" HOME="$SANDBOX_HOME/home" \
                PYTHONUSERBASE="$SANDBOX_HOME/.python" PIP_CACHE_DIR=/tmp/pip-cache-sandbox \
                setpriv --no-new-privs s6-setuidgid wactorz-sandbox /bin/sh -c \
                'set -a && . /run/wactorz-sandbox/.env && set +a && exec wactorz-node'
            if [ $(($(date +%s) - started)) -ge 60 ]; then
                delay=5
            fi
            bashio::log.warning "The sandbox node stopped; starting it again in ${delay} seconds."
            sleep "$delay"
            if [ "$delay" -lt 60 ]; then
                delay=$((delay * 2 > 60 ? 60 : delay * 2))
            fi
        done
    ) &
    bashio::log.info "Started the sandbox node '${SANDBOX_NAME}' as the user 'wactorz-sandbox'."
}

if [ "$sandbox_on" = true ]; then
    if [ -n "$run_as" ] && id wactorz-sandbox > /dev/null 2>&1; then
        start_sandbox
    else
        unset WACTORZ_MODEL_CODE_NODE
        bashio::log.warning "The sandbox node needs to start as root with the wactorz-sandbox user in the image; it is not started."
    fi
fi

if [ -d /data ]; then
    cd /data || exit 1
fi
if [ -n "$run_as" ]; then
    bashio::log.info "Starting Wactorz as the unprivileged user '${run_as}'."
    # No new privileges first, so nothing it starts can regain them through a
    # set-id program; then the user.
    exec setpriv --no-new-privs s6-setuidgid "$run_as" wactorz
fi
# Not root already, or an image without the user: a local run of this script
# outside Home Assistant. Started as whoever this is.
bashio::log.warning "Not dropping privileges: running as $(id -un 2> /dev/null || id -u)."
exec wactorz
