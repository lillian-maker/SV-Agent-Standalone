# Project Documentation

本页是项目文档入口。读取顺序按任务选择，不要求每次重读全部历史设计。

## Current system

- [Project layout](architecture/project-layout.md)：Agent 项目目录、CRAFT 语义映射、入口和不可破坏的边界。
- [SV-Agent project layout proposal](architecture/sv-agent-project-layout-proposal.md)：记录已实施的 application/Web locality、scoped guides、导航清理，以及剩余条件式目录门和回滚边界。
- [System architecture](architecture/system-overview.md)：当前运行组件、事实边界、数据流和未来门禁。
- [Sage shell embed integration](architecture/sage-shell-embed-integration.md)：DEC-M2-08/09 受控 HTTPS 嵌入协议（3 个子工作台、一次性零凭据 `matter_ref`、`REM_WEB_FRAME_ANCESTORS` 默认 `'none'` 与语义化主题 token 替换说明）。
- [Capability model](product/capability-model.md)：从商品事实到实验、素材和决策的综合能力图谱。
- [Momcozy insight storyline](product/momcozy-insight-storyline.md)：主品牌洞察如何由数据和证据逐层形成。
- [Capability comparison](product/capability-comparison.md)：FactFrame、Oumomo、Momcozy 和已取证 Leap 报告的能力对比。
- [Creative Comparison Lab design](product/creative-comparison-lab-design.md)：Variant C 的 production Interface、只读 Projection、门禁、测试与分阶段实施方案。
- [Insight & Performance Decision Brief design](product/insight-performance-projection-design.md)：选定的 compare-bound 洞察形态、主体绑定、缺失值、离线审核包、权限与回滚方案。
- [Project skill system](product/project-skill-system.md)：从能力图谱蒸馏出的项目级 workflow、SOP、skills 路由、目标与 TODO。
- [Viral replication execution](product/viral-replication-execution.md)：方案 A 的 workflow packs、skill 责任矩阵、ticket 和当前执行台账。
- [Viral replication graph consistency](product/viral-replication-graph-consistency.md)：VR-GRAPH-001 的旧 graph、文件集、ignore 和执行入口一致性审计。
- [SV-Agent Native Agent specification](product/sv-agent-native-agent-spec.md)：爆款复刻 Native Agent 的产品边界、模块、artifact chain、状态机、工具与审批契约。
- [SV-Agent implementation tickets](product/sv-agent-implementation-tickets.md)：SV-Agent 分阶段依赖、验收标准、批准门与当前 SV-104A/B、SV-105、SV-201 至 SV-205 本地实现状态。
- [SV-Agent UI/UX Taste audit](product/sv-agent-ui-ux-taste-audit.md)：基于真实浏览器三档视口与 Taste App Screen 规则的现状审计、Framed Sheet 方向、优先级和分批验收标准。
- [Provider settings and open access](product/provider-settings.md)：11 个 provider 的密钥界面配置、Fernet 加密、腾讯云 MPS/VOD AIGC 凭据格式、解析顺序、可选写入令牌与无登录部署边界。
- [S1-S6 video pipeline design](product/s1-s6-video-pipeline-design.md)：六个创作场景的步骤、Gate、数据形状、provider 端口、VOD AIGC 图像与 MPS TTS 接入、分阶段实施与当前阻塞。
- [Video project failure recovery design](product/video-project-failure-recovery-design.md)：失败步骤重试与非终态驳回的状态机变更、journal 三分支恢复语义、API 契约与人工对账面板（含 0020 迁移与不可变对账记录，已于 2026-12-25 实施）。
- [Platform visual unification plan](product/platform-visual-unification-plan.md)：粉色控制台与 SV-Agent 工作台的统一方向、共享 token 层、组件对齐清单与分阶段实施（Phase A-C 已于 2026-11-10 实施上线）。
- [Billing reconciliation](product/billing-reconciliation.md)：腾讯云月度产品账单 API、CAM 财务只读权限、`/billing` 页面，以及“账单不等于项目级归因”的边界。
- [Quality review gate](product/quality-review-gate.md)：成片技术检查、评审包、人工结论记录和当前真实场景评审结果。
- [Paid-call guardrails](product/paid-call-guardrails.md)：项目级图像/视频/TTS/付费提交上限、提交前 fail closed、用量查询与前端面板。
- [Magpie model routing plan](product/model-routing-plan.md)：`tokenhub` 与 `vod` 的实测结果、每个 LLM 调用点的主/备模型、JSON 模式和 fallback 规则。
- [Magpie model catalog](product/magpie-model-catalog.md)：两个中转站 `/v1/models` 返回的完整模型清单，按文本、视觉、视频、图像、语音、向量和 3D 分类。
- [Roadmap](product/roadmap.md)：已实现能力、当前 gap、批准门和推荐顺序。
- [Development and testing](development/testing.md)：本地、CI、证据链和图谱验证方式。
- [Production deployment](operations/production-deployment.md)：生产 compose、访问边界、只读 smoke、付费验收和回滚 runbook。
- [SLO and on-call runbook template](operations/slo-oncall-runbook.md)：`DEV-10 P-14` 一页式 SLO、事故分级、值班占位与应急处置速查模板。
- [Production architecture](operations/production-architecture.md)：服务器、PostgreSQL、COS、发布、备份与分阶段迁移的目标架构。
- Scoped Agent guides：进入高风险目录前读取 [SV-Agent domain](../apps/api/app/domain/sv_agent/AGENTS.md)、[migrations](../migrations/AGENTS.md)、[Momcozy asset tools](../tools/momcozy_assets/AGENTS.md) 或 [SV-Agent Web feature](../apps/web/src/features/sv-agent/AGENTS.md)；它们只增加局部规则，根 `AGENTS.md` 仍是全局 authority。

## Domain language and decisions

- [Context map](../CONTEXT-MAP.md)：五个领域上下文及其关系。
- [ADRs](adr/)：难以逆转且存在真实取舍的系统决策。
- [Public synthetic CI / private asset validation boundary](adr/0006-separate-public-synthetic-ci-from-private-asset-validation.md)：真实素材不进入公开 runner 的长期安全决策。
- [SV-Agent Task runtime and authorization decision](adr/0007-sv-agent-task-runtime-and-authorization.md)：已接受的 Task/Run、Human Approval、actor、迁移、回滚与恢复边界；SV-101 领域内核、SV-102 本地持久化/事实回放、SV-103 内部只读工具审计、SV-104A/B 纯规划/评估契约、SV-105 纯独立审查、SV-201 只读 Task Inbox、SV-202 浏览器本地 New Task brief、SV-203 只读 Mission Control、SV-204 只读 Evidence and Artifact workspace 与 SV-205 只读 Approval and Replay workspace 已实现，持久化执行、公开写入与授权运行时仍关闭。
- [Video generation runtime](adr/0008-video-generation-runtime.md)：已接受的 TokenHub 视频异步任务、五模型路由、append-only 事件账本、受控媒体接收与 submit_attempted 防重复付费边界（注：`POST /api/v1/video-generations` 写入口与 `generate_video` 任务已于 ADR 0011 退役，仅保留只读历史查询）。
- [Paid submit fencing and reconciliation](adr/0009-paid-submit-fencing-and-reconciliation.md)：M1-3 资金防线决策，涵盖执行租约、单事务原子预占、DB 部分唯一索引、严格三桶错误分类、预算 `0` 禁止、不可变人工对账闭环与路由参数加固。
- [Default-deny access guard and resource tickets](adr/0010-default-deny-access-guard-and-resource-tickets.md)：默认拒绝 ASGI 鉴权护栏、fail-closed 写令牌、生产文档关闭、短时效资源绑定 HttpOnly 票据与 M2 Bearer 替换边界。
- [Video outbox, bounded worker, and parallel API retirement](adr/0011-video-outbox-bounded-worker-and-parallel-api-retirement.md)：M1-4 任务可靠性决策，涵盖 `video_project_outbox_events`、`worker_dead_letters`、Celery 有界重试/超时/可见性超时、长轮询短任务重新入队、`POST /api/v1/video-generations` 退役（`410 Gone`）与对象存储 `local_only_degraded` 降级观测。
- [Media asset library](adr/0017-media-asset-library.md)：M3-2 成片资产库决策，涵盖 `media_assets`、`asset_renditions`、`media_asset_events`、双层 `sha256` 去重、版权权限分层、复用回源、独立回填 CLI、`/assets` 与 `/embed/assets`。
- [Implemented decisions](decisions/)：P0/P1/P2 已实施合同与回归边界，保留原日期。

## Research and evidence

- [Oumomo evidence index](research/oumomo/evidence-index.md)：研究设计、长期知识、机器台账和报告入口。
- [LeapAI public report evidence](research/leap/public-report-evidence.md)：2026-08-21 至 2026-08-27 Momcozy 德国跨平台表现、Top 10 内容方向、方法限制和 FactFrame 映射。
- [SV-Agent video model selection](research/sv-agent-video-model-selection.md)：Magpie 本地 TokenHub/VOD 安全清点、视频模型场景路由、成本与合规边界、Provider 适配方案和付费 smoke gate。
- `outputs/oumomo-reverse-engineering/`：原始 ledger、hash、scorecard、SOP、报告和媒体证据。
- `outputs/momcozy-content-assets/`：商业素材库（2026-12-05 起随本私有仓跟踪；公开 CI 仍只用合成 fixtures，ADR 0006）。
- `outputs/kleanpal-pro-replication/2026-10-04-us-white/`：首个端到端病毒机制复刻案例（已随仓跟踪，入口为其 `CASE-INDEX.md`）；本地筛查研究，不构成权利、商业、平台或发布结论，热度未获证实，不得声称爆款。

## Reports and presentations

- [Momcozy × FactFrame 综合能力融合方案](reports/momcozy-capability-fusion.html)：能力融合方案的单页展示。
- [Viral replication plan](reports/viral-replication-plan.html)：爆款复刻方法与执行界面的历史展示页；执行权威仍以 living docs、tickets、Skills 和测试为准。
- KleanPal Pro 复刻案例简报（本地 ignored）：`outputs/kleanpal-pro-replication/2026-10-04-us-white/report/kleanpal-case-brief.html`。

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
