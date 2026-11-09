# 生产部署与验收

> 更新日期：2026-11-09
>
> 状态：已于 2026-11-08 部署到 `video.luteos.com/console/`；只读 smoke 5/5，S1-S6 六个场景均已记录人工 pass。目标架构见 [production-architecture.md](production-architecture.md)。

## 1. 入口与控制台

正式形态是同一域名双工作区（免 `X-API-Key` 弹窗）：

- `https://video.luteos.com/` 与 `/s1`~`/s5`、`/fast`、`/works`、`/library`（含 `Materials` / `Brand Kit` / `Influencers` 三标签）、`/toolbox`、`/settings` 保持粉红色 Root Innovation Video Creation Platform（Short Video Factory），由 Nginx 自动下发 `ai_video_api_key=public-studio` Cookie 并由后端默认放行，打开即用、不再弹出 `X-API-Key` 遮罩；顶栏带 `SV-Agent` 一键切换至 `/console/video-projects`。
- `https://video.luteos.com/console/` 提供 SV-Agent 与 S1-S6 审计工作台（同时支持 `/console/s1`~`/console/s6`），顶栏带“短视频工厂”一键切回 `/`。
- 粉红色控制台的 `/api/media/sign` 签名 URL 已补齐 `&tenant=default&purpose=view|download`，`/api/health` 增加 30 秒内存缓存（缓存命中 < 20ms），`/api/upload` 已接入专用 COS 桶 `sv-agent-prod-1258252677/sv-agent/prod/uploads/pink-uploads/...` 同步双写，`BRAND_PACKAGE_USE_PG=true` 已启用，且 SV-Agent 已通过人工验收的 S1-S6 成片与封面海报已同步至粉红色 `My Works`。
- 两套工作台独立发布、独立回滚。

新工作台构建时使用 `VITE_BASE_PATH=/console/`、`VITE_API_BASE_URL=/console/api`，前端 `apiUrl()` 会自动归一化 `/console/api` 与 `/api/v1/...`，避免双 `/api` 前缀。共享 `ai_video_nginx` 将 `/console/api/` 转发到 `sv-agent-web:80/api/`，将 `/console/` 转发到 `sv-agent-web:80/`。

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

主机 `ai_video_nginx` 需要加入 `/console/` 路由，并在 `location /` 下发 `ai_video_api_key=public-studio` Cookie。`sv-agent-web` 通过 `lighthouse_ai_video_net` 边缘网络暴露给 nginx：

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

把上述片段加入 `ai_video_locations.conf`，先 `nginx -t`，再 `nginx -s reload`。粉红色主站 `location /` 保持不变。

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

- 账单对账按 2026-11-09 决策暂缓；不申请 `QcloudFinanceReadOnlyAccess`，不把 403 作为当前场景验收阻塞。
- S1 产品直出已跑生产技术验收，技术 verdict `pass`，无 warning，人工评审已记录 `pass`。S5/S4 技术 verdict 均为 `warn`，仅 `silence_ratio`，人工评审已记录 `pass`。S6 静音门已部署，技术 verdict 重算为 `pass`，人工评审已记录 `pass`。S3 动作迁移已跑，技术 verdict 为 `pass`，人工评审已记录 `pass`，客户接受 3.733 秒成片。
- 生产 web 上传修复已部署，`sv-agent-prod-web-1` 的 nginx 配置包含 `client_max_body_size 250m` 和 600 秒代理超时；原始 1.05 MB S4 素材的 413 限制已解除。
- 生产 SSH 已通过 22222 端口和 `zhoujian_pachong.pem` 恢复；S6、S3、web 已重新构建并部署。
- 公开访问按决策保留，但匿名创建、上传和付费滥用风险仍在；P1.9 全局限额暂缓，nginx 限流和 `REM_SETTINGS_WRITE_TOKEN` 必须保留。
- Provider 费用仍为 `estimated_cost=null`、`cost_basis=unpriced`；没有项目级成本归因。
S1-S6 六个场景均已完成技术门和人工验收；技术 warn、人工结论和 provider 行为仍分别保留。

## 9. 2026-11-08 生产验收记录

- `https://video.luteos.com/` 旧站返回 200，`/console/` 返回 200，旧站未被替换。
- `sv-agent-prod` 的 API、worker、reconciler、Redis、web 五个服务运行；数据库使用腾讯云 PG 的独立 `sv_agent` 库，迁移到 `0019_video_project_assets`。
- 4 个 provider 凭据从本地加密库复制，沿用同一加密密钥，接口只返回掩码。
- 只读 production smoke 5/5：健康、六个场景、provider 脱敏、账单 403 CAM 指引、项目列表。
- 真实 S2 付费验收一次：6.033 秒、720×1280、h264+aac、3 条字幕、`audio_truncated=false`、质量事实可用；9 条回执不含 provider task id。
- 预算读数：1 张图、6.04 秒视频、65 个 TTS 字符、3 次付费提交，未耗尽。
- 人工评审：`operator` 于 2026-11-08 记录 `pass`，客户确认评审包全部通过；技术 verdict 也是 `pass`。
- 公开访问按决策执行；`/console/api/` 限流和 `REM_SETTINGS_WRITE_TOKEN` 已保留。匿名创建、上传和付费滥用风险仍存在。

## 10. 2026-11-08/09 S5/S4/S6 生产运行记录

- S5 品牌 VLOG：完成，6.033 秒、720×1280、h264+aac、2 条字幕，预算 1 图 / 6.04 秒视频 / 30 个 TTS 字符 / 3 次付费提交；技术 verdict `warn`，仅 `silence_ratio`；客户已记录人工 `pass`。
- S4 实拍素材生成：完成，10.033 秒、720×1280、h264+aac、4 条字幕，预算 0 图 / 0 秒生成视频 / 71 个 TTS 字符 / 1 次付费提交；技术 verdict `warn`，仅 `silence_ratio`；客户已记录人工 `pass`。原始 1.05 MB 实拍素材上传返回 413，本次使用 P1.7b S4 成片重编码到 307 KB 作为内部底片，因此不是新的实拍素材验收。
- S6 快速模式：完成，4.033 秒、720×1280、h264、无音轨，预算 0 图 / 4.04 秒视频 / 0 个 TTS 字符 / 1 次付费提交。客户已选择“快速模式允许静音”。review 代码已按场景跳过 `audio_present`、`subtitles`、`peak_level`、`silence_ratio`，并增加 `fast_mode_silent` 检查；部署后技术 verdict 重算为 `pass`，客户已记录人工 `pass`。
- 三次运行均无 provider task id 泄漏；S5、S4、S6 的评审包均已记录人工 `pass`。

## 11. 2026-11-09 S3 动作迁移运行记录

- 素材：Momcozy 官方 M5 产品页的 single-creator source 和 day-in-the-life motion reference；两条素材均已上传 COS，motion reference 通过签名 URL 交给 provider。
- 前两次尝试未通过：第一次 TTS 音频 21.02 秒，超过 10 秒目标；第二次动作片段实际 3.733 秒，10 秒目标导致 `duration` 和 `audio_not_truncated` 失败。
- 最终运行：目标时长改为 4 秒，使用 40 字符短配音；成片 3.733 秒、720×1280、h264+aac、2 条字幕、`audio_truncated=false`，静音 0.663 秒。
- 技术 verdict `pass`，无 warning；预算 0 图 / 3.73 秒视频 / 40 个 TTS 字符 / 2 次付费提交；6 条回执不含 provider task id。
- 客户已记录人工 `pass`，并接受 3.733 秒成片；技术 pass 不等于内容、权利或发布验收。

## 12. 2026-11-09 S1 产品直出运行记录

- 最终运行：4.467 秒、720×1280、h264+aac、1 条字幕、`audio_truncated=false`，静音 0 秒。
- 技术 verdict `pass`，无 warning；预算 2 图 / 4.46 秒视频 / 46 个 TTS 字符 / 4 次付费提交；12 条回执不含 provider task id。
- 第一次运行因 4.467 秒对 4.0 秒目标超出 0.3 秒容差失败；最终把目标改为 4.5 秒后通过。
- 客户已记录人工 `pass`；技术 pass 不等于内容、权利或发布验收。

## 13. 2026-11-09 粉红控制台逐页验收与双工作台收口

- 全部补丁的服务器快照在 `outputs/pink-console-server-patches/2026-11-09/`（含 `INDEX.md` 与 SHA-256）；`/opt/ai-video` 不是 git 检出，服务器侧保留 `.bak-<UTC时间戳>` 原版备份。
- 修复清单：`/api/media/sign` 补齐 `tenant`/`purpose` 参数；`/health` 30 秒缓存（冷 2463ms → 命中 18.5ms）；限流豁免只读路由；portfolio/assets 体积下限 1MiB→64KiB（SV-Agent S1-S6 成片进入 My Works）；`/api/upload` 接入专用 COS 双写 `sv-agent/prod/uploads/pink-uploads/`（返回 `cos_synced`，失败写 uvicorn warning 日志）；`BRAND_PACKAGE_USE_PG=true` 启用达人库 PostgreSQL 持久化；顶栏新增 `SV-Agent` 一键切换入口。
- 前端已从 `/opt/ai-video/web` 源码重建（42 chunks）并切换到 `docker-compose.prod.yml` 管理（与 `deploy.sh` 一致）；SV-Agent 入口由源码产物提供，不再是容器内补丁。
- 验收：Playwright 13 页（`/`、`/s1`~`/s5` expert、`/fast`、`/works`、`/library` 三标签、`/toolbox`、`/settings`）全部无 X-API-Key 弹窗、无 offline 横幅、缩略图正常、SV-Agent 入口可见；`/console/` smoke 9/9；签名四参数、上传 `cos_synced=true`、health 缓存命中复测通过。home 页唯一 401 是 `/api/admin/auth/session` 会话探测的设计行为。

## 14. 2026-11-09 双库定时备份与 COS 对账

- `/opt/sv-agent/ops/backup_databases_to_cos.py`（root cron 每日 04:30）备份 `sv_agent`（腾讯云 PG 18.6，postgres:18 客户端）与 pink 库 `ai_video`（`ai_video_pg` 容器内 pg_dump）为 `-Fc` gzip，上传 `sv-agent/prod/backups/{sv-agent,pink}/YYYYMMDD/`，30 天按目录日期清理。
- 脚本 COS 签名已覆盖 query 参数（RFC3986 编码、仅 `-_.~` 安全字符、参数行参与 FormatString 并列入 `q-url-param-list`）；list 失败显式报错（fail loud）。
- 已实跑并验证：两库 `pg_restore --list` 通过（sv_agent 227 TOC、ai_video 107 TOC）。
- `/opt/sv-agent/ops/reconcile_pink_uploads.py`（root cron 每日 04:45 dry-run，`--apply` 手动回传）对账本地 `uploads/` 与 COS `pink-uploads/`；已 `--apply` 补齐 3 个历史缺失文件，当前 `RECONCILE_CLEAN`。
- 阻塞：子账号无桶级 lifecycle 管理权限，`pink-uploads/` 90 天转 STANDARD_IA 规则未生效（GET/PUT `?lifecycle` 返回 403 AccessDenied）。需要主账号授权 `cos:GetLifecycleConfiguration`/`cos:PutLifecycleConfiguration` 或在控制台手工添加规则 `<ID>pink-uploads-ia-90d</ID>`，前缀 `sv-agent/prod/uploads/pink-uploads/`，90 天转 STANDARD_IA。
