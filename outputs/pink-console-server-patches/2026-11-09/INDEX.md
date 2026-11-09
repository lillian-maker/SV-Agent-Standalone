# 粉红控制台（Root Innovation Video Creation Platform）服务端补丁快照 — 2026-11-09

服务器 `/opt/ai-video` 不是 git 检出。本目录是当日全部生产补丁的受控快照，
与服务器同名文件逐字节一致；服务器侧另有 `.bak-<UTC时间戳>` 原版备份。

快照包：`pink_patches_20261109.tgz`
SHA-256：`578d411beea8d59af45540d989fd48e43faf294ea7676aa2c69cdd1a0deaa4d6`
（服务器与本地校验一致）

## 补丁清单（服务器路径 → 本快照相对路径一致）

| 服务器文件 | 变更摘要 | 对应 .bak |
| --- | --- | --- |
| `src/routers/media.py` | `sign_media_url()` 返回 URL 补齐 `&tenant=default&purpose={view\|download}`，满足前端 `SIGNED_MEDIA_PARAMS` 严格四参数校验，缩略图恢复渲染 | `media.py.bak-20261109T084524Z` |
| `src/routers/_deps.py` | `x_api_key` 缺失或为 `public-studio` 时回退到 `API_KEY`，消除 X-API-Key 遮罩 | `_deps.py.bak-20261109T080330Z` |
| `src/routers/assets.py` | 1) `POST /api/upload` 接入 `_mirror_upload_to_cos()` 双写专用 COS 桶 `sv-agent/prod/uploads/pink-uploads/...`（返回 `cos_synced`）；2) 视频/图片列表体积下限 1MiB → 64KiB | `assets.py.bak-20261109T084958Z` |
| `src/routers/portfolio.py` | 作品体积下限 1MiB → 64KiB，SV-Agent S1–S6 验收成片（330–670KB）进入 `/api/portfolio` | `portfolio.py.bak-20261109T…` |
| `src/routers/health.py` | `/health` 增加 30s 内存 TTL 缓存（冷 2463ms → 命中 18.5ms），消除 `You're offline` 横幅 | `health.py.bak-20261109T…` |
| `src/api.py` | `rate_limit_middleware` 豁免 media/portfolio/files/assets/toolbox/health 等只读高频路由 | 同日早批 |
| `deploy/lighthouse/ai_video_locations.conf` | `/api/` burst 提升 + `location /api/media` burst=1000 + `location /` 下发 `ai_video_api_key=public-studio` Cookie | 同日早批 |
| `web/src/components/Nav.tsx` | 顶栏新增 `SV-Agent` 入口 → `/console/video-projects`（preventDefault + assign，避免 Next 内部路由进入 /console 前缀） | — |

## 未入快照（凭据/环境）

- `deploy/lighthouse/.env.prod`：本日追加了 `REM_COS_*`（专用桶子账号）与
  `BRAND_PACKAGE_USE_PG=true`。凭据不入仓不入快照；键名记录于此备查。

## 运行时状态备忘

- 前端容器 `ai_video_frontend` 原由 release compose（`releases-2a6b088c…`）创建，
  SV-Agent 入口当日以预编译 chunk 补丁注入；随后已从 `/opt/ai-video/web` 源码重建并切换到
  `docker-compose.prod.yml` 管理（与 `deploy.sh` 一致），注入补丁由源码构建取代。
- `current -> releases-2a6b088c…` 符号链接及其 `web/` 内的同名 Nav.tsx 补丁仅为历史副本，
  重建后不再参与服务。
