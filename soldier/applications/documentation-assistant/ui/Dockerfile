# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Handheld User Documentation Assistant UI: static Lit build served by the front nginx (/api proxy).
# Build context: the app directory. Images are pinned in config/images.env.
ARG NODE_BUILD_IMAGE
ARG NGINX_IMAGE

FROM ${NODE_BUILD_IMAGE} AS build
WORKDIR /ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY ui/ ./
# The Architecture page bundles the docs diagram (imported as ../docs/... from /ui).
COPY docs/user-guide/_assets/architecture.svg /docs/user-guide/_assets/architecture.svg
RUN npm test --silent && npm run build

FROM ${NGINX_IMAGE}
# OS security fixes released after the pinned base digest. The upgrade and the nginx floor are
# deliberately unpinned: current patches take priority over bit-for-bit reproducible builds.
USER root
# The base pins nginx and its unused nginx.org modules to 1.30.6; take nginx from Alpine instead.
RUN apk del --no-cache nginx-module-geoip nginx-module-image-filter nginx-module-njs nginx-module-xslt \
 && apk add --no-cache "nginx>=1.30.7" \
 && apk upgrade --no-cache
COPY --from=build /ui/dist /usr/share/nginx/html
COPY config/nginx/nginx.conf /etc/nginx/nginx.conf
USER 101
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
  CMD wget -q --spider http://127.0.0.1:8080/ || exit 1
