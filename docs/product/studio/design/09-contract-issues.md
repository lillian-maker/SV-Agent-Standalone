# 09｜契约问题清单（只列不改）

> 本会话严格只读消费 `docs/product/studio/api-contract.openapi.yaml` 与 `docs/product/studio/mocks/`，未修改任何契约或假数据文件。
> 以下 10 项是编写 8 份页面规格与主流程走查时核实到的字段/能力缺口，建议由后端或 W0-2 维护方在后续会话排期评估。

| 编号 | 所在接口 / Schema | 缺口说明 | 影响的页面 / 原则 | 建议处置 |
| :---: | --- | --- | --- | --- |
| C-01 | `GET /api/v1/studio/video-projects/{project_id}` (`StudioProjectDetailOutput`) | 响应缺少 `product_id`（以及 `product_title`） | 项目工作区 `/projects/:projectId`：点击引用卖点无法直接回跳 `/products/:productId#fact-:factId`（影响设计原则 #3） | 在 `StudioProjectDetailOutput` 补充可空 `product_id` / `product_title`；暂由前端从创建上下文或 `storyboard` 关联补查 |
| C-02 | `GET /api/v1/video-projects/{project_id}/shots` (`ShotOutput`) | 缺少单镜 `quality_tier`、`error_code`、`user_message` 以及 `bound_facts` 简要文案（目前只有 `bound_fact_ids` UUID 数组） | 项目工作区：无法仅凭 `shots` 列表渲染失败人话原因（需再查 `versions`），也无法在未拉商品详情前展示卖点短句 | 建议补充 `latest_error_code`、`latest_user_message`、`bound_facts_summary` 与 `quality_tier` |
| C-03 | `POST /api/v1/studio/intents` / `GET /api/v1/studio/metadata` | 产品规格 §2 提及创作页“可套用模板入口”，但 OpenAPI 中暂无模板列表接口 | 创作首页 `/create` | 确认首版是否去掉模板区，或新增只读 `GET /api/v1/studio/templates`（本轮 F0 原型不展示不可用模板入口） |
| C-04 | `StudioProjectDetailOutput` | 缺少 `fast_mode`、`is_archived`、以及默认配音/转场/背景音乐配置 | 项目工作区与列表：无法标识“快速模式生成 · 未经人工分镜确认”或已归档状态 | 在详情与摘要中补充布尔字段 `fast_mode`、`is_archived` |
| C-05 | `GET /api/v1/studio/products/{product_id}` (`ProductDetailOutput`) | 每个卖点仅有 `referenced_project_count`，无引用项目 ID/标题列表；商品详情也无来源链接字段 `source_url` | 商品与卖点页 `/products/:productId` | 需提示影响范围时建议补 `referenced_projects`（限摘要数组）；如需展示导入源链接，脱敏后补 `source_url` |
| C-06 | `GET /api/v1/studio/video-projects` (`StudioProjectSummary`) | 列表项缺少 `is_archived` 与 `fast_mode`（但查询参数支持 `include_archived`） | 项目列表 `/projects`：无法在包含已归档视图中区分哪些项目已归档 | 在 `StudioProjectSummary` 补充 `is_archived`、`fast_mode`、`product_title` |
| C-07 | `GET /api/v1/studio/media-assets` (`StudioMediaAssetItem`) | 缺少 `thumbnail_url`、`aspect_ratio`、`product_id` 与 `source_project_title` | 资产库 `/assets`：卡片网格展示比例与来源项目名称需二次查项目详情 | 补充可选 `thumbnail_url`、`aspect_ratio`、`source_project_title` |
| C-08 | `POST /api/v1/credits/estimate` (`CreditEstimateOutput`) | 假数据样本中 `available_credits` 与 `sufficient_balance` 为 `null`；且 `POST /api/v1/studio/intents` 响应缺少 `breakdown` 明细 | 创作首页 `/create`：无法仅靠预估响应展示“是否余额充足”（需前端再发一次 `GET /api/v1/credits/balance`） | B4 接真实售价卡时统一填充 `available_credits` 与 `sufficient_balance` |
| C-09 | 成片“存入资产库”操作 | `api-contract.openapi.yaml` 无显式 `POST /media-assets` 保存按钮接口（后端成片完成后自动入库） | 项目工作区成片区：文案需诚实写成“已存入资产库 · 查看”而非“点击存入” | 保持自动入库，前端明确展示“已自动存入资产库”并链接 `/assets?asset=...` |
| C-10 | `docs/product/studio/mocks/endpoints/*.json` | 列表接口假数据（项目、商品、资产、账目明细）通常仅含 1 条样本，缺乏多状态（空、部分失败、等待对账、已取消）组合样本 | F1/F2a/F2b/F3 开发期预览与验收 | 建议后续由契约维护方在 `mocks/endpoints/` 补充多条覆盖不同状态的合成列表样本（F0 原型内基于同结构补充演示状态并标注来源） |
