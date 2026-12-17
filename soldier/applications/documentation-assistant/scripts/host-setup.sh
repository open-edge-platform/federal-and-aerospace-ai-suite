#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# First step of `make prereq`: system packages, Docker Engine + compose plugin,
# docker and GPU/NPU device groups.
# Idempotent; sudo is used only for steps that are still missing. `make clean` keeps all of it.
. "$(dirname "$0")/lib.sh"

APT_PACKAGES=(ca-certificates curl git gnupg make python3)
DOCKER_CE_PACKAGES=(docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin)
PROXY_VARS=http_proxy,https_proxy,no_proxy,HTTP_PROXY,HTTPS_PROXY,NO_PROXY

as_root() {
  if [[ $EUID -eq 0 ]]; then "$@"; else sudo --preserve-env="$PROXY_VARS" "$@"; fi
}

os_field() { sed -n "s/^$1=//p" /etc/os-release 2>/dev/null | tr -d '"'; }

require_ubuntu() {  # require_ubuntu WHAT
  local id version
  id="$(os_field ID)"; version="$(os_field VERSION_ID)"
  [[ "$id" == ubuntu ]] && dpkg --compare-versions "${version:-0}" ge 24.04 && return 0
  die "$1 is missing and automatic setup supports Ubuntu 24.04+ only (found ${id:-unknown} ${version}). Install it manually (docs/user-guide/install-doc-assistant.md) and re-run make prereq."
}

pkg_installed() { dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q "install ok installed"; }

apt_updated=0
apt_install() {
  if [[ $apt_updated == 0 ]]; then as_root apt-get update -q; apt_updated=1; fi
  as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -q "$@"
}

# --- 1. system packages ----------------------------------------------------------------------
missing=()
if command -v dpkg-query >/dev/null; then
  for p in "${APT_PACKAGES[@]}"; do pkg_installed "$p" || missing+=("$p"); done
else
  for c in curl git make python3; do command -v "$c" >/dev/null || missing+=("$c"); done
fi
if (( ${#missing[@]} )); then
  require_ubuntu "${missing[*]}"
  log "installing system packages: ${missing[*]}"
  apt_install "${missing[@]}"
else
  log "system packages present"
fi

# --- 2. Docker Engine + compose plugin -------------------------------------------------------
docker_installed_now=0
if ! command -v docker >/dev/null; then
  require_ubuntu "Docker Engine"
  log "installing Docker Engine from download.docker.com"
  as_root install -m 0755 -d /etc/apt/keyrings
  as_root curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  as_root chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(os_field VERSION_CODENAME) stable" \
    | as_root tee /etc/apt/sources.list.d/docker.list >/dev/null
  apt_updated=0
  apt_install "${DOCKER_CE_PACKAGES[@]}"
  docker_installed_now=1
elif ! docker compose version >/dev/null 2>&1; then
  require_ubuntu "The docker compose plugin"
  # Ubuntu's docker.io conflicts with Docker's docker-compose-plugin package.
  if pkg_installed docker.io; then compose_pkg=docker-compose-v2; else compose_pkg=docker-compose-plugin; fi
  log "installing $compose_pkg"
  apt_install "$compose_pkg"
else
  log "Docker Engine and compose plugin present"
fi

if [[ $docker_installed_now == 1 && -n "${https_proxy:-${HTTPS_PROXY:-}}" ]] \
   && [[ ! -e /etc/systemd/system/docker.service.d/http-proxy.conf ]]; then
  log "configuring the Docker daemon proxy"
  as_root install -m 0755 -d /etc/systemd/system/docker.service.d
  printf '[Service]\nEnvironment="HTTP_PROXY=%s"\nEnvironment="HTTPS_PROXY=%s"\nEnvironment="NO_PROXY=%s"\n' \
    "${http_proxy:-${HTTP_PROXY:-}}" "${https_proxy:-${HTTPS_PROXY:-}}" "${no_proxy:-${NO_PROXY:-localhost,127.0.0.1}}" \
    | as_root tee /etc/systemd/system/docker.service.d/http-proxy.conf >/dev/null
  as_root systemctl daemon-reload
  as_root systemctl restart docker
fi
if command -v systemctl >/dev/null && ! systemctl is-active --quiet docker; then
  log "enabling and starting the Docker service"
  as_root systemctl enable --now docker
fi

# --- 3. docker and GPU/NPU device groups -----------------------------------------------------
relogin=0
if [[ $EUID -ne 0 ]]; then
  user="$(id -un)"
  groups_wanted=(docker)
  for node in /dev/dri/renderD* /dev/accel/accel*; do
    [[ -e "$node" ]] && groups_wanted+=("$(stat -c %G "$node")")
  done
  for g in $(printf '%s\n' "${groups_wanted[@]}" | sort -u); do
    [[ "$g" == root ]] && continue
    getent group "$g" >/dev/null || continue
    if ! id -nG "$user" | tr ' ' '\n' | grep -qx "$g"; then
      log "adding $user to the $g group"
      as_root usermod -aG "$g" "$user"
    fi
  done
  # Containers get the device groups through group_add; only the docker group gates this session.
  if ! docker info >/dev/null 2>&1 && ! id -nG | tr ' ' '\n' | grep -qx docker; then
    relogin=1
  fi
fi
if [[ $relogin == 1 ]]; then
  die "the docker group is not active in this session yet. Log out and back in (or run 'newgrp docker'), then re-run make prereq."
fi
docker info >/dev/null 2>&1 || die "cannot reach the Docker daemon (check 'systemctl status docker')"
