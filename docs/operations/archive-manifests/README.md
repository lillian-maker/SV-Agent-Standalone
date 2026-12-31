# 商业媒体冷备清单占位目录（M3-7）

> **合并闸门**：在负责人/协调人确认私有版本化对象存储上传与 SHA-256 校验全部通过之前，**不得合并解除跟踪的草稿 PR**。

本目录仅保存冷备清单占位文件 [`media-archive-manifest.placeholder.json`](media-archive-manifest.placeholder.json)，不包含任何真实文件路径哈希、真实桶名、真实域名或真实凭据（遵守 `DEC-M3-05`）。

## 人工执行流程（见 `docs/operations/media-archive-upload-runbook.md`）

1. 在具备完整本地 `outputs/` 与 `sites/viral-replication-workbench/dist/` 的受控机器上生成真实清单（`tools/repo_slimming/generate_manifest.py`）。
2. 使用 `tools/repo_slimming/upload_archive.py`（先 `--dry-run`，再正式上传）上传至版本化私有对象存储 `<ARCHIVE_COS_BUCKET>/<ARCHIVE_COS_PREFIX>/`。
3. 使用 `tools/repo_slimming/verify_archive.py` 执行 fail-closed 逐对象 SHA-256 校验，留存脱敏校验回执。
4. 仅在回执 `ok: true` 且 `mismatched_files: 0`、`missing_files: 0` 后，由负责人批准合并本草稿 PR。
5. 合并后再按批准窗口执行历史重写预案（`docs/operations/git-history-rewrite-runbook.md`）并人工验证全新 `git clone < 50 MB`。
