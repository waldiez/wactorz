# SPDX-License-Identifier: Apache-2.0
"""Secret redaction on the logging path.

The regression these pin: a secret that reaches a log record is readable by
anything that can read the buffer, and a redactor that misses a shape fails
*silently* — nothing errors, the credential is simply there. So each shape gets
its own test, and the shapes that occur here are the machine-authored ones
(URL userinfo, dict reprs, env dumps), not just ``password=``.

The backtracking test is not a style check: these patterns run over every log
record, agent output gets logged, and an agent can be induced to emit an
adversarial string. Catastrophic backtracking would hang the logging path and
take the process with it.
"""

import base64
import logging
import sys
import time
from typing import Any

import pytest

from wactorz.monitoring.log_redaction import (
    REDACTED,
    SecretRedactingFilter,
    install_redaction,
    redact,
    redacted_message,
)


def record(msg: str, *args: object) -> logging.LogRecord:
    """A log record as ``logging`` would build it, args unmerged."""
    return logging.LogRecord(
        name="wactorz.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=args or None,
        exc_info=None,
    )


def scrub(msg: str, *args: object) -> str:
    """The redacted, args-merged message for one record."""
    cleaned = redacted_message(record(msg, *args))
    assert cleaned is not None
    return cleaned


class TestAssignmentPairs:
    @pytest.mark.parametrize(
        "key",
        ["password", "passwd", "pwd", "token", "api_key", "apikey", "secret", "access_key"],
    )
    def test_key_equals_value(self, key: str) -> None:
        out = scrub(f"connecting with {key}=hunter2 to broker")
        assert "hunter2" not in out
        assert REDACTED in out
        assert "to broker" in out

    def test_case_insensitive(self) -> None:
        assert "hunter2" not in scrub("PASSWORD=hunter2")

    def test_prefixed_env_name(self) -> None:
        """``MQTT_PASSWORD=`` has no word boundary before ``PASSWORD``."""
        out = scrub("env: MQTT_PASSWORD=hunter2 API_TOKEN=abc123")
        assert "hunter2" not in out
        assert "abc123" not in out

    def test_stops_at_delimiter(self) -> None:
        """Redaction must not swallow the rest of the line."""
        out = scrub("password=hunter2, host=broker.local")
        assert "hunter2" not in out
        assert "broker.local" in out

    def test_spaces_around_equals(self) -> None:
        assert "hunter2" not in scrub("token = hunter2")

    @pytest.mark.parametrize(
        "line",
        [
            'password="hunter2"',
            "token='hunter2'",
            'connect(host="broker", password="hunter2")',
            "MQTT_PASSWORD='hunter2'",
        ],
    )
    def test_quoted_value(self, line: str) -> None:
        """A kwargs repr or a source line quotes the value, and the unquoted
        pattern's value class stops at the opening quote."""
        out = scrub(line)
        assert "hunter2" not in out
        assert REDACTED in out

    def test_quoted_value_keeps_the_rest_of_the_call(self) -> None:
        out = scrub('connect(host="broker", password="hunter2")')
        assert "broker" in out


class TestHeaders:
    def test_authorization_bearer(self) -> None:
        out = scrub("GET /api/actors Authorization: Bearer eyJhbGciOi.abc.def")
        assert "eyJhbGciOi.abc.def" not in out
        assert "/api/actors" in out

    def test_bare_bearer(self) -> None:
        assert "sk-live-9f3a" not in scrub("retrying with Bearer sk-live-9f3a")

    def test_basic(self) -> None:
        assert "dXNlcjpwYXNz" not in scrub("Authorization: Basic dXNlcjpwYXNz")


def pem_marker(edge: str, kind: str = "") -> str:
    """The ``BEGIN`` or ``END`` line of a private key, put together here so that
    the commit hook's secret scanner does not take a test for a key.
    """
    return f"-----{edge} {kind}PRIVATE KEY-----"


class TestPrivateKeys:
    def test_full_block(self) -> None:
        out = scrub(
            "loaded key:\n"
            "-----BEGIN OPENSSH PRIVATE KEY-----\n"
            "b3BlbnNzaC1rZXktdjEAAAAA\n"
            "-----END OPENSSH PRIVATE KEY-----\n"
            "done"
        )
        assert "b3BlbnNzaC1rZXktdjEAAAAA" not in out
        assert "done" in out

    def test_unterminated_block(self) -> None:
        """A truncated key must not leak its body for want of an END marker."""
        out = scrub("-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA9f3a\n")
        assert "MIIEowIBAAKCAQEA9f3a" not in out

    def test_what_is_between_two_keys_is_kept(self) -> None:
        key = f"{pem_marker('BEGIN', 'EC ')}\nMHcCAQEE\n{pem_marker('END', 'EC ')}"
        out = scrub(f"first {key} then {key} done")
        assert out == "first [redacted] private key then [redacted] private key done"

    def test_an_unterminated_key_after_a_whole_one(self) -> None:
        begin, end = pem_marker("BEGIN"), pem_marker("END")
        out = scrub(f"{begin}\nAAAA\n{end}\nnext\n{begin}\nBBBB")
        assert out == "[redacted] private key\nnext\n[redacted] private key"


class TestUrlUserinfo:
    def test_broker_url(self) -> None:
        """This codebase's own shape — the helper builds broker URLs like this."""
        out = scrub("connecting to mqtt://wactorz:s3cr3t@broker.local:1883")
        assert "s3cr3t" not in out
        assert "broker.local:1883" in out
        assert "wactorz" in out, "the username is not the secret; keep it readable"

    def test_https_url(self) -> None:
        assert "p4ss" not in scrub("POST https://admin:p4ss@broker.local/write")

    def test_url_without_credentials_untouched(self) -> None:
        url = "mqtt://broker.local:1883"
        assert scrub(f"connecting to {url}") == f"connecting to {url}"


class TestDictRepr:
    def test_single_quoted(self) -> None:
        out = scrub("payload={'host': 'rpi', 'api_key': 'sk-live-9f3a'}")
        assert "sk-live-9f3a" not in out
        assert "rpi" in out

    def test_double_quoted(self) -> None:
        assert "sk-live" not in scrub('payload={"token": "sk-live-9f3a"}')

    def test_mixed_with_other_keys(self) -> None:
        out = scrub("{'user': 'pi', 'password': 'hunter2', 'port': 22}")
        assert "hunter2" not in out
        assert "'pi'" in out
        assert "22" in out


class TestKeysRecognisedByTheirShape:
    """A key in a log line with no name beside it to find it by.

    Each is put together here from its parts, so that no line of this file holds
    something a scanner for committed secrets would take for one.
    """

    @pytest.mark.parametrize(
        "key",
        [
            "AIza" + "Sy0" * 11 + "ab",
            "nvapi-" + "Zx9_" * 12,
            "M" + "TA4" * 8 + "." + "GhIjKl" + "." + "aB3" * 9,
        ],
        ids=["a Google API key", "an NVIDIA API key", "a Discord bot token"],
    )
    def test_it_is_redacted_wherever_it_appears(self, key: str) -> None:
        out = scrub(f"request failed for {key} with status 401")

        assert key not in out
        assert out == f"request failed for {REDACTED} with status 401"

    @pytest.mark.parametrize(
        "line",
        [
            "AIza is how a Google key starts",
            "nvapi-short",
            "wactorz.agents.main.migration: [main] Subscribed to state_return topics.",
            "Module.attribute.method_with_a_long_name_that_goes_on_and_on()",
        ],
    )
    def test_what_only_resembles_one_is_left_alone(self, line: str) -> None:
        assert scrub(line) == line


class TestTwilioCredentials:
    """Twilio's auth token has no shape of its own: 32 hex digits, like any hash.

    So it is not matched by shape -- that would take every request id and digest
    with it -- and these say where it is caught instead: by its name, in the URL
    the client builds, and in the Basic header that carries it.
    """

    # Built rather than written out, so no line here reads as a credential.
    TOKEN = "".join(format(i, "x") for i in range(16)) * 2
    SID = "AC" + "f" * 32

    @pytest.mark.parametrize(
        "line",
        [
            "TWILIO_AUTH_TOKEN={token}",
            "auth_token='{token}'",
            "{{'auth_token': '{token}'}}",
            "GET https://{sid}:{token}@api.twilio.com/2010-04-01/Accounts",
        ],
        ids=["environment", "keyword", "dict", "url"],
    )
    def test_where_it_is_logged_it_is_redacted(self, line: str) -> None:
        assert self.TOKEN not in scrub(line.format(token=self.TOKEN, sid=self.SID))

    def test_the_basic_header_that_carries_it(self) -> None:
        header = base64.b64encode(f"{self.SID}:{self.TOKEN}".encode()).decode()

        assert header not in scrub(f"Authorization: Basic {header}")

    def test_a_bare_32_hex_id_is_left_alone(self) -> None:
        line = f"message {self.TOKEN} queued"

        assert scrub(line) == line


class TestLeavesOrdinaryLinesAlone:
    @pytest.mark.parametrize(
        "line",
        [
            "[Supervisor] Stopped.",
            "actor spawned: temperature-monitor (rpi-node)",
            "GET /api/actors 200 in 4ms",
            "token bucket refilled",  # 'token' as a word, not an assignment
            "mqtt://broker.local:1883 connected",
            "cost limit reached: 5.00 USD of 5.00",
        ],
    )
    def test_unchanged(self, line: str) -> None:
        assert scrub(line) == line


class TestRecordHandling:
    def test_secret_in_args_is_redacted(self) -> None:
        """``msg`` alone is not the message — %-args carry values too."""
        out = scrub("connecting with %s", "password=hunter2")
        assert "hunter2" not in out

    def test_broken_record_returns_none(self) -> None:
        """Raising on the logging path would break logging itself."""
        assert redacted_message(record("%d items", "not-a-number")) is None

    def test_non_string_msg(self) -> None:
        assert redacted_message(record(12345)) == "12345"  # type: ignore[arg-type]

    def test_record_is_not_mutated(self) -> None:
        """Callers read a copy; what other handlers write is unaffected."""
        rec = record("password=hunter2")
        redacted_message(rec)
        assert rec.getMessage() == "password=hunter2"


class TestIdempotent:
    """The filter mutates the record and runs once per handler.

    A pattern that re-matches its own placeholder corrupts the message a little
    more on each pass — ``password=[redacted]]``, then ``]]``, and so on.
    """

    @pytest.mark.parametrize(
        "line",
        [
            "password=hunter2",
            "MQTT_PASSWORD=hunter2 host=broker",
            "{'api_key': 'sk-live-9f3a'}",
            "Authorization: Bearer eyJ.abc",
            'password="hunter2"',
            "mqtt://user:s3cr3t@broker.local:1883",
            "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----",
        ],
    )
    def test_second_pass_changes_nothing(self, line: str) -> None:
        once = redact(line)
        assert redact(once) == once

    def test_stable_over_many_passes(self) -> None:
        text = redact("password=hunter2")
        for _ in range(5):
            text = redact(text)
        assert text == "password=[redacted]"


class TestInstallRedaction:
    """Wiring: the console and the log file get filtered, not just the buffer."""

    @pytest.fixture
    def root_with_handler(self) -> Any:
        root = logging.getLogger()
        handler = logging.NullHandler()
        root.addHandler(handler)
        yield root, handler
        root.removeHandler(handler)

    def test_attaches_to_existing_handlers(self, root_with_handler) -> None:
        _, handler = root_with_handler
        install_redaction()
        assert any(isinstance(f, SecretRedactingFilter) for f in handler.filters)

    def test_idempotent(self, root_with_handler) -> None:
        """Called twice, a handler must not end up filtering twice."""
        _, handler = root_with_handler
        install_redaction()
        install_redaction()
        filters = [f for f in handler.filters if isinstance(f, SecretRedactingFilter)]
        assert len(filters) == 1

    def test_handler_output_is_redacted(self, root_with_handler) -> None:
        seen: list[str] = []

        class Capture(logging.Handler):
            def emit(self, rec: logging.LogRecord) -> None:
                seen.append(rec.getMessage())

        root, _ = root_with_handler
        capture = Capture()
        root.addHandler(capture)
        try:
            install_redaction()
            logging.getLogger("wactorz.test.redaction").warning("password=hunter2")
        finally:
            root.removeHandler(capture)
        assert seen and all("hunter2" not in line for line in seen)


class TestTracebackRedaction:
    """``Formatter.format`` renders ``exc_info`` separately from ``msg``."""

    def _record_with_exception(self, message: str) -> logging.LogRecord:
        try:
            raise ValueError(message)
        except ValueError:
            rec = record("connect failed")
            rec.exc_info = sys.exc_info()
            return rec

    def test_exc_text_is_populated_and_redacted(self) -> None:
        rec = self._record_with_exception("auth failed for password=hunter2")
        SecretRedactingFilter().filter(rec)
        assert rec.exc_text is not None
        assert "hunter2" not in rec.exc_text
        assert "ValueError" in rec.exc_text

    def test_formatter_uses_the_redacted_text(self) -> None:
        """Pre-setting ``exc_text`` is what makes the formatter use ours."""
        rec = self._record_with_exception("token=sk-live-9f3a")
        SecretRedactingFilter().filter(rec)
        assert "sk-live-9f3a" not in logging.Formatter().format(rec)

    def test_idempotent_across_handlers(self) -> None:
        """The filter runs once per handler; the cache must not be re-wrapped."""
        rec = self._record_with_exception("password=hunter2")
        filt = SecretRedactingFilter()
        filt.filter(rec)
        first = rec.exc_text
        filt.filter(rec)
        assert rec.exc_text == first

    def test_stack_info_is_redacted(self) -> None:
        rec = record("with stack")
        rec.stack_info = 'Stack (most recent call last):\n  connect(password="hunter2")'
        SecretRedactingFilter().filter(rec)
        assert rec.stack_info is not None
        assert "hunter2" not in rec.stack_info

    def test_records_without_exceptions_are_untouched(self) -> None:
        rec = record("ordinary line")
        SecretRedactingFilter().filter(rec)
        assert rec.exc_text is None

    def test_unformattable_traceback_is_withheld_not_leaked(self) -> None:
        """Failing open here would emit the very text we could not clean."""
        rec = record("boom")
        rec.exc_info = ("not", "a", "valid exc_info")  # type: ignore[assignment]
        assert SecretRedactingFilter().filter(rec) is True
        assert rec.exc_info is None
        assert rec.exc_text is not None
        assert "withheld" in rec.exc_text


class TestFilterRecordHandling:
    def test_never_drops_records(self) -> None:
        assert SecretRedactingFilter().filter(record("anything")) is True

    def test_args_cleared_after_merge(self) -> None:
        """Redacting merged text means the record must stop re-merging."""
        rec = record("connecting with %s", "password=hunter2")
        SecretRedactingFilter().filter(rec)
        assert rec.args in (None, ())
        assert "hunter2" not in rec.getMessage()

    def test_survives_a_broken_record(self) -> None:
        """A raising filter would break logging itself — fail open, not closed."""
        assert SecretRedactingFilter().filter(record("%d items", "not-a-number")) is True


def _token(*parts: str) -> str:
    """A token-shaped string, assembled so this file holds none.

    Secret scanners read the source, not the value: a fake written out whole is
    reported as a leaked credential and blocks the push that carries it.
    """
    return "".join(parts)


#: Fakes in the shapes the redactor recognises. None of them is real.
TELEGRAM_TOKEN = _token("123456789", ":", "AAH4kE3xQ", "-abcdEFGHijklMNOPqrstUVwxyz")
JWT = _token(
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
    ".",
    "eyJpc3MiOiIxMjM0NTY3ODkwIn0",
    ".",
    "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
)
PREFIXED_KEYS = [
    _token("sk-", "ant-api03-", "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"),
    _token("sk-", "proj-", "AbCdEfGhIjKlMnOpQrStUvWxYz0123"),
    _token("gh", "p_", "abcdefghijklmnopqrstuvwxyz0123456789"),
    _token("gh", "s_", "abcdefghijklmnopqrstuvwxyz0123456789"),
    _token("github", "_pat_", "11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz"),
    _token("xo", "xb-", "1234567890-", "abcdefghijklmn"),
]


class TestTokensWithNoKeyNameToFindThemBy:
    """Recognised by their own shape, since nothing next to them says what they are."""

    def test_a_telegram_bot_token_in_the_api_url(self) -> None:
        # The HTTP client logs every request URL at INFO, token and all.
        line = (
            f"HTTP Request: POST https://api.telegram.org/bot{TELEGRAM_TOKEN}/getUpdates "
            '"HTTP/1.1 200 OK"'
        )

        out = redact(line)

        assert "AAH4kE3xQ" not in out
        assert f"https://api.telegram.org/bot{REDACTED}/getUpdates" in out

    def test_a_json_web_token(self) -> None:
        # The form of Home Assistant's long-lived access tokens.
        assert redact(f"authorising with {JWT} now") == f"authorising with {REDACTED} now"

    @pytest.mark.parametrize("key", PREFIXED_KEYS)
    def test_an_api_key_with_a_telling_prefix(self, key: str) -> None:
        assert redact(f"using {key} for this") == f"using {REDACTED} for this"

    @pytest.mark.parametrize(
        "header", ["eyJhbGciOiJSUzI1NiJ9", "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9"]
    )
    def test_a_github_app_token_in_the_jwt_format_is_redacted_whole(self, header: str) -> None:
        # Several hundred characters, with the dots, dashes and underscores of a
        # JWT, past the length and the letters-and-digits of the classic format.
        payload = "eyJpc3MiOiJhcHAiLCJzdWIiOiJpbnN0YWxsYXRpb24tMSJ9" + "_Ab-9" * 60
        token = _token("gh", "s_", header, ".", payload, ".", "c2lnbmF0dXJl-_" * 20)
        assert len(token) > 520

        out = redact(f"Authorization: token {token}. Next request")

        assert out == f"Authorization: token {REDACTED}. Next request"
        assert not any(part in out for part in token.split(".")), "no part of it is left"

    @pytest.mark.parametrize(
        "text",
        [
            "sklearn is installed",
            "skip-this-step",
            "a lone eyJ",
            "task-1234",
            "desk-lamp-kitchen-01",
        ],
    )
    def test_ordinary_words_are_left_alone(self, text: str) -> None:
        assert redact(text) == text

    def test_a_second_pass_changes_nothing(self) -> None:
        line = redact(f"bot /bot{TELEGRAM_TOKEN}/ and sk-" + "a" * 30)

        assert redact(line) == line

    def test_a_logger_turned_up_at_runtime_still_cannot_leak_it(self) -> None:
        # What `POST /api/logs/capture` can do: put the HTTP client back at INFO.
        seen: list[str] = []

        class Collect(logging.Handler):
            def emit(self, rec: logging.LogRecord) -> None:
                seen.append(rec.getMessage())

        handler = Collect()
        handler.addFilter(SecretRedactingFilter())
        client = logging.getLogger("httpx")
        previous = client.level
        client.addHandler(handler)
        client.setLevel(logging.INFO)
        try:
            client.info(
                'HTTP Request: %s %s "%s"',
                "POST",
                f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getUpdates",
                "HTTP/1.1 200 OK",
            )
        finally:
            client.removeHandler(handler)
            client.setLevel(previous)

        assert seen and "AAH4kE3xQ" not in seen[0]


class TestNoCatastrophicBacktracking:
    """Agent output reaches the log, so the patterns meet adversarial input."""

    # Named, not identified by their text: pytest puts a test's id in the
    # PYTEST_CURRENT_TEST environment variable, and on Windows a variable longer
    # than 32767 characters fails the test before it runs.
    @pytest.mark.parametrize(
        "hostile",
        [
            pytest.param("password=" + "a" * 20_000, id="assignment"),
            pytest.param("token=" + "a=" * 10_000, id="assignment-repeated"),
            pytest.param("mqtt://" + "u:" * 10_000 + "@host", id="url-userinfo"),
            pytest.param("-----BEGIN RSA PRIVATE KEY-----" + "A" * 20_000, id="pem-open"),
            pytest.param(f"{pem_marker('BEGIN')}\n" * 8_000, id="pem-open-repeated"),
            pytest.param(f"{pem_marker('END')}\n" * 8_000, id="pem-end-repeated"),
            pytest.param("{'api_key': '" + "x" * 20_000, id="dict-open"),
            pytest.param("Bearer " + "-" * 20_000, id="bearer"),
            pytest.param(" " * 20_000 + "password=x", id="leading-space"),
            pytest.param("\n" * 100_000, id="blank-lines"),
            pytest.param(" \n" * 50_000, id="blank-lines-indented"),
            pytest.param("/bot" + "1" * 20_000, id="telegram-id"),
            pytest.param("/bot123:" + "a" * 20_000, id="telegram-token"),
            pytest.param("eyJ" + "a" * 20_000 + ".eyJ" + "b" * 20_000, id="jwt-open"),
            pytest.param("eyJ." * 5_000, id="jwt-repeated"),
            pytest.param("sk-" * 7_000, id="sk-repeated"),
            pytest.param("ghp_" + "a" * 20_000, id="github"),
            pytest.param("ghs_" + "a." * 10_000, id="github-app-dots"),
            pytest.param("ghs_" * 5_000, id="github-app-repeated"),
        ],
    )
    def test_completes_promptly(self, hostile: str) -> None:
        # CPU time, not wall time: a backtracking pattern burns the one, while
        # a loaded machine running the suite in parallel inflates only the other.
        started = time.process_time()
        scrub(hostile)
        assert time.process_time() - started < 1.0, "pattern backtracks on hostile input"


class TestDeployPositional:
    """`/deploy <node>` is the whole supported form.

    The older one put SSH credentials in positional arguments, so anything past
    the node name may be one — and unlike `password=…` it carries no marker to
    key off, which is why it needs a rule of its own.
    """

    def test_arguments_after_the_node_are_redacted(self) -> None:
        assert scrub("/deploy rpi-kitchen 10.0.0.5 pi hunter2") == f"/deploy rpi-kitchen {REDACTED}"

    def test_the_supported_form_is_left_alone(self) -> None:
        assert scrub("/deploy rpi-kitchen") == "/deploy rpi-kitchen"

    def test_deploy_pkg_keeps_its_package_names(self) -> None:
        # Package names are not secrets, and hiding them would hide what was
        # installed on a node.
        assert scrub("/deploy-pkg rpi numpy scipy") == "/deploy-pkg rpi numpy scipy"

    def test_the_word_deploy_in_prose_is_left_alone(self) -> None:
        assert scrub("can you /deploy something for me") == "can you /deploy something for me"

    def test_an_indented_command_is_redacted(self) -> None:
        assert scrub("\t  /deploy rpi 10.0.0.5 pi hunter2") == f"\t  /deploy rpi {REDACTED}"

    def test_a_command_after_blank_lines_is_redacted(self) -> None:
        out = scrub("\n\n  \n/deploy rpi 10.0.0.5 pi hunter2")

        assert "hunter2" not in out
        assert out.startswith("\n\n  \n/deploy rpi ")

    def test_only_the_offending_line_is_touched(self) -> None:
        out = scrub("hello\n/deploy rpi 10.0.0.5 pi hunter2\nbye")

        assert "hunter2" not in out
        assert out.startswith("hello\n") and out.endswith("\nbye")
