# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Loads the VA scripts as modules (they live in a folder that is mounted into the container, not in a package)."""

import importlib.util
import os
import sys
import tempfile
from functools import lru_cache

from . import repo


def _load(name: str, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=1)
def camera_config():
    return _load("camera_config", repo.VA / "scripts" / "camera_config.py")


@lru_cache(maxsize=1)
def manager():
    """mavlink_pipeline_manager.py, which the container mounts as pipeline_manager.py."""
    camera_config()
    os.environ.setdefault("MAVLINK20", "1")
    # never the real /tmp/pipeline_manager.lock of a manager running on this host
    os.environ.setdefault("PIPELINE_MANAGER_LOCK", os.path.join(tempfile.mkdtemp(prefix="uav-tests-"), "pipeline_manager.lock"))
    return _load("pipeline_manager", repo.VA / "scripts" / "mavlink_pipeline_manager.py")


def pipeline_config(name: str) -> list:
    """The pipelines of configs/<name>.json."""
    return repo.load_json(repo.VA / "configs" / f"{name}.json")["config"]["pipelines"]


@lru_cache(maxsize=None)
def pipeline_names(*names: str) -> frozenset:
    """The pipeline names the given configs/<name>.json files register together."""
    return frozenset(p["name"] for name in names for p in pipeline_config(name))


def pipeline_properties(name: str) -> dict:
    """Pipeline name -> its JSON-schema request parameters, from configs/<name>.json."""
    return {p["name"]: p["parameters"]["properties"] for p in pipeline_config(name)}


CONFIG_FILES = {"pymavlink": "config-pymavlink", "realsense": "config-pymavlink-realsense"}

# shipped cameras file (configs/) -> the pipeline config (configs/<name>.json) it runs against
SHIPPED_CAMERAS = {"cameras-pymavlink.yaml": "config-pymavlink", "cameras-uavsdk.yaml": "config-uavsdk"}
