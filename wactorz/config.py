# SPDX-License-Identifier: Apache-2.0
"""Runtime settings, read from the environment once at import.

Two shapes, for one reason: an ``AppConfig`` instance carries the settings a
caller wants as a group, and bare module constants carry the ones the web layer
and extensions reach for individually. Both are values rather than lookups, so a
setting takes effect when the process starts and not before.

The ``.env`` file is loaded above all of them, and that position is load-bearing.
Anything read further up the module sees only real environment variables, which
leaves a file that is plainly obeyed elsewhere doing nothing for that one
setting -- indistinguishable, from the outside, from a misspelled name. New
settings go below the load. Real environment variables win over the file.
"""

import os
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

# Loaded before anything below reads the environment. Settings further down are
# read at import, so a file loaded after them would reach only the ones built
# later -- the dataclass would see it and the bare constants would not, which is
# the sort of split nobody can guess at from a .env that looks obeyed.
# Real environment variables still win: load_dotenv does not override them.


class MissingEnvFileWarning(RuntimeWarning):
    """``WACTORZ_ENV_FILE`` names a file that is not there."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"WACTORZ_ENV_FILE names {path}, which does not exist: no .env was loaded")


def env_file_to_load() -> Path | None:
    """The ``.env`` this process loads, or None for none.

    ``WACTORZ_ENV_FILE`` decides when it is set: a path is that file and no other,
    and empty is no file, for a process started by another program that hands it
    every setting itself. Unset, it is the ``.env`` beside the package, or the first
    one found searching upward from it -- which, for an install in a project's
    virtual environment, is that project's.
    """
    chosen = os.environ.get("WACTORZ_ENV_FILE")
    if chosen is not None:
        return Path(chosen).expanduser() if chosen.strip() else None
    beside = Path(__file__).parent / ".env"
    if beside.exists():
        return beside
    found = find_dotenv()
    return Path(found) if found else None


_env_file = env_file_to_load()
if _env_file is not None:
    if _env_file.exists():
        load_dotenv(_env_file)
    else:
        warnings.warn(MissingEnvFileWarning(_env_file), stacklevel=1)


#: Values of `MQTT_TLS` that turn TLS on. Mirrors wactorz/core/mqtt_tls.py, which
#: this module does not import: it is read before anything else in the package.
_MQTT_TLS_ON = frozenset({"1", "true", "yes", "on"})


def mqtt_dial_port(tls: str, plain_port: int, tls_port: int) -> int:
    """The port this server dials the broker on: its TLS port with TLS on, its plain one otherwise.

    Two settings rather than one port that has to be changed alongside the switch:
    `MQTT_PORT` stays the plain listener's port wherever it is pinned -- compose pins
    it for the app -- so turning `MQTT_TLS` on cannot leave the server speaking TLS
    to a listener that does not.
    """
    return tls_port if tls.strip().lower() in _MQTT_TLS_ON else plain_port


def _env_choice(name: str, default: str, choices: tuple[str, ...]) -> str:
    """The variable's value when it is one of ``choices`` (any case), else ``default``."""
    value = os.getenv(name, "").strip().lower()
    return value if value in choices else default


def _env_truthy(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on", "dev"}


def _env_token(*names: str) -> str:
    """The first of ``names`` that holds more than whitespace, trimmed; empty when none does.

    A token is never whitespace, so a blank one counts as unset: the channel it
    belongs to stays off instead of logging in with a token the service rejects.
    """
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def _api_key() -> str:
    """``API_KEY``, or else the contents of the file ``API_KEY_FILE`` names.

    The file form is for a key a deployment generates or mounts rather than
    writes into its environment: compose's ``api-key`` service, or a Docker or
    Kubernetes secret. The variable wins where both are set. A named file that
    cannot be read is reported and counts as no key, which a wide bind then
    refuses to start with.
    """
    key = os.getenv("API_KEY", "")
    if key:
        return key
    path = os.getenv("API_KEY_FILE", "").strip()
    if not path:
        return ""
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        warnings.warn(
            f"API_KEY_FILE={path!r} could not be read ({exc}); running with no API key.",
            RuntimeWarning,
            stacklevel=2,
        )
        return ""


def _bedrock_region() -> str:
    """``BEDROCK_REGION``, else ``AWS_REGION``, else empty for botocore to decide.

    ``AWS_REGION`` is what Lambda, ECS and CodeBuild set and what the AWS CLI and
    the other SDKs read; botocore reads only ``AWS_DEFAULT_REGION`` and the
    profile's region, so a host that sets ``AWS_REGION`` alone would have none.
    """
    for variable in ("BEDROCK_REGION", "AWS_REGION"):
        if region := os.getenv(variable, "").strip():
            return region
    return ""


def _dashboard_port() -> int:
    """The port the dashboard is served on, from either of the names it has had.

    ``MONITOR_PORT`` is the one the documentation and the compose files use.
    ``WS_PORT`` is the older one, read when the other is unset, so a setup that
    only ever set that keeps its port.
    """
    return _env_int("MONITOR_PORT", _env_int("WS_PORT", 8888))


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    value = value.strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        # Raised at *import*, so a stray character in one variable took the
        # process down with a traceback that named neither the variable nor the
        # value. Falling back keeps a typo from being fatal, and says which
        # setting was ignored.
        #
        # `warnings`, not `logging`: this module is imported before logging is
        # configured, so a log record here would go to the root handler-of-last-
        # resort and often nowhere at all.
        warnings.warn(
            f"{name}={value!r} is not a whole number — using {default} instead",
            RuntimeWarning,
            stacklevel=2,
        )
        return default


def _env_id_set(*names: str) -> frozenset[int]:
    """Parse a comma/space separated list of numeric ids from the first set var.

    Used for the social-channel sender allow-lists, where an empty result means
    "nobody is allowed" rather than "everybody" — the caller decides, but the
    parse never silently turns junk into an open door.
    """
    for name in names:
        raw = (os.getenv(name) or "").strip()
        if not raw:
            continue
        ids = set()
        for part in raw.replace(";", ",").replace(" ", ",").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                value = int(part)
            except ValueError:
                continue
            # 0 is the add-on's "not set" default, and no real account id is
            # <= 0 — treat it as absent so the channel stays in setup mode.
            if value > 0:
                ids.add(value)
        if ids:
            return frozenset(ids)
    return frozenset()


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None:
        return default
    value = value.strip()
    if not value:
        return default
    return float(value)


_QUOTES = ('"', "'")


def _unquote(value: str) -> str:
    """Strip surrounding quotes, whether or not they are matched.

    Quoting the whole value is a reasonable thing to write, and several ways of
    setting one keep the quotes as part of the value — Windows `set VAR="…"`,
    Docker's `env_file`, an unbalanced quote in a hand-edited `.env`. For a
    model or provider name that quote travels all the way to the API, which
    answers `404 … model: claude-sonnet-4-6"` for a name that all but exists.
    A quote is never legitimate in those values, so removing it costs nothing.
    """
    value = value.strip()
    # `startswith`, not `value[:1] in _QUOTES`: an empty slice is "in" every
    # string, so the slice form spins forever once the value is exhausted.
    while value.startswith(_QUOTES):
        value = value[1:].strip()
    while value.endswith(_QUOTES):
        value = value[:-1].strip()
    return value


def _env_name(name: str, default: str) -> str:
    """Identifier-shaped env var (provider, model) — unquoted and trimmed."""
    return _unquote(os.getenv(name, "") or "") or default


def _env_opt_float(name: str) -> float | None:
    """Float env var where unset/empty means None (no override)."""
    value = os.getenv(name)
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    return float(value)


DEV_MODE = _env_truthy("WACTORZ_DEV_MODE")

#: Largest request body any HTTP endpoint accepts. Nothing here uploads — the
#: biggest legitimate body is a chat message or a spawn config, both far under
#: this. aiohttp defaults to 1 MiB, which is generous for an API with no upload
#: route, and it applies per request on a surface that has no authentication.
MAX_REQUEST_BYTES = 256 * 1024


def _bind_host() -> str:
    """The interface every HTTP/WebSocket server listens on.

    Defaults to loopback. Most installs are single-host and should never have
    been reachable from the network — the previous default served the dashboard
    and the whole API to the LAN out of the box.

    A container publishes its own ports and a process cannot see its own port
    mappings, so a process bound to loopback inside one is unreachable through
    them. Both shipped deployments therefore set this explicitly to `0.0.0.0`
    and declare `WACTORZ_EXPOSED_OK=1` alongside it; a hand-rolled container
    must do the same.
    """
    return os.getenv("WACTORZ_BIND_HOST", "").strip() or "127.0.0.1"


#: Whether chat file attachments may be uploaded. On by default now that the
#: feature is complete, and still a flag: the endpoint writes caller-supplied
#: bytes to disk, kept for as long as a chat message refers to them, and a
#: deployment that does not want attachment storage there turns it off.  Like
#: every other route it is unauthenticated, so an install exposed beyond its own
#: network has an open 25 MB write endpoint until authentication lands.
UPLOADS_ENABLED = os.getenv("WACTORZ_UPLOADS", "1").strip().lower() not in ("", "0", "false", "no")

#: Largest single upload. Matches the limit the browser enforces before sending,
#: so a file the UI accepts is not refused by the server.
UPLOAD_MAX_BYTES = _env_int("WACTORZ_UPLOAD_MAX_BYTES", 25 * 1024 * 1024)

#: Largest agent state a migration ships, as JSON. The snapshot goes over MQTT,
#: waits in the outbox while the broker is away, and is parsed in one piece by
#: the node that receives it, which may be a Raspberry Pi. A migration over the
#: limit is refused before the agent is stopped. 0 sets no limit.
MIGRATION_MAX_STATE_BYTES = _env_int("WACTORZ_MIGRATION_MAX_STATE_BYTES", 8 * 1024 * 1024)

#: Largest total of blobs -- models, arrays, bytes -- a migration carries beside
#: that JSON, and the largest blob a machine accepts from another. They travel
#: in chunks and are written to disk as they arrive, so this bounds the disk a
#: migration takes and how long it runs, not memory. Read on main and on each
#: node alike. A migration over the limit leaves the agent where it was. 0 sets
#: no limit.
MIGRATION_MAX_BLOB_BYTES = _env_int("WACTORZ_MIGRATION_MAX_BLOB_BYTES", 64 * 1024 * 1024)

#: Largest artifact -- a model kept with `wactorz-artifacts` -- main sends a node
#: and a node accepts. It goes in chunks over MQTT and is written to disk as it
#: arrives, so this bounds the disk and the time a transfer takes, not memory; a
#: broker holding messages for a node that is away holds this much for it too.
#: Read on main and on each node alike. 0 sets no limit.
ARTIFACT_MAX_BYTES = _env_int("WACTORZ_ARTIFACT_MAX_BYTES", 256 * 1024 * 1024)

#: How much a node keeps of the artifacts it has fetched. Past it, those no agent
#: on the node names are deleted, the least recently used first; one an agent
#: names is kept whatever the total. 0 keeps everything.
NODE_ARTIFACT_CACHE_BYTES = _env_int("WACTORZ_NODE_ARTIFACT_CACHE_BYTES", 1024 * 1024 * 1024)

#: How many days of recorded readings main keeps under its data directory
#: (docs/design/data-storage.md). Past it, an hour of a source is removed, unless
#: a stored model says it was trained on it. 0 keeps everything, which is the
#: default: letting data go is a choice an install makes.
DATA_RETENTION_DAYS = _env_float("WACTORZ_DATA_RETENTION_DAYS", 0.0)
#: How often main holds each shadow trial against its model's promotion policy,
#: in seconds (docs/design/promotion-policy.md). A trial is days long, so a few
#: minutes is plenty; a test sets it short.
POLICY_CHECK_S = max(5.0, _env_float("WACTORZ_POLICY_CHECK_S", 600.0))

#: How often the drift agent reads a model's windows and runs its tests, in
#: seconds (docs/design/drift.md), unless the agent was spawned with its own
#: ``check_s``. A window is a day long, so a few minutes is plenty.
DRIFT_CHECK_S = max(5.0, _env_float("WACTORZ_DRIFT_CHECK_S", 600.0))

#: How many days each store is kept before its old rows are deleted; 0 keeps it
#: for ever. The job that applies them is `wactorz/retention.py`.
#:
#: The chat history the dashboard shows. A year: long enough that nobody loses a
#: conversation they still remember, short enough that a chatty install does not
#: fill a Raspberry Pi's card over its life. An attached file goes with the last
#: message that refers to it.
RETENTION_CHAT_DAYS = _env_int("WACTORZ_RETENTION_CHAT_DAYS", 365)
#: Sensor readings, detections, Home Assistant state changes and actuations. The
#: time-series collector agent prunes the same tables by its own
#: `retention_days`, so with both running the shorter window is the one that holds.
RETENTION_TIMESERIES_DAYS = _env_int("WACTORZ_RETENTION_TIMESERIES_DAYS", 365)
#: Messages the broker never accepted. Until delivered they are kept, and
#: replayed on every start — for ever, for one that never can be. A week outlasts
#: any outage worth waiting for, and each one expired is logged with its topic.
RETENTION_OUTBOX_DAYS = _env_int("WACTORZ_RETENTION_OUTBOX_DAYS", 7)
#: The per-minute samples of every agent and node the dashboard's trends read.
#: A week shows a pattern across days; with a few dozen agents it is a few tens
#: of megabytes, which a Raspberry Pi's card holds without noticing.
RETENTION_METRICS_DAYS = _env_int("WACTORZ_RETENTION_METRICS_DAYS", 7)

#: What a node does with a control message not signed for it, once it holds a key.
#:
#: ``enforce``  refuses it.
#: ``warn``     acts on it and reports it in its heartbeat.
#:
#: Written into a node's ``.env`` by ``/deploy``, so it applies to a node from its
#: next deploy. A node deployed before signing holds no key and acts on everything
#: whichever this is. ``enforce`` is the default: a node that holds a key was
#: deployed by a main that signs every command it sends, so an unsigned one comes
#: from something else with access to the broker -- which is what signing is for.
#: ``warn`` is for finding out, from those reports, what an install sends that is
#: not signed before refusing it.
NODE_SIGNING_MODES = ("warn", "enforce")

#: The mode when none is set, or when the one set is not a mode.
DEFAULT_NODE_SIGNING = "enforce"


def _node_signing_mode() -> str:
    """The configured mode, or ``DEFAULT_NODE_SIGNING`` when unset or unrecognised."""
    value = _unquote(os.getenv("WACTORZ_NODE_SIGNING", "") or "").strip().lower()
    if not value:
        return DEFAULT_NODE_SIGNING
    if value not in NODE_SIGNING_MODES:
        # Named rather than ignored: a typo would otherwise leave every node on a
        # mode nobody chose.
        warnings.warn(
            f"WACTORZ_NODE_SIGNING={value!r} is not one of {', '.join(NODE_SIGNING_MODES)} "
            f"— using {DEFAULT_NODE_SIGNING!r}",
            RuntimeWarning,
            stacklevel=2,
        )
        return DEFAULT_NODE_SIGNING
    return value


NODE_SIGNING = _node_signing_mode()

#: This install's namespace as set: the one topic level Wactorz's own topics go
#: under (`wactorz.core.topics`), so that installs sharing a broker do not see
#: each other's control traffic. "" for none, which is also what a value of only
#: whitespace or quotes comes to. Kept as written: whether it can be used is
#: `wactorz.core.topics.NAMESPACE_REFUSAL`, and main and a node refuse to start
#: with one that cannot. Written into a node's ``.env`` by ``/deploy``.
NAMESPACE = _unquote(os.getenv("WACTORZ_NAMESPACE", "") or "")

#: How many model calls a minute main's bridge answers for one node, after a
#: burst of as many. Past it a call is refused at once, saying why, rather than
#: queued: an agent on a node -- often code the model wrote -- that calls in a
#: loop would otherwise spend main's budget as fast as the provider answers. 0
#: sets no limit.
BRIDGE_CALLS_PER_MINUTE = _env_int("WACTORZ_BRIDGE_CALLS_PER_MINUTE", 60)

#: How many pages of main's history (``query_ts`` and the like on a node) the
#: bridge answers for one node a minute, after a burst of as many. A page holds
#: as many rows as fit in one broker message. 0 sets no limit.
BRIDGE_HISTORY_PAGES_PER_MINUTE = _env_int("WACTORZ_BRIDGE_HISTORY_PAGES_PER_MINUTE", 600)

#: The node model-written code runs on when its spawn names none. Unset, it is
#: ``sandbox`` whenever a node by that name exists (see ``wactorz-node
#: setup-local``) and main otherwise; ``main`` keeps such code on main, where it
#: has every credential main holds.
MODEL_CODE_NODE = _unquote(os.getenv("WACTORZ_MODEL_CODE_NODE", "") or "").strip()

#: What happens when a spawn the model wrote asks for main by name, while
#: ``WACTORZ_MODEL_CODE_NODE`` sends model-written code elsewhere: ``ask`` the
#: operator on the dashboard, ``allow`` it, or refuse it (``never``).
MODEL_CODE_ON_MAIN_MODES = ("ask", "allow", "never")

#: The mode when none is set, or when the one set is not a mode.
DEFAULT_MODEL_CODE_ON_MAIN = "ask"


def _model_code_on_main() -> str:
    """The configured mode, or ``DEFAULT_MODEL_CODE_ON_MAIN`` when unset or unrecognised."""
    value = _unquote(os.getenv("WACTORZ_MODEL_CODE_ON_MAIN", "") or "").strip().lower()
    if not value:
        return DEFAULT_MODEL_CODE_ON_MAIN
    if value not in MODEL_CODE_ON_MAIN_MODES:
        warnings.warn(
            f"WACTORZ_MODEL_CODE_ON_MAIN={value!r} is not one of "
            f"{', '.join(MODEL_CODE_ON_MAIN_MODES)} — using {DEFAULT_MODEL_CODE_ON_MAIN!r}",
            RuntimeWarning,
            stacklevel=2,
        )
        return DEFAULT_MODEL_CODE_ON_MAIN
    return value


MODEL_CODE_ON_MAIN = _model_code_on_main()

#: How a log line is written: ``text`` for a person reading it, ``json`` for a
#: collector that parses it.
LOG_FORMATS = ("text", "json")
DEFAULT_LOG_FORMAT = "text"


def log_format() -> str:
    """The format ``WACTORZ_LOG_FORMAT`` asks for, or the default when unset or unrecognised.

    Read when logging is set up rather than once at import, so it is in effect
    for whichever process sets logging up: the server, or a node.
    """
    value = _unquote(os.getenv("WACTORZ_LOG_FORMAT", "") or "").strip().lower()
    if not value:
        return DEFAULT_LOG_FORMAT
    if value not in LOG_FORMATS:
        # Named rather than ignored: a collector expecting JSON would otherwise
        # be handed text with nothing saying why.
        warnings.warn(
            f"WACTORZ_LOG_FORMAT={value!r} is not one of {', '.join(LOG_FORMATS)} "
            f"— using {DEFAULT_LOG_FORMAT!r}",
            RuntimeWarning,
            stacklevel=2,
        )
        return DEFAULT_LOG_FORMAT
    return value


#: Whether this deployment sits behind Home Assistant's ingress. Off unless the
#: add-on says so: the bypass below skips the origin and host checks, and a
#: deployment with no Supervisor must never offer it. Inferring it from the peer's
#: address is not enough — Docker's default pool covers the Supervisor's range, so
#: an ordinary network can land on it by coincidence.
INGRESS_ENABLED = os.getenv("WACTORZ_INGRESS", "0").strip().lower() not in ("", "0", "false", "no")

#: Addresses the Home Assistant ingress bypass is accepted from, comma-separated
#: CIDRs. Defaults to the Supervisor's own address, the one Home Assistant tells
#: add-ons to accept ingress from. Not the network around it: every other add-on
#: lives there too, and any of them can set the ingress header. The bypass exists
#: because Supervisor authenticates the user before proxying; a header alone
#: cannot show a request came from it.
INGRESS_PEERS = os.getenv("WACTORZ_INGRESS_PEERS", "").strip() or "172.30.32.2/32"

#: Extra browser origins allowed to call the API, comma-separated. The page the
#: server serves is always allowed; this is for a dashboard hosted elsewhere.
CORS_ORIGINS = os.getenv("WACTORZ_CORS_ORIGINS", "")

#: Extra hostnames this server answers to, comma-separated. Loopback names and
#: address literals are always accepted. A name that is neither is refused even
#: when it resolves here, because that is what a DNS rebinding attack looks
#: like — set this to reach the dashboard by an mDNS or LAN name.
ALLOWED_HOSTS = os.getenv("WACTORZ_ALLOWED_HOSTS", "")

#: Reverse proxies whose ``X-Forwarded-*`` headers are believed, comma-separated
#: addresses or CIDRs. Empty by default, and loopback is deliberately not implied:
#: a browser on this machine connects from loopback too, and a rebound page can
#: set these headers on its own same-origin requests without a preflight. Trusting
#: them from anyone would let that page name ``localhost`` and pass the host check.
TRUSTED_PROXIES = os.getenv("WACTORZ_TRUSTED_PROXIES", "")


@dataclass(frozen=True)
class DeployTarget:
    """One SSH deploy target — a remote machine ``/deploy <name>`` can bootstrap.

    Targets come from the environment and nowhere else. SSH credentials used to
    be typed into chat as ``/deploy <node> <host> <user> <password>``, which put
    the password into the reply stream, the persisted conversation history and
    every chat log that history feeds. A target read from the environment never
    travels through a message.

    ``password`` is ``repr=False``: a target that ends up in a log line, an
    exception message or a debugger dump must not render its own secret. Prefer
    ``key_path`` — password auth is supported because most Pi images ship with
    it, not because it is the better option.
    """

    name: str
    host: str = ""
    user: str = "pi"
    key_path: str = ""
    password: str = field(default="", repr=False)
    ssh_port: int = 22
    broker: str = ""
    broker_port: int = 1883
    #: Broker credentials for this node. Empty means "use the server's own" —
    #: resolved at the point of use, not here, because this dataclass is built
    #: inside the ``AppConfig(...)`` call where ``CONFIG`` is still unbound.
    #: Resolving late also keeps the secret out of a frozen, logged dataclass.
    broker_user: str = ""
    broker_password: str = field(default="", repr=False)
    #: Whether ``/deploy`` puts this node on TLS. Unset, it checks from the node that
    #: the broker answers TLS on ``broker_tls_port`` and keeps plain MQTT if not;
    #: ``on`` and ``off`` decide instead. See ``InstallerAgent._decide_node_tls``.
    broker_tls: str = ""
    broker_tls_port: int = 8883
    #: The node's own ``WACTORZ_EXTENSIONS``: which packages installed there it
    #: loads. Set per target, as ``/deploy`` rewrites the node's ``.env`` and a
    #: node's packages need not be main's.
    extensions: str = ""


def _env_slug(name: str) -> str:
    """Node name → the env-var infix it is configured under (``rpi-kitchen`` → ``RPI_KITCHEN``)."""
    return re.sub(r"[^A-Z0-9]+", "_", name.strip().upper()).strip("_")


#: Names that already mean main itself, in `/migrate` and on the dashboard, so a
#: node may not take them.
RESERVED_NODE_NAMES = frozenset({"local", "main"})

#: Characters a node name may not contain, because it becomes one level of an
#: MQTT topic: ``#`` and ``+`` are the wildcards, ``/`` is the level separator.
_NODE_NAME_FORBIDDEN = ("#", "+", "/")


def deploy_name_error(node_name: str) -> str | None:
    """Why ``node_name`` cannot name a node, or None if it can.

    The name is interpolated straight into the runner's MQTT topics
    (``nodes/<name>/heartbeat`` to publish, ``nodes/<name>/spawn`` to
    subscribe), so a wildcard or a separator in it produces a runner that
    connects to the broker and is then refused on every publish and every
    subscribe. It retries forever, never appears in ``/nodes``, and fills its
    log — while the deploy that started it reports success. Catching the name
    up front is the difference between an error and a silent non-working node.
    """
    name = (node_name or "").strip()
    if not name:
        return "Node name is empty."
    bad = [c for c in _NODE_NAME_FORBIDDEN if c in name]
    if bad:
        return (
            f"Node name {name!r} contains {' and '.join(repr(c) for c in bad)}, which "
            f"cannot appear in an MQTT topic — the runner would be refused by the "
            f"broker on every publish and subscribe. Rename the node without it.\n"
            f"Note: '#' with no space before it does not start a comment in a .env "
            f"file, so `DEPLOY_TARGETS=rpi-kitchen#,rpi-garage` names a node "
            f"'rpi-kitchen#'."
        )
    if name != node_name:
        return f"Node name {node_name!r} has leading or trailing whitespace."
    return None


def reserved_node_name_error(node_name: str) -> str | None:
    """Why ``node_name`` may not be given to a new node, or None if it may.

    A name that already means main, or one holding the address separator.
    Checked where a node is made -- ``/deploy`` and ``setup-local`` -- and not
    where one starts: a node already running under such a name keeps starting,
    and is renamed by deploying it again under another.
    """
    name = (node_name or "").strip()
    if name.lower() in RESERVED_NODE_NAMES:
        return (
            f"Node name {name!r} already means main itself: `/migrate <agent> {name}` moves an "
            "agent to main, and the dashboard lists main's agents under 'local'. Give the "
            "node another name; a node on main's own machine is usually 'sandbox'."
        )
    if "@" in name:
        return (
            f"Node name {name!r} contains '@', which separates an agent's name from its node "
            "in an address (name@node). Give the node a name without it."
        )
    return None


def _deploy_targets() -> tuple[DeployTarget, ...]:
    """Parse ``DEPLOY_TARGETS`` plus the ``DEPLOY_<NODE>_*`` block for each entry."""
    raw = (os.getenv("DEPLOY_TARGETS") or "").replace(";", ",")
    targets: list[DeployTarget] = []
    seen: set[str] = set()
    for entry in raw.split(","):
        node = entry.strip()
        slug = _env_slug(node)
        # A name that slugs to nothing ("---") has no env block to read, and a
        # duplicate would silently shadow the first — skip both rather than
        # build a target whose credentials come from somewhere unexpected.
        if not slug or slug in seen:
            continue
        seen.add(slug)
        targets.append(
            DeployTarget(
                name=node,
                host=os.getenv(f"DEPLOY_{slug}_HOST", "").strip(),
                user=os.getenv(f"DEPLOY_{slug}_USER", "").strip() or "pi",
                key_path=os.getenv(f"DEPLOY_{slug}_KEY", "").strip(),
                password=os.getenv(f"DEPLOY_{slug}_PASSWORD", ""),
                broker=os.getenv(f"DEPLOY_{slug}_BROKER", "").strip(),
                broker_port=_env_int(f"DEPLOY_{slug}_BROKER_PORT", 1883),
                ssh_port=_env_int(f"DEPLOY_{slug}_SSH_PORT", 22),
                broker_user=os.getenv(f"DEPLOY_{slug}_BROKER_USER", "").strip(),
                broker_password=os.getenv(f"DEPLOY_{slug}_BROKER_PASSWORD", ""),
                broker_tls=os.getenv(f"DEPLOY_{slug}_BROKER_TLS", "").strip(),
                broker_tls_port=_env_int(f"DEPLOY_{slug}_BROKER_TLS_PORT", 8883),
                extensions=os.getenv(f"DEPLOY_{slug}_EXTENSIONS", "").strip(),
            )
        )
    return tuple(targets)


@dataclass(frozen=True)
class AppConfig:
    """The settings a caller wants as a group, resolved once into `CONFIG`.

    Frozen because these describe the process rather than the moment: a caller
    that reads `CONFIG.port` halfway through a run gets what the process started
    with, and nothing can hand it something else. Anything that genuinely varies
    at runtime belongs in state, not here.

    Fields carry secrets -- API keys, broker and Home Assistant credentials -- so
    an instance is never serialised whole to a caller. `/api/config` names the
    handful of fields the browser needs and sends only those.
    """

    interface: str
    port: int
    llm_provider: str
    llm_model: str
    llm_api_key: str
    llm_overrides: str
    llm_temperature: float | None
    llm_max_retries: int
    llm_timeout_s: float
    ollama_url: str
    mqtt_host: str
    #: The port this server dials the broker on: `mqtt_tls_port` with TLS on.
    mqtt_port: int
    mqtt_username: str
    mqtt_password: str
    #: TLS for this server's own broker connections. See wactorz/core/mqtt_tls.py.
    mqtt_tls: str
    mqtt_tls_ca: str
    mqtt_tls_check_hostname: str
    mqtt_tls_port: int
    #: Where startup writes what a broker beside this server reads: its TLS
    #: certificate, and the node accounts and access list when those are on.
    #: Empty writes nothing.
    mqtt_broker_dir: str
    #: Whether a deployed node gets a broker account of its own, derived for it.
    #: Only for a broker Wactorz configures, which is where those accounts exist.
    node_accounts: bool
    #: Data topics every node's agents may use, beyond the conventional ones the
    #: access list already names. Comma-separated filters; `read:` before one
    #: makes it read-only. See wactorz/core/broker_accounts.py.
    node_topics: str
    #: Extensions whose own topics (``extensions/<name>/#``) every node's agents may
    #: read and publish, comma-separated names. A broker permission, nothing more:
    #: it loads no extension. See wactorz/core/broker_accounts.py.
    node_extension_topics: str
    #: Other accounts on the same broker that keep all of it once nodes exist:
    #: Home Assistant's, zigbee2mqtt's. Comma-separated; the server's own account
    #: is always one of them.
    broker_accounts: str
    ha_url: str
    ha_token: str
    ha_state_bridge_output_topic: str
    ha_state_bridge_domains: str
    ha_state_bridge_per_entity: bool
    discord_token: str
    discord_webhook_url: str
    telegram_token: str
    telegram_allowed_user_id: int
    ws_port: int
    #: Interface every HTTP/WebSocket server binds to. See _bind_host().
    bind_host: str
    nim_api_key: str
    nvidia_api_key: str
    #: The AWS region Bedrock is called in: ``BEDROCK_REGION``, else ``AWS_REGION``
    #: (which Lambda, ECS and the AWS CLI set, and botocore does not read); empty
    #: leaves it to botocore (``AWS_DEFAULT_REGION``, the profile's region).
    bedrock_region: str
    twilio_account_sid: str
    twilio_auth_token: str
    twilio_whatsapp_number: str
    api_key: str
    # Remote-node deployment. Targets are environment-only (see DeployTarget);
    # the host-key settings govern every SSH connection the installer makes.
    deploy_targets: tuple[DeployTarget, ...]
    deploy_known_hosts: str
    deploy_strict_host_keys: bool
    weather_default_location: str
    llm_cost_limit_usd: float
    llm_cost_limit_period: str
    energy_rate: float
    energy_currency: str
    openai_url: str
    # Social-channel safety. The allow-lists say who may talk to a bot at all;
    # empty means the channel refuses to start rather than serving everyone.
    discord_allowed_user_ids: frozenset[int]
    telegram_allowed_user_ids: frozenset[int]
    whatsapp_allowed_numbers: frozenset[str]
    social_rate_limit_per_min: int
    #: ``package.module:attr`` targets of agents this deployment brings, comma
    #: separated; the value of WACTORZ_AGENTS as given. See wactorz/plugins.py.
    agents_env: str
    #: ``package.module:attr`` targets of pipelines this deployment brings; the
    #: value of WACTORZ_PIPELINES as given. See wactorz/pipelines.py.
    pipelines_env: str
    #: The installed distributions whose entry points are loaded, or ``*`` for
    #: all; the value of WACTORZ_EXTENSIONS as given. See wactorz/installed.py.
    extensions_env: str
    #: Whether the Home Assistant agents start: ``auto`` (when HA_URL and
    #: HA_TOKEN are set), ``on``, or ``off``.
    ha_agents: str
    #: Start only the monitor and the agents this deployment brings: no
    #: orchestrator, catalogue or installer, so no model is needed.
    minimal: bool
    #: ``package.module:attr`` of the orchestrator that answers chat, in place
    #: of main or the model-free one; the value of WACTORZ_ORCHESTRATOR as
    #: given, empty for the default. See wactorz/orchestration.py.
    orchestrator_env: str


CONFIG = AppConfig(
    interface=os.getenv("INTERFACE", "rest" if DEV_MODE else "cli"),
    port=_env_int("PORT", 8080 if DEV_MODE else 8000),
    llm_provider=_env_name("LLM_PROVIDER", "anthropic"),
    llm_model=_env_name("LLM_MODEL", "claude-sonnet-4-6"),
    llm_api_key=os.getenv("LLM_API_KEY", ""),
    # Per-call-site model overrides, e.g. "intent=ollama:qwen3:4b,planner=anthropic:claude-sonnet-4-6".
    # See wactorz/llm_factory.py for the site list and format.
    llm_overrides=os.getenv("LLM_OVERRIDES", ""),
    # Sampling temperature for every LLM call (0.0 = deterministic). Unset or
    # empty keeps each provider's own default (the previous behavior).
    llm_temperature=_env_opt_float("LLM_TEMPERATURE"),
    # Retries after a failed LLM attempt, and the seconds one attempt may take.
    # 0 retries makes the first failure the answer; a 0 timeout waits on the
    # provider SDK's own default instead. See wactorz/agents/llm/retry.py.
    llm_max_retries=_env_int("LLM_MAX_RETRIES", 2),
    llm_timeout_s=_env_float("LLM_TIMEOUT_S", 300.0),
    ollama_url=os.getenv("OLLAMA_URL", "http://localhost:11434"),
    bind_host=_bind_host(),
    mqtt_host=os.getenv("MQTT_HOST", "localhost"),
    mqtt_port=mqtt_dial_port(
        os.getenv("MQTT_TLS", ""), _env_int("MQTT_PORT", 1883), _env_int("MQTT_TLS_PORT", 8883)
    ),
    mqtt_username=os.getenv("MQTT_USERNAME", ""),
    mqtt_password=os.getenv("MQTT_PASSWORD", ""),
    mqtt_tls=os.getenv("MQTT_TLS", ""),
    mqtt_tls_ca=os.getenv("MQTT_TLS_CA", ""),
    mqtt_tls_check_hostname=os.getenv("MQTT_TLS_CHECK_HOSTNAME", ""),
    mqtt_tls_port=_env_int("MQTT_TLS_PORT", 8883),
    mqtt_broker_dir=os.getenv("MQTT_BROKER_DIR", "").strip(),
    node_accounts=_env_truthy("WACTORZ_NODE_ACCOUNTS"),
    node_topics=os.getenv("WACTORZ_NODE_TOPICS", "").strip(),
    node_extension_topics=os.getenv("WACTORZ_NODE_EXTENSION_TOPICS", "").strip(),
    broker_accounts=os.getenv("WACTORZ_BROKER_ACCOUNTS", "").strip(),
    ha_url=os.getenv("HA_URL", ""),
    ha_token=os.getenv("HA_TOKEN", ""),
    ha_state_bridge_output_topic=os.getenv(
        "HA_STATE_BRIDGE_OUTPUT_TOPIC", "homeassistant/state_changes"
    ),
    ha_state_bridge_domains=os.getenv("HA_STATE_BRIDGE_DOMAINS", ""),
    ha_state_bridge_per_entity=_env_truthy("HA_STATE_BRIDGE_PER_ENTITY"),
    # Also accept the shorter DISCORD_TOKEN / TELEGRAM_TOKEN names.
    discord_token=_env_token("DISCORD_BOT_TOKEN", "DISCORD_TOKEN"),
    discord_webhook_url=os.getenv("DISCORD_WEBHOOK_URL", "").strip(),
    telegram_token=_env_token("TELEGRAM_BOT_TOKEN", "TELEGRAM_TOKEN"),
    telegram_allowed_user_id=_env_int("TELEGRAM_ALLOWED_USER_ID", 0),
    ws_port=_dashboard_port(),
    nim_api_key=os.getenv("NIM_API_KEY", ""),
    nvidia_api_key=os.getenv("NVIDIA_API_KEY", ""),
    bedrock_region=_bedrock_region(),
    twilio_account_sid=os.getenv("TWILIO_ACCOUNT_SID", ""),
    twilio_auth_token=os.getenv("TWILIO_AUTH_TOKEN", ""),
    twilio_whatsapp_number=os.getenv("TWILIO_WHATSAPP_NUMBER", ""),
    api_key=_api_key(),
    deploy_targets=_deploy_targets(),
    # Empty means "<state dir>/known_hosts", resolved at connect time so the
    # path follows WACTORZ_STATE_DIR instead of freezing the import-time value.
    deploy_known_hosts=os.getenv("DEPLOY_KNOWN_HOSTS", "").strip(),
    # Off by default: turning it on makes the first deploy to any machine fail
    # until its key is in the known-hosts file, which would break every existing
    # install. Off still verifies — it just learns an unknown key on first
    # contact instead of refusing it. See installer_agent._ssh_kwargs.
    deploy_strict_host_keys=_env_truthy("DEPLOY_STRICT_HOST_KEYS"),
    weather_default_location=os.getenv("WEATHER_DEFAULT_LOCATION", "London"),
    llm_cost_limit_usd=_env_float("LLM_COST_LIMIT_USD", 0.0),
    llm_cost_limit_period=os.getenv("LLM_COST_LIMIT_PERIOD", "monthly"),
    energy_rate=_env_float("ENERGY_RATE", 0.138),
    energy_currency=os.getenv("ENERGY_CURRENCY", "EUR"),
    openai_url=os.getenv("OPENAI_URL", ""),
    discord_allowed_user_ids=_env_id_set("DISCORD_ALLOWED_USER_IDS", "DISCORD_ALLOWED_USER_ID"),
    # TELEGRAM_ALLOWED_USER_ID (singular) predates the list form; still honored.
    telegram_allowed_user_ids=_env_id_set("TELEGRAM_ALLOWED_USER_IDS", "TELEGRAM_ALLOWED_USER_ID"),
    whatsapp_allowed_numbers=frozenset(
        n.strip()
        for n in (os.getenv("WHATSAPP_ALLOWED_NUMBERS", "") or "").replace(";", ",").split(",")
        if n.strip()
    ),
    social_rate_limit_per_min=_env_int("SOCIAL_RATE_LIMIT_PER_MIN", 12),
    agents_env=os.getenv("WACTORZ_AGENTS", ""),
    pipelines_env=os.getenv("WACTORZ_PIPELINES", ""),
    extensions_env=os.getenv("WACTORZ_EXTENSIONS", ""),
    ha_agents=_env_choice("WACTORZ_HA_AGENTS", "auto", ("auto", "on", "off")),
    minimal=_env_truthy("WACTORZ_MINIMAL"),
    orchestrator_env=os.getenv("WACTORZ_ORCHESTRATOR", "").strip(),
)


def anthropic_api_key(shared_key: str) -> str | None:
    """The key to give Anthropic's client; None for it to use ``ANTHROPIC_AUTH_TOKEN``.

    That is ``ANTHROPIC_API_KEY``, or else ``shared_key``. The client reads the
    bearer token itself, but only when it is given no key at all: an empty one
    counts as a key, and is sent in the token's place.
    """
    key = os.getenv("ANTHROPIC_API_KEY") or shared_key
    return None if not key and os.getenv("ANTHROPIC_AUTH_TOKEN") else key


def deploy_target(node_name: str) -> DeployTarget | None:
    """The configured target for ``node_name``, or None if it isn't configured.

    Matching is on the slug, so ``/deploy rpi-kitchen`` and ``/deploy RPi Kitchen``
    both find the target configured under ``DEPLOY_RPI_KITCHEN_*``.
    """
    slug = _env_slug(node_name)
    if not slug:
        return None
    return next((t for t in CONFIG.deploy_targets if _env_slug(t.name) == slug), None)


def deploy_target_for_host(host: str) -> DeployTarget | None:
    """The configured target whose ``host`` matches, or None.

    Lets the installer re-authenticate to a node it only knows by address —
    the installer's node actions may be given a host rather than a node name.
    """
    host = (host or "").strip().lower()
    if not host:
        return None
    return next((t for t in CONFIG.deploy_targets if t.host.strip().lower() == host), None)


def deploy_target_names() -> list[str]:
    """Configured target names, for usage/error messages."""
    return [t.name for t in CONFIG.deploy_targets]


def deploy_env_prefix(node_name: str) -> str:
    """The env-var prefix a target for ``node_name`` is read from.

    ``deploy_env_prefix("rpi-kitchen")`` → ``"DEPLOY_RPI_KITCHEN"``, so the
    "not configured" messages can name the exact variables to set.
    """
    return f"DEPLOY_{_env_slug(node_name)}"


def deploy_target_help(node_name: str) -> str:
    """Why ``node_name`` was refused, and the env block that would configure it.

    Lives here rather than in a chat module because every surface that offers
    ``/deploy`` — web chat, the main actor's stream, the CLI — has to say the
    same thing, and what it says is a list of environment variable names.
    """
    configured = deploy_target_names()
    known = ", ".join(configured) if configured else "(none configured)"
    prefix = deploy_env_prefix(node_name)
    return (
        f"'{node_name}' is not a configured deploy target.\n"
        f"Configured targets: {known}\n\n"
        f"Deploy targets are set in the environment, not in chat:\n"
        f"  DEPLOY_TARGETS={node_name}\n"
        f"  {prefix}_HOST=192.168.1.50\n"
        f"  {prefix}_USER=pi\n"
        f"  {prefix}_KEY=/path/to/private_key   # or {prefix}_PASSWORD\n"
        f"  {prefix}_BROKER=192.168.1.10"
    )
