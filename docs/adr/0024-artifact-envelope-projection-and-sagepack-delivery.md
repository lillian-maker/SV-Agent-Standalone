# ADR 0024：产物信封最小投影、签名交付包与生态上下文（AD-7）

- 状态：`Proposed`（W0-2 草案，待 B5 实施后更新为 `Accepted`）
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

## 回滚方式

停用 `/delivery-envelope` 与 `/delivery-bundle` 新增路由，保留原有 `/review/bundle` 与 `/review/sagepack` 路径不受影响；上下文指针列为可空 expand-only 字段，可无损回滚。
