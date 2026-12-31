# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The REST routes each component offers, as the guides may use them."""

from . import gs

# DL Streamer Pipeline Server (through nginx), and the metrics-manager routes nginx forwards
DLSPS_ROUTES = [
    ("GET", r"/pipelines"),
    ("GET", r"/pipelines/status"),
    ("GET", r"/pipelines/[^/]+"),
    ("GET", r"/pipelines/[^/]+/status"),
    ("POST", r"/pipelines/user_defined_pipelines/[^/]+"),
    ("DELETE", r"/pipelines/[^/]+"),
    ("GET", r"/api/v1/metrics/latest"),
    ("GET", r"/metrics/stream"),
]


def gs_routes() -> list:
    return gs.routes()
