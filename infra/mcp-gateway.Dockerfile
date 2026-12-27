FROM nginx:1.29-alpine@sha256:5616878291a2eed594aee8db4dade5878cf7edcb475e59193904b198d9b830de
ENV REM_MCP_ALLOWED_ORIGINS=""
RUN sed -i 's|^user\s\+nginx;|# user nginx;|' /etc/nginx/nginx.conf \
 && sed -i 's|^pid\s\+/var/run/nginx.pid;|pid /tmp/nginx.pid;|' /etc/nginx/nginx.conf \
 && sed -i 's|^pid\s\+/run/nginx.pid;|pid /tmp/nginx.pid;|' /etc/nginx/nginx.conf \
 && mkdir -p /var/cache/nginx /var/log/nginx /tmp/nginx /etc/nginx/conf.d \
 && chown -R nginx:nginx /var/cache/nginx /var/log/nginx /tmp/nginx /etc/nginx/conf.d
COPY --chown=nginx:nginx infra/25-mcp-origins.sh /docker-entrypoint.d/25-mcp-origins.sh
COPY --chown=nginx:nginx infra/nginx-mcp.conf /etc/nginx/conf.d/default.conf
RUN chmod +x /docker-entrypoint.d/25-mcp-origins.sh \
 && /docker-entrypoint.d/25-mcp-origins.sh \
 && chown nginx:nginx /etc/nginx/conf.d/mcp-origin-map.inc /etc/nginx/conf.d/default.conf
USER nginx
EXPOSE 8081
HEALTHCHECK --interval=10s --timeout=3s --retries=10 CMD wget -q -O /dev/null http://127.0.0.1:8081/health/live || exit 1
