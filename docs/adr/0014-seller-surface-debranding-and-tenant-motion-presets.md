# ADR 0014：卖家面去代号化、租户级动作参考预设与 JIT 短效签名

- 状态：已接受并实施（M2-5，`TODO-P0-01` / `TODO-P0-12` / `TODO-P1-18` / `TODO-P2-04` / `ACC-001` / `SUP-008`）
- 日期：2026-12-26
- 关联决策：[ADR 0006](0006-separate-public-synthetic-ci-from-private-asset-validation.md)、[ADR 0012](0012-multi-tenant-data-foundation.md)、[ADR 0013](0013-desktop-bearer-identity-and-revocation.md)

## 背景

在 M2 波次 1–2 合入后，卖家可见与可调用表面仍存在以下阻断项：

1. 历史代号（`SV-Agent`、`FactFrame`、`Reverse Engineer Mode`）直接出现在前端构建产物、HTML `<title>`、OpenAPI `info.title`、`/health/live`、公开 API 路径 `/api/v1/sv-agent/*` 与默认 COS 前缀中，触发 `Sage-Native-soul` `D04-05` `RULE-LEGACY-AGENT-BRAND` 硬阻断。
2. `POST/GET /api/v1/video-projects/motion-references*` 硬编码了单一品牌私有对象键与外站 CDN 兜底，且签发 86400s 长效预签名 URL 写入项目 `brief`（`ACC-001`）。
3. 3 个 Provider 适配器硬编码了开发机客户端指纹 `User-Agent: Magpie/0.1.1255`；账单 403 提示暴露了云权限策略名。

## 决策

1. **单一产品身份真源**：新增 `config/product-identity.json`（临时占位 C1：`商品短视频工作台` / `Product Video Workbench` / `product-video-workbench` / `PVW`）。后端通过 `app/domain/common/product_identity.py`、前端通过 `vite.config.ts`（`define` + `transformIndexHtml`）共同读取；定名后只需修改这一处文件。
2. **公开路径硬切换**：`/api/v1/sv-agent/*` 硬切为 `/api/v1/tasks*`（对外 `/api/desktop/v1/tasks*`），前端 `/sv-agent/tasks*` 硬切为 `/tasks*`；旧路径返回 `404`。
3. **COS 前缀只读兼容**：新写入默认使用 `product-video-workbench/media`。新增 `REM_COS_LEGACY_READ_PREFIXES`（默认空串；存量部署填 `sv-agent/prod/media`），仅在已通过租户鉴权与 DB 属主校验后，主前缀返回 `404` 时按序只读回源，不搬迁、不删除既有对象。
4. **租户级动作参考预设（迁移 `0027`）**：新增直属租户表 `motion_reference_presets`（零种子数据），API 提供 `GET`/`POST`/`DELETE`（`desktop.store` scope，与上传同档；API 仅允许 `storage_scope='tenant'` 且本租户对象键；`DELETE` 软删 `is_active=false`；跨租户读/删/引用返回同构 `404`；重复键返回 `409`）。新租户 S3 页展示中性空态与自主上传引导。
5. **JIT 短效签名（`DEC-M2-02` / `ACC-001`）**：`cos_motion_reference_presign_ttl_seconds` 默认值与上限均改为 `900`。上传与预设返回 `object_key`，项目 `brief` 存储 `motion_reference_object_key`，执行期 `VideoProjectStepExecutor._video()` 实时签发 `≤900s` URL；`input_digest` 与幂等键锚定稳定对象键而非易变签名 URL，保证重试不重复扣费。存量 `brief.motion_video_url` 若可解析出本租户 COS 对象键则自动改走 JIT 签发，否则按公网 HTTPS 经 `SsrfGuard` 校验。
6. **Provider UA 与账单/对比实验室脱敏**：`User-Agent` 改为 `REM_PROVIDER_USER_AGENT` 配置注入；账单页与 API 去除云策略名与控制台外链；`creative_comparison_lab.py` 去除 `leap`/`oumomo`/`momcozy` 文档路径。
7. **自动化守门**：`tools/ci/scan_seller_sanitization.py` 从灵魂仓 `sage-d04-05-seller-sanitization-v1.json` 动态加载 24 条规则，扫描 `dist/`、OpenAPI、代表性 API 响应、对象存储键与 Nginx 配置；`hard_block > 0` 阻断 CI。

## 后果

- 内部模块名（`sv_agent`）、DB 表名（`sv_*`）、环境变量前缀 `REM_*`、容器内网 DNS 别名（`sv-agent-api`/`sv-agent-web`）与 `tools/momcozy_assets/` 暂不修改，并在 M2-5 交接报告中登记暴露风险。
- 存量部署升级必须显式配置 `REM_COS_LEGACY_READ_PREFIXES=sv-agent/prod/media`。
