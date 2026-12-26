FROM node:22.22-alpine AS build
WORKDIR /workspace/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY config/product-identity.json /workspace/config/product-identity.json
COPY apps/web/ ./
ARG VITE_BASE_PATH=/
ARG VITE_API_BASE_URL=
ENV VITE_BASE_PATH=$VITE_BASE_PATH
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN npm run build

FROM nginx:1.29-alpine
RUN sed -i 's|^user\s\+nginx;|# user nginx;|' /etc/nginx/nginx.conf \
 && sed -i 's|^pid\s\+/var/run/nginx.pid;|pid /tmp/nginx.pid;|' /etc/nginx/nginx.conf \
 && sed -i 's|^pid\s\+/run/nginx.pid;|pid /tmp/nginx.pid;|' /etc/nginx/nginx.conf \
 && mkdir -p /var/cache/nginx /var/log/nginx /tmp/nginx \
 && chown -R nginx:nginx /var/cache/nginx /var/log/nginx /tmp/nginx /etc/nginx/conf.d /usr/share/nginx/html
COPY --chown=nginx:nginx apps/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build --chown=nginx:nginx /workspace/apps/web/dist /usr/share/nginx/html
USER nginx
EXPOSE 8080
HEALTHCHECK --interval=5s --timeout=3s --retries=20 CMD wget -q -O - http://127.0.0.1:8080/ >/dev/null || exit 1
