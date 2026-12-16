#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# `make demo-prereq`: downloads the public-domain FAA handbooks listed in
# config/demo/manifest.yaml into data/demo/, verifies each sha256 and writes the
# data/demo/.ready marker that enables the Demo page. Needs the network, unless
# DEMO_SOURCE_DIR points at a directory that already holds the files (by URL basename
# or by manifest file name).
. "$(dirname "$0")/lib.sh"

manifest="$APP_DIR/config/demo/manifest.yaml"
dest="$DATA_DIR/demo"
mkdir -p "$dest"
rm -f "$dest/.ready"

# id|file|url|sha256 per document (manifest format is fixed: one key per line).
mapfile -t docs < <(awk '
  /^documents:/ {in_docs=1; next}
  in_docs && /^  - id:/ {if (id) print id "|" file "|" url "|" sha; id=$3; file=url=sha=""}
  in_docs && /^    file:/ {file=$2}
  in_docs && /^    url:/ {url=$2}
  in_docs && /^    sha256:/ {sha=$2}
  END {if (id) print id "|" file "|" url "|" sha}
' "$manifest")
[[ ${#docs[@]} -gt 0 ]] || die "no documents in $manifest"

ids=()
for entry in "${docs[@]}"; do
  IFS='|' read -r id file url sha <<<"$entry"
  target="$dest/$file"
  if [[ -f "$target" ]] && echo "$sha  $target" | sha256sum -c --status; then
    log "present: $file"
  else
    src=""
    if [[ -n "${DEMO_SOURCE_DIR:-}" ]]; then
      for cand in "$DEMO_SOURCE_DIR/$file" "$DEMO_SOURCE_DIR/$(basename "$url")"; do
        [[ -f "$cand" ]] && src="$cand" && break
      done
    fi
    if [[ -n "$src" ]]; then
      log "copying $file from $src"
      cp "$src" "$target.part"
    else
      log "downloading $file"
      # faa.gov rejects requests without a browser-like user agent.
      curl -fL --retry 3 --connect-timeout 20 -A "Mozilla/5.0 (X11; Linux x86_64)" -o "$target.part" "$url" \
        || die "download failed: $url"
    fi
    if ! echo "$sha  $target.part" | sha256sum -c --status; then
      rm -f "$target.part"
      die "$file: sha256 mismatch. The FAA may have republished it; review and update $manifest"
    fi
    mv "$target.part" "$target"
  fi
  ids+=("\"$id\"")
done

printf '{"documents": [%s], "prepared_at": "%s"}\n' "$(IFS=,; echo "${ids[*]}")" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$dest/.ready"
log "demo corpus ready (${#ids[@]} documents). Open the Demo page to load it."
