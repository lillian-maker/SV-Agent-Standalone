# 私有门禁运行手册（Private Gate Runbook）

> 依据：`docs/adr/0006-separate-public-synthetic-ci-from-private-asset-validation.md`、`DEC-M3-06`
> **警告**：本手册仅限授权人员在**受信任的私有 runner / 隔离预发环境**上人工执行。严禁将真实 Provider 凭据、真实商业素材路径、私有桶名或未脱敏回执提交至 Git 仓库或交给 GitHub 托管 CI。

## 1. 适用范围与前置条件

- **适用场景**：
  - 真实外部 AI Provider 付费受控冒烟（S1–S5 + FAST、11 Provider 只读探活）；
  - 真实商业素材库（`outputs/` / 私有版本化 COS）只读 Private Gate 校验；
  - 真实 OIDC/JWKS 与真实 COS 预签名回源联调。
- **执行前人工审批**：
  - 由 `release_signer` 批准单次预算上限与允许调用的 Provider 清单；
  - 确认目标环境 `REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED=false`（Wave-4 解锁前保持关闭）；
  - 确认被测提交已完成托管 CI `main-full` 全绿并记录 `subject_sha256`。

## 2. 执行步骤（人工操作）

1. 在受信任私有 runner 上检出冻结提交：
   ```bash
   git checkout --detach <SUBJECT_SHA>
   ```
2. 通过环境变量注入临时受限凭据（禁止写入磁盘或 `.env` 并提交）：
   - `REM_PAID_CALLS_ENABLED=true`（仅在获批测试租户上运行；跑完立即切回或吊销测试 Key）
   - `REM_VIDEO_PROJECT_BUDGET_MAX_*` 设为获批的最小测试硬顶
   - 只读 `COS` 凭据（素材校验用）
3. 执行只读探活与受控冒烟：
   - 对 11 个 Provider 逐个执行免费只读 `POST /api/desktop/v1/settings/providers/{key}/test`，核对零计费流水与脱敏文案；
   - 使用受控测试租户运行 `tools/production_smoke.py --base-url <STAGING_URL> --project-id <TEST_PROJECT_ID>`（禁止对生产真实客户数据运行）；
   - 如涉及真实素材库校验，执行 `tools.momcozy_assets.private_gate`（只读模式，不自动修复/删除/更新基线）。
4. 跑完后**立即吊销或轮换**本次使用的临时测试凭据，并确认测试账单未超获批预算。

## 3. 脱敏回执归档

将运行结果按 `private-gate-receipt.template.json` 整理为脱敏 JSON 回执，归档前逐项核对**不包含**：
- API Key / Token / Secret / 私有桶名 / 内网 IP / SSH 端口；
- 真实素材绝对路径、客户域名、媒体文件原始哈希（除非已由 `release_signer` 单独批准存放在受限私有仓）；
- 供应商内部 task id 或原始错误堆栈。

随后将脱敏回执引用路径填入 `docs/governance/acceptance/releases/<WAVE>/signoff-roster.json` 的 `evidence_refs`，供 `independent_verifier` 复核签认。
