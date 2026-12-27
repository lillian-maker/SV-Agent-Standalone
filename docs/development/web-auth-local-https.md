# 网页端登录与会话：本地 HTTPS 开发说明

本项目的网页会话 Cookie（`__Host-sv_session`）与预登录事务 Cookie（`__Host-sv_oidc_tx`）严格采用 `__Host-` 前缀安全属性：

- `HttpOnly`（禁止前端脚本读取）
- `Secure`（仅限 HTTPS 下发与回传）
- `SameSite=Lax`
- `Path=/`（且不得设置 `Domain`）

**不得为了适配本地 HTTP 开发而降低 Cookie 属性或关闭 `Secure`。** 非 HTTPS 请求访问 `GET /api/v1/auth/login`、`GET /api/v1/auth/callback` 或 `POST /api/v1/auth/exchange` 会直接返回 `400 HTTPS_REQUIRED`。

## 本地开发推荐做法

1. 使用本机受信任证书工具（例如 `mkcert`）为 `localhost` / `127.0.0.1` 生成开发证书，**证书和私钥不要提交进仓库**。
2. 通过本地 TLS 代理（如 Caddy、Nginx）在 `https://localhost:8443` 终结 TLS，并将请求转发到后端 API，同时设置：
   - `X-Forwarded-Proto: https`
   - `Host: localhost:8443`
   - 将 `/api/v1/*` 上的 `Authorization` 头剥离（模拟生产边缘行为）
3. 后端开发配置示例（仅本地 `.env`，严禁用于生产）：
   - `REM_ENVIRONMENT=development`
   - `REM_SAGE_WEB_AUTH_ENABLED=true`
   - `REM_WEB_ALLOWED_ORIGINS=https://localhost:8443`
   - `REM_SAGE_WEB_OIDC_REDIRECT_URI=https://localhost:8443/api/v1/auth/callback`
   - 若连本机假 OIDC 服务，可设置 `REM_SAGE_WEB_OIDC_ALLOW_PRIVATE_URLS=true`（生产环境配置层强制忽略且不允许出现在 `infra/docker-compose.prod.yml`）
4. 也可直接以 TLS 启动 `uvicorn`：
   ```bash
   uv run --project apps/api uvicorn app.main:app --app-dir apps/api \
     --host 127.0.0.1 --port 8443 --ssl-keyfile <LOCAL_TLS_KEY_FILE> --ssl-certfile <LOCAL_TLS_CERT_FILE>
   ```

## 自动化测试做法

- 使用 `httpx.AsyncClient(transport=ASGITransport(app=app), base_url="https://video.sagegogo.com")`，并搭配进程内假 OIDC 发行方（`tests/helpers/local_oidc.py` 的 `LocalTestWebOidcProvider`），无需外网与真实证书。
