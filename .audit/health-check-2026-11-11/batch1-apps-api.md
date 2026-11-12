# 批次 1/5：apps/api 体检清单（第一轮，未改任何代码）

- 日期: 2026-11-11 · 分支 audit/health-check-2026-11-10
- 范围: apps/api 255 文件（domain/application/adapters/api/worker/ports/tests/config）
- 方法: 3 个只读探查代理分扫 domain+application / adapters+api+worker / tests+config，主线程逐条复核关键结论
- 标记: ✓核 = 我亲自用命令/读码复核过；未标 = 代理给出 grep/diff 证据，未逐条复跑

## 汇总

| 类别 | 条目 | 可直接修 | 需要我审 |
|---|---|---|---|
| 坏掉 | 5 | 1 | 4 |
| 不一致 | 14 | 3 | 11 |
| 低效 | 8 | 1 | 7 |
| 不再需要 | 12 | 0 | 12 |
| **合计** | **39** | **5** | **34** |

---

## 坏掉

**1. Worker 三个任务入口不捕获凭据解析异常 → 行永久卡死 [需要我审] ✓核**
- 位置: apps/api/app/worker/tasks.py:288（脚本链 `_script_provider_chain`）、`_run_generation` :307-334 无 try/except；`_run_video_generation`（generate_video 任务体）；`_run_video_project_step` :478-486
- 现象: `resolve_route`/`resolve` 可抛 `CredentialEncryptionUnavailable`（DB 有记录但未配 Fernet key）和 `ProviderCredentialInvalid`（密文损坏），不在 `TRANSIENT_INFRASTRUCTURE_ERRORS=(SQLAlchemyError, OSError)`（tasks.py:350）内；celery `task_acks_on_failure_or_timeout=False`（celery_app.py:16-18）→ 失败后消息重投、任务反复崩溃，行永远到不了终态
- 依据: 已核对 tasks.py:288/307-334/350/478-486、celery_app.py、crypto/fernet_cipher.py:25-28；对照 API 层 routes/scripts.py:222-234 有映射
- 影响: DB 有凭据但未配 `REM_CREDENTIAL_ENCRYPTION_KEY` 或密文损坏时：脚本 Job 卡 QUEUED（outbox 已发布、reconciler 不再投递）、video generation 卡 queued、project step 卡 RUNNING；无失败事件、无恢复入口
- 建议: 三个任务入口统一捕获这两个异常，走既有 `fail_before_provider`/`mark_failed`/`fail_current_step` 落库路径

**2. brief 数值字段 `int()` 不设防 → 步骤永久卡 RUNNING 且域 API 无法重试 [需要我审] ✓核**
- 位置: apps/api/app/application/video_project_executor.py:1828（`duration_seconds`）、:1041-1043（`width/height/fps`）
- 现象: `int(project.brief.get("duration_seconds") or duration)` 遇 `"5s"` 之类抛裸 `ValueError`；`execute_current` 只捕 `(StepBlocked, StepExecutionFailed)`（application/video_projects.py:206-209）；celery autoretry 只有 SQLAlchemyError/OSError（tasks.py:350）→ 异常逃逸；`retry_failed_step` 又要求项目状态 FAILED（domain/video/projects.py:238-241）→ 无恢复路径
- 依据: 同模块同类输入均设防（image_count :626-637、tts_speed :874-879、`_target_video_duration` :1202-1213）
- 影响: 用户在 brief 写错数字格式 → 步骤卡 RUNNING、无错误事件、无法重试
- 建议: 统一 `_brief_int(brief, key, default)` helper，非法值包成 `StepExecutionFailed("VIDEO_INPUT_INVALID", ...)`

**3. 脚本 fact 契约缺 fact 时抛裸 RuntimeError → 非规范 500 [需要我审] ✓核**
- 位置: apps/api/app/api/routes/scripts.py:182-184
- 现象: selected/excluded fact 缺失或快照不匹配时 `raise RuntimeError(...)`，无 ApiProblem 映射，返回 Starlette 默认 500
- 影响: 事实被删/快照漂移时 GET /scripts/{id} 返回非 problem+json 错误
- 建议: 改为带稳定错误码（如 `PRODUCT_TRUTH_INTEGRITY_ERROR`）的 ApiProblem

**4. 无兜底异常处理器；DB 异常映射路由间漂移 [需要我审] ✓核**
- 位置: apps/api/app/main.py:20-21；对照 scripts.py:326/650、product_imports.py:90、sv_agent.py:72/130 有捕 SQLAlchemyError，jobs.py/products.py/video_*.py 均不捕
- 现象: 未映射异常（SQLAlchemyError、RuntimeError 等）返回默认 `{"detail":"Internal Server Error"}`，非 RFC 9457、无稳定错误码
- 影响: 违反项目"错误必须 RFC 9457 + 稳定错误码"约定；同一 DB 故障不同路由表现不同
- 建议: main.py 注册 `Exception` 兜底 handler（500 + `INTERNAL_ERROR`），并统一路由层 DB 异常策略

**5. 测试断言死分支：`source_url_digest == ""` 在该路径不可达 [可直接修] ✓核**
- 位置: apps/api/tests/integration/test_reliable_execution.py:345
- 现象: `assert attempts[0].source_url_digest == "" or len(...) == 64`——app 中 digest 恒取 `job.input_digest`，`Job.new` 强制非 64 位即抛（domain/jobs/entities.py:70-71），空串不可能
- 依据: 已核对两处代码
- 影响: 无（防御性冗余），但掩盖真实契约
- 建议: 改为更强的 `assert attempts[0].source_url_digest == job.input_digest`

## 不一致

**6. 两个同名类 `VideoGenerationService` 语义完全不同 [需要我审] ✓核**
- 位置: app/application/video_generation.py:49（provider 轮询，executor 用）vs app/application/video_generations.py:33（DB 队列/查询，API 用）
- 影响: grep/阅读极易混淆
- 建议: 重命名其一（如 `VideoGenerationPollingService`/`VideoGenerationQueryService`）

**7. 同一 SSRF 拒绝异常，两个入口返回不同稳定错误码 [需要我审] ✓核**
- 位置: app/api/routes/products.py:100-105（写死 `IMAGE_URL_BLOCKED`）vs product_imports.py:74-79（`code=exc.code`）
- 影响: 客户端无法用统一 code 区分/归类拒绝原因
- 建议: 统一 `code=exc.code`，用 type/detail 区分场景（注意：改错误码是 API 契约变化，需确认无前端依赖旧码）

**8. `motion_video_url` 两套 URL 策略：独立链路强制 https、项目链路接受 http [需要我审] ✓核**
- 位置: app/domain/video/generation.py:302-308（`_require_https`）vs app/application/video_project_executor.py:1774-1785（`{"http","https"}`）
- 影响: 同一种动作参考视频输入，安全基线不一致
- 建议: 统一收紧为 https（与 SSRF 基调一致），executor 引用同一域函数

**9. provider 错误处理三件套在 5 个模块重复，且 HTTP 400 映射相反 [需要我审]**
- 位置: tokenhub_text.py:98-137、tokenhub_image.py、openai_compatible.py:143-166、openai_tts.py:72-102、tencent_billing.py:148-165、tencent_mps_tts.py:256-266
- 现象: 400 在 video/image/tts 映射为 `*InputUnsupported`，在 text 映射为 `TextProviderUnavailable`（tokenhub_text.py:107）→ 输入错误被当不可用逐个 fallback 重试（浪费付费调用）
- 建议: 抽公共 helper 并统一 400 → InputUnsupported

**10. 三个 Fallback provider 同职责三套实现，attempt 语义漂移 [需要我审]**
- 位置: adapters/providers/fallback.py:37-71、fallback_text.py:25-49、fallback_video.py:25-48
- 现象: script 版累计真实尝试数（fallback.py:45-46,70），text/video 版直接写 `len(self._providers)`（fallback_text.py:48、fallback_video.py:47）
- 建议: 抽泛型 `Fallback[RequestT, ResultT]` 复用

**11. 敏感文本筛查同一规则 4 份手写拷贝 [需要我审]**
- 位置: application/creative_comparison_lab.py:335-372、application/comparison_evidence.py:42-54,317-336（正则逐字相同）、application/sv_agent/evidence_workspace.py:53-60,1278-1288、application/sv_agent/approval_replay.py:62-75,859-880
- 现象: 已出现细节漂移（evidence_workspace 额外查 Windows 路径与 bearer 前缀）；新增敏感模式要同步改 4 处
- 建议: 抽共享纯函数（domain 层无 I/O），各处传各自错误码

**12. `mission_control._parse_plan` 重新实现一遍 `RunPlan.__post_init__` 全部不变量 [需要我审]**
- 位置: app/application/sv_agent/mission_control.py:931-1018 vs domain/sv_agent/planning.py:445-500
- 影响: `RunPlan` 增删规则时 mission_control 需手动同步（`_PLAN_INPUT_KINDS` 独立 frozenset）
- 建议: digest 校验后尝试 `RunPlan` 类型重建，或从 `to_payload()` 派生 key 集合

**13. `JsonMode.PLAIN` 零引用；adapter 另起炉灶重定义同名 Literal [需要我审]**
- 位置: domain/providers/model_routes.py:9 vs adapters/providers/openai_compatible.py:15
- 建议: 删 `PLAIN` 值或让 adapter 消费域枚举

**14. "missing vs blank provider key" 两对测试逐字相同，blank 场景从未真正构造 [需要我审] ✓核**
- 位置: tests/integration/test_health_ready.py:46 与 :71；tests/integration/api/test_scripts.py:339 与 :365
- 现象: health_ready 一对 diff 为空；scripts 一对仅 Idempotency-Key 字面量不同；"blank" 变体与 "missing" 走同一 stub
- 建议: blank 用例真正构造空字符串 key 再断言；若语义本就同路径则删 blank 变体（删除需你确认）

**15. async 测试写法不统一（冗余 marker、两种执行方式、skipif 两种写法）[需要我审]**
- 位置: tests/unit/test_comparison_evidence.py:74,91（pyproject 已 `asyncio_mode=auto`，marker 冗余）；unit/media/test_ffmpeg_quality.py vs test_ffprobe.py:54、test_ffmpeg_assembler.py 多处；skipif 函数级 vs 模块级
- 建议: 统一 `async def` + 模块级 pytestmark

**16. SV-Agent「已实现待接线」面缺标注（修正代理的"死代码"判断）[需要我审]**
- 位置: application/sv_agent/orchestration.py、human_approval.py（640 行写路径）、read_tools/execution.py、adapters/db/sv_agent_repository.py:68（create_task）、adapters/db/sv_agent_tool_run_repository.py:34、ports/sv_agent_tool_journal.py:8
- 现象: 全部仅测试引用、无生产装配——但 ADR 0007 与 docs 明确这是分阶段交付（持久化执行/公开写入/授权运行时仍关闭），**不是死代码**
- 建议: 在模块 docstring 标注"已实现待接线（SV-3xx）"，避免被当作已上线路径审计

**17. `alembic.ini` 的 `sqlalchemy.url` 是死配置 [可直接修] ✓核（更正代理说法）**
- 位置: apps/api/alembic.ini:4
- 现象: migrations/env.py:15 无条件用 `settings.database_url` 覆盖它，值从不生效。（更正：55432 与 compose 端口一致，代理称"与 5432 不一致"不成立；问题是死配置误导）
- 建议: 改占位符或加注释"始终被 env.py 覆盖"

**18. `safe_phase_purpose` 两个域模块逐字重复 [可直接修]**
- 位置: domain/scripts/patterns.py:428-429 与 domain/scripts/creative_contract.py:26-27
- 建议: patterns.py 保留一份，creative_contract.py 改 re-import（方向已是 creative_contract→patterns，无环）
- 验证: ruff+mypy+pytest 全套

**19. 枚举/Literal 双定义漂移风险（ArtifactStatus/EvidenceLevel/ProofLevel/PerformanceWindow）[可直接修]**
- 位置: domain/sv_agent/runtime_records.py:94-118（StrEnum）vs domain/sv_agent/artifact_contracts.py:23-34（Literal）
- 现象: 值目前一致但改任一侧另一侧不报错（sv_agent AGENTS 要求同批更新）
- 建议: 加一个"两组词表值相等"断言测试，把漂移变成可测失败（纯新增测试，不改行为）

## 低效

**20. 事实加载 N+1，共 5 处（含加锁路径）[需要我审] ✓核（scripts 路由处）**
- 位置: api/routes/scripts.py:179-202、application/generations.py:396-409、:484-495（for_update 逐行锁）、application/script_revisions.py:167-188、application/script_reads.py:147-168
- 现象: 循环内逐条 `get_fact(UUID(raw_id))`；同一快照可一次 `WHERE id IN (...)`
- 建议: `ProductRepository` 增加批量 `get_facts(ids, for_update=...)` 并替换 5 处

**21. `GET /products` 列表 N+1 且无分页 [需要我审] ✓核**
- 位置: api/routes/products.py:118-120 → application/products.py:103-115
- 现象: 每 source 串行 `get_latest_snapshot` + `list_facts`（1+2N 次查询），无 limit
- 建议: 批量查询（DISTINCT ON + IN）+ limit 参数

**22. `GET /jobs/{id}/events` 无 LIMIT，事件随重试无界增长 [需要我审]**
- 位置: api/routes/jobs.py:60 → adapters/db/repositories.py:331-338
- 现象: `list_events` 无 limit；script/import 任务失败不 ack，事件持续累积（对照 VideoProjectRepository.list_events 已有 limit=200 模式）
- 建议: 加 limit/游标

**23. 对象存储：整文件进内存 + async 内同步 IO + 每次操作新建 client [需要我审]**
- 位置: adapters/storage/object_store.py:211-216（put_file `read_bytes()`）、:218-244（get_bytes 整对象进内存）、:43-89（Local 同步 copyfile/sha256）、:189/:235（client 为 None 每次新建）
- 影响: 下载最大 200MB 视频时整份载入内存；COS 每次上传/下载重建 TLS
- 建议: 流式 multipart 上传/下载；同步 IO 用 `asyncio.to_thread`；注入共享 AsyncClient

**24. `GET /creative-patterns` 每请求重算全部编译矩阵 [需要我审]**
- 位置: api/routes/scripts.py:724-745 → domain/scripts/patterns.py:432-446
- 建议: 模块级预计算或 lru_cache（需先确认编译产物不可变）

**25. `db_session` fixture 每测试新建/销毁一个 asyncpg engine [需要我审]**
- 位置: tests/integration/conftest.py:19-30
- 现象: 247 个集成测试各付一次 TCP+认证握手
- 建议: engine 提 session-scoped；注意 asyncpg 预编译语句缓存可能引入跨测试干扰，需谨慎验证

**26. 生产镜像打进 tests 目录 [需要我审] ✓核**
- 位置: apps/api/Dockerfile:13（`COPY apps/api apps/api`）+ .dockerignore（未排除 tests）
- 建议: .dockerignore 增加 `apps/api/tests`

**27. `test_generation_worker.py` 的 redis set+delete 是无效果 setup，且是唯一无门控的服务依赖 [可直接修]**
- 位置: tests/integration/test_generation_worker.py:89-93
- 现象: `celery-task-meta-*` 全仓库无任何读取者（代理 grep 证据），断言不依赖 redis 内容，却要求真实 Redis 在线
- 建议: 删 redis 段（若你想保留 result-backend 语义覆盖，告诉我，我改标"需要我审"）

## 不再需要（删除一律需要你审）

**28. Settings 三个 provider 字段 + 辅助函数从未被读取 [需要我审] ✓核**
- 位置: app/settings.py:19-21、:68（`provider_base_url`/`provider_model`/`provider_api_key`/`provider_api_key_is_configured`）
- 依据: 全仓 `settings.provider_*` 属性访问 0 命中（实际用的 `provider_test_timeout_seconds` 除外）；逻辑走 os.environ（application/provider_credentials.py）
- 注意: compose 里 REM_PROVIDER_* 环境变量仍注入，但消费方是 provider_credentials 直读 os.environ

**29. `ProductRepository.get_source` 无调用方 [需要我审] ✓核**
- 位置: app/adapters/db/repositories.py:54-56

**30. `FakeVideoProvider` 生产 fake 放在生产 adapters 包 [需要我审] ✓核**
- 位置: app/adapters/providers/fake_video.py:12；仅 tests/unit/video/test_video_project_executor.py 引用
- 建议: 移入 tests（移动=删除+新增，需你确认）

**31. `openai_tts.py` / `tokenhub_image.py` 生产零引用，且 `OpenAITtsProvider.provider_label = "tokenhub"` 抄错 [需要我审] ✓核**
- 位置: app/adapters/providers/openai_tts.py:17-18、tokenhub_image.py:16
- 依据: app/ 内 0 import；仅 tools/video_smoke/{tts,image}.py 与单测引用
- 建议: 迁到 tools 或删除；保留则先修 label

**32. `VideoTaskUnknown` 异常类与 `VideoTaskStatus.credits` 字段全仓无使用 [需要我审]**
- 位置: app/ports/video_provider.py:48、:79-80

**33. `audience_profiles()` 全仓库零引用 [需要我审] ✓核**
- 位置: app/domain/scripts/audience.py:76-77

**34. `CreativePattern.phase_sequence` / `.shot_roles` 属性无调用方 [需要我审] ✓核**
- 位置: app/domain/scripts/patterns.py:176-182（`plan_for(30)`，注释称 "legacy-safe registry readers" 不存在）
- 依据: 其余 `.phase_sequence` 命中均为 `DurationPatternPlan`/`CompiledPatternDefinition`/DB record 的同名属性，非 CreativePattern 实例

**35. `FindingSeverity.WARNING` 无任何生产者，severity 双级体系名存实亡 [需要我审] ✓核**
- 位置: app/domain/scripts/models.py:50、:72-77
- 现象: `acceptable` 恒等于 `not findings`，blocking 投影无独立语义
- 建议: 删 WARNING 与 severity 字段，或让降级类发现真正产出 WARNING

**36. `comparison_evidence.py` 整模块 336 行无生产装配 [需要我审] ✓核**
- 位置: app/application/comparison_evidence.py；仅 tests/unit/test_comparison_evidence.py 引用；creative_comparison_lab.py:270-284 用自己硬编码的 unavailable 投影而非此 seam
- 注意: 可能是创意对比 Lab 分阶段设计预留的 D1 seam，是否删除需你判断

**37. `pytest-cov` 声明在 pyproject 但全仓从未使用 [需要我审] ✓核**
- 位置: apps/api/pyproject.toml:23；CI 与配置均无 --cov

**38. `tests/integration/sv_agent/__init__.py` 唯一的空包标记，无引用 [需要我审]**
- 位置: apps/api/tests/integration/sv_agent/__init__.py；importlib 模式下不必要

**39. 独立 video-generations API 垂直疑似被 video-projects 取代 [需要我审]**
- 位置: api/routes/video_generations.py（4 路由）、worker/tasks.py generate_video、adapters/db/video_generation_repository.py、schemas/video_generations.py
- 现象: 前端只接 /video-projects，`video-generations` 在 web/tools 0 命中
- 注意: ADR 0008 明确接受该运行时，可能定位为对外 API 而非 UI 功能；与 #6 同名类问题相关。下线与否需产品决策，不建议删

## 已检查干净（供对照）

- SSRF 防线完整（schema_org.py 拉取前强制 validate + 逐 IP pin + 图片逐个复检，两处 URL 入口都走 guard）
- Fernet 凭据链路无明文落库路径；upsert 强制 cipher 存在
- compose 与 settings 的 provider env 名逐一匹配（REM_COS_* 仅在 prod compose，非漂移）
- list_video_projects/list_recent 已批量预取无 N+1；ports 层无 adapter import（分层规则成立）
- 测试恒真断言/吞异常/顺序依赖：未发现；除 pytest-cov 外 pyproject 依赖全部有使用
- executor idempotency key [:50] 截断是有意为之（Tencent VOD SessionId 上限，有测试锁定）

## 批次 1 附带发现（属后续批次，先记档）

- docs/index.md:56-57,76 与 .ua/knowledge-graph.json 引用的 reports/momcozy-capability-fusion.html、reports/viral-replication-plan.html 从未进 git、磁盘不存在（悬空引用）→ 归批次 5
- `.audit/` 5 份已完成 TODO、`reports/` 3 份日报的归档策略 → 归批次 5
- `ruff check tools` 3 个存量错误（tools/lark_daily_report.py EXE001 + 2×FURB188）→ 归批次 3
