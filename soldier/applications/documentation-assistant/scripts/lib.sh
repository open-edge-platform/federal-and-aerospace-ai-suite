# shellcheck shell=bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# Shared helpers for the Makefile scripts. Source from bash: . "$(dirname "$0")/lib.sh"
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_DIR="${APP_DIR}/data"
# probe_devices.py, seed_models.py and export_model.py run in the chatqna image from here.
SCRIPTS_MOUNT=(-v "${APP_DIR}/scripts:/opt/doc-assistant:ro")
ENV_FILE="${APP_DIR}/.env"
IMAGES_ENV="${APP_DIR}/config/images.env"
# shellcheck disable=SC2034  # used by the scripts that source lib.sh
DESKTOP_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/applications/doc-assistant.desktop"
# shellcheck disable=SC2034
KIOSK_PROFILE="$HOME/.config/doc-assistant-kiosk"

log()  { printf '\033[1;34m[doc-assistant]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[doc-assistant] warning:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[doc-assistant] error:\033[0m %s\n' "$*" >&2; exit 1; }

# Loads images.env and .env into the shell (KEY=VALUE lines only).
load_env() {
  local f
  for f in "$IMAGES_ENV" "$ENV_FILE"; do
    [[ -f "$f" ]] || continue
    while IFS='=' read -r key value; do
      [[ -z "$key" || "$key" == \#* ]] && continue
      export "$key=$value"
    done < <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' "$f")
  done
}

has_intel_gpu() {
  local n
  for n in /sys/class/drm/renderD*; do
    [[ -e "$n/device/vendor" ]] && [[ "$(cat "$n/device/vendor")" == "0x8086" ]] && return 0
  done
  return 1
}

has_npu() { [[ -e /dev/accel/accel0 ]]; }

# Prints the devices that run a test model in the chatqna image (e.g. "CPU GPU NPU").
# Falls back to the host device nodes when the image is not built yet.
probe_devices() {
  local flags=() out
  if has_intel_gpu && [[ -e /dev/dri ]]; then flags+=(--device /dev/dri); fi
  if has_npu; then flags+=(--device /dev/accel); fi
  if docker image inspect "${CHATQNA_IMAGE:-}" >/dev/null 2>&1 && out="$(docker run --rm --network none \
      --user "${APP_UID}:${APP_GID}" --group-add "${RENDER_GID:-0}" -e HOME=/tmp "${flags[@]}" \
      "${SCRIPTS_MOUNT[@]}" --entrypoint python "$CHATQNA_IMAGE" /opt/doc-assistant/probe_devices.py 2>/dev/null)"; then
    echo "$out"
    return 0
  fi
  out="CPU"
  if has_intel_gpu; then out+=" GPU"; fi
  if has_npu; then out+=" NPU"; fi
  echo "$out"
}

# first_device "<available>" PREFERRED... : the first preferred device that is available.
first_device() {
  local available=" $1 " d; shift
  for d in "$@"; do
    if [[ "$available" == *" $d "* ]]; then echo "$d"; return 0; fi
  done
  echo CPU
}

# docker compose with the app's env files and the device/ephemeral overrides.
compose() {
  local files=(-f "$APP_DIR/compose/compose.yaml")
  if has_intel_gpu && [[ -e /dev/dri ]]; then files+=(-f "$APP_DIR/compose/compose.gpu.yaml"); fi
  if has_npu; then files+=(-f "$APP_DIR/compose/compose.npu.yaml"); fi
  if [[ "${EPHEMERAL:-0}" == "1" ]]; then files+=(-f "$APP_DIR/compose/compose.ephemeral.yaml"); fi
  local envs=(--env-file "$IMAGES_ENV")
  [[ -f "$ENV_FILE" ]] && envs+=(--env-file "$ENV_FILE")
  docker compose "${envs[@]}" "${files[@]}" --profile "${COMPOSE_PROFILE:-core}" "$@"
}

# Runs a one-off backend CLI command (render-config, architecture, models-lock).
backend_cli() {
  docker run --rm --network none \
    --user "${APP_UID}:${APP_GID}" \
    -e CONFIG_DIR=/config -e DATA_DIR=/data -e CHATQNA_CONFIG_DIR=/chatqna-config \
    -e MODEL_CACHE_DIR=/models -e COMPOSE_FILE_PATH=/compose/compose.yaml \
    -e DEFAULT_LLM_DEVICE="${DEFAULT_LLM_DEVICE:-}" \
    -e DEFAULT_EMBEDDING_DEVICE="${DEFAULT_EMBEDDING_DEVICE:-}" \
    -e DEFAULT_RERANKER_DEVICE="${DEFAULT_RERANKER_DEVICE:-}" \
    -v "$APP_DIR/config:/config:ro" \
    -v "$DATA_DIR/app:/data" \
    -v "$DATA_DIR/chatqna/config:/chatqna-config" \
    -v "$DATA_DIR/chatqna/model_cache:/models" \
    -v "$DATA_DIR/host:/host" \
    -v "$APP_DIR/compose/compose.yaml:/compose/compose.yaml:ro" \
    "$BACKEND_IMAGE" python -m app.cli "$@"
}

# Removes paths that containers may have created as another user (metrics-manager runs as root).
rm_data() {
  local target
  for target in "$@"; do
    [[ -e "$target" ]] || continue
    if ! rm -rf "$target" 2>/dev/null; then
      docker run --rm --network none --user 0 --entrypoint rm \
        -v "$(dirname "$target"):/p" "${NGINX_IMAGE}" -rf "/p/$(basename "$target")"
    fi
  done
}
