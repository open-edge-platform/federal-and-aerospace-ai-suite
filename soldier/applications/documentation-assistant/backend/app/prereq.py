# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Prerequisite checks.

Standard library only: the same module runs on the host (`make check`, via
scripts/check.py) and inside the backend container (`/api/v1/prereq`). No check
opens a network connection to the outside; `network` only reports whether a
default route exists.

Failure injection for tests: PREREQ_INJECT_FAIL=<id>[,<id>...] forces checks to fail.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

OK, WARN, FAIL, INFO = "ok", "warn", "fail", "info"
ORDER = {FAIL: 0, WARN: 1, INFO: 2, OK: 3}
INTEL_VENDOR = "0x8086"
# Needed by `make prereq` to build the app images, not at runtime.
BUILD_ONLY_IMAGES = {"NODE_BUILD_IMAGE", "CHATQNA_BASE_IMAGE", "PYTHON_BUILD_IMAGE", "MODEL_EXPORT_IMAGE"}


@dataclass
class Check:
    id: str
    title: str
    status: str
    detail: str = ""
    fix: str = ""
    blocking: bool = True
    context: str = "host"
    data: dict = field(default_factory=dict)


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="ascii", errors="replace").strip()
    except OSError:
        return None


def _mem_total_gb() -> float:
    for line in (_read(Path("/proc/meminfo")) or "").splitlines():
        if line.startswith("MemTotal:"):
            return int(line.split()[1]) / 1024 / 1024
    return 0.0


def render_nodes(sys_root: Path = Path("/sys"), dev_root: Path = Path("/dev")) -> list[dict]:
    nodes = []
    for node in sorted((sys_root / "class" / "drm").glob("renderD*")):
        device = node / "device"
        driver = device / "driver"
        nodes.append(
            {
                "node": str(dev_root / "dri" / node.name),
                "present": (dev_root / "dri" / node.name).exists(),
                "vendor": _read(device / "vendor"),
                "driver": os.path.basename(os.readlink(driver)) if driver.is_symlink() else None,
            }
        )
    return nodes


def accel_nodes(sys_root: Path = Path("/sys"), dev_root: Path = Path("/dev")) -> list[dict]:
    nodes = []
    for node in sorted((sys_root / "class" / "accel").glob("accel*")):
        driver = node / "device" / "driver"
        nodes.append(
            {
                "node": str(dev_root / "accel" / node.name),
                "present": (dev_root / "accel" / node.name).exists(),
                "driver": os.path.basename(os.readlink(driver)) if driver.is_symlink() else None,
            }
        )
    return nodes


def check_gpu(sys_root: Path = Path("/sys"), dev_root: Path = Path("/dev")) -> Check:
    nodes = render_nodes(sys_root, dev_root)
    intel = [n for n in nodes if n["vendor"] == INTEL_VENDOR and n["driver"] in ("xe", "i915")]
    if intel:
        n = intel[0]
        return Check(
            "gpu",
            "Intel GPU (render node, xe/i915 driver)",
            OK,
            f"{n['node']} driver={n['driver']}",
            blocking=False,
            data={"nodes": nodes},
        )
    detail = "no Intel render node" + (
        f" (found: {', '.join(n['node'] + ' ' + str(n['driver']) for n in nodes)})" if nodes else ""
    )
    return Check(
        "gpu",
        "Intel GPU (render node, xe/i915 driver)",
        WARN,
        detail,
        "Install the Intel GPU driver (xe or i915). Without it only CPU placements are offered.",
        blocking=False,
        data={"nodes": nodes},
    )


def check_npu(sys_root: Path = Path("/sys"), dev_root: Path = Path("/dev")) -> Check:
    nodes = accel_nodes(sys_root, dev_root)
    vpu = [n for n in nodes if n["driver"] == "intel_vpu"]
    if vpu:
        return Check(
            "npu", "Intel NPU (/dev/accel, intel_vpu driver)", OK, vpu[0]["node"], blocking=False, data={"nodes": nodes}
        )
    return Check(
        "npu",
        "Intel NPU (/dev/accel, intel_vpu driver)",
        INFO,
        "not found; models run on GPU or CPU",
        "Use a kernel with the intel_vpu driver (Ubuntu 24.04 HWE) to offer NPU placements.",
        blocking=False,
        data={"nodes": nodes},
    )


DEFAULT_DEVICE_KEYS = {
    "llm": "DEFAULT_LLM_DEVICE",
    "embedding": "DEFAULT_EMBEDDING_DEVICE",
    "reranker": "DEFAULT_RERANKER_DEVICE",
}


def check_default_devices(env: dict, gpu: bool, npu: bool) -> Check:
    """The per-stage default devices written by `make prereq` must exist on this host."""
    present = {"CPU", *(["GPU"] if gpu else []), *(["NPU"] if npu else [])}
    defaults = {stage: env.get(key, "").upper() for stage, key in DEFAULT_DEVICE_KEYS.items()}
    missing = {stage: d for stage, d in defaults.items() if d and d not in present}
    detail = ", ".join(f"{stage} {d or 'default'}" for stage, d in defaults.items())
    if missing:
        return Check(
            "default_devices",
            "Default model placement",
            WARN,
            f"{detail}; not present: {', '.join(sorted(set(missing.values())))}",
            "Remove the DEFAULT_*_DEVICE lines from .env and run `make prereq` to detect again",
            blocking=False,
            data={"defaults": defaults},
        )
    return Check("default_devices", "Default model placement", OK, detail, blocking=False, data={"defaults": defaults})


def check_render_gid(env: dict, dev_root: Path = Path("/dev")) -> Check:
    nodes = sorted((dev_root / "dri").glob("renderD*"))
    if not nodes:
        return Check("render_gid", "Render group for containers", INFO, "no render node", blocking=False)
    gid = str(nodes[0].stat().st_gid)
    configured = env.get("RENDER_GID")
    if configured == gid:
        return Check("render_gid", "Render group for containers", OK, f"gid {gid}", blocking=False)
    return Check(
        "render_gid",
        "Render group for containers",
        WARN,
        f".env RENDER_GID={configured!r}, {nodes[0]} group is {gid}",
        "Run `make prereq` to regenerate .env",
        blocking=False,
    )


def check_memory(min_gb: float = 12.0, ok_gb: float = 16.0) -> Check:
    gb = _mem_total_gb()
    status = OK if gb >= ok_gb else WARN if gb >= min_gb else FAIL
    return Check(
        "memory",
        "Memory",
        status,
        f"{gb:.1f} GB total",
        "" if status == OK else f"At least {ok_gb:.0f} GB recommended for Phi-3.5-mini INT8 + embedding",
        blocking=status == FAIL,
        data={"total_gb": round(gb, 1)},
    )


def check_disk(path: Path, min_gb: float = 3.0, ok_gb: float = 10.0) -> Check:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = shutil.disk_usage(probe).free / 1024**3
    status = OK if free >= ok_gb else WARN if free >= min_gb else FAIL
    return Check(
        "disk",
        "Free disk space",
        status,
        f"{free:.1f} GB free at {path}",
        "" if status == OK else "Free disk space: uploads and indexes need room",
        blocking=status == FAIL,
        data={"free_gb": round(free, 1)},
    )


def _hf_dir(cache: Path, model_id: str) -> Path:
    return cache / ("models--" + model_id.replace("/", "--"))


def check_models(cache: Path, lock_path: Path) -> list[Check]:
    if not lock_path.is_file():
        return [
            Check(
                "models", "Model cache", FAIL, f"{lock_path.name} not found", "Run `make prereq` (needs network once)"
            )
        ]
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    checks = []
    for m in lock.get("models", []):
        if not m.get("seeded", True):
            continue
        cid = f"model:{m['id']}"
        ref = _read(_hf_dir(cache, m["id"]) / "refs" / "main")
        converted = cache / m["id"] / "openvino_model.xml"
        npu_export = cache / m["id"] / "npu" / "openvino_model.xml"
        if ref is None or not converted.is_file():
            checks.append(Check(cid, f"Model {m['id']}", FAIL, "not in the model cache", "Run `make prereq`"))
        elif m.get("npu_files") and not npu_export.is_file():
            checks.append(
                Check(
                    cid, f"Model {m['id']}", FAIL, "NPU export (npu/) missing from the model cache", "Run `make prereq`"
                )
            )
        elif ref != m["revision"]:
            checks.append(
                Check(
                    cid,
                    f"Model {m['id']}",
                    FAIL,
                    f"revision {ref[:12]} differs from lock {m['revision'][:12]}",
                    "Run `make clean` and `make prereq` to re-seed the approved revision",
                )
            )
        else:
            bin_path = converted.with_suffix(".bin")
            size = bin_path.stat().st_size if bin_path.is_file() else 0
            expected = m.get("files", {}).get("openvino_model.bin", {}).get("bytes")
            if expected and expected != size:
                checks.append(
                    Check(
                        cid,
                        f"Model {m['id']}",
                        FAIL,
                        "converted model size differs from lock",
                        "Run `make clean` and `make prereq`",
                    )
                )
            else:
                npu = ", NPU export" if m.get("npu_files") else ""
                checks.append(
                    Check(
                        cid,
                        f"Model {m['id']}",
                        OK,
                        f"revision {ref[:12]}, {size / 1024**3:.2f} GB{npu}",
                        data={"revision": ref},
                    )
                )
    return checks


def check_network() -> Check:
    lines = (_read(Path("/proc/net/route")) or "").splitlines()[1:]
    has_default = any(line.split()[1] == "00000000" for line in lines if len(line.split()) > 1)
    return Check(
        "network",
        "Network",
        INFO,
        "default route present (not needed at runtime)" if has_default else "offline (supported)",
        blocking=False,
        data={"default_route": has_default},
    )


def check_docker(images: list[str]) -> list[Check]:
    docker = shutil.which("docker")
    if not docker:
        return [
            Check(
                "docker", "Docker Engine", FAIL, "docker CLI not found", "Install Docker Engine and the compose plugin"
            )
        ]
    try:
        out = subprocess.run(
            [docker, "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return [Check("docker", "Docker Engine", FAIL, "Docker did not respond", "Start the Docker daemon")]
    except OSError:
        return [Check("docker", "Docker Engine", FAIL, "docker CLI could not be run", "Start the Docker daemon")]
    if out.returncode != 0:
        return [
            Check(
                "docker",
                "Docker Engine",
                FAIL,
                out.stderr.strip()[:200],
                "Start Docker and add your user to the docker group",
            )
        ]
    checks = [Check("docker", "Docker Engine", OK, f"server {out.stdout.strip()}")]
    compose = subprocess.run(
        [docker, "compose", "version", "--short"], capture_output=True, text=True, timeout=15, check=False
    )
    checks.append(
        Check(
            "compose",
            "Docker Compose plugin",
            OK if compose.returncode == 0 else FAIL,
            compose.stdout.strip() or compose.stderr.strip()[:200],
            "Install docker-compose-plugin",
        )
    )
    missing = []
    for image in images:
        res = subprocess.run(
            [docker, "image", "inspect", "--format", "{{.Id}}", image],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if res.returncode != 0:
            missing.append(image)
    checks.append(
        Check(
            "images",
            "Container images",
            FAIL if missing else OK,
            f"missing: {', '.join(missing)}" if missing else f"{len(images)} present",
            "Run `make prereq`" if missing else "",
            data={"missing": missing},
        )
    )
    return checks


def parse_env(path: Path) -> dict:
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else []:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def apply_injection(checks: list[Check], inject: str | None = None) -> list[Check]:
    inject = inject if inject is not None else os.environ.get("PREREQ_INJECT_FAIL", "")
    wanted = {s.strip() for s in inject.split(",") if s.strip()}
    for c in checks:
        if c.id in wanted or c.id.split(":")[0] in wanted:
            c.status, c.detail, c.blocking = FAIL, f"[injected failure] {c.detail}", True
    return checks


def host_checks(app_dir: Path, data_dir: Path) -> list[Check]:
    env = parse_env(app_dir / ".env")
    images_env = parse_env(app_dir / "config" / "images.env")
    images = [v for k, v in images_env.items() if k.endswith("_IMAGE") and k not in BUILD_ONLY_IMAGES]
    checks: list[Check] = []
    checks += check_docker(images)
    checks.append(
        Check(
            "env",
            "Generated .env",
            OK if env else FAIL,
            ".env present" if env else ".env missing",
            "" if env else "Run `make prereq`",
        )
    )
    gpu = check_gpu()
    npu = check_npu()
    checks.append(gpu)
    checks.append(check_render_gid(env))
    checks.append(npu)
    checks.append(check_default_devices(env, gpu.status == OK, npu.status == OK))
    checks += check_models(
        data_dir / "chatqna" / "model_cache", data_dir / "chatqna" / "model_cache" / "models.lock.json"
    )
    config = data_dir / "chatqna" / "config" / "config.yaml"
    checks.append(
        Check(
            "chatqna_config",
            "chatqna-core config",
            OK if config.is_file() else FAIL,
            str(config.relative_to(app_dir)) if config.is_file() else "not rendered",
            "Run `make prereq`",
        )
    )
    checks.append(check_memory())
    checks.append(check_disk(data_dir))
    checks.append(check_network())
    return apply_injection(checks)


def report(checks: list[Check], context: str) -> dict:
    for c in checks:
        c.context = c.context or context
    statuses = {c.status for c in checks}
    worst = next((s for s in (FAIL, WARN) if s in statuses), OK)
    blocking_failures = [c.id for c in checks if c.status == FAIL and c.blocking]
    return {
        "context": context,
        "generated_at": time.time(),
        "ok": not blocking_failures,
        "blocking_failures": blocking_failures,
        "worst": worst,
        "checks": [asdict(c) for c in sorted(checks, key=lambda c: ORDER[c.status])],
    }


def format_human(rep: dict) -> str:
    icon = {OK: "[ OK ]", WARN: "[WARN]", FAIL: "[FAIL]", INFO: "[INFO]"}
    lines = []
    for c in rep["checks"]:
        lines.append(f"{icon[c['status']]} {c['title']}: {c['detail']}")
        if c["status"] in (FAIL, WARN) and c["fix"]:
            lines.append(f"       fix: {c['fix']}")
    lines.append("")
    lines.append(
        "All required prerequisites are met."
        if rep["ok"]
        else f"Missing prerequisites: {', '.join(rep['blocking_failures'])}"
    )
    return "\n".join(lines)
