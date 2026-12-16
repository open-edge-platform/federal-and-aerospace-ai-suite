# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Prints the OpenVINO devices that can run a model in the chatqna image (make prereq).

A device counts only when a tiny model compiles and runs on it, so a device node without
a working user-space driver (for example an NPU with a mismatched firmware) is not chosen as
a default. Output: one line, space-separated base names (CPU GPU NPU), no network access.

Usage (see scripts/lib.sh probe_devices):
  python /opt/doc-assistant/probe_devices.py
"""

from __future__ import annotations

import sys


def works(core, model, device: str) -> bool:
    import numpy as np

    try:
        compiled = core.compile_model(model, device)
        result = compiled(np.ones((1, 8), dtype=np.float32))[0]
        return bool(np.allclose(result, 2.0))
    except Exception as exc:  # any driver or compiler failure: not usable
        print(
            f"probe: {device}: {type(exc).__name__}: {str(exc).splitlines()[0][:160] if str(exc) else ''}",
            file=sys.stderr,
        )
        return False


def main() -> int:
    import openvino as ov
    from openvino import opset13 as ops

    core = ov.Core()
    param = ops.parameter([1, 8], ov.Type.f32)
    model = ov.Model([ops.add(param, ops.constant(1.0, ov.Type.f32))], [param], "probe")
    seen = []
    for device in core.available_devices:
        base = device.split(".")[0].upper()
        if base not in seen and works(core, model, device):
            seen.append(base)
    print(" ".join(seen))
    return 0


if __name__ == "__main__":
    sys.exit(main())
