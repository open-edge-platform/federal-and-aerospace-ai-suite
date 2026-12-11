#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

scenescape_ros_distro() {
  case "${1:-}:${2:-}" in
  ubuntu:24.04) echo jazzy ;;
  ubuntu:26.04) echo lyrical ;;
  *) return 1 ;;
  esac
}
