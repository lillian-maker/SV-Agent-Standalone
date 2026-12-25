# ADR 0011：视频项目 Outbox、有界 Celery Worker、平行入口退役与对象存储降级观测

- 状态：已接受并实施（M1-4，`TODO-P0-04` / `TODO-P1-04` / `TODO-P1-05` / `SUP-006`）
- 日期：2026-12-25
- 关联决策：[ADR 0008](0008-video-generation-runtime.md)、[ADR 0009](0009-paid-submit-fencing-and-reconciliation.md)

## 背景

1. `POST /api/v1/video-projects/{project_id}/run-next` 在提交 `status='running'` 后直接调用 `run_video_project_step.delay(...)`；提交与派发之间发生崩溃会导致项目永久悬空，而派发异常时启第二事务调 `fail_current()` 会在 `video_projects.py` 吞掉状态冲突异常（`SUP-006`）。
2. Celery Worker 缺少 `time_limit`、`soft_time_limit`、`worker_prefetch_multiplier=1`、`worker_max_tasks_per_child` 和 `broker_transport_options.visibility_timeout`，且全部任务 `max_retries=None`，毒丸任务会无限重试拖垮 Worker；视频/图像长轮询（最高 600s）在单次任务内阻塞等待。
3. 平行写入口 `POST /api/v1/video-generations` 绕过预算、Outbox 与质检护栏，且前端零调用，但视频项目积极复用 `application/video_generation.py` 轮询服务。
4. `ObjectStoreError` 在 `DualWriteObjectStore.materialize`、`VideoProjectStepExecutor._sync_to_object_store`、`VideoProjectAssetService.add` 三处被静默吞掉，且下游读取路径绕过了 `materialize()`。

## 决策

1. **视频项目事务性 Outbox（Migration `0021`）**：
   - 新增 `video_project_outbox_events`（带 `uq_vpoe_project_rev_seq`、`ck_vpoe_delivery_fields`、`trg_vpoe_guard` 不可变与状态机触发器），不改动绑定 `jobs.id NOT NULL` 的既有 `outbox_events`。
   - `run-next` 在单事务内完成状态转换、`video.project.step_started` 与 Outbox 入队；提交后 best-effort 触发发布，失败不回退 `fail_current()`（彻底消除 `SUP-006`），交由 `reconciler`（默认 `RECONCILE_INTERVAL_SECONDS = 5`）自动补发。
   - 投递耗尽进入死信时（Q2=A），同步将当前 `RUNNING` 步骤标为 `FAILED`（`OUTBOX_MAX_DELIVERY_ATTEMPTS` / `OUTBOX_MAX_DELIVERY_AGE`）并写 `video.project.dispatch_dead_lettered` 事件；支持运维 CLI `python -m app.worker.reconciler retry-dead-letter --project-id <uuid> --confirm DEAD_LETTER_RETRY`。
2. **有界 Celery 配置、死信与短任务长轮询**：
   - 配置 `worker_prefetch_multiplier=1`、`worker_max_tasks_per_child=100`、`visibility_timeout=1800`（启动校验严格大于所有任务 `time_limit`）。
   - 3 个保留任务统一 `max_retries=3`：`import_product`（60s/90s）、`generate_script`（300s/330s）、`run_video_project_step`（420s/480s）。
   - 新增 append-only 表 `worker_dead_letters`；重试耗尽、`SoftTimeLimitExceeded` 或未捕获毒丸异常均落库（DB 不可达时降级 CRITICAL 日志 + Redis `rem:celery:dead_letter`）、将业务置为 `FAILED` 并正常返回 ACK 停止循环；`*_SUBMIT_UNRECONCILED` 仍严格零自动重试。
   - `VideoPollService.poll_once` 与 `TencentVodAigcImageProvider.poll_once` 将长轮询改造为短任务延迟 Outbox 重新入队（`StepPollPending` 释放租约并写入带 `delay_seconds` 的新 Outbox 行），利用 M1-3 `resume` 语义确保零重复付费提交。
3. **平行付费入口退役（Q1=A）**：
   - 冻结 `POST /api/v1/video-generations` 返回 `410 Gone`（RFC 9457，`VIDEO_GENERATIONS_RETIRED`，指引使用 `video-projects` 的 `fast_mode`）。
   - 将共享轮询模块重命名为 `apps/api/app/application/video_poll_service.py`，移除 `generate_video` Celery 任务与写路径模块。
   - 保留 3 个只读 `GET /api/v1/video-generations*` 路由与 `auth.py` 票据白名单供历史查询/下载，不删表、不动 `0014`/`0015`。
4. **对象存储降级观测与统一 `materialize()`**：
   - 全部 3 处 `ObjectStoreError` 静默吞错（以及 `upload_motion_reference` 上传失败）改为结构化 `WARNING` 日志、`video.project.storage_degraded` 事件与显式 `local_only_degraded` 标记。
   - 片段、配音、首帧与 TTS 缓存读取统一经 `_materialize_path()` 回源 `object_store.materialize()`。
