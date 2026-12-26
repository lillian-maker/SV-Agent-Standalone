# Git 历史重写瘦身预案（仅文档，严禁自动执行）

> 状态：**预案文档（未执行）**。`M3-7` 会话未安装/未运行 `git-filter-repo`，未强推任何分支，未改写任何历史。
> 关联审计：`TODO-P1-24` / `TECH-014` · 决策依据：`ADR 0006`（2026-12-26 修订）、`DEC-M3-05`、`DEC-M3-08`

---

## 1. 批准窗口与执行责任（执行前必须由人工填实）

| 字段 | 填写内容 |
| --- | --- |
| 执行人（仓管理员） | `待指定` |
| 复核人（独立确认） | `待指定` |
| 批准维护窗口（UTC） | `待批准` |
| 影响仓库 | fork `lillian-maker/SV-Agent`；若后续同步上游 `zjgulai/SV-Agent`，须上游管理员另行批准 |

---

## 2. 硬性前提（任一不满足严禁开始）

1. **上传校验通过**：`docs/operations/media-archive-upload-runbook.md` 全部步骤完成，且 `verify_archive.py` 退出码 `0`、`mismatched_files=0`、`missing_files=0`。
2. **解除跟踪 PR 已合并**：草稿 PR `sv/M3-7-untrack-media` 已确认通过校验并合并进集成分支 / `main`。
3. **所有开放 PR 已处理**：相关分支全部已合并或关闭；无未合并的长周期特性分支。
4. **离线镜像全量备份完成**：
   ```bash
   git clone --mirror <TARGET_REPO_URL> sv-agent-pre-rewrite.git
   git -C sv-agent-pre-rewrite.git bundle create ../sv-agent-pre-rewrite.bundle --all
   git bundle verify ../sv-agent-pre-rewrite.bundle
   sha256sum ../sv-agent-pre-rewrite.bundle > ../sv-agent-pre-rewrite.bundle.sha256
   ```
   将 bundle 与 `.sha256` 存至私有离线/冷备位置（独立于被重写仓库）。

---

## 3. 冻结写入通知模板

维护窗口开始前 24 小时发送至全部协作者并开启分支保护：

> 【写入冻结通知】仓库将于 `<START_UTC>` 至 `<END_UTC>` 执行历史瘦身重写（剥离已归档至私有对象存储的 `outputs/` 商业媒体与 `sites/viral-replication-workbench/dist/`）。冻结期间请勿推送任何分支、勿合并 PR、勿创建新 tag；窗口结束后请按 §6 **重新克隆**，禁止对旧本地克隆直接 `git pull` 或 `git push`。

---

## 4. `git-filter-repo` 精确命令与剥离路径

在**全新镜像克隆**目录中执行（不要在日常开发目录中操作）：

```bash
git clone --mirror <TARGET_REPO_URL> sv-agent-filter-work.git
cd sv-agent-filter-work.git

git filter-repo --invert-paths \
  --path outputs/momcozy-content-assets/ \
  --path outputs/kleanpal-pro-replication/ \
  --path outputs/other_img/ \
  --path outputs/pink-console-server-patches/ \
  --path outputs/oumomo-reverse-engineering/evidence/fixtures/pulse-mix.png \
  --path sites/viral-replication-workbench/dist/
```

保存 `git-filter-repo` 自动生成的提交映射表：

```bash
cp .git/filter-repo/commit-map ../sv-agent-commit-map-$(date -u +%Y%m%d).txt 2>/dev/null \
  || cp filter-repo/commit-map ../sv-agent-commit-map-$(date -u +%Y%m%d).txt
```

验证剥离结果：

```bash
git log --all --stat -- \
  outputs/momcozy-content-assets/ \
  outputs/kleanpal-pro-replication/ \
  outputs/other_img/ \
  outputs/pink-console-server-patches/ \
  outputs/oumomo-reverse-engineering/evidence/fixtures/pulse-mix.png \
  sites/viral-replication-workbench/dist/ | head -n 20
# 预期：完全无输出
```

确认无误后再在批准窗口临时放开保护并强制推送（**仅管理员在窗口内手工执行**）：

```bash
git push --force --all origin
git push --force --tags origin
```

随后立即恢复分支保护。

---

## 5. 提交哈希变化影响矩阵

| 受影响对象 | 是否受哈希变化影响 | 处置方案 |
| --- | :---: | --- |
| `contracts-pin.json`（钉扎 `Sage-Native-soul` `04204b9a`） | **否** | 引用的是灵魂仓 SHA，不受本仓历史重写影响 |
| `docs/governance/acceptance/`（`acceptance-ledger.json` & `signoff-roster.json`） | **是** | 若重写前已签认，须用 `commit-map` 留档原对应关系并对重写后的 `HEAD` 重新锚定/重签 `subject_sha256` |
| 审计仓 `Audit-SV` 中的基线引用（如 `8d4b4c6d`、`defeae9`） | **是** | 永久归档 `sv-agent-commit-map-*.txt` 与 bundle 摘要；新报告引用新 SHA 并注记历史映射 |
| 镜像仓库 `sha-<commit>` 标签（`release-images.yml`） | **是** | 保留既有线上镜像 tag 不删除；在重写后 `HEAD` 触发一次新构建并推送新 `sha-<new-commit>` tag |
| `.ua/meta.json` `gitCommitHash` | **是** | 历史重写完成后在全新克隆上重跑一次 `/understand --full --language zh` 并提交更新 |
| GitHub 既有 PR / Commit 评论与外部链接 | **是** | 旧 SHA 短链可能仍指向 GitHub GC 前的孤立提交，但不再属于主分支；在发布说明中附 `commit-map` 索引 |

---

## 6. 重写后克隆、fork、上游处理与人工体积验收

1. **所有开发者本地克隆**：严禁 `git pull` / `git merge` 旧历史（会把已剥离的 ~1 GB 大对象重新带回历史）；统一备份本地未提交补丁后**删除旧目录并重新克隆**。
2. **fork 与上游同步**：若仅在 fork 重写，先确认上游管理员策略；若两端均重写，保持独立核对 commit-map 并由双方管理员同步分支保护。
3. **全新克隆 `< 50 MB` 人工验收（`DEC-M3-08`）**：
   ```bash
   git clone <TARGET_REPO_URL> sv-agent-fresh-verify
   du -sh sv-agent-fresh-verify/.git sv-agent-fresh-verify
   git -C sv-agent-fresh-verify rev-list --objects --all \
     | git -C sv-agent-fresh-verify cat-file --batch-check='%(objecttype) %(objectsize) %(rest)' \
     | awk '/^blob/ {print $2, $3}' | sort -nr | head -n 20
   ```
   检查点：全新完整克隆总体积（含 `.git`）**`< 50 MB`**，Top-20 最大 blob 中**零商业媒体/视频/压缩包**。
4. 验收通过后移除临时验证目录，并通知协作者解除写入冻结。

---

## 7. 回退办法

若强制推送后发现缺失文件、历史异常或 CI 不可恢复故障：

1. 立即维持写入冻结。
2. 从 §2 离线保存的 `sv-agent-pre-rewrite.bundle` 恢复完整镜像：
   ```bash
   git clone --mirror sv-agent-pre-rewrite.bundle sv-agent-restore.git
   cd sv-agent-restore.git
   git push --force --all <TARGET_REPO_URL>
   git push --force --tags <TARGET_REPO_URL>
   ```
3. 校验关键分支 SHA 与备份记录完全一致后解除冻结并复盘原因。
