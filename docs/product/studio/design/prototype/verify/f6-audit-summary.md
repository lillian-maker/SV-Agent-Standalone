# F6 离线原型双视口红线审计报告

- 审计对象：`docs/product/studio/design/prototype/f6-avatar-multilingual.html`（`file://` 断网直开，拦截全部外部请求）
- 视口：`1440×900` 与 `1024×768`（共 24 组场景，含中英文）
- 原始输出：[f6-axe-audit-raw.json](f6-axe-audit-raw.json) · 令牌扫描：[f6-token-scan-report.txt](f6-token-scan-report.txt)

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
| `1440x900` | `01-talent-normal` | 0 | 0 | 0 | 0 |
| `1440x900` | `02-talent-empty` | 0 | 0 | 0 | 0 |
| `1440x900` | `03-talent-license-error` | 0 | 0 | 0 | 0 |
| `1440x900` | `04-translations-mixed` | 0 | 0 | 0 | 0 |
| `1440x900` | `05-translations-prohibited` | 0 | 0 | 0 | 0 |
| `1440x900` | `06-locales-normal` | 0 | 0 | 0 | 0 |
| `1440x900` | `07-locales-unconfirmed` | 0 | 0 | 0 | 0 |
| `1440x900` | `08-disclosure-cn` | 0 | 0 | 0 | 0 |
| `1440x900` | `09-disclosure-optout-dialog` | 0 | 0 | 0 | 0 |
| `1440x900` | `10-talent-en` | 0 | 0 | 0 | 0 |
| `1440x900` | `11-translations-en` | 0 | 0 | 0 | 0 |
| `1440x900` | `12-locales-en` | 0 | 0 | 0 | 0 |
| `1024x768` | `01-talent-normal` | 0 | 0 | 0 | 0 |
| `1024x768` | `02-talent-empty` | 0 | 0 | 0 | 0 |
| `1024x768` | `03-talent-license-error` | 0 | 0 | 0 | 0 |
| `1024x768` | `04-translations-mixed` | 0 | 0 | 0 | 0 |
| `1024x768` | `05-translations-prohibited` | 0 | 0 | 0 | 0 |
| `1024x768` | `06-locales-normal` | 0 | 0 | 0 | 0 |
| `1024x768` | `07-locales-unconfirmed` | 0 | 0 | 0 | 0 |
| `1024x768` | `08-disclosure-cn` | 0 | 0 | 0 | 0 |
| `1024x768` | `09-disclosure-optout-dialog` | 0 | 0 | 0 | 0 |
| `1024x768` | `10-talent-en` | 0 | 0 | 0 | 0 |
| `1024x768` | `11-translations-en` | 0 | 0 | 0 | 0 |
| `1024x768` | `12-locales-en` | 0 | 0 | 0 | 0 |
