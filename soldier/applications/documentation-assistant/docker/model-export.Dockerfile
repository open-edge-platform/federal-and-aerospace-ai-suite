# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Model-export image, used by `make prereq` only (never at runtime): exports embedding models
# whose architecture needs a newer transformers than the chatqna image can take (EmbeddingGemma 2:
# transformers >= 5.18; the chatqna image ships 5.15). Runs offline on the seeded
# cache. sentence-transformers, torchvision and pillow are only there for the parity check
# against the reference pipeline. OpenVINO matches the chatqna image (2026.5.0).
ARG PYTHON_IMAGE
FROM ${PYTHON_IMAGE}

RUN set -eux; \
    apt-get update; apt-get upgrade -y --no-install-recommends; rm -rf /var/lib/apt/lists/*; \
    pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu \
      torch==2.9.1+cpu torchvision==0.24.1+cpu \
      transformers==5.19.0 tokenizers==0.23.2 huggingface-hub==1.33.0 safetensors==0.8.0 \
      sentence-transformers==6.1.0 pillow==13.0.0 numpy==2.5.3 pyyaml==6.0.3 \
      openvino==2026.5.0 openvino-tokenizers==2026.5.0.0; \
    pip check; \
    python -c "from transformers.models.embedding_gemma2 import EmbeddingGemma2Model; import openvino_tokenizers, sentence_transformers"; \
    useradd --uid 1000 --create-home appuser
USER appuser

COPY --chown=appuser:appuser scripts/seed_models.py scripts/export_model.py /opt/doc-assistant/

LABEL org.opencontainers.image.title="doc-assistant model export" \
      org.opencontainers.image.description="Offline embedding export (transformers 5.19, OpenVINO 2026.5.0) for make prereq"
