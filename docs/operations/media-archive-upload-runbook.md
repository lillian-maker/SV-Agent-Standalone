# 商业媒体与构建产物迁出 Git 上传手册

> 状态：工具已在合成目录与本地桩服务上验证通过；**真实清单生成、上传与校验均为人工执行项（`DEC-M3-05`），agent 未读取 `outputs/` 或 `sites/viral-replication-workbench/dist/`，也未向真实对象存储上传或删除任何对象。**
> 关联审计：`TODO-P1-24` / `TECH-014` · 决策依据：`ADR 0006`（2026-12-26 修订）、`DEC-M3-05`、`DEC-M3-08`
> 占位符说明：`<ARCHIVE_COS_ENDPOINT>`、`<ARCHIVE_BUCKET>`、`<ARCHIVE_PREFIX>` 由云平台/运维负责人持有，严禁将真实桶名、AppID、AK/SK 写入文档、日志或提交。

---

## 1. 解除跟踪与留仓分类清单（已获批 Q2/Q3）

| 路径 | 处理方式 |
| --- | --- |
| `outputs/momcozy-content-assets/` | **整目录解除跟踪** → 归档至版本化私有 COS + 脱敏清单 |
| `outputs/kleanpal-pro-replication/` | **整目录解除跟踪** → 归档至版本化私有 COS + 脱敏清单 |
| `outputs/other_img/` | **整目录解除跟踪** → 归档至版本化私有 COS + 脱敏清单 |
| `outputs/pink-console-server-patches/` | **整目录解除跟踪** → 归档至版本化私有 COS + 脱敏清单 |
| `outputs/oumomo-reverse-engineering/evidence/fixtures/pulse-mix.png` | **单文件解除跟踪** → 归档至版本化私有 COS + 脱敏清单 |
| `sites/viral-replication-workbench/dist/` | **整目录解除跟踪** → 归档至版本化私有 COS + 脱敏清单（如需恢复展示站，参见 `tools/repo_slimming/build_workbench_site.py`） |
| `outputs/oumomo-reverse-engineering/` 其余 45 个文本/CSV/JSON 证据文件 | **保留在 Git 仓内**（净室小体积台账） |
| `tools/momcozy_assets/baselines/momcozy-m5-v1.json` | **保留在 Git 仓内**（无敏感内容固定基线） |

---

## 2. 前置条件

1. 云平台负责人已在私有对象存储创建/确认目标桶，并开启：
   - 关闭公共读、公共写、静态网站；
   - **开启版本控制（Versioning）**；
   - 开启服务端加密（SSE）；
   - 配置专用最小权限 CAM 子账号（仅允许目标 `<ARCHIVE_PREFIX>` 的 `PutObject`、`HeadObject`、`GetObject`，**禁止授 `DeleteObject` 给日常上传凭据**）。
2. 操作员在受信任本机准备一个包含目标提交的**完整克隆**（不含稀疏排除）。
3. 导出临时凭据环境变量（严禁写入 `.env` 或提交）：
   ```bash
   export REM_ARCHIVE_COS_SECRET_ID="<from-secret-manager>"
   export REM_ARCHIVE_COS_SECRET_KEY="<from-secret-manager>"
   ```

---

## 3. 步骤一：生成真实确定性 SHA-256 清单

- **执行人**：项目负责人 / 运维负责人（在完整克隆根目录执行）
- **命令**：
  ```bash
  BASE_SHA=$(git rev-parse HEAD)
  uv run --project apps/api python -m tools.repo_slimming.generate_manifest \
    --root . \
    --target outputs/momcozy-content-assets \
    --target outputs/kleanpal-pro-replication \
    --target outputs/other_img \
    --target outputs/pink-console-server-patches \
    --target outputs/oumomo-reverse-engineering/evidence/fixtures/pulse-mix.png \
    --target sites/viral-replication-workbench/dist \
    --cos-prefix "<ARCHIVE_PREFIX>" \
    --base-commit "${BASE_SHA}" \
    --out-json docs/operations/archive-manifests/media-archive-manifest.json \
    --out-csv docs/operations/archive-manifests/media-archive-manifest.csv
  ```
- **检查点**：退出码 0；输出 `total_files` 与预期跟踪文件数一致（`c1a22cb` 基线为 `2416 + 1 + 42 = 2459` 个文件）；检查 JSON 内无本机绝对路径或凭据。
- **回退办法**：删除新生成的 manifest 文件即可，零副作用。

---

## 4. 步骤二：演练上传与正式上传（支持断点续传）

- **执行人**：运维负责人
- **2a 演练模式（默认 dry-run，零网络写入）**：
  ```bash
  uv run --project apps/api python -m tools.repo_slimming.upload_archive \
    --manifest docs/operations/archive-manifests/media-archive-manifest.json \
    --root . \
    --endpoint "https://<ARCHIVE_COS_ENDPOINT>" \
    --bucket "<ARCHIVE_BUCKET>" \
    --checkpoint /tmp/archive-upload-checkpoint.jsonl
  ```
- **2b 正式上传**：
  ```bash
  uv run --project apps/api python -m tools.repo_slimming.upload_archive \
    --manifest docs/operations/archive-manifests/media-archive-manifest.json \
    --root . \
    --endpoint "https://<ARCHIVE_COS_ENDPOINT>" \
    --bucket "<ARCHIVE_BUCKET>" \
    --checkpoint /tmp/archive-upload-checkpoint.jsonl \
    --execute
  ```
- **检查点**：返回 JSON `"ok": true`、`failures: []`；如网络中断，直接重跑同一命令即可基于 `--checkpoint` 与远端 `HEAD`（`x-cos-meta-sha256`）断点续传。
- **回退办法**：目标桶为独立归档前缀且开启版本控制，不会覆盖线上业务前缀；如需重试，直接覆写新版本或更换新 `<ARCHIVE_PREFIX>`。

---

## 5. 步骤三：远端全量摘要校验（fail-closed）

- **执行人**：运维负责人（或独立复核人）
- **命令**：
  ```bash
  uv run --project apps/api python -m tools.repo_slimming.verify_archive \
    --manifest docs/operations/archive-manifests/media-archive-manifest.json \
    --endpoint "https://<ARCHIVE_COS_ENDPOINT>" \
    --bucket "<ARCHIVE_BUCKET>" \
    --receipt-out docs/operations/archive-manifests/media-archive-verify-receipt.json
  ```
- **检查点**：退出码 **必须为 `0`**；回执中 `"ok": true`、`"mismatched_files": 0`、`"missing_files": 0`、`"verified_files" == "total_files"`。
- **注意**：任一对象缺失、大小不一致或 SHA-256 不一致都会返回退出码 `1`，**严禁跳过校验直接合并解除跟踪 PR**。
- **回退办法**：查看 `failures[]` 列出的 `rel_path`，删除 `/tmp/archive-upload-checkpoint.jsonl` 中对应行并重跑步骤二与步骤三。

---

## 6. 步骤四：回填脱敏清单并放行草稿 PR 合并

- **执行人**：项目负责人
- **操作**：
  1. 确认生成的 manifest 与 verify receipt 中**不含真实桶名、AppID、AK/SK 或本机绝对路径**（若 `<ARCHIVE_PREFIX>` 为非敏感逻辑前缀则保留，否则脱敏）。
  2. 将脱敏清单与校验回执提交至解除跟踪草稿 PR（`sv/M3-7-untrack-media`），等待 fork CI（`pr-quick` 与 `main-full`）全绿。
  3. 仅在 **校验通过 + CI 全绿** 后才由负责人批准合并草稿 PR。
- **回退办法**：未重写 Git 历史前，合并后仍可 `git revert` 恢复全部 Git 索引跟踪。
