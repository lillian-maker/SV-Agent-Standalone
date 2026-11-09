# 工作台 UX 走查 session ai-video-6d 2026-11-09

- [x] Read the Principles section of the poteto-mode skill.
- [x] Phase A: Frame (adopted prior session predicate, see below).
- [ ] Phase B: Design the workflow.
- [ ] Phase C: Run the loop.
- [ ] Phase D: Keep the audit trail (.audit/ux-walkthrough-6d.tsv).
- [ ] Phase E: Verify and hand back.

## Done predicate (falsifiable)

每条发现带 file:line 复现、严重程度、六维分类。P0/P1 由子 Agent 修复后：目标测试全绿（含 task-inbox 两条红契约）、lint/typecheck/build 通过、taste lint FAIL 数下降且不新增。未做真实浏览器验证的页面不声明视觉验收。

## Baseline (pre-change)

- vitest: 13 files, 69 passed / 2 failed（均为 task-inbox.test.tsx 未提交红契约：503 不得显示假 0 与空态；真空列表必须显示真 0）。
- taste lint: 10 FAIL / 83 WARN（FAIL: emoji-as-UI 1、placeholder-data 8、gradient 1；WARN: eyebrow 69、shadow 7、numbering 6、em-dash 1）。
- Shell 仍是 FactFrame 主品牌 + 720px 以下导航 display:none（旧审计 P0 未修）。

- [x] Phase B: Design the workflow (units below).
- [x] Phase C: Run the loop.
- [x] Phase D: Keep the audit trail (.audit/ux-walkthrough-6d.tsv folded into this file).
- [x] Phase E: Verify and hand back.

## Final gates (all real runs, 2026-11-09)

- vitest 全量：14 files / 87 tests 全过（基线 13 files / 71 tests，2 失败）。
- typecheck 干净；eslint 干净；vite build 成功（427.51 kB JS / 53.99 kB CSS）。
- taste lint：0 FAIL / 83 WARN（基线 10 FAIL；10 个 placeholder-data 以 taste-skill-ignore + 书面理由豁免）。
- inspect 三路由 0 FAIL：Task Inbox 空态 4 WARN、New Task 6 WARN、视频项目 populated 8 WARN（WARN 书面理由已写入 taste 审计附录）。
- U7 实现偏差：useBlocker 在 BrowserRouter 下不可用（非 data router），改为 capture 阶段点击拦截 + beforeunload；12/12 测试过。

## Deferred with reason

- .ua 知识图谱再生成：本轮为原地编辑 + 一个新增测试文件（product-detail.test.tsx），无路径/模块/依赖变更；understand 全量重分析成本高，延到下次结构性变更一并跑。无悬挂边风险。
- Mission Control / Evidence / Approval populated 视觉验收：SV-Agent 表为空且前端不可创建 Task，不制造 fixture。
- 后端恢复闭环（失败步骤重试、非终态驳回）：需设计批准，已在报告列出。

## Unit ledger

- U1 TaskInbox 503 假 0/假空态 + last-good 时间戳。范围 TaskInboxPage.tsx + task-inbox.css。契约：两条红测试。已派出 poteto-agent。
- U2 Shell 收敛（SV-Agent 主身份、移除渐变、≤900px 横向滚动导航）。范围 App.tsx + index.css。待审计结果合并后派出。
- U3 Mission Control ✓ emoji → 文本徽标。已落，U3 测试 9/9，lint emoji FAIL 清除。
- U4 operationRecovery 4xx 不得标记"请求状态未知"。已派出（operationRecovery.ts + NewProductPage/GenerateScriptPage + 两测试）。
- U5 锁定/清除确认。已落，6/6；修复 products.test 锁冲突测试补 confirm stub（已修复）。
- U6 评审驳回确认 + verdict fail 禁用"通过"。已落，11/11。
- U7 New Task 离开拦截 + beforeunload。已派出（NewTaskPage + new-task.test）。
- U8 主会话：工作区 micro-label FAIL 已修复（budget/quality/receipt/billing 标签改 12px 句首式 + nav-muted 对比度），inspect 1 FAIL → 0 FAIL。
- U9 待审计汇总后可选项：Evidence 计数口径、Mission next-action 深链、四页 freshness、10px 文本。本轮预算内不做，入报告批次。

## Coordination

lute-ba session idle 3d, mid-task on same audit; my SendMessage claiming apps/web write ownership was HELD (different permission mode), not delivered. Collision risk low but real; keep diffs minimal and scoped. Prior session's uncommitted red tests are the Task Inbox fix contract; preserve them.

## Principles applied

Guard the Context Window: 三 agent 并行读码，主线程只留摘要。Sequence Verifiable Units: 基线先行，每组修复独立验收。Prove It Works: 以测试与 lint 数字为准，不认自报。Experience First: 严重度按用户认知负担排，不按装饰数量排。
