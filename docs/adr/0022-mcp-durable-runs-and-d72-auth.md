# ADR 0022：MCP 运行持久化、真实生产线接入与 D-72 鉴权（AD-5）

- 状态：`Proposed`（W0-2 草案，待 B6 设计闸门实施后更新为 `Accepted`）
- 日期：2026-12-27
- 会话与归属：W0-2（草案）→ B6（实施）
- 关联决策：[ADR 0009](0009-paid-submit-fencing-and-reconciliation.md)、[ADR 0013](0013-desktop-bearer-identity-and-revocation.md)、[ADR 0016](0016-points-ledger-versioned-pricing-and-budget-attribution.md)、[ADR 0023](0023-sell-price-card-ledger-port-and-managed-credentials.md)、[ADR 0024](0024-artifact-envelope-projection-and-sagepack-delivery.md)

## 背景

现状核实（W0-1 `verification-ledger.md` G4 动态确认）表明：① `McpEdgeStore` 将文件、报价、运行、申诉保存在进程内存中，重启即丢；② 迁移 `0032` 虽将 24 小时幂等响应缓存表 `mcp_idempotency_records` 落入 PostgreSQL，但与内存态运行实体发生**跨进程脑裂**（重启后重放 `sage_run` 返回 `200 queued`，而 `sage_get_run` / `sage_accept` 返回 `404 RUN_NOT_FOUND`）；③ `sage_run` 不创建真实 `VideoProject`、不派发任务、不扣点；④ `sage_balance` 硬编码返回 `1000`；⑤ `api/routes/mcp.py` 依赖静态 `REM_MCP_API_KEY_MAP` 比对，不能按人停用，也不符合灵魂仓 `D-72` 与 `D-86` #9 要求。

## 决定

1. **彻底消除进程内存业务态与 `0032` 脑裂**：新增 PostgreSQL 持久化表承载 MCP 文件、冻结报价、运行与申诉记录，复用既有 `mcp_idempotency_records` 表（不重复建表），并与运行创建、报价核销、`VideoProject` 创建置于同一事务边界（或具备明确补偿与对账）。
2. **接通真实生产线与交付物**：`sage_run` 通过 B2/B3 应用层接口创建真实 `VideoProject` 并派发任务；`sage_quote` 与 `sage_balance` 读 B4 版本化售价卡与 `PointsLedgerPort`；运行完成后通过 B5 输出不可变 `ArtifactEnvelope` 与 `.sagepack` 签名交付包短时下载地址（不返回对象存储原始地址）。
3. **按灵魂仓 `D-72` 与 `D-86` #9 重做鉴权**：抽 `McpAuthenticator` 端口，支持桌面 Logto Bearer、用户 Bearer 派生的 15 分钟受限无头执行器凭据，以及绑创建者与用途标签的 Store API Key（每次请求校验停用位以支持即时撤销）。开发期以假 Store 密钥登记服务验证；生产环境**硬性禁止**启用静态 `REM_MCP_API_KEY_MAP`。
4. **统一审计事件与限流**：每次 MCP 调用写入统一审计事件（`actor`、`credential_path`、`credential_id`、`account`、`tenant`、`purpose`、`action`、`result`、`request_id`、`time`），严禁记录密钥原文；按凭据与租户限流。
5. **工具范围收敛（对照 `sage-mcp-tools-v1` 1.4）**：实现视频相关的 9 个启用工具（`sage_search`、`sage_describe`、`sage_upload`、`sage_quote`、`sage_run`、`sage_get_run`、`sage_accept`、`sage_appeal`、`sage_balance`）；`sage_provide_input` 为契约定义的空桩，保持默认从 `tools/list` 隐藏且严禁宣传可用；**`sage_ad_diagnosis` 与视频业务无关，本仓不实现**（返回契约规定的不支持错误）。
6. **工作流目录与 Sanbao 预留 slug 对齐**：在 B6 设计闸门明确既有 8 项 `WORKFLOW_CATALOG` slug 与 Sanbao 预留 `storyboard`（`product-storyboard`）/`viral-remake`（`viral-video-replication`）的映射关系，其中 `viral-remake` 在 B7 实装前保持不可运行/筹备状态。
7. **生态上下文带入**：通过 B5 提供的应用层入口原样传入并保存五个只读生态上下文指针。

## 比较过的方案

- **方案 A：仅给 `McpEdgeStore` 加 Redis 持久化**：无法与 PG `mcp_idempotency_records`、`video_projects`、`points_ledger_entries` 构成单事务一致性，仍可能脑裂，否决。
- **方案 B：保留生产环境静态 `REM_MCP_API_KEY_MAP` 仅补日志**：违背 `D-72` 即时撤销与自然人追责硬需求，否决。
- **方案 C（采用）：全量 PG 事务化持久化 + `D-72` 停用位校验 + 复用真实产线与账本端口**。

## 后果

- 进程重启后运行、报价、验收与幂等重放完全一致；消除 `0032` 缓存脑裂。
- Store 网关真实联调（以及设备码签发流程本身）属外部依赖，列为上线前事项，不阻塞 B6 开发与验证。

## 回滚方式

停用 MCP 独立源入口或通过配置回切只读/维护态；`0032` 既有幂等表结构保持不变，新增 MCP 运行表为 expand-only，不影响网页端与桌面端主流程。
