# 生产部署与验收

> 更新日期：2026-11-08  
> 状态：生产 compose、反向代理示例、只读 smoke 和回滚 runbook 已准备；`video.luteos.com` 的真实部署尚未执行，因为当前没有服务器、DNS/TLS 和部署凭据。

## 1. 访问边界

应用没有登录、账号、租户或 RBAC。所有 API 路由默认无认证，只有可选的 `REM_SETTINGS_WRITE_TOKEN` 保护 provider 设置写入。

因此生产入口必须放在以下至少一种边界之后：

- VPN 或办公网；
- 反向代理 IP allowlist；
- 反向代理 basic auth 或现有 SSO。

不要直接把 `127.0.0.1:8080` 暴露到公网。示例见 `infra/reverse-proxy.example.conf`。

## 2. 前置条件

- 一台安装 Docker Engine 和 Compose v2 的服务器。
- `video.luteos.com` 的 DNS 指向服务器。
- TLS 证书和主机反向代理，例如 Caddy、Nginx 或现有网关。
- 服务器 `.env`，至少包含：
  - `REM_POSTGRES_PASSWORD`
  - `REM_CREDENTIAL_ENCRYPTION_KEY`
  - provider key 和腾讯云 `REM_TENCENT_*` 凭据
  - 可选的 `REM_SETTINGS_WRITE_TOKEN`
- 数据库和输出卷的备份位置。
- 一次受控付费运行窗口。

`.env` 不进入 Git。生成加密密钥：

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## 3. 部署

```bash
cp .env.example .env
# 填写服务器 .env，不要提交
docker compose -p sv-agent-prod --env-file .env \
  -f infra/docker-compose.prod.yml up -d --build
docker compose -p sv-agent-prod --env-file .env \
  -f infra/docker-compose.prod.yml ps
```

生产 compose 只把 web 绑定到 `127.0.0.1:${REM_WEB_BIND_PORT:-8080}`；PostgreSQL、Redis 和 API 不发布主机端口。`migrate` 服务在启动时执行 Alembic 到 `head`。

主机反向代理把 `https://video.luteos.com` 转发到 `http://127.0.0.1:8080`，并负责 TLS、请求体大小和访问边界。

## 4. 只读 smoke

```bash
rtk uv run --project apps/api python tools/production_smoke.py \
  --base-url https://video.luteos.com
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
  --base-url https://video.luteos.com \
  --project-id <project-id>
```

这会额外检查项目、预算、评审投影和回执脱敏。

## 5. 付费验收

只读 smoke 通过后，人工创建一次 S2 或 S5：

- 使用 approved 商品图作为参考图；
- 记录项目 id；
- 完成四道 Gate；
- 检查成片、字幕、质量事实和评审包；
- 确认 `/budget` 显示默认上限并计入用量；
- 确认回执不含 provider task id。

这是一次真实付费运行，必须单独批准。预算护栏默认每项目 4 张图、30 秒视频、2000 TTS 字符、6 次付费提交。

## 6. 备份与回滚

部署前：

```bash
docker compose -p sv-agent-prod --env-file .env \
  -f infra/docker-compose.prod.yml exec -T postgres \
  pg_dump -U reverse_engineer_mode reverse_engineer_mode > backup.sql
docker run --rm -v sv-agent-prod_outputs-data:/data -v "$PWD":/backup \
  alpine tar czf /backup/outputs-backup.tar.gz -C /data .
```

保留上一版镜像 tag 和本次 `.env`。回滚时恢复数据库和输出卷，再启动上一版镜像。

不要删除 `outputs-data` 或 `postgres-data` 卷作为“清理”。

## 7. 当前阻塞

- 没有 `video.luteos.com` 的服务器访问、DNS/TLS 和部署凭据。
- 访问边界尚未确定。
- 生产 `.env` 和真实 provider 凭据尚未注入。
- 尚未执行真实付费 S2/S5 生产验收。

在这些条件满足前，本地 Docker 和生产形态验证不能报告为 `video.luteos.com` 生产验收。
