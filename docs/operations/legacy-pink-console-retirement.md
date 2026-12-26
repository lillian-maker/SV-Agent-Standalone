# 旧版粉台四阶段零停机退役与根路径切流手册

> 状态：仓内模板与演练已就绪；**生产执行均为人工操作，agent 未登录生产服务器、未修改生产 Nginx、未切流、未停旧粉台。**
> 关联审计：`TODO-P1-09` / `PROD-016` · 决策依据：`ADR-REC-05`、`DEC-M3-05`、`D-77`
> 占位符说明：文中 `<PUBLIC_DOMAIN>`、`<LEGACY_WEB_ROOT>`、`<EDGE_NETWORK>`、`<ARCHIVE_BUCKET_PREFIX>`、`<OPS_SCRIPTS_DIR>` 均由运维负责人持有，严禁将真实值写回仓库文档。

---

## 0. 前置条件与拓扑约束

1. 旧版粉台（Short Video Factory）源码位于仓外 `<LEGACY_WEB_ROOT>`，使用独立数据库 `ai_video`，与新版工作台数据库（`sv_agent`）**物理隔离**。
2. 切流仅发生在主机边缘 Nginx 路由层，回滚无需回退数据库。
3. 执行前须先完成 **附件 A：旧粉台存量数据盘点表**，并在 `infra/nginx-root-cutover.conf` 的 `LEGACY_PATH_INVENTORY_SLOT` 槽位补齐任何额外旧路径的显式去向（`301` 或 `410`，禁止静默 `404`）。

---

## 1. Phase 0｜冻结与归档（切流前至少 24 小时）

| 步骤 | 执行人 | 命令 / 操作 | 检查点 | 回退办法 |
| --- | --- | --- | --- | --- |
| 0.1 冻结旧粉台发布 | 产品负责人 + 运维负责人 | 宣布冻结旧粉台配置与代码热修，填写附件 A 存量盘点表 | 附件 A 全部字段已签字确认 | 撤销冻结通知即可 |
| 0.2 打包旧粉台代码与配置快照 | 运维负责人 | `tar -czf legacy-web-final-$(date -u +%Y%m%d).tar.gz <LEGACY_WEB_ROOT>` 并计算 `sha256sum`，上传至私有冷存 `<ARCHIVE_BUCKET_PREFIX>/legacy-pink/` | 远端对象已存在且 SHA-256 核对一致 | 无破坏性操作，删除临时包即可 |
| 0.3 备份旧粉台数据库 `ai_video` | 运维负责人 / DBA | `pg_dump -Fc ai_video > ai-video-final-$(date -u +%Y%m%d).dump && pg_restore --list ai-video-final-*.dump | head` 并上传冷存 | `pg_restore --list` 正常输出 TOC 且 SHA-256 一致 | 无破坏性操作 |
| 0.4 备份旧粉台镜像与对象存储策略 | 运维负责人 | 为当前运行中的旧粉台镜像打 `pink-final` 不可变 tag；确认 `pink-uploads/` 私有桶前缀已开启版本控制与归档生命周期 | 镜像可离线拉取；对象策略已生效 | 保留原 tag，不删任何对象 |

---

## 2. Phase 1｜同一提交双镜像构建

| 步骤 | 执行人 | 命令 / 操作 | 检查点 | 回退办法 |
| --- | --- | --- | --- | --- |
| 1.1 构建根路径镜像 `root-<sha>` | 运维负责人 / 发布 CI | `docker build -f apps/web/Dockerfile --build-arg VITE_BASE_PATH=/ --build-arg VITE_API_BASE_URL= --build-arg VITE_SHOW_LEGACY_FACTORY_LINK=false -t <REGISTRY>/<NAMESPACE>/sv-agent-web:root-<sha> .` | 构建退出码 0；容器内 `index.html` 引用 `/assets/` 且顶栏无「短视频工厂」跳转链接 | 丢弃未上线镜像 |
| 1.2 保留子路径镜像 `console-<sha>` | 运维负责人 / 发布 CI | `docker build -f apps/web/Dockerfile --build-arg VITE_BASE_PATH=/console/ --build-arg VITE_API_BASE_URL=/console/api --build-arg VITE_SHOW_LEGACY_FACTORY_LINK=true -t <REGISTRY>/<NAMESPACE>/sv-agent-web:console-<sha> .` | 构建退出码 0；容器内 `index.html` 引用 `/console/assets/` | 丢弃未上线镜像 |
| 1.3 验证单镜像健康与非 root | 运维负责人 | 确认 Web 容器运行 UID 为非 root（`101`），且 `GET /` 返回 `200` | 健康检查通过 | 停用临时验证容器 |

> 注：`VITE_SHOW_LEGACY_FACTORY_LINK` 的 Dockerfile 构建参数透传在 M3-6 合入后随 `apps/web/Dockerfile` 与 `release-images.yml` 一并生效；此前代码层 `apps/web/src/App.tsx` 已默认隐藏旧台链接。

---

## 3. Phase 2｜重定向映射与只读预检

1. 将仓库中的 `infra/legacy-retired-archive.html` 部署到主机 `/etc/nginx/legacy-retired/legacy-retired-archive.html`。
2. 以 `infra/nginx-root-cutover.conf` 为模板，填入实际 upstream 地址与 TLS 证书块，并在 `LEGACY_PATH_INVENTORY_SLOT` 补齐附件 A 发现的全部额外旧路径。
3. **默认路由映射（零静默 404）**：
   - `/console`、`/console/` → `301 /`
   - `/console/<path>`（非 API/MCP/health）→ `301 /<path>`（保留查询串）
   - `/console/api/*`、`/console/api/desktop/*`、`/console/mcp/v1*`、`/console/health/*` → **过渡期保留反代**（14 天观察期）
   - `/works`、`/works/*` → `301 /video-projects`
   - `/library`、`/library/*` → `301 /assets`
   - `/settings`、`/s1`–`/s5`、`/fast` → 新版 SPA 直接承接
   - `/toolbox`、`/toolbox/*`、`/admin/dashboard`、`/admin/*` → `410 Gone` + `legacy-retired-archive.html`
   - `/metrics` → `404`（禁公网暴露）
4. 执行静态语法预检（不切流）：
   `nginx -t -c <PREPARED_CONF>`（必须退出码 0）。

---

## 4. Phase 3｜切流执行、冒烟验收、快速回滚与 14 天观察

### 4.1 切流执行（维护窗口）

| 步骤 | 执行人 | 命令 / 操作 | 检查点 | 回退办法 |
| --- | --- | --- | --- | --- |
| 3.1 启动 `root-<sha>` 容器 | 运维负责人 | 使用新镜像启动 Web 容器并接入 `<EDGE_NETWORK>`；**旧粉台容器保持运行待命，绝不停机** | 容器 `healthy` | 停止新容器即可 |
| 3.2 原子切换主机 Nginx | 运维负责人 | `./infra/ops/cutover_root_nginx.sh --active-conf <ACTIVE_NGINX_CONF> --target-conf <PREPARED_CONF> --backup-dir <BACKUP_DIR> --verify-url https://<PUBLIC_DOMAIN>/` | JSON 输出 `ok: true` 且记录 `backup` 路径 | 执行下方 §4.2 一键回滚脚本 |
| 3.3 运行根路径只读冒烟 | 运维负责人 | `export REM_BEARER_TOKEN=...; export REM_BILLING_ACCOUNT_ID=...; uv run --project apps/api python tools/production_smoke.py --base-url https://<PUBLIC_DOMAIN> --mode root` | 全部检查项 `failed: 0`（含 `root_spa_served`、`console_root_redirect`、`console_subpath_redirect`、`console_api_compat`、`legacy_paths_no_silent_404`、`metrics_hidden`） | 若任一关键项失败且 5 分钟内无法修复，立即执行 §4.2 回滚 |

### 4.2 快速回滚（目标 `< 2 分钟`）

```bash
./infra/ops/rollback_root_cutover.sh \
  --active-conf <ACTIVE_NGINX_CONF> \
  --backup-dir <BACKUP_DIR> \
  --verify-url "https://<PUBLIC_DOMAIN>/"
```

- 因 `ai_video` 与 `sv_agent` 数据库完全隔离，回滚**零数据库操作**。
- 本地演练实测耗时（由 `m37-cutover` compose 演练记录）：见交接报告 `Audit-SV/04-execution/handoffs/M3-7.md`。

### 4.3 14 天观察期监控项

| 监控项 | 阈值 / 预期 | 处理动作 |
| --- | --- | --- |
| HTTP 5xx 错误率 | `< 0.5%` | 升高时立即排查日志并评估回滚 |
| 根路径与旧路径 `404` 率 | 无集中性旧书签 `404` 尖峰 | 若某旧路径出现集中 `404`，补充显式 `301`/`410` 映射 |
| `/console/api/*` 过渡流量 | 观察期内逐步趋近 0 | 仍有活跃调用方时联系切换客户端基地址，禁止提前拆除 |
| `pink-uploads/` 与旧前缀读取错误 | 无异常 `403`/`404` | 检查 `REM_COS_LEGACY_READ_PREFIXES` 与对象存储策略 |
| Bearer 鉴权与 `v3` 媒体票据异常 | 无异常 `401` 尖峰 | 核对 Nginx `Authorization` 剥离/白名单配置 |
| 顶栏导航体验 | 无 `/` 跳转死循环 | 确认生产运行的是 `VITE_SHOW_LEGACY_FACTORY_LINK=false` 的 `root-<sha>` 镜像 |

---

## 5. Phase 4｜最终退役（14 天观察期满后）

1. 确认 14 天观察期所有监控项达标、无未结用户迁入工单。
2. 由 `D-77` 具名 **`release_signer`** 在附件 B 书面签认。
3. 停用旧粉台容器（保留 `pink-final` 镜像与 Phase 0 冷备归档至少 90 天；**严禁删除** `pink-uploads/` 历史对象或 `ai_video` 冷备归档）。
4. 视 `/console/api/*` 剩余流量为 0 后，经独立变更评审再移除过渡期 `/console/api/*` 兼容块。

---

## 附件 A：旧粉台存量数据盘点表（人工填写，切流前置）

| 盘点项 | 当前数量 / 体积 | 是否需迁入新版 | 归档冷存位置 / 校验 SHA-256 | 盘点人 | 盘点日期 |
| --- | --- | --- | --- | --- | --- |
| 作品（`/works`，`ai_video` 相关表） | `待填` | `是 / 否` | `待填` | `待填` | `待填` |
| 素材库 — Materials（`/library`） | `待填` | `是 / 否` | `待填` | `待填` | `待填` |
| 素材库 — Brand Kit（`/library`） | `待填` | `是 / 否` | `待填` | `待填` | `待填` |
| 素材库 — Influencers（`/library`） | `待填` | `是 / 否` | `待填` | `待填` | `待填` |
| 工具箱（`/toolbox`）依赖与配置 | `待填` | `是 / 否` | `待填` | `待填` | `待填` |
| 存量用户 / 账号 / 密钥 | `待填` | `是 / 否` | `待填` | `待填` | `待填` |
| `pink-uploads/` 对象数与总大小 | `待填` | `只读保留` | `待填` | `待填` | `待填` |
| 其他未列出的旧路径（同步填入 Nginx 槽位） | `待填` | `301 / 410` | `待填` | `待填` | `待填` |

---

## 附件 B：`D-77` 最终退役签认栏（留空占位，严禁预填假人名）

| 字段 | 填写内容 |
| --- | --- |
| 角色 | `release_signer`（`D-77`） |
| 签认主体（`person:<id>`） | `` |
| 权限依据 | `` |
| 被签认部署提交 / 镜像 SHA | `` |
| 14 天观察期起止（UTC） | `` |
| 利益冲突回避声明 | `` |
| 证据引用（冷备回执、冒烟结果、监控截图） | `` |
| 签认时间（ISO-8601 UTC） | `` |
