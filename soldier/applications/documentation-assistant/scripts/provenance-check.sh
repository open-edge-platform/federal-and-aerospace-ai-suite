#!/usr/bin/env bash
# Model provenance gate. Fails when the model cache, the rendered chatqna
# config or the chatqna image contain a model that is not in config/models.yaml, or any
# artefact from a blocked model family. Runs in `make prereq` and `make check`.
. "$(dirname "$0")/lib.sh"
load_env

# Blocked publishers / families (provenance rules in docs/user-guide/models.md).
BLOCKED='BAAI|Qwen|deepseek|THUDM|zai-org|internlm|baichuan|01-ai|moonshotai|MiniMax|shibing624|jinaai/jina-embeddings-v2-base-zh|Alibaba|thenlper|sentence-transformers/paraphrase-multilingual'
mapfile -t ALLOWED < <(sed -nE 's/^  - id: *([^ ]+).*/\1/p' "$APP_DIR/config/models.yaml")
[[ ${#ALLOWED[@]} -gt 0 ]] || die "no models in config/models.yaml"
fail=0
bad() { printf '[FAIL] %s\n' "$*"; fail=1; }
is_allowed() { local id="$1" a; for a in "${ALLOWED[@]}"; do [[ "$a" == "$id" ]] && return 0; done; return 1; }

# 1. model cache: HF snapshots (models--org--name) and converted IR (<org>/<name>/)
cache="$DATA_DIR/chatqna/model_cache"
if [[ -d "$cache" ]]; then
  for d in "$cache"/models--*; do
    [[ -e "$d" ]] || continue
    id="$(basename "$d" | sed -E 's/^models--//; s/--/\//')"
    is_allowed "$id" || bad "model cache: snapshot $id is not in the allowlist"
  done
  for d in "$cache"/*/*/; do
    [[ -d "$d" ]] || continue
    id="$(realpath --relative-to="$cache" "$d")"
    [[ "$id" == models--* || "$id" == hf_home/* ]] && continue
    is_allowed "$id" || bad "model cache: converted model $id is not in the allowlist"
  done
  if find "$cache" -maxdepth 3 | grep -Eiq "$BLOCKED"; then
    bad "model cache: artefact from a blocked model family: $(find "$cache" -maxdepth 3 | grep -Ei "$BLOCKED" | head -3 | tr '\n' ' ')"
  fi
fi

# 2. rendered chatqna config: only allowlisted model IDs
cfg="$DATA_DIR/chatqna/config/config.yaml"
if [[ -f "$cfg" ]]; then
  while read -r id; do
    is_allowed "$id" || bad "chatqna config: $id is not in the allowlist"
  done < <(sed -nE 's/^ *(EMBEDDING|RERANKER|LLM)_MODEL_ID: *"?([^"]+)"?.*/\2/p' "$cfg")
fi

# 3. chatqna image: no pre-downloaded model artefacts (the stock image ships none)
if docker image inspect "$CHATQNA_IMAGE" >/dev/null 2>&1; then
  found="$(docker run --rm --network none --entrypoint sh "$CHATQNA_IMAGE" -c \
    'find / -xdev \( -path /proc -o -path /sys -o -path /opt/projsetup/.venv \) -prune -o \( -name "models--*" -o -name "openvino_model.xml" -o -name "*.safetensors" -o -name "*.gguf" \) -print 2>/dev/null' || true)"
  [[ -z "$found" ]] || bad "chatqna image contains model artefacts: $(echo "$found" | head -3 | tr '\n' ' ')"
fi

if [[ $fail -ne 0 ]]; then
  die "provenance check failed"
fi
log "provenance check passed (allowlist: ${ALLOWED[*]})"
