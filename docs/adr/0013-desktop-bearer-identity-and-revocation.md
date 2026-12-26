# ADR 0013：Desktop Bearer v1.2 身份接入、静默建档、即时吊销与 v3 资源票据

- 状态：已接受并实施（M2-3，`TODO-P0-01` / `TECH-004` / `PROD-008` / `SEC-001` / `DEC-M2-14`）
- 日期：2026-12-26
- 关联决策：[ADR 0010](0010-default-deny-access-guard-and-resource-tickets.md)、[ADR 0012](0012-multi-tenant-data-foundation.md)

## 背景

M2-2 建立了三张治理表（`tenants`、`org_units`、`tenant_memberships`）和全链路 `tenant_id` 边界，但入口鉴权仍停留在 M1 的静态共享令牌 `X-Access-Token`：

1. 无法验证 Sage OIDC 签发的非对称 JWT Bearer 令牌，也无法区分 `desktop.commerce.read`、`desktop.store`、`desktop.governance.write` 三档 scope。
2. 缺乏即时会话吊销（`jti`/`sid`/`sub`）、`D-88.3` 账号注销永久墓碑（`account_deleted`）以及 `D-69` 首登静默建档防滥用限流。
3. 浏览器媒体/导出 `v2` 资源票据未绑定 `user_id` 与 `jti`，也未使用独立签名密钥，无法在令牌吊销时同步作废已签发票据。
4. M1 的静态 `X-Access-Token` 缺乏审计留痕且默认开启，不符合多租户上线安全基线。

## 决策

### 1. OIDC Bearer v1.2 验签架构（PyJWT + 自研 SsrfGuard JWKS 客户端）

- **验签库**：采用成熟库 `PyJWT[crypto]>=2.10,<3`（`uv.lock` 锁定 `pyjwt==2.15.1`），替代自写 JWS 解析器。
- **Decode 前严格预检**（`app/domain/identity/jwt_verifier.py`）：
  - 令牌总长度上限 `16384` 字节，禁止空白字符，严格三段结构；
  - 拒绝危险 header 注入字段：`jku`、`x5u`、`jwk`、`x5c`；
  - 显式 `alg` 白名单：`RS256`、`RS384`、`RS512`、`ES256`、`ES384`、`ES512`（拒绝 `none`、`HS*`、`EdDSA` 等）；
  - `kid` 必须非空；
  - ECDSA 签名必须为规范 raw `r||s` 定长字节（拒绝 ASN.1 DER 编码签名）；
  - `jwt.decode` 显式传入单元素 `algorithms=[preflight.alg]` 与 `options={"require": ["exp", "iss", "aud", "sub"], ...}`，时钟偏移容忍度 `60` 秒（与灵魂仓 `sage-desktop-bearer-v1.schema.json` 一致）。
- **JWKS 拉取与缓存**（`app/adapters/identity/jwks_client.py`）：
  - **不使用** `PyJWKClient`，继续通过 `SsrfGuard` + IP pinning + TTL 缓存 + single-flight + 5 秒冷却强制刷新（未知 `kid` 时触发）拉取公钥；
  - 使用 `RSAAlgorithm.from_jwk` / `ECAlgorithm.from_jwk` 构造公钥，并严格校验 `kty`、`crv`、`use` 与 JWT `alg` 匹配，防止算法与密钥类型错配攻击。
- **版本门禁**：校验 `X-Sage-Desktop-Version >= 0.2.11` 与 `X-Sage-Contract-Epoch >= 1.1`，低于底线返回 `426`（`HOST_VERSION_UNSUPPORTED` / `UPGRADE_REQUIRED`）。

### 2. 五张身份与审计表（迁移 `0025_identity_bearer_governance`）

在 M2-2 的 38 张数据库表基础上新增 **5 张表**（数据库总表数 **43 张**，ORM 元数据 42 张 + `alembic_version`）：

| 表名 | 用途 | 不可变保护 |
| --- | --- | --- |
| `identity_users` | 外部身份对应的内部最小用户锚点（不含密码、原始邮箱或手机） | 普通表 |
| `external_identities` | `(issuer, subject)` 唯一映射至 `identity_users.id` | 普通表 |
| `desktop_token_revocations` | 即时吊销记录（支持 `jti`、`sid`、`sub` + `revoked_before`） | 普通表 |
| `account_deletion_tombstones` | `D-88.3` 永久注销墓碑（`reason='account_deleted'`，无视 `iat`） | PG `BEFORE UPDATE OR DELETE` 触发器 |
| `identity_audit_events` | 身份解析、静默建档、限流与 break-glass 使用审计闭表 | PG `BEFORE UPDATE OR DELETE` 触发器 |

### 3. `billing_account_id` 契约出处与未来迁移路径

依据协调人附加约束 #1，已核验灵魂仓以下原文：

- `docs/contracts/schemas/sage-identity-provisioning-v1.schema.json:$defs.IdpClaims`：`additionalProperties: false`，不包含 `billing_account_id` 声明。
- `docs/contracts/desktop-identity-provisioning-v1.md:L23-L24,L38,L84,L120`：个人建档同事务创建 `Tenant(kind=personal)` 与 `BillingAccount(kind=personal)`。
- `docs/contracts/sage-desktop-bearer-v1.schema.json:L98`：枚举引导与受保护请求通过 `X-Billing-Account` 传递账户 UUID。
- `docs/decisions/D-88-epoch-1-4-runtime-contracts-and-audit-closure.md:L38`（`D-88.2`）：现阶段 `Sage-2.0` 仍以 `BillingAccount.id` 为对外稳定 UUID，三表正式对齐在 `R-Wave-3`。

**当前策略**：静默建档时，若已验签 JWT 显式携带合法 UUID 类型的 `billing_account_id` 声明，则原样采用；因现行 `IdpClaims` 未签发该字段，缺省时本地生成 `uuid4()` 写入个人 `tenants.billing_account_id` 并返回给 `GET /api/v1/auth/accounts`。

**未来迁移路径**：待 Sage Store 统一计费服务就绪并在 JWT 声明或同步事件中签发权威 `billing_account_id` 后，执行一次性只读对账与幂等更新脚本（将本地生成的个人 `tenants.billing_account_id` 替换为权威 UUID），随后将静默建档切换为“缺失声明则 fail closed”。因所有业务表仅引用 `tenants.id`，该替换不影响业务外键与历史数据。

### 4. 哈希算法分工（附加约束 #2）

- **审计 `sub_hash`**：严格按 `docs/contracts/desktop-identity-provisioning-v1.md:L82`（「原始 subject 的 SHA-256，不存原值」）使用**裸 SHA-256**。
- **其余全部隐私哈希**（`email_hash`、`phone_e164_hash`、`subject_hash`、`ip_hash`、`device_hash`、`ua_hash`）：使用带域分隔符的 **HMAC-SHA256**，密钥取自 `REM_IDENTITY_HASH_KEY`（生产环境启动强制必填），禁止使用裸 SHA-256。

### 5. 三档 Scope、D-71 过渡开关与治理角色

- 每条非豁免业务路由（67 条注册路由，豁免仅 `GET/HEAD /health/live` 与 `/health/ready`）在 `ROUTE_AUTH_POLICIES` 中显式声明唯一 scope（`desktop.commerce.read`、`desktop.store` 或 `desktop.governance.write`）与 `account_policy`；未登记路由（含动态探针）一律默认拒绝 `403 desktop-token-scope-denied`。
- `desktop.governance.write` 路由同时要求租户成员角色为 `owner` 或 `billing_admin`（否则 `403 ROLE_FORBIDDEN`）。
- 过渡开关 `REM_SAGE_GOVERNANCE_WRITE_TRANSITION_ENABLED` 默认 `false`；仅在显式开启时允许 `desktop.commerce.read` 临时通过治理写 scope 检查（仍须满足治理角色）。
- 人工评审与对账操作者字段（`reviewer` / `operator`）改为取自已验签的权威身份主体 `user_id`，不再信任请求体自报值。

### 6. D-69 静默建档、即时吊销与 D-88.3 永久墓碑

- **已绑定主体稳态读取**：命中 `(issuer, subject)` 且未吊销/注销时直接放行，**不消耗**建档限流配额。
- **未绑定主体防滥用限流**：基于 Redis（同 IP `3/h`、`10/d`；同设备指纹 `2/d`），超限 fail closed 返回 `429 PROVISIONING_RATE_LIMITED` + `Retry-After`。
- **静默建档边界**：严格仅限 `email_verified=true`；仅 `phone_number_verified=true`（无已验证邮箱）一律返回 `403 desktop-account-not-linked`；`phone_number` 在写边界做 `+` 前缀 E.164 归一化，仅作辅助绑定键。
- **即时吊销**：`POST /api/v1/auth/sessions/revoke` 写入 `desktop_token_revocations`，下一次请求零缓存延迟返回 `401 desktop-token-revoked`。
- **账号注销永久墓碑**：`POST /api/v1/auth/account/delete` 严格按顺序：写入永久 `account_deleted` 墓碑 → 吊销全部桌面令牌 → 清理 `external_identities` 并停用用户与成员。鉴权命中墓碑时**无视 JWT `iat`**，一律拒绝 `401 desktop-token-revoked` 且携带 `reason: "account_deleted"`，并封堵以同邮箱新 `sub` 静默复活。

### 7. `v3` 资源票据与独立密钥

- 媒体/导出 Cookie 升级为 `v3`：`v3.{exp}.{iat}.{nonce}.{tenant_id}.{b64(user_id)|-}.{b64(jti)|-}.{path_digest}.{sig}`，HMAC 域分隔符 `b"sv-agent:resource-ticket:v3"`。
- 签名密钥与认证令牌彻底解耦，使用独立环境变量 `REM_RESOURCE_TICKET_SECRET`（支持 `REM_RESOURCE_TICKET_SECRET_PREVIOUS` 零停机轮换）。
- 读取媒体/导出资源时同步复核 `v3` 票据所绑定的 `(user_id, jti, iat)` 是否被吊销或命中墓碑；旧 `v1`/`v2` 票据一律拒收（`401 RESOURCE_TICKET_INVALID`）。

### 8. M1 Break-Glass 默认关闭与 `dev-oidc` 隔离

- `REM_BREAK_GLASS_ACCESS_ENABLED` **默认 `false`**，仅在显式开启时接受 M1 `X-Access-Token`；每次使用均向不可变表 `identity_audit_events` 写入 `auth.break_glass.used` 审计记录。
- `dev-oidc` 服务与 `/dev/token` 仅允许出现在 `infra/docker-compose.yml`（开发与 E2E）。生产启动强校验 `REM_SAGE_DESKTOP_OIDC_JWKS_URI` 必须为 `https://` 且主机名不得为 `dev-oidc`（含子域）；`test_deployment_hygiene.py` 对 `infra/docker-compose.prod.yml` 做静态防回归断言。

### 9. 对外 Bearer 路径别名与网关 Authorization 边界（`DEC-M2-15`）

锁定契约 `sage-ingress-routing-contract-v1` 规定网关默认剥离 `Authorization`，仅在 `/api/desktop/`、`/mcp/v1`、`/mcp/v1/` 恢复；`sage-desktop-bearer-v1` 规定 `base_path = /api/desktop`。为此：

- **后端最外层 ASGI 中间件 `DesktopPathAliasMiddleware`**（`app/api/auth.py`、`app/main.py`）：
  - 仅在 `scope["path"]` 与 `scope["raw_path"]` 同时通过严格规范性校验时，将 `/api/desktop/v1/<suffix>` 改写为 `/api/v1/<suffix>`；
  - 记录 `scope["state"]["original_path_prefix"] = "/api/desktop"` 与 `original_path`，供日志及 M2-4 错误信封判定（`/api/desktop/` 别名路径可输出 Soul 信封，直连 `/api/v1` 保持 RFC 9457）；
  - 严禁通过 `include_router` 双重挂载；OpenAPI 路径与 `69` 条注册路由清单（67 条声明 scope + 2 条健康探针豁免）保持不变；
  - 对 `/api/desktop/v1/../`、`//`、`.`、`\`、控制字符及编码绕过 `%2F`/`%5C`/`%2E`/`%00` 一律 fail closed 返回 `404 NOT_FOUND`。
- **前端与 smoke**：
  - `apps/web/src/api/client.ts` 新增 `desktopApiUrl()` 仅将 API 调用改写至 `/api/desktop/v1/*`；浏览器直载媒体/导出 URL 继续使用 `apiUrl()` 保留在 `/api/v1/*`（依赖 `v3` `HttpOnly` Cookie，不依赖 `Authorization`）；
  - Vite dev proxy 同步支持 `/api/desktop`；Playwright E2E 与 `tools/production_smoke.py`（可通过 `--api-prefix` 覆盖）默认走 `/api/desktop/v1`。
- **Nginx 归属**：边缘 Nginx 的 `Authorization` 默认剥离与三处恢复由 M2-4 负责，本 ADR 不改 `infra/nginx`。

## 后果

- 生产环境默认进入 OIDC Bearer v1.2 模式；无 Sage OIDC 的独立部署（形态 A）必须显式开启 `REM_BREAK_GLASS_ACCESS_ENABLED=true` 并承担每次请求的不可变审计写入开销（详见 [production-deployment.md](../operations/production-deployment.md) §2.2）。
- `infra/docker-compose.prod.yml` 与 `.env.example` 同步补齐 `REM_VIDEO_PROJECT_EXECUTION_LEASE_SECONDS=900`（`DEC-M2-14`）。
- 全部身份拒绝响应遵循 RFC 9457 `application/problem+json` 与灵魂仓错误码/HTTP 状态闭表，并零泄漏原始 `subject`、邮箱、手机号或令牌。
