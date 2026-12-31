# 生产架构规划

> 更新日期：2027-01-01（W5-V2 校准当前迁移 head `0042_project_cancelled_status` 与 `apps/studio` + `mcp-gateway` 双源部署形态）
> 状态：M1–M3 及 W1–W4 架构核心已落地（COS 双写与 `REM_COS_LEGACY_READ_PREFIXES` 只读回源、多租户与 Desktop Bearer + Web 会话/CSRF、统一分镜与多镜头合成、Studio API/SSE/直传、MCP 独立源持久化、迁移至 `0042_project_cancelled_status`、JSON stdout 日志、`/metrics` 与告警规则、`infra/ops/` 备份/对账/回滚脚本、`release-images.yml`、`REM_PAID_CALLS_ENABLED` 急停）。旧粉台四阶段退役见 [`legacy-pink-console-retirement.md`](legacy-pink-console-retirement.md)；上线速查见 [`launch-runbook.md`](launch-runbook.md)。本文保留部分早期目标拓扑说明，真实域名、桶名与服务器路径均以占位符 `<PUBLIC_DOMAIN>` / `<EDGE_NETWORK>` / `<OPS_SCRIPTS_DIR>` 代替。

## 1. 目标

把当前“单台服务器 + 本地输出卷 + 远程 PostgreSQL”的形态，规划成可恢复、可审计、可扩展的生产架构：

- PostgreSQL 只保存业务事实、状态和媒体元数据，不保存大文件或长期 base64。
- COS 保存原始素材、生成图、音频、视频、成片和临时评审包；本地只做缓存。
- 腾讯云服务器负责 API、worker、reconciler、web 和 edge；数据库与对象存储不暴露公网。
- 生产部署、迁移、备份、回滚和监控有明确边界，不依赖某台机器的本地目录。
- 当前公开访问的临时风险已由默认拒绝 Desktop Bearer 鉴权护栏（[ADR 0013](../adr/0013-desktop-bearer-identity-and-revocation.md)）取代，但网络限流、密钥轮换和费用熔断仍需保持。

## 2. 当前状态

| 层 | 当前实现 | 主要问题 |
| --- | --- | --- |
| Edge | 双源反向代理（`infra/reverse-proxy.example.conf`）：网页源 `web:8080`（`/` 为 `apps/studio/dist`，`/ops/` 为隔离旧调试台），MCP 独立源 `mcp-gateway:8081` | 历史单机过渡形态为 `/` 旧站 + `/console/`；上线需按 [上线前人工事项清单](pre-launch-manual-checklist.md) 绑定双域名与 TLS |
| Compute | 单台 Docker Compose：`postgres`（可选 `local-db`）、`redis`、`migrate`、`api`、`worker`、`reconciler`、`web`、`mcp-gateway` | worker 与 API 共享 CPU/内存；ffmpeg 可能拖慢 API |
| PostgreSQL | 托管 PG 的独立 `sv_agent` 库，迁移唯一 head 为 `0042_project_cancelled_status`（`alembic check` 0 漂移） | 角色、PITR 演练与连接池告警按生产环境持续验证 |
| Object storage | **已实现 COS 双写**（`DualWriteObjectStore` + `REM_COS_LEGACY_READ_PREFIXES` 只读回源），本地卷仅作缓存 | 需专用 CAM 子账号与版本控制/生命周期持续巡检 |
| COS bucket | 已验证可读写；已有 `media/` 前缀；当前 ACL 仅根账号 FULL_CONTROL，版本控制未开启 | 需要专用 CAM 子账号、独立 `sv-agent/` 前缀、版本控制和生命周期 |
| Media metadata | `video_project_assets` 和 `assemble_final` 保存本地 `storage_path` | 路径绑定单机；没有 bucket/key 语义 |
| Reference images | 部分 `brief.reference_images` 直接存 base64 data URI | 膨胀 PostgreSQL；重复存储；难以复用和审计 |
| Secrets | 服务器 `.env`、Fernet 加密的 provider 凭据；COS 接入凭据已收到 | 需要最小权限、轮换和集中管理；不要把根账号 key 写入应用 |
| Observability | **已实现 JSON stdout 日志、鉴权 `/metrics` 与随仓 Prometheus 告警规则**（M3-5）；`/health/ready` 全依赖检查 | 接入真实外部日志/告警通道（CLS/值班通知）为人工配置项 |
| Deploy | **已实现 `release-images.yml`（按 SHA tag）与 pull-only `docker-compose.prod.yml`**，配套 `infra/ops/` 备份/对账/回滚脚本 | 真实 TCR 凭据与生产恢复 RPO/RTO 演练为人工验证项 |

## 3. 目标拓扑

```text
Internet
  -> Tencent Cloud CLB / WAF (TLS, rate limit)
     -> edge nginx on app host
        -> /            legacy Short Video Factory
        -> /console/    SV-Agent web
        -> /console/api/ -> SV-Agent API

SV-Agent API / worker / reconciler
  -> PostgreSQL (private subnet, TLS)
  -> Redis (ephemeral broker/cache)
  -> COS private bucket (media source of truth)
       -> presigned GET URL -> provider fetch
       -> presigned GET URL -> reviewer download

CI (GitHub Actions)
  -> tests -> image build -> Tencent TCR
  -> deploy job -> migrate -> compose pull/up -> smoke -> rollback on failure
```

### 3.1 单机到可拆分

第一阶段不急于多机。先把单机做成可恢复、可观测、可回滚的形态：

- API 与 worker 分容器，设置 CPU/内存上限。
- worker 使用独立并发和队列；ffmpeg 任务不占满 API 的 CPU。
- Redis 只做 broker/cache，不保存业务事实；Redis 丢失后由 PostgreSQL 恢复。
- 本地 `outputs-data` 降级为缓存，COS 成为媒体事实源。

第二阶段再按负载拆：

- API/web 一台，worker/reconciler 一台；或 worker 使用独立云主机/容器组。
- PostgreSQL 使用独立托管实例，应用服务器不安装数据库。
- COS 作为公共媒体层，所有机器通过私有网络或 HTTPS 访问。

## 4. 腾讯云服务器与 edge

### 4.1 网络与入口

- 安全组只放行 22（限制来源）、80、443；不开放 5432、6379、8000、8080。
- 主机 nginx 继续做同域名双工作区，保持旧站独立回滚。
- `/console/api/` 保留 `limit_req`、`client_max_body_size 250m`、600 秒代理超时。
- web 内部 nginx 同步设置 `client_max_body_size 250m` 和代理超时，避免共享 edge 放行后被内层 1 MB 默认值拦截。
- 生产环境建议加 CLB/WAF；至少保留按 IP 的写请求限流。
- 公开访问是当前决策，不是长期安全边界；登录或 allowlist 必须作为后续独立批次。

### 4.2 容器与资源

| 服务 | 责任 | 生产建议 |
| --- | --- | --- |
| `web` | 静态资源与内层反代 | 仅绑定 `127.0.0.1`，由 edge 暴露 |
| `api` | FastAPI、读取、Gate、任务创建 | 2 个以内副本；限制 CPU/内存 |
| `worker` | Celery、provider 调用、ffmpeg | 独立容器；并发按 CPU 设 2 到 4；限制内存 |
| `reconciler` | outbox 投递与恢复 | 单实例；不与 worker 抢 CPU |
| `redis` | broker/cache | 不持久化为事实源；设置内存上限和淘汰策略 |
| `migrate` | Alembic 一次性任务 | 每次发布只运行一次；失败阻止 api/worker 启动 |

### 4.3 发布与回滚

- 镜像在 CI 构建，推送到腾讯云 TCR；服务器只 pull，不在生产机编译。
- 镜像 tag 使用 commit SHA，保留上一版 tag。
- 发布顺序：备份检查 -> `migrate` -> api/worker/reconciler -> web -> smoke -> 记录。
- 回滚：恢复上一版镜像 tag；数据库只做 forward migration，不依赖 downgrade。
- 迁移前必须有可恢复的 PG 备份；expand-first，先加兼容列/表，再切换读写。

### 4.4 Secrets

- 服务器 `.env` 权限 0600，不进入 Git；生产优先使用腾讯云 SSM/Secrets Manager。
- provider 密钥继续使用 Fernet 加密存储；`REM_CREDENTIAL_ENCRYPTION_KEY` 单独保管。
- COS 使用专用 CAM 子账号，按前缀最小权限；不要把主账号密钥写入应用。
- CI secret 与生产 secret 分离；轮换时保留旧 key 的解密窗口。

## 5. PostgreSQL

### 5.1 数据库与角色

| 数据库 | 用途 | 说明 |
| --- | --- | --- |
| `sv_agent` | SV-Agent 项目、事件、预算、评审 | 当前生产库 |
| legacy 数据库 | 旧 Short Video Factory | 若仍独立，保持独立；不与 SV-Agent 跨库查询 |

角色分离：

- `sv_agent_app`：只做 DML，供 api/worker 使用。
- `sv_agent_migrator`：只做 DDL，供 `migrate` 一次性任务使用。
- `sv_agent_backup`：只读，供备份和只读诊断使用。
- 不使用超级用户运行应用；不使用 `postgres` 账号连接应用。

### 5.2 连接与容量

- 应用只走私有网络/TLS；PG 不暴露公网 5432。
- API 连接池：小池，按副本数计算；worker 使用短连接或受控池，避免每个 Celery 任务创建无限连接。
- 监控 `max_connections`、活跃连接、等待锁、慢查询、磁盘、CPU、复制延迟。
- 大 JSONB 事件和 base64 参考图迁出后，PG 体积和备份时间会明显下降。

### 5.3 备份与恢复

- 开启腾讯云 PG 自动备份和 PITR；保留至少 7 天，重要阶段保留 30 天。
- 每次生产迁移前额外做一次逻辑备份；备份文件加密并放在独立 COS 前缀。
- 每季度做一次恢复演练；记录 RPO/RTO。建议目标：RPO 不超过 5 分钟，RTO 不超过 1 小时。
- 迁移使用 `migrate` 一次性任务；不在 API 启动时自动迁移。
- 生产不依赖 downgrade；回滚以恢复备份和上一版镜像为主。

### 5.4 高可用

- 生产使用主备/自动 failover 的托管 PG；单实例只用于开发或临时演练。
- 读写分离只用于报表/只读查询；业务写入仍走主库。
- 连接重试和超时要显式配置；数据库不可用时 API fail closed，不返回伪成功。

## 6. COS 对象存储

### 6.1 桶与访问边界

- 使用单独的私有 COS bucket，区域 `ap-singapore`；实际桶名通过 `REM_COS_BUCKET` 注入，不写入文档。
- 关闭公共读、公共写和静态网站；开启版本控制和服务端加密。
- 应用使用专用 CAM 子账号，只允许目标前缀的 `PutObject`、`GetObject`、`HeadObject`、`DeleteObject`。
- 运维使用独立凭据；应用凭据不用于 `coscmd` 日常操作。
- 本次收到的凭据只作为接入盘点使用；生产应创建专用子账号，并轮换本次凭据。

### 6.2 前缀规划

```text
sv-agent/
  prod/
    media/
      projects/{project_id}/source/{sha256}.mp4
      projects/{project_id}/images/{sha256}.png
      projects/{project_id}/audio/{sha256}.mp3
      projects/{project_id}/clips/{sha256}.mp4
      projects/{project_id}/final/{sha256}.mp4
    provider-inputs/{project_id}/{media_id}.mp4
    motion-references/{slug}/{sha256}.mp4
    reviews/{project_id}/{review_id}.zip
    backups/pg/{date}/
    tmp/
```

规则：

- key 使用不可猜测的 ID 和内容摘要；不把标题、用户输入或凭据放入 key。
- 媒体对象写入后不可变；修订生成新 key，不覆盖旧对象。
- `provider-inputs/` 只保存 provider 需要拉取的临时副本或引用；设置短生命周期。
- `motion-references/` 保存已授权的官方参考视频，保留来源、授权备注、SHA-256 和 ffprobe 事实。
- `reviews/` 保存评审 ZIP，30 天后可清理；正式验收记录仍在 PostgreSQL。
- `tmp/` 1 天过期；未完成分片上传设置 abort。

### 6.3 生命周期

| 前缀 | 保留策略 |
| --- | --- |
| `media/projects/...` | 长期保留；30 天后转低频，180 天后转归档 |
| `provider-inputs/` | 7 天 |
| `reviews/` | 30 天 |
| `tmp/` | 1 天 |
| `backups/pg/` | 按备份策略保留 30 到 90 天 |

### 6.4 Provider 访问

- 图片：VOD AIGC 继续接受 data URI 时可以不落临时 URL；大图优先存 COS，执行时生成短期 data URI 或签名 URL。
- 视频/动作参考：改为保存对象键并在执行期 **JIT 签发短效 presigned GET URL（默认与上限 `900s`，`DEC-M2-02` / `ADR 0014`）**，不再将 24h 长效 URL 存入项目 `brief`。
- 如果 provider 不接受签名 URL，使用专用 `provider-inputs/` 公共读前缀，key 不可猜测，任务结束后删除；这是例外，不作为默认。
- 所有 URL 在日志中脱敏；不记录签名参数、AK/SK 或完整对象路径。

### 6.5 CDN 与播放

- 用户播放成片时使用 COS 签名 URL 或 CDN 签名 URL，不公开桶。
- 需要公开预览时，使用 CDN + 短 TTL 签名；不要直接把私有桶改成公共读。
- 评审包下载走 API 生成的短期签名 URL，ZIP 过期后由生命周期清理。

## 7. 应用层改造

### 7.1 媒体对象模型

目标不让业务表保存本地路径或 base64。新增：

- `media_objects`：`id`、`project_id`、`kind`、`bucket`、`object_key`、`sha256`、`mime_type`、`size_bytes`、`duration_seconds`、`width`、`height`、`source`、`created_at`。
- `video_project_assets`：增加 `media_object_id`，保留旧字段做过渡；新写入以 `media_object_id` 为准。
- `assemble_final` 输出：增加 `media_object_id`、`object_key`、`storage_backend`。
- `provider_completed` 回执：记录 `media_object_id` 或 `object_key`，不记录本地绝对路径。

`media_objects` 和现有项目事件一样 append-only；修订生成新对象，不更新旧摘要。

### 7.2 ObjectStore 端口

新增应用端口：

```text
put_file(local_path, key, content_type) -> MediaObject
put_bytes(data, key, content_type) -> MediaObject
head(key) -> MediaObject | None
presign_get(key, ttl_seconds) -> str
delete(key)  # 仅运维/生命周期，不用于历史事实
```

适配器：

- `LocalObjectStore`：开发和测试。
- `CosObjectStore`：生产；使用腾讯云官方 SDK，读取 `REM_COS_*`。
- 测试使用 fake 或本地适配器；公开 CI 不接触真实 COS。

本地缓存：

- worker 下载 provider 输出后先写临时目录，校验 SHA-256/ffprobe，再上传 COS。
- API/worker 读取时优先本地缓存，未命中再 COS 下载；缓存按 SHA-256 命名，可清理。
- `outputs-data` 从事实源降级为缓存和临时工作区。

### 7.3 参考图与 brief

- 新上传的参考图先写 COS，`brief` 只保存 `reference_image_ids`/`object_key`，不再保存 base64。
- 旧项目中的 base64 做一次离线迁移：解析 data URI、校验 MIME 和大小、写 COS、替换为引用。
- 执行时按 provider 需要生成 data URI 或签名 URL；不在数据库里反复复制大图。

### 7.4 评审包

- 评审 ZIP 生成在临时目录，上传 `reviews/`，数据库记录对象 key 和摘要。
- API 返回短期签名下载 URL；ZIP 过期后由生命周期清理。
- 正式人工结论仍写入 `video_project_events`，不依赖 ZIP 长期存在。

## 8. 可观测性与告警

- 日志统一 JSON，带 `request_id`、`project_id`、`step_key`、`provider`、`error_code`；不记录密钥、签名 URL、完整 webhook 或用户隐私。
- 日志发送到腾讯云 CLS；本地保留 5 个 10 MB 文件作为兜底。
- 指标至少包括：HTTP 5xx、P95 延迟、队列深度、worker 心跳、步骤失败率、provider 错误码、付费提交量、COS 错误率、PG 连接/锁/磁盘。
- 告警：API 5xx 连续升高、worker 离线、队列积压、PG 连接耗尽、磁盘不足、COS 写入失败、付费调用异常增长。
- 只读 production smoke 作为发布 gate；不把 smoke 通过当成业务验收。

## 9. 安全与权限

- PostgreSQL、Redis、COS 不对公网开放；安全组按最小来源放行。
- SSH 限制来源；生产发布使用专用账号和密钥；密钥不进入仓库。
- CAM 子账号按桶/前缀最小权限；定期轮换；不使用主账号 AK/SK。
- 应用继续使用 Fernet 加密 provider 凭据；`REM_SETTINGS_WRITE_TOKEN` 保护设置写入。
- 公开访问阶段的限流、请求体限制、上传校验和监控必须保留；登录/allowlist 作为后续独立批准项。
- 任何 provider URL、COS 签名 URL、AK/SK、数据库连接串都不得进入日志、日报、文档或能力图谱。

## 10. 备份与灾难恢复

| 对象 | 策略 | 恢复目标 |
| --- | --- | --- |
| PostgreSQL | 自动备份 + PITR + 迁移前逻辑备份 | RPO 5 分钟，RTO 1 小时 |
| COS 媒体 | 版本控制 + 跨区域复制（可选）+ 生命周期 | 对象级恢复 |
| 服务器配置 | `.env`、Compose、nginx、证书备份 | 1 小时内重建 |
| 镜像 | TCR 保留最近 N 个 tag | 回滚到上一版 |
| 评审包 | COS 30 天；正式结论在 PG | 结论不依赖 ZIP |

恢复演练必须包含：新数据库恢复、COS 对象抽样校验、API/worker 启动、production smoke、一次受控视频项目读取。

## 11. 实施阶段

### Phase 0：盘点与访问

- 修复生产 SSH 通道；确认服务器、PG、COS 的实际网络和权限。
- 创建 COS 专用 CAM 子账号、桶策略和 `sv-agent/` 前缀；开启版本控制；验证上传、下载、签名 URL、生命周期。
- 做一次 PG 逻辑备份和恢复演练；记录当前库大小、连接数、慢查询。
- 盘点 `outputs-data` 中的项目、素材和成片；建立迁移清单。
- 验收：备份可恢复；COS 私有桶可读写且应用使用子账号；应用仍不依赖 COS 也能运行。

### Phase 1：COS 适配与双写

- 已实现 `ObjectStore` 端口（`app/ports/object_store.py`）和 `LocalObjectStore` / `CosHttpObjectStore` / `DualWriteObjectStore`（`app/adapters/storage/object_store.py`）。
- 新上传素材、生成图片/音频/视频、字幕和最终 `assemble_final` 成片在配置 `REM_COS_*` 后双写本地缓存与 COS `sv-agent/prod/media/...`。
- 读取资产、成片和评审包时优先命中本地缓存，本地缺失时自动从 COS 回源恢复。
- 提供 `/api/v1/video-projects/motion-references/presets` 与 `/api/v1/video-projects/motion-references`，支持工作台一键选用官方 M5 动作参考或直传动作参考视频并自动签发 24 小时 COS 签名 URL。

### Phase 2：Provider 输入与评审包

- 参考图从 base64 迁出；执行时生成 data URI/签名 URL。
- 视频、动作参考、评审 ZIP 走 COS 签名 URL。
- S3 动作参考视频使用官方站授权的参考素材，上传 `motion-references/`，记录来源和授权。
- 验收：provider 能拉取签名 URL；S3 动作迁移跑通；评审包可下载。

### Phase 3：PostgreSQL 硬化

- 分离 app/migrator/backup 角色；关闭公网；配置连接池和超时。
- 开启自动备份/PITR；做恢复演练；建立慢查询和连接告警。
- 验收：应用无超级用户；备份恢复通过；迁移 job 可重复执行。

### Phase 4：发布与可观测性

- CI 构建并推送 TCR；服务器 pull；迁移 gate；smoke；回滚。
- 日志接入 CLS；指标和告警上线；worker 资源隔离。
- 验收：一次发布可回滚；故障能在日志/指标中定位。

### Phase 5：访问边界

- 评估登录、allowlist、全局限额（P1.9 暂缓，不在本阶段偷偷上线）。
- 保留限流和请求体限制；对匿名创建/上传/付费调用做监控。
- 验收：公开访问风险有明确接受记录和缓解措施。

## 12. 待决策

1. 生产是否继续保持单台应用服务器，还是 Phase 2 就拆 worker？
2. PostgreSQL 是否升级到主备/自动 failover 的托管规格？
3. 私有 COS + 签名 URL 是否满足所有 provider；是否需要 `provider-inputs/` 公共读例外？
4. 是否为用户播放加 CDN，还是继续由 API 代理签名下载？
5. 旧 Short Video Factory 的数据库是否继续独立，还是与 SV-Agent 共用 PG 实例但分库？
6. 登录/allowlist 的时间点；P1.9 全局限额已暂缓，不能默认恢复。
7. 本次 COS 凭据的轮换和子账号创建由谁执行。

## 13. 非目标

- 不在本文批准新的视频模型、发布渠道、账号计费或社交发布。
- 不把 COS 当业务事实源；事实仍在 PostgreSQL。
- 不把评审包当长期归档；正式结论以 append-only 事件为准。
- 不把公开访问视为安全；限流、监控和后续登录仍是独立工作。
