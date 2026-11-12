# 批次 5/5：docs/ + .agents/ + 根文件 体检清单（第一轮，未改任何代码）

- 日期: 2026-11-11 · 分支 audit/health-check-2026-11-10
- 范围: docs/ 171 + .agents/ 221 + 根文件（AGENTS.md/CONTEXT-MAP/README/.github 等）
- 方法: 3 个只读探查代理（docs 主干、docs research/decisions/archive、.agents）+ 主线程复核（CI 状态实查、图谱新鲜度、能力图核对）
- 标记: ✓核 = 我亲自复核过

## 汇总

| 类别 | 条目 | 可直接修 | 需要我审 |
|---|---|---|---|
| 坏掉 | 5 | 0 | 5 |
| 不一致 | 10 | 0 | 10 |
| 低效 | 1 | 0 | 1 |
| 不再需要 | 3 | 0 | 3 |
| **合计** | **19** | **0** | **19** |

本批无「可直接修」：文档状态头修订、CI 配置、图谱重扫都需要你确认方向；纯文档改动没有测试兜底。

---

## 🔴 坏掉（5）

**1. CI 自 2026-11-07 起连续红灯 45 次，前端门禁与 e2e 在 CI 从未运行 [需要我审] ✓核（全审计最大发现）**
- 位置: .github/workflows/ci.yml（env 块无 REM_CREDENTIAL_ENCRYPTION_KEY）；失败点 apps/api/tests/integration/api/test_billing.py:24
- 根因链: ci.yml 从未设置 `REM_CREDENTIAL_ENCRYPTION_KEY`（grep 0 次）→ CI 内 `PUT /settings/providers/tencent_vod_aigc` 因 cipher 缺失返回 503 → 3 个 billing 测试自引入起必挂 → "Backend migration and checks" 步骤失败 → **Frontend checks / Browser E2E 步骤从未执行**（被上游掩盖；批次 2 的两条 e2e 断言失效因此从未暴露）
- 证据: `gh run list` 共 47 次运行仅 2 次绿（2026-10-20/22）；2026-11-07 起连续 45 次失败，日志均为同 3 个测试 `assert 503 == 200`；本地 `.env` 有该 key（1 次）所以本地基线全绿
- 影响: testing.md 详述的 CI 门禁实际失效 19 天；web lint/typecheck/test/build/e2e 的 CI 保护形同虚设
- 建议: ci.yml env 加 `REM_CREDENTIAL_ENCRYPTION_KEY: test-only`（与 production_smoke 的测试值同风格）；修后 e2e 失败会随即暴露，需与批次 2 #2/#3 一并修；CI 配置变更归你审

**2. testing.md 生产 smoke 命令缺 `/console` 前缀，按文档执行会打到旧站后端 [需要我审] ✓核**
- 位置: docs/development/testing.md:744（`--base-url https://video.luteos.com`）vs docs/operations/production-deployment.md:96,111（`/console`）
- 现象: production_smoke.py 直接拼 `/health/ready`、`/api/v1/video-scenes`（production_smoke.py:33-34）；生产 nginx 把 `/` 与 `/api/` 给粉色旧站，SV-Agent 在 `/console/`
- 建议: testing.md:744 改 `/console` 并注明原因

**3. .agents 两个 skill 引用的 `docs/agents/*` 从未存在（条件性断链）[需要我审]**
- 位置: .agents/skills/setup-matt-pocock-skills/SKILL.md（9 处写入目标）、code-review/SKILL.md:13,29
- 现象: `git log --all -- docs/agents/` 为空（从未存在非被删）；setup 是"运行才生成"、code-review 有 fallback，今天不断链；但先跑 code-review 会缺权威文件
- 建议: 可不改；或统一写入目标到现行惯例位置

**4. diagnosing-bugs 的 `scripts/hitl-loop.template.sh` 解析基准不明确 [需要我审]**
- 位置: .agents/skills/diagnosing-bugs/SKILL.md:35,64；实际文件在 skill 目录下
- 现象: 仓库根无 `scripts/`；同家族 viral-video-deep-insight 用显式全路径，两种风格并存
- 建议: 统一路径写法

**5. .ua 能力图落后 HEAD 两个提交 [需要我审] ✓核**
- 位置: .ua/meta.json（gitCommitHash=8a125b0, lastAnalyzedAt=2026-11-09T18:40Z）vs HEAD=56f9c07
- 现象: 之后 d9f3534/56f9c07 新增 4 个跟踪文件（platform-tokens.css、platform-visual-unification-plan.md、pink INDEX、日报）未入图；图谱节点 0 悬空（✓核 2348 文件节点全部存在），但按 AGENTS.md 门禁"长文档变更后应刷新"
- 建议: 走一次 full Understand scan（含中文 review）；重扫动作归你审

## 🟡 不一致（10）

**6. docs/index.md:38「四个领域上下文」vs CONTEXT-MAP「五个」[需要我审] ✓核**
- CONTEXT-MAP.md:3 + docs/contexts/ 5 个目录；viral-replication 加入后 index 未更新

**7. model-routing-plan.md:5 状态头「fallback 路由尚未接入运行时」与正文/代码矛盾 [需要我审]**
- 同文件 §7 说已实现；代码 tasks.py:286,324 已装配 FallbackScriptProvider

**8. model-routing-plan 声称的视觉备选 hy-vision-2.0-instruct 未注册为路由 [需要我审]**
- MODEL_ROUTES 只有 script.generate/text.generate；视觉走 text.generate，代码 fallback 是 deepseek-v4-flash

**9. s1-s6-video-pipeline-design.md 自相矛盾：Phase 0 称"尚未写 ADR"，ADR 0008 已 accepted [需要我审]**
- :204 vs docs/adr/0008（2026-11-06 accepted）；:188 端口图仍标 poyo/Seedance，实际 tokenhub_video.py

**10. platform-visual-unification-plan.md:4「方案待批准」但 Phase A-C 已在 main 实施并部署 [需要我审] ✓核**
- d9f3534 提交信息明写 "Phase B of the platform visual unification plan"；56f9c07 归档 Phase C 部署记录；index.md:24 同步落后

**11. video-project-failure-recovery-design.md:4「实施前以本文为准」但 D-1 已实施 [需要我审] ✓核**
- 42d20b5（2026-11-10）实现 retry-failed/revise/UI 恢复闭环并改了本文档；index.md:23 同步落后

**12. production-architecture.md:4「尚未实施」vs §11 Phase 1 COS 双写已实现 [需要我审]**

**13. ADR 0008:44「motion-control 不可执行」已失效且无修订注记 [需要我审]**
- tokenhub_video.py 已实现 motion control，2026-11-09 生产 S3 跑通；ADR 0007 有补记惯例，0008 没有

**14. ask-matt 自称「本仓库所有 skills 的路由器」，实际只覆盖 35 个 bundle skill [需要我审] ✓核**
- .agents/skills/ask-matt/SKILL.md:3 frontmatter；全文对 9 个 factframe-*、14 个 viral-*、顶层路由 $factframe-workflows 零提及（grep 0 行）
- 建议: description 收窄为 bundle 路由器并指回 $factframe-workflows

**15. shared-scorecard.md / shared-artifact-contracts.md 对按 SOP 执行的 agent 不可发现 [需要我审]**
- pack README + 7 个 SOP + skill-map 零引用；唯一引用来自 pack 外（viral-video-deep-insight/SKILL.md:41）

## 🟠 低效（1）

**16. teach/GLOSSARY-FORMAT.md 是孤立支持文件 [需要我审]**
- SKILL.md 引用另外 3 个 FORMAT 文件唯独漏它；全 .agents 无引用。补一行链接或删

## ⚫ 不再需要（3，删除一律审）

**17. SV-104 规划文档孤儿 [需要我审]**
- docs/product/sv-agent-sv104-planner-orchestrator-plan.md：全仓 0 入链、未入 index；内容已被 sv-agent-implementation-tickets.md §SV-104 承接；文内唯一未勾选项实际早已发生
- 建议: 收录进 index 并勾掉完成项，或标注"已由 tickets 承接、仅存档"

**18. .agents 11 个零引用 skill，其中 3 个技术栈不匹配 [需要我审]**
- 三重证据（零引用+无路由+无文档提及）: loop-me、claude-handoff、scaffold-exercises、migrate-to-shoehorn、setup-ts-deep-modules、setup-pre-commit、writing-shape、writing-beats、writing-fragments、git-guardrails-claude-code（ask-matt 单列见 #14）
- 其中 3 个在本仓库不可运行: migrate-to-shoehorn（npm 包 @total-typescript/shoehorn）、setup-ts-deep-modules（TS 脚手架，apps 是 Python）、scaffold-exercises（pnpm ai-hero-cli 课程域）✓核 migrate-to-shoehorn 0 引用
- 其余 8 个属 2026-10-21 整体导入的预置库（.source.json 佐证），保守保留可接受

**19. docs/archive/methodology-bundles/2026-09-23-scheme-a/.agents/ 是 103 文件的完整分叉快照 [需要我审]**
- 与现行 .agents 同路径 21 个文件已漂移、缺 30 个现行条目；属有意 dated archive 且 authority order 最低，但建议 archive README 加"非权威、勿路由"声明，防 agent 加载入口误指

## ✅ 已检查干净（免重复排查，覆盖面大）

- **docs/index.md 69 条相对链接全部有效、0 悬空**；根 AGENTS.md 13 条路由全部存在且描述相符
- **testing.md 93 个命令路径引用全部存在**；provider-settings 11 个 provider 与 credentials.py 逐一对应；模型路由表四处一致、与 VIDEO_ROUTES 一致
- SV-201~205 端点/文件与 tickets 状态一致；写侧"待接线"文档如实标注（不算撒谎）；system-overview 运行组件与 compose 服务一一对应
- 244/235/12/198 与 QA 数字在四处文档一致无漂移；TTS voice 六处一致
- **evidence-index.md 全部台账路径存在**；leap 报告数字全部复算正确（22=7+9+6、Top10 8,878=86.09% 等）；6 份 decision 抽查的表名/路由/migration/错误码全部与代码吻合
- archive 文档全部正确标注"非权威"，活跃文档引用 archive 仅 3 处且均为历史口吻；CONTEXT-MAP 五上下文与目录一一对应
- **.agents 僵尸 workflow 为零**（7 个 pack 三路入口齐全）；内部链接全部有效；58/58 SKILL.md frontmatter 合法、58/58 有 openai.yaml；fixtures 26 个与 README 矩阵 1:1；factframe references 无复制漂移
- 仅 .ua 图谱落后（见 #5），且图谱节点 0 悬空
