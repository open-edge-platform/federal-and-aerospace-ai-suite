# Documentation Assistant UI: static Lit build served by the front nginx (/api proxy).
# Build context: the app directory. Images are pinned in config/images.env.
ARG NODE_BUILD_IMAGE
ARG NGINX_IMAGE

FROM ${NODE_BUILD_IMAGE} AS build
WORKDIR /ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY ui/ ./
RUN npm test --silent && npm run build

FROM ${NGINX_IMAGE}
# OS security fixes released after the pinned base digest.
USER root
RUN apk upgrade --no-cache
COPY --from=build /ui/dist /usr/share/nginx/html
COPY config/nginx/nginx.conf /etc/nginx/nginx.conf
USER 101
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
  CMD wget -q --spider http://127.0.0.1:8080/ || exit 1
