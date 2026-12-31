# 页面规格 15｜卖点翻译与人工确认

> 入口：`/products/:productId?tab=translations`（商品详情页新增 `translations` 标签页）
> 开关门控：`feature_flags.avatar_dubbing`（为 `false` 或元数据加载失败时，**不渲染标签页切换入口**；直接访问 `?tab=translations` 时按 Q3 建议回退默认卖点标签并忽略该参数，不展示「即将推出」）
> 依据：[ADR 0029](../../../../adr/0029-avatar-licensing-and-multilingual-dubbing.md)、[OpenAPI 契约](../../api-contract.openapi.yaml)、`apps/api/app/api/routes/studio_avatar_dubbing.py`、`apps/api/app/application/multilingual_dubbing.py`、`apps/api/app/domain/sage_contracts/error_codes.py`

## 1. 区块划分与数据来源

| 区块 | 内容与规则 | 接口 / 字段 / 请求头 |
| --- | --- | --- |
| 标签页切换条 | `SegmentedControl` 或 `tablist`：卖点（默认）/ 卖点翻译（`avatar_dubbing` 开启时才渲染） | URL 查询参数 `?tab=translations` |
| 语言与地区工具栏 | `CustomSelect` 选择目标语言（**仅** `zh-CN` / `en-US`，排除商品源语言，默认选非源语言）；可选 `target_region`（ISO 两位代码，如 `CN`/`US` 或 `GLOBAL`，用于在生成与确认时校验市场禁用词）；「生成机器译文草稿」主按钮（注明「机器译文须人工确认后才能用于配音」）。生成成功后显示 `credits_charged`（千分位，若 `provisional` 为真标「暂定」，**不显示 `price_card_version`**） | `POST /api/v1/products/{product_id}/fact-translations/generate`（必须带 `X-CSRF-Token` 与 `Idempotency-Key`，重试复用同一键，成功后清空） |
| 译文对照提示横幅 | 当列表内存在 `proposed`（待确认）条目时，顶部展示醒目提示条：「尚有 N 条译文待人工确认，未确认前无法用于外语配音、字幕或口型」。当最近一次生成命中禁用词（`TRANSLATION_MARKET_PROHIBITED`）时，展示珊瑚风险条明确告知「命中目标市场禁用词，译文未保存、本次未扣除点数」 | 前端由 `items` 状态计算；错误来自 API `code` |
| 逐条对照列表 | 每行左侧显示源卖点原文（标 `data-verbatim`，不改标点）；右侧显示译文正文（可点击「编辑」就地改为 `Textarea`）。同列显示**状态徽章**（`proposed` / `confirmed` / `rejected` / `locked`）与**来源徽章**（`machine_draft` / `human_entered` / `human_edited`）。**不自造「语义不符」等后端未提供的判断** | `GET /api/v1/products/{product_id}/fact-translations?locale=...`；源卖点来自 `GET /api/v1/studio/products/{product_id}` |
| 行级操作区 | **按状态显示允许操作（不允许的操作不显示）**：`proposed`（待确认）显示「编辑 / 确认 / 驳回」；`confirmed`（已确认）显示「编辑 / 锁定 / 驳回」（已核实后端 `multilingual_dubbing.py:441-505` 允许已确认条目改判）；`rejected`（已驳回）显示「编辑 / 确认」；`locked`（已锁定）只读，无操作按钮，并说明「已锁定，不可修改」 | `POST /api/v1/products/{product_id}/fact-translations/{translation_id}/confirm`（必须带 `X-CSRF-Token` 与 `Idempotency-Key`，重试复用同一键，成功后清空） |
| 返回项目引导（可选） | 若 URL 带 `fromProjectId`（例如从 `/projects/:id/locales` 因未确认译文引导而来），全部译文确认后展示「返回外语配音派生」链接跳回 `/projects/:fromProjectId/locales` | `useSearchParams` |

## 2. 后端核实枚举

### 2.1 译文状态（`FactTranslationItemOutput.status`）

| 后端值 | 中文标签 | English label | 徽章语义 | 醒目规则 |
| --- | --- | --- | --- | --- |
| `proposed` | 待确认 | Pending review | `steel` 描边警示或 `neutral` + 文案强调 | **必须醒目标出**：注明「确认后方可用于配音」 |
| `confirmed` | 已确认 | Confirmed | `steel`（`primary-soft` + `primary`） | 可用于配音、字幕与口型；提供「编辑 / 锁定 / 驳回」 |
| `rejected` | 已驳回 | Rejected | `risk`（珊瑚 `risk-soft` + `risk`） | **必须醒目标出**：不会用于配音；提供「编辑 / 确认」 |
| `locked` | 已锁定 | Locked | `steel`（实心边/锁图标） | 只读并说明原因「已锁定，不可修改」（无操作按钮），可用于配音 |
| 未知值 | 处理中 | Processing | `neutral` | 记录 `console.warn`，不崩溃 |

### 2.2 译文来源（`FactTranslationItemOutput.origin`）

| 后端值 | 中文标签 | English label |
| --- | --- | --- |
| `machine_draft` | 机器草稿 | Machine draft |
| `human_entered` | 人工录入 | Human entered |
| `human_edited` | 人工修改 | Human edited |
| 未知值 | 处理中 | Processing（记录 `console.warn`） |

## 3. 全部状态矩阵

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 列表区渲染 `SkeletonCard`（表格形态），工具栏按钮禁用 |
| 空（无译文） | `EmptyStateBlock`：说明「当前目标语言尚无译文」，提供「生成机器译文草稿」主按钮（若商品无已确认卖点，禁用并提示先到「卖点」标签确认卖点） |
| 存在待确认（`proposed`） | 顶部提示横幅统计待确认数量，行内醒目标记「待确认」，并明示人工确认前不能用于配音 |
| 编辑中 | 行内 `Textarea` 替换译文显示，提供「保存并确认」「取消编辑」；空文本禁止提交并内联提示 |
| 已驳回（`rejected`） | 珊瑚 `RiskBadge` 标出「已驳回」，提供「编辑后确认」重新进入 `confirmed` |
| 被禁用词拦截（`TRANSLATION_MARKET_PROHIBITED`） | 珊瑚风险横幅（`role="alert"`）：明确说明「生成的译文命中目标市场禁用词规则，未保存译文且未扣除点数」，保留语言/地区选择以便调整 |
| 确认编辑时命中禁用词（`SCRIPT_VALIDATION_FAILED`） | 珊瑚风险提示（`role="alert"`）：说明「修订后的译文命中目标市场禁用词，未保存，请修改措辞后重试」 |
| 接口错误（5xx / 502 / 429 / 409） | 保留用户输入与编辑态，按第 4 节错误码映射显示中文/英文提示，提供重试（复用同一次 `Idempotency-Key`） |
| 无权限（403） | 显示无权限提示与返回按钮 |
| 功能关闭 | 隐藏「卖点翻译」标签页；直接访问 `?tab=translations` 回退默认「卖点」标签 |

## 4. 错误码映射（一律按 `code` 映射，禁止显示英文 `detail`）

| 错误码 | 核实 HTTP 状态 | 中文提示 | English message |
| --- | --- | --- | --- |
| `AVATAR_DUBBING_NOT_ENABLED` | 404（`error_codes.py` 默认 422） | 数字人与多语言配音功能当前未开启。 | Avatar and multilingual dubbing is currently disabled. |
| `LOCALE_NOT_SUPPORTED` | 422 | 当前目标语言暂未开放，请仅选择中文（zh-CN）或英文（en-US）。 | Target locale is not supported. Select zh-CN or en-US. |
| `DERIVE_LOCALE_SAME_AS_SOURCE` | 422 | 目标语言必须与源卖点语言不同。 | Target locale must differ from the source language. |
| `TALENT_LICENSE_REGION_INVALID` | 422 | 目标地区格式无效，请使用两位国家代码（如 CN、US）或 GLOBAL。 | Target region must be an ISO two-letter code (such as CN or US) or GLOBAL. |
| `FACT_NOT_CONFIRMED` | 422 | 未找到已确认或已锁定的源卖点，请先在「卖点」标签确认卖点后再生成译文。 | No confirmed or locked selling points found. Confirm selling points before translating. |
| `PRODUCT_NOT_FOUND` | 404 | 未找到该商品或尚无卖点快照。 | Product or selling-point snapshot not found. |
| `FACT_TRANSLATION_NOT_FOUND` | 404（`error_codes.py` 未登记，见 Q） | 未找到对应的译文记录，请刷新列表后重试。 | Translation record not found. Refresh the list and try again. |
| `FACT_TRANSLATION_EMPTY` | 422（`error_codes.py` 未登记，见 Q） | 译文内容不能为空，请填写后重试。 | Translated claim cannot be empty. |
| `TRANSLATION_MARKET_PROHIBITED` | 422 | 生成的译文命中目标市场禁用词规则，未保存译文且未扣除点数。 | Generated translation violated market prohibited terms. Nothing was saved and no credits were charged. |
| `SCRIPT_VALIDATION_FAILED` | 422（`error_codes.py` 未登记，见 Q） | 提交的译文命中目标市场禁用词规则，请修改措辞后重试。 | Submitted translation violated market prohibited terms. Revise the text and retry. |
| `TRANSLATION_PROVIDER_ERROR` | 502 | 翻译服务暂时不可用，已释放预扣点数，请稍后重试。 | Translation service is temporarily unavailable. Reserved credits were released; try again later. |
| `RATE_LIMITED` / `IDEMPOTENCY_CONFLICT` / `INSUFFICIENT_CREDITS` / `QUOTA_*` | 429 / 409 / 422 | 同规格 14 第 4 节通用映射 | Same shared mappings as spec 14 §4 |

## 5. 中英文文案表（零省略号、零内部 ID、零供应商名）

| 位置 | 中文 | English |
| --- | --- | --- |
| 标签名 | 卖点翻译 | Translations |
| 生成按钮 | 生成机器译文草稿 | Generate draft translations |
| 待确认警示 | 机器译文默认待确认，人工确认后才能用于配音与字幕 | Machine drafts require human confirmation before dubbing and subtitles |
| 待确认汇总 | 尚有 {count} 条译文待人工确认 | {count} translations awaiting human confirmation |
| 费用回显 | 本次翻译消耗 {credits} 点 | Translation charged {credits} credits |
| 原文 / 译文列头 | 源卖点原文 / 目标译文 | Source claim / Translated claim |
| 操作按钮 | 编辑 / 保存并确认 / 确认 / 驳回 / 锁定 / 取消 | Edit / Save & confirm / Confirm / Reject / Lock / Cancel |
| 返回派生 | 返回外语配音派生 | Back to locale derivation |
| 空状态标题 | 当前语言还没有卖点译文 | No translations for this locale yet |
| 禁用词拦截标题 | 命中目标市场禁用词（未保存、未扣点） | Blocked by market prohibited terms (not saved, no charge) |

## 6. 键盘、读屏与组件复用

- **键盘操作**：标签条（`role="tablist"` 左右键切换）→ 目标语言/地区 `CustomSelect` → 生成按钮 → 对照列表逐行操作（编辑进入 `Textarea` 时自动聚焦，取消或保存后焦点归还行内编辑按钮）。
- **读屏要求**：源原文带 `data-verbatim="true"`；状态与来源徽章包含明确文字；待确认汇总条用 `role="status" aria-live="polite"`；禁用词拦截及接口错误用 `role="alert"`；待确认列表不自动勾选、不提供绕过人工逐条核对的隐式全确认。
- **组件复用**：复用 `Card`、`SurfaceWell`、`SegmentedControl`、`CustomSelect`、`Textarea`、`PrimaryButton`、`SecondaryButton`、`StatusBadge`、`NeutralBadge`、`RiskBadge`、`SkeletonCard`、`EmptyStateBlock`，**零新增共享 UI 组件**。译文模块置于 `src/features/locales/`。
