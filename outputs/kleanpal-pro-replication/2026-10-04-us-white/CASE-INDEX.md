# KleanPal Pro 复刻案例 · 统一索引

> **状态横幅**：本地筛查研究工件（`scope: local_workflow_evidence_not_commercial_asset_release`）。
> 未经权利、商业、平台或发布批准；热度未获证实，**不得声称爆款**；成片不是操作教程或成品广告。
> 本目录是 gitignored 本地案例库，不随仓库提交；本索引是唯一推荐入口。

- 案例运行日期：2026-10-03 → 2026-10-07（参考筛选自 2026-09-27 起）
- 汇报单页：[report/kleanpal-case-brief.html](report/kleanpal-case-brief.html)
- 当前成片：review-film-v4（22 秒 · control/variant 两版）

---

## 1. 案例卡片

| 项 | 值 |
| --- | --- |
| 目标 | 用 FactFrame 工件链，把官方品牌片的 **experience-pov 机制**复刻为事实绑定、单变量可对照的本地审查片 |
| 参考 | 官网 KleanPal Pro 品牌片 27.966667s（sha256 `7904a8b1…`，来源 momcozy.com CDN） |
| 产品主体 | Momcozy KleanPal Pro · BS03 · SKU BS003-GW10NB-A · US White（product `f71ef3bc…` / snapshot `a23206f9…`） |
| 主机制 | experience-pov（生活任务引入 → 产品作为其中一段 → 生活收尾；无口播、无 CTA） |
| 结果 | 22.000s / 528 帧 / 24fps / 1080×1920 本地审查片 ×2（control、variant 仅镜头顺序不同） |
| 终审口径 | `screening_only_usable=true`；`final_product_demo_ready=false`（模型终审，1 次调用，4,937 tokens） |
| 诚实缺口 | 投片、启动演示、任何洗净效果**未演示**；小字/标签待人工比对；源素材授权未核验；发布未授权 |

## 2. 阅读路径（给汇报者）

1. **3 分钟版**：本页第 1 节 + 第 5 节（已证/未证/不可证）+ `report/kleanpal-case-brief.html`。
2. **10 分钟版**：加第 3 节阶段链 + `review-film-v4/acceptance-retrospective-v1.json`（复盘）+ `reference-performance-check-v1/reference-performance-check-v1.json`（热度核验）。
3. **全量版**：按第 3 节逐阶段下钻；证据哈希以 `reference-performance-check-v1/manifest.json` 与本目录各 `*-receipt.json` 为准。

## 3. 阶段链（工件 → 边界）

| 阶段 | 做了什么 | 关键工件（本目录内） | 边界/停止条件 |
| --- | --- | --- | --- |
| P0 参考准入 | 官网单品页取证；绑定 SKU 与白图组；选取官方品牌片与 12 帧/手册页作为参考板 | `official-reference-v1/`（W/V/M/D 系列素材、`reference-selection-report.json`）、`reference/`（`reference-restored.mp4`、`api-preview-receipt-v1.json`） | 官网视频≠TikTok 热门证据；复用权未核验 |
| P1 分解与机制 | 全参考声画经校准模型分解（27.97s 时间线）；音频单独盲复核；机制假设与禁止表层清单 | `analysis/decomposition-av-v2.json`、`analysis/pattern-hypothesis-v1.json`、`reference/decomposition-visual-v1.json` | 模型观察有范围；不编造 ASR/OCR；不把播放/情绪评价写成功效证明 |
| P2 商品事实 | 手动事实录入 + 交叉核验报告（9 候选事实、8 个推迟问题）；6 条事实确认（非锁定） | `product/`（`verification-report-v1.json`、`instructions-observation.json`、`terms-observation.json`、`BS03-US-manual.pdf`）、`product-confirmed-readback.json` | 仅 confirmed/locked 可支撑声明；说明书只支持操作/安全约束 |
| P3 分镜与批准 | 30 秒 8 镜无口播分镜 v1（获批准）→ 22 秒 6 镜 v2（缩减，获确认） | `storyboard-silent-v1.json`、`storyboard-user-approval-v1.json`、`storyboard-silent-v2.json`、`scope-reduction-user-approval-v1.json` | 附加式保留 v1；事实集合与 promotion=null 全程不变 |
| P4 媒体制作 | 三条线：生活镜头（VOD/Kling）、产品镜头（GG 3.0 图 + Kling 视频，v1–v5 迭代）、修复批（v6–v8） | `preproduction/`、`product-production-v1..v5/`、`product-repair-v6..v8/`（各含 preflight/预留/收据/终态） | 单次尝试 + 审查循环（模型审片 + 结构复核）；失败即停、同路由不重复重试 |
| P5 审片组装 | 逐镜选择与限制说明；v1→v4 渐进组装；音轨为程序化原创音乐；AI 水印全帧适配保留 | `review-film-v1..v4/`（v4 为当前：`kleanpal-variant-review.mp4`、`kleanpal-control-review.mp4`、`selected-takes.json`、`assembly-receipt.json`） | 编辑≠实物测试；模型审查≠物理操作证明 |
| P6 范围缩减与复盘 | 按用户确认移除 S03 精确投片与 S05 启动演示；停止对应生成路由；出具复盘 | `scope-reduction-user-approval-v1.json`、`review-film-v4/acceptance-retrospective-v1.json` | 减少范围是确认过的决定；不再重试相同生成路由 |
| P7 热度核验 | 对参考与 KleanPal 战役的 TikTok 公开面做有界只读核验（账号/播放列表/搜索/帖页） | `reference-performance-check-v1/`（主收据 + 10 播放列表 + 4 搜索 + 1 帖页 + `manifest.json`） | 参考片无 TikTok 帖身份可立；网格被 captcha 门控；**不得声称爆款** |

## 4. 版本沿革

**storyboard**：v1（30s/8 镜，批准）→ v2（22s/6 镜，缩减确认；v1 原样保留）。

**product-production / repair（产品镜头）**：

| 版本 | 对象 | 结果 |
| --- | --- | --- |
| production-v1→v5 | S02/S03/S05/S08 主关键帧与视频迭代（排水管位置、畸形手臂、悬浮篮架、错误按钮、冻结水流等问题的逐项修复） | v2 冻结制作合同；逐镜通过或登记限制 |
| repair-v6 | S05 重制（正确 Start/Pause 符号；屏幕未点亮——未杜撰 LED 状态） | 采用于 v3 审片 |
| repair-v7 | S02 分离水箱加水修复（v6 因“发明水壶把手”被拒后于 v7 通过）；S03 v6/v7 两版均未通过（篮架已装满／药片悬空） | S02 采用；S03 停止生成 |
| repair-v8 | S05 端点约束候选（源锚定 0:19 反馈）：标签像素复原 + 视频候选 | **未采用**：过渡读数未独立验证（限流）；按决定停止同路由重试（`v8-outcome.json`） |

**review-film**：v1 初版组装 → v2 选择更新 → v3 30s 八镜终检版 → **v4 22s 六镜缩减版（当前）**。v4 两版 sha256：variant `ec5d8fad…`、control `43cadb63…`（全文见复盘工件）。

## 5. 已证 / 未证 / 不可证

**已证（本地范围）**
- 工件链完整：参考→分解→机制→事实→分镜→媒体→审片→核验，各阶段有 preflight/收据/终态。
- 事实纪律：3 条 selected 事实 + 3 条 excluded + promotion=null 全程未变；审阅模型输出未提升新事实。
- 技术规格：22.000s / 528 帧 / 24fps / 1080×1920 / aac；0 占位；AI 水印保留。
- 账号级公开数据：@momcozyofficial 654 视频 / 576K 粉丝 / 2.4M 赞（仅语境）。

**未证（保持开放）**
- 参考片的 TikTok 帖级身份与热度（网格 captcha 门控；未绕过）。
- 机身小字/警示标签与实物比对；S01 未展示完全倒空（限制说明在片内）；S07 轻微漂移。
- 源素材与品牌元素的商用/发布权利（源视频仅作机制研究、未入片；成片仅限本地，发布未授权）。

**不可证 / 明确不成立**
- “爆款/热度”表述；对照实验的因果或转化效果（变体设计存在，未作为计分实验执行）。
- 任何洗净率、杀菌、省时数字（prohibited claim groups 全表见 `storyboard-silent-v2.json`）。

## 6. 成本与凭证

- 缩减轮（v4 组装）：新增生成调用 0；终审 1 次模型调用 = 4,937 tokens。
- 关键读数样例：预演批次 review 13,843 tokens；v8 批次 review 42,933 tokens（含 1 次限流）。全案例 token 未做逐批汇总，读各收据。
- 费用：VOD/MMU 收据普遍 `billing_state: unknown`；精确计费需在腾讯云侧导出账单。用户已明确“费用不构成阻塞”。
- **凭证提醒**：本案例使用过的服务端凭据按用户计划在工作收尾后由用户在服务端删除/轮换。

## 7. 证据与哈希

- 本案例阶段工件无统一总清单；两个最完整的哈希面：
  - `reference-performance-check-v1/manifest.json`（16 个文件逐个 sha256）
  - `evidence-inventory.json`（早期阶段 18 个文件；未覆盖后期产物，属时点快照）
- 参考片与成片关键哈希见第 1、4 节及各阶段收据。

## 8. 维护规则

- 新增阶段/版本一律**追加式**：新目录或新编号（如 repair-v9、review-film-v5），不改写旧工件。
- 本索引更新时：同步 `report/kleanpal-case-brief.html` 的对应数字；不得把“未证/不可证”项写成已证。
- 对外引用口径固定为：**本地筛查研究、非教程、非广告、不可发布、不得声称爆款**。
