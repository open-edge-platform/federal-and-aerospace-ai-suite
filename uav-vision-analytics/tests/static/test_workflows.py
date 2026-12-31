# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The UAV workflows are safe and agree with the Makefiles and the guides."""

import re

import pytest

from lib import repo

WORKFLOW_DIR = repo.ROOT / ".github/workflows"
WORKFLOWS = sorted(WORKFLOW_DIR.glob("uav-*.yaml"))
PR_WORKFLOW = WORKFLOW_DIR / "uav-tests.yaml"
LIVE_WORKFLOW = WORKFLOW_DIR / "uav-live-tests.yaml"
MAKE_CALL = re.compile(r"\bmake\s+(?:-C\s+(\S+)\s+)?([a-z][a-z0-9_-]*)")
# Folder a `make` runs in (from -C or working-directory) -> its Makefile; anything else runs at the repository root.
MAKEFILES = {
    "uav-vision-analytics/tests": repo.VA / "tests/Makefile",
    "uav-vision-analytics": repo.VA / "Makefile",
    "uav-ground-station": repo.GS / "Makefile",
}


def _load(path):
    data = repo.load_yaml(path)
    data["on"] = data.pop(True, data.get("on"))  # YAML reads the key `on` as True
    return data


def _steps(workflow):
    """(job name, step) of every step of every job."""
    for name, job in workflow["jobs"].items():
        for step in job.get("steps", []):
            yield name, step


def _uses(step, action):
    return step.get("uses", "").startswith(f"{action}@")


def test_the_uav_workflows_exist():
    assert {PR_WORKFLOW, LIVE_WORKFLOW} <= set(WORKFLOWS)


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_every_action_is_pinned_to_a_commit(path):
    unpinned = [step["uses"] for _, step in _steps(_load(path)) if "uses" in step and not re.search(r"@[0-9a-f]{40}$", step["uses"])]
    assert not unpinned, unpinned


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_checkouts_keep_no_credentials_and_the_token_is_read_only(path):
    workflow = _load(path)
    assert workflow["permissions"] == {"contents": "read"}
    for _, step in _steps(workflow):
        if _uses(step, "actions/checkout"):
            assert step["with"]["persist-credentials"] is False


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_python_is_the_version_the_pins_are_validated_on(path):
    """A runner's default python3 moves (3.14 had no wheel for a pinned dependency); the header of the requirements names the one to use."""
    versions = {step["with"]["python-version"] for _, step in _steps(_load(path)) if _uses(step, "actions/setup-python")}
    validated = re.search(r"Python (3\.\d+)", repo.text(repo.VA / "resources/requirements.txt"))
    assert validated and versions <= {validated.group(1)}, (versions, validated and validated.group(1))


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_workflow_names_a_device_or_selects_tests_by_one(path):
    """The runner decides: `make init` detects the devices and the tests skip what the host lacks, so a larger runner needs no change."""
    assert not re.search(r"DET_DEVICE_CHOICE|needs_gpu|needs_npu|-m \"not", repo.text(path))


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_the_make_targets_a_workflow_runs_exist(path):
    missing, calls = [], 0
    for _, step in _steps(_load(path)):
        for directory, target in MAKE_CALL.findall(step.get("run", "")):
            calls += 1
            makefile = MAKEFILES.get(directory or step.get("working-directory", ""), repo.ROOT / "Makefile")
            if target not in repo.makefile_targets(makefile):
                missing.append(f"{makefile.relative_to(repo.ROOT)}: make {target}")
    assert calls, "no `make` call found: the extraction broke"
    assert not missing, missing


def test_every_python_job_of_the_pr_workflow_sets_the_python_up():
    for name, job in _load(PR_WORKFLOW)["jobs"].items():
        steps = job.get("steps", [])
        runs_python = any("make " in step.get("run", "") or "python3" in step.get("run", "") for step in steps)
        sets_up = any(_uses(step, "actions/setup-python") for step in steps)
        assert sets_up or not runs_python or name in ("changes", "gate"), f"{name} uses the runner's default python3"


def test_the_gate_waits_for_every_other_job_of_the_pr_workflow():
    jobs = _load(PR_WORKFLOW)["jobs"]
    assert set(jobs["gate"]["needs"]) == set(jobs) - {"gate"}, "a job the gate does not wait for can fail without blocking the merge"


def test_the_gate_judges_the_result_of_each_job_it_waits_for():
    gate = _load(PR_WORKFLOW)["jobs"]["gate"]
    steps = str(gate["steps"])
    unjudged = [job for job in set(gate["needs"]) - {"changes"} if f"needs.{job}.result" not in steps]
    assert not unjudged, unjudged
    assert "success" in next(step["run"] for step in gate["steps"] if "run" in step)


def test_the_live_workflow_runs_only_on_the_label_or_by_hand_and_never_with_a_privileged_token():
    """`pull_request` gives a fork's code a read-only token and no secrets; `pull_request_target` or `push` would not."""
    workflow = _load(LIVE_WORKFLOW)
    assert set(workflow["on"]) == {"pull_request", "workflow_dispatch"}, workflow["on"]
    condition = " ".join(workflow["jobs"]["live"]["if"].split())
    assert "'run-live-tests'" in condition, "a pull request must carry the run-live-tests label to start the live tests"
    assert "dependabot" in condition


def test_the_live_tests_are_not_a_required_check_and_their_label_is_documented():
    assert "run-live-tests" in repo.text(repo.VA / "tests/README.md")
    assert "live" not in _load(PR_WORKFLOW)["jobs"]


def test_the_no_gpu_override_drops_only_the_metrics_manager_device_mapping():
    lines = [line.strip() for line in repo.text(repo.VA / "tests/e2e/docker-compose-no-gpu.yml").splitlines()]
    assert [line for line in lines if line and not line.startswith("#")] == ["services:", "metrics-manager:", "devices: !reset []"]


@pytest.mark.parametrize("name", ["docker-compose-pymavlink.yml", "docker-compose-uavsdk.yml"])
def test_the_metrics_manager_is_privileged_so_the_no_gpu_override_loses_nothing(name):
    """The device mapping is only redundant for a privileged container."""
    assert repo.compose_services(repo.VA / name)["metrics-manager"].get("privileged") is True
