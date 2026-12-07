# SPDX-License-Identifier: Apache-2.0
"""Exercise the same option-to-environment code the Supervisor starts."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ADDONS = Path(__file__).resolve().parents[1] / "ha-addon"
NAMES = ("REACHY_ROBOT_HOST", "REACHY_CONNECTION_MODE", "REACHY_MEDIA_BACKEND", "DEEPGRAM_API_KEY")


def test_only_ultra_declares_the_two_named_options() -> None:
    ultra = yaml.safe_load((ADDONS / "wactorz-ultra/config.yaml").read_text())
    base = yaml.safe_load((ADDONS / "wactorz/config.yaml").read_text())
    for name, kind in {"reachy_robot_host": "str?", "deepgram_api_key": "password?"}.items():
        assert ultra["schema"][name] == kind
        assert ultra["options"][name] == ""
        assert name not in base["schema"]


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="Linux add-on")
@pytest.mark.parametrize("configured", [True, False])
def test_supervisor_options_are_exported_only_when_set_and_never_logged(configured) -> None:
    source = (ADDONS / "wactorz-ultra/run.sh").read_text()
    block = source.split("# --- Export Environment Variables ---", 1)[1].split("# LLM Config", 1)[0]
    stub = 'get_config_safe() { local name="OPTION_$1"; echo "${!name:-$2}"; }'
    expected = ["robot.local", "network", "webrtc", "test-sentinel"] if configured else ["old"] * 4
    env = {"PATH": "/usr/bin:/bin", **dict.fromkeys(NAMES, "old")}
    if configured:
        env.update(OPTION_reachy_robot_host="robot.local", OPTION_deepgram_api_key="test-sentinel")
    checks = [
        f'test "${name}" = "{value}" || exit 1' for name, value in zip(NAMES, expected, strict=True)
    ]
    result = subprocess.run(
        ["bash", "-ec", "\n".join([stub, block, *checks])],
        env=env,
        capture_output=True,
        timeout=5,
        check=True,
    )
    assert result.stdout == result.stderr == b""
