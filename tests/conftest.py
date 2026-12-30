# SPDX-License-Identifier: Apache-2.0
"""Suite-wide fixtures.

The point of the fixture below is that a test run must not depend on the machine
it runs on. `wactorz.config` reads a developer's `.env`, so ambient settings leak
into tests that believe they are fully injected — and the failure mode is
confusing rather than loud: the test looks wrong, not the environment.
"""

import ipaddress
import pathlib
import socket
import sys
import time
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest

from wactorz import app, config, llm_factory
from wactorz.agents import llm_agent
from wactorz.agents.llm import refusals as llm_refusals
from wactorz.core import mqtt, pip
from wactorz.core.persistence.stores import Stores
from wactorz.ext import tts as tts_extension
from wactorz.node import state as node_state
from wactorz.web import cost as web_cost
from wactorz.web import db_writer, throttle
from wactorz.web import questions as web_questions
from wactorz.web import runtime as web_runtime
from wactorz.web import withdrawals as web_withdrawals


@pytest.fixture(autouse=True)
def _no_learned_refusals() -> Iterator[None]:
    """Start each test with no model known to refuse a setting (`llm.refusals`).

    The store is process-wide, as it is meant to be in a running system; a test
    that taught it one model's refusal would otherwise change what the next test
    sends to the same model.
    """
    llm_refusals.forget()
    yield
    llm_refusals.forget()


@pytest.fixture(autouse=True)
def _no_pending_package_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test a fresh interpreter's package-restart state."""
    monkeypatch.setattr(pip, "_RESTART_REQUIRED", set())


@pytest.fixture(autouse=True)
def _no_ambient_llm_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ignore any `LLM_OVERRIDES` from the developer's environment or `.env`.

    Call sites resolve their provider through `provider_for(site, default)`,
    which returns a *real* provider built from the override table when the site
    has an entry — silently discarding the fake a test injected. A developer
    with `LLM_OVERRIDES="intent=ollama:llama3"` set therefore saw the routing
    and actuator tests fail against a live Ollama, while CI (which has no
    `.env`) stayed green.

    The override table is neutralised at its source rather than on `CONFIG`,
    which is a frozen dataclass. Tests that *want* overrides still pass them
    explicitly via `provider_for(..., overrides=...)`, which takes precedence.
    """
    monkeypatch.setattr(llm_factory, "parse_overrides", lambda _spec: {})


@pytest.fixture(autouse=True)
def _no_writes_to_the_real_state_dir(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point every store at a temp directory for the duration of a test.

    `resolve_state_dir()` falls back to `./state` — the directory a developer's
    own install writes to. An `Actor` built without an explicit
    `persistence_dir` therefore persists into it, and the damage is not
    theoretical or subtle: a `MainActor` constructed in a test wrote the test's
    own scripted conversation into `state/main/state.pkl`, where it then showed
    up in the running dashboard as a chat nobody had. It survived a chat reset,
    because the reset clears the database rows and the pickle keeps its own
    copy.

    Isolating the directory rather than fixing the call sites that forget: a
    forgotten `persistence_dir` is invisible in review — the test passes either
    way — and one is added every time someone constructs an actor.
    """
    monkeypatch.setenv("WACTORZ_STATE_DIR", str(tmp_path / "state"))


@pytest.fixture(autouse=True)
def _no_ambient_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ignore an `API_KEY` from the developer's environment or `.env`.

    `wactorz.config` reads the repo's `.env`, so a developer who sets a key —
    to try the sign-in page, say — turns every test that expects an open server
    into a 401. Sixteen of them, in files that have nothing to do with auth, all
    failing for a reason that is nowhere in the diff.

    CI never sees it, which is the worst shape for this kind of thing: green
    there, broken only on the machine of whoever is working on the feature.

    Tests that want a key set one explicitly and win, because this only replaces
    the default.
    """
    monkeypatch.setattr(config, "CONFIG", replace(config.CONFIG, api_key=""))


@pytest.fixture(autouse=True)
def _a_fresh_db_writer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test a writer of its own, so nothing one queued is written in another."""
    monkeypatch.setattr(db_writer, "writer", db_writer.DbWriter())
    monkeypatch.setattr(web_cost, "_stored", web_cost.StoredTotals())


@pytest.fixture(autouse=True)
def _a_fresh_key_throttle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test an allowance of its own for wrong keys.

    The running server's throttle is one object per process and every test client
    calls from the same address, so wrong keys in one test would refuse the next.
    """
    monkeypatch.setattr(throttle, "throttle", throttle.LoginThrottle())


#: The settings that put broker connections on TLS.
_TLS_VARIABLES = (
    "MQTT_TLS",
    "MQTT_TLS_CA",
    "MQTT_TLS_CHECK_HOSTNAME",
    "MQTT_TLS_PORT",
    "MQTT_BROKER_DIR",
    "WACTORZ_NODE_ACCOUNTS",
)


@pytest.fixture(autouse=True)
def _no_ambient_broker_tls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ignore broker TLS settings from the developer's environment or `.env`.

    `CONFIG` is built from them at import, after `load_dotenv` put a developer's
    `.env` into the environment. A developer trying TLS with `MQTT_TLS=1` there
    would otherwise turn every test that fakes the broker client into a failure
    about a CA file.

    Both are reset: the variables removed, so a test that builds its own config
    or starts a process starts plain, and `CONFIG` put back to plain MQTT on the
    plain port. Tests that want TLS set it explicitly, and win.
    """
    for variable in (*_TLS_VARIABLES, "MQTT_USERNAME", "MQTT_PASSWORD"):
        monkeypatch.delenv(variable, raising=False)
    plain = {
        "mqtt_tls": "",
        "mqtt_tls_ca": "",
        "mqtt_tls_check_hostname": "",
        "mqtt_broker_dir": "",
        "node_accounts": False,
        "mqtt_port": config._env_int("MQTT_PORT", 1883),
        # The broker account too: a deploy checks the account a node would get
        # against the broker, and a developer's own credentials in `.env` would
        # otherwise send that check to a real socket from inside a test.
        "mqtt_username": "",
        "mqtt_password": "",
    }
    # Every module that imported the name, not just `config`: `from ..config import
    # CONFIG` binds the object into that module, and replacing it here alone leaves
    # those reading the developer's own settings.
    #
    # By the type's *name*, not the type: `tests/test_dev_mode_defaults.py` reloads
    # `wactorz.config`, which builds a second `AppConfig` class, and an `isinstance`
    # check against the current one then silently matches nothing -- leaving the
    # settings ambient in whichever files ran after it, under a random order.
    for module in list(sys.modules.values()):
        ambient = getattr(module, "CONFIG", None)
        if ambient is None or type(ambient).__name__ != "AppConfig":
            continue
        monkeypatch.setattr(module, "CONFIG", replace(ambient, **plain))


#: The real lookup, for this machine's own names.
real_getaddrinfo = socket.getaddrinfo


def _is_this_machine(host: Any) -> bool:
    """Whether looking ``host`` up asks nobody: an address already, or this machine's name."""
    name = host.decode() if isinstance(host, bytes) else str(host or "")
    try:
        ipaddress.ip_address(name.partition("%")[0] or "127.0.0.1")
    except ValueError:
        return name.lower() in ("localhost", socket.gethostname().lower())
    return True


@pytest.fixture(autouse=True)
def _no_name_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer that a name does not exist, instead of asking the network for it.

    The answer would depend on where the tests run, and can take long enough to
    time a test out: a ``.local`` name is asked of the whole local network, and
    the lookup runs on a thread that closing the event loop waits for.
    """

    def _lookup(host: Any, *args: Any, **kwargs: Any) -> Any:
        if _is_this_machine(host):
            return real_getaddrinfo(host, *args, **kwargs)
        raise socket.gaierror(socket.EAI_NONAME, f"no name lookups in tests ({host})")

    def _name_of(host: Any) -> Any:
        raise socket.herror(1, f"no name lookups in tests ({host})")

    monkeypatch.setattr(socket, "getaddrinfo", _lookup)
    # The other way round, an address to its name: what `socket.getfqdn` asks,
    # which then answers with the name this machine has for itself.
    monkeypatch.setattr(socket, "gethostbyaddr", _name_of)


#: The real factory, for the tests that exist to exercise it.
real_mqtt_client = mqtt.mqtt_client


@pytest.fixture(autouse=True)
def _no_ambient_broker(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never open a real MQTT connection from a test.

    Two problems, one cause. A broker running on the default port
    results in tests quietly connecting to it, so what is exercised depends on
    whether mosquitto happens to be up. And where no broker is listening,
    an actor's command listener still builds an ``aiomqtt.Client`` before the
    connection failed; cancelling the listener mid-attempt leaves that client to
    be finalised after the loop ia closed, which paho reports at the end of a
    run as a wall of "Event loop is closed".

    Refusing at the factory means no client object is ever constructed. Callers
    treat it as a broker that is down, which they already handle. A test that
    wants to drive the connection substitutes its own factory, and wins — this
    fixture only sets the default.

    ⚠ **Every module that imported the name needs patching, not just the one
    that defines it.** A dozen modules do ``from ..core.mqtt import
    mqtt_client``, which binds the function into their own namespace; replacing
    it on `wactorz.core.mqtt` leaves all of those pointing at the real one. That
    gap is invisible on a machine with a broker running, where the test connects
    and passes, and shows up only where nothing is listening.
    """

    if request.node.get_closest_marker("real_mqtt_client"):
        return

    def _refuse(hostname: str, port: int, **_kwargs: Any) -> None:
        raise ConnectionRefusedError(f"no broker in tests ({hostname}:{port})")

    monkeypatch.setattr(mqtt, "mqtt_client", _refuse)
    for module in list(sys.modules.values()):
        # Only bindings still pointing at the real factory: a module that has
        # already substituted its own is a test driving the connection.
        if getattr(module, "mqtt_client", None) is real_mqtt_client:
            monkeypatch.setattr(module, "mqtt_client", _refuse)


@pytest.fixture(autouse=True)
def _no_live_voice_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never ask Microsoft's voice service for its voice list from a test.

    The TTS extension warms its voice cache when the web app starts, and that
    warm-up is a real HTTPS request. Every test that serves the monitor app
    made it, so each one reached out to the internet and took most of a second
    to start — work no assertion looked at.

    Refused rather than answered: the extension already treats a failed fetch
    as an empty list, which is the case a test without a network is really in.
    """
    edge_tts = getattr(tts_extension, "edge_tts", None)
    if edge_tts is None:
        return

    async def _refuse(*_args: Any, **_kwargs: Any) -> None:
        raise ConnectionRefusedError("no voice service in tests")

    monkeypatch.setattr(edge_tts, "list_voices", _refuse)


@pytest.fixture(autouse=True)
def _no_live_price_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never download the model price list when an agent starts in a test.

    Every LLM agent's `on_start` schedules a fetch of LiteLLM's pricing catalogue
    from GitHub, so a test that starts main or any conversational agent reached
    out to the internet in a background task no assertion waited on.

    Replaced at the call site, not at its definition, so the tests of the fetch
    itself still reach the real function.
    """

    async def _skip() -> None:
        return None

    monkeypatch.setattr(llm_agent, "refresh_pricing", _skip)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "real_mqtt_client: leave wactorz.core.mqtt.mqtt_client alone — for tests of the factory",
    )


@pytest.fixture(autouse=True)
def _no_leaked_stores() -> Iterator[None]:
    """Put the process-wide stores back the way the test found them.

    `Stores` is module state: `install_stores` sets it and only `close_stores`
    unsets it, so a test that installs a database and does not close it leaves
    that database installed for everything after it.

    That is not theoretical. `events.snapshot()` reads **two** different database
    globals — `runtime.db` for most of its figures, and `Stores.db` through
    `get_global_alltime_cost()` for the all-time spend. A test that resets
    `runtime.db` looks isolated and is not: a leaked `Stores.db` still carries
    the previous test's spend into the headline total, so the snapshot reports a
    number nothing in that test produced.

    Restoring rather than clearing, so a test that installs stores on purpose
    still sees them for its own duration.
    """
    saved = (Stores.db, Stores.pickle)
    yield
    if Stores.db is not None and Stores.db is not saved[0]:
        Stores.db.close()  # don't leak the handle a test left installed
    Stores.db, Stores.pickle = saved
    Stores.memory.clear()


@pytest.fixture(autouse=True)
def _no_leaked_tombstones(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with no agent marked deleted and no reset under way.

    The server ignores every heartbeat and event from an agent id it has marked
    deleted, and everything at all while a factory reset runs. Tests reuse the
    same few ids, so one left marked by an earlier test makes a later test's
    heartbeat vanish, and which test fails then depends on the random order.
    """
    monkeypatch.setattr(web_runtime, "deleted_agent_ids", [])
    monkeypatch.setattr(web_runtime, "hard_resetting", False)


@pytest.fixture(autouse=True)
def _no_leaked_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with no system started, and nothing held for one to decide.

    Which profile started is latched once, process-wide, and the books and
    withdrawals heard before then are held for it. A test that runs a system
    leaves the latch set and could leave something held, and a later test on
    the same worker would then see its messages admitted, or held, by a rule
    it did not choose.
    """
    monkeypatch.setattr(web_runtime, "started_with_main", None)
    monkeypatch.setattr(web_questions, "_held", OrderedDict())
    monkeypatch.setattr(web_questions, "_admitted", {})
    monkeypatch.setattr(web_withdrawals, "_held", OrderedDict())


@pytest.fixture(autouse=True)
def _no_leaked_system(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with no system running in this process.

    Building one records it process-wide until it is shut down, which a test of
    building it alone never does. The signal handler asks that system whether it
    is stopping already, so a later test on the same worker would have its stop
    request answered by a system it did not start.
    """
    monkeypatch.setattr(app, "_current_system", None)


@pytest.fixture(autouse=True)
def _no_questions_seen_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with no question seen asked, so no answer is known by chance.

    The server keeps the options each chat message offered, process-wide, and
    checks an answer to a question with no book against them. A chat message one
    test parsed would otherwise make an answer in a later test on the same worker
    pass or fail by the order the tests ran in.
    """
    monkeypatch.setattr(web_questions, "_offered", OrderedDict())


@pytest.fixture(autouse=True)
def _no_leaked_node_state_writes() -> Iterator[None]:
    """Write what a test left queued for a node's state files before the next starts.

    A node writes every agent's state file through one writer for the process,
    a moment after each save. A test that stops a node's agents queues their
    last save there, and without this it lands during whichever test runs next
    on that worker: one that counts the writes it makes then counts a stranger's.
    """
    yield
    node_state.flush_states()


@pytest.fixture(name="machine_in_athens")
def machine_in_athens_fixture(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """This process with Athens as the machine's own zone."""
    if not hasattr(time, "tzset"):
        pytest.skip("the zone of a process cannot be set on this platform")
    monkeypatch.setenv("TZ", "Europe/Athens")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()
