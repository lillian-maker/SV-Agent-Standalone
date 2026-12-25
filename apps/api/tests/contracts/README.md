# Sage Epoch 1.4 契约测试框架说明

本目录放置本仓对 `Sage-Native-soul` Epoch 1.4 锁定契约（仓根 `contracts-pin.json`，共 44 份文件）的零跳过消费者契约测试。

## 1. 铁律：始终 fail-closed，零 skip，零占位

- 无论是否设置 `SAGE_REQUIRE_CONTRACTS=1`，只要 `SOUL_CONTRACTS_ROOT` 缺失、目录无效、缺少 `docs/contracts/contracts-pin.json` 或任一文件 SHA-256 与 `contracts-pin.json` 不匹配，测试一律**直接失败**（绝不调用 `skip` / `xfail`）。
- 尚未实现的适配能力**不要**在这里写被跳过或恒真的占位测试；对应契约的消费者测试必须随实现一起提交。
- CI 中严禁使用 `verify-pin.mjs --worktree`；检出灵魂仓必须按 `contracts-pin.json#soul_commit` 固定提交。
- `SOUL_CONTRACTS_ROOT` 必须指向 `Sage-Native-soul` **仓库根目录**（即包含 `docs/contracts/contracts-pin.json` 与 `scripts/dev/verify-pin.mjs` 的目录，而不是 `docs/contracts/` 子目录）。

## 2. 公共加载器 API

### 后端（`apps/api/tests/contracts/loader.py`）

- `load_consumer_pin()`：读取仓根 `contracts-pin.json`。
- `get_soul_contracts_root()`：校验并返回 `SOUL_CONTRACTS_ROOT` 对应的根目录 `Path`，缺失时抛 `ContractRootError` 并给出可直接复制的 `export` 命令。
- `list_pinned_contracts(kind=None)`：按 `kind` 列出已锁定的契约条目。
- `resolve_contract_path(relative_file)` / `load_contract_bytes` / `load_contract_text` / `load_contract_json`：强制校验路径在 44 份锁定集合内、不越出 `SOUL_CONTRACTS_ROOT` 且 SHA-256 精确匹配。
- `load_schema(relative_file)` / `check_schema(schema)` / `build_validator(schema)`：复用 `jsonschema`（dev 依赖 `Draft202012Validator` + 严格 ISO-8601 `date-time` `FormatChecker`）。
- `apply_fixture_mutations(record, mutations)`：按灵魂仓夹具约定执行 `set` / `remove` 变异，不修改原对象。

### 前端（`apps/web/src/contracts/loader.ts`）

- 不新增任何 npm 依赖；提供 `loadConsumerPin`、`getSoulContractsRoot`、`listPinnedContracts`、`resolveContractPath`、`loadContractText`、`loadContractJson`、`sha256Hex`。
- 前端只做契约加载、哈希、pin 完整性与基础 Schema 指针检查；完整的 JSON Schema Draft 2020-12 与夹具校验统一放在后端 `test_schemas_and_fixtures.py`。

### 网关 / 基础设施（`infra/tests/`）

- 复用 `apps/api/tests/contracts/loader.py`，放置入口路由契约（`sage-ingress-routing-contract-v1.schema.json`）与 Nginx 配置校验测试。

## 3. 谁加哪份契约的测试

| 会话 | 落点 | 应新增的契约测试 |
| --- | --- | --- |
| `M2-1`（框架） | `apps/api/tests/contracts/`、`apps/web/src/contracts/`、`infra/tests/` | `contracts-pin.json` 完整性、44 文件加载与哈希、3 类篡改拦截、22 份 Schema 合法性、16 份 `schema_ref`/夹具校验、`gate-result.json` 与灵魂仓证据包同口径校验 |
| `M2-3` | `apps/api/tests/contracts/` | `sage-desktop-bearer-v1`（RS256/ES256 JWKS、scope、426 版本底线）、`X-Billing-Account` fail-closed、`sage-identity-provisioning-v1` 注销永久墓碑 `401 desktop-token-revoked` |
| `M2-4` | `apps/api/tests/contracts/`、`apps/web/src/contracts/__tests__/`、`infra/tests/` | `sage-error-codes-v1` 131 错误码信封与映射、`/mcp/v1` 11 闭合工具注册表、`.sagepack` Ed25519 签名与验签、`sage://` 深链白名单、Nginx 入口路由契约（`sage_no_query`、`/.well-known/*`、`/mcp/v1`、`Authorization` 剥离/恢复、`add_header`） |
| `M2-5` | `apps/api/tests/contracts/`、`apps/web/src/contracts/__tests__/` | `sage-d04-05-seller-sanitization-v1` 24 条卖家脱敏规则（公开路由与错误信息零 `hard_block` 命中） |
| `M2-6` | `apps/api/tests/contracts/` | `sage-operating-scope-v1` 6 维 `StoreExecutionScope`、`sage-access-plan-v1` / `sage-access-receipt-v1` 状态机、`sage-matter-event-replay-v1` `RG-01..07`/`RT-01..05` 连续序列与 `stream_digest`、`sage-governance-signoff-v1` 三权互斥 |
| `M2-7` | `apps/api/tests/contracts/` | 商品事实快照与视频项目绑定相关契约测试 |
| `M2-9` | `apps/web/src/contracts/__tests__/` | 模拟宿主页与 `sage://` / 受控 HTTPS 白名单跳转契约测试 |
| `M2-ACC` | 验收产物 | `sage-acceptance-ledger-v1` 验收台账草稿校验 |

> 注意：其他会话只在上述目录新增各自契约的测试文件，不改动 `loader.py`、`loader.ts`、`.github/workflows/ci.yml` 或 `tools/ci/` 门禁脚本。

## 4. `gate-result.json` 输出规范（`sv-agent-gate-result-v1`）

> 重要说明：**灵魂仓暂无官方 `gate-result` JSON Schema 文件**（`D-79` 仅文字约定与 Sage `gate-result` 同构）。日后灵魂仓发布正式 Schema 时，改为直接对其校验。

当前最小字段集严格对齐灵魂仓 `scripts/check-evidence-sync.mjs` 与 `scripts/generate-evidence-bundle.mjs` 实际读取的字段，并附契约锁追溯锚点：

```json
{
  "schema_version": "sv-agent-gate-result-v1",
  "ok": true,
  "scope": "SV-Agent",
  "mode": "ci",
  "requireNoSkip": true,
  "generated_at": "2026-12-26T00:00:00Z",
  "contract_epoch": "1.4",
  "soul_commit": "04204b9a39e9e3765475455989b1aaaade283d67",
  "soul_pin_sha256": "<64-hex>",
  "summary": { "total": 0, "passed": 0, "failed": 0, "skipped": 0 },
  "suites": [
    { "name": "pin", "ok": true, "total": 1, "passed": 1, "failed": 0, "skipped": 0 },
    { "name": "backend-contracts", "ok": true, "total": 0, "passed": 0, "failed": 0, "skipped": 0 },
    { "name": "frontend-contracts", "ok": true, "total": 0, "passed": 0, "failed": 0, "skipped": 0 },
    { "name": "infra-contracts", "ok": true, "total": 0, "passed": 0, "failed": 0, "skipped": 0 }
  ]
}
```

- `requireNoSkip` 固定为 `true`；任何 suite 失败、用例数为 0 或存在跳过时，`ok` 为 `false` 且 `tools.ci.emit_gate_result` 退出码为 `1`。
- `apps/api/tests/contracts/test_gate_result_contract.py` 使用灵魂仓 `scripts/generate-evidence-bundle.mjs --gate-report ... --skipped-contracts 0` 与 `check-evidence-sync.mjs` 同口径断言共同校验输出。
