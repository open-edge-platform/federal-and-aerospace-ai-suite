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
#   Stage 4b pipeline manager (--start-now) against configs/cameras-pymavlink.yaml
#   Stage 5  ground station (basic or with VSS): dashboard, relay, VSS containers
#   Stage 6  clean teardown
#
# Derived from the validate_e2e_uav_app.sh of the repository root; the UAV Mission
# Compute SDK and the application's SDK mode are not part of it.
#
# Usage:
#   validate_e2e_uav_app.sh [-i]      -i asks the questions the skills ask a user
#
# Settings (environment): DET_DEVICE_CHOICE=auto|cpu|gpu|npu  CAPTIONING_CHOICE=auto|off|cpu|gpu
#   GROUND_STATION_CHOICE=no|basic|vss  GS_VSS_DEVICE_CHOICE=auto|cpu|gpu|npu
#   E2E_KEEP_STACK=1 leaves the stacks running at the end (default: tear down)
#   E2E_APP_ROOT=<dir> run against another tree (an unzipped uav-mission-apps.zip)
#   E2E_DASHBOARD_STREAM=require|try|skip  stage 5: a real browser (Playwright) must see the camera playing on the dashboard
#       (default try = WARN when it does not, require = FAIL, as CI uses; skip = not checked)
#   E2E_PYTHON=<python> a Python with Playwright for the dashboard check (default python3; see requirements-e2e.txt)
#   E2E_ARTIFACT_DIR=<dir> where the dashboard screenshot goes (default /tmp)
#   E2E_RESULT_FILE=<path> writes one "STATUS<TAB>message" line per check, for the test runner
#
# Every check prints [PASS], [WARN] or [FAIL]. A [FAIL] stops the run with exit code 1.
# ==============================================================================

set -e
set -o pipefail

# Three folders up: tests/e2e -> tests -> uav-vision-analytics -> repository root
# E2E_APP_ROOT points the run at another tree, e.g. an unzipped uav-mission-apps.zip (it has no tests/ folder).
E2E_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUITE_ROOT="${E2E_APP_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
UVA_DIR="${SUITE_ROOT}/uav-vision-analytics"
UGS_DIR="${SUITE_ROOT}/uav-ground-station"

GREEN='\033[0;32m'; RED='\033[0;31m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; CYAN='\033[0;36m'; NC='\033[0m'

record()   { [ -n "${E2E_RESULT_FILE:-}" ] && printf '%s\t%s\n' "$1" "$2" >> "${E2E_RESULT_FILE}" || true; }
log_info() { echo -e "${BLUE}[INFO]${NC}  $*"; }
log_pass() { echo -e "${GREEN}[PASS]${NC}  $*"; record PASS "$*"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC}  $*"; record WARN "$*"; }
log_fail() { echo -e "${RED}[FAIL]${NC}  $*"; record FAIL "$*"; exit 1; }
log_ask()  { echo -e "${CYAN}[ASK]${NC}   $*"; }

INTERACTIVE=0
for arg in "$@"; do
    case "$arg" in
        -i|--interactive) INTERACTIVE=1 ;;
        -h|--help) sed -n 2,33p "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    esac
done

DET_DEVICE_CHOICE="${DET_DEVICE_CHOICE:-auto}"
CAPTIONING_CHOICE="${CAPTIONING_CHOICE:-auto}"
GROUND_STATION_CHOICE="${GROUND_STATION_CHOICE:-basic}"
GS_VSS_DEVICE_CHOICE="${GS_VSS_DEVICE_CHOICE:-auto}"

if [ "$INTERACTIVE" = "1" ]; then
    log_ask "Detection device for the smoke-test pipeline? [auto/cpu/gpu/npu]"
    read -r -p "> " ans; [ -n "$ans" ] && DET_DEVICE_CHOICE="$ans"
    log_ask "VLM scene captioning on the smoke-test pipeline? [auto/off/cpu/gpu] (never npu)"
    read -r -p "> " ans; [ -n "$ans" ] && CAPTIONING_CHOICE="$ans"
    log_ask "Also deploy the ground station? [no/basic/vss]"
    read -r -p "> " ans; [ -n "$ans" ] && GROUND_STATION_CHOICE="$ans"
    log_ask "If vss: VSS inference device? [auto/cpu/gpu/npu]"
    read -r -p "> " ans; [ -n "$ans" ] && GS_VSS_DEVICE_CHOICE="$ans"
fi

NGINX_CONTAINER="uav-va-nginx"
BROKER_CONTAINER="uav-va-broker"
DLSPS_CONTAINER="uav-va-dlstreamer-pipeline-server"
GS_BACKEND_CONTAINER="uav-gs-backend"
GS_MEDIAMTX_CONTAINER="uav-gs-mediamtx"

SAVED_HTTP_PROXY="${http_proxy:-${HTTP_PROXY:-}}"
SAVED_HTTPS_PROXY="${https_proxy:-${HTTPS_PROXY:-}}"

INSTANCE_ID=""; MANAGER_STARTED=0; GS_UP=0; GS_VSS_UP=0; VA_UP=0

cleanup() {
    local exit_code=$?
    if [ -n "${INSTANCE_ID}" ] && [ -n "${BASE_URL:-}" ]; then
        curl -k -s --noproxy "*" -X DELETE "${BASE_URL}/pipelines/${INSTANCE_ID}" >/dev/null 2>&1 || true
    fi
    rm -f "${UVA_DIR}/configs/e2e-cameras-cpu.yaml"
    [ "${MANAGER_STARTED}" = "1" ] && { docker exec "${DLSPS_CONTAINER}" pkill -f "pipeline_manager.py" >/dev/null 2>&1 || true; }
    if [ "${E2E_KEEP_STACK:-0}" != "1" ]; then
        if [ "${GS_VSS_UP}" = "1" ]; then ( cd "${UGS_DIR}" && make down-vss >/dev/null 2>&1 ) || true
        elif [ "${GS_UP}" = "1" ]; then ( cd "${UGS_DIR}" && make down >/dev/null 2>&1 ) || true; fi
        [ "${VA_UP}" = "1" ] && { ( cd "${UVA_DIR}" && make pymav-down >/dev/null 2>&1 ) || true; }
    fi
    exit "${exit_code}"
}
trap cleanup EXIT

# ==============================================================================
echo "== STAGE 1: pre-flight, Docker access, accelerators"
# ==============================================================================
docker ps >/dev/null 2>&1 || log_fail "Docker socket permission denied. Run: sudo usermod -aG docker \$USER && newgrp docker"
log_pass "Docker daemon is accessible."

[ -d "${UVA_DIR}" ] || log_fail "uav-vision-analytics not found at ${UVA_DIR}"
cd "${UVA_DIR}"
if [ ! -f .env ]; then
    log_warn ".env not found; running 'make init' to create it and detect devices."
    make init </dev/null
fi
log_pass ".env present."

HOST_IP="$(grep -E '^HOST_IP=' .env | cut -d= -f2)"
[ -z "${HOST_IP}" ] && HOST_IP="127.0.0.1"
log_info "Using HOST_IP from .env: ${HOST_IP}"

HAVE_GPU=0; HAVE_NPU=0
[ -e /dev/dri/renderD128 ] && HAVE_GPU=1 && log_pass "Intel GPU detected."
[ -e /dev/accel/accel0 ] && HAVE_NPU=1 && log_pass "Intel NPU detected."
[ "$HAVE_GPU" = "0" ] && [ "$HAVE_NPU" = "0" ] && log_info "No GPU/NPU detected; CPU only."

if [ "$DET_DEVICE_CHOICE" = "auto" ]; then
    if [ "$HAVE_NPU" = "1" ]; then DET_DEVICE="npu"; elif [ "$HAVE_GPU" = "1" ]; then DET_DEVICE="gpu"; else DET_DEVICE="cpu"; fi
else DET_DEVICE="${DET_DEVICE_CHOICE,,}"; fi
if [ "$CAPTIONING_CHOICE" = "auto" ]; then
    if [ "$HAVE_GPU" = "1" ]; then CAP_DEVICE="gpu"; else CAP_DEVICE="cpu"; fi
elif [ "$CAPTIONING_CHOICE" = "off" ]; then CAP_DEVICE=""
else CAP_DEVICE="${CAPTIONING_CHOICE,,}"; fi
[ "$CAP_DEVICE" = "npu" ] && log_fail "captioning.device: npu requested -- the VLM has no NPU plugin."
if [ "$GS_VSS_DEVICE_CHOICE" = "auto" ]; then
    if [ "$HAVE_GPU" = "1" ]; then GS_VSS_DEVICE="GPU"; elif [ "$HAVE_NPU" = "1" ]; then GS_VSS_DEVICE="NPU"; else GS_VSS_DEVICE="CPU"; fi
else GS_VSS_DEVICE="${GS_VSS_DEVICE_CHOICE^^}"; fi
log_info "Resolved: detection=${DET_DEVICE}, captioning=${CAP_DEVICE:-off}, vss-device=${GS_VSS_DEVICE}"

# ==============================================================================
echo "== STAGE 2: detection and captioning models"
# ==============================================================================
YOLO_XML="resources/models/yolo11s/yolo11s_openvino_model/yolo11s.xml"
if [ -f "${YOLO_XML}" ]; then
    log_pass "Detection model found: ${YOLO_XML}"
else
    log_info "Detection model missing; running 'make model'."
    http_proxy="${SAVED_HTTP_PROXY}" https_proxy="${SAVED_HTTPS_PROXY}" no_proxy="localhost,127.0.0.0/8" make model ACCEPT_LICENSE=y
    [ -f "${YOLO_XML}" ] || log_fail "'make model' did not produce ${YOLO_XML}."
    log_pass "Detection model exported: ${YOLO_XML}"
fi
if [ -n "$CAP_DEVICE" ]; then
    NEED_FILE="resources/ov_models/${CAP_DEVICE}/InternVL2-1B/openvino_language_model.xml"
    if [ -f "${NEED_FILE}" ]; then
        log_pass "VLM model (InternVL2-1B) verified for ${CAP_DEVICE^^}."
    else
        log_info "VLM model missing for ${CAP_DEVICE^^}; running 'make vlm-model'."
        http_proxy="${SAVED_HTTP_PROXY}" https_proxy="${SAVED_HTTPS_PROXY}" no_proxy="localhost,127.0.0.0/8" \
            make vlm-model VLM_DEVICE="${CAP_DEVICE^^}" ACCEPT_LICENSE=y
        [ -f "${NEED_FILE}" ] || log_fail "'make vlm-model' did not produce ${NEED_FILE}."
        log_pass "VLM model exported for ${CAP_DEVICE^^}."
    fi
else
    log_info "Captioning disabled for this run; skipping the VLM model check."
fi

# ==============================================================================
echo "== STAGE 3: UAV Vision Analytics stack, nginx, pipelines"
# ==============================================================================
make pymav-up
VA_UP=1

unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
export no_proxy="*" NO_PROXY="*"
BASE_URL="https://${HOST_IP}"

CODE="000"
for _ in $(seq 1 30); do
    CODE=$(curl -k -s --noproxy "*" -o /dev/null -w "%{http_code}" "${BASE_URL}/pipelines/status" || echo "000")
    [ "$CODE" = "200" ] && break
    sleep 2
done
[ "$CODE" = "200" ] || log_fail "DLSPS did not become reachable via nginx (HTTP $CODE)."
log_pass "Nginx (${NGINX_CONTAINER}) -> DLSPS reverse proxy is healthy (HTTP 200)."

REGISTERED=$(docker exec "${DLSPS_CONTAINER}" python3 -c \
    "import json; print(' '.join(p['name'] for p in json.load(open('/home/pipeline-server/config.json'))['config']['pipelines']))")
log_pass "Registered pipelines: ${REGISTERED}"
echo "${REGISTERED}" | grep -q "uav_object_detection_${DET_DEVICE}" \
    && log_pass "A uav_object_detection_${DET_DEVICE}* pipeline is registered." \
    || log_warn "Expected a uav_object_detection_${DET_DEVICE}* pipeline name; the matrix may have changed."

# ==============================================================================
echo "== STAGE 4: one pipeline through the REST API, RTSP and MQTT"
# ==============================================================================
CAMERAS_LABEL="configs/cameras-pymavlink.yaml"
CAMERAS_ARG=""
if [ -z "$CAP_DEVICE" ]; then
    # Without the VLM model (captioning off, e.g. CI) the shipped file cannot validate: it captions on the GPU. Use one
    # CPU camera, which exercises the same camera file, check and manager code.
    E2E_CAMERAS_FILE="${UVA_DIR}/configs/e2e-cameras-cpu.yaml"
    cat > "${E2E_CAMERAS_FILE}" <<'YAML'
version: 1
cameras:
  - id: front_camera
    video: uav_sample_front.avi
    detection: {device: cpu, model: yolo11s/yolo11s_openvino_model/yolo11s.xml}
    captioning: {enabled: false}
YAML
    CAMERAS_LABEL="configs/e2e-cameras-cpu.yaml"
    CAMERAS_ARG="/home/pipeline-server/configs/e2e-cameras-cpu.yaml"
    log_info "Captioning is off: checking ${CAMERAS_LABEL} (one CPU camera) instead of the shipped file."
fi
make check-cameras ${CAMERAS_ARG:+CAMERAS=${CAMERAS_ARG}} || log_fail "${CAMERAS_LABEL} failed validation."
log_pass "Camera configuration is valid."

if [ -n "$CAP_DEVICE" ]; then TARGET_PIPELINE="uav_object_detection_${DET_DEVICE}_${CAP_DEVICE}"
else TARGET_PIPELINE="uav_object_detection_${DET_DEVICE}"; fi
if ! echo "${REGISTERED}" | grep -qw "${TARGET_PIPELINE}"; then
    log_warn "${TARGET_PIPELINE} not registered; falling back to a CPU pipeline."
    if [ -n "$CAP_DEVICE" ]; then TARGET_PIPELINE="uav_object_detection_cpu_cpu"; else TARGET_PIPELINE="uav_object_detection_cpu"; fi
fi
MQTT_TOPIC="uav/caption/e2e_validation"

if [ -n "$CAP_DEVICE" ]; then
    PAYLOAD='{"destination":{"frame":{"type":"rtsp","path":"uav-e2e-stream","encoding":"h264"}},"parameters":{"video":"uav_sample_front.avi","overlay_label":"UAV_E2E_Validation","mqtt_topic":"'"${MQTT_TOPIC}"'"}}'
else
    PAYLOAD='{"destination":{"frame":{"type":"rtsp","path":"uav-e2e-stream","encoding":"h264"}},"parameters":{"video":"uav_sample_front.avi","overlay_label":"UAV_E2E_Validation"}}'
fi

INSTANCE_ID=$(curl -k -s --noproxy "*" -X POST "${BASE_URL}/pipelines/user_defined_pipelines/${TARGET_PIPELINE}" \
    -H "Content-Type: application/json" -d "${PAYLOAD}" | tr -d '"' | tr -d ' \n\r')
if [ -z "$INSTANCE_ID" ] || echo "$INSTANCE_ID" | grep -qi "error"; then
    log_fail "Failed to launch pipeline ${TARGET_PIPELINE}: ${INSTANCE_ID}"
fi
log_pass "Launched pipeline ${TARGET_PIPELINE}, instance ${INSTANCE_ID}."

STATE="UNKNOWN"
for _ in $(seq 1 90); do
    STATUS_JSON=$(curl -k -s --noproxy "*" "${BASE_URL}/pipelines/status")
    STATE=$(echo "$STATUS_JSON" | python3 -c "import sys,json; d=json.load(sys.stdin); print(next((p['state'] for p in d if p['id']=='${INSTANCE_ID}'), 'UNKNOWN'))")
    [ "$STATE" = "RUNNING" ] && break
    case "$STATE" in ABORTED|ERROR|COMPLETED) break ;; esac
    sleep 2
done
FPS=$(echo "$STATUS_JSON" | python3 -c "import sys,json; d=json.load(sys.stdin); print(round(next((p.get('avg_fps',0) for p in d if p['id']=='${INSTANCE_ID}'), 0), 2))")
[ "$STATE" = "RUNNING" ] || log_fail "Pipeline state is '${STATE}' (expected RUNNING)."
log_pass "Pipeline '${TARGET_PIPELINE}' is RUNNING at ${FPS} FPS."

if [ -n "$CAP_DEVICE" ]; then
    CAPTION_SAMPLE=$(docker exec "${BROKER_CONTAINER}" mosquitto_sub -h localhost -p 1883 -t "${MQTT_TOPIC}" -C 1 -W 60 2>/dev/null || true)
    if [ -n "$CAPTION_SAMPLE" ]; then log_pass "Live VLM caption received over MQTT: ${CAPTION_SAMPLE:0:120}..."
    else log_warn "No caption message captured within 60 s (the VLM may still be warming up)."; fi
fi

if command -v ffprobe >/dev/null 2>&1; then
    if timeout 10 ffprobe -v error -rtsp_transport tcp "rtsp://${HOST_IP}:8555/uav-e2e-stream" \
        -show_entries stream=codec_name -of default=noprint_wrappers=1 >/dev/null 2>&1; then
        log_pass "RTSP stream rtsp://${HOST_IP}:8555/uav-e2e-stream is readable."
    else log_warn "ffprobe could not read the RTSP stream yet (it may still be warming up)."; fi
else
    log_warn "ffprobe not installed; skipped the RTSP stream check."
fi

curl -k -s --noproxy "*" -X DELETE "${BASE_URL}/pipelines/${INSTANCE_ID}" >/dev/null 2>&1 || true
INSTANCE_ID=""
sleep 2

# ==============================================================================
echo "== STAGE 4b: pipeline manager against ${CAMERAS_LABEL}"
# ==============================================================================
docker exec -d -e HOST_IP="${HOST_IP}" "${DLSPS_CONTAINER}" python3 /home/pipeline-server/scripts/pipeline_manager.py --start-now ${CAMERAS_ARG:+--config ${CAMERAS_ARG}}
MANAGER_STARTED=1
sleep 15
CAMERAS_STATUS="$(make cameras-status ${CAMERAS_ARG:+CAMERAS=${CAMERAS_ARG}})"
echo "${CAMERAS_STATUS}"
if echo "${CAMERAS_STATUS}" | grep -q "not running"; then
    log_warn "At least one enabled camera is not running yet; it may still be starting."
else
    log_pass "Every enabled camera in ${CAMERAS_LABEL} is RUNNING via the pipeline manager."
fi

# ==============================================================================
echo "== STAGE 5: ground station (${GROUND_STATION_CHOICE})"
# ==============================================================================
if [ "$GROUND_STATION_CHOICE" = "no" ]; then
    log_info "Ground station skipped (GROUND_STATION_CHOICE=no)."
elif [ ! -d "${UGS_DIR}" ]; then
    log_warn "uav-ground-station not found at ${UGS_DIR}; skipped."
else
    cd "${UGS_DIR}"
    [ -f .env ] || { log_info "Ground-station .env not found; running 'make init'."; make init </dev/null; }
    GS_HOST_IP="$(grep -E '^VIZ_HOST_IP=' .env | cut -d= -f2)"; GS_PORT="$(grep -E '^VIZ_PORT=' .env | cut -d= -f2)"
    [ -z "${GS_HOST_IP}" ] && GS_HOST_IP="127.0.0.1"; [ -z "${GS_PORT}" ] && GS_PORT="8080"
    grep -q '^VIZ_COMPANION_HOST=' .env && sed -i "s|^VIZ_COMPANION_HOST=.*|VIZ_COMPANION_HOST=${HOST_IP}|" .env

    if [ "$GROUND_STATION_CHOICE" = "vss" ]; then
        MISSING_VARS=""
        for v in VSS_MINIO_USER VSS_MINIO_PASSWORD VSS_POSTGRES_USER VSS_POSTGRES_PASSWORD VSS_EMBEDDING_MODEL DATAPREP_DETECTION_MODEL; do
            val=$(grep -E "^${v}=" .env | cut -d= -f2-); [ -z "$val" ] && MISSING_VARS="${MISSING_VARS} ${v}"
        done
        if [ -n "$MISSING_VARS" ]; then
            log_warn "VSS requested but .env is missing:${MISSING_VARS}; using the basic viewer (make up)."
            GROUND_STATION_CHOICE="basic"
        else
            http_proxy="${SAVED_HTTP_PROXY}" https_proxy="${SAVED_HTTPS_PROXY}" no_proxy="localhost,127.0.0.0/8" make up-vss DEVICE="${GS_VSS_DEVICE}"
            GS_VSS_UP=1; GS_UP=1
            MISMATCH=""
            for v in VSS_INGEST_EMBEDDING_DEVICE VSS_DETECTION_DEVICE VSS_QUERY_EMBEDDING_DEVICE; do
                got="$(grep -E "^${v}=" .env | cut -d= -f2)"; [ "$got" = "$GS_VSS_DEVICE" ] || MISMATCH="${MISMATCH} ${v}=${got:-<unset>}"
            done
            [ -z "$MISMATCH" ] && log_pass "make up-vss DEVICE=${GS_VSS_DEVICE} set all three VSS device variables in .env." \
                              || log_warn "'make up-vss DEVICE=${GS_VSS_DEVICE}' did not set:${MISMATCH}"
        fi
    fi
    if [ "$GROUND_STATION_CHOICE" = "basic" ]; then
        http_proxy="${SAVED_HTTP_PROXY}" https_proxy="${SAVED_HTTPS_PROXY}" no_proxy="localhost,127.0.0.0/8" make up; GS_UP=1
    fi

    if [ "$GS_UP" = "1" ]; then
        GS_CODE="000"
        for _ in $(seq 1 30); do
            GS_CODE=$(curl -s --noproxy "*" -o /dev/null -w "%{http_code}" "http://${GS_HOST_IP}:${GS_PORT}/" || echo "000")
            [ "$GS_CODE" = "200" ] && break; sleep 2
        done
        [ "$GS_CODE" = "200" ] || log_fail "Ground-station dashboard did not become reachable (HTTP $GS_CODE)."
        log_pass "Ground-station dashboard (${GS_BACKEND_CONTAINER}) is healthy at http://${GS_HOST_IP}:${GS_PORT}/."
        docker ps --format '{{.Names}}' | grep -qx "${GS_MEDIAMTX_CONTAINER}" \
            && log_pass "H.264 relay sidecar (${GS_MEDIAMTX_CONTAINER}) is running." || log_warn "${GS_MEDIAMTX_CONTAINER} not found running."
        RELAY_CODE=$(curl -s --noproxy "*" -X POST -o /dev/null -w "%{http_code}" \
            "http://${GS_HOST_IP}:${GS_PORT}/api/relay-path?host=${HOST_IP}&camera=uav-front-camera" || echo "000")
        [ "$RELAY_CODE" = "200" ] && log_pass "Dashboard relay-path API accepted ${HOST_IP} / uav-front-camera." \
                                  || log_warn "Dashboard relay-path API returned HTTP ${RELAY_CODE}."
        # The dashboard shows a camera through the mediamtx relay (RTSP -> WebRTC) in an iframe with a <video>.
        DASH_MODE="${E2E_DASHBOARD_STREAM:-try}"
        if [ "${DASH_MODE}" != "skip" ] && [ "${GROUND_STATION_CHOICE}" != "no" ]; then
            dash_fail() { if [ "${DASH_MODE}" = "require" ]; then log_fail "$*"; else log_warn "$*"; fi; }
            DASH_ID=$(curl -k -s --noproxy "*" -X POST "${BASE_URL}/pipelines/user_defined_pipelines/uav_object_detection_cpu" \
                -H "Content-Type: application/json" \
                -d '{"destination":{"frame":{"type":"rtsp","path":"uav-e2e-dash","encoding":"h264"}},"parameters":{"video":"uav_sample_front.avi","overlay_label":"UAV_E2E_Dashboard"}}' \
                | tr -d '"' | tr -d ' \n\r')
            if [ -z "${DASH_ID}" ] || echo "${DASH_ID}" | grep -qi "error"; then
                dash_fail "Could not start the stream for the dashboard check: ${DASH_ID}"
            else
                # A real browser, as a user would: connect the UAV on the dashboard and check the camera's video plays.
                if "${E2E_PYTHON:-python3}" "${E2E_DIR}/dashboard_stream_check.py" --dashboard "http://${GS_HOST_IP}:${GS_PORT}" \
                        --uav-host "${HOST_IP}" --camera uav-e2e-dash --screenshot "${E2E_ARTIFACT_DIR:-/tmp}/e2e-dashboard.png"; then
                    log_pass "The stream uav-e2e-dash plays on the dashboard (picture received, clock running)."
                else
                    dash_fail "The stream uav-e2e-dash does not play on the dashboard (see the check output above)."
                fi
                curl -k -s --noproxy "*" -X DELETE "${BASE_URL}/pipelines/${DASH_ID}" >/dev/null 2>&1 || true
            fi
        fi
        DETECT=$(curl -s --noproxy "*" "http://${GS_HOST_IP}:${GS_PORT}/api/detect-pipelines?host=${HOST_IP}" | python3 -c "import sys,json; d=json.load(sys.stdin); print(len(d.get('cameras', [])) if d.get('reachable') else -1)" 2>/dev/null || echo -1)
        [ "${DETECT}" -ge 1 ] 2>/dev/null && log_pass "Ground station sees ${DETECT} running camera(s) on ${HOST_IP}." \
                                          || log_warn "Ground station sees no running camera on ${HOST_IP} (detect-pipelines gave ${DETECT})."
        if [ "$GS_VSS_UP" = "1" ]; then
            docker ps --format '{{.Names}}' | grep -qx "uav-gs-vss-pipeline-manager" \
                && log_pass "VSS pipeline-manager is running; Live Natural Language Search is enabled." \
                || log_warn "uav-gs-vss-pipeline-manager not running yet (first-run model download can take minutes)."
        fi
    fi
    cd "${UVA_DIR}"
fi

# ==============================================================================
echo "== STAGE 6: clean teardown"
# ==============================================================================
for id in $(curl -k -s --noproxy "*" "${BASE_URL}/pipelines/status" | python3 -c \
    "import json,sys; print(' '.join(p['id'] for p in json.load(sys.stdin) if p.get('state') in ('RUNNING','QUEUED','STARTING')))"); do
    curl -k -s --noproxy "*" -X DELETE "${BASE_URL}/pipelines/$id" >/dev/null 2>&1
done
docker exec "${DLSPS_CONTAINER}" pkill -f "pipeline_manager.py" >/dev/null 2>&1 || true
MANAGER_STARTED=0
sleep 3
ACTIVE_COUNT=$(curl -k -s --noproxy "*" "${BASE_URL}/pipelines/status" | \
    python3 -c "import sys,json; d=json.load(sys.stdin); print(len([p for p in d if p.get('state') in ('RUNNING','QUEUED','STARTING')]))")
[ "$ACTIVE_COUNT" -eq 0 ] && log_pass "All pipelines stopped cleanly; active/queued/starting count is 0." \
                          || log_warn "${ACTIVE_COUNT} instance(s) still draining."

if [ "${E2E_KEEP_STACK:-0}" = "1" ]; then
    log_info "E2E_KEEP_STACK=1: leaving the stacks running."
    GS_UP=0; GS_VSS_UP=0; VA_UP=0
else
    if [ "$GS_VSS_UP" = "1" ]; then ( cd "${UGS_DIR}" && make down-vss ); GS_VSS_UP=0; GS_UP=0
    elif [ "$GS_UP" = "1" ]; then ( cd "${UGS_DIR}" && make down ); GS_UP=0; fi
    make pymav-down
    VA_UP=0
    log_pass "Stack torn down cleanly."
fi
echo -e "${GREEN}[OK] E2E validation finished.${NC}"
