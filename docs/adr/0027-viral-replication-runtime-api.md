# ADR 0027 — 爆款复刻运行时 API、防照搬门禁与参考视频保留期（AD-10）

- 状态：`Accepted`（2026-12-28，设计闸门批复通过，附条件）
- 会话：`B7` · 分支：`sv/B7-viral-replication-api` · 迁移：`0039_viral_replication_runtime`
- 关联契约：[Studio OpenAPI 3.1](../product/studio/api-contract.openapi.yaml)、[MCP 对照表](../product/studio/mcp-tools-comparison.md)、`apps/api/app/domain/sv_agent/artifact_contracts.py`

## 背景

仓内已具备爆款复刻方法论（`.agents/workflows/viral-replication/`）、9 类规范产物校验器（`artifact_contracts.py`）和直传参考视频通道（`direct_uploads.purpose='reference_video'`），但缺乏网页侧运行时 API、不可变合同约束、卖点映射、参考视频清理策略及与 B2 多镜头产线的受控衔接。同时 `studio_intents.py` 中 `reference_video` 仍写死返回 `422 INTENT_KIND_NOT_ENABLED`。

## 决定

1. **复用契约引擎 + 新建网页侧运行时表**：直接复用 `domain/sv_agent/artifact_contracts.py` 的 `validate_artifact`、`validate_artifact_chain`、`bind_artifact_digest` 校验全部 9 类规范产物与 6 机制分区；新建网页侧 `viral_replication_jobs`、`viral_replication_contracts`（DB 触发器 `trg_vrc_immutable` 禁改禁删）、`viral_replication_artifacts`（`trg_vra_append_only` 只追加）与 `viral_replication_outbox_events`，不写入只读 `sv_tasks` 五屏壳。
2. **权利声明与留痕**：每次拆解前必须显式提交绑定 `reference_upload_id` 与 `reference_sha256` 的权利声明；文案与版本号集中定义在 `domain/viral_replication/rights.py`（初始 `vr-rights-v1`，标注“待负责人审定”）。修改文案仅新增 `policy_version`，已冻结合同保留原版本。
3. **参考视频保留期、清除范围与下载收紧**：
   - 仅支持用户直传（禁抓第三方链接）；`direct_uploads` complete 基础校验不含病毒或内容安全扫描。
   - 新增配置 `REM_REFERENCE_VIDEO_RETENTION_DAYS=7`、`REM_REFERENCE_VIDEO_PURGE_MAX_DEFER_HOURS=24`、`REM_REFERENCE_VIDEO_MAX_DURATION_SECONDS=180`、`REM_REFERENCE_VIDEO_ALLOW_INLINE_PREVIEW=false`。
   - **开关关闭时仍生效**：出于隐私与版权最小化原则，即使 `REM_VIRAL_REPLICATION_ENABLED=false`，`reference_video` 的到期清除与默认 `403 UPLOAD_DOWNLOAD_RESTRICTED` 下载限制仍持续生效。
   - 到期清除采用两阶段事务（`verified -> purging -> purged`，`reconciler` 挂载 `outputs-data` 并注入 `DualWriteObjectStore` 先删 COS 再删本地缓存，任务行加锁使用 `skip_locked`）：删除失败时回退为 `verified` 等待下轮重试并递增告警指标 `sv_agent_reference_video_purge_failures_total`；同时清理 `source_fingerprints` 中可能残留的原文字段。
   - 不留存转写/OCR 原文案全文；拆解结果仅存防照搬所需的最小指纹（使用服务端密钥 `identity_hash_key` 计算的 HMAC-SHA256 n-gram 哈希集合、句段哈希、时间区间、抽帧 dHash 与音频指纹），清除后防照搬检查仍可执行。视觉端口 `VisualBeat` 仅允许枚举 `beat_label`，`VisualClaimCandidate` 仅允许 `claim_hash`，不得传入/保存自由文本。
   - 若到期时关联任务处于 `decomposing`，顺延至终态（最长顺延 24 小时，超时照删并置失败、释放预扣）。清理严格限定 `purpose='reference_video'`。
   - `GET /api/v1/uploads/{id}/file` 对 `reference_video` 默认返 `403 UPLOAD_DOWNLOAD_RESTRICTED`（豁免拦截 `409 ARTIFACT_WAIVED_NOT_DELIVERABLE` 优先）；打开预览开关后仅限同租户 `Content-Disposition: inline` + `Cache-Control: no-store`。
4. **防照搬集中阈值（`domain/viral_replication/originality.py`，零新增第三方依赖）**：
   - 文本（**当前生效**）：同时覆盖 ASR 口播转写与视觉 OCR/字幕文本，在端口边界内立即转为带密钥的 HMAC-SHA256 n-gram 哈希，套用前与清除参考视频后均生效。阈值：`TEXT_CJK_NGRAM_SIZE=4`、`TEXT_EN_NGRAM_SIZE=3`、`MAX_TEXT_NGRAM_OVERLAP_RATIO=0.15`、`MAX_CONSECUTIVE_CJK_NGRAM_HITS=5`（等价连续 8 汉字）、`MAX_CONSECUTIVE_EN_NGRAM_HITS=3`（等价连续 5 英文词）。
   - 视觉（**尚未生效，留给出片完整性门禁 / 后续波次**）：`MIN_FRAME_DHASH_HAMMING_DISTANCE=10`（基于 FFmpeg 9×8 灰度流计算的 64-bit dHash）。当前仅提取并保存参考视频指纹，出片后比对将在后续波次接入出片完整性门禁。
   - 音频（**尚未生效，留给出片完整性门禁 / 后续波次**）：`MAX_AUDIO_FINGERPRINT_SIMILARITY=0.85`（基于 FFmpeg 8kHz 单声道 PCM 的确定性本地能量包络指纹相似度）。当前仅提取并保存参考视频指纹，出片后比对将在后续波次接入出片完整性门禁。
   - 日志与死信（`worker_dead_letters`）严禁输出转写、OCR、异常消息原文或原文案任何片段；死信仅记录异常类名。
5. **本地切分 + 新端口 + 异步执行 + 对账处置**：
   - 新增 `SceneCutDetectorPort`（默认本地免费 FFmpeg `select='gt(scene,0.35)',showinfo`，已知切点合成视频精度 `±0.25s`）、`AsrTranscriptionPort` 与 `VisualUnderstandingPort`（开发期仅用确定性假供应商）。
   - 拆解与套用走 Outbox + Celery 异步执行（重启后由 `worker/reconciler.py` 自动恢复；`dead_letter_due` 使用数据库 `now()` 且仅对租约已到期的 `leased` 事件判定死信）。执行器严格白名单放行 `decomposing`/`adapting` 并在调用供应商前确认本阶段预扣存在且未终结。
   - 确定未调用供应商的已知失败（`StepBlocked` 付费开关关闭、冻结后卖点被驳回、`StoryboardNotReadyError`、`StoryboardIdempotencyConflictError`）在执行器内直接释放预扣并置 `failed`。
   - 对进入 `reconciling` 的任务，提供运维对账子命令：`python -m app.worker.reconciler resolve-viral-replication-reconciling --tenant-id <id> --job-id <id> --decision confirm_charged|confirm_not_charged --operator <op> --note <note>`。`confirm_charged` 按预扣结算并置 `failed`（`VIRAL_REPLICATION_RECONCILED_CHARGED`）；`confirm_not_charged` 释放预扣并置 `failed`（`VIRAL_REPLICATION_RECONCILED_NOT_CHARGED`）。
6. **计价与防超卖**：在 `sell_price_cards.json` 保留 `sell-provisional-v1` 原值与默认不变，追加 `sell-provisional-v2`（`provisional: true`）：`viral_replication_decompose_credits=60`、`viral_replication_adapt_credits=120`（两档独立预扣/结算/释放幂等键，复用 `PointsLedgerService` 含 MCP 在途占用校验，待负责人拍板正式价）。**M-3 说明**：当前假供应商路径将 `estimated_cost_cny` 写死为 `0`，**接入真实供应商前必须接上真实成本报价与 D-75 成本上限校验**。
7. **卖点红线与 B2 产线衔接**：仅允许绑定 `confirmed`/`locked` 卖点；无对应卖点标 `unsupported`（“无法支持”）且不进入口播/字幕；引用 `proposed`/`rejected` 返 `422 FACT_UNCONFIRMED`。套用生成真实 `ScriptVersion` + `StoryboardVersion` 草稿；B7 自有建项入口强校验 `StoryboardReviewService.approval_state == "approved"`，且**不传 `skip_script_gate=true`**（项目仍停在脚本闸门）。
8. **开关与 MCP**：新增 `REM_VIRAL_REPLICATION_ENABLED=false`（驱动元数据开关 `reference_video_intent`、`viral_replication`）。关闭时 `intents` 仍返 `422 INTENT_KIND_NOT_ENABLED`，新接口统一返 `422 VIRAL_REPLICATION_NOT_ENABLED`。W3 不经 MCP 开放爆款复刻（不改灵魂仓与 `contracts-pin.json`）。

## 比较过的方案

- **写入 `sv_tasks` / `sv_artifacts`**：需新建 `SvTask` writer 和 `HumanApproval` 外部验签宿主，且缺直属 `tenant_id` 与保留期/计费字段，范围过大；因此采纳网页侧运行时表 + 复用 `artifact_contracts.py`。
- **拆解与套用合为一档（180 点）**：卖家只想看拆解或拆解失败时退款边界不清；采纳分两档（60 / 120）。
- **同步 HTTP 执行拆解**：易阻塞工作进程并受网关超时限制；采纳 Outbox + Celery 异步。
- **经 MCP 开放复刻**：`sage_upload` 仅支持图片 `<20 MB`，且禁改 11 工具注册表；W3 不开放。

## 后果

- 卖家侧可闭环完成“直传参考视频 → 权利声明 → 拆解 → 冻结不可变合同 → 套用生成合规分镜 → 批准 → 进入 B2 多镜头生产线”。
- 保留期清理与原文案脱敏大幅降低版权留存与泄露风险；防照搬与卖点红线双保险杜绝照抄和编造宣称。
- 既有的 `video_shots.py:196` `create_project_from_storyboard` 未查审批事件问题不在此 PR 改动（避免波及 B2/B3 旧测试），已记录供 W3-ACC 复核。

## 回滚方式

- 运行期：将 `REM_VIRAL_REPLICATION_ENABLED` 保持/切回 `false` 即可关闭所有入口且零副作用。
- 代码/结构：revert 本 PR；一次性数据库结构回滚执行 `alembic downgrade 0038_mcp_real_runs_auth_audit`（生产禁止执行 downgrade）。
