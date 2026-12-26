# D-77 验收账本与四方签认填写说明

本目录承载 `SV-Agent` 的 `D-77` 验收账本模板、伴随四方签认名册模板以及受信任私有门禁手册。

> **重要原则（DEC-M3-06 / DEC-M3-11）**：
> - 仓库内的 `*.template.json` 所有签认人字段必须保持 `null`，**严禁填入任何伪造占位自然人 ID**（如 `person:tbd`、`person:placeholder`）。
> - `Sage-Native-soul` 锁定的 `sage-acceptance-ledger-v1.schema.json` 顶层设置了 `"additionalProperties": false`，不包含 `D-77` 正文要求的 `maker`、`sage_integrator`、`release_signer`、`subject_sha256`、`conflict_declaration`。因此本仓采用双文件结构：
>   1. `acceptance-ledger.json`：严格遵守锁定 Schema，零多余字段；
>   2. `signoff-roster.json`：承载四方角色、`subject_sha256`、`conflict_declaration`、`authority_basis`、`evidence_refs` 与防自签校验。
>   - 针对 Schema 的上游勘误提案见审计仓 `04-execution/proposals/soul-acceptance-ledger-schema-errata.md`。

## 1. 四方角色与互斥规则（D-77）

| 角色键 | 中文名称 | 职责 | 互斥限制 |
| --- | --- | --- | --- |
| `maker` | 制作方 | 能力制作与维护（AI 起草须具名人类制作人） | **不得与 `independent_verifier` 为同一自然人或同一会话** |
| `sage_integrator` | Sage 接入方 | 契约接入与宿主联调（允许与制作方兼任） | **不得与 `independent_verifier` 为同一自然人或同一会话** |
| `independent_verifier` | 独立验收方 | 依据冻结合成环境与真实证据独立复验签认 | 须声明无利益冲突 |
| `release_signer` | 发布签认方 | 以企业方名义批准版本发布 | — |

## 2. 正式验收填写流程

1. 为待验收版本创建目录（例如 `docs/governance/acceptance/releases/R-Wave-3/`），从本目录复制：
   - `acceptance-ledger.template.json` → `acceptance-ledger.json`
   - `signoff-roster.template.json` → `signoff-roster.json`
2. 计算被验收构建/提交的 SHA（`git rev-parse HEAD` 的 40 位十六进制 commit SHA，或发布镜像/归档的 64 位 SHA-256），写入 `signoff-roster.json` 顶层与四个角色项的 `subject_sha256`。
3. 填写 `acceptance-ledger.json`（仅使用锁定 Schema 允许的字段），确保 `skipped_contract_tests` 为 `0`，并区分：
   - `synthetic_sandbox_verified_pending_human_signoff`（自动沙盒验证完成，待真人签认）
   - `human_signed_off`（独立验收人真人签认完成）
4. 由四方角色各自填写 `signer`（格式 `person:<ascii-slug>`）、`authority_basis`、`scope`、`signed_at`（ISO-8601 UTC）、`conflict_declaration`、`evidence_refs` 与（可选）`session_id`。
5. 执行严格校验：

```bash
uv run --project apps/api python -m tools.ci.check_acceptance_ledger \
  --strict \
  --soul-root "$SOUL_CONTRACTS_ROOT" \
  --ledger docs/governance/acceptance/releases/R-Wave-3/acceptance-ledger.json \
  --roster docs/governance/acceptance/releases/R-Wave-3/signoff-roster.json \
  --expected-sha256 "<被验收的 commit SHA 或构建 SHA-256>"
```

## 3. CI 常驻校验

- 模板自检（`pr-quick` 与 `main-full` 均执行）：校验模板零多余字段、无伪造签认人、且 `skipped_contract_tests === 0`。
- 若仓库内存在 `docs/governance/acceptance/releases/*/acceptance-ledger.json`，`main-full` 会自动对每份正式账本执行 `--strict` 校验。

## 4. 私有门禁

真实付费 Provider 与真实商业素材的验证**禁止**在 GitHub 托管 CI 上执行。请按 [private-gate-runbook.md](private-gate-runbook.md) 在受信任的私有 runner 上由人工运行，并按 [private-gate-receipt.template.json](private-gate-receipt.template.json) 归档脱敏回执。
