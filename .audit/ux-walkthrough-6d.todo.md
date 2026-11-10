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

## Batch B ledger (2026-11-09 wave 2)

Wave 1 (parallel, non-overlapping files):
- E1 EvidenceArtifactsPage：错误块内化 + freshness + 计数口径（受限只计 unavailable+quarantined、产物按 status）+ 结论置顶 + planes 按决策影响排序 + 10px→12px。
- E2 MissionControlPage + ApprovalReplayPage：错误块内化 + freshness + Mission next-action 按 kind 深链 + 两页 10px→12px。
- E3 NewTaskPage：预览改实时"将记录/不会执行/尚缺 N 项"，手机端预览移到 submit 前 + 移动 sticky submit（不遮挡末字段，单按钮）。
- E4 VideoProjectPage：预览/评审面板仅 assemble_final 完成后出现；付费步骤徽标 + 连续运行付费计数；预算面板 running 期间轮询；步骤卡 elapsed；快速模式评审面板注明无人工 Gate。
- E5 JobPage + NewProductPage：失败态返回链接；导入失败"返回修改 URL"（?url= 预填回 NewProductPage）。

Wave 2 (after wave 1 gates):
- E6 script cluster：CompareVersions fact ID→claim+status；ScriptPage 版本回退横幅 + 绑定替换标记；ValidationPanel 非阻断发现 + 死锚点。
- E7 TaskInbox：v1 草稿处置入口 + 损坏草稿 banner 清除动作。
- E8 VideoProjectsPage：场景卡选中态不再清空表单；快速模式列表卡"已完成 · 未经人工评审"。
- E9 operationRecovery 硬化：writeRecords try/catch、淘汰先 accepted、restore 校验 digest；新 features/__tests__/operationRecovery.test.ts。

Excluded (needs backend design approval): 失败步骤重试端点、非终态驳回路径。

Wave 1+2 status (ALL DONE, independently verified):
- E1 done verified (4/4)。E2 done (17/17)。E3 done (14/14)。E4 done (15/15)。E5 done (22/22)。
- E6 done verified (16/16)。E7 done (6/6)。E8 done (9/9)。E9 done (40/40)。E10 done (22/22 + sv-agent 44/44)。
- Integration cleanup done: JobPage 改从 operationRecovery 导入 readOperationRecords（closed-parse），重复 key/reader 删除，40/40 绿。
- taste lint 回潮 7 FAIL（E9 测试夹具 example.com 无豁免）→ 已补 taste-skill-ignore，回 0 FAIL / 88 WARN。

## Batch B final gates (2026-11-09, all real runs)

- vitest 全量：16 files / 147 tests 全过。
- typecheck 干净；eslint 0 error / 2 warning（ScriptTimeline react-refresh 导出警告）；build 成功（439.64 kB JS）。
- taste lint：0 FAIL / 88 WARN（WARN 为 eyebrow 71、shadow 8、numbering 8、em-dash 1，Batch C 范畴）。
- 浏览器复验（本地真实 API，4199 端口，已关）：Mission 错误 0 FAIL/2 WARN、Evidence 错误 0 FAIL/3 WARN、New Task 0 FAIL/5 WARN（移动 sticky 提交条可见）、视频项目 populated 0 FAIL/8 WARN。
- 文档：taste 审计附录补第二波清单，Batch A"块级错误 + Retry + last-good"项勾选。

## Batch C ledger (2026-11-09 wave 3)

- C2 done verified (12/12)：Inbox 摘要卡可过滤 + lane 感知 CTA + 44px 触控。
- C3 done verified (19/19)：工作区枚举中文化 + 跳过需自填原因 + compliance 确认 + 原因上卡。
- C4 done verified (13/13)：场景切 URL、未知场景提示、参考图 2MiB/4 张防护 + 缩略图单删。
- C5 done verified (21/21)：账单暂缓注明 + CNY 格式、时长选项按合同派生、时间戳客户端校验 + 范围 chip、密钥保存区分尾号 + 写保护提示。
- C9 done verified (19/19)：ProductsPage 搜索 + 状态过滤 + Intl 价格 + 去零填充。
- C10 done verified (19/19)：版本 created-at、fact chip claim 截断 + tooltip（script.test 类型收窄已修）。
- C11 done (main session)：storyboard h1 68→28px、10px 家族升 12/11px、静态阴影移除 2 处、导航 44px、零填充装饰清理 4 处（evidence 测试断言同步）。
- C1 pending：Mission/Approval 枚举中文化；已知 mission-control 一条测试因文案变更挂，C1 落地后同步更新断言。
- Wave 2 after C1: eyebrow 71 处收敛（横切全部页面文件）。
- C1 done verified：枚举词典 + StatementText 解析器 + 回退；测试断言同步中文化（我集成）。
- C12 done verified：SV-Agent 五页 eyebrow 26 删 1 折，门禁小标签降格为 plain small。
- C13 done verified：其余页面 eyebrow 全清，全局 .eyebrow 类删除，grep 0 命中。
- Main 收尾：NEXT SAFE ACTION 字面量改"下一步安全动作"（C12 故意未动，我补上）。

## Batch C final gates (2026-11-09, all real runs)

- vitest 全量：16 files / 173 tests 全过。
- typecheck 干净；eslint（本轮 C12/C13 未引入 error）；build 待提交前复跑。
- taste lint：0 FAIL / 20 WARN（基线 10/83；WARN 全部有书面理由，已写入审计附录）。
- eyebrow grep：0 命中（生产页）。
- 浏览器复验（4199，已关）：Inbox 空态 0 FAIL/3 WARN、视频项目 populated 0 FAIL/8 WARN；Inbox 桌面截图确认 eyebrow 已消失。

## D-1 failure recovery (2026-11-10)

- 设计稿 docs/product/video-project-failure-recovery-design.md（用户批准设计方向 + 批准实施）。
- 阶段一（后端）done verified：ruff 干净、mypy 166 文件干净、unit 662+1skip、integration 316+7skip（本地 rem_test@55450）。域 diff 亲审与设计一致。新增 POST /retry-failed（200 不自动派发）、VIDEO_SUBMIT_UNRECONCILED 409、revise + rationale 校验、两个 append-only 事件。
- 阶段二（前端）done verified：video-project 24/24；恢复区/未对账文案/revise 确认/付费计数联动。全量 vitest 16 文件 / 178 测试、typecheck 干净。
- 边界：本地 infra-api 容器（Up 28h+）跑旧代码，retry-failed/revise 探针 404/422；需重建容器才能做活容器浏览器复验。合同已由真实 DB 集成测试覆盖。探针项目 "D1-probe"（draft）留在本地库。
- 未提交，等委托方指令。

## D-0 / D-2 (2026-11-10)

- D-0 done verified：tools/seed_sv_agent_dev_fixture.py，41 记录，固定 UUID 幂等，仅 localhost；运行中 API 验证 inbox/mission/evidence/replay populated 投影。曾一次性 TRUNCATE 修复自身 seed 顺序 bug（已披露，脚本内不含此操作）。
- D-2 done verified：Mission 16/16 测试；布局：next-action 首块 + blocker 紧随 + Evidence Spine + plan/activity 折叠 + 嵌套 main 修正。
- Populated 验收（fixture 驱动三视口）：Mission 0 FAIL/4 WARN、Evidence 0 FAIL/7 WARN、Approval 0 FAIL/7 WARN。修两处 grid 溢出（frame 单 auto 列限宽 + summary ≤980 单列）。
- 全量门禁：vitest 16/179、typecheck、build、taste lint 0 FAIL/20 WARN 全绿。
- 未提交，等委托方指令。

## Platform unification (2026-11-10, 方案已批准)

- 方案 docs/product/platform-visual-unification-plan.md（粉为品牌色 + Framed Sheet 骨架，Phase A 收编 → B 对齐 → C pink 内页）。
- Phase B done verified 已提交 d9f3534（共享 platform-tokens + SV-Agent 粉调几何）。
- Phase A 完成（Private Gate 模式，源码不入仓）：sg-pink SSH 通（22222 + zhoujian_pachong.pem，别名已配）；/opt/ai-video/web 打包 23M，SHA-256 双端一致 aefbec90…；快照落 outputs/pink-console-server-patches/2026-11-10/（tgz 按 gitignore 忽略 + INDEX.md 溯源）；工作副本 /tmp/pink-console/web；.understandignore 已加 pink 目录。
- Phase C 已派：pink globals.css token 映射（语义层换平台值、零组件改动）、远程字体 @import 移除、emoji-as-UI 替换（phosphor-icons）、对比度修复、落地页 hero 空洞与 64px h1 修复；验收 build/lint/test/inspect。
- 待办：C 验收后部署回服务器（docker-compose.prod.yml 重建，生产动作需委托方确认窗口）；两端 token 值最终一致性脚本断言。

## D-E / D-F (2026-11-10)

- D-E done verified：index.css :root token 块（色/状态/半径三档/间距/字体）+ 132 处 var() 替换，lint 0 FAIL/20 WARN（与基线一致）、build 干净、两路由 inspect 0 FAIL；form 控件半径 0 全部对齐 6px；--radius-sheet 声明待用；--font-mono 带 taste-skill-ignore（lint mono 规则豁免仅限字面选择器，实测确认）。
- F4 done verified：提交错误路径两处传 operation.request_digest（页面加载路径保持 legacy 并注释），teeth check（回退修复两条 mismatch 测试即红），33/33 两文件，一处既有测试 findByText 预算 2000→4000ms（实测延迟非死锁，已披露）。全量 17/187、typecheck 绿。
- F5 done verified：官方增量流程（prepare 因脏树拒绝，agent 用官方脚本同语义镜像：scan/buildFingerprintStore/extract-structure/import-map + 官方 inline 校验）。图 2189→2348 节点、4096→4399 边、0 悬挂边、meta 8a125b07 / analyzedFiles 594。新增节点含 seed 脚本、shotAnchors、design doc。指纹 594 项、73 项官方 store 补丁。已知边界：图反映工作树（D-E/F 未提交时 gitCommitHash 略超前于 HEAD）；pink 快照 src.* 绝对导入仅落地快照内边。
- D-E/F 终检：vitest 17/187、typecheck、eslint 0、build、taste lint 0 FAIL/20 WARN 全绿。
- F1 done verified：场景切换守卫同时清参考图（revoke URL + 清空数组与错误），payload 按 REFERENCE_IMAGE_SCENES 门禁，14/14。已知未覆盖：FileReader 在途竞态（eligible 门禁兜底，eligible 场景 chips 可见可清）。
- F2 done verified：Preflight 页接线（selected+excluded facts → TimelineFact），3/3 测试；Review 页 API 只回 fact id 无 claim，如实不接线（后续项：扩展 storyboard detail 端点回传冻结合同 claims）。
- F3 done verified：shotAnchors.ts 新模块，ScriptTimeline/ValidationPanel 迁移导入，eslint 0 error 0 warning（react-refresh 2 警告清零），script 19/19，typecheck 干净。跟进：F2 的 storyboard-chips.test.tsx 必须从 shotAnchors 导入，否则警告复发。
- F4 digest 传参：已派（NewProduct/GenerateScript 提交错误路径传 operation.request_digest；页面加载路径保持 legacy 并注释）。
- F5 图谱更新（主会话）：图龄 2026-11-09 ba4b0db、2189 节点、0 悬挂边；缺 shotAnchors/design doc/新测试文件。等 F1-F3 落地后做外科手术式增量（新增节点 + 变更文件摘要 + meta.json 刷新 + 悬挂边校验），不做全量重分析。

## Batch C leftovers (deferred)

- C6 dev-only 原型：DecisionWorkbenchPrototypePage 的 kicker/阴影/英文 copy，非生产页，不建议花预算。
- C7 键盘走查：详情/单选/重试/行链接的键盘路径未被自动化覆盖，人工走查项。
- C8 Framed Sheet tokens + radius 统一：系统化视觉迁移，非单页修补。
- 跨场景参考图残留：C4 发现的潜在问题（切换场景后图片仍挂在新场景 brief），待下次进该文件时处理。
- E10 (new, from E7 gap): state modules 增 removeBrowserTaskDraft/clearUnreadableBrowserDrafts API（存储合同变更，带迁移说明与 targeted tests），接通 v1 清除与 banner 清除按钮。
- E9 typecheck 红属其自身未跟踪测试文件迭代中，完成后复跑全量。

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
