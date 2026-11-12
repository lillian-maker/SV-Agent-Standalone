# 批次 4/5：sites/ + outputs/ + reports/ 体检清单（第一轮，未改任何代码）

- 日期: 2026-11-11 · 分支 audit/health-check-2026-11-10
- 范围: sites/ 56 + outputs/ 56 + reports/ 3 = 115 文件
- 方法: 2 个只读探查代理（sites；outputs+reports）+ 主线程复核（含实跑证据校验器、媒体体积、边界扫描）
- 标记: ✓核 = 我亲自复核过

## 汇总

| 类别 | 条目 | 可直接修 | 需要我审 |
|---|---|---|---|
| 坏掉 | 0 | 0 | 0 |
| 不一致 | 12 | 0 | 12 |
| 低效 | 3 | 0 | 3 |
| 不再需要 | 2 | 0 | 2 |
| **合计** | **17** | **0** | **17** |

**本批无「可直接修」条目**——全是静态产物、证据台账与叙述性文档，没有测试能证明改前改后等价，且多数改动触及证据记录。按你的判定规则一律归「需要我审」。

---

## ⚠️ 先撤回我批次 1 的一条误报

批次 1 我报的「docs/index.md:56-57,76 与 .ua/knowledge-graph.json 悬空引用两个从未提交的 reports/*.html」是**误报，正式撤回**。
- 真相：两个 HTML **存在且被跟踪**于 `docs/reports/momcozy-capability-fusion.html`、`docs/reports/viral-replication-plan.html`（✓核 `ls` + `git ls-files`）；`docs/index.md` 在 `docs/` 下，相对链接 `reports/*.html` 正确解析到 `docs/reports/*.html`。
- 我的错误：当时查的是仓库根的 `reports/`（只有 3 份日报），没有按 `docs/` 相对解析。图谱侧引用同样是 `docs/reports/...`，无悬空。

---

## 坏掉（0 条）

本批**零坏掉**。实证（✓核）：
- 证据校验器实跑：`validate_evidence.py ... --max-spend 980` → **`evidence valid`，退出码 0**
- 独立复算 `artifacts/hashes.csv` 全部 18 行 SHA-256 → **18/18 匹配**
- 两个 JSONL（45 行 / 22 行）逐行解析通过；manifest 引用的所有路径存在
- credit-ledger 27 行算术连续（980→670，累计 310 ≤ 980 上限），与 manifest 逐条一致
- sites：`index.html`/`deep-insight.html` 引用的 41 个唯一路径**全部存在**；19 个 JSON 全部解析通过；内联脚本解析通过；标签平衡；无悬空媒体
- 跨目录 60 条 `outputs/**` 引用全部有效；日报引用的 12 个 commit hash 全部可解析
- 边界扫描：跟踪文件无绝对本地路径、无硬编码凭据（`outputs/pink-console-server-patches/.../_deps.py` 的 `API_KEY = os.getenv(...)` 是环境变量读取，非泄漏）✓核

## 不一致（12 条）

### sites 侧

**1. README 的 current frontier 与站点台账矛盾 [需要我审] ✓核**
- 位置: sites/viral-replication-workbench/README.md:10（"Current frontier: `BV-P1-002` is locally verified"）vs 同文件同行的 BV-GATE-001 描述 + docs/brand-voice-social-case-expansion-tickets.md:17（"Current frontier：`BV-GATE-001`（awaiting_user_gate）"）
- 建议: README 改为 BV-GATE-001（ticket 状态由你确认，我不擅改）

**2. 站点 BV ticket 台账与仓库产品台账互不覆盖 [需要我审]**
- 位置: docs/product/viral-replication-execution.md（只跟踪 VR-P0…VR-P4 与 graph 门）vs sites/.../docs/brand-voice-social-case-expansion-tickets.md（7 个 BV ticket）
- 现象: 两套台账并行不相交——`grep BV-P0-001|BV-P1-002|BV-GATE-001|brand-voice-social docs/ AGENTS.md README.md` 零命中；站点侧"Goal status: complete"在产品台账无交叉印证
- 建议: 在产品台账加指针指向站点侧 BV 台账与 BV-GATE-001 的 awaiting 状态，或明确声明分属两套跟踪

**3. 同名 schema 的字段集不一致 [需要我审]**
- 位置: dist/cases/maternal-tiktok/data/social-resonance-map.json vs dist/cases/baby-reaction-diaper-change/data/social-resonance-map.json（同声明 `social-resonance-map/v1`，后者缺 proof_level/status/evidence_disposition/limitations）；brand-awareness-case/v1 亦反向缺字段
- 建议: 区分 schema 版本号，或同版本统一必填集

**4. media-review.json 的 kind 词表与 HTML 硬编码不符 [需要我审]**
- 位置: dist/cases/kleanpal/data/media-review.json（`intermediate_accepted/intermediate_not_adopted/final_screening/final_screening_silent`）vs index.html:706-713,981（硬编码 `accepted/not-adopted/final`；`caseKindLabel` 缺 `final_screening*` 映射）
- 建议: 统一词表或让 HTML 直接消费该 JSON

**5. ticket 声称的 Case Archive 筛选在站点不存在 [需要我审]**
- 位置: docs/tickets/brand-voice-social/06-*.md + spec §6.1 vs index.html:554-602（只有 case-switcher 5 tab + lane-strip，无 filter 控件）
- 建议: 补筛选或把 ticket 措辞改为"tab + lane 已区分轨道"（可能"筛选"被宽泛指 tab）

**6. 机制标签混用 [需要我审]**
- 位置: index.html:769（maternal-tiktok metrics 写"主机制：task bundle visibility"）vs 同 case 的 insight-brief.json:83（`primary_mechanism: proof-demonstration`）与 deep-insight.html:55（正确）
- 现象: task_bundle_visibility 是 changed creative dimension，非 primary mechanism
- 建议: 改为"主机制：proof-demonstration"

### outputs/reports 侧

**7. 数字人数量 20 vs 5 [需要我审] ✓核**
- 位置: outputs/oumomo-reverse-engineering/evidence/session-log.md:112（"站内素材库显示 20 个可选数字人"）vs reports/avatar-video-model-findings.md:5（"five named site avatars: Maya, Ben, Simone, Talia, Roy"）、reports/capability-map.md:15（"5 个站内数字人"）、config-snapshot 与 manifest 的 `AV-GATE.avatar_names`（5 个）
- 注: session-log 措辞是"素材库显示 20 个"，可能指另一 UI 视图（5 个命名 + 素材库）；需你判断是笔误还是口径不同

**8. 健康检查缓存命中时延 9.2ms vs 18.5ms [需要我审] ✓核**
- 位置: reports/Clone-项目日报-20261109.md:7 与 :26（"命中 9.2ms"）vs outputs/pink-console-server-patches/2026-11-09/INDEX.md:18 与 docs/operations/production-deployment.md:205（"命中 18.5ms"）
- 现象: 同一次 2026-11-09 的 /health 30s TTL 修复，冷态一致 2463ms，命中值两套；日报是唯一 9.2ms 来源
- 建议: 日报改 18.5ms 或注明两次读数

**9. 2026-08-14 后端用例数 97/97 vs 93/93 [需要我审]**
- 位置: outputs/oumomo-reverse-engineering/reports/final-acceptance.md:66 vs actual-validation-report.md:584（同日）
- 建议: 补时间戳或统一（可能是同日两次运行）

**10. Z03 预览计数 3 条 no-player vs 2 条 [需要我审]**
- 位置: reports/replica-experiment-findings.md:13 与 config-snapshots/replica-matrix.json notes（3 条）vs experiment-manifest.jsonl 的 `Z03.preview_observations`、两个 fixture manifest 的 `z03_preview_summary`（2 条；第 3 条是"刷新不可复现"，且 R-REVAL-001 复验那次才是 3 条）
- 建议: findings 改为"2 条 no-player + 1 条刷新不可复现"，或明确区分 Z03 与 R-REVAL-001

**11. 榜单一级品类数 30 vs 31 [需要我审]**
- 位置: actual-validation-report.md:113（30）vs reports/capability-map.md:7、config-snapshots/free-probe-2026-08-11.json、manifest `Z01.categories`（均 31）
- 建议: 确认是否含二级/合计，加限定词

**12. 复刻报价同一文档两套价 [需要我审]**
- 位置: actual-validation-report.md:359（§6.1：Mini+720P+15s=50、快速=75）vs 同文件 §13 与 manifest `R2-P01.quote_matrix`（mini_15s=25、fast_15s=60）、ledger 实扣 25
- 现象: 站点价目 08-10→08-12 确实变动（属实测事实），但同文档未标注"已变更"
- 建议: 加一句"价格已于 08-12 下调"

## 低效（3 条）

**13. sites/dist 的 69 MiB mp4（有意的发布面，仅建议压缩）[需要我审]**
- 位置: dist/cases/*/media/*.mp4（11 个 69.05 MiB）+ stills/*.png（10 个 6.85 MiB）= dist 76 MiB 的约 91%
- **重要前提**: `.gitignore` 显式反忽略 `!sites/viral-replication-workbench/dist/**` 并注释 "reviewed public static release surface"——**跟踪是有意设计，不是缺陷**；且 21 个媒体**全部被 HTML 实际渲染**（无纯留档媒体）
- 建议: 仅压缩（最可疑：kleanpal 3 个 22s review film 约 15.1 MiB，06/07 尺寸同 md5 不同、08 是 control 无口播版；可降码率或只留 1 control + 1 variant）；转码会改变已发布的媒体字节，归你审

**14. artifacts/hashes.csv 缺 U-B01 帧格行 [需要我审]**
- 位置: manifest 的 `U-B01.frame_grid_ref = artifacts/frame-grids/U-B01-grid.png`（文件存在、scorecards 引用），但 hashes.csv 无该行（收录了 R-B01-grid.png，未收 U-B01-grid.png / existing-replica-grid.png）
- 建议: 补 hash 行（完整性缺口，不影响校验器通过）

**15. HTML 内联 18 技能 + 8 工作流 + 5 案例数据 [需要我审]**
- 位置: dist/index.html（147KB，最长行 2137 字符 @:1063）
- 说明: buildless 静态站的有意设计（无构建步骤），非缺陷；拆分会引入构建
- 建议: 维持现状或注明设计意图

## 不再需要（2 条，删除一律需要你审）

**16. 两个孤儿 artifact-index.json [需要我审] ✓核**
- 位置: dist/cases/kleanpal/data/artifact-index.json、dist/cases/oumomo/data/artifact-index.json
- 依据: 全仓 `artifact-index` 只命中 index.html 的 CSS 类名 2 处（:132/:1060）与这两个文件自身；且内容与 index.html 内联的 `artifacts` 数组逐条重复（kleanpal 7 条、oumomo 4 条）
- 建议: 删除，或让 HTML 改为 fetch 消除双重事实源；若作为证据留档保留则在 README 注明

**17. 残留的已注册 git worktree `.claude/worktrees/agent-a5e5f98c1e631b24c`（本地，未跟踪）[需要我审] ✓核**
- 位置: 仓库内 `.claude/`（88MB）；`git worktree list` 显示其为注册 worktree（停在 eb59698），经 `.git/info/exclude:14` 本地忽略、`git ls-files .claude` 为 0
- 现象: 与 AGENTS.md "Work on main; do not create worktrees" 相悖；不属跟踪仓库缺陷，是本地环境残留
- 建议: `git worktree remove .claude/worktrees/agent-a5e5f98c1e631b24c`（我不擅自执行）

## 已检查干净（免重复排查）

- **sites 与 docs 双向引用全部有效**；sites/docs/** 内部链接（含 `../../../deep-insight.html`）解析正确；README 声称的 "18 skills / 8 workflow packs / 5 cases / 6 route questions" 与代码数组逐一吻合
- **无重复媒体**：11 个 mp4 md5 互异（06/07 字节数相同但 md5 不同）
- **outputs/ 证据台账自洽**（见"坏掉"节实证）；`fixtures/scoring-degradations/` 的 D-00 与 U-B01.mp4 字节相同是**受控降质语料的基准项**（manifest 标注 `byte_copy`），AGENTS.md 明确保护，不列为问题
- **reports/ 3 份日报是活跃的每日追加序列**（`.claude/scheduled_tasks.json` 中 id f2538019 的 `cron "23 20 * * *"` recurring 任务，飞书 + 仓内 md 双落点），格式一致（`lark_daily_report.py --md-check` 三份全 PASS），引用路径与 commit hash 全部有效，提交数读数是"截至成文时"快照语义（差值恰为各日报自身提交）——**不建议归档或清理**
- `backup_databases_to_cos.py`/`reconcile_pink_uploads.py` 不在仓内但 docs 明确其位置为服务器 `/opt/sv-agent/ops/`，非坏引用
- 代理原以为"lark_daily_report.py 生成 md 故格式可能漂移"——经核实该工具只写飞书 docx，md 由定时任务按模板手写，前提不成立
