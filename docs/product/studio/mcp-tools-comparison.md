# MCP 工具逐项对照表与 D-72 鉴权原文摘录

> 会话：`W0-2` · 灵魂仓契约基线：`Sage-Native-soul @ 04204b9a39e9e3765475455989b1aaaade283d67`（Epoch `1.4`，只读）
> 权威来源：`docs/contracts/registries/sage-mcp-tools-v1.json`（253 行）、`docs/contracts/schemas/sage-mcp-tools-v1.schema.json`（139 行）
> 仓内实现：`apps/api/app/adapters/mcp/{registry.py,service.py,store.py,workflows.py}`、`apps/api/app/api/routes/mcp.py`
> 关联决策：[ADR 0022](../../adr/0022-mcp-durable-runs-and-d72-auth.md)

---

## 一、全局传输与鉴权差异

| 项 | 灵魂仓 `sage-mcp-tools-v1.json`（L1-L14） | 仓内现状（`routes/mcp.py` / `store.py` / `service.py`） | B6 改造要求 |
| --- | --- | --- | --- |
| 协议与端点 | `jsonrpc-2.0`、`POST /mcp/v1` | 已对齐（另支持 `OPTIONS` 与尾斜杠），**但当前 Nginx 将其挂在与网页相同的源下** | B5 移至独立源并拒浏览器 `Origin` 预检 |
| 鉴权机制 | `store-mcp-api-key`、`required_scope: "store.mcp"` + `D-72` 即时撤销 | `routes/mcp.py:53-114` 使用静态 `REM_MCP_API_KEY_MAP` 环境变量比对，不支持按人停用 | 改走 `McpAuthenticator`（支持桌面 Bearer / 15m 派生凭据 / Store Key 停用位校验）；生产禁静态表 |
| 工具总数 | 登记 **11** 个、启用 **10** 个、空桩 **1** 个（`sage_provide_input` 默认隐藏） | `registry.py:8-12` 与契约文档逐字镜像一致，默认隐藏空桩 | 维持 `tools/list` 隐藏空桩；`sage_ad_diagnosis` 本仓不实现（返回契约规定错误） |
| 持久性 | `sage_run` 24 小时幂等窗口（L121） | **`store.py:76-84` 仍为进程内存字典**；`0032` 仅落库 `mcp_idempotency_records`，重启后出现 **404 vs `200 queued` 脑裂**（W0-1 G4 动态确认） | 全部文件/报价/运行/申诉落 PostgreSQL，与 `0032` 幂等表同事务提交 |
| 错误包络 | `jsonrpc-2.0`（`code`/`message`/`data`，`tool_error_passthrough: true`） | `service.py:63-80` 返回 `{code, message, data: {sage_code, http_status, tool_error?}}` | B6 核对 `sage_code` 与 Soul 131 错误码及 RFC 9457 的一一映射表 |

---

## 二、11 个 MCP 工具逐项对照表

| # | 工具名（注册表行号） | 只读 / 幂等 | 入参差异（契约 vs 仓内 `service.py`） | 出参差异（契约 vs 仓内） | 错误码 / 鉴权差异 | 本仓处置结论 |
| ---: | --- | :---: | --- | --- | --- | :---: |
| 1 | `sage_search`（L16-L38） | 只读 / 幂等 | 契约有 `query`、`scene`、`include_market`、`lang`；仓内 `service.py:251-273` **忽略 `include_market`** | 契约要求返回编号/名称/结果单位/单价/状态/是否可用；仓内 `workflows.py` 仅 8 项硬编码价（5–15 点），**缺 `storyboard`、`viral-remake`** | 均需 `store.mcp`；无差异 | **实现（B4 切售价卡，B6 补 `storyboard` 映射）** |
| 2 | `sage_describe`（L39-L59） | 只读 / 幂等 | 必填 `workflow`，可选 `lang`；仓内 `service.py:275-294` **忽略 `lang`**，仅返中文 | 返回 `WORKFLOW_BY_SLUG` 字典 | 缺参 `-32602` / `INPUT_INVALID`；未知 `-32004` / `WORKFLOW_NOT_FOUND` | **实现（B6 补英文描述与实时价卡字段）** |
| 3 | `sage_upload`（L60-L81） | 写 / 非幂等 | 必填 `filename`、`content_base64`，可选 `purpose`（`input`/`appeal`）；尺寸限制一致（输入 `< 20 MB`、申诉 `<= 5 MB`），校验 PNG/JPEG/WEBP 魔数 | **重大缺陷**：`service.py:296-381`（`L327` 解码 `raw` 后未持久化原始字节），仅存元数据到内存；未接入对象存储 | 超限 `-32013` / `desktop-request-too-large`（413）；类型不符 `-32602` | **实现（B6 复用 B3 直传与媒体安全/对象存储）** |
| 4 | `sage_quote`（L82-L103） | 写 / 非幂等 | 必填 `workflow`、`inputs`，可选 `file_ids`（1–20）；仓内未强制 `file_ids` 最小为 1（允许空） | 契约要求“超出单次上限时返回网页确认链接”；仓内 `service.py:383-448` **未生成确认链接**且 `estimated_credits` 硬编码取 `workflows.py` | 未知工作流/文件 `-32004`；未接入 B4 售价卡与真实上限校验 | **实现（B6 接 B4 售价卡与超上限确认链接）** |
| 5 | `sage_run`（L104-L125） | 写（长任务）/ 24h 幂等 | 必填 `quote_id`、`idempotency_key`；仓内限制长度 64 字符 / 255 字节 | **重大缺陷**：仓内 `service.py:450-675`（PG 分支 `_tool_run_pg` 位于 `L550-L675`）**不校报价过期、不校余额、不创建 `VideoProject`、不派发任务、不记账**，重启后与 `0032` 幂等表脑裂 | 幂等冲突 `-32009` / `IDEMPOTENCY_CONFLICT`；缺报价 `-32004` / `QUOTE_NOT_FOUND` | **实现（B6 接真实生产线、PG 事务与 B5 上下文）** |
| 6 | `sage_provide_input`（L126-L147） | 写 / 非幂等（**空桩**） | 必填 `run_id`、`answers` | 契约明确 `stub: true`、`hidden_from_default_tools_list: true`；仓内恒返错误 | `-32000` / `tool_error="INPUT_NOT_NEEDED"`（409） | **空桩，保持隐藏，禁止宣传可用** |
| 7 | `sage_get_run`（L148-L167） | 只读 / 幂等 | 必填 `run_id` | 契约要求返回状态、交付物、实际扣点、申诉截止时间；仓内 `service.py:677-698` 读内存丢失导致重启即 `404`，无真实信封与签名包地址 | `-32004` / `RUN_NOT_FOUND`（404） | **实现（B6 读 PG 与真实项目状态 + B5 交付短链）** |
| 8 | `sage_accept`（L168-L187） | 写 / 非幂等 | 必填 `run_id` | 仓内 `service.py:700-738` 内存态置 `accepted=True`，**未联动账本结算与审计事件**；含“发起人不得自验”校验（`INDEPENDENT_RECIPIENT_REQUIRED`） | `APPEAL_OPEN` / `INDEPENDENT_RECIPIENT_REQUIRED` / `RUN_NOT_FOUND` | **实现（B6 落库并联动结算与审计）** |
| 9 | `sage_appeal`（L188-L211） | 写 / 非幂等 | 必填 `run_id`、`reason`，可选 `units`/`item`/`file_ids`（≤5 张且单张 ≤5 MB） | 仓内 `service.py:740-829` 内存态建 `StoredAppeal`（7 天申诉期 `store.py:12`，`APPEAL_WINDOW = timedelta(days=7)`），未落库、未关联账本冻结 | `APPEAL_EXISTS` / `APPEAL_DECIDED` / `APPEAL_WINDOW_CLOSED` | **实现（B6 落库并明确申诉期点数冻结状态）** |
| 10 | `sage_balance`（L212-L229） | 只读 / 幂等 | 无必填参数 | **重大缺陷**：`service.py:44-46,831-854` **硬编码返回 `1000 / 1000 / 500`** | 未接入 B4 `PointsLedgerPort` | **实现（B6 接 B4 真实余额与 Key 预算上限）** |
| 11 | `sage_ad_diagnosis`（L230-L251） | 写 / 非幂等 | 可选 `account_ref`、`objective`（≤500 字）、`lang` | 当前 `service.py:856-871` 放了一段占位静态提示（违背业务边界） | — | **与视频无关，本仓不实现（B6 改为返回契约规定不支持错误）** |

> **附注（`WORKFLOW_CATALOG` 与 Sanbao 预留 slug 对齐）**：仓内 `apps/api/app/adapters/mcp/workflows.py` 现有 8 项 slug（`s1-product-direct`、`s2-brand-campaign`、`s3-influencer-remix`、`s4-live-shoot`、`s5-brand-vlog`、`fast-draft`、`video-quality-review`、`script-fact-validation`），尚不含 Sanbao 预留的 `product-storyboard`（后端 slug `storyboard`）与 `viral-video-replication`（后端 slug `viral-remake`）。B6 负责在设计闸门明确映射策略（`viral-remake` 在 B7 实装前保持不可运行/筹备状态）。

---

## 三、灵魂仓决定 `D-72` 与 `D-86` #9 原文摘录

### 3.1 `docs/architecture/sage-decisions-native-agenticos-stable.md:2145-2161`（标题 `### D-72` 位于 `sage-decisions-native-agenticos-stable.md:2149`）

> ## 十二之十三、鉴权通路收敛与即时撤销（D-72）
>
> ### D-72｜三条鉴权通路如何收敛，撤销与审计如何统一？
>
> **决定**：采用建议 A「各归其位 + 统一审计 + 即时撤销」：① 交互式使用桌面 Logto bearer（不变）；② 外部 AI 工具与自动化使用 Store API key（设备码签发），强制绑定创建者身份与用途标签，并纳入统一审计事件 schema（actor + 通路 + 账户）；③ 无头执行器不再使用密封的账户级 `STORE_MCP_API_KEY`，改用用户 bearer 派生的短期受限凭据，或按用户/用途签发的可撤销 key；④ 「立即踢下线」定为硬需求，最小实现为 Django 侧会话/键登记表 + 每请求查停用位，不引入完整 token introspection。
>
> **案例**：桌面无头执行器持密封 `STORE_MCP_API_KEY` 运行工作流，审计只能落到账户；同一用户在桌面交互用 bearer、自动化用 API key，撤销时各管一半。按本决定，自动化凭据绑定创建者，并可被停用位即时拦截。
>
> **方案**：统一审计事件字段（actor、credential_path、account、tenant、action、result、time）；`StoreApiKey` 与设备码链路增 `created_by` 与 `purpose`；无头执行器改为向用户 bearer 换取短期受限凭据，或签发时绑定创建者；Django 侧建会话/键登记表，`desktop_auth` 与 `store_keys` 每请求校验停用位。
>
> **备选与取舍**：B 保留 `STORE_MCP_API_KEY` 只补标签与审计，改动最小，但账户级静态 key 仍是审计与撤销缺口；C 维持现状只靠 TTL，无法追责到自然人与即时撤销。A 的代价是登记表与审计 schema 的实现量。
>
> **待确认**：1）无头执行器凭据形态（bearer 派生短期凭据或用户级可撤销 key）；2）统一审计事件字段、存储与保留期；3）会话/键登记表落点与停用位校验路径；4）外部 AI 工具 API key 的用途标签枚举。「鉴权通路收敛」Q1～Q4 已在 [D-86](#d-86) 第 9 条对齐。

### 3.2 `docs/architecture/sage-decisions-native-agenticos-stable.md:2443`（归属 `### D-86` `L2431` 第 9 条收口）

> 9. **鉴权通路收敛（D-72）**：无头执行器使用用户 bearer 派生的 15 分钟受限凭据，绑定 user、tenant、purpose，限定单次 run；保留用户级可撤销 key 作备选。统一审计字段 actor、credential_path、credential_id、account、tenant、purpose、action、result、request_id、time，入 `AuditEvent` 保留 365 天；Django `CredentialRegistry` 登记会话/键并每请求校验停用位；用途枚举 `external_ai_tool`、`automation`、`headless_executor`、`internal_ops`。

## B8 范围说明：批量多版本与多尺寸不经 MCP 开放

- 工具注册表继续锁定 SOUL 契约规定的 **11 个工具**，本波次（B8 / AD-11）**不新增**任何 MCP 批量或多尺寸工具。
- 批量多版本（`/api/v1/studio/batches*`）与一键多尺寸派生（`/api/v1/studio/video-projects/{id}/derive-aspect-ratios`）仅通过网页 Studio 接口开放，不经 `/mcp/v1` 暴露。
- 统一租户配额（日/月/单次/并发上限）在预扣层及 `sage_run` 入口统一生效；`principal.monthly_credit_budget` 已真正执行（取 `min(租户月限, principal.monthly_credit_budget)`），超限时继续按既有 MCP JSON-RPC `-32009` 错误包络返回（含稳定 `sage_code` / `tool_error`）。
---

## 四、W3 / B7 结论：爆款复刻暂不经 MCP 开放（AD-10）

- **决议（2026-12-28，设计闸门 Q3=A）**：W3 波次 **不**通过 MCP 暴露 `viral-remake` / 爆款复刻运行入口，`viral-remake` 在目录与生态映射中保持筹备不可运行状态。
- **原因**：
  1. 灵魂仓锁定契约 `sage-mcp-tools-v1.json` 规定 `sage_upload` 仅接收 `< 20 MB` 的图片（PNG/JPEG/WebP），无法上传参考视频（最大 200 MiB，MP4/MOV/WebM）。
  2. B7 严禁修改灵魂仓与 11 个 MCP 工具注册表（`contracts-pin.json` 锁死 Epoch `1.4`）。
  3. 爆款复刻需用户逐条勾选权利声明（`vr-rights-v1`，绑定 `reference_upload_id` 与 `reference_sha256`）并经网页端分镜批准闸门后进入生产。
- **后续路径**：待后续波次与 Store / 灵魂仓协商跨通道上传或“引用网页端已验证 `reference_upload_id` + 权利声明确认”协议后另立设计评估。

---

## 五、W4 / B9 结论：数字人与多语言通过扩展工作流 slug 暴露（AD-12）

- **11 个 MCP 工具 `input_schema` 与灵魂仓 `contracts-pin.json` 零修改**（保持 Epoch `1.4`）。
- 新增两个工作流 slug 至 `adapters/mcp/workflows.py`（售价读取 `sell-provisional-v3`，`provisional: true`）：
  - `avatar-product-direct`（`720` 点占位）：`inputs` 需 `product_id`、`avatar_asset_id`、`voice_asset_id`、`target_region`（ISO-3166-1 alpha-2 / `GLOBAL`）；
  - `multilingual-dubbing`（`120` 点占位）：`inputs` 需 `source_project_id`、`target_locale`、`target_region`、`voice_asset_id`。
- `sage_quote` 与 `sage_run` 在创建报价、预扣和写入 outbox 之前强制调用 `TalentRightsService.assert_authorized(...)`；未授权、未审批（`review_status != approved`）、已过期、地区缺失/不符、主体类型或范围不符一律拒绝，零副作用并写入 1 条 `talent_license_audit_events` 审计记录。
- 本期不经 MCP 开放自定义肖像/声音上传、声音克隆或授权管理接口。
