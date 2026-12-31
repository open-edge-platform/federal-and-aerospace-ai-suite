#!/bin/bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# ==============================================================================
# E2E validator for UAV Vision Analytics (standalone / pymavlink) + UAV Ground Station
#
# Exercises the application the way its skills and guides document it: through
# `make` targets, the nginx reverse proxy (never a direct pipeline-server port) and
# the container names set by `container_name:` in the compose files.
#
#   Stage 1  pre-flight: Docker, .env, GPU/NPU discovery
#   Stage 2  models: YOLO11s and the VLM (make model / make vlm-model)
#   Stage 3  stack: make pymav-up, nginx -> DLSPS, registered pipelines
#   Stage 4  one detection(+captioning) pipeline by REST, RTSP and MQTT caption checks
#   Stage 4b pipeline manager (--start-now) against a cameras file
#   Stage 5  ground station (basic or with VSS): dashboard, relay, VSS containers
#   Stage 6  clean teardown
#
# Usage:
#   validate_e2e_uav_app.sh [-i]      -i asks the questions the skills ask a user
#
# Settings (environment): DET_DEVICE_CHOICE=auto|cpu|gpu|npu  CAPTIONING_CHOICE=auto|off|cpu|gpu
#   GROUND_STATION_CHOICE=no|basic|vss  GS_VSS_DEVICE_CHOICE=auto|cpu|gpu|npu
#   auto uses every accelerator the host has: detection NPU > GPU > CPU, captions GPU > CPU. A device counts when the
#   host has it and .env maps it into the containers (make init); a host whose device .env does not map fails the run
#   instead of being tested on the CPU.
#   The cameras file of stage 4b is configs/cameras-pymavlink.yaml when it asks for the resolved devices (NPU detection,
#   GPU captions), otherwise a one-camera file with the resolved devices under /tmp.
#   E2E_KEEP_STACK=1 leaves the stacks running at the end (default: tear down)
#   E2E_APP_ROOT=<dir> run against another tree (an unzipped uav-mission-apps.zip)
#   E2E_DASHBOARD_STREAM=require|try|skip  stage 5: a real browser (Playwright) must see the camera playing on the dashboard
#       (default try = WARN when it does not, require = FAIL, as CI uses; skip = not checked)
#   E2E_PYTHON=<python> a Python with Playwright for the dashboard check (default python3; see requirements-e2e.txt)
#   E2E_ARTIFACT_DIR=<dir> where the dashboard screenshot goes (default /tmp)
#   E2E_RESULT_FILE=<path> one "STATUS<TAB>message" line per check and a last "EXIT<TAB>code" line, for the test runner
#
# Every check prints [PASS], [WARN] or [FAIL]. A [FAIL] stops the run with exit code 1; any other failing command stops
# it with that command's exit code and a [FAIL] naming it. The stacks are torn down on every exit.
# ==============================================================================

set -euo pipefail
set -o errtrace

# Three folders up: tests/e2e -> tests -> uav-vision-analytics -> repository root
E2E_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUITE_ROOT="${E2E_APP_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
UVA_DIR="${SUITE_ROOT}/uav-vision-analytics"
UGS_DIR="${SUITE_ROOT}/uav-ground-station"

GREEN='\033[0;32m'; RED='\033[0;31m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; CYAN='\033[0;36m'; NC='\033[0m'

record() {
    [ -n "${E2E_RESULT_FILE:-}" ] || return 0
    local message="${2//$'\t'/ }"
    printf '%s\t%s\n' "$1" "${message//$'\n'/ }" >> "${E2E_RESULT_FILE}"
}
log_info() { echo -e "${BLUE}[INFO]${NC}  $*"; }
log_pass() { echo -e "${GREEN}[PASS]${NC}  $*"; record PASS "$*"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC}  $*"; record WARN "$*"; }
log_fail() { echo -e "${RED}[FAIL]${NC}  $*"; record FAIL "$*"; exit 1; }
log_ask()  { echo -e "${CYAN}[ASK]${NC}   $*"; }

on_error() {
    local code=$1 line=$2 command=$3
    [ "${BASHPID}" = "$$" ] || return 0   # reported once, by the main shell
    echo -e "${RED}[FAIL]${NC}  line ${line}: '${command}' exited with ${code}"
    record FAIL "line ${line}: '${command}' exited with ${code}"
}
trap 'on_error "$?" "${LINENO}" "${BASH_COMMAND}"' ERR

INTERACTIVE=0
for arg in "$@"; do
    case "$arg" in
        -i|--interactive) INTERACTIVE=1 ;;
        -h|--help) awk 'NR <= 3 { next } !/^#/ { exit } { sub(/^# ?/, ""); print }' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown argument: $arg (see --help)" >&2; exit 2 ;;
    esac
done

DET_DEVICE_CHOICE="${DET_DEVICE_CHOICE:-auto}"
CAPTIONING_CHOICE="${CAPTIONING_CHOICE:-auto}"
GROUND_STATION_CHOICE="${GROUND_STATION_CHOICE:-basic}"
GS_VSS_DEVICE_CHOICE="${GS_VSS_DEVICE_CHOICE:-auto}"

ask() {  # $1 question, $2 name of the variable that keeps its value on an empty answer
    local answer=""
    log_ask "$1"
    read -r -p "> " answer || answer=""
    if [ -n "$answer" ]; then printf -v "$2" '%s' "$answer"; fi
}
if [ "$INTERACTIVE" = "1" ]; then
    ask "Detection device for the smoke-test pipeline? [auto/cpu/gpu/npu]" DET_DEVICE_CHOICE
    ask "VLM scene captioning on the smoke-test pipeline? [auto/off/cpu/gpu] (never npu)" CAPTIONING_CHOICE
    ask "Also deploy the ground station? [no/basic/vss]" GROUND_STATION_CHOICE
    ask "If vss: VSS inference device? [auto/cpu/gpu/npu]" GS_VSS_DEVICE_CHOICE
fi

NGINX_CONTAINER="uav-va-nginx"
BROKER_CONTAINER="uav-va-broker"
DLSPS_CONTAINER="uav-va-dlstreamer-pipeline-server"
GS_BACKEND_CONTAINER="uav-gs-backend"
GS_MEDIAMTX_CONTAINER="uav-gs-mediamtx"
GS_VSS_MANAGER_CONTAINER="uav-gs-vss-pipeline-manager"
E2E_STREAM=uav-e2e-stream
DASH_STREAM=uav-e2e-dash

SAVED_HTTP_PROXY="${http_proxy:-${HTTP_PROXY:-}}"
SAVED_HTTPS_PROXY="${https_proxy:-${HTTPS_PROXY:-}}"
with_proxy() { http_proxy="${SAVED_HTTP_PROXY}" https_proxy="${SAVED_HTTPS_PROXY}" no_proxy="localhost,127.0.0.0/8" "$@"; }

VA_COMPOSE=()   # COMPOSE_PYMAV override for a host without a GPU
STARTED_IDS=(); E2E_CAMERAS_FILE=""; BASE_URL=""
MANAGER_STARTED=0; GS_UP=0; GS_VSS_UP=0; VA_UP=0

env_get() {  # value of $1 in the .env file $2 (default ./.env); empty when unset
    grep -E "^$1=" "${2:-.env}" 2>/dev/null | tail -n 1 | cut -d= -f2- || true
}
api() { curl -k -s --noproxy '*' --connect-timeout 5 -m "${API_TIMEOUT:-30}" "$@"; }
delete_instance() { api -o /dev/null -X DELETE "${BASE_URL}/pipelines/$1" || true; }
active_ids() {  # ids of the instances that run or are about to
    api "${BASE_URL}/pipelines/status" | python3 -c \
        "import json,sys; print(' '.join(p['id'] for p in json.load(sys.stdin) if p.get('state') in ('RUNNING','QUEUED','STARTING')))" 2>/dev/null || true
}
instance_state() {  # "STATE AVG_FPS" of one instance
    api "${BASE_URL}/pipelines/$1/status" | python3 -c \
        "import json,sys; d=json.load(sys.stdin); print(d.get('state', 'UNKNOWN'), round(d.get('avg_fps') or 0, 2))" 2>/dev/null || echo "UNKNOWN 0"
}
post_pipeline() {  # $1 REST path, $2 body; prints the instance id, or "HTTP <code>: <reply>" and fails
    local reply code body
    reply="$(API_TIMEOUT=120 api -w '\n%{http_code}' -X POST "${BASE_URL}$1" -H "Content-Type: application/json" -d "$2")" || reply=$'\n000'
    code="${reply##*$'\n'}"
    body="$(tr -d '" \r\n' <<<"${reply%$'\n'*}")"
    if [ "$code" = "200" ] && [[ "$body" =~ ^[0-9a-f]{32}$ ]]; then
        echo "$body"
        return 0
    fi
    echo "HTTP ${code}: ${body:0:300}"
    return 1
}
wait_until() {  # $1 seconds, $2 interval, then a command; true as soon as the command succeeds
    local deadline=$((SECONDS + $1)) interval=$2
    shift 2
    until "$@"; do
        [ "$SECONDS" -lt "$deadline" ] || return 1
        sleep "$interval"
    done
}

cleanup() {
    local exit_code=$?
    trap - ERR
    set +e
    if [ -n "${BASE_URL}" ]; then
        for id in ${STARTED_IDS[@]+"${STARTED_IDS[@]}"}; do delete_instance "$id"; done
    fi
    [ -z "${E2E_CAMERAS_FILE}" ] || rm -f "${E2E_CAMERAS_FILE}"
    if [ "${MANAGER_STARTED}" = "1" ]; then docker exec "${DLSPS_CONTAINER}" pkill -f "pipeline_manager.py" >/dev/null 2>&1; fi
    if [ "${E2E_KEEP_STACK:-0}" != "1" ]; then
        if [ "${GS_VSS_UP}" = "1" ]; then ( cd "${UGS_DIR}" && make down-vss >/dev/null 2>&1 )
        elif [ "${GS_UP}" = "1" ]; then ( cd "${UGS_DIR}" && make down >/dev/null 2>&1 ); fi
        if [ "${VA_UP}" = "1" ]; then ( cd "${UVA_DIR}" && make pymav-down ${VA_COMPOSE[@]+"${VA_COMPOSE[@]}"} >/dev/null 2>&1 ); fi
    fi
    record EXIT "${exit_code}"
    exit "${exit_code}"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# ==============================================================================
echo "== STAGE 1: pre-flight, Docker access, accelerators"
# ==============================================================================
docker ps >/dev/null 2>&1 || log_fail "Docker socket permission denied. Run: sudo usermod -aG docker \$USER && newgrp docker"
log_pass "Docker daemon is accessible."

[ -d "${UVA_DIR}" ] || log_fail "uav-vision-analytics not found at ${UVA_DIR}"
cd "${UVA_DIR}"
if [ ! -f .env ]; then
    log_info ".env not found; running 'make init' to create it and detect devices."
    make init </dev/null
fi
log_pass ".env present."

HOST_IP="$(env_get HOST_IP)"
HOST_IP="${HOST_IP:-127.0.0.1}"
log_info "Using HOST_IP from .env: ${HOST_IP}"

# Every device node .env maps must exist, or compose cannot start the pipeline server (a card renumbered after an update).
for spec in GPU_DEVICE:/dev/dri/card0 GPU_RENDER_DEVICE:/dev/dri/renderD128 NPU_DEVICE:/dev/null; do
    name="${spec%%:*}"; value="$(env_get "${name}")"; value="${value:-${spec#*:}}"
    [ "${value}" = "/dev/null" ] || [ -e "${value}" ] \
        || log_fail "${name}=${value} in .env does not exist on this host; delete .env and run 'make init' again."
done

# A device counts when the host has it (as `make init` detects it) and .env maps it into the pipeline server.
HAVE_GPU=0; HAVE_NPU=0
if compgen -G '/dev/dri/card*' >/dev/null && compgen -G '/dev/dri/renderD*' >/dev/null; then
    if [ "$(env_get GPU_RENDER_DEVICE)" = "/dev/null" ] || [ "$(env_get GPU_DEVICE)" = "/dev/null" ]; then
        log_fail "The host has an Intel GPU but .env maps none (GPU_DEVICE=/dev/null); delete .env and run 'make init' again."
    fi
    HAVE_GPU=1
    log_pass "Intel GPU detected and mapped into the pipeline server."
fi
if compgen -G '/dev/accel/accel*' >/dev/null; then
    npu="$(env_get NPU_DEVICE)"
    if [ -z "${npu}" ] || [ "${npu}" = "/dev/null" ]; then
        log_fail "The host has an Intel NPU but .env maps none (NPU_DEVICE=${npu:-<unset>}); delete .env and run 'make init' again."
    fi
    HAVE_NPU=1
    log_pass "Intel NPU detected and mapped into the pipeline server."
fi
if [ "$HAVE_GPU" = "0" ] && [ "$HAVE_NPU" = "0" ]; then log_info "No GPU/NPU detected; CPU only."; fi

if grep -q '^GPU_DEVICE=/dev/null' .env; then
    # compose cannot map /dev/dri for the metrics-manager there; being privileged, it sees the host's devices anyway
    VA_COMPOSE=(COMPOSE_PYMAV="docker-compose-pymavlink.yml -f ${E2E_DIR}/docker-compose-no-gpu.yml")
    log_info "No GPU (GPU_DEVICE=/dev/null): starting the stack without the /dev/dri mapping of the metrics-manager."
fi

available() {  # $1 = cpu|gpu|npu
    case "$1" in cpu) true ;; gpu) [ "$HAVE_GPU" = "1" ] ;; npu) [ "$HAVE_NPU" = "1" ] ;; *) false ;; esac
}
DET_DEVICE="${DET_DEVICE_CHOICE,,}"
if [ "$DET_DEVICE" = "auto" ]; then
    if available npu; then DET_DEVICE="npu"; elif available gpu; then DET_DEVICE="gpu"; else DET_DEVICE="cpu"; fi
fi
case "$DET_DEVICE" in cpu|gpu|npu) ;; *) log_fail "DET_DEVICE_CHOICE=${DET_DEVICE_CHOICE}: use auto, cpu, gpu or npu." ;; esac
available "$DET_DEVICE" || log_fail "Detection on ${DET_DEVICE^^} was asked for, but this host has no ${DET_DEVICE^^} mapped."

CAP_DEVICE="${CAPTIONING_CHOICE,,}"
case "$CAP_DEVICE" in
    auto) if available gpu; then CAP_DEVICE="gpu"; else CAP_DEVICE="cpu"; fi ;;
    off) CAP_DEVICE="" ;;
    cpu|gpu) available "$CAP_DEVICE" || log_fail "Captions on ${CAP_DEVICE^^} were asked for, but this host has no ${CAP_DEVICE^^} mapped." ;;
    npu) log_fail "captioning.device: npu requested -- the VLM has no NPU plugin." ;;
    *) log_fail "CAPTIONING_CHOICE=${CAPTIONING_CHOICE}: use auto, off, cpu or gpu." ;;
esac

GS_VSS_DEVICE="${GS_VSS_DEVICE_CHOICE^^}"
if [ "$GS_VSS_DEVICE" = "AUTO" ]; then
    if available gpu; then GS_VSS_DEVICE="GPU"; elif available npu; then GS_VSS_DEVICE="NPU"; else GS_VSS_DEVICE="CPU"; fi
fi
case "$GS_VSS_DEVICE" in CPU|GPU|NPU) ;; *) log_fail "GS_VSS_DEVICE_CHOICE=${GS_VSS_DEVICE_CHOICE}: use auto, cpu, gpu or npu." ;; esac
case "$GROUND_STATION_CHOICE" in no|basic|vss) ;; *) log_fail "GROUND_STATION_CHOICE=${GROUND_STATION_CHOICE}: use no, basic or vss." ;; esac
log_pass "Devices: detection=${DET_DEVICE}, captioning=${CAP_DEVICE:-off}, vss-device=${GS_VSS_DEVICE}"

# ==============================================================================
echo "== STAGE 2: detection and captioning models"
# ==============================================================================
YOLO_XML="resources/models/yolo11s/yolo11s_openvino_model/yolo11s.xml"
if [ -f "${YOLO_XML}" ]; then
    log_pass "Detection model found: ${YOLO_XML}"
else
    log_info "Detection model missing; running 'make model'."
    with_proxy make model ACCEPT_LICENSE=y </dev/null
    [ -f "${YOLO_XML}" ] || log_fail "'make model' did not produce ${YOLO_XML}."
    log_pass "Detection model exported: ${YOLO_XML}"
fi
if [ -n "$CAP_DEVICE" ]; then
    NEED_FILE="resources/ov_models/${CAP_DEVICE}/InternVL2-1B/openvino_language_model.xml"
    if [ -f "${NEED_FILE}" ]; then
        log_pass "VLM model (InternVL2-1B) verified for ${CAP_DEVICE^^}."
    else
        log_info "VLM model missing for ${CAP_DEVICE^^}; running 'make vlm-model'."
        with_proxy make vlm-model VLM_DEVICE="${CAP_DEVICE^^}" ACCEPT_LICENSE=y </dev/null
        [ -f "${NEED_FILE}" ] || log_fail "'make vlm-model' did not produce ${NEED_FILE}."
        log_pass "VLM model exported for ${CAP_DEVICE^^}."
    fi
else
    log_info "Captioning disabled for this run; skipping the VLM model check."
fi

# ==============================================================================
echo "== STAGE 3: UAV Vision Analytics stack, nginx, pipelines"
# ==============================================================================
VA_UP=1
make pymav-up ${VA_COMPOSE[@]+"${VA_COMPOSE[@]}"}

unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
export no_proxy="*" NO_PROXY="*"
BASE_URL="https://${HOST_IP}"

rest_ok() { [ "$(api -o /dev/null -w '%{http_code}' "${BASE_URL}/pipelines/status")" = "200" ]; }
wait_until 180 2 rest_ok || log_fail "DLSPS did not become reachable via nginx within 180 s (${BASE_URL}/pipelines/status)."
log_pass "Nginx (${NGINX_CONTAINER}) -> DLSPS reverse proxy is healthy (HTTP 200)."

REGISTERED=$(docker exec "${DLSPS_CONTAINER}" python3 -c \
    "import json; print(' '.join(p['name'] for p in json.load(open('/home/pipeline-server/config.json'))['config']['pipelines']))")
[ -n "${REGISTERED}" ] || log_fail "The pipeline server's config.json lists no pipeline."
log_pass "Registered pipelines: ${REGISTERED}"

# ==============================================================================
echo "== STAGE 4: one pipeline through the REST API, RTSP and MQTT"
# ==============================================================================
CAMERAS_LABEL="configs/cameras-pymavlink.yaml"
CAMERAS_ARG=""
CAMERAS_MAKE=()   # CAMERAS=<file> when the cameras file is not the shipped one
if [ "$DET_DEVICE" != "npu" ] || [ "$CAP_DEVICE" != "gpu" ]; then
    # The shipped file detects on the NPU and captions on the GPU. For other devices one camera with the resolved
    # devices runs through the same check, manager and status code. /tmp is mounted into the pipeline server.
    E2E_CAMERAS_FILE="$(mktemp --suffix=.yaml /tmp/uav-e2e-cameras.XXXXXX)"
    chmod 644 "${E2E_CAMERAS_FILE}"
    CAP_ENABLED=false
    if [ -n "$CAP_DEVICE" ]; then CAP_ENABLED=true; fi
    cat > "${E2E_CAMERAS_FILE}" <<YAML
version: 1
cameras:
  - id: front_camera
    video: uav_sample_front.avi
    detection: {device: ${DET_DEVICE}, model: yolo11s/yolo11s_openvino_model/yolo11s.xml}
    captioning: {enabled: ${CAP_ENABLED}, device: ${CAP_DEVICE:-cpu}, max_new_tokens: 30}
YAML
    CAMERAS_LABEL="${E2E_CAMERAS_FILE}"
    CAMERAS_ARG="${E2E_CAMERAS_FILE}"
    CAMERAS_MAKE=(CAMERAS="${E2E_CAMERAS_FILE}")
    log_info "Checking one camera (detection ${DET_DEVICE^^}, captions ${CAP_DEVICE:-off}) in ${CAMERAS_LABEL} instead of the shipped file."
fi
make check-cameras ${CAMERAS_MAKE[@]+"${CAMERAS_MAKE[@]}"} || log_fail "${CAMERAS_LABEL} failed validation."
log_pass "Camera configuration is valid."

if [ -n "$CAP_DEVICE" ]; then TARGET_PIPELINE="uav_object_detection_${DET_DEVICE}_${CAP_DEVICE}"
else TARGET_PIPELINE="uav_object_detection_${DET_DEVICE}"; fi
grep -qw "${TARGET_PIPELINE}" <<<"${REGISTERED}" || log_fail "${TARGET_PIPELINE} is not registered in the pipeline server."
MQTT_TOPIC="uav/caption/e2e_validation"

if [ -n "$CAP_DEVICE" ]; then
    PAYLOAD='{"destination":{"frame":{"type":"rtsp","path":"uav-e2e-stream","encoding":"h264"}},"parameters":{"video":"uav_sample_front.avi","overlay_label":"UAV_E2E_Validation","mqtt_topic":"'"${MQTT_TOPIC}"'"}}'
else
    PAYLOAD='{"destination":{"frame":{"type":"rtsp","path":"uav-e2e-stream","encoding":"h264"}},"parameters":{"video":"uav_sample_front.avi","overlay_label":"UAV_E2E_Validation"}}'
fi

if ! REPLY_ID="$(post_pipeline "/pipelines/user_defined_pipelines/${TARGET_PIPELINE}" "${PAYLOAD}")"; then
    log_fail "Failed to launch pipeline ${TARGET_PIPELINE}: ${REPLY_ID}"
fi
INSTANCE_ID="${REPLY_ID}"
STARTED_IDS+=("${INSTANCE_ID}")
log_pass "Launched pipeline ${TARGET_PIPELINE}, instance ${INSTANCE_ID}."

STATE="UNKNOWN"; FPS=0
settled() {
    read -r STATE FPS <<<"$(instance_state "${INSTANCE_ID}")"
    case "$STATE" in RUNNING|ABORTED|ERROR|COMPLETED) true ;; *) false ;; esac
}
wait_until 180 2 settled || true
[ "$STATE" = "RUNNING" ] || log_fail "Pipeline state is '${STATE}' after up to 180 s (expected RUNNING)."
frames_flow() { read -r STATE FPS <<<"$(instance_state "${INSTANCE_ID}")"; [ "$STATE" = "RUNNING" ] && awk -v fps="${FPS}" 'BEGIN { exit !(fps > 0) }'; }
wait_until 60 2 frames_flow || log_fail "Pipeline '${TARGET_PIPELINE}' is ${STATE} but processes no frames (avg_fps ${FPS})."
log_pass "Pipeline '${TARGET_PIPELINE}' is RUNNING at ${FPS} FPS."

if [ -n "$CAP_DEVICE" ]; then
    CAPTION_SAMPLE=$(docker exec "${BROKER_CONTAINER}" mosquitto_sub -h localhost -p 1883 -t "${MQTT_TOPIC}" -C 1 -W 180 2>/dev/null || true)
    [ -n "$CAPTION_SAMPLE" ] || log_fail "No caption on ${MQTT_TOPIC} within 180 s of the pipeline running."
    log_pass "Live VLM caption received over MQTT: ${CAPTION_SAMPLE:0:120}"
fi

if command -v ffprobe >/dev/null 2>&1; then
    RTSP_URL="rtsp://${HOST_IP}:8555/${E2E_STREAM}"
    is_h264() {
        [ "$(timeout 15 ffprobe -v error -rtsp_transport tcp -select_streams v:0 -show_entries stream=codec_name \
            -of default=noprint_wrappers=1:nokey=1 "${RTSP_URL}" 2>/dev/null)" = "h264" ]
    }
    wait_until 60 2 is_h264 || log_fail "ffprobe could not read an H.264 stream from ${RTSP_URL} within 60 s."
    log_pass "RTSP stream ${RTSP_URL} is H.264 and readable."
else
    log_warn "ffprobe not installed; skipped the RTSP stream check."
fi

api -o /dev/null -X DELETE "${BASE_URL}/pipelines/${INSTANCE_ID}" || true
stopped() { read -r STATE FPS <<<"$(instance_state "${INSTANCE_ID}")"; [ "$STATE" != "RUNNING" ] && [ "$STATE" != "QUEUED" ]; }
wait_until 45 1 stopped || log_fail "Instance ${INSTANCE_ID} still ${STATE} 45 s after DELETE."

# ==============================================================================
echo "== STAGE 4b: pipeline manager against ${CAMERAS_LABEL}"
# ==============================================================================
if docker exec "${DLSPS_CONTAINER}" pgrep -f "pipeline_manager.py" >/dev/null 2>&1; then
    log_fail "A pipeline manager already runs in ${DLSPS_CONTAINER}; stop it (or recreate the stack) before this check."
fi
MANAGER_ARGS=(--start-now)
if [ -n "${CAMERAS_ARG}" ]; then MANAGER_ARGS+=(--config "${CAMERAS_ARG}"); fi
docker exec -d -e HOST_IP="${HOST_IP}" "${DLSPS_CONTAINER}" python3 /home/pipeline-server/scripts/pipeline_manager.py "${MANAGER_ARGS[@]}"
MANAGER_STARTED=1
CAMERAS_STATUS=""
all_cameras_match() {
    CAMERAS_STATUS="$(make cameras-status ${CAMERAS_MAKE[@]+"${CAMERAS_MAKE[@]}"} 2>&1)" || return 1
    ! grep -qE "not running|NO: restart" <<<"${CAMERAS_STATUS}"
}
# The manager starts the cameras one after the other and waits up to 180 s for each (model compile, VLM load).
if ! wait_until 300 5 all_cameras_match; then
    echo "${CAMERAS_STATUS}"
    log_fail "Not every enabled camera in ${CAMERAS_LABEL} ran as the file asks within 300 s (make cameras-status above)."
fi
echo "${CAMERAS_STATUS}"
log_pass "Every enabled camera in ${CAMERAS_LABEL} is RUNNING via the pipeline manager."

# ==============================================================================
echo "== STAGE 5: ground station (${GROUND_STATION_CHOICE})"
# ==============================================================================
if [ "$GROUND_STATION_CHOICE" = "no" ]; then
    log_info "Ground station skipped (GROUND_STATION_CHOICE=no)."
elif [ ! -d "${UGS_DIR}" ]; then
    log_fail "uav-ground-station not found at ${UGS_DIR}."
else
    cd "${UGS_DIR}"
    if [ ! -f .env ]; then
        log_info "Ground-station .env not found; running 'make init'."
        if [ "$GROUND_STATION_CHOICE" = "vss" ]; then make init ACCEPT_VSS_MODELS=y </dev/null; else make init </dev/null; fi
    fi
    if grep -q '^VIZ_COMPANION_HOST=' .env; then sed -i "s|^VIZ_COMPANION_HOST=.*|VIZ_COMPANION_HOST=${HOST_IP}|" .env; fi

    if [ "$GROUND_STATION_CHOICE" = "vss" ]; then
        MISSING_VARS=""
        for v in VSS_MINIO_USER VSS_MINIO_PASSWORD VSS_POSTGRES_USER VSS_POSTGRES_PASSWORD VSS_EMBEDDING_MODEL DATAPREP_DETECTION_MODEL; do
            [ -n "$(env_get "$v")" ] || MISSING_VARS="${MISSING_VARS} ${v}"
        done
        if [ -n "$MISSING_VARS" ]; then
            log_warn "VSS requested but .env is missing:${MISSING_VARS}; using the basic viewer (make up)."
            GROUND_STATION_CHOICE="basic"
        else
            GS_VSS_UP=1; GS_UP=1
            with_proxy make up-vss DEVICE="${GS_VSS_DEVICE}" </dev/null
            MISMATCH=""
            for v in VSS_INGEST_EMBEDDING_DEVICE VSS_DETECTION_DEVICE VSS_QUERY_EMBEDDING_DEVICE; do
                got="$(env_get "$v")"; [ "$got" = "$GS_VSS_DEVICE" ] || MISMATCH="${MISMATCH} ${v}=${got:-<unset>}"
            done
            [ -z "$MISMATCH" ] || log_fail "'make up-vss DEVICE=${GS_VSS_DEVICE}' did not set:${MISMATCH}"
            log_pass "make up-vss DEVICE=${GS_VSS_DEVICE} set all three VSS device variables in .env."
        fi
    fi
    if [ "$GROUND_STATION_CHOICE" = "basic" ]; then
        GS_UP=1
        with_proxy make up </dev/null
    fi

    # read after `make up`, which may move a busy port
    GS_HOST_IP="$(env_get VIZ_HOST_IP)"; GS_PORT="$(env_get VIZ_PORT)"
    case "${GS_HOST_IP}" in ""|0.0.0.0) GS_HOST_IP="127.0.0.1" ;; esac
    GS_URL="http://${GS_HOST_IP}:${GS_PORT:-8080}"
    gs_ok() { [ "$(curl -s --noproxy '*' -m 10 -o /dev/null -w '%{http_code}' "${GS_URL}/")" = "200" ]; }
    wait_until 120 2 gs_ok || log_fail "Ground-station dashboard did not become reachable at ${GS_URL}/ within 120 s."
    log_pass "Ground-station dashboard (${GS_BACKEND_CONTAINER}) is healthy at ${GS_URL}/."
    grep -qx "${GS_MEDIAMTX_CONTAINER}" < <(docker ps --format '{{.Names}}') || log_fail "${GS_MEDIAMTX_CONTAINER} is not running."
    log_pass "H.264 relay sidecar (${GS_MEDIAMTX_CONTAINER}) is running."
    RELAY_CODE=$(curl -s --noproxy "*" -m 30 -X POST -o /dev/null -w "%{http_code}" \
        "${GS_URL}/api/relay-path?host=${HOST_IP}&camera=uav-front-camera" || echo "000")
    [ "$RELAY_CODE" = "200" ] || log_fail "Dashboard relay-path API returned HTTP ${RELAY_CODE}."
    log_pass "Dashboard relay-path API accepted ${HOST_IP} / uav-front-camera."

    # The dashboard shows a camera through the mediamtx relay (RTSP -> WebRTC) in an iframe with a <video>.
    DASH_MODE="${E2E_DASHBOARD_STREAM:-try}"
    if [ "${DASH_MODE}" != "skip" ]; then
        dash_fail() { if [ "${DASH_MODE}" = "require" ]; then log_fail "$*"; else log_warn "$*"; fi; }
        if ! DASH_ID="$(post_pipeline "/pipelines/user_defined_pipelines/uav_object_detection_cpu" \
                '{"destination":{"frame":{"type":"rtsp","path":"uav-e2e-dash","encoding":"h264"}},"parameters":{"video":"uav_sample_front.avi","overlay_label":"UAV_E2E_Dashboard"}}')"; then
            dash_fail "Could not start the stream for the dashboard check: ${DASH_ID}"
        else
            STARTED_IDS+=("${DASH_ID}")
            # A real browser, as a user would: connect the UAV on the dashboard and check the camera's video plays.
            if "${E2E_PYTHON:-python3}" "${E2E_DIR}/dashboard_stream_check.py" --dashboard "${GS_URL}" \
                    --uav-host "${HOST_IP}" --camera "${DASH_STREAM}" --screenshot "${E2E_ARTIFACT_DIR:-/tmp}/e2e-dashboard.png"; then
                log_pass "The stream ${DASH_STREAM} plays on the dashboard (picture received, clock running)."
            else
                dash_fail "The stream ${DASH_STREAM} does not play on the dashboard (see the check output above)."
            fi
            delete_instance "${DASH_ID}"
        fi
    fi
    DETECT=$(curl -s --noproxy "*" -m 30 "${GS_URL}/api/detect-pipelines?host=${HOST_IP}" | python3 -c \
        "import sys,json; d=json.load(sys.stdin); print(len(d.get('cameras', [])) if d.get('reachable') else -1)" 2>/dev/null || echo -1)
    [ "${DETECT}" -ge 1 ] || log_fail "Ground station sees no running camera on ${HOST_IP} (detect-pipelines gave ${DETECT})."
    log_pass "Ground station sees ${DETECT} running camera(s) on ${HOST_IP}."
    if [ "$GS_VSS_UP" = "1" ]; then
        vss_running() { grep -qx "${GS_VSS_MANAGER_CONTAINER}" < <(docker ps --format '{{.Names}}'); }
        if wait_until 300 10 vss_running; then
            log_pass "VSS pipeline-manager is running; Live Natural Language Search is enabled."
        else
            log_warn "${GS_VSS_MANAGER_CONTAINER} not running after 300 s (a first-run model download can take longer)."
        fi
    fi
    cd "${UVA_DIR}"
fi

# ==============================================================================
echo "== STAGE 6: clean teardown"
# ==============================================================================
for id in $(active_ids); do delete_instance "$id"; done
docker exec "${DLSPS_CONTAINER}" pkill -f "pipeline_manager.py" >/dev/null 2>&1 || true
MANAGER_STARTED=0
nothing_active() { [ -z "$(active_ids)" ]; }
wait_until 60 2 nothing_active || log_fail "Instances still active 60 s after stopping them: $(active_ids)"
log_pass "All pipelines stopped cleanly; active/queued/starting count is 0."
STARTED_IDS=()

if [ "${E2E_KEEP_STACK:-0}" = "1" ]; then
    log_info "E2E_KEEP_STACK=1: leaving the stacks running."
    GS_UP=0; GS_VSS_UP=0; VA_UP=0
else
    if [ "$GS_VSS_UP" = "1" ]; then ( cd "${UGS_DIR}" && make down-vss ); GS_VSS_UP=0; GS_UP=0
    elif [ "$GS_UP" = "1" ]; then ( cd "${UGS_DIR}" && make down ); GS_UP=0; fi
    make pymav-down ${VA_COMPOSE[@]+"${VA_COMPOSE[@]}"}
    VA_UP=0
    log_pass "Stack torn down cleanly."
fi
echo -e "${GREEN}[OK] E2E validation finished.${NC}"
