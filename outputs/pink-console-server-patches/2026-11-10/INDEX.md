# 粉红控制台前端源码快照 — 2026-11-10

> 平台视觉统一 Phase A 的源码受控快照。源码属本地 Private Gate，不进入公开 CI、不进图谱、不出仓。

## 来源

- 服务器：`sg-pink`（43.163.92.244:22222），路径 `/opt/ai-video/web`（Next.js 16 + React 19 + Tailwind 4）
- 打包：`tar czf /tmp/pink-web-src.tgz --exclude='web/node_modules' --exclude='web/.next' --exclude='web/tsconfig.tsbuildinfo' --exclude='web/e2e/.auth' web`
- 传输：scp 下载，SHA-256 双端一致

## 校验

| 项 | 值 |
| --- | --- |
| SHA-256 | `aefbec903c7dde292df187781cea768c5fd62aa1f9dbb1ac2c03fbbd299947f9` |
| 大小 | 23M |
| 服务器端生成时间 | 2026-11-10 18:10 UTC |

## 使用

- 工作副本解压在 `/tmp/pink-console/web`（会话级临时目录，不进仓）。
- Phase C 修改在工作副本进行；部署回服务器走既有 `docker-compose.prod.yml` 重建。
- 本目录的 `.tgz` 被 `.gitignore` 排除（`outputs/pink-console-server-patches/**/*.tgz`），本 INDEX 提供溯源。

## 边界

- 前端源码快照；后端 `src/` 未收编（本批只做视觉统一，未触碰后端契约）。
- 凭据不入本目录；部署用 env 以服务器 `deploy/lighthouse/.env.prod` 为准。

## Phase C 部署记录（2026-11-10 23:xx 已上线）

- 部署路径：`/tmp/pink-console/web`（Phase C 修改树）rsync → `/opt/ai-video/web`，`docker compose build frontend` 容器内重建，`up -d` 重建容器。
- Phase C 内容：globals.css 语义层映射共享平台值（ground #fdf5f3、btn-primary #c93e55 过 AA、无边 Google Fonts 远程字体）、emoji-as-UI 清零（phosphor 图标替换）、9 处装饰渐变拍平、对比度修复（推荐填写 1.8:1 → ~5:1、金文字族换 status-warn）、落地页 hero 空洞闭合与 h1 64→48/40px。
- 服务器 compose 修复（`docker-compose.yml`，备份 `.bak-20261110-frontend-port`）：frontend 移除 3000:3000 宿主映射（与 lute_starlink_frontend 冲突且多余）、加 `HOSTNAME=0.0.0.0`（Next standalone 默认只听主网卡 IP）、显式接入 external `lighthouse_ai_video_net`（重建后 nginx 按容器名可达，不再依赖手动 network connect）。
- 上线验证：生产 smoke 5/5；root/works/library/console 全 200；inspect 根页 4 FAIL → 0 FAIL / 1 WARN、works 0 FAIL → 1 FAIL / 3 WARN（残余 FAIL 为离线骨架态误报，真实测量 h4 标题均在视口内，已用 Playwright 直测证伪）。
- 回滚件：`/tmp/web-pre-phasec-20261110.tgz`（服务器）+ 本目录源码快照。
- 验收遗留：works 页 tag chip 文本（网红二创带链接等）4:1 未达 4.5:1，列为下一批。
