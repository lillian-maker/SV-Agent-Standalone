# ADR 0017：成片资产库（Media Asset Library）

- 状态：已接受并实施（M3-2，`TODO-P1-20` / `PROD-019`）
- 日期：2026-12-26
- 关联决策：[ADR 0008](0008-video-generation-runtime.md)、[ADR 0012](0012-multi-tenant-data-foundation.md)、[ADR 0013](0013-desktop-bearer-identity-and-revocation.md)、[ADR 0014](0014-seller-surface-debranding-and-tenant-motion-presets.md)

## 背景

在 M3-2 之前，`video_project_assets` 表（迁移 `0019`）仅存储上传的输入视频（`source_video` / `live_footage`），生成出来的首帧图、封面图、配音、字幕、片段与成片 MP4 仅以 JSONB `storage_path` 散落在 `video_projects.steps` 内，无法按租户跨项目检索、标签管理、版权跟踪、审核拦截或安全复用。

## 决策

1. **与 `video_project_assets` 并存**：不破坏既有上传素材表；新增三张表（迁移 `0031_media_asset_library`）：
   - `media_assets`（直属租户业务表，纳入 `DIRECT_TENANT_BUSINESS_TABLES`）：记录来源项目、商品、事实快照、场景、步骤、`sha256`、大小、规格、对象键、去重链接 `content_duplicate_of_id`、复用来源 `source_asset_id`、标签、评审结论、版权状态与到期时间、软归档标记。
   - `asset_renditions`（经 `asset_id` `ON DELETE RESTRICT` 继承租户）：主文件 `original` 及伴生字幕 `subtitle_sidecar` 等衍生规格。
   - `media_asset_events`（append-only 留痕）：记录入库、回填、评审同步、标题/标签/版权修改、软归档/恢复与复用事件。
2. **双层去重（Q1）**：同项目同步骤同版本硬唯一键 `uq_media_assets_project_step_rev_idx` 保障幂等；同租户跨项目相同 `sha256` 通过 `content_duplicate_of_id` 关联到最早规范行，保留各项目独立的事实快照与审批上下文，检索支持 `deduplicate=true`。
3. **原子登记与评审同步**：`VideoProjectWorker.execute_current` 在步骤完成事务内登记资产（失败步骤零孤儿）；`decide_gate` 与 `record_human_review` 同事务同步 `review_verdict`。
4. **版权默认拒绝与权限分层（Q3）**：新生成资产默认 `rights_status = 'unverified'`（fail-closed）；修改标签/标题、软归档及降级版权至 `unverified/restricted/expired/revoked` 需 `desktop.store`；将版权设为 `authorized`（或在授权态调整到期时间）必须具备 `desktop.governance.write`。
5. **端到端最小可用复用（Q2）**：新建项目可通过 `reused_assets` 复用同租户内评审已通过、版权有效且未过期、未归档、文件可用的首帧图或视频，保留 `source_asset_id` 与 `source_fact_snapshot_id` 追溯并记录 `reused` 事件。
6. **存量回填（Q4）**：独立幂等 CLI `tools/ops/backfill_media_assets.py`（默认 `--dry-run`，支持 `--execute`），不放进 Alembic 迁移；双端缺失文件标 `missing_artifact`（不伪造哈希，禁下载复用）。
7. **独立路由与受控嵌入（`DEC-M3-03` / Q5）**：前端挂载 `/assets` 顶部导航，并预留 `/embed/assets?matter_ref=mr_*` 受控嵌入路径（仅内存会话、零浏览器存储，严格复用 M2-9 `matter_ref` 与 `--sage-*` 双主题 token）。

## 迁移与合并说明

- 本迁移命名为 `0031_media_asset_library`，`down_revision` 指向 M3-1 的 `0030_points_ledger_and_pricing`。
- 所有物理删除均被 PostgreSQL 触发器禁止，仅支持软归档。
