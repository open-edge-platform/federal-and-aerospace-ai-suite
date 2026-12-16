# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Derived chatqna-core image: the pinned stock image with app/ from CHATQNA_SOURCE, the pinned
# edge-ai-libraries commit. The stock image already ships everything else: OpenVINO 2026.5.0
# (with GenAI for the LLM on the NPU), the Gemma 4 dependencies, the GPU runtime and the NPU
# user-space driver (linux-npu-driver 1.39.1). The source must match the base release in
# pyproject.toml/uv.lock; bump both together. `make prereq` bind-mounts the model seeding
# scripts (scripts/lib.sh SCRIPTS_MOUNT).
ARG CHATQNA_BASE_IMAGE
FROM ${CHATQNA_BASE_IMAGE}

# OS security fixes released after the pinned base digest. Deliberately unpinned: current patches
# take priority over bit-for-bit reproducible builds.
USER root
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
USER appuser

RUN rm -rf /my-app/app
COPY --from=chatqna-src --chown=appuser:appuser app /my-app/app

LABEL org.opencontainers.image.title="doc-assistant chatqna-core" \
      org.opencontainers.image.description="intel/chatqna core image with app/ pinned to an edge-ai-libraries commit"
