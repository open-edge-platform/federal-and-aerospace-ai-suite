# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

FROM ubuntu:24.04

ARG DEBIAN_FRONTEND=noninteractive
ARG http_proxy
ARG https_proxy
ARG no_proxy
ENV http_proxy=${http_proxy} https_proxy=${https_proxy} no_proxy=${no_proxy}

RUN apt-get update && apt-get install -y --no-install-recommends \
    git ca-certificates build-essential pkg-config \
    libssl-dev meson ninja-build python3-pip \
    && rm -rf /var/lib/apt/lists/*

# v4 + 19 commits; a moving HEAD could change the router between two builds.
ARG MAVLINK_ROUTER_COMMIT=5e38c7a32391a1ba75cde05c61825257ad617411
RUN git init -q /src && cd /src \
    && git fetch -q --depth 1 https://github.com/mavlink-router/mavlink-router.git ${MAVLINK_ROUTER_COMMIT} \
    && git checkout -q FETCH_HEAD \
    && git submodule update --init --recursive \
    && meson setup build . -Dsystemdsystemunitdir=/usr/lib/systemd/system \
    && ninja -C build \
    && ninja -C build install \
    && rm -rf /src

ENV http_proxy= https_proxy= no_proxy=

RUN useradd --system --no-create-home --uid 10001 --shell /usr/sbin/nologin mavrouter

COPY main.conf /etc/mavlink-router/main.conf

USER mavrouter

CMD ["mavlink-routerd", "-c", "/etc/mavlink-router/main.conf"]
