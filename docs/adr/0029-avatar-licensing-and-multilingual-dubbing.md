# ADR 0029：数字人肖像/声音授权体系与多语言配音架构（AD-12）

- 状态：`Accepted`（协调人技术批复与负责人批复已通过，2026-12-29）
- 日期：2026-12-29
- 会话与归属：B9（`AD-12`）
- 关联决策：[ADR 0009](0009-paid-submit-fencing-and-reconciliation.md)、[ADR 0012](0012-multi-tenant-data-foundation.md)、[ADR 0016](0016-points-ledger-versioned-pricing-and-budget-attribution.md)、[ADR 0017](0017-media-asset-library.md)、[ADR 0020](0020-unified-storyboard-shots-and-multiclip-assembly.md)、[ADR 0022](0022-mcp-durable-runs-and-d72-auth.md)、[ADR 0023](0023-sell-price-card-ledger-port-and-managed-credentials.md)、[ADR 0024](0024-artifact-envelope-projection-and-sagepack-delivery.md)、[ADR 0027](0027-viral-replication-runtime-api.md)、[ADR 0028](0028-batch-variants-aspect-ratios-and-tenant-quotas.md)
- 调研依据：[数字人、口型与多语言供应商调研](../research/sv-agent-avatar-dubbing-vendors.md)

## 背景

SV-Agent 当前镜头模型仅覆盖普通生成视频（无镜头类型区分），供应商端口缺少 avatar、lip-sync 与 translation，`TtsRequest` 缺少语言字段，卖点闸门要求与中文/源语言原文精确相等，字幕字体校验写死 `Noto Sans CJK SC` 与 `fc-list :lang=zh`，且 `PointsLedgerService._quote_sell_for_operation` 会将未显式分支的操作落入 `"{op}:included"`（售价 0 点并挤占 W3-FIX1 的每项目 `¥9.00` included 成本上限）。

引入数字人口播、真人感手持/展示商品镜头与整片多语言配音/字幕时，最大风险在于**肖像权、声音权、合成内容标识义务与未确认译文幻觉**。没有有效授权记录的肖像和声音一律不得进入预扣或付费提交。

## 决定（草案）

1. **双表授权体系、只追加审计与双层零副作用拦截**：
   - 平台预置已授权形象与音色存全局治理表 `platform_licensed_talent_assets`（`GOVERNANCE_TABLES`，无 `tenant_id`，租户只读）；租户自有形象与音色存 `tenant_licensed_talent_assets`（`DIRECT_TENANT_BUSINESS_TABLES`，`tenant_id NOT NULL FK tenants.id ON DELETE RESTRICT`），天然兼容 `tenant_guard.py`。跨租户后台扫描必须显式携带 `SYSTEM_QUERY_EXECUTION_OPTION`。
   - 新增只追加审计表 `talent_license_audit_events`（`BEFORE UPDATE OR DELETE` 触发器强制不可变），记录授权增删改、状态变更与拦截审计。
   - 复用 `media_assets.py` 的 5 态 `rights_status` 与 `effective_rights_status` 实时过期降级模型；授权文案版本集中注册为 `avatar-rights-v1`（状态标为 `pending_owner_approval`）。
   - `TalentRightsGuard` 在入口层（网页 Studio 与 MCP `sage_quote`/`sage_run`）和执行层（Worker 预扣前二次复验）同时拦截缺失、未授权、已过期、地区不符、主体类型不符、范围不符六类情形，失败零副作用（0 预扣、0 outbox、0 submit_attempts、0 供应商调用）。
   - 启用数字人/多语言路径时，音色必须解析自授权记录，严禁兜底 `settings.tencent_mps_voice_id` 或写死占位 ID。
   - 本期默认关闭用户自传肖像/声音与声音克隆（`REM_AVATAR_TENANT_UPLOAD_ENABLED=false`），待负责人拍板。

2. **镜头类型扩展与范围诚实边界**：
   - 新增枚举 `ShotKind`（`standard_gen`、`avatar_talking_head`、`product_holding_live`），在领域、ORM 与迁移 `0041` 三处同步。
   - `video_project_shots` 与 `video_project_shot_versions` 增列记录类型、形象/音色引用、作用域、BCP-47 `locale`、ISO-3166-1 `target_region` 与 `lip_sync_enabled`；类型与授权引用进入 `input_digest`、幂等键与可选 `shot.*` 事件载荷。
   - `product_holding_live` 本期实现完整类型、授权拦截、计费、评审与假供应商闭环；真实专用手持商品物理交互模型留待 W5 真模型验证，并在交付信封 `known_unknowns` 中如实声明。

3. **只追加已确认卖点译文与分市场禁用词（不放宽精确匹配）**：
   - 新增 `product_fact_translations`（`EXPECTED_INHERITED_TABLES`，只追加触发器 `trg_pft_append_only`），绑定 `(fact_id, snapshot_id, locale, version)` 与 `source_claim_sha256`，沿用 `FactStatus` 四态。
   - 机器翻译产出恒为 `'proposed'`，推荐强制人工确认后变为 `'confirmed'`（待负责人拍板）；目标语言下口播与字幕必须经过 NFKC + `casefold` + 空白归一后与已确认译文精确相等，否则以 `FACT_TRANSLATION_UNCONFIRMED` 或 `FACT_RENDER_MISMATCH` 拦截。
   - 保留现有全局 `_PROHIBITED_RULES`，新增按目标市场 `market_code` 叠加的 `MARKET_PROHIBITED_RULES`。

4. **多语言独立子项目派生与禁止 0 点复用边界**：
   - 复用 B8 的 `parent_project_id` + 新增 `derivation_kind = 'multilingual_dub'`（`derivation_mode = 'dub_only' | 'dub_and_lipsync'`），每个目标语言拥有独立交付信封、评审、取消与账本归因，并继承免扣谱系追溯。
   - 仅 `dub_only` 且同画幅下允许 0 点复用源项目 `standard_gen` 无声画面片段；翻译、目标语言配音、字幕与数字人/口型片段一律禁止 0 点复用。
   - 抽单一纯函数 `compute_tts_input_digest`（强制含 BCP-47 `language` 与 `provider`），统一逐镜执行器与 B8 共享产物的 digest 计算。B8 `ck_bsa_kind` 保持不变。

5. **解耦供应商端口、多语言字体与评审扩展**：
   - 新增 `AvatarProvider` 与 `TranslationProvider` 端口，扩展 `TtsRequest.language`；开发期全部使用名称含 `fake` 的确定性本地桩，确保交付信封自动写入 `UNKNOWN_FAKE_PROVIDER`。
   - 将字幕字体校验扩展为按 `locale` 查表的 `verify_subtitle_font_for_locale_sync`（保留中文 `Noto Sans CJK SC` 与 `fc-list :lang=zh` 原样不动），建议在 `apps/api/Dockerfile` 增量安装 `fonts-noto-core` 覆盖拉丁语系，缺字体语系 fail-closed。
   - 保持 `ReviewCheck.status` 三态（`pass`/`warn`/`fail`），新增 3 项条件检查（`lip_sync_alignment`、`translation_fact_consistency`、`talent_rights_valid`）；无法自动验证的项（视觉唇形像素级同步、母语自然度、手持商品占位状态）通过扩展 `build_known_unknowns` 如实写入交付信封。

6. **计价追加 `sell-provisional-v3`、显式操作分支与红线保护**：
   - `sell-provisional-v1`、`v2` 零字节改动，`default_version` 保持 `"sell-provisional-v1"`；只追加 `sell-provisional-v3`（`provisional: true`），通过配置项 `REM_AVATAR_DUBBING_SELL_PRICE_CARD_VERSION` 锁版。
   - 扩展 `LedgerOperation`、`ck_ple_operation`、`ck_vpsa_operation`、`ck_vpr_operation`、`BillingOperation`、`PaidOperation`，新增 4 个独立操作：`avatar_video`、`lip_sync`、`dubbing_tts`、`translation`。
   - `_quote_sell_for_operation` 为 4 个新操作提供显式分支（均售价 > 0，绝不落入 `:included`，尤其翻译不得复用 `operation='text'`）；成本价卡仅追加 `fake-*` 规则，绝不编造真实单价。
   - 所有新付费入口走 `BUCKET_STUDIO_HIGH_COST` 并经记账预扣；Wave-4 真实扣费锁 `REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED` 保持 `false`。

7. **MCP 零 Schema 改动与语言代码 BCP-47 统一**：
   - 不修改灵魂仓与 11 个 MCP 工具的 `input_schema`（`contracts-pin.json` 保持 `04204b9a`），仅通过扩展 `adapters/mcp/workflows.py` 的工作流 slug 与 `inputs` 表达并同步售价卡 `mcp_workflow_credits`。
   - 语言代码统一 BCP-47，提供 `normalize_locale_bcp47` 兼容 B7 既有 `en` 枚举。

8. **迁移 `0041_avatar_licensing_dubbing` 与功能开关**：
   - `down_revision = "0040_batch_aspect_quotas"`；降级检查若存在 4 种新操作资金流水则报错拒绝（绝不删除不可变流水）。
   - 主开关 `REM_STUDIO_FEATURE_AVATAR_DUBBING` 默认 `false`。

## 比较过的方案

- **单表系统租户 UUID vs 双表分治（授权记录）**：双表分治直接复用 `tenant_guard.py` 现有守卫，零绕过风险，故采纳双表分治。
- **同项目多语言成片 vs 独立子项目派生**：独立子项目不破坏 B5 交付信封 `(project_id, version)` 覆盖语义，并复用 B8 免扣谱系追溯，故采纳独立子项目。
- **复用 `TextProvider`/`text` 操作 vs 独立 `TranslationProvider`/`translation` 操作**：复用 `text` 会直接落入 `:included` 0 点并挤占项目 ¥9 上限，故采纳独立端口与独立计费操作。
- **放宽卖点模糊匹配 vs 只追加已确认译文精确匹配**：模糊匹配会破坏卖点可核对根基并引发夸大功效风险，故采纳只追加已确认译文精确匹配。

## 后果

- 新增 4 张表（`GOVERNANCE +2`、`DIRECT +1`、`INHERITED +1`）、2 个纯端口、4 个计费操作与 4 项配置项。
- 肖像/声音授权、AI 生成标识措辞、多市场合规清单、译文是否强制人工确认及 `sell-provisional-v3` 占位价均须经负责人批复后进入正式实施与上线。
- 开发期全部跑在假供应商与一次性 PostgreSQL 上，不代表真实供应商可用或法律合规已通过。

## 回滚方式

- 业务回滚：关闭 `REM_STUDIO_FEATURE_AVATAR_DUBBING=false` 即停用全部新入口，保留已落库的授权、审计与账本数据。
- 结构回滚：迁移 `0041_avatar_licensing_dubbing` 仅在一次性测试库执行完整 `upgrade -> downgrade -> upgrade` 往返验证（存在新操作流水、授权记录、审计事件或译文数据时拒绝降级）；生产库只向前迁移。

## 批复后修订（2026-12-29）

1. **首批语种与字体（Q-T8 / Q-L3）**：首批仅支持 `zh-CN` 与 `en-US`（`REM_DUBBING_SUPPORTED_LOCALES=zh-CN,en-US`，名单外 `LOCALE_NOT_SUPPORTED`）。本期**不修改 `apps/api/Dockerfile`**，`en-US` 字幕复用既有 `Noto Sans CJK SC` 并以 `fc-list :lang=en family` 校验。
2. **仅平台预置 + 行业授权字段（Q-L1 + 纠正 #5）**：本期仅开放平台预置形象与音色，不做上传入口、不做声音克隆、不做任何租户授权 HTTP 写接口与租户审计读接口；授权表预留 `consent_method`、`consent_subject_matches_footage`、`review_status`，只有 `review_status='approved'` 能过守卫；写入仅经治理 CLI 与测试夹具并落审计。
3. **AI 标识按地区（Q-L2）**：取消 `REM_AVATAR_AI_DISCLOSURE_VISIBLE_BADGE_DEFAULT`。隐式标识（MP4 元数据 + 信封 `ai_disclosure`）强制不可关；`target_region='CN'` 画面角标强制不可关；其他地区默认打，关闭须显式 `acknowledge_disclosure_responsibility=true`（缺则拒），确认写审计并如实记录在信封与 `known_unknowns`。占位文字 `AI 生成` / `AI-generated`。
4. **假供应商显式装配（纠正 #1）**：新增 `REM_AVATAR_PROVIDER`、`REM_TRANSLATION_PROVIDER`、`REM_DUBBING_TTS_PROVIDER`（仅允许 `fake`），生产 compose 显式设 `REM_STUDIO_FEATURE_AVATAR_DUBBING=false` 并由 `test_deployment_hygiene.py` 断言。
5. **金标准 Digest 保真（纠正 #2）**：`TtsRequest` 默认 `zh-CN` 逐镜 digest 与 `standard_gen` 镜头版本 `input_digest` 与 `c76600d` 逐字节相同，逐镜 digest 与 B8 共享 digest 独立不合并。
6. **目标地区必填 & 源语言（纠正 #3/#4）**：引用形象或音色时 `target_region` 必填（`TALENT_LICENSE_REGION_REQUIRED`），仅允许 ISO-3166-1 alpha-2 加 `GLOBAL`；市场禁用词仅建 `CN`、`US` 示例；源语言取源项目 `brief.language` 归一值，派生 `locale` 必须与源不同。
7. **降级保护扩大（纠正 #7）**：`0041` 降级检查除新操作流水外，覆盖两张授权表、审计表与译文表，任一有数据即拒绝降级。
