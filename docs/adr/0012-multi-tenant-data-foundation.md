# ADR 0012：多租户数据底座、无默认回退与存量回填方案

- 状态：已接受并实施（M2-2，`TODO-P0-01` / `PROD-008` / `TECH-004`）
- 日期：2026-12-26
- 关联决策：[ADR 0002](0002-business-facts-remain-postgresql-authoritative.md)、[ADR 0007](0007-sv-agent-task-runtime-and-authorization.md)、[ADR 0010](0010-default-deny-access-guard-and-resource-tickets.md)、[ADR 0011](0011-video-outbox-bounded-worker-and-parallel-api-retirement.md)

## 背景

在 M1 结束时，SV-Agent 的 34 张业务表处于单租户模型，存在以下上线阻断风险：

1. 业务主键、幂等键与凭证表（`provider_credentials`）缺少 `tenant_id` 边界，无法安全承载多租户数据与独立 API Key。
2. 媒体存储路径仅以 `{project_id}/...` 组织，缺乏租户目录隔离；资源票据（`v1`）签名未绑定 `tenant_id`。
3. Celery Worker 任务和 Outbox 派发未携带并校验租户上下文，存在跨租户状态推进风险。
4. 存量部署含有受 `BEFORE UPDATE/DELETE` 不可变/守卫触发器保护的根表（`sv_tasks`、`sv_command_receipts`、`worker_dead_letters`），直接执行 `UPDATE` 回填会被触发器拦截。
5. M2-3 需要接入 OIDC Bearer、`X-Billing-Account` 与完整账号上下文解析，必须先在 M2-2 建立与灵魂仓契约兼容的三张治理表与唯一入口。

## 决策

### 1. 三张治理表（对齐灵魂仓 `sage-identity-provisioning-v1`）

新增治理表 `tenants`、`org_units`、`tenant_memberships`（不创建用户注册/登录/密码表）：

- `tenants`：`id UUID PK`、`kind IN ('personal','organization')`、`name`、`status IN ('active','suspended','archived')`、`billing_account_id UUID NULL`（附部分唯一索引 `uq_tenants_billing_account_id WHERE billing_account_id IS NOT NULL`，为 M2-3 `X-Billing-Account` 映射预留）。
- `org_units`：最小组织树，含 `(tenant_id, id)` 唯一约束及同租户自引用父节点复合外键 `fk_org_units_tenant_parent`（`ON DELETE RESTRICT`），禁止自环。
- `tenant_memberships`：`(tenant_id, user_id)` 唯一，绑定外部 `user_id`、`role IN ('owner','admin','member','billing_admin')`、`status IN ('active','disabled','revoked')` 及同租户可选 `org_unit_id` 外键。

数据库总表数为 **38 张**（3 张治理表 + 34 张业务表 + `alembic_version`）。

### 2. 34 张业务表归属矩阵

#### 直接挂载 `tenant_id NOT NULL` + `FK tenants.id ON DELETE RESTRICT` 的 10 张根/直属业务表

| 表名 | 归属方式 | 约束变更 |
| --- | --- | --- |
| `product_sources` | 直接 `tenant_id` | 唯一索引升级为 `uq_product_sources_tenant_schema_org_url` |
| `jobs` | 直接 `tenant_id` | 唯一约束升级为 `uq_job_tenant_idempotency` |
| `outbox_events` | 直接 `tenant_id`（回填自 `jobs`） | 增加 `(tenant_id, ...)` 索引 |
| `provider_credentials` | 直接 `tenant_id` | 主键升级为 `pk_provider_credentials (tenant_id, provider_key)` |
| `video_projects` | 直接 `tenant_id` | 增加 `(tenant_id, ...)` 索引 |
| `video_project_outbox_events` | 直接 `tenant_id`（回填自 `video_projects`） | 增加 `(tenant_id, ...)` 索引 |
| `worker_dead_letters` | 直接 `tenant_id`（回填自关联实体） | 保留 `trg_wdl_immutable` 触发器 |
| `video_generations` | 直接 `tenant_id` | 唯一约束升级为 `uq_video_generations_tenant_idempotency` |
| `sv_tasks` | 直接 `tenant_id` | 保留 `trg_sv_tasks_guard` 触发器 |
| `sv_command_receipts` | 直接 `tenant_id`（回填自 `sv_tasks`） | 唯一约束升级为 `uq_sv_command_receipts_tenant_scope_key`；保留 `trg_sv_command_receipts_immutable` |

此外，`sv_runtime_lineage_links` 的唯一索引 `uq_sv_runtime_lineage_verified_link` 前置 `task_id` 以避免跨任务/跨租户碰撞。

#### 通过 `RESTRICT` 外键链继承归属的 24 张子表

- 商品与脚本域（8 张）：`product_snapshots`、`product_facts`、`import_attempts`、`script_generations`、`script_versions`、`storyboard_versions`、`storyboard_approval_events`、`job_events`。
- 视频域（5 张）：`video_generation_events`、`video_project_assets`、`video_project_events`、`video_project_submit_attempts`、`video_project_reconciliations`。
- SV-Agent 运行时域（11 张）：`sv_task_revisions`、`sv_task_events`、`sv_runs`、`sv_run_plans`、`sv_artifacts`、`sv_tool_runs`、`sv_tool_run_events`、`sv_tool_job_links`、`sv_approval_requests`、`sv_decision_events`、`sv_runtime_lineage_links`。

### 3. 三步 expand / backfill / contract 迁移与 PG 17 触发器锁依据

1. `0022_tenant_foundation_expand`：创建 3 张治理表，为 10 张直属业务表添加可空 `tenant_id` 列。
2. `0023_tenant_backfill_legacy`：调用 `tools/ops/backfill_legacy_tenant.py` 同一幂等核心函数。
   - **空库零伪造**：无任何存量数据时不插入任何租户行。
   - **显式目标租户优先**：读取 `REM_LEGACY_TENANT_ID`（记录 `tenant_id_source = "explicit_config"`）；仅在未设置时才在回填/迁移路径内使用固定兼容 UUID `00000000-0000-4000-8000-000000000001`（记录 `tenant_id_source = "fixed_fallback"` 并打印 `WARNING` 日志）。**生产运维 SOP 强制要求显式设置 `REM_LEGACY_TENANT_ID`。**
   - **受保护根表原子触发器切换**：仅在回填事务内对 `sv_tasks`（`trg_sv_tasks_guard`）、`sv_command_receipts`（`trg_sv_command_receipts_immutable`）、`worker_dead_letters`（`trg_wdl_immutable`）执行 `ALTER TABLE ... DISABLE TRIGGER` -> 回填 `WHERE tenant_id IS NULL` -> `ALTER TABLE ... ENABLE TRIGGER`。
   - **PostgreSQL 锁依据**：依据 PostgreSQL 17 Documentation，SQL Commands `ALTER TABLE` 与 Chapter 13.3 *Explicit Locking*（Table 13.2），`ALTER TABLE ... DISABLE TRIGGER` 与 `ENABLE TRIGGER` 在当前事务内持有 `SHARE ROW EXCLUSIVE` 表锁直至提交或回滚；并发 DML 会被阻塞且无法观测到禁用态；事务中途失败回滚时，`pg_trigger.tgenabled` 的目录变更随事务一并回滚，触发器保持启用状态（`'O'`）。
3. `0024_tenant_constraints_contract`：将 10 张表的 `tenant_id` 收敛为 `NOT NULL`、添加 `ON DELETE RESTRICT` 外键与租户作用域唯一约束/主键。

运维 CLI `python -m tools.ops.backfill_legacy_tenant` 提供 `--dry-run`（输出各表行计数、NULL 数、非租户字段 SHA-256 摘要及 `tenant_id_source`）与 `--execute --tenant-id <uuid>`。

### 4. 零默认租户回退、结构护栏与 `v2` 资源票据

- **禁止默认回退**：固定 UUID `00000000-0000-4000-8000-000000000001` **严禁**出现在 `apps/api/app/` 任何请求或 Worker 运行时代码中；仅允许存在于 `tools/ops/backfill_legacy_tenant.py` 与 `migrations/versions/0023_tenant_backfill_legacy.py`（以及测试与文档）。
- **请求侧唯一入口**：`resolve_account_context`（`app/application/account_context.py`）接收 `AuthenticatedPrincipal` 并绑定 `AccountContext`；缺失映射一律返回 `400 ACCOUNT_CONTEXT_REQUIRED`，生产环境启动缺少 `REM_ACCESS_TOKEN_TENANT_ID` 或 `REM_ACCESS_TOKEN_TENANT_MAP` 时直接拒绝启动。
- **ORM 全局护栏**：`app/adapters/db/tenant_guard.py` 通过 `ContextVar`（默认 `None`）、`session.info["tenant_id"]`、`before_flush` 与 `do_orm_execute` 强制校验所有直属业务表访问；仅 Outbox reconciler 轮询显式传递 `SYSTEM_QUERY_EXECUTION_OPTION`。
- **Worker 守卫**：`import_product`、`generate_script`、`run_video_project_step` 在入口清空 `ContextVar`、校验 `tenant_id` 合法性并与落库实体属主比对；不匹配时零外部调用、不推进业务状态，并在真实属主租户下写入 `TENANT_CONTEXT_MISMATCH` 死信。`reconciler retry-dead-letter` 运维命令强制要求 `--tenant-id <uuid>`。
- **存储路径隔离**：新写入位于 `tenants/{tenant_id}/{project_id}/...` 与 `tenants/{tenant_id}/motion-references/...`；读取侧通过 `validate_project_storage_path` 严格限制边界（兼容在 DB 属主校验通过后只读历史 `{project_id}/...` 路径）。
- **资源票据升级为 `v2`**：格式为 `v2.{exp}.{nonce}.{tenant_id}.{path_digest}.{sig}`，HMAC 域分隔符为 `b"sv-agent:resource-ticket:v2"`。旧 `v1` 票据因 TTL 仅 120 秒直接拒收（`401 RESOURCE_TICKET_INVALID`）。前端 Cookie 名称 `sv_rt_<hash>` 与签发响应结构不变，现有下载与预览流程零改动兼容。

### 5. 与 M2-3 的接口边界

- M2-2 提供 `AuthenticatedPrincipal`、`AccountContext`、`resolve_account_context`、`get_account_context`、`tenants.billing_account_id`（可空部分唯一索引）与 `tenant_memberships`。
- M2-3 负责 OIDC Bearer 验签、完整切换至 `X-Billing-Account`、scope 拆分、会话吊销与删除墓碑。

## 后果

- 跨租户读写与列表查询统一返回与随机不存在 UUID 一致的 `404`，避免存在性探测。
- CI 与生产部署必须显式配置 `REM_ACCESS_TOKEN_TENANT_ID`（或 `REM_ACCESS_TOKEN_TENANT_MAP`），升级存量库前必须显式配置 `REM_LEGACY_TENANT_ID`。
