# 资源泄漏检测与 24 小时浸泡验证说明（`TECH-020` / `M3-4`）

本说明对应 `M3-4` 交付的可重复资源泄漏检测工具 `tools/ops/check_resource_leaks.py`。

## 检测覆盖路径

每一轮循环同时触发正常路径与异常注入路径：

1. `VideoProjectReviewService.bundle()` 正常导出 + 写入异常注入（验证临时 `review-*.zip` 与 `.contact-sheet-*.tmp` 零残留）。
2. `CosHttpObjectStore.get_to_file()`（`client=None`）模拟 `200` / `404` / `500` 响应（验证临时 `httpx.AsyncClient` 100% 关闭且零 `.tmp-*` 残留）。
3. 可选数据库连接池检查（传入 `--database-url` 时统计 SQLAlchemy `checkedout()` 差值）。

## 判定阈值（默认）

- `fd_delta <= 5`（`/proc/self/fd` 或 `/dev/fd` 句柄数增量）
- `temp_entries_delta == 0`（隔离临时目录残留条目数）
- `http_clients_unclosed == 0`（新建与关闭的 `httpx.AsyncClient` 数量严格相等）
- `db_checked_out_delta == 0`（连接池未归还连接数差值）

## 自动化短时运行

```bash
uv run --project apps/api python tools/ops/check_resource_leaks.py \
  --iterations 30 \
  --database-url "$TEST_DATABASE_URL"
```

## 人工 24 小时浸泡验证（`DEC-M3-08`）

请在预发/隔离环境执行（**不要指向生产数据库或真实对象存储**）：

```bash
TEST_DATABASE_URL="<disposable-postgres-async-url>" \
nohup uv run --project apps/api python tools/ops/check_resource_leaks.py \
  --duration-seconds 86400 \
  --max-fd-delta 5 \
  --max-temp-delta 0 \
  > leak-soak-24h.log 2>&1 &
```

结束后核对：
1. 进程退出码为 `0` 且输出 JSON 中 `"ok": true`；
2. `http_clients_unclosed == 0`、`temp_entries_delta == 0`、`db_checked_out_delta == 0`；
3. 将 `leak-soak-24h.log` 摘要附入里程碑验收记录。
