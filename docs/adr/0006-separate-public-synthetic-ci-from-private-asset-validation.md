---
status: accepted
---

# 公开合成 CI 与私有资产验证物理隔离

Momcozy 真实素材库包含 gitignored 商业媒体与本地证据，不能交给公开仓库的 runner、cache 或 artifact。公开 GitHub-hosted CI 因此只执行可提交的 Synthetic Fixtures 与静态检查；真实库由受信任本机的只读 Private Gate 对 projection-digest-bound 固定基线、新鲜 Aggregate Index 和既有 canonical current release 做一致性验证，并只产生不含路径、标识或媒体 hash 的 Gate Receipt。

曾考虑让 public repository 使用 self-hosted runner 访问真实库，或只保留人工全库命令。前者会把 fork/PR 代码引入持有私有数据的执行环境，后者无法形成持续回归信号；两者都不满足边界。物理隔离的代价是公开 CI green 不能证明 244 个真实 Bundle 通过，本地 Gate Receipt 也不能证明 Commercial Approval、部署或生产验收。合法扩库必须单独评审并版本化更新固定基线；Private Gate 和调度器不得自动发布、修复、删除或更新基线。

## 2026-12-26 修订说明（M3-7 / `TODO-P1-24` / `TECH-014`）

- **历史偏离记录**：2026-12-05 曾通过 `.gitignore` 反忽略将 `outputs/momcozy-content-assets/`、`outputs/kleanpal-pro-replication/`、`outputs/other_img/`、`outputs/pink-console-server-patches/`（约 938.69 MB）以及 `sites/viral-replication-workbench/dist/`（约 76.21 MB）直接跟踪入仓，导致托管 CI checkout 拉入商业媒体与私有案例资产，偏离了本 ADR “商业媒体不进入托管 runner”的原始边界。
- **纠正措施**：
  1. 交付仓体瘦身工具集 `tools/repo_slimming/`（清单生成、支持演练与断点续传的私有 COS 上传、fail-closed 摘要校验），仅在合成目录与本地桩服务验证；
  2. 真实清单生成、上传至版本化私有 COS 与全量 SHA-256 校验按 `DEC-M3-05` 由人工执行（手册见 `docs/operations/media-archive-upload-runbook.md`）；
  3. 通过独立草稿 PR（`sv/M3-7-untrack-media`）从 Git 索引移除上述商业媒体、补丁快照、`outputs/oumomo-reverse-engineering/evidence/fixtures/pulse-mix.png` 及 `sites/viral-replication-workbench/dist/`，仅保留 `outputs/oumomo-reverse-engineering/` 45 个小体积净室文本/CSV/JSON 证据与 `tools/momcozy_assets/baselines/momcozy-m5-v1.json`；
  4. 在上传校验通过并合并解除跟踪 PR 后，由管理员按批准窗口执行历史重写预案（`docs/operations/git-history-rewrite-runbook.md`），彻底恢复托管 CI 纯合成检出边界（目标 `< 50 MB`）。
