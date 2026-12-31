# SLO 与值班应急 Runbook 模板（DEV-10 P-14）

> 状态：模板（随 M3-5 交付，满足 `DEC-M3-07`；真实联系人、告警群与排班表由负责人/SRE 上线前填入，严禁提交真实手机、邮箱或凭据）

## 1. 服务等级目标（SLO）

| 指标 | 目标 | 观测来源 | 触发告警 |
| --- | :---: | --- | --- |
| API `/health/ready` 可用性 | `99.9%`（月） | `sv_agent_readiness_status` | 连续 `30s` 为 `0` → `SvAgentReadinessDown`（≤1m 触发） |
| 依赖探针健康（PG/Alembic/Redis/Worker/密钥/磁盘/COS） | `100%` 故障可见 | `sv_agent_readiness_dependency_up` | 任一依赖连续 `30s` 为 `0` → 对应 Critical 告警 |
| API 5xx 错误率 | `< 1%` | `sv_agent_http_requests_total` | `> 5%` 持续 `45s` → `SvAgentHighHttp5xxRate` |
| Worker 死信增长 | `0` / 日 | `sv_agent_outbox_dead_letters_current` | 5m 增量 `delta > 0` 持续 `30s` → `SvAgentOutboxDeadLettersIncreasing` |
| Reconciler 心跳 | `≤ 60s` | `sv_agent_reconciler_last_heartbeat_age_seconds` | `> 60s` 或 `< 0` 持续 `30s` → `SvAgentReconcilerStale` |
| 备份可恢复性 | RPO ≤ `24h`（逻辑）/ ≤ `5m`（PITR）；RTO ≤ `60m` | `infra/ops/backup_databases_to_cos.py` manifest | 人工季演练实测登记 |

> 注：`sv_agent_worker_tasks_total{outcome="failure"}` = Celery 失败信号计数（Redis）+ `worker_dead_letters` 行数（PG），同一次失败可能在两处都计数，数值只作趋势参考，告警只看是否增长。

## 2. 事故分级与响应时限

| 级别 | 判定条件 | 首次响应 | 更新频率 | 典型场景 |
| :---: | --- | :---: | :---: | --- |
| **P0** | 核心服务不可用、数据损坏或失控付费风险 | ≤ `15m` | 每 `30m` | `/health/ready` 持续 503、异常高额付费调用 |
| **P1** | 单一核心能力受损或降级 | ≤ `30m` | 每 `1h` | Worker 宕机、COS 写入降级、死信持续增加 |
| **P2** | 非阻塞告警或单任务异常 | 工作日 ≤ `4h` | 按需 | 偶发任务失败、急停开关人工演练告警 |

## 3. 值班角色占位（上线前由负责人填写）

| 角色 | 具名人（留空占位） | 联系渠道占位 | 升级路径 |
| --- | --- | --- | --- |
| 主值班（Primary） | `<TBD_PRIMARY_ONCALL>` | `<TBD_ONCALL_CHANNEL>` | 15m 无响应 → Backup |
| 备值班（Backup） | `<TBD_BACKUP_ONCALL>` | `<TBD_BACKUP_CHANNEL>` | 30m 无响应 → DRI |
| 服务 DRI | `<TBD_SERVICE_DRI>` | `<TBD_ESCALATION_CHANNEL>` | 涉及资金/数据 → 负责人 |

## 4. 应急处置速查（止血优先）

1. **付费急停（秒级阻断新出站调用，不打断在途合成）**：
   - 切换：`docker compose -p sv-agent-prod -f infra/docker-compose.prod.yml exec api python -m app.application.paid_calls_guard disable`
   - 检查：`... paid_calls_guard status`
   - 恢复：`... paid_calls_guard enable`（或 `clear` 回到 `REM_PAID_CALLS_ENABLED` 基线）。
2. **镜像一键回滚（数据库只前进，不做 `alembic downgrade`）**：
   - 执行：`./infra/ops/rollback_release.sh --to-tag sha-<上一提交哈希> --env-file .env`
3. **死信人工重放**：
   - 先核查 `worker_dead_letters` 与项目状态，确认无未对账付费提交后再执行：
     `python -m app.worker.reconciler retry-dead-letter --project-id <uuid> --tenant-id <uuid> --confirm DEAD_LETTER_RETRY`
4. **Reconciler 心跳超时（`SvAgentReconcilerStale`）**：
   - 检查 `reconciler` 容器状态与日志（无需重启 API，`/health/ready` 不含 reconciler）；执行 `docker compose -p sv-agent-prod -f infra/docker-compose.prod.yml restart reconciler`，确认 `/metrics` 心跳秒数恢复 `< 10s` 并排查 `pending`/`dead` Outbox 积压。
5. **误报排查**：容器 `healthcheck` 只查 `/health/live`，若容器健康但流量异常，直接查 `/health/ready` 的失败依赖名与 JSON `stdout` 日志中的 `request_id`、`error_code`。

## 5. 复盘记录模板

- **事故时间线（UTC）**：发现 / 止血 / 恢复
- **影响范围与持续时长**：
- **根因与触发条件**：
- **为什么现有告警/测试没提前拦住**：
- **行动项（责任人 + 截止日期）**：
