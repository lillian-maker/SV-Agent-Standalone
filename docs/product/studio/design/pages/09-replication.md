# 页面规格 09｜爆款复刻（参考视频结构分析）

> 路由：`/replications`、`/replications/:jobId` · 创作入口：`/create` 第 4 个标签「参考视频」 · 二级入口：`/projects` 二级标签
> 开关门控：`feature_flags.reference_video_intent && feature_flags.viral_replication`（任一为 `false` 或元数据加载失败时，**零入口渲染**，直接访问上述路由返回 **404**，不暴露「即将推出」）
> 依据：[ADR 0027](../../../../adr/0027-viral-replication-runtime-api.md)、[OpenAPI 契约 §12](../../api-contract.openapi.yaml)、`apps/api/app/domain/viral_replication/rights.py`、`apps/api/app/domain/sv_agent/artifact_contracts.py`

## 1. 区块划分与数据来源

| 区块 | 所在页面 | 内容与规则 | 接口 / 字段 / 请求头 |
| --- | --- | --- | --- |
| 第 4 输入标签「参考视频」 | `/create` | `UploadDropzone` 直传参考视频（`purpose: "reference_video"`）；目标时长（15 / 30 秒）、画面尺寸（`9:16` / `16:9` / `1:1`）、脚本语言（`zh-CN` / `en`）；**权利声明自定义勾选框（默认不勾选）**；未勾选时禁用提交并内联说明原因；提示参考视频仅保留 7 天 | `POST /api/v1/uploads` → `PUT .../content` → `POST .../complete`（`purpose: "reference_video"`）；创建草稿走 `POST /api/v1/studio/intents`（`intent_kind: "reference_video"`）或 `POST /api/v1/viral-replications`（必须带 `X-CSRF-Token` 与 `Idempotency-Key`，同一次提交重试复用同一键） |
| 复刻任务列表 | `/replications` | `/projects` 页顶部二级标签切换「视频项目 / 爆款复刻 / 批量任务」；游标分页卡片网格（状态徽章、机制、目标时长/尺寸、关联商品、更新时间）；「新建复刻」按钮跳 `/create?mode=reference_video` | `GET /api/v1/viral-replications?cursor=...&limit=20`（`items[]`、`next_cursor`、`has_more`） |
| 顶部状态与参考视频摘要卡 | `/replications/:jobId` | 任务 9 态徽章；参考视频时长、保留期说明（7 天）；**不提供参考视频下载按钮**（后端默认 `403 UPLOAD_DOWNLOAD_RESTRICTED`）；若 `reference_purged === true` 显示「参考视频已按保留期清除」并禁用拆解与预览；预览被 `403` 拒绝时友好降级为说明文字 | `GET /api/v1/viral-replications/{job_id}`；内联预览仅在未清除时尝试授权访问 `/api/v1/uploads/{reference_upload_id}/file`（遇 403/409 优雅降级） |
| 权利声明与拆解操作区 | `/replications/:jobId` | 展示权利声明版本与正文（集中常量 `vr-rights-v1` 管理，仅在代码注释与交接单标注待法务定稿，**界面不显示该字样**）；已声明则只读展示确认时间；未声明且未清除时显示未勾选的 `CustomCheckbox`；拆解费用读取服务端 `decompose_credits`（加 `Intl.NumberFormat` 千分位，`provisional` 为真标「暂定」，**不显示 `sell_price_card_version`**） | `POST /api/v1/viral-replications/{job_id}/decompose`（`X-CSRF-Token` + `Idempotency-Key`） |
| 拆解结果与时间轴 | `/replications/:jobId` | 主机制标签、切点数（`cut_degraded` 为真时显示「切点识别已降级」）；**转写可用性 `transcript_availability` 不是 `observed` 时如实显示「未知」**；时间轴片段表（起止秒、结构维度、可用性；非 `observed` 或 `unknowns` 条目如实标「未知」，不补猜测） | `decomposition_summary`（`primary_mechanism`、`cut_count`、`cut_degraded`、`transcript_availability`、`timeline_segments[]`、`unknowns[]`） |
| 规律假设三栏卡 | `/replications/:jobId` | **学什么**（`invariant_elements`）、**可替换**（`replaceable_elements`）、**不学什么**（`prohibited_elements`）；列表拼接使用 `common.listSeparator` | `pattern_hypothesis` |
| 冻结合同表单 | `/replications/:jobId` | 选择商品（`CustomSelect`）、勾选已确认/锁定卖点（`selected_fact_ids`，`proposed`/`rejected` 禁止选中）、可选排除卖点（`excluded_fact_ids`）、选择唯一主机制（6 种）与唯一可变组件（随机制联动）；冻结后展示只读摘要（隐藏内部 `contract_digest` 全文，仅显示「合同已冻结」与冻结时间） | `POST /api/v1/viral-replications/{job_id}/contract/freeze`（`X-CSRF-Token` + `Idempotency-Key`）；读取商品列表与卖点复用既有商品接口 |
| 卖点映射与无法支持的宣称 | `/replications/:jobId` | 已绑定条数 / 已排除条数 / 无法支持条数；`fact_mapping_summary.unsupported_claims` 每一条明确显示「无法支持，不会出现在成片里」并提供「去补充卖点」链接跳 `/products/:productId` | `fact_mapping_summary`（`bound_count`、`excluded_count`、`unsupported_count`、`unsupported_claims[]`） |
| 套用、原创度报告与分镜批准 | `/replications/:jobId` | 展示服务端 `adapt_credits`（千分位 + 暂定标记）；发起套用后轮询任务至 `adapted`；展示 `originality_report`（原创度通过或被拦提示）；完成后内联加载分镜草稿、审批状态与「批准分镜 / 驳回分镜」按钮（**均带二次确认弹窗与防重复提交锁定**）；仅当分镜已批准时允许「创建视频项目」，创建后跳 `/projects/:videoProjectId`（**保留脚本闸门，不跳过**） | `POST /api/v1/viral-replications/{job_id}/adapt`（`X-CSRF-Token` + `Idempotency-Key`）；`GET /api/v1/storyboards/{storyboard_id}`、`GET /api/v1/storyboards/{storyboard_id}/approval`、`POST /api/v1/storyboards/{storyboard_id}/approval-events`（`X-CSRF-Token`）；`POST /api/v1/viral-replications/{job_id}/create-project`（`X-CSRF-Token` + `Idempotency-Key`） |

## 2. 后端核实枚举与常量

### 2.1 复刻任务 9 种状态（`ViralReplicationSummaryOutput.status`）

| 后端值 | 中文标签 | English label | 徽章语义 | 备注 |
| --- | --- | --- | --- | --- |
| `draft` | 草稿 | Draft | `neutral` | 可确认权利声明并发起拆解 |
| `decomposing` | 拆解中 | Analyzing | `steel`（进行中） | 轮询任务详情直到终态 |
| `decomposed` | 已拆解 | Analyzed | `success`（钢蓝） | 可查看结构并冻结合同 |
| `contract_frozen` | 合同已冻结 | Contract locked | `success`（钢蓝） | 不可修改，可发起套用 |
| `adapting` | 套用中 | Adapting | `steel`（进行中） | 轮询任务详情直到终态 |
| `adapted` | 已套用 | Adapted | `success`（钢蓝） | 等待分镜批准或创建项目 |
| `failed` | 失败 | Failed | `risk`（珊瑚） | 展示 `error_code` 对应的可行动提示 |
| `cancelled` | 已取消 | Cancelled | `neutral` | 只读历史态 |
| `reconciling` | 等待对账 | Pending verification | `risk`（珊瑚） | 提示结果核实中，冻结点数不会重复扣费 |
| 未知值 | 处理中 | Processing | `neutral` | 记录 `console.warn`，不崩溃 |

### 2.2 6 种主机制与允许的 `selected_component`（核实自 `artifact_contracts.py:99-128`）

| `primary_mechanism` | 允许的 `selected_component` |
| --- | --- |
| `narrative-transformation` | `narrative_arc` |
| `proof-demonstration` | `proof_device` |
| `experience-pov` | `experience_pov` |
| `attention-grammar` | `hook_trigger`、`reveal_cadence`、`caption_cadence`、`visual_contrast`、`sonic_timing` |
| `conversion-action` | `objection_resolution`、`promotion_contract`、`cta_invitation`、`action_path` |
| `trend-native` | `trend_signal_binding`、`trend_semantic_frame`、`template_grammar`、`audio_function` |

### 2.3 权利声明集中常量（`policy_version = "vr-rights-v1"`，`[待法务定稿]`）

- **中文正文**（原样取自 `apps/api/app/domain/viral_replication/rights.py`，标注待法务定稿）：
  > 我确认已合法持有或获授权上传本参考视频，仅用于提取视频结构与节奏特征进行分析，不用于复制其画面、音频、配乐、人物肖像、商标、品牌标识或原始文案。我理解系统不会迁移原视频素材，且上传文件将仅保留有限周期后自动删除。
- **英文正文**（`[待法务定稿]` 占位直译，不自造法律承诺）：
  > I confirm that I lawfully hold or am authorized to upload this reference video solely for extracting structural and pacing patterns for analysis, and not for copying its visuals, audio, music, likenesses, trademarks, brand marks, or original copy. I understand that original media will not be carried over and that the uploaded file will be automatically deleted after a limited retention period.

### 2.4 错误码界面处理

| 错误码 | HTTP | 界面提示与下一步操作 |
| --- | --- | --- |
| `REFERENCE_RIGHTS_REQUIRED` | 422 | 提示「请先勾选并确认参考视频权利声明，本次未扣点」，聚焦声明复选框 |
| `REFERENCE_RIGHTS_BLOCKED` | 403/422 | 风险提示「当前参考视频未能通过权利校验，已阻止分析，本次未扣点」，提供重新上传入口 |
| `REFERENCE_VIDEO_TOO_LONG` | 422 | 提示「参考视频时长超过系统上限，请裁剪后重新上传，本次未扣点」 |
| `REFERENCE_PROBE_FAILED` | 422 | 提示「无法读取参考视频信息，请确认文件完整且格式受支持后重试」 |
| `REFERENCE_VIDEO_PURGED` | 409 | 提示「参考视频已按保留期清除，请重新上传参考视频后再试」 |
| `REFERENCE_VIDEO_PURGED_TIMEOUT` | — | 任务因保留期到期且处理超时终止，提示重新上传 |
| `UPLOAD_DOWNLOAD_RESTRICTED` | 403 | 预览区友好降级：「出于版权最小化保护，当前环境不提供参考视频预览与下载，仍可继续查看结构分析结果」 |
| `ORIGINALITY_COPY_DETECTED` | — | 风险提示「套用结果与参考文案相似度过高，已按防照搬规则拦截并退回预扣点数，请调整卖点或换用更聚焦的改写组件后重试」 |
| `REPLICATION_CONTRACT_ALREADY_FROZEN` | 409 | 提示「复刻合同已冻结，不可修改」，刷新最新详情 |
| `REPLICATION_CONTRACT_NOT_FROZEN` | 409 | 提示「请先完成卖点绑定并冻结合同，再发起套用」 |
| `FACT_UNCONFIRMED` | 422 | 提示「所选卖点包含未确认或已驳回条目，请前往商品页确认后再试」并附 `/products/:productId` 链接 |
| `STORYBOARD_NOT_APPROVED` | 409 | 提示「请先批准生成的分镜草稿，再创建视频项目」 |
| `VIRAL_REPLICATION_NOT_ENABLED` | 422 | 开关关闭态兜底：展示 404 或功能未开放提示 |
| `QUOTA_*` / `CONCURRENT_PROJECT_LIMIT_REACHED` | 429/422/409 | 统一交给 `QuotaExceededAlert`（详见 [12-quotas.md](12-quotas.md)） |

## 3. 全部状态矩阵

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 列表显示骨架卡网格；详情显示标题、三栏假设与时间轴骨架 |
| 空 | 列表无任务时用 `EmptyStateBlock` 展示「还没有参考视频复刻任务」+「新建复刻」主按钮；尚未拆解时时间轴/假设区显示待拆解引导 |
| 错误 | 上传失败、接口 5xx 或探测失败时使用珊瑚风险条（`role="alert"`），保留表单已填项，明确说明「未扣点」与重试/重传入口 |
| 部分失败 | ① `cut_degraded: true` 时在切点徽章标「切点识别已降级」但仍展示已有结构；② `unsupported_claims` 非空时每条标红提示并保留「去补充卖点」入口；③ `originality_report` 未通过时说明已拦截并退回预扣 |
| 暂停 / 等待对账 | 任务处于 `reconciling` 时以珊瑚徽章提示「结果核实中，冻结点数不会重复扣费」，禁用重复提交拆解/套用 |
| 已清除 | `reference_purged === true` 时顶部显示中性/风险提示条「参考视频已按保留期清除」，禁用拆解与预览并说明原因；若已有拆解结构与合同仍保留只读展示 |
| 已取消 | `cancelled` 态展示只读历史信息与「新建复刻」按钮 |
| 无权限 | `403` 时显示无权访问说明与「切换团队」或「返回项目列表」按钮 |
| 功能关闭 | `!(reference_video_intent && viral_replication)` 时不渲染 `/create` 第 4 标签和 `/projects` 二级标签；直接访问 `/replications` 或 `/replications/:jobId` 显示 404 |
| 未知状态 | 显示中性「处理中」徽章并记录 `console.warn` |

## 4. 中英文文案表（零省略号、零内部 ID、零供应商名）

| 位置 | 中文 | English |
| --- | --- | --- |
| 创作第 4 标签 | 参考视频 | Reference video |
| 列表标题 | 爆款复刻 | Reference remakes |
| 新建按钮 | 新建复刻 | New remake |
| 权利声明标签 | 我已阅读并同意上述参考视频权利声明 | I have read and agree to the reference video rights declaration above |
| 未勾禁用原因 | 请先勾选权利声明后提交 | Confirm the rights declaration to continue |
| 保留期说明 | 参考视频仅保留 7 天，到期自动清除；不提供原视频下载 | Reference videos are retained for 7 days and purged automatically; downloads are disabled |
| 已清除横幅 | 参考视频已按保留期清除 | Reference video purged per retention policy |
| 预览降级提示 | 当前环境不支持预览参考视频，请直接查看结构拆解结果 | Preview is unavailable in this environment; structural findings remain visible below |
| 未知要素 | 未知 | Unknown |
| 规律假设 3 栏 | 学什么 / 可替换 / 不学什么 | Keep / Replace / Do not copy |
| 无法支持宣称 | 无法支持，不会出现在成片里 | Unsupported, will not appear in final video |
| 去补充卖点 | 去补充和确认卖点 | Add or confirm selling points |
| 冻结合同按钮 | 冻结复刻合同 | Lock remake contract |
| 发起拆解 / 套用 | 开始结构拆解 / 套用到我的商品 | Analyze structure / Adapt to my product |
| 批准分镜并建项 | 批准分镜 / 创建视频项目 | Approve storyboard / Create video project |
| 暂定标记 | 暂定 | Provisional |
| 空状态标题 | 还没有爆款复刻任务 | No reference remakes yet |

## 5. 键盘、读屏与组件复用

- **键盘顺序**：二级标签（`tablist` 方向键）→ 权利声明复选框（`Space` 切换）→ `CustomSelect`（上下键、`Enter`、`Escape`）→ 主操作按钮 → 时间轴表格 → 三栏规律假设 → 卖点链接 → 分镜审批按钮。
- **读屏要求**：任务状态变化通过 `aria-live="polite"` 播报；错误与权利声明缺失使用 `role="alert"`；禁用提交按钮通过 `aria-describedby` 关联未勾选原因；未知要素不留空单元格，显式读出「未知」。
- **组件复用**：全部复用现有 `src/components/ui/` 组件（`Card`、`SurfaceWell`、`SegmentedControl`、`UploadDropzone`、`CustomCheckbox`、`CustomSelect`、`PrimaryButton`、`SecondaryButton`、`StatusBadge`、`NeutralBadge`、`RiskBadge`、`DataTable`、`SkeletonCard`、`EmptyStateBlock`、`ConfirmDialog`、`StickyBar`、`CreditEstimateBar`），**零新增共享 UI 组件**。功能专属组件放在 `src/features/replicate/components/`。
