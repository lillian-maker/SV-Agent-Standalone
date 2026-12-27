# 交付物对照表与点数口径对照（签名交付包 / 产物信封 / 点数单位）

> 会话：`W0-2` · 灵魂仓契约基线：`Sage-Native-soul @ 04204b9a39e9e3765475455989b1aaaade283d67`（Epoch `1.4`，只读）
> 关联决策：[ADR 0023](../../adr/0023-sell-price-card-ledger-port-and-managed-credentials.md)、[ADR 0024](../../adr/0024-artifact-envelope-projection-and-sagepack-delivery.md)

---

## 第一部分：签名交付包（`.sagepack`）逐项比对

**灵魂仓锁定权威**：`docs/contracts/schemas/sage-artifact-bundle-v1.schema.json`（155 行，Epoch `1.4`）
**仓内实现**：
- `apps/api/app/adapters/sagepack/models.py`（L1–L98）
- `apps/api/app/adapters/sagepack/packager.py`（L1–L460）
- `apps/api/app/api/routes/sagepack.py`（L1–L96）

### 1.1 `SagepackManifest` 与核心子结构逐字段比对

| 契约字段 / 约束 | 灵魂仓定义（`sage-artifact-bundle-v1.schema.json`） | 仓内实现位置与行为 | 结论 |
| --- | --- | --- | :---: |
| `format` | 必填，const `"sage.sagepack.v1"`（L111） | `packager.py:190` 写入；`L292` 校验 | **一致** |
| `bundle_id` | 必填，`^[A-Za-z0-9][A-Za-z0-9._-]{2,127}$`（L112） | `packager.py:38,164,406` 正则完全一致 | **一致** |
| `bundle_version` | 必填，SemVer（L113） | `packager.py:39,166` 正则完全一致 | **一致** |
| `artifact_kind` | 必填，6 枚举：`knowledge_base`/`extension_package`/`skill`/`workbench`/`workflow`/`tool_service`（L114-L116） | `models.py:7-14`、`packager.py:46-54,168`；路由 `sagepack.py:76` 用 `"workflow"` | **一致** |
| `bundle_sha256` | 必填，64 位小写 hex（L117） | `packager.py:101-110,186,194,397-402` 计算并校验 | **一致** |
| `canonical_json_sha256` | 可选，64 位小写 hex（L118） | `packager.py:203-206,346-354` 生成并强校验（签名覆盖未签 manifest） | **一致** |
| `files[]` | 必填非空数组，每项 `{path, sha256, size_bytes}`，`additionalProperties: false`（L78-L87, L119-L123） | `packager.py:175-184,356-395` 全量核验路径安全、无重复、无多出未登记文件、大小与 SHA-256 | **一致** |
| `signature` | 必填 `{signature_alg:"ed25519", key_id, signature_hex(128 hex)}`（L88-L97, L124） | `packager.py:212-216,295-311` 强校验算法与长度 | **一致** |
| `created_at` | 必填 ISO 8601 date-time（L45-L49, L125） | `packager.py:88-90,187,196` UTC `%Y-%m-%dT%H:%M:%SZ` | **一致** |
| `issued_by` | 可选 string(1..128)（L126） | `packager.py:199-200` 可选写入；`sagepack.py:80` 填 `"product-video-workbench"` | **一致** |
| `payload_encoding` | 可选 `base64`/`binary_sagepack`（L127） | `packager.py:197` 固定写 `"binary_sagepack"` | **一致** |
| `additionalProperties` | 顶层/子对象均 `false`（L62, L76, L86, L96, L129, L152） | `packager.py:56-70,285-289` 使用 `_ALLOWED_MANIFEST_KEYS` 拒绝额外字段 | **一致** |

### 1.2 公钥环、信任锚与 7 步 Fail-Closed 校验比对

| 校验项 | 灵魂仓要求（行号） | 仓内实现 | 结论与差距 |
| --- | --- | --- | --- |
| 禁响应/包内自带信任根 | `forbidden_response_trust_fields`: `pinnedPublicKeyPem`、`publicKeyPem`、`trustSelfSigned`（L13-L15, L22） | `packager.py:43-45,113-126,277-283` 递归扫描并拒绝 | **一致** |
| 7 步校验顺序 | 解析 → 查公钥环 → 拒自带公钥 → 拒未知/轮换/吊销/超期 kid → 验 Ed25519 → 验 canonical 与每文件 SHA-256 → fail-closed（L19-L27） | `packager.py:231-413` 全部覆盖（注：步骤 2 与 3 互换了“拒自带公钥”与“查 kid”，安全性等价但更早拦截攻击载荷） | **一致**（更早拒恶意字段） |
| 失败原因枚举 | 8 项枚举（L139-L150） | `models.py:15-24` 8 项枚举完全一致 | **一致** |
| 宿主官方公钥环来源 | `host_compiled_official_public_key_ring`（L12, L64-L77, L138） | `packager.py:433-459` 从 `REM_SAGEPACK_PUBLIC_KEY_RING_FILE` 读取；`models.py:90,97` 输出 `key_ring_source="host_compiled_official_public_key_ring"` | **可复用（部署时注入外部文件，禁止自生成）** |
| 业务接线范围 | 需覆盖视频成片、交付信封与证据清单 | `api/routes/sagepack.py:45,73-81` 仅打包 `/review/bundle` 评审包（不含 `final.mp4` 成片与对外产物信封） | **缺失（B5 补齐 `/delivery-bundle`）** |

> **小节结论**：`adapters/sagepack/` 打包器与验签器已与 `sage-artifact-bundle-v1.schema.json` **完全对齐、可直接复用**。B5 只需新增成片交付包入口 `/api/v1/video-projects/{project_id}/delivery-bundle`，把 `final.mp4`、字幕、评审摘要与对外产物信封一起传入 `build_sagepack(...)`；`artifact_kind` 对成片交付维持 `"workflow"`，Store 登记声明为 `"workbench"`。

---

## 第二部分：产物信封（`ArtifactEnvelope`）原文摘录与逐字段比对

> **关键核查结论**：灵魂仓 `docs/contracts/` 下**没有** `ArtifactEnvelope` 的锁定 JSON Schema（44 份锁定契约零命中）。相关定义仅以描述性表格与规则散落在 PRD、规格与架构决策文档中。

### 2.1 灵魂仓原文摘录（带确切路径与行号）

1. **`docs/product/sage-prd-native-operating-system-master-stable.md:129`**：
   > `| 10 | ArtifactEnvelope | artifact_id | case_id, stage_id, producer_expert_id, schema_ver, content_hash, evidence_refs[], known_unknowns[], created_at | 不可变；跨工单交接只认已验收 Envelope（D-06/08）。 |`
2. **`docs/product/sage-prd-native-operating-system-master-stable.md:187`**：
   > `- waiting：等待上游跨工单 ArtifactEnvelope、真人 ReviewPacket 批复或外部定时窗口；须记 REC-CASE-EXCEPTION 含等待条件与超时升级链。`
3. **`docs/product/sage-prd-modules-and-nodes-spec-stable.md:67`**：
   > `2. 二级展开关联 OperatingCase（主价值流、唯一 Lead、当前 STG-01～08 进度条、异常态 waiting/rework/frozen 徽章、ArtifactEnvelope 交接连线）。`
4. **`docs/product/sage-prd-modules-and-nodes-spec-stable.md:93`**：
   > `1. Tab 1 专业交付物验收：展示 ArtifactEnvelope 列表、版本、哈希、来源工单、STG-06 保障结论与预览/Diff，供接收方执行 StageAcceptanceRecord(ACCEPT/REWORK)。`
5. **`docs/product/sage-prd-modules-and-nodes-spec-stable.md:184`**：
   > `| SVC-04 | External Case Control & Preset Resolver | 依据已发布场景制度建单去重、选定唯一 Lead 与有限 Worker、装配不可变 RoleReleaseBundle、校验 ArtifactEnvelope 交接，阻断自由互聊。 | ... |`
6. **`docs/product/sage-prd-modules-and-nodes-spec-stable.md:297`**：
   > `| 阶段 | 必产 ArtifactEnvelope | 模型外硬门禁校验 | 失败 / 异常流转 |`
7. **`docs/specs/sage-six-repo-capability-mapping-stable.md:75`**：
   > `| D03-06 | ArtifactEnvelope ＋ StageAcceptanceRecord 跨工单交接验签 | context | ... | 仅提供跨阶段协作场景参考，不含交接验签实现。 |`
8. **`docs/specs/duty-slot-baseline-part-2.md:676`**：
   > `- 任务目标：为工单设计 Lead/Worker 需求、交接产物 ArtifactEnvelope、复核支持与回退安排。`
9. **`docs/architecture/sage-audit-six-repo-mece-capabilities-stable.md:137`**：
   > `| D03-06 | ArtifactEnvelope ＋ StageAcceptanceRecord 跨工单交接验签 | O(ADR-0007, case-record-contract), P(场景:00-项目管理/wf-i-智能体工程) | D-06,D-08 | DESIGN | P0 |`
10. **`docs/architecture/sage-decisions-native-agenticos-stable.md:3051`**：
    > `3. **只引用正式验收的阶段产物**。引用保留来源工单、产物 ID、版本、哈希和验收记录。核对 ArtifactEnvelope 与来源工单一致。来源工单的 Stage Acceptance Record 必须为 ACCEPT，并实际包含该产物。聊天记录和无来源摘要不能替代验收。`
11. **`docs/architecture/sage-audit-six-repo-mece-capabilities-stable.md:279`**：
    > `| CON-02 | 单 Case Agent vs 独立分身受控组队文案残留 | ... | 以 D-08 + D-53 + ADR-0012 为准：50 岗位为独立数字分身，模型外 Case Control 实行「唯一 Lead ＋ 有限 Worker ＋ ArtifactEnvelope 交接 ＋ 禁自由互聊」。 |`
12. **`docs/integration/sage-repo-contribution-pointer-stable.md:95`**：
    > `- D03-06: hot-article-csrf-r2-builder-20260809(D03 域，锚点 D03-06：抽两件——(a) ArtifactEnvelope：规范 JSON manifest 携带全量文件账（pat…)`

### 2.2 逐字段比对（灵魂仓原文 vs 仓内 `apps/api/app/domain/sv_agent/artifact_contracts.py:238-270`）

| 灵魂仓原文要求（`master-stable.md:129` / `decisions:3051`） | 仓内 `ArtifactEnvelope` 字段（行号） | 分类判定 | 对外交付信封投影定稿（AD-7） |
| --- | --- | :---: | --- |
| `artifact_id`（主键） | `artifact_id`（L240） | **一致** | `artifact_id`（保留） |
| `case_id`（来源工单） | 无（仅 `task_ref` L242、`run_ref` L243） | **缺失** | `case_id`（`string \| null`，从 B5 只读上下文指针原样带回） |
| `stage_id`（阶段标识） | 无 | **缺失** | `stage_id`（成片交付固定 `"STG-05"` / 对应环节枚举） |
| `producer_expert_id`（产出专家） | 无 | **缺失** | 生态内部带标准岗位 ID；**卖家公开 API 视图脱敏为 `producer_role_label`（如“视觉视频与素材生产”），防触发 D04-05** |
| `schema_ver`（信封结构版本） | `schema_version`（L239） | **改名** | `schema_ver`（如 `"video-delivery-envelope.v1"`，对齐灵魂仓原文命名） |
| `content_hash`（内容指纹） | `content_digest`（L249） | **改名** | `content_hash`（实际 `final.mp4` 字节 SHA-256，64 位小写 hex） |
| `evidence_refs[]`（证据引用） | `source_refs: tuple[SourceRef, ...]`（L247）+ `input_refs`（L246） | **改名 / 拆分** | `evidence_refs[]`（引用已确认/锁定卖点快照、评审记录摘要等） |
| `known_unknowns[]`（已知未知项） | `limitations: tuple[str, ...]`（L252） | **改名** | `known_unknowns[]`（如实填入，如假供应商/无人工复核/用户声明卖点，禁止留空充数） |
| `created_at`（创建时间） | `created_at`（L253） | **一致** | `created_at`（UTC ISO 8601） |
| 版本（`modules-and-nodes:93` / `decisions:3051`） | `version: int`（L244） | **一致** | `version`（正整数，重新合成递增） |
| 验收记录（`decisions:3051`） | 无（`status` 为内部生命周期态 L245） | **缺失** | `acceptance_status`（`pending_review`/`accepted`/`rework_required`/`rejected`） |
| — | `artifact_type`（L241） | **多余 / 原文未规定** | 不对外承诺 |
| — | `task_ref`（L242）、`run_ref`（L243） | **多余 / 原文未规定** | 不对外承诺（改由 `source_project_id` 标识来源视频项目） |
| — | `status`（L245）、`subject_binding`（L248） | **多余 / 原文未规定** | 不对外承诺（保留内部使用） |
| — | `evidence_level`（L250）、`proof_level`（L251） | **多余 / 原文未规定** | 不对外承诺 |
| — | `supersedes_artifact_id`（L254） | **原文未规定（保留作溯源）** | `supersedes_artifact_id`（`string \| null`，重新合成指向旧信封） |

> **处理决定（ADR 0024）**：仓内 `domain/sv_agent/artifact_contracts.py` 的内部 `ArtifactEnvelope` **零改动**；B5 新增独立对外投影模型，只导出原文明确要求的字段 + 最小版本溯源（`version`、`supersedes_artifact_id`、`source_project_id`、`acceptance_status`、`context_pointers`）。

---

## 第三部分：点数口径并排对照表（单位已锁定 `1 点 = ¥0.1`）

| 对比维度 | 《SageOS 生态全景深度报告》（旧说法，已作废） | 灵魂仓冻结契约 `docs/contracts/registries/sage-commercial-catalog-purchase-2026-12.v1.json`（L1–L185，2026-12-19 冻结） | 仓内现行实现（[ADR 0016](../../adr/0016-points-ledger-versioned-pricing-and-budget-attribution.md) & `domain/billing/price_card.py:18-19,397`） |
| --- | --- | --- | --- |
| **1 点价值** | `1 点 = ¥1` | 约 `¥0.10–¥0.12`（**标准口径 `1 点 = ¥0.1`**） | **`1 点 = ¥0.1`**（与灵魂仓一致） |
| **套餐示例** | Pro ¥199，月赠 120 点 | Pro ¥199 含 **2000 点**（L43-L51）；1000 点包 ¥119（L90-L96） | 不涉及套餐售卖，仅记账 |
| **汇率锚点** | 未明确 | `fx_usd_cny: "7.30"`（L20） | `DEFAULT_FX_USD_CNY = Decimal("7.30")`（L18） |
| **每点可变成本上限** | 未锁死 | `max_variable_cost_per_credit_cny: "0.025"`（L21） | `DEFAULT_MAX_COST_PER_CREDIT_CNY = Decimal("0.025")`（L19） |
| **取整规则** | 未明确 | `ceil_to_integer_credit`（L22） | `ROUND_CEILING` 向上取整整数点（L11, L397） |
| **零扣点豁免** | 未明确 | `desktop_deterministic_calculators` 等（L23-L27） | `deterministic-v1` 豁免为 0 点（L27, L357-L366） |
| **视频条目价格** | 分镜 15 点、15s 成片 45 点（成本约 ¥11–16） | **无视频条目** | 仅含合成开发价卡（`is_synthetic: true`），无正式视频售价 |
| **Wave-4 扣费锁** | 未明确 | `STORE_WORKFLOW_LIVE_CHARGE_ENABLED: false`（L38） | `store_workflow_live_charge_enabled: bool = False`（`apps/api/app/settings.py:113`） |

> **定稿结论（2026-12-27 负责人拍板）**：统一采用 **`1 点 = ¥0.1`**，仓内 `ADR 0016` 与 `price_card.py` 无需修改。W0-2 接口契约草案所有点数字段只声明 `integer`（单位：整数点），不写死任何视频价格；正式视频售价在 B4 设计闸门时基于 `¥0.025/点` 红线提出候选方案（参考反推：成本 ¥11–16 的 15 秒成片至少约 450–640 点，分镜方案至少约 140–200 点），由负责人最终拍板。
