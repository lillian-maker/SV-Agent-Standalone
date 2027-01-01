# TokenHub 文本模型默认值与环境变量覆盖

> 更新：W5-FIX6（2027-01-01）· 相关代码：`apps/api/app/domain/providers/credentials.py`、`apps/api/app/domain/providers/model_routes.py`、`apps/api/app/application/platform_credentials.py`、`apps/api/app/application/provider_credentials.py`、`apps/api/app/domain/billing/synthetic_price_cards.json`

## 默认值与候选模型

- 平台托管 TokenHub 默认文本模型已从已下线的 `deepseek-v4-flash` 更新为 **`deepseek-v4.1-flash`**。
- 候选列表同步包含 `deepseek-v4.1-flash` 与 **`deepseek-v4.1-flash-1214`**。
- `synthetic_price_cards.json`（`synthetic-2026-12-v1` 与 `synthetic-2026-12-v2`）已为上述两个新 ID 增补价目行，并保留历史 `deepseek-v4-flash` 价目行以支持历史账本重算。

## 在线切换（无需改代码）

按优先级从高到低：

1. 数据库凭据配置：`platform_managed_credentials`（平台托管）或租户 `provider_credentials`（BYOK）表中 `provider_key='tokenhub'` 的 `model` 字段。
2. `REM_PLATFORM_MANAGED_TOKENHUB_MODEL`：仅覆盖平台托管环境变量回退路径的 TokenHub 模型 ID。
3. `REM_TOKENHUB_TEXT_MODEL`：覆盖 `script.generate` / `text.generate` 路由中的 TokenHub 候选模型 ID（不影响 `vod/gpt-5.5` 主路由），并作为凭据回退优先级。
4. `REM_TOKENHUB_MODEL`：兼容既有环境变量命名，当 `REM_TOKENHUB_TEXT_MODEL` 未设置时生效。
5. 默认回退：`deepseek-v4.1-flash`。

## 切换前检查

- 目标模型 ID 必须存在于当前生效的价目卡中（`synthetic_price_cards.json` 或生产价目卡），否则预扣前会触发 `PRICE_CARD_MODEL_UNPRICED`。
- 如需在生产或预发环境切换，先确认 TokenHub 控制台「在线推理服务」已开通该模型且后付费已启用。
- 若 TokenHub 返回 HTTP 402（无免费额度/未开通后付费），系统会归类为 `PROVIDER_ACCOUNT_NOT_READY`、释放预扣点数、写入脱敏后的 `ERROR` 日志并递增 Prometheus 指标 `sv_agent_provider_account_not_ready_total{provider="tokenhub",operation="text|video"}`。

## 结构化文本默认关闭深度思考（W5-FIX9）

- `script.generate` 与 `text.generate` 路由中的 TokenHub `deepseek-v4.1-flash`（及其日期后缀变体 `deepseek-v4.1-flash-*`）候选默认透传顶层参数 `"thinking": {"type": "disabled"}`，避免默认开启思考消耗 `max_tokens=2500` 导致正文截断或为空。
- 其他供应商（如 `vod/gpt-5.5`）及非 `deepseek-v4.1-flash*` 的 TokenHub 覆盖模型默认 `thinking=None`（请求体不发送 `thinking` 键），避免不兼容模型返回 HTTP 400。
- 参数依据：腾讯云 TokenHub 公开文档《[深度思考](https://www.tencentcloud.com/zh/document/product/1300/80637)》（`thinking` 为 Chat Completions 请求体顶层字段，关闭值为 `{"type": "disabled"}`）。
- 截断（`finish_reason="length"`）或可解析 HTTP 200 但正文为空时，按 `accepted` 确定失败处理并依真实 `usage` 结算（不进入 `TEXT_SUBMIT_UNRECONCILED` 对账冻结），对用户映射为可重试的 `STEP_OUTPUT_INVALID`。
