# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The benchmark script and the other helper scripts the guides tell users to run: their command lines."""

import os
import re
import subprocess

import pytest

from lib import repo

BENCH = repo.VA / "benchmark/calc_stream_density.sh"
ENV = {**os.environ, "NO_PROXY": "*", "no_proxy": "*"}


def run(*args, timeout=60):
    return subprocess.run(["bash", str(BENCH), *args], capture_output=True, text=True, timeout=timeout, env=ENV)


@pytest.mark.parametrize("script", [BENCH, repo.VA / "scripts/convert_video.sh", repo.VA / "scripts/update_device_gids.sh"], ids=lambda p: p.name)
def test_the_script_is_valid_bash(script):
    assert subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True).returncode == 0


def test_the_benchmark_help_lists_every_option_the_guides_use():
    out = run("--help")
    assert out.returncode == 0
    for option in (
        "--det-device",
        "--captioning",
        "--cap-device",
        "--cap-tokens",
        "--pipeline",
        "--target-fps",
        "--min-streams",
        "--max-streams",
        "--streams",
        "--window",
        "--warmup",
        "--url",
        "--list-pipelines",
        "--no-hw-metrics",
    ):
        assert option in out.stdout, option


@pytest.mark.parametrize(
    "args",
    [
        ["--bogus"],
        ["--target-fps"],
        ["--target-fps", "fast"],
        ["--min-streams", "-1"],
        ["--max-streams", "x"],
        ["--window", "1.5"],
        ["--warmup", "abc"],
        ["--metrics-interval", "soon"],
    ],
)
def test_a_wrong_command_line_is_refused_with_a_message_and_starts_nothing(args):
    out = run(*args)
    assert out.returncode != 0
    assert "[ERROR]" in out.stdout + out.stderr and "Traceback" not in out.stdout + out.stderr


@pytest.mark.parametrize("option,expected", [("--det-device", "CPU|GPU|NPU"), ("--cap-device", "CPU|GPU")])
def test_the_device_choices_in_the_help_are_the_ones_the_application_supports(option, expected):
    assert f"{option} <{expected}>" in run("--help").stdout


def test_the_benchmark_commands_of_the_guide_use_options_the_script_has():
    guide = (repo.VA / "docs/user-guide/benchmarking/run-uav-benchmarks.md").read_text(encoding="utf-8")
    commands = re.findall(r"^\./calc_stream_density\.sh(.*)$", guide, re.M)
    assert len(commands) >= 6, "the guide shows few benchmark commands"
    script = BENCH.read_text(encoding="utf-8")
    unknown = sorted(
        {
            o
            for c in commands
            for o in re.findall(r"(?<!\S)(-{1,2}[A-Za-z][A-Za-z-]*)", c)
            if not re.search(rf"(?:^|\|)\s*{re.escape(o)}(?:\||\))", script, re.M)
        }
    )
    assert not unknown, unknown


def test_the_benchmark_without_a_reachable_server_says_so():
    """--list-pipelines against an address that does not answer fails with a message."""
    out = run("--url", "https://192.0.2.1", "--list-pipelines", timeout=90)
    assert out.returncode != 0 and "[ERROR] Cannot reach the pipeline server" in out.stdout + out.stderr, out.stdout + out.stderr
