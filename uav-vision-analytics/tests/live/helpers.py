# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Helpers of the tests that start pipelines on the running stack (live and customize tiers)."""

import itertools
import json
import time

from lib import devices, profile, stack, va

_counter = itertools.count()


def unique_path(tag: str = "") -> str:
    """A stream path no other test uses, below the prefix that cleanup_pipelines deletes."""
    return f"{stack.TEST_PATH_PREFIX}{tag}{next(_counter)}-{time.time_ns() % 10**9}"


def plan_request(det: str, vlm: str | None = None, *, tokens: int = 20, **camera) -> tuple[str, dict]:
    """(pipeline, start request) camera_config builds for one camera, streaming to a unique test path."""
    cam = {"id": "uav_test", "video": "uav_sample_front.avi", "detection": {"device": det}, **camera}
    if vlm:
        cam["captioning"] = {"enabled": True, "device": vlm, "max_new_tokens": tokens}
    cc = va.camera_config()
    plan = cc.build_plan(cc.parse_config({"cameras": [cam]}), check_files=False)[0]
    request = json.loads(json.dumps(plan.request))
    request["destination"]["frame"]["path"] = unique_path()
    return plan.pipeline, request


def start_running(dlsps, pipeline: str, body: dict, timeout: float = 120) -> str:
    """Instance id of the started pipeline once it is RUNNING; fails the test otherwise."""
    reply = dlsps.start(pipeline, body)
    assert reply.status_code == 200, f"{pipeline}: HTTP {reply.status_code} {reply.text}"
    instance = reply.json()
    assert dlsps.wait_running(instance, timeout), f"{pipeline} did not reach RUNNING: {dlsps.state(instance)}"
    return instance


def frames_flow(dlsps, instance: str, timeout: float = 30) -> dict | None:
    """Status of the instance as soon as it reports processed frames, else None."""

    def processing():
        state = dlsps.state(instance)
        return state if state.get("state") == "RUNNING" and (state.get("frame_fps") or state.get("avg_fps") or 0) > 0 else None

    return stack.wait_for(processing, timeout)


def assert_refused(dlsps, pipeline: str, body: dict):
    """The start request is answered with a 4xx/5xx and no instance appears."""
    before = {s["id"] for s in dlsps.status()}
    reply = dlsps.start(pipeline, body)
    assert reply.status_code >= 400, f"accepted with HTTP {reply.status_code}: {reply.text}"
    assert {s["id"] for s in dlsps.status()} == before, "an instance was created for a refused request"


def end_state(dlsps, pipeline: str, body: dict, timeout: float = 90):
    """None when the request is refused, else the state the instance settles in (RUNNING, ERROR, ABORTED, COMPLETED)."""
    reply = dlsps.start(pipeline, body)
    if reply.status_code >= 400:
        return None
    assert reply.status_code == 200, reply.text
    state = dlsps.wait_state(reply.json(), {"RUNNING", "ERROR", "ABORTED", "COMPLETED"}, timeout)
    return (state or {}).get("state", "no state within the timeout")


def vlm_device(model: str = "InternVL2-1B") -> str:
    """The VLM device a captioning test uses: the GPU when the host has one and the model is exported for it, else the CPU."""
    for device in ("gpu", "cpu"):
        if devices.usable(device) and devices.vlm_model_present(device, model):
            return device
    profile.captions_unavailable(f"{model} is not exported for a device this host has (make vlm-model)")


def caption_text(payload: bytes) -> str:
    """The caption of a published message ({"metadata": {"result": "..."}}), or the payload as text."""
    try:
        data = json.loads(payload)
    except ValueError:
        return payload.decode(errors="replace").strip()
    metadata = data.get("metadata") if isinstance(data, dict) else None
    if isinstance(metadata, dict):
        return str(metadata.get("result") or metadata.get("caption") or "").strip()
    return str(data).strip()
