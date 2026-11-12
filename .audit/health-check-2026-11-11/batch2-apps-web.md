# 批次 2/5：apps/web 体检清单（第一轮，未改任何代码）

- 日期: 2026-11-11 · 分支 audit/health-check-2026-11-10
- 范围: apps/web 74 文件（routes 33 / features 18 / test+config 23）
- 方法: 2 个只读探查代理（应用代码、测试+配置）+ 主线程复核
- 标记: ✓核 = 我亲自复核过

## 汇总

| 类别 | 条目 | 可直接修 | 需要我审 |
|---|---|---|---|
| 坏掉 | 5 | 2 | 3 |
| 不一致 | 9 | 0 | 9 |
| 低效 | 4 | 1 | 3 |
| 不再需要 | 4 | 0 | 4 |
| **合计** | **22** | **3** | **19** |

---

## 坏掉

**1. 证据页"打开对比"链接 query 参数名与目标页读取的不一致，链接必然失效 [需要我审] ✓核**
- 位置: apps/web/src/routes/EvidenceArtifactsPage.tsx:426（发 `?control=...&variant=...`）vs CompareVersionsPage.tsx:218-219（读 `left`/`right`）
- 现象: 两参数都取到空串，永远渲染"缺少 Control 或 Variant reference"。ScriptPage.tsx:118 用 `left/right`（该入口正常），测试也全走 left/right，故未被发现
- 建议: 统一参数名（建议证据页改发 left/right 或目标页兼容 control/variant），补一条 `?control=&variant=` 入口测试

**2. e2e 断言引用已删除的 "FACT SELECTION · 1" 眉题 [可直接修] ✓核**
- 位置: apps/web/tests/e2e/p0-success.spec.ts:16；文本已随 commit 62751bf 从 GenerateScriptPage 删除，src 中 0 命中
- 建议: 改为现存文本（如 `本次生成事实`）；验证需跑全栈 e2e（Docker 栈在跑）
- 附: 代理已核对其余 3 个 spec 的文本断言均存活

**3. window.confirm 锁定确认使 3 个 e2e spec 的锁定步骤静默失效 [需要我审] ✓核**
- 位置: p0-success.spec.ts:12-13、p0-validation-failure.spec.ts:8-9、p1-promotion-contract.spec.ts:10；ProductDetailPage.tsx:23 的 `window.confirm`（commit a6fef6f 加）
- 现象: Playwright 对未注册 dialog handler 的 confirm 默认 dismiss → 锁定 mutation 不触发 → "已锁定"断言失败；4 个 spec 均无 `page.on("dialog")`
- 建议: spec 注册 dialog handler；建立"confirm 变更必查 e2e"约定（涉及 3 个文件 + accept/dismiss 语义，归需要我审）

**4. GenerateScriptPage 与 VideoProjectPage 吞掉多个查询的错误态（同根因合并）[需要我审] ✓核（GenerateScript 0 处 isError）**
- 位置: GenerateScriptPage.tsx:55-60,175-233（product/pattern 失败 → 空下拉/误导性"没有可用事实"）；VideoProjectPage.tsx:219-229,516,594（review/budget/scenes 错误时区块静默消失、付费标记静默消失；对照同文件 receipts 有专门错误展示 :1019-1023）
- 建议: 补与 VideoProjectsPage/ProductsPage 一致的错误卡（行为新增，需确认文案）

**5. 测试"stops polling at validation_failed"并没有断言停止轮询 [可直接修]**
- 位置: src/routes/__tests__/generation.test.tsx:343-365
- 现象: 只断言终态 UI 文案，无读数冻结断言；终态停止/隐藏页暂停目前只有纯函数级覆盖（useJobPolling.test.ts:9），组件层无验证
- 建议: 终态后 fake timers 前进并断言 reads 不再增长；补隐藏页暂停渲染级测试

## 不一致

**6. JobPage 事件轮询与 useJobPolling 终态规则不一致：终态后每秒轮询直到关页 [需要我审] ✓核**
- 位置: JobPage.tsx:62-64（只停在 hidden 或 dispatch_dead_lettered）vs useJobPolling.ts:6（TERMINAL=succeeded/failed/validation_failed）
- 附带: :67-69 recordJobObservation 每次轮询都写 sessionStorage（last_read_at 恒变）
- 建议: 终态并入 refetchInterval（复用 TERMINAL 集合）；状态未变跳过写盘（是否保留事件流末次更新属产品判断）

**7. 证据面 localization 挂错码：前端写死的 EXPERIMENT_EVIDENCE_QUARANTINED 后端从不发送；后端实际发的 PRODUCT_TRUTH_EVIDENCE_QUARANTINED 前端无映射 [需要我审] ✓核**
- 位置: EvidenceArtifactsPage.tsx:114-120 ↔ evidence_workspace.py:1319-1328
- 影响: 隔离态 Product Truth 平面回退英文 limitations，中文文案永不命中
- 建议: 前端键改名；并核实实验面是否真有隔离态（当前实验面只有 unavailable）

**8. 同语义标签映射三个 SV 页面各写一份且译文已漂移；problemMessage/formatTime 等工具 4-5 处复制 [需要我审]**
- 位置: artifact 标签 MissionControlPage.tsx:72-93 / EvidenceArtifactsPage.tsx:15-36 / ApprovalReplayPage.tsx:14-24（"已验证"vs"已校验"等 4 组漂移）；problemMessage ×4、formatTime ×5
- 建议: 抽 labels.ts / 并入 client.ts

**9. video-project/video-projects 测试 fixture 逐字重复 + 同一 scenes mock 两种形状 [需要我审] ✓核**
- 位置: video-project.test.tsx:10,12,31 vs video-projects.test.tsx:15,154,173（step/project/NOW diff 为空）；video-scenes mock 形状漂移
- 建议: 提取共享 fixtures，scenes 保留一种权威形状

**10. "refetch 失败保留上次好数据"三页测同一契约却三种写法 [需要我审]**
- 位置: evidence-artifacts.test.tsx:354-372 自建内联 wrapper+直调 refetchQueries vs mission-control.test.tsx:553、approval-replay.test.tsx:309 用 TestApp+visibilitychange
- 建议: 统一触发方式，删除内联 wrapper

**11. window.confirm mock 清理三种风格并存，video-project.test.tsx 五处 stub 无清理（文件内泄漏）[需要我审]**
- 位置: video-project.test.tsx:253,298,883,956,1298（vi.stubGlobal 无 unstub）vs products/product-detail/settings-providers（afterEach unstubAllGlobals）vs task-inbox/new-task（spyOn+finally）
- 建议: 统一 afterEach(vi.unstubAllGlobals) 或 vite.config 加 unstubGlobals: true

**12. StoryboardReviewPage 直连 sessionStorage 无 fail-soft，存储禁用时点批准/拒绝直接抛异常 [需要我审]**
- 位置: StoryboardReviewPage.tsx:8-15；对照 operationRecovery.ts:45-51 的统一包装
- 注意: 违反 sv-agent AGENTS "storage denial fail-soft" 局部规则；但该页不在 SV-Agent feature 目录内
- 建议: 改用统一 fail-soft storage 包装

**13. VideoProjectPage 同一"能否运行"判定两份漂移实现 [需要我审]**
- 位置: VideoProjectPage.tsx:315-327（activeCanRun，autoAdvance 用）vs 397-407（canRun，按钮用）；asset 判定逐行重复
- 建议: 提前计算共享判定，防 autoAdvance 与手动按钮条件分叉

**14. CSS 硬编码色值绕开 platform-tokens（多文件）[需要我审]**
- 位置: index.css:33（#b84357 hover）、:59/:119（focus ring 重复）、:95-101（comparison 区块 20+ 硬编码复刻 status 语义）、:107；evidence-artifacts.css:127 与 mission-control.css:103（#d4ddd6 重复）
- 建议: 新增 hover/focus token；comparison 区块改用 status token（视觉改动需按 audit 复核三视口；decision-workbench.css 是 DEV-only 原型可豁免）

## 低效

**15. 上传素材成功后对同一 queryKey 双重刷新（refetch+invalidate）[需要我审] ✓核**
- 位置: VideoProjectPage.tsx:281-289；同页 retry 只 invalidate（:265-271）、run/skip/decide 只 setQueryData（:237-242）——同一 key 三种策略并存
- 建议: 删 `project.refetch()`，统一策略（删行，归需要我审）

**16. TaskInboxPage 每次 render 同步解析两份 sessionStorage envelope（全量校验）无 memo [可直接修]**
- 位置: TaskInboxPage.tsx:73-74；注释表明只有 clear 才需重读（draftTick 机制就是为此）
- 建议: `useMemo(() => read..., [draftTick])`，语义不变，套件可证

**17. PrototypeSwitcher keydown effect 无依赖数组，每次渲染重挂监听器 [需要我审]**
- 位置: PrototypeSwitcher.tsx:28-42；无 stale-closure 正确性问题，纯开销；无测试兜底
- 建议: 加 deps 或 ref 持回调

**18. products/new-task 测试交互序列逐字复制 10+/5+ 次 [需要我审]**
- 位置: products.test.tsx ×10 处三行序列；new-task.test.tsx ×5 处日期+双勾选
- 建议: 文件内 helper（两文件，归需要我审）

## 不再需要（删除一律需要你审）

**19. `--accent` 别名零消费者 [需要我审] ✓核**
- 位置: styles/index.css:5（注释称 deprecated aliases）；`var(--accent)` 全仓精确 0 命中（--accent-strong 仍在用）

**20. 证据页 nonEffectLabels 两个死键 [需要我审] ✓核**
- 位置: EvidenceArtifactsPage.tsx:94-102；`does_not_establish_production_acceptance` 后端全仓 0 命中；`does_not_decide_approval` 仅 mission_control 的 next_safe_action 使用、证据页不涉及

**21. 原型页仅 DEV 可达、无导航入口（A/B prototype 是否归档）[需要我审]**
- 位置: App.tsx:23-25,73；DecisionWorkbenchPrototypePage；grep 仅命中自身；文件头注释表明有意保留至原型归档
- 建议: 若 Variant C 已由 CompareVersionsPage 落地可归档；保留则现状可接受

**22. 仅模块内部使用却 export 的符号（4 个，非死代码只是多余导出面）[需要我审]**
- 位置: client.ts:769 safeJobPathFromLocation、browserTaskDrafts.ts:69、browserNewTaskDrafts.ts:201、operationRecovery.ts:5
- 建议: 去 export 或保留（useJobPolling.ts:19 的 export 有测试价值，保留）

## 已检查干净（免重复排查）

- **错误码对照（重点任务）**: 后端 11 个路由文件实际路径与 client.ts 逐一一致；fetch 全仓唯一一处（client.ts:785）无绕过；MissionControl blocker 码全表、Evidence 三码、Approval 五码、TaskInbox lane/reason 枚举全部对上；仅 #7/#20 两处漂移
- package.json 全部依赖有 import；App.tsx 路由引用全部 18 个页面；无未被路由的页面
- useJobPolling interval/backoff/终态/隐藏暂停正确且有测试；SV-Agent 四页确实只消费 GET；NewTask envelope versioned/bounded/closed-parse/fail-soft 均合规
- MSW setup 规范无泄漏；无 .skip/.only/固定 sleep；CSS 无死选择器（动态模板类名逐一验证）
- nginx.conf 与 Dockerfile/compose/后端 health 路径一致；fact-bound 契约断言只发 fact_bindings+幂等键
