# SV-Agent 数字人、口型同步与多语言配音/翻译供应商调研

> 审计日期：2026-12-29
> 结论类型：公开资料只读调研 + 待批准适配器选型方案
> 当前交付状态：**未注册账号、未申请密钥、未调用任何供应商接口、未产生费用、未验证运行时**
> 关联文档：[视频生成模型选型](sv-agent-video-model-selection.md)、[模型路由方案](../product/model-routing-plan.md)、[ADR 0029（草稿）](../adr/0029-avatar-licensing-and-multilingual-dubbing.md)

## 1. 结论先行

本调研面向 SV-Agent B9（AD-12）所需的两类新镜头（数字人口播、真人感手持/展示商品）与整片多语言配音/字幕能力，对标 HeyGen 与 Arcads。**开发与验收前期一律使用名字含 `fake` 的本地假供应商**；任何真实供应商接入须先完成肖像/声音授权合规审查、商业转售协议核实、数据驻留确认与预算审批。

推荐按能力域解耦接入，避免绑定单一全包供应商：

| 能力域 | 端口抽象 | 推荐后续优先评估候选 | 禁用 / 暂缓 |
| --- | --- | --- | --- |
| 数字人口播（+内置口型） | `AvatarProvider` | HeyGen API（按秒钱包、预估端点、175+ 语言）、Creatify Aurora API（公开按秒扣点、单图驱动） | `yt-video-humanactor` 与腾讯云 VOD `Vidu avatar/lip-sync` 继续默认禁用（见 [视频模型选型](sv-agent-video-model-selection.md)） |
| 独立口型同步 | `AvatarProvider`（`lip_sync`） | Sync.so API（`lipsync-2` / `lipsync-2-pro` / `sync-3`，按输出帧公开计价） | 未获商业授权与 B2B 赔偿审查前不接入 |
| 真人手持/展示商品 | `AvatarProvider`（`product_holding_live`） | Arcads API（含 Product Holding 演示，但仅限 Pro+ 且公开价表不全，待商务询价） | 真实 SKU 手持保真度为 `unknown`，未实测前不得对外承诺 |
| 多语言配音（TTS / Dubbing） | 扩展 `TtsProvider`（加 BCP-47 `language`） | ElevenLabs API（`Multilingual v2` 29 语言、商业许可明确） | 腾讯云 MPS `tts-l1-multilingual_v2` 已被底层 `t2a-v2` 拒绝（见 [模型路由方案](../product/model-routing-plan.md)），不作多语言主路由 |
| 文本翻译 | `TranslationProvider` | 现有 `TextProvider`（`vod/gpt-5.5` / `tokenhub/deepseek-v4-flash`）与 DeepL API（欧洲语种 + Glossary API）可按语种双挂 | 不经人工确认的机器译文禁止直接进入配音/字幕 |

## 2. 四层状态声明（与视频模型选型口径一致）

| 状态 | 含义 | 本次能否证明 |
| --- | --- | :---: |
| `publicly-documented` | 供应商官网、定价页、文档或服务条款有公开说明 | **能**（本调研唯一覆盖层） |
| `configured` | 已注册账号并配置密钥与开通权限 | **不能**（未注册账号、未申请密钥） |
| `contract-verified` | 已签署 B2B 商业协议、确认转售权、数据驻留与 SLA | **不能** |
| `runtime-verified` | 已发起真实 API 调用并通过媒体探测、账单对账与盲评 | **不能**（未调用任何接口） |

> 凡公开资料未明确披露的价格、SLA、数据驻留、B2B 转售赔偿上限等，下文一律标注为 **`unknown`**，**不推测价格**。

## 3. 候选供应商能力、接口、计价与许可条款矩阵

> 访问日期：全部公开来源均于 **`2026-12-29`** 检索核对。

### 3.1 数字人口播、手持商品与口型同步候选

| 供应商 | 形象库 / 特色能力 | 语言与口型能力 | API 接口形态 | 公开计价方式（非合同价） | 许可条款与合规要点 | 当前 `unknown` 项 | 来源（访问：2026-12-29） |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **HeyGen API** | 预置 Stock Avatars、Custom Digital Twins、Avatar 6（Turbo/Pro） | 175+ 语言与方言；Video Translate 支持 Speed / Precision 两档口型模式；可输出 SRT/VTT | 异步 REST（`X-Api-Key`），Webhook / 轮询；提供 `POST /v3/pricing/estimate` 预估；`GET /v3/video-translations/languages` | 独立 Pay-As-You-Go API 钱包（与网页订阅分离，最低预存 $5）；按输出秒/分钟计费。公开资料未列出全型号固定单价表，具体型号单价需按官方估算端点确认（第三方估算区间不作为合同价引用） | 付费计划与付费 API 含商业权；免费层仅限个人非商用且带水印；自传人像/声音必须具备明确合法同意 | 各引擎正式 B2B 单价表、中国区数据驻留与合规出境条款、B2B 转售赔偿上限、SLA | [docs.heygen.com](https://docs.heygen.com)、[heygen.com](https://www.heygen.com) |
| **Arcads** | 1,000+ 签约付费真人 AI 演员；支持 Product Holding（手持商品/App 演示） | 多语言与声音克隆（Pro+ 支持无限自定义演员） | Pro 及以上套餐开放 API；失败生成自动退积分 | 月度积分池订阅制（年付约 8 折）：Starter 约 8,000 cr/月（官网未挂公开静态价表）、Creator 约 16,000 cr/月、Pro 约 48,000 cr/月（可结转，含 API）。单条标准口播约 800 cr；精确美元 API 合同价为 `unknown` | 公开说明所有平台演员均为签约同意并获报酬的真人，授予全球非独占商业营销许可；要求使用者遵守 AI 合成标识规则与广告真实性法规 | 公开固定美元价表（官方仅在应用内/帮助中心动态展示）、API 精确端点与并发上限、真实物理 SKU 手持保真度、数据驻留 | [www.arcads.ai](https://www.arcads.ai) |
| **Creatify API（Aurora）** | 单张人像 + 音频驱动高保真数字人（`aurora_v1` / `aurora_v1_fast` / `aurora_v2`，480p–2K） | 唇形同步、眨眼、手势与情绪表达；`aurora_v2` 最长 59.7s，`aurora_v1` 最长 5 分钟 | REST 异步任务：`POST https://api.creatify.ai/api/aurora/`（`X-API-ID` / `X-API-KEY`） | 独立 API 订阅 + 按秒扣点：Starter $99/月（500 cr）、Pro $299/月（2,000 cr）；`aurora_v1` 1 cr/s、`aurora_v1_fast` 0.5 cr/s；`aurora_v2` 480p 0.4 / 720p 0.7 / 1080p 1.4 / 2K 2.8 cr/s | 核心条款称付费用户拥有生成创意并可无水印商用；禁止未经同意的真实个人深伪 | 独立 API 下手持物理 SKU 的可控精度、数据保留期、SLA、中国区访问与出境合规 | [docs.creatify.ai](https://docs.creatify.ai)、[creatify.ai](https://www.creatify.ai) |
| **Synthesia API** | 企业级 Stock Avatars、Custom Avatars 及实时 Interactive Avatars | 140+ 语言与口音；Dubbing API 支持仅配音或配音+口型 | REST API（Script-to-Video）与 WebRTC/LiveKit（Interactive） | 标准视频走套餐积分（约 100 cr/分钟）；Dubbing API 仅音轨 $0.40/min、含口型 $0.80/min；Interactive Avatars 仅形象 $0.05/min、全栈 $0.10/min | 付费层含商业权；预置形象经真人同意；SOC 2 Type II、GDPR、ISO 42001 认证 | 面向跨境带货 UGC 口播/手持商品的风格匹配度、API 批量并发上限、合同 SLA | [developers.synthesia.io](https://developers.synthesia.io/)、[synthesia.io/api](https://www.synthesia.io/api)、[synthesia.io/pricing](https://www.synthesia.io/pricing)、[terms](https://www.synthesia.io/legal/terms-of-service) |
| **Sync.so（Sync Labs）** | 专职视频口型同步引擎（不自带数字人演员库） | 跨语言音频驱动口型：`lipsync-1.9.0-beta`、`lipsync-2`、`lipsync-2-pro`、`sync-3`（4K + 遮挡检测） | REST 异步：`POST /v2/generate`、`GET /v2/generate/{id}`、`POST /v2/generate/estimate-cost`（`x-api-key`） | 订阅 + 按输出帧计费（25fps 折算参考）：`lipsync-1.9` $0.02–$0.025/s、`lipsync-2` $0.04–$0.05/s、`lipsync-2-pro` $0.067–$0.083/s、`sync-3` $0.107–$0.133/s；TTS ~$0.0032–$0.004/s、Dubbing ~$0.08–$0.10/s | 实际账单按实际输出帧计算；用量费通常不退；高阶企业版可去水印与协商批量队列 | 肖像授权责任分界细则、B2B 版权赔偿上限、数据保留周期、中国区访问稳定性 | [docs.sync.so](https://docs.sync.so)、[sync.so](https://sync.so) |
| **TokenHub / 腾讯云 VOD 现有通道** | `yt-video-humanactor`、`Vidu avatar / lip-sync` | `unknown` | 见现有视频适配器 | `unknown`（未核对对应新接口单价） | 在 [视频模型选型](sv-agent-video-model-selection.md) 中明确**默认禁用** | 肖像/声音权利门、API schema、计费与地域均未核验 | 仓内 [sv-agent-video-model-selection.md](sv-agent-video-model-selection.md) |

### 3.2 多语言配音（TTS / Dubbing）候选

| 供应商 | 语言数 / 音色能力 | API 接口形态 | 公开计价方式（非合同价） | 许可与声音同意条款 | 当前 `unknown` 项 | 来源（访问：2026-12-29） |
| --- | --- | --- | --- | --- | --- | --- |
| **ElevenLabs API** | `Multilingual v2` 原生支持 29 语言（含中/英/日/韩/德/法/西/阿等）；支持跨语种音色保持与 Dubbing API | 同步/流式 TTS + 异步 Dubbing API | 订阅积分 + 按量计费：`Multilingual v2`/Expressive 约 $0.08/1k 字符；Flash/Turbo 约 $0.04/1k 字符；Dubbing API 约 $2.20/源分钟 | 免费层严禁商用且需署名；Starter（$6/月）及以上含商业许可。克隆声音要求明确可验证同意，PVC 含身份核验 | B2B 多租户平台转售授权细则、音色库分地区限制、中国区延迟与数据驻留 | [elevenlabs.io](https://elevenlabs.io) |
| **腾讯云 MPS TTS-L1** | `tts-l1-v3` 仅实测中文；`tts-l1-multilingual_v2` 实测被底层 `t2a-v2` 拒绝 | TC3 签名同步 `TextToSpeech` | `unknown`（仓内仅含合成成本占位 `¥0.20/1k 字符`） | 声音克隆需独立权利门，未进默认路由 | 多语言可用排期、系统音色跨引擎兼容性 | 仓内 [model-routing-plan.md](../product/model-routing-plan.md) |

### 3.3 文本翻译候选

| 供应商 | 语言数 / 术语控制 | API 接口形态 | 公开计价方式（非合同价） | 数据隐私与商业条款 | 当前 `unknown` 项 | 来源（访问：2026-12-29） |
| --- | --- | --- | --- | --- | --- | --- |
| **DeepL API** | 36+ 生产核心语言（含中/英/日/韩及欧盟主要语种）；**原生确定性 Glossary API（`/v2/glossaries`）** | REST 同步文本/文档翻译 | 按源文本字符计费：Developer 免费层一次性 100 万字符（不重置）；Growth 订阅制含月度配额与超额计费（公开精确超额单价以官网结算页为准，此处标 `unknown`）；文档最低计 50,000 字符/份（SRT/TXT 精确计） | Pro/API 层承诺不保存、不用于训练；遵循 GDPR 严格隐私框架 | 中译英/日/西电商短文案自然度与 LLM 对比基准、国内区域直连延迟 | [docs.deepl.com](https://docs.deepl.com)、[deepl.com/pro-api](https://www.deepl.com/pro-api) |
| **现有 `TextProvider`（LLM）** | 覆盖主流全球语种；可按提示词定制品牌语气 | 已有 OpenAI-compatible 适配器 | 按 token 计费（仓内已有合成占位成本，正式账单未核对） | 依赖现有中转条款与数据驻留设置 | 与 DeepL 在卖点事实保真度/幻觉率上的盲测对比 | 仓内 [model-routing-plan.md](../product/model-routing-plan.md) |

## 4. 各目标市场“AI 生成”标识公开法规参考（仅供法务审查，非法律意见）

| 市场 / 平台 | 公开法规或政策要点 | 公开来源（访问：2026-12-29） | SV-Agent 当前状态 |
| --- | --- | --- | --- |
| **中国大陆** | 《人工智能生成合成内容标识办法》（2025-09-01 施行）及配套国标 GB 45438-2025：深度合成情形须显式标识，导出文件含显式标识，元数据含隐式标识 | [国家网信办原文](https://www.cac.gov.cn/2025-03/14/c_1743654685896173.htm) | **待法务确认**（技术上 `CN` 强制角标 + 隐式元数据） |
| **欧盟（EU）** | EU AI Act Article 50（2026-08-02 起适用）：合成音视频机器可读格式标识、深伪逼真媒体向受众可感知披露 | [EU AI Act Article 50 FAQ](https://digital-strategy.ec.europa.eu/en/faqs/transparency-obligations-under-article-50-ai-act) | **待法务确认** |
| **美国（US）** | FTC Act Section 5 禁止欺骗性合成证言/广告；加州与纽约州等存在合成演员披露相关州法 | [FTC 公开合规指导](https://www.ftc.gov/business-guidance) | **待法务确认** |
| **TikTok / Meta** | 要求逼真 AI 生成音视频通过 C2PA 元数据检测或广告主手动勾选 AI 标签 | 平台公开政策页面（需投放前复核最新条款） | **待负责人确认** |

### 4.1 行业头部授权与水印机制补查（负责人批复前补查，访问：2026-12-29）

- **用户自有形象/声音同意机制**：
  - HeyGen：本人摄像头现场录授权声明（链接 24 小时有效；上传预录仅企业版）[HeyGen Avatar Consent](https://developers.heygen.com/docs/avatar-consent)
  - Synthesia：现场录制、须与素材同一人并确认成年 [Synthesia Personal Avatars](https://docs.synthesia.io/docs/personal-avatars)、[Licensing](https://help.synthesia.io/en/articles/6341928-synthesia-video-licensing)
  - Creatify：授权视频 + 人工审核约 24 小时 [Creatify BYOA](https://docs.creatify.ai/api-documentation/custom-avatar/byoa)
  - 腾讯云数智人：书面授权书 + 口述授权视频 [腾讯云数智人文档](https://cloud.tencent.com.cn/document/product/1240/96268)
  - ElevenLabs：仅允许克隆本人声音，现场朗读验证码 [ElevenLabs Voice Cloning](https://elevenlabs.io/docs/eleven-api/concepts/voice-cloning)
  - Arcads：用户自行确认有权（行业内最松）[Arcads AI Avatars for Ads](https://help.arcads.ai/en/articles/17595054-ai-avatars-for-ads)
- **AI 标识与水印实践**：
  - HeyGen：每个视频强制隐形水印与 C2PA，付费输出不加画面水印，画面披露由客户负责 [HeyGen EU AI Act Compliance](https://help.heygen.com/en/articles/11395771-heygen-s-compliance-with-the-eu-ai-act)
  - Synthesia：每次下载强制 C2PA + TrustMark 隐形水印、不提供无水印版，另提供可选画面 AI 标签 [Synthesia AI Video Detector](https://www.synthesia.io/post/synthesia-free-ai-video-detector)

## 5. 推荐适配架构与停止线

1. **三端口解耦**：在 `apps/api/app/ports/` 新增 `AvatarProvider`（覆盖 `avatar_talking_head`、`product_holding_live` 与独立 `lip_sync`）和 `TranslationProvider`，并扩展 `TtsProvider`（`TtsRequest.language` BCP-47）。开发期全部使用名称含 `fake` 的确定性本地桩。
2. **禁止隐式降级**：数字人或手持商品镜头失败时严禁静默降级为普通图生视频或未授权人物素材；口型同步失败时严禁伪装已同步。
3. **W5 真实 Smoke Test 前置门**：在获批预算前严禁调用任何上述 API。真实接入前必须完成：
   - 正式签订 B2B 协议并确认转售权、平台预置形象肖像/声音授权证明覆盖全部目标市场；
   - 确认数据驻留、零训练条款、跨境传输合法性及临时 URL 留存期限；
   - 核实实际合同单价并校验不击穿 D-75 `¥0.025/点` 成本红线；
   - 确认法务对 `avatar-rights-v1` 与 AI 标识方案（位置、措辞）的书面批准。
4. **当前 12 项核心 `unknown`（未核实前不得对外承诺）**：
   1. HeyGen 全引擎 B2B 正式秒价与企业协议；
   2. Arcads 静态美元价表、API 精确端点与并发上限；
   3. Arcads / Creatify 对真实物理 SKU 手持交互的保真度与失败率；
   4. 各候选供应商的真实 P50/P95 时延与审核拒单率；
   5. Sync.so 版权赔偿上限与数据保留期；
   6. ElevenLabs 多租户平台转售条文细节与国内延迟；
   7. DeepL Growth 超额单价与中国区直连合规；
   8. 现有国内 TokenHub / VOD 数字人接口 schema、单价与授权链；
   9. 各供应商是否支持稳定的签名 Webhook（未证明前一律按轮询设计）；
   10. 各候选供应商对中国大陆、欧盟、美国的数据驻留与 ZDR 支持；
   11. 中国 GB 45438-2025、EU AI Act Art.50、FTC 与各社媒平台对具体电商场景的最终法律判定；
   12. 用户自传肖像/声音的活体核验供应商选型与成本。

命中任一停止线（缺有效授权、缺法务确认、缺合同转售权、缺数据驻留依据、缺预算批准）时，一律在提交前拒绝，不得“先试调用”。
