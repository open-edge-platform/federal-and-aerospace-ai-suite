# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Container-side prerequisite checks: service health, telemetry and the host report."""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import prereq as p
from .clients import ChatqnaClient, DockerProxyClient
from .metrics import MetricsService

REQUIRED_SERIES = ("cpu_usage_user", "mem_used")
HOST_REPORT_MAX_AGE_S = 7 * 24 * 3600


async def container_checks(
    *,
    data_dir: Path,
    model_cache: Path,
    chatqna: ChatqnaClient,
    docker: DockerProxyClient,
    metrics: MetricsService,
    gate_state: str,
    host_report: Path,
    indexing: bool = False,
    selected_missing: list[str] | None = None,
    optional_missing: list[str] | None = None,
    selected_devices: dict | None = None,
) -> dict:
    checks: list[p.Check] = []

    if host_report.is_file():
        try:
            host = json.loads(host_report.read_text(encoding="utf-8"))
            age = time.time() - host.get("generated_at", 0)
            for c in host.get("checks", []):
                if c["id"] in ("disk", "memory", "network", "models") or c["id"].startswith("model:"):
                    continue  # re-checked live below
                checks.append(p.Check(**{**c, "context": "host"}))
            if age > HOST_REPORT_MAX_AGE_S:
                checks.append(
                    p.Check(
                        "host_report",
                        "Host checks",
                        p.WARN,
                        f"last run {age / 86400:.0f} days ago",
                        "Run `make check` on the device",
                        blocking=False,
                        context="host",
                    )
                )
        except (ValueError, TypeError, KeyError):
            checks.append(
                p.Check(
                    "host_report",
                    "Host checks",
                    p.WARN,
                    "host report unreadable",
                    "Run `make check`",
                    blocking=False,
                    context="host",
                )
            )
    else:
        checks.append(
            p.Check(
                "host_report",
                "Host checks",
                p.WARN,
                "not run yet",
                "Run `make check` on the device",
                blocking=False,
                context="host",
            )
        )

    healthy = await chatqna.health()
    detail = {
        "ready": "ready",
        "switching": "restarting for a settings change",
        "starting": "loading models",
        "down": "not responding",
    }.get(gate_state, gate_state)
    if not healthy and indexing and gate_state == "ready":
        # Ingestion runs in chatqna-core's only worker, so /health may time out while it embeds.
        detail = "busy indexing documents"
    transient = gate_state in ("starting", "switching") or (indexing and gate_state == "ready")
    checks.append(
        p.Check(
            "chatqna",
            "chatqna-core service",
            p.OK if healthy else p.WARN if transient else p.FAIL,
            detail,
            "" if healthy or transient else "See `docker logs doc-assistant-chatqna`",
            context="container",
        )
    )
    if healthy:
        try:
            devices = await chatqna.devices()
            seen = {d.split(".")[0].upper() for d in devices}
            absent = {stage: d for stage, d in (selected_devices or {}).items() if d not in seen}
            if absent:
                checks.append(
                    p.Check(
                        "openvino_devices",
                        "OpenVINO devices seen by chatqna-core",
                        p.WARN,
                        f"{', '.join(devices)}; selected but not seen: "
                        + ", ".join(f"{stage} on {d}" for stage, d in absent.items()),
                        "Check the GPU/NPU driver (make check), or pick another device in Settings",
                        blocking=False,
                        context="container",
                        data={"devices": devices},
                    )
                )
            else:
                checks.append(
                    p.Check(
                        "openvino_devices",
                        "OpenVINO devices seen by chatqna-core",
                        p.OK,
                        ", ".join(devices),
                        blocking=False,
                        context="container",
                        data={"devices": devices},
                    )
                )
        except Exception as exc:
            checks.append(
                p.Check(
                    "openvino_devices",
                    "OpenVINO devices seen by chatqna-core",
                    p.WARN,
                    type(exc).__name__,
                    blocking=False,
                    context="container",
                )
            )

    try:
        info = await docker.inspect()
        checks.append(
            p.Check(
                "socket_proxy",
                "Restart path (socket proxy)",
                p.OK,
                f"chatqna container {info['status']}",
                blocking=False,
                context="container",
            )
        )
    except Exception as exc:
        checks.append(
            p.Check(
                "socket_proxy",
                "Restart path (socket proxy)",
                p.FAIL,
                type(exc).__name__,
                "Settings changes need the socket-proxy service",
                blocking=False,
                context="container",
            )
        )

    names = await metrics.series_names()
    if names is None:
        checks.append(
            p.Check(
                "metrics",
                "metrics-manager",
                p.FAIL,
                "not reachable",
                "Check the metrics-manager service",
                blocking=False,
                context="container",
            )
        )
    else:
        missing = [s for s in REQUIRED_SERIES if s not in names]
        gpu = any(n.startswith("gpu_") for n in names)
        npu = any(n.startswith("npu_") for n in names)
        power = any(n.startswith("powerstat_") or n == "gpu_power_power_w" for n in names)
        checks.append(
            p.Check(
                "telemetry",
                "Telemetry series",
                p.FAIL if missing else p.OK,
                f"missing {', '.join(missing)}"
                if missing
                else f"{len(names)} series; GPU {'yes' if gpu else 'no'}, NPU {'yes' if npu else 'no'}, "
                f"power {'yes' if power else 'no'}",
                "Check metrics-manager logs (Telegraf inputs)" if missing else "",
                blocking=False,
                context="container",
                data={"names": names},
            )
        )

    checks += [
        p.Check(**{**vars(c), "context": "container"})
        for c in p.check_models(model_cache, model_cache / "models.lock.json")
    ]
    if selected_missing:
        checks.append(
            p.Check(
                "selected_models",
                "Selected models installed",
                p.FAIL,
                "not installed: " + ", ".join(selected_missing),
                f"Run `EXTRA_MODELS={','.join(selected_missing)} make prereq`",
                context="container",
            )
        )
    if optional_missing:
        checks.append(
            p.Check(
                "optional_models",
                "Optional models",
                p.INFO,
                "not installed (not offered in Settings): " + ", ".join(optional_missing),
                f"To add them: `EXTRA_MODELS={','.join(optional_missing)} make prereq`",
                blocking=False,
                context="container",
            )
        )
    checks.append(p.Check(**{**vars(p.check_memory()), "context": "container"}))
    checks.append(p.Check(**{**vars(p.check_disk(data_dir)), "context": "container"}))
    return p.report(p.apply_injection(checks), "container")
