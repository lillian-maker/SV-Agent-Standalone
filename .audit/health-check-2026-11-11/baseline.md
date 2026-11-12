# 新模型体检 · 测试基线

- 日期: 2026-11-11
- 分支: audit/health-check-2026-11-10 @ 56f9c07 (main head)
- 环境: Docker postgres 55450 (rem_test 一次性库, 已迁移 head), 本机 uv / npm

## 结果

| 门禁 | 结果 |
|---|---|
| ruff check apps/api migrations | ✅ All checks passed |
| ruff check tools | ❌ **3 errors**: tools/lark_daily_report.py:1 EXE001; :234 FURB188; :235 FURB188 (2 fixable) |
| mypy apps/api/app | ✅ 166 files, no issues |
| pytest apps/api/tests | ✅ **978 passed, 8 skipped** (~21–27s) |
| ↳ skips | 7× SV_CONCURRENCY_TEST_DATABASE_URL 未设 (test_task_concurrency 2, test_approval_replay_concurrency 1, test_human_approval 4); 1× 本地 ffmpeg 缺 libass (test_ffmpeg_assembler.py:84) |
| web lint | ✅ |
| web typecheck | ✅ |
| web test --run | ✅ 17 files / 187 tests passed |
| web build | ✅ built 135ms |
| viral_replication contracts | ✅ 32 tests OK |
| viral_replication_oracle | ✅ 13 tests OK; oracle run: pass, files=26, expectations=43/43, mechanisms=6/6 |
| momcozy 合成: contracts / aggregate_index / private_gate | ✅ 2 / 28 / 20 tests OK |
| oumomo discover | ✅ 18 tests OK |
| mypy tools (viral×2 / momcozy / oumomo) | ✅ 8 / 3 / 9 files |

## 结论

基线全绿，唯一例外：`ruff check tools` 3 个错误（`tools/lark_daily_report.py`），为存量问题，与本次审计改动无关。
