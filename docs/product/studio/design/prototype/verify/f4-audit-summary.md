# F4 离线原型双视口红线审计报告

- 审计对象：`docs/product/studio/design/prototype/f4-growth.html`（`file://` 断网直开，拦截全部外部请求）
- 视口：`1440×900` 与 `1024×768`（共 20 组场景，含中英文）
- 原始输出：[f4-axe-audit-raw.json](f4-axe-audit-raw.json) · 令牌扫描：[f4-token-scan-report.txt](f4-token-scan-report.txt)

## 红线汇总

| 指标 | 结果 | 门槛 |
| --- | ---: | --- |
| 横向溢出（`overflow`） | `0` | `0` |
| WCAG 2.2 AA 违规总数（`axe-core`） | `0` | `0` |
| 原生 `checkbox` / `radio` | `0` | `0` |
| 原生 `<select>` | `0` | `0` |
| 外部网络请求尝试 | `0` | `0` |
| 控制台错误 | `0` | `0` |
| 页面异常 | `0` | `0` |

## 逐场景明细

| 视口 | 场景 | overflow (px) | axe 违规 | checkbox | select |
| --- | --- | ---: | ---: | ---: | ---: |
| `1440x900` | `01-create-reference` | 0 | 0 | 0 | 0 |
| `1440x900` | `02-replication-detail` | 0 | 0 | 0 | 0 |
| `1440x900` | `03-replication-purged` | 0 | 0 | 0 | 0 |
| `1440x900` | `04-create-batch` | 0 | 0 | 0 | 0 |
| `1440x900` | `05-batch-detail-running` | 0 | 0 | 0 | 0 |
| `1440x900` | `06-batch-detail-paused` | 0 | 0 | 0 | 0 |
| `1440x900` | `07-multi-aspect-drawer` | 0 | 0 | 0 | 0 |
| `1440x900` | `08-billing-quotas` | 0 | 0 | 0 | 0 |
| `1440x900` | `09-replication-en` | 0 | 0 | 0 | 0 |
| `1440x900` | `10-batch-en` | 0 | 0 | 0 | 0 |
| `1024x768` | `01-create-reference` | 0 | 0 | 0 | 0 |
| `1024x768` | `02-replication-detail` | 0 | 0 | 0 | 0 |
| `1024x768` | `03-replication-purged` | 0 | 0 | 0 | 0 |
| `1024x768` | `04-create-batch` | 0 | 0 | 0 | 0 |
| `1024x768` | `05-batch-detail-running` | 0 | 0 | 0 | 0 |
| `1024x768` | `06-batch-detail-paused` | 0 | 0 | 0 | 0 |
| `1024x768` | `07-multi-aspect-drawer` | 0 | 0 | 0 | 0 |
| `1024x768` | `08-billing-quotas` | 0 | 0 | 0 | 0 |
| `1024x768` | `09-replication-en` | 0 | 0 | 0 | 0 |
| `1024x768` | `10-batch-en` | 0 | 0 | 0 | 0 |
