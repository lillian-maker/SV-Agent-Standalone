# 批次 3/5：tools/ + migrations/ + infra/ 体检清单（第一轮，未改任何代码）

- 日期: 2026-11-11 · 分支 audit/health-check-2026-11-10
- 范围: tools/ 38 文件 + migrations/ 21 文件 + infra/ 5 文件 + .env.example
- 方法: 2 个只读探查代理 + 主线程复核
- 标记: ✓核 = 我亲自复核过

## 汇总

| 类别 | 条目 | 可直接修 | 需要我审 |
|---|---|---|---|
| 坏掉 | 4 | 1 | 3 |
| 不一致 | 11 | 1 | 10 |
| 低效 | 3 | 1 | 2 |
| 不再需要 | 0 | 0 | 0 |
| **合计** | **18** | **3** | **15** |

---

## 坏掉

**1. `ruff check tools` 3 个存量错误（基线唯一红灯）[可直接修] ✓核**
- 位置: tools/lark_daily_report.py:1（EXE001 shebang 存在但文件 644 不可执行）、:234/:235（FURB188 应用 removesuffix）
- 建议: chmod +x + `ruff --check --fix`（FURB188 自动修复语义等价）；验证 = ruff check tools 转绿 + 工具只读冒烟（--help / md-check，不触发 --apply/发送）

**2. video_smoke image.py 可能以 ok:true + 空 artifacts 收场（fail-open 收据）[需要我审] ✓核**
- 位置: tools/video_smoke/image.py:109-113（b64 解码失败静默 return None）、:176-191（每项无 url/b64 时无声跳过）
- 现象: provider 返回畸形响应时图被丢弃，最终仍打印 `{"ok": true, "artifacts": []}` 退出码 0——与全仓 smoke fail-closed 风格相悖（tts.py 必有音频才 ok）
- 建议: artifacts 为空时按 `IMAGE_OUTPUT_INVALID` 打错误收据、退出码 1

**3. lark_daily_report 的 `--verify` 读"最后一个日期板块"而非"今天" [需要我审]**
- 位置: tools/lark_daily_report.py:320-325；帮助文本与 docstring 都说"回读今天板块"（:9,:306）
- 现象: 补写历史日报后 --verify 指向错误板块；--apply 路径无此问题
- 建议: --verify 增加 --date 参数（默认今天），找不到回退最后板块并告警；或改帮助文本

**4. `.env.example` 重复定义 REM_DATABASE_URL，后一次为空值 [需要我审] ✓核**
- 位置: .env.example:3（本地默认值）与 :47（`REM_DATABASE_URL=` 空值，注释 Production compose only）
- 现象: dotenv 后者覆盖前者；复制成 .env 后直接跑 alembic/uv 会拿到空 DSN 启动失败（compose 因 `${VAR:-default}` 回退幸免）
- 建议: 47 行改为注释占位或删除（删除+改变 cp 行为，归需要我审）

## 不一致

**5. apps/api 内部存在第二份 digest 规范化实现（漂移风险）[需要我审]**
- 位置: app/domain/sv_agent/reviewing.py:549-566 vs artifact_contracts.py:1255-1286
- 现象: ~18 行 canonicalization 手工复制；今天对 JSON payload 等价，但 reviewing 版只收 dict/list 抛裸 ValueError/TypeError，canonical 版收 Mapping/tuple 抛 ArtifactValidationError；规则一改副本会静默漂移
- 建议: reviewing.py 改 import canonical_artifact_digest（同包）或加一致性断言测试

**6. video_smoke 三个入口两套 TokenHub 环境变量名，run.py 完全绕过 provider_config [需要我审] ✓核**
- 位置: run.py:72-82（REM_TOKENHUB_API_KEY / REM_TOKENHUB_BASE_URL）vs provider_config.py:46-53,66-74（TOKENHUB_API_KEY / TOKENHUB_BASE_URL）
- 现象: 跑视频 smoke 要 REM_TOKENHUB_*、跑 image/tts 要 TOKENHUB_*；docs（testing.md:514,561）把两套名字都如实记录——不一致被文档固化；provider_config docstring 声称 shared 但 run.py 未用它；apps/api 权威命名是 REM_TOKENHUB_*
- 建议: provider_config 加 VIDEO_PROVIDERS 并让 run.py 走同一张表，统一到 REM_TOKENHUB_*（涉及 docs 同步更新）

**7. oumomo contracts 对 stage_timestamps 重复校验，同一错误报两次 [需要我审] ✓核**
- 位置: tools/oumomo_experiments/contracts.py:199-200 与 :211-212（判定域重合、错误串相同；211 是死分支）
- 建议: 删 211-212 两行（删除归审；测试可证行为不变——错误从两条变一条，注意有无测试断言错误条数）

**8. momcozy contracts 校验器 `if errors: return` 使检查结果依赖无关错误的累积顺序 [需要我审]**
- 位置: tools/momcozy_assets/contracts.py:106-110（_validate_recipe）、:149-153（_validate_provenance）
- 现象: 同一坏 recipe 在"文件齐全的坏 bundle"报 5 错、在"恰好缺 hashes.sha256 的坏 bundle"只报 1 错；两个校验器 guard 位置还不一致。fail-closed 未破坏，错误清单不可组合预期
- 建议: guard 只看本函数新增错误（base=len(errors) 技巧）或去掉 guard

**9. run.py 错误收据缺 ensure_ascii=False，与 image/tts 输出漂移 [需要我审]**
- 位置: run.py:111-131（错误分支）vs :224 成功收据有；image/tts 全有；当前 detail 全英文，纯格式问题

**10. video_smoke 包缺 `__init__.py`，测试靠 conftest sys.path hack [需要我审]**
- 位置: tools/video_smoke/（兄弟工具包均有）；apps/api/tests/unit/tools/conftest.py 注入 REPO_ROOT/tools
- 建议: 补 `__init__.py` 或在 conftest 注明 namespace-package 依赖

**11. private_gate 跨模块 import 私有 `_render_markdown`，baseline_id 两处硬编码 [需要我审]**
- 位置: tools/momcozy_assets/private_gate.py:18、:23 与 :278
- 建议: aggregate_index 提供 public render_markdown；baseline_id 从 _BASELINE_PATH.stem 推导

**12. lark md_check 尾部检查对"多个连续空行"失效（顺带发现）[需要我审]**
- 位置: tools/lark_daily_report.py（md_check 只剥一个 \n；`rstrip(" \t\x00")` 不含 \n）→ 尾部多空行时检查 PASS 且 fix 无效果
- 附: --md-check/--fix 全仓无文档/脚本引用（人肉流程随身工具）
- 建议: rstrip 扩成含 \n，或记档用途

**13. ORM server_default 与迁移漂移 ×2（同根因）[需要我审] ✓核**
- 位置: apps/api/app/adapters/db/video_project_models.py:118-120、video_generation_models.py:97-99（payload 声明 `'{}'::jsonb` 默认）vs 0016:62、0014:85（迁移无 server_default）
- 现象: env.py 只开 compare_type（migrations/env.py:31,39），此类漂移 autogenerate 永远发现不了；写入路径总是显式传 payload，潜在不一致非现行 bug
- 建议: 以迁移为准删 model 的 server_default（删除归审），或 env.py 开 compare_server_default=True 防回归

**14. reverse-proxy.example.conf 与生产 /console/ 拓扑矛盾，且全库无文档引用 [需要我审]**
- 位置: infra/reverse-proxy.example.conf:11-39（整站 / → 8080）vs docs/operations/production-deployment.md:11-16,68-90（旧厂占 /、SV-Agent 只在 /console/、web 不发主机端口）
- 建议: 更新 example 对齐 /console/ 拓扑，或文件头注明"另一种未采用的部署形态"；删除则归审

**15. .env.example 缺 4 个可选 settings 字段 [可直接修]**
- 位置: .env.example 对照 settings.py:24,27-31,62-65（REM_PROVIDER_TEST_TIMEOUT_SECONDS、REM_VIDEO_PROJECT_ASSET_MAX_BYTES、REM_OUTBOX_MAX_DELIVERY_ATTEMPTS/_AGE_SECONDS/_RETRY_BASE/_RETRY_MAX）
- 建议: 补一小节注释掉的可选参数（纯示例文件增补，现有 .env 不受影响）

## 低效

**16. dev compose api/worker 内联 27 条逐字节相同的环境变量（prod 已用锚点解决）[可直接修] ✓核（代理 difflib 0 差异）**
- 位置: infra/docker-compose.yml:47-73 与 :100-126；对照 docker-compose.prod.yml:1-41 的 x-api-environment 锚点
- 现象: 每加新变量要同步两处，漏一处即 api/worker 配置漂移；同时 12 个变量只在 prod 锚点存在（REM_REVIEW_*/REM_COS_*），开发者在 .env 改它们对 dev 容器静默不生效——锚点方案一并消除
- 建议: dev compose 也加 x-api-environment 锚点；**验证 = 改前后 `docker compose -f infra/docker-compose.yml config` 渲染输出逐字节一致**（另注意 reconciler 服务面差异一并复核）

**17. aggregate_index 单次编译重复全量哈希，每字节素材被 SHA-256 读 5-6 遍 [需要我审]**
- 位置: tools/momcozy_assets/aggregate_index.py:683/:719/:707-716/:762-763/:805
- 建议: compile 循环内先算一次 per-file digest dict 复用（纯 I/O 减半以上；正确性不变但改动面大，归审）

**18. momcozy validate.py 成功路径对库做两次全量 rglob 扫描 [需要我审]**
- 位置: tools/momcozy_assets/validate.py:10 与 :28
- 建议: 复用第一次 bundles 列表

## 记录备案（不动作，遵循 append-only）

- 迁移触发器两套命名约定（0002-0012 `trg_*_immutable` vs 0014+ `<table>_append_only`）——历史风格断裂，不改
- 3 个 revision id 与文件名不一致（0009/0010/0011）——alembic 以 revision id 为准，不改名
- 0011 用字符串 .replace() 派生 downgrade 函数体——当前正确但脆弱；新迁移直接写完整函数文本
- oumomo record.py 无生产调用方（仅测试+归档文档引用）——代理判断"暂留"（目录仍在活跃使用），下一轮再议
- video_smoke 三个入口 pydantic 校验失败会裸 traceback 而非 JSON 收据（与 #6/#9 同属入口外壳不统一，合并修）

## 已检查干净（免重复排查）

- **两个 artifact_contracts.py 无漂移**：tools 侧是 21 行 re-export shim（commit 9901b40 移权入 apps/api），32 个契约测试经 shim 锁定行为，docs 声明成立
- 迁移链单线：alembic heads = 0019_video_project_assets，19 个 revision 无分叉
- 已知两个无 LIMIT 查询的索引都在：ix_job_events_timeline(job_id, event_sequence)、ix_product_facts_snapshot(snapshot_id)
- 0012/0016/0019 downgrade 完整（触发器→函数→索引→表序正确，无遗漏对象）；0007 是重建索引非重复；0008 downgrade 顺序正确；无孤儿 sequence/函数
- sv_agent_models.py 13 张表与 0012 逐列一致；VideoProject/Asset 与 0016/0019 一致（除 #13）
- momcozy AGENTS 局部规则全部兑现（两次 fresh compile、244/235/9/36/198/2/8 三方互证、成功只报 baseline/state/count、不输出绝对路径）
- seed_sv_agent_dev_fixture.py 与现行 schema/CheckConstraint/枚举完全匹配，13 类记录逐列核对通过
- prod.edge.yml 与 nginx-console-location.conf 与 docs 声明一致（proxy timeout 多两行属超集）
- .env.example 其余字段全部有效（provider 系经 provider_credential_factory + REM_ 前缀规则读取，命名正确）
