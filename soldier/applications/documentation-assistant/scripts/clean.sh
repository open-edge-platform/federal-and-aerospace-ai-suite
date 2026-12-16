#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# `make clean`: removes everything `make prereq` created on this device: data (library,
# database, model cache, metrics), .env, the Python venv, the desktop launcher and kiosk browser
# profile, and the locally built images.
# Docker, drivers, group memberships and the pulled base images stay.
. "$(dirname "$0")/lib.sh"
load_env
compose --profile bench down --remove-orphans --volumes 2>/dev/null || true
rm_data "$DATA_DIR" "$APP_DIR/reports"
for image in "${CHATQNA_IMAGE:-}" "${BACKEND_IMAGE:-}" "${UI_IMAGE:-}" "${MODEL_EXPORT_IMAGE:-}"; do
  [[ -n "$image" ]] && docker image rm "$image" >/dev/null 2>&1 || true
done
rm -f "$ENV_FILE"
rm -rf "$APP_DIR/.venv" "$KIOSK_PROFILE"
rm -f "$DESKTOP_FILE"
log "cleaned"
