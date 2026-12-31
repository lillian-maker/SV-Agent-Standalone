# 页面规格 17｜AI 生成标识

> 入口：① 项目工作区成片区（`FinalDeliverySection`）；② 外语配音派生表单（`/projects/:projectId/locales`）
> 开关门控：`feature_flags.avatar_dubbing`（为 `false` 或元数据加载失败时，**不渲染标识开关与配置区块**）
> 依据：[ADR 0029](../../../../adr/0029-avatar-licensing-and-multilingual-dubbing.md)、负责人 `Q-L2` 批复（`questions/B9.md`）、W4-FIX2 接口补齐单、`apps/api/app/domain/video/avatar_rights.py`

## 1. 区块划分与数据来源

| 区块 | 位置 | 内容与规则 | 接口 / 字段 |
| --- | --- | --- | --- |
| AI 生成标识状态卡 | 工作区成片区（当 `project.ai_disclosure !== null` 时显示） | 展示当前项目的 `ai_disclosure`：`target_region`、`visible_badge_applied` 状态徽章、**后端返回的 `badge_text` 原文**（占位如 `AI 生成` / `AI-generated`，前端不写死替换）；固定一行说明「隐式 AI 元数据标识始终写入成片文件，不可关闭」 | W4-FIX2 补齐 `StudioProjectDetailOutput.ai_disclosure`（`required`、`policy_version`、`target_region`、`visible_badge_applied`、`badge_text`、`user_opted_out_visible_badge`） |
| 可见角标开关（**单一控件**） | 工作区成片区（可改）& 派生表单（提交时带上） | **页面上只保留一个 `CustomCheckbox` 控件（不额外摆放「关闭画面角标」按钮）**。**地区为 `CN`**：强制勾选且 `disabled`，下方写明固定原因「目标地区为 CN 时，画面 AI 生成角标强制显示，不可关闭」。**其他地区**：默认勾选；从开切到关时**不立即调接口**，弹出 `ConfirmDialog` 要求显式确认「自行承担标识责任」，点确认后才调 `PUT /api/v1/studio/video-projects/{project_id}/ai-disclosure`（或更新派生表单状态 `{ visible_badge: false, acknowledge_disclosure_responsibility: true }`）；点取消或按 `Escape` 恢复原勾选态。重新勾选开启角标时直接提交 `{ visible_badge: true, acknowledge_disclosure_responsibility: false }` | `PUT /api/v1/studio/video-projects/{project_id}/ai-disclosure`（`X-CSRF-Token`）；派生时传 `DeriveLocalesInput.visible_badge` 与 `acknowledge_disclosure_responsibility` |
| 确认责任弹窗 | 非 CN 地区关闭可见角标时触发 | 使用共享组件 `ConfirmDialog`：明确说明关闭可见角标后成片仍会写入隐式标识，但您需自行承担所在地区与发布平台的合成内容披露责任；提供「确认关闭角标」「保留角标」两按钮 | — |
| 隐式标识说明 | 常驻于卡片底部 | 无开关、不可关闭：「导出成片始终包含隐式 AI 生成元数据标识，供平台与接收方校验」 | `implicit_metadata_applied`（始终为真） |

## 2. 兼容说明（W4-FIX2 合并前后）

- **B9 现网 `avatar_rights.py`** 的 `AiDisclosurePolicy.to_dict()` 输出：`implicit_metadata_applied`、`visible_badge_applied`、`badge_text`、`target_region`、`locale`、`policy_version`、`user_opted_out_visible_badge`。
- **W4-FIX2 提示词** 定义项目详情 `ai_disclosure` 至少包含：`required`、`policy_version`、`target_region`、`visible_badge_applied`、`badge_text`、`user_opted_out_visible_badge`（纯普通项目为 `null`）。
- 本期在 `src/features/talent/` 内设薄适配类型，兼容两套字段集合；W4-FIX2 合并后立即 `git merge origin/sv/web-integration` 并切换为 `src/api/generated/openapi.ts` 真实生成类型、删除临时类型。

## 3. 全部状态矩阵

| 状态 | 表现与可用操作 |
| --- | --- |
| `ai_disclosure === null` | 仅普通镜头项目且未触发数字人/口型/外语配音时，成片区不渲染 AI 标识控制卡（保持现有成片区零干扰） |
| 开关关闭 | `avatar_dubbing !== true` 时不渲染标识开关与配置区 |
| `target_region === "CN"`（强制） | 角标徽章显示「强制显示（后端 `badge_text`）」；`CustomCheckbox` 勾选且禁用，说明原因；若直接请求后端关闭则映射 `AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION` |
| 非 CN · 默认显示 | 角标徽章显示「已启用（后端 `badge_text`）」；`CustomCheckbox` 可交互勾选态 |
| 非 CN · 关闭确认弹窗 | 打开 `ConfirmDialog`；点「保留角标」取消操作且勾选保持；按 `Escape` 同样取消并归还焦点 |
| 非 CN · 已关闭 | 徽章改为中性/警示说明「画面角标已关闭（隐式标识仍写入）」，注明「已确认自行承担披露责任」 |
| 保存中 | 开关短暂禁用防并发重复提交 |
| 已有成片或合成中修改 | 展示温和提示「标识设置将在下一次合成时生效，已生成的旧成片不会自动重打」（见 Q6 待拍板） |
| 接口错误 | 恢复原勾选态，展示珊瑚风险条（`role="alert"`），按错误码映射提示 |

## 4. 错误码映射（一律按 `code` 映射，禁止显示英文 `detail`）

| 错误码 | 核实 HTTP 状态 | 中文提示 | English message |
| --- | --- | --- | --- |
| `AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION` | 422 | 目标地区 CN 强制要求显示 AI 生成画面角标，不可关闭。 | A visible AI-generated badge is mandatory for region CN and cannot be disabled. |
| `AI_DISCLOSURE_ACK_REQUIRED` | 422 | 关闭画面 AI 生成角标前，必须先确认由您自行承担披露责任。 | You must acknowledge disclosure responsibility before disabling the visible AI badge. |
| `AVATAR_DUBBING_NOT_ENABLED` | 404（`error_codes.py` 默认 422） | 数字人与多语言配音功能当前未开启。 | Avatar and multilingual dubbing is currently disabled. |
| `TALENT_LICENSE_REGION_REQUIRED` | 422 | 请先为项目中的数字人或配音镜头设置目标地区后再配置标识。 | Set a target region for avatar or dubbed shots before configuring disclosure. |

## 5. 中英文文案表（零省略号、零内部 ID）

| 位置 | 中文 | English |
| --- | --- | --- |
| 卡片标题 | AI 生成标识 | AI disclosure |
| 隐式标识常驻说明 | 隐式 AI 元数据标识始终写入导出文件，不可关闭 | Implicit AI metadata is always embedded and cannot be turned off |
| 可见角标开关 | 在画面中显示 AI 生成角标 | Show visible AI-generated badge |
| CN 强制原因 | 目标地区为 CN 时强制显示画面角标，不可关闭 | Mandatory for target region CN and cannot be turned off |
| 关闭弹窗标题 | 确认关闭画面 AI 生成角标 | Disable visible AI badge |
| 关闭弹窗正文 | 关闭后，导出画面将不再叠加可见角标，但隐式元数据标识仍会写入。请确认您自行承担所在地区及发布平台的合成内容披露责任。 | The visible badge will be removed from the video frame while implicit metadata remains embedded. Confirm that you accept responsibility for disclosure under local rules and platform policies. |
| 关闭弹窗确认 / 取消 | 我确认自行承担披露责任并关闭 / 保留角标 | Accept responsibility and turn off / Keep badge |
| 已关闭状态 | 画面角标已关闭（隐式标识仍写入） | Visible badge off (implicit metadata active) |
| 下次合成生效提示 | 本次更改将在下一次合成时生效 | Changes take effect on the next assembly |

## 6. 键盘、读屏与组件复用

- **键盘操作**：`CustomCheckbox` 通过 `Space` 切换；CN 强制态 `aria-disabled="true"` 并由 `aria-describedby` 关联不可关闭原因；关闭弹窗遵循 `ConfirmDialog` 焦点陷阱、`Escape` 取消并归还焦点至开关。
- **读屏要求**：`badge_text` 原样输出；已确认关闭态清晰读出「画面角标已关闭，隐式标识仍写入」；错误使用 `role="alert"`。
- **组件复用**：复用 `Card`、`SurfaceWell`、`CustomCheckbox`、`ConfirmDialog`、`StatusBadge`、`NeutralBadge`、`RiskBadge`、`PrimaryButton`、`SecondaryButton`，**零新增共享 UI 组件**。
