# ADR 0024：产物信封最小投影、签名交付包与生态上下文（AD-7）

- 状态：`Accepted`（B5 已实施，2026-12-28）
- 日期：2026-12-27
- 会话与归属：W0-2（草案）→ B5（实施）
- 关联决策：[ADR 0007](0007-sv-agent-task-runtime-and-authorization.md)、[ADR 0015](0015-execution-scope-replay-canonical-v2-and-separation-of-duties.md)、[ADR 0019](0019-dual-surface-routing-and-mcp-origin-isolation.md)

## 背景

对照灵魂仓契约锁 `04204b9a`（详情见 [交付物对照表](../product/studio/delivery-envelope-comparison.md)）确认两个关键事实：① `docs/contracts/schemas/sage-artifact-bundle-v1.schema.json` 已锁定的是 `.sagepack` **签名交付包**（清单、Ed25519 签名、宿主内置公钥环），仓内 `adapters/sagepack/` 已实现大部分校验但尚未与视频成片交付及信封接线；② **产物信封（`ArtifactEnvelope`）在灵魂仓 `docs/contracts/` 下没有锁定 JSON Schema**，仅在 PRD 与决策文档中给出描述性字段，且与仓内 `domain/sv_agent/artifact_contracts.py` 存在命名与多余字段差异。此外，仓内尚无 `scope_id`、`matter_id`、`case_id`、`metric_version` 只读上下文指针持久化。

## 决定

1. **内部模型保留 + 对外最小承诺投影**：严禁修改 `apps/api/app/domain/sv_agent/artifact_contracts.py` 现有内部 `ArtifactEnvelope` 字段（遵循 `sv_agent/AGENTS.md`）。在独立投影模块中为每条通过评审的成片生成一份不可变的对外交付信封（`GET /api/v1/video-projects/{project_id}/delivery-envelope`），**仅导出灵魂仓原文明确要求的字段及最小版本溯源**：
   - 原文对齐核心字段：`artifact_id`、`case_id`（可空）、`stage_id`、`producer_expert_id`（生态内部接口传标准标识；**卖家公开 API 视图按 D04-05 脱敏为岗位业务名称**）、`schema_ver`、`content_hash`（对实际 `final.mp4` 文件字节计算的 SHA-256）、`evidence_refs[]`、`known_unknowns[]`（如实填写，如假供应商/无人工复核/用户声明卖点，禁止留空充数）、`created_at`（UTC ISO 8601）；
   - 最小版本与溯源字段：`version`、`supersedes_artifact_id`（重新合成追加新信封并指向旧信封）、`source_project_id`、`acceptance_status`、`context_pointers`。
   - 其余内部字段（`task_ref`、`run_ref`、`proof_level` 等）不对外承诺。
2. **`.sagepack` 签名交付包完整接线**：复用现有 `adapters/sagepack/`，提供 `GET /api/v1/video-projects/{project_id}/delivery-bundle`，将 `final.mp4`、字幕、评审摘要与对外信封打包为通过 `sage-artifact-bundle-v1` 契约校验的 Ed25519 签名包（严禁响应体自带公钥字段或自签退化）。
3. **五个只读生态上下文指针**：创建视频项目时可传入 `tenant_id`、`scope_id`、`matter_id`、`case_id`、`metric_version`。仅做格式校验与 `tenant_id` 鉴权一致性校验（不一致硬拒）；**原样保存、不修改、不推断、不向外部系统反查或写入**，并在交付信封中原样带回。
4. **Store `workbench` 注册声明（仅落仓内文件）**：按 `sage-store-registration-access-v1.schema.json` 编写将本产品登记为 `workbench` 的声明文件并通过契约校验。因当前灵魂仓 12 项语义接口族白名单不含视频专属接口族，声明文件先行复用已登记的 `desktop-wb-v1`、`mcp-v1`、`sage-pack-v1`，不自造未登记族名。

## 比较过的方案

- **方案 A：直接重命名 `domain/sv_agent/artifact_contracts.py` 中的 `ArtifactEnvelope`**：破坏 SV-Agent 内部历史持久化记录、血缘摘要与既有契约测试，违反 `sv_agent/AGENTS.md`，否决。
- **方案 B：把内部模型全部字段原样暴露给外部 API**：将灵魂仓未规定的内部实现细节变成外部兼容包袱，后续升版极难，否决。
- **方案 C（采用）：内部模型零改动 + 对外最小承诺投影 + 复用 `adapters/sagepack` 打包器**。

## 后果

- 若灵魂仓后续将 `ArtifactEnvelope` 升格为 `docs/contracts/` 锁定 Schema，只需调整投影层映射与契约测试，不冲击 `sv_agent` 内核与历史记录。
- B5 交付完成后，B6 可直接复用交付信封与上下文入口。

## 实施说明（B5，2026-12-28）

- **迁移 `0036_delivery_envelopes_ctx`**：新增 `video_delivery_envelopes` 表（外键指向 `tenants` 与 `video_projects` 均使用 `ON DELETE RESTRICT`；唯一约束覆盖 `artifact_id`、`(project_id, version)` 与 `(project_id, content_hash)`）；新增 `trg_vde_immutable` 禁止更新或删除已签发信封；新增 `trg_video_projects_ctx_immutable` 以 `IS DISTINCT FROM` 拒绝 `video_projects.context_pointers` 在插入后的任何变更（含 `NULL`/空对象变为有值）。`0035` 之前的旧行保持 `NULL` 不受影响。
- **不可变信封投影（`delivery_envelope.py`、`delivery_envelopes.py`、`routes/delivery.py`）**：
  - `apps/api/app/domain/sv_agent/artifact_contracts.py` 保持零改动；
  - `GET /api/v1/video-projects/{project_id}/delivery-envelope`（`_BOTH_CHANNELS`）按项目技术评审通过事实签发/返回不可变信封（`schema_ver = "video-delivery-envelope.v1"`，`stage_id = "STG-05"`）；评审未通过时返回 `404 DELIVERY_ENVELOPE_NOT_READY` 且不落库；
  - 重合成新成片时自动递增 `version` 并通过 `supersedes_artifact_id` 指向前版；
  - `content_hash` 通过分块流式 `compute_file_sha256_streaming` 计算；查询信封与下载交付包均复核磁盘字节，篡改或文件缺失一律返回 `409 DELIVERY_CONTENT_HASH_MISMATCH`（响应体不包含任何磁盘路径或存储键），同时记录告警日志；
  - `known_unknowns` 严格按事实动态计算（供应商是否为空或含假供应商标识、是否存在人工复核记录、卖点证据是否包含用户声明）。
- **`.sagepack` 签名交付包（`GET /api/v1/video-projects/{project_id}/delivery-bundle`）**：
  - 复用 `adapters/sagepack/` 以 Ed25519 签名（未配置签名密钥时 fail-closed 返回 `503 ACCESS_GUARD_MISCONFIGURED`），支持网页会话 Cookie、`sv_rt_*` 资源票据 Cookie 与桌面 Bearer；
  - 包内文件清单：`manifest.json`、`final.mp4`、`envelope.json`、`evidence-manifest.json`、可选脱敏 `captions.srt`，不包含内部磁盘路径、存储键、私钥或跨租户标识。
- **五个只读生态上下文指针（`context_pointers.py`）**：在直建、分镜建项、桌面建项与嵌入认领入口接受 `tenant_id`、`scope_id`、`matter_id`、`case_id`、`metric_version`；校验格式（失败返回 `422 CONTEXT_POINTER_INVALID`）及 `tenant_id` 匹配（失败返回 `422 ACCOUNT_MISMATCH`）；仅在插入时一次性原样写入。
- **Store 注册声明**：新增 `config/sage-store-registration.workbench.json`，通过 `sage-store-registration-access-v1.schema.json` 与仓库中性化规则校验，复用 `desktop-wb-v1`、`mcp-v1`、`sage-pack-v1`，不含 `publication_ref`。

## 回滚方式

停用 `/delivery-envelope` 与 `/delivery-bundle` 新增路由，保留原有 `/review/bundle` 与 `/review/sagepack` 路径不受影响；上下文指针列为可空 expand-only 字段，可无损回滚。
