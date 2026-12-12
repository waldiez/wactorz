# SPDX-License-Identifier: Apache-2.0
"""The Home Assistant add-ons can run on Amazon Bedrock.

Bedrock takes AWS's credentials rather than a provider's key, so the add-on has
options of its own for them: the region, and either a Bedrock API key in
`llm_api_key` or an access key pair. `run.sh` turns them into the variables the
provider and botocore read. Each is exported only when set, so an install that
does not use Bedrock starts with the environment it always had.

The LLM block of `run.sh` is run for real, with bash and with bashio stubbed out:
what matters is which variables a start exports and what it warns about.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ADDONS = ["wactorz", "wactorz-ultra"]

#: Stand-ins for what the block calls: bashio's logger, and the option reader,
#: answering each option from `OPTION_<name>` so a test sets only what it means to.
STUBS = """
bashio::log.info() { echo "INFO $*" >&2; }
bashio::log.warning() { echo "WARNING $*" >&2; }
get_config_safe() { local name="OPTION_$1"; echo "${!name:-$2}"; }
"""

#: What a start may export for Bedrock, and nothing else of AWS's.
AWS_NAMES = [
    "AWS_BEARER_TOKEN_BEDROCK",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "BEDROCK_REGION",
]

needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="run.sh is a bash script for a Linux container",
)


def _run_sh(addon: str = "wactorz") -> str:
    return (ROOT / "ha-addon" / addon / "run.sh").read_text(encoding="utf-8")


def _llm_block(addon: str = "wactorz") -> str:
    """The LLM section of `run.sh`, up to the MQTT one."""
    match = re.search(
        r"^# LLM Config.*?(?=^# MQTT Config)", _run_sh(addon), re.MULTILINE | re.DOTALL
    )
    assert match is not None, "the LLM block in run.sh moved or was renamed"
    return match.group(0)


def _config(addon: str) -> dict[str, Any]:
    return yaml.safe_load((ROOT / "ha-addon" / addon / "config.yaml").read_text(encoding="utf-8"))


def _start(**options: str) -> tuple[dict[str, str], str]:
    """Run the block once with `options` set, and return what it exported of AWS's, and its log."""
    script = f"{STUBS}\n{_llm_block()}\nfor name in {' '.join(AWS_NAMES)}; do\n"
    script += '  if printenv "$name" > /dev/null; then printf "%s=%s\\n" "$name" "$(printenv "$name")"; fi\ndone\n'
    env = {"PATH": "/usr/bin:/bin", **{f"OPTION_{name}": value for name, value in options.items()}}
    started = subprocess.run(
        ["bash", "-c", script], env=env, capture_output=True, text=True, check=True, timeout=30
    )
    exported = dict(line.split("=", 1) for line in started.stdout.splitlines())
    return exported, started.stderr


@needs_bash
class TestTheEnvironment:
    def test_an_install_that_does_not_use_bedrock_exports_nothing_of_awss(self) -> None:
        exported, log = _start(llm_provider="anthropic", llm_api_key="sk-ant-key")

        assert exported == {}
        assert "WARNING" not in log

    def test_a_bedrock_api_key_is_given_as_llm_api_key(self) -> None:
        exported, log = _start(
            llm_provider="bedrock", llm_api_key="bedrock-key", bedrock_region="eu-central-1"
        )

        assert exported == {
            "AWS_BEARER_TOKEN_BEDROCK": "bedrock-key",
            "BEDROCK_REGION": "eu-central-1",
        }
        assert "WARNING" not in log

    def test_or_an_access_key_pair(self) -> None:
        exported, log = _start(
            llm_provider="bedrock",
            bedrock_region="us-east-1",
            aws_access_key_id="AKIAEXAMPLE",
            aws_secret_access_key="the-secret",
        )

        assert exported == {
            "AWS_ACCESS_KEY_ID": "AKIAEXAMPLE",
            "AWS_SECRET_ACCESS_KEY": "the-secret",
            "BEDROCK_REGION": "us-east-1",
        }
        assert "WARNING" not in log

    def test_another_providers_key_is_never_taken_for_a_bedrock_one(self) -> None:
        # An agent may still name a Bedrock model, with the pair and the region.
        exported, _ = _start(
            llm_provider="openai",
            llm_api_key="sk-openai",
            bedrock_region="eu-west-1",
            aws_access_key_id="AKIAEXAMPLE",
            aws_secret_access_key="the-secret",
        )

        assert "AWS_BEARER_TOKEN_BEDROCK" not in exported
        assert exported["BEDROCK_REGION"] == "eu-west-1"
        assert exported["AWS_SECRET_ACCESS_KEY"] == "the-secret"

    @pytest.mark.parametrize("half", ["aws_access_key_id", "aws_secret_access_key"])
    def test_half_a_pair_is_not_used_and_says_so(self, half: str) -> None:
        exported, log = _start(
            llm_provider="bedrock", bedrock_region="eu-central-1", **{half: "one-half"}
        )

        assert "AWS_ACCESS_KEY_ID" not in exported
        assert "AWS_SECRET_ACCESS_KEY" not in exported
        assert "Only one of aws_access_key_id and aws_secret_access_key" in log
        assert "no AWS credentials are set" in log

    def test_bedrock_without_a_region_or_credentials_says_what_is_missing(self) -> None:
        _, log = _start(llm_provider="bedrock")

        assert "bedrock_region is blank" in log
        assert "no AWS credentials are set" in log

    def test_no_secret_reaches_the_log(self) -> None:
        _, log = _start(
            llm_provider="bedrock",
            llm_api_key="bedrock-key",
            aws_access_key_id="AKIAEXAMPLE",
            aws_secret_access_key="the-secret",
        )

        assert "bedrock-key" not in log
        assert "the-secret" not in log


class TestTheOptions:
    def test_both_addons_run_the_same_block(self) -> None:
        assert _llm_block(ADDONS[0]) == _llm_block(ADDONS[1])

    @pytest.mark.parametrize("addon", ADDONS)
    def test_bedrock_is_a_provider_the_supervisor_offers(self, addon: str) -> None:
        assert "bedrock" in _config(addon)["schema"]["llm_provider"]

    @pytest.mark.parametrize("addon", ADDONS)
    def test_every_new_option_is_optional_and_blank_by_default(self, addon: str) -> None:
        # A new option appears in an existing install with its default: blank changes nothing.
        config = _config(addon)
        for option in ("bedrock_region", "aws_access_key_id", "aws_secret_access_key"):
            assert config["options"][option] == "", option
            assert config["schema"][option].endswith("?"), option
