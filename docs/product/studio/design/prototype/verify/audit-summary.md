# F0 离线原型双视口红线审计报告

- 审计对象：`docs/product/studio/design/prototype/index.html`（`file://` 断网协议直开，拦截全部 `http://` / `https://`）
- 视口：`1440×900` 与 `1024×768`（共 33 组场景，含主流程 6 步连续点击走查）
- 原始输出：[axe-audit-raw.json](axe-audit-raw.json) · 令牌扫描：[token-scan-report.txt](token-scan-report.txt)

## 红线汇总

| 指标 | 结果 | 门槛 |
| --- | ---: | --- |
| 横向溢出（`overflow`） | `0` | `0` |
| WCAG 2.2 AA 违规总数（`axe-core`） | `0` | `0` |
| 原生 `<input type="checkbox">` | `0` | `0` |
| 原生 `<select>` | `0` | `0` |
| 外部网络请求尝试 | `0` | `0` |
| 控制台错误 | `0` | `0` |
| 页面异常 | `0` | `0` |

## 逐场景明细

| 视口 | 场景 | overflow (px) | axe 违规 | checkbox | select |
| --- | --- | ---: | ---: | ---: | ---: |
| `1440x900` | `17-workspace-final-video` | 0 | 0 | 0 | 0 |
| `1440x900` | `01-login` | 0 | 0 | 0 | 0 |
| `1440x900` | `02-create` | 0 | 0 | 0 | 0 |
| `1440x900` | `03-products-facts` | 0 | 0 | 0 | 0 |
| `1440x900` | `04-projects` | 0 | 0 | 0 | 0 |
| `1440x900` | `05-workspace-normal` | 0 | 0 | 0 | 0 |
| `1440x900` | `06-workspace-generating` | 0 | 0 | 0 | 0 |
| `1440x900` | `07-workspace-partial-fail` | 0 | 0 | 0 | 0 |
| `1440x900` | `08-workspace-cancelled` | 0 | 0 | 0 | 0 |
| `1440x900` | `09-workspace-reconciling` | 0 | 0 | 0 | 0 |
| `1440x900` | `10-workspace-empty` | 0 | 0 | 0 | 0 |
| `1440x900` | `11-workspace-error` | 0 | 0 | 0 | 0 |
| `1440x900` | `12-workspace-forbidden` | 0 | 0 | 0 | 0 |
| `1440x900` | `13-assets` | 0 | 0 | 0 | 0 |
| `1440x900` | `14-billing` | 0 | 0 | 0 | 0 |
| `1440x900` | `15-account` | 0 | 0 | 0 | 0 |
| `1440x900` | `16-create-en` | 0 | 0 | 0 | 0 |
| `1024x768` | `01-login` | 0 | 0 | 0 | 0 |
| `1024x768` | `02-create` | 0 | 0 | 0 | 0 |
| `1024x768` | `03-products-facts` | 0 | 0 | 0 | 0 |
| `1024x768` | `04-projects` | 0 | 0 | 0 | 0 |
| `1024x768` | `05-workspace-normal` | 0 | 0 | 0 | 0 |
| `1024x768` | `06-workspace-generating` | 0 | 0 | 0 | 0 |
| `1024x768` | `07-workspace-partial-fail` | 0 | 0 | 0 | 0 |
| `1024x768` | `08-workspace-cancelled` | 0 | 0 | 0 | 0 |
| `1024x768` | `09-workspace-reconciling` | 0 | 0 | 0 | 0 |
| `1024x768` | `10-workspace-empty` | 0 | 0 | 0 | 0 |
| `1024x768` | `11-workspace-error` | 0 | 0 | 0 | 0 |
| `1024x768` | `12-workspace-forbidden` | 0 | 0 | 0 | 0 |
| `1024x768` | `13-assets` | 0 | 0 | 0 | 0 |
| `1024x768` | `14-billing` | 0 | 0 | 0 | 0 |
| `1024x768` | `15-account` | 0 | 0 | 0 | 0 |
| `1024x768` | `16-create-en` | 0 | 0 | 0 | 0 |
