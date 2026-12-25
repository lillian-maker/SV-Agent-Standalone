# 视频项目失败恢复设计（D-1）

> 日期：2026-12-25
> 状态：阶段一/二/三已实施（阶段一/二：`POST /retry-failed`、`revise` 非终态驳回、失败项目 UI 恢复闭环；阶段三 / M1-3：0020 迁移、`retry-failed` 单事务检查 video/image/TTS、`GET/POST /reconciliations` 不可变人工对账 API 与 `VideoStepReconciliationPanel` 前端面板，见 [ADR 0009](../adr/0009-paid-submit-fencing-and-reconciliation.md)）
> 范围：`POST /retry-failed` 失败步骤重试、`revise` 非终态驳回、失败项目 UI 恢复闭环
> 代码事实来源：`apps/api/app/domain/video/projects.py`、`apps/api/app/application/video_project_executor.py`、`apps/api/app/application/video_project_journal.py`、`apps/api/app/api/routes/video_projects.py`、`apps/api/app/worker/tasks.py`

## 问题与目标

步骤失败即整个项目 FAILED 终态（`fail_current_step` 把项目和步骤同时置 FAILED，状态机没有任何出口），Gate 驳回同样置 FAILED 终态（`approve_current_gate("rejected")`）。用户已付费的关键帧/片段/TTS 产物全部作废，只能新建项目重新付钱。付费护栏文档承诺"已提交任务可恢复"，UI 与后端均未兑现。

目标：在不破坏 append-only 事件账本、`submit_attempted` 防重复付费边界、revision 乐观锁和显式事务纪律的前提下，给失败项目一条受控恢复路径，给驳回一条非终态路径。

## 状态机变更（domain/video/projects.py）

### 1. 失败重试 `retry_failed_step`

- 前置：项目 `status == FAILED` 且当前步骤（`current_step_index` 所指）`status == FAILED`。`current_step_index` 在失败时不前移，所以天然指向失败步骤。
- 效果：当前步骤整体重置为全新 `VideoProjectStep`（PENDING，output/error/started_at/finished_at 清空），项目回到 RUNNING，revision +1。
- 驳回产生的 FAILED（当前步骤是 COMPLETED 且 `output.gate_decision == "rejected"`）不适用此路径，走下面的 `revise`。
- 终态护栏不变：COMPLETED 项目无出口；只有 FAILED 可恢复。

### 2. 非终态驳回 `revise` 与终态归档 `rejected`

- `approve_current_gate` 的 decision 域为 `approved | rejected | revise`。
- `rejected`（前端文案「终止归档」）：项目进入终态归档（`FAILED` 且当前步骤 `gate_decision == "rejected"`，不可恢复、不可重试）。可通过 `POST /api/v1/video-projects/{project_id}/duplicate` 复制为全新的 `DRAFT` 项目重新运行。
- `revise`（前端文案「退回修改」）：保留上游步骤（`index < current_step_index`）输出，将当前 gate 步骤及所有下游步骤重置为 `PENDING`（清空 output 与 started/finished），项目回到 `RUNNING`。用户可在重跑前通过 `PATCH /api/v1/video-projects/{project_id}/brief` 调整补充说明。已消耗的付费次数和预算计数保持在 append-only 事件账本中不清零。
- 驳回理由 `gate_rationale` 不进被清空的 output，改存入事件账本，历史不丢。

### 3. 事件账本（append-only，不覆盖历史）

新增事件类型（沿用 `video.project.*` 命名空间，写入 `append_event`）：

- `video.project.step_retry_requested`（step_key、触发者、时间）
- `video.project.gate_revise_requested`（step_key、rationale、时间）

事件是事实源；步骤重置是投影。恢复动作的"谁、何时、为什么"永远可回放。

## 恢复语义与付费边界（executor，关键设计点）

执行器（`video_project_executor.py`）已具备幂等恢复能力，设计不新建机制，只把现有分支语义化：

- **journal 有提交记录（`submitted_task` 非空）**：重跑进入现有的 resume 分支，拿已有 `submission` 直接 `service.complete(...)`，不重新提交、不二次扣预算。覆盖"提交成功但轮询超时/落盘失败/服务重启"的场景。
- **journal 只有 attempt 标记（`submit_attempted` 为真、`submitted_task` 为空）**：现有行为是 raise `VIDEO_SUBMIT_UNRECONCILED`（或 `IMAGE_SUBMIT_UNRECONCILED` / `TTS_SUBMIT_UNRECONCILED`）。`retry-failed` 在 `FOR UPDATE` 事务内统一检查视频、图像与 TTS（按 `input_digest` 隔离）的未对账状态，命中时返回 409 并引导通过人工对账 API/面板处置。
- **无 attempt 记录（提交前失败）**：凭证缺失、预算拒绝、输入校验失败等，直接安全重试。重试前重新执行 `_check_budget` 与凭证解析（worker 现有路径），fail closed 语义不变。

图像（`image_submit_attempted`）与 TTS（`tts_submit_attempted`）步骤遵循同一三分支语义。

## API 契约

### `POST /api/v1/video-projects/{project_id}/retry-failed`

- 鉴权与现有 run/skip/approve 一致；body 为空。
- 200：项目已恢复 RUNNING、步骤 PENDING，返回 `VideoProjectOutput`（与 run-next 相同的投影形状）。
- 409 `INVALID_VIDEO_PROJECT_TRANSITION`：项目非 FAILED，或 FAILED 由驳回产生（提示用 revise），或当前步骤非 FAILED。
- 409 `VIDEO_SUBMIT_UNRECONCILED`：attempt 未对账，拒绝自动重试。
- 409 `VIDEO_PROJECT_REVISION_CONFLICT`：并发恢复（沿用 `_conflict` 映射）。
- 恢复成功后是否自动派发 worker：与 `run-next` 对称，恢复后**不自动开跑**（用户需显式点"运行下一步"），因为失败原因可能仍需用户处置（改素材、改文案）。

### `POST /api/v1/video-projects/{project_id}/approve` 扩展

- `VideoProjectDecisionInput.decision` 增加 `revise`；`rationale` 在 revise 时必填（非空白）。
- revise 成功返回 200 与 RUNNING 投影；其他错误沿用现有 409 映射。

## 前端（apps/web）

- 失败项目死胡同替换：`项目已结束，没有可执行的下一步` 改为恢复区：失败步骤 key 与错误码、"重试失败步骤"按钮（调 retry-failed，成功后页面进入 RUNNING 常态）、错误码为 `VIDEO_SUBMIT_UNRECONCILED` 时按钮替换为"需人工对账"说明。
- Gate 决策区在 驳回 旁增加 退回修改（revise），二次确认文案说明"当前步骤将重跑，上游已付费产物保留"。驳回（终态）保持现有确认与文案。
- 付费提示延续：revise 后重跑当前步骤若是付费步骤，动作条沿用"含 N 次付费调用"。

## 测试计划（test-first）

- 领域单测：`retry_failed_step` 合法/非法前置全组合；`revise` 保留上游步骤、清空当前步骤、事件写入；`rejected` 旧行为回归。
- executor/集成：三分支恢复语义（resume 已有 submission、attempt 未对账 fail closed、无记录干净重试）；预算在重试时重新校验。
- API 集成：200/409×4 状态码与 problem details 形状；revise 的 rationale 必填。
- 前端：失败项目恢复区渲染、重试后进入 RUNNING、未对账状态文案、revise 按钮与确认。

## 分阶段实施

1. 阶段一：领域 + 事件 + API + 测试（无 UI）。
2. 阶段二：前端恢复区与 revise 入口 + 测试 + 浏览器复验（用本地 mid-pipeline 项目制造真实失败）。
3. 阶段三（M1-3，已完成）：`video_project_submit_attempts`、`video_project_reconciliations`（append-only 触发器）、`GET/POST /api/v1/video-projects/{project_id}/reconciliations` 与独立前端组件 `VideoStepReconciliationPanel`（支持 `attach_task_id` 恢复轮询与 `confirm_not_charged` 解冻并返还 `paid_submits`；对外响应脱敏仅返回 `has_external_task_id`）。

## 明确不做

- 不自动重试（恢复后必须人工触发下一步）。
- 不允许 COMPLETED 项目任何逆向迁移。
- 不碰 `rejected` 终态语义与付费护栏 fail closed 语义。
- 不新建去重机制（复用 journal `submitted_task` resume 分支）。
- 不在本批做 attempt 对账工具、批量恢复、管理后台。
