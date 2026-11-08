# 生产部署与验收

> 更新日期：2026-11-08  
> 状态：生产 compose、反向代理示例、只读 smoke 和回滚 runbook 已准备；`video.luteos.com` 的真实部署尚未执行，因为当前没有服务器、DNS/TLS 和部署凭据。

## 1. 入口与控制台

正式形态是同一域名双工作区：

- `https://video.luteos.com/` 保留现有 Short Video Factory。
- `https://video.luteos.com/console/` 提供 SV-Agent。
- 旧站与新工作台独立发布、独立回滚。

新工作台构建时使用 `VITE_BASE_PATH=/console/`、`VITE_API_BASE_URL=/console/api`。共享 `ai_video_nginx` 将 `/console/api/` 转发到 `sv-agent-web:80/api/`，将 `/console/` 转发到 `sv-agent-web:80/`。

## 2. 访问边界

**当前决策是公开访问。** 这有明确风险：SV-Agent 没有登录，任何人都可以创建项目、上传素材、触发 Gate 和付费 provider 调用；每项目预算上限不能阻止无限创建项目。

公开部署必须至少保留：

- `REM_SETTINGS_WRITE_TOKEN` 保护 provider 设置写入；
- nginx 对 `/console/api/` 的 `limit_req` 限流；
- 服务器安全组只放行 22/80/443，不直接暴露 8080；
- 监控创建/运行频率和付费用量。

如果之后要收紧，优先加 Nginx Basic Auth 或 IP allowlist，不需要改应用代码。

## 3. 前置条件

- 一台安装 Docker Engine 和 Compose v2 的服务器。
- `video.luteos.com` 的 DNS 指向服务器。
- TLS 证书和主机反向代理，例如 Caddy、Nginx 或现有网关。
- 腾讯云 PostgreSQL 上已创建独立 `sv_agent` 数据库和应用账号；当前 `zhoujian` 账号没有 `CREATEDB`，需要 DBA 创建。
- 服务器 `.env`，至少包含：
  - `REM_DATABASE_URL`，指向 `sv_agent` 数据库
  - `REM_CREDENTIAL_ENCRYPTION_KEY`
  - provider key 和腾讯云 `REM_TENCENT_*` 凭据
  - `REM_SETTINGS_WRITE_TOKEN`，公开访问时必须设置
  - `VITE_BASE_PATH=/console/`
  - `VITE_API_BASE_URL=/console/api`
- 数据库和输出卷的备份位置。
- 一次受控付费运行窗口。

`.env` 不进入 Git。生成加密密钥：

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## 4. 部署

```bash
cp .env.example .env
# 填写服务器 .env，不要提交
docker compose -p sv-agent-prod --env-file .env \
  -f infra/docker-compose.prod.yml \
  -f infra/docker-compose.prod.edge.yml up -d --build
docker compose -p sv-agent-prod --env-file .env \
  -f infra/docker-compose.prod.yml \
  -f infra/docker-compose.prod.edge.yml ps
```

生产 compose 只把 web 绑定到 `127.0.0.1:${REM_WEB_BIND_PORT:-8080}`；PostgreSQL、Redis 和 API 不发布主机端口。`migrate` 服务在启动时执行 Alembic 到 `head`。使用外部数据库时不启用 `local-db` profile；本地演练可加 `--profile local-db` 和 `REM_POSTGRES_PASSWORD`。

主机 `ai_video_nginx` 需要加入 `/console/` 路由。`sv-agent-web` 通过 `lighthouse_ai_video_net` 边缘网络暴露给 nginx：

```nginx
location = /console {
    return 301 /console/;
}
location /console/api/ {
    limit_req zone=api_limit burst=20 nodelay;
    client_max_body_size 250m;
    proxy_pass http://sv-agent-web/api/;
    include /etc/nginx/proxy_params.conf;
    proxy_read_timeout 600s;
    proxy_send_timeout 600s;
}
location /console/ {
    client_max_body_size 250m;
    proxy_pass http://sv-agent-web/;
    include /etc/nginx/proxy_params.conf;
    proxy_read_timeout 60s;
}
```

把上述片段加入 `ai_video_locations.conf`，先 `nginx -t`，再 `nginx -s reload`。旧站 `location /` 保持不变。

## 5. 只读 smoke

```bash
rtk uv run --project apps/api python tools/production_smoke.py \
  --base-url https://video.luteos.com/console
```

检查：

- `/health/ready`
- `/api/v1/video-scenes` 的六个场景
- provider 设置只返回脱敏 key
- `/billing` 返回产品汇总或 `403 BILLING_PERMISSION_REQUIRED`
- 视频项目列表可读

带已有项目时追加：

```bash
rtk uv run --project apps/api python tools/production_smoke.py \
  --base-url https://video.luteos.com/console \
  --project-id <project-id>
```

这会额外检查项目、预算、评审投影和回执脱敏。

## 6. 付费验收

只读 smoke 通过后，人工创建一次 S2 或 S5：

- 使用 approved 商品图作为参考图；
- 记录项目 id；
- 完成四道 Gate；
- 检查成片、字幕、质量事实和评审包；
- 确认 `/budget` 显示默认上限并计入用量；
- 确认回执不含 provider task id。

这是一次真实付费运行，必须单独批准。预算护栏默认每项目 4 张图、30 秒视频、2000 TTS 字符、6 次付费提交。

## 7. 备份与回滚

部署前备份远程数据库：

```bash
docker run --rm --env-file .env postgres:17 sh -c \
  'pg_dump "$(printf "%s" "$REM_DATABASE_URL" | sed "s#postgresql+asyncpg://#postgresql://#")"' \
  > backup.sql
```

本地 `local-db` 演练可改用：

```bash
docker compose -p sv-agent-prod --env-file .env \
  -f infra/docker-compose.prod.yml --profile local-db \
  exec -T postgres pg_dump -U reverse_engineer_mode reverse_engineer_mode > backup.sql
```

备份输出卷：

```bash
docker run --rm -v sv-agent-prod_outputs-data:/data -v "$PWD":/backup \
  alpine tar czf /backup/outputs-backup.tar.gz -C /data .
```

保留上一版镜像 tag 和本次 `.env`。回滚时恢复数据库和输出卷，再启动上一版镜像。

不要删除 `outputs-data` 或远程 `sv_agent` 数据库作为“清理”。

## 8. 当前阻塞

- 腾讯云 PG 的 `zhoujian` 账号没有 `CREATEDB`，`sv_agent` 数据库尚未创建。
- `/opt/sv-agent` 尚未部署，`ai_video_nginx` 尚未加入 `/console/` 路由。
- 生产 `.env` 和真实 provider 凭据尚未注入。
- 尚未执行真实付费 S2/S5 生产验收。
- 公开访问已获接受，但匿名创建、上传和付费滥用风险持续存在；nginx 限流和监控必须保留。

在这些条件满足前，本地 Docker 和生产形态验证不能报告为 `video.luteos.com/console` 生产验收。

## 9. 2026-11-08 生产验收记录

- `https://video.luteos.com/` 旧站返回 200，`/console/` 返回 200，旧站未被替换。
- `sv-agent-prod` 的 API、worker、reconciler、Redis、web 五个服务运行；数据库使用腾讯云 PG 的独立 `sv_agent` 库，迁移到 `0019_video_project_assets`。
- 4 个 provider 凭据从本地加密库复制，沿用同一加密密钥，接口只返回掩码。
- 只读 production smoke 5/5：健康、六个场景、provider 脱敏、账单 403 CAM 指引、项目列表。
- 真实 S2 付费验收一次：6.033 秒、720×1280、h264+aac、3 条字幕、`audio_truncated=false`、质量事实可用；9 条回执不含 provider task id。
- 预算读数：1 张图、6.04 秒视频、65 个 TTS 字符、3 次付费提交，未耗尽。
- 人工评审仍为 `pending`，技术 pass 不等于人工验收。
- 公开访问按决策执行；`/console/api/` 限流和 `REM_SETTINGS_WRITE_TOKEN` 已保留。匿名创建、上传和付费滥用风险仍存在。
