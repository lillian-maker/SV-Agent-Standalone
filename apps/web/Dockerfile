FROM node:22.22-alpine@sha256:e58326d0d441090181ac150dc2078d3e2cf6a0d42e809aebba3ef5880935ffdd AS build
WORKDIR /workspace/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY config/product-identity.json /workspace/config/product-identity.json
COPY apps/web/ ./
ARG VITE_BASE_PATH=/ops/
ARG VITE_API_BASE_URL=
ARG VITE_SHOW_LEGACY_FACTORY_LINK=false
ENV VITE_BASE_PATH=$VITE_BASE_PATH
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
ENV VITE_SHOW_LEGACY_FACTORY_LINK=$VITE_SHOW_LEGACY_FACTORY_LINK
RUN npm run build

FROM node:22.22-alpine@sha256:e58326d0d441090181ac150dc2078d3e2cf6a0d42e809aebba3ef5880935ffdd AS studio-build
WORKDIR /workspace/apps/studio
COPY apps/studio/package.json apps/studio/package-lock.json ./
RUN npm ci
COPY config/product-identity.json /workspace/config/product-identity.json
COPY apps/studio/ ./
ARG VITE_STUDIO_BASE_PATH=/
ARG VITE_API_BASE_URL=
ENV VITE_BASE_PATH=$VITE_STUDIO_BASE_PATH
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
ENV VITE_USE_MOCKS=false
RUN npm run build

FROM nginx:1.29-alpine@sha256:5616878291a2eed594aee8db4dade5878cf7edcb475e59193904b198d9b830de
ENV REM_WEB_FRAME_ANCESTORS="'none'"
ENV REM_WEB_TRUSTED_PROXY_CIDRS=""
ENV REM_WEB_TRUSTED_PROTO_CIDRS="127.0.0.1/32,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
ENV REM_WEB_OPS_ALLOWED_CIDRS="127.0.0.1/32,::1/128"
ENV NGINX_ENVSUBST_FILTER="^REM_WEB_FRAME_ANCESTORS$"
RUN sed -i 's|^user\s\+nginx;|# user nginx;|' /etc/nginx/nginx.conf \
 && sed -i 's|^pid\s\+/var/run/nginx.pid;|pid /tmp/nginx.pid;|' /etc/nginx/nginx.conf \
 && sed -i 's|^pid\s\+/run/nginx.pid;|pid /tmp/nginx.pid;|' /etc/nginx/nginx.conf \
 && mkdir -p /var/cache/nginx /var/log/nginx /tmp/nginx /etc/nginx/templates /usr/share/nginx/html/ops \
 && chown -R nginx:nginx /var/cache/nginx /var/log/nginx /tmp/nginx /etc/nginx/conf.d /etc/nginx/templates /usr/share/nginx/html
COPY --chown=nginx:nginx apps/web/nginx.conf /etc/nginx/templates/default.conf.template
COPY --chown=nginx:nginx apps/web/25-ops-acl.sh /docker-entrypoint.d/25-ops-acl.sh
COPY --chown=nginx:nginx apps/web/30-embed-config.sh /docker-entrypoint.d/30-embed-config.sh
COPY --from=studio-build --chown=nginx:nginx /workspace/apps/studio/dist /usr/share/nginx/html
COPY --from=build --chown=nginx:nginx /workspace/apps/web/dist /usr/share/nginx/html/ops
RUN chmod +x /docker-entrypoint.d/25-ops-acl.sh /docker-entrypoint.d/30-embed-config.sh \
 && /docker-entrypoint.d/25-ops-acl.sh \
 && envsubst '${REM_WEB_FRAME_ANCESTORS}' < /etc/nginx/templates/default.conf.template > /etc/nginx/conf.d/default.conf \
 && chown nginx:nginx /etc/nginx/conf.d/default.conf /etc/nginx/conf.d/ops-realip.inc /etc/nginx/conf.d/proto-trust.inc /etc/nginx/conf.d/ops-allow.inc
USER nginx
EXPOSE 8080
HEALTHCHECK --interval=5s --timeout=3s --retries=20 CMD wget -q -O - http://127.0.0.1:8080/ >/dev/null || exit 1
