# Project Documentation

本页是项目文档入口。读取顺序按任务选择，不要求每次重读全部历史设计。

> 2026-12-26 更新：对外产品身份已由 M2-5（[ADR 0014](adr/0014-seller-surface-debranding-and-tenant-motion-presets.md)）收敛至单一配置源 `config/product-identity.json`（占位：`商品短视频工作台` / `Product Video Workbench`）。历史文档文件名保留不破链。

## Current system

- [Project layout](architecture/project-layout.md)：Agent 项目目录、CRAFT 语义映射、入口和不可破坏的边界。
- [SV-Agent project layout proposal](architecture/sv-agent-project-layout-proposal.md)：记录历史目录重构与 scoped guides 边界。
- [System architecture](architecture/system-overview.md)：当前运行组件、事实边界、数据流和门禁。
- [Sage shell embed integration](architecture/sage-shell-embed-integration.md)：DEC-M2-08/09 受控 HTTPS 嵌入协议（3 个子工作台、一次性零凭据 `matter_ref`、`REM_WEB_FRAME_ANCESTORS` 默认 `'none'` 与语义化主题 token 替换说明）。
- [Capability model](product/capability-model.md)：从商品事实到实验、素材和决策的综合能力图谱。
- [Momcozy insight storyline](product/momcozy-insight-storyline.md)：历史主品牌洞察证据如何由数据和证据逐层形成。
- [Capability comparison](product/capability-comparison.md)：FactFrame、Oumomo、Momcozy 和已取证 Leap 报告的能力对比。
- [Creative Comparison Lab design](product/creative-comparison-lab-design.md)：Variant C 的 production Interface、只读 Projection、门禁、测试与分阶段实施方案。
- [Insight & Performance Decision Brief design](product/insight-performance-projection-design.md)：**已按 `ADR-REC-04` 延后至 M3+**；记录历史选型设计，当前代码仅保留 v1 `CreativeComparisonLab` 与 `safe_projection.py`。
- [Project skill system](product/project-skill-system.md)：从能力图谱蒸馏出的项目级 workflow、SOP、skills 路由、目标与 TODO。
- [Viral replication execution](product/viral-replication-execution.md)：方案 A 的 workflow packs、skill 责任矩阵、ticket 和当前执行台账。
- [Viral replication graph consistency](product/viral-replication-graph-consistency.md)：VR-GRAPH-001 的旧 graph、文件集、ignore 和执行入口一致性审计。
- [Native Agent specification](product/sv-agent-native-agent-spec.md)：任务编排内核的产品边界、artifact chain、状态机、工具与审批契约（附 2026-12-26 视频/多租户/新路由边界补记）。
- [Implementation tickets](product/sv-agent-implementation-tickets.md)：历史 `SV-*` 依赖与验收台账（顶部附 M1–M3 ADR 交付摘要）。
- [UI/UX Taste audit](product/sv-agent-ui-ux-taste-audit.md)：历史三视口审计与 Framed Sheet 方向。
- [Provider settings and access](product/provider-settings.md)：11 个 provider 的密钥界面配置、Fernet 加密、免费只读探活、配置向导、多租户主键 `(tenant_id, provider_key)` 与 Desktop Bearer 鉴权边界。
- [S1–S5 + FAST video pipeline design](product/s1-s6-video-pipeline-design.md)：`S1–S5 + FAST` 六场景（`/s6` 为 `/fast` 前端别名）的步骤、Gate、FactFrame 绑定、点数账本、成片资产库、VOD AIGC 图像与 MPS TTS 接入。
- [Video project failure recovery design](product/video-project-failure-recovery-design.md)：失败步骤重试与非终态驳回的状态机变更、journal 三分支恢复语义、API 契约与人工对账面板（0020 迁移已实施）。
- [Platform visual unification plan](product/platform-visual-unification-plan.md)：**已取代（`superseded`）**；主题已于 M2-9 迁至 `--sage-*` 语义浅/暗 Token，旧粉台改为四阶段退役。
- [Billing reconciliation](product/billing-reconciliation.md)：腾讯云月度产品账单 API、`/billing` 页面与项目级点数账本归因边界（M3-1 / M3-3）。
- [Quality review gate](product/quality-review-gate.md)：成片技术检查、评审包脱敏、人工结论记录。
- [Paid-call guardrails](product/paid-call-guardrails.md)：项目级用量硬顶、单事务预占、`REM_PAID_CALLS_ENABLED` 急停开关与 `REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED` Wave-4 锁。
- [Model routing plan (historical Magpie inventory)](product/model-routing-plan.md)：历史中转站实测结果、主/备模型路由、JSON 模式和 fallback 规则。
- [Model catalog (historical Magpie inventory)](product/magpie-model-catalog.md)：历史模型清单参考（生产运行时 UA 已于 M2-5 外置中性化）。
- [Roadmap](product/roadmap.md)：历史融合路线图（顶部附 M1–M3 进展与人工放行说明）。
- [Development and testing](development/testing.md)：本地、CI、证据链和图谱验证方式。
- [Creative dry-run exporter](development/creative-dry-run.md)：Q2 开闸前零付费干跑彩排 CLI（`tools/creative_dry_run.py`）使用说明与边界（W6-I4）。
- [Web auth local HTTPS guide](development/web-auth-local-https.md)：`__Host-` 网页会话 Cookie 的本地 HTTPS 开发与测试说明（B1）。
- [D-77 acceptance ledger and sign-off governance](governance/acceptance/)：D-77 验收账本模板、四方签认名册模板与受信任私有门禁手册。
- [Production deployment](operations/production-deployment.md)：生产 compose、双源部署拓扑、上传上限、访问边界、只读 smoke、付费验收、备份与回滚 runbook。
- [Launch runbook](operations/launch-runbook.md)：上线运行总手册（部署入口、配置与开关清单、告警规则、故障处理、急停、回滚与备份恢复）。
- [Pre-launch manual checklist](operations/pre-launch-manual-checklist.md)：DNS、TLS、真实 Logto、B1 D13 `sub`/`public_id` 租户对齐、`REM_TRUSTED_PROXY_HOPS`、Ed25519 密钥环、`/ops/` CIDR 与 F1 切换等上线前人工事项清单。
- [Legacy pink console retirement](operations/legacy-pink-console-retirement.md)：旧版粉台四阶段零停机退役、切流/回滚脚本、14 天观察期与空白盘点/签认附件。
- [Media archive upload runbook](operations/media-archive-upload-runbook.md)：商业媒体与 `sites/.../dist/` 清单生成、私有冷备上传与 fail-closed 摘要校验手册。
- [Git history rewrite runbook](operations/git-history-rewrite-runbook.md)：`git-filter-repo` 历史重写瘦身预案（仅文档，严禁自动执行）。
- [SLO and on-call runbook template](operations/slo-oncall-runbook.md)：`DEV-10 P-14` 一页式 SLO、事故分级、值班占位与应急处置速查模板。
- [Leak detection](operations/leak-detection.md)：`tools/ops/check_resource_leaks.py` 短时校验与 24 小时人工浸泡验证步骤。
- [Production architecture](operations/production-architecture.md)：服务器、PostgreSQL、COS、发布、备份与分阶段迁移架构。
- **Web Studio contracts and product specification (W0-2)**: [Product spec](product/studio/product-spec.md)、[OpenAPI 3.1 draft](product/studio/api-contract.openapi.yaml)、[Event stream contract](product/studio/event-stream-contract.md)、[Delivery & points comparison](product/studio/delivery-envelope-comparison.md)、[MCP tools & D-72 comparison](product/studio/mcp-tools-comparison.md)（合成假数据位于 `docs/product/studio/mocks/`）。
- **Web Studio product design and offline prototype (F0)**: [Design index](product/studio/design/README.md)、[Token manifest](product/studio/design/tokens.json)、[Spec gaps](product/studio/design/02-spec-gaps.md)、[Information architecture](product/studio/design/03-information-architecture.md)、[Offline clickable prototype](product/studio/design/prototype/index.html)、[Responsive proposal](product/studio/design/08-responsive-proposal.md)、[Contract issues](product/studio/design/09-contract-issues.md)。
- Scoped Agent guides：进入高风险目录前读取 [SV-Agent domain](../apps/api/app/domain/sv_agent/AGENTS.md)、[migrations](../migrations/AGENTS.md)、[Momcozy asset tools](../tools/momcozy_assets/AGENTS.md)、[Studio frontend](../apps/studio/AGENTS.md) 或 [SV-Agent Web feature](../apps/web/src/features/sv-agent/AGENTS.md)；它们只增加局部规则，根 `AGENTS.md` 仍是全局 authority。

## Domain language and decisions

- [Context map](../CONTEXT-MAP.md)：五个领域上下文及其关系。
- [ADRs](adr/)：难以逆转且存在真实取舍的系统决策。
- [ADR 0006 — Public synthetic CI / private asset validation boundary](adr/0006-separate-public-synthetic-ci-from-private-asset-validation.md)：真实素材不进入托管 runner 的安全决策（含 2026-12-26 偏离记录与纠偏修订）。
- [ADR 0007 — Task runtime and authorization decision](adr/0007-sv-agent-task-runtime-and-authorization.md)：Task/Run、Human Approval、actor、迁移、回滚与恢复边界（含 2026-12-26 修订补记）。
- [ADR 0008 — Video generation runtime](adr/0008-video-generation-runtime.md)：视频异步任务、模型路由、append-only 事件账本与防重复付费边界（注：`POST /api/v1/video-generations` 写入口已于 ADR 0011 退役）。
- [ADR 0009 — Paid submit fencing and reconciliation](adr/0009-paid-submit-fencing-and-reconciliation.md)：执行租约、单事务原子预占、DB 部分唯一索引、严格三桶错误分类与不可变人工对账闭环。
- [ADR 0010 — Default-deny access guard and resource tickets](adr/0010-default-deny-access-guard-and-resource-tickets.md)：默认拒绝 ASGI 鉴权护栏、fail-closed 写令牌、生产文档关闭与短时效资源绑定 HttpOnly 票据。
- [ADR 0011 — Video outbox, bounded worker, and parallel API retirement](adr/0011-video-outbox-bounded-worker-and-parallel-api-retirement.md)：`video_project_outbox_events`、`worker_dead_letters`、Celery 有界重试/超时、`POST /api/v1/video-generations` 退役（`410 Gone`）与对象存储降级观测。
- [ADR 0012 — Multi-tenant data foundation](adr/0012-multi-tenant-data-foundation.md)：`tenants`/`org_units`/`tenant_memberships`、全表租户隔离、`tenant_guard` 与 `0022`–`0024` 迁移。
- [ADR 0013 — Desktop Bearer identity and revocation](adr/0013-desktop-bearer-identity-and-revocation.md)：OIDC RS/ES JWT 验签、令牌吊销、永久注销墓碑与 `0025` 迁移。
- [ADR 0014 — Seller surface debranding and tenant motion presets](adr/0014-seller-surface-debranding-and-tenant-motion-presets.md)：单一产品身份源、路由硬切 `/api/v1/tasks*`、租户动作参考预设表（`0027`）、旧 COS 前缀只读回源与 JIT `≤900s` 签发。
- [ADR 0015 — Execution scope, replay, canonical v2, and separation of duties](adr/0015-execution-scope-replay-canonical-v2-and-separation-of-duties.md)：6 维 `StoreExecutionScope`、`failed` 终态守卫、严格规范化 `strict_v2` 与三权互斥签认（`0028` + `0029`）。
- [ADR 0016 — Points ledger, versioned pricing, and budget attribution](adr/0016-points-ledger-versioned-pricing-and-budget-attribution.md)：可审计点数账本、版本化合成价卡、`¥0.025/点` 熔断、LLM/同步图纳管与 Wave-4 锁（`0030`）。
- [ADR 0017 — Media asset library](adr/0017-media-asset-library.md)：成片资产库 `media_assets`/`asset_renditions`/`media_asset_events`、双层 `sha256` 去重、`/assets` 与 `/embed/assets`（`0031`）。
- [ADR 0018 — Web session auth and CSRF (Accepted)](adr/0018-web-session-auth-and-csrf.md)：AD-1 网页服务端会话、OIDC+PKCE、`__Host-` HttpOnly Cookie、CSRF 与默认关闭 D13 票据适配器（B1 已实施）。
- [ADR 0019 — Dual-surface routing and MCP origin isolation (Accepted)](adr/0019-dual-surface-routing-and-mcp-origin-isolation.md)：AD-2 单套 `/api/v1/*` 双通道策略（B1 已实施）、`/ops/` 真实 IP 隔离与 MCP 独立源隔离（B5 已实施）。
- [ADR 0020 — Unified storyboard, shots, and multi-clip assembly (Proposed)](adr/0020-unified-storyboard-shots-and-multiclip-assembly.md)：AD-3 不可变分镜绑定、独立镜头/版本表、唯一索引扩展与 15s/30s 多镜头合成（W0-2 草案 → B2）。
- [ADR 0021 — Studio API, SSE events, cancel, and direct upload (Proposed)](adr/0021-studio-api-sse-events-cancel-and-direct-upload.md)：AD-4 游标分页卖家接口、PG 单调序号 SSE 续传、幂等取消、直传与租户限流（W0-2 草案 → B3）。
- [ADR 0022 — MCP durable runs and D-72 auth (Proposed)](adr/0022-mcp-durable-runs-and-d72-auth.md)：AD-5 MCP PG 持久化消除 `0032` 脑裂、接真实产线与 D-72 停用位校验（W0-2 草案 → B6）。
- [ADR 0023 — Sell price card, ledger port, and managed credentials (Proposed)](adr/0023-sell-price-card-ledger-port-and-managed-credentials.md)：AD-6 `1 点 = ¥0.1`、版本化售价卡、`PointsLedgerPort`、不合格不扣与平台托管凭据（W0-2 草案 → B4）。
- [ADR 0024 — Artifact envelope projection and sagepack delivery (Accepted)](adr/0024-artifact-envelope-projection-and-sagepack-delivery.md)：AD-7 内部模型保留与对外最小承诺信封投影、五只读上下文指针、`.sagepack` 接线（B5 已实施）。
- [ADR 0025 — Studio frontend app and design system (Proposed)](adr/0025-studio-frontend-app-and-design-system.md)：AD-8 新建 `apps/studio`（Node 22 / React 19 / Tailwind v4）、单一令牌文件与无令牌 Cookie 数据层（W0-2 草案 → F1）。
- [ADR 0027 — Viral replication runtime API (Accepted)](adr/0027-viral-replication-runtime-api.md)：AD-10 爆款复刻运行时 API、防照搬门禁、参考视频 7 天保留期、`sell-provisional-v2` 占位价与 B2 分镜闸门衔接（B7 已实施）。
- [ADR 0028 — Batch variants, multi-aspect-ratio derivation, and tenant quotas (Accepted)](adr/0028-batch-variants-aspect-ratios-and-tenant-quotas.md)：AD-11 批量多版本与共享产物单 Owner 记账、一键多尺寸派生、预扣层统一租户配额与公平调度（B8 已实施）。
- [ADR 0029 — Avatar licensing and multilingual dubbing (Accepted)](adr/0029-avatar-licensing-and-multilingual-dubbing.md)：AD-12 数字人肖像/声音授权体系、行业字段预留、只追加已确认卖点译文、按地区 AI 标识与 `sell-provisional-v3`（B9 已实施）。
- Roadmap reserved ADRs: `0026`（AD-9 → F5），详见 [产品规格](product/studio/product-spec.md)。
- [Implemented decisions](decisions/)：P0/P1/P2 已实施合同与回归边界，保留原日期。

## Research and evidence

- [Oumomo evidence index](research/oumomo/evidence-index.md)：研究设计、长期知识、机器台账和报告入口。
- [LeapAI public report evidence](research/leap/public-report-evidence.md)：2026-08-21 至 2026-08-27 Momcozy 德国跨平台表现、Top 10 内容方向、方法限制和 FactFrame 映射。
- [Video model selection (historical research)](research/sv-agent-video-model-selection.md)：历史 TokenHub/VOD 安全清点、视频模型场景路由、成本与合规边界。
- `outputs/oumomo-reverse-engineering/`：小体积净室文本台账、hash、scorecard、SOP 与报告（其中 `evidence/fixtures/pulse-mix.png` 按 `ADR 0006` 修订解除跟踪迁至私有冷备）。
- `outputs/momcozy-content-assets/`、`outputs/kleanpal-pro-replication/`、`outputs/other_img/`、`outputs/pink-console-server-patches/`：按 `ADR 0006` 2026-12-26 修订迁出 Git 跟踪至版本化私有对象存储，仓内仅保留脱敏清单（详见 [上传手册](operations/media-archive-upload-runbook.md)）。

## Reports and presentations

- [Momcozy × FactFrame 综合能力融合方案](reports/momcozy-capability-fusion.html)：历史能力融合方案单页展示。
- [Viral replication plan](reports/viral-replication-plan.html)：爆款复刻方法与执行界面的历史展示页；执行权威仍以 living docs、tickets、Skills 和测试为准。

## Historical material

- [Implementation plans](archive/implementation-plans/)：已执行或被门禁停止的历史计划，不代表当前 TODO。
- [2026-09-23 Scheme A methodology bundle](archive/methodology-bundles/2026-09-23-scheme-a/)：保留原内部相对链接的历史方法包，不代表当前运行能力。

## Authority order

发生冲突时按以下顺序判断：

1. 源码、PostgreSQL schema/migration 与自动化测试；
2. current architecture/product docs 与 ADR；
3. 已实施 decision contracts；
4. 带日期和证据等级的 research findings；
5. archived implementation plans。

`.ua/knowledge-graph.json` 只提供导航。它不能覆盖以上事实源，也不能把旧文档中的声明升级为当前能力。
`reports/viral-replication-plan.html` 是方案展示文档；执行权威仍以本页、living docs、skills 和测试为准。
