# 质量评审门

> 更新日期：2026-11-08  
> 状态：技术评审、评审包和人工结论记录已实现；8 次真实素材运行已完成，operator 已全部记录 pass。2026-11-09 增加快速模式静音例外：无音轨的 S6 不再被音轨、字幕和峰值检查误判。

## 1. 目标

把“成片能不能进入下一阶段”从口头判断变成可执行的技术检查加人工决策：

- 技术门检查成片、时长、音轨、字幕、响度、静音、黑帧、回执和失败步骤。
- 评审包把成片、字幕、contact sheet、质量事实、回执和项目快照放在一个 ZIP 里，供人工盲评。
- 人工结论只允许 `pass`、`revise`、`reject`。技术门有 fail 时，`pass` 会被拒绝。
- 评审结论不改变项目的执行状态，也不代表发布、权利或商业批准。

## 2. 技术检查

| 检查 | 通过条件 |
| --- | --- |
| `artifact_present` | 成片存在于受控输出根 |
| `artifact_sha256` | 文件 SHA-256 与 `assemble_final` 记录一致 |
| `failed_steps` | 没有 failed 步骤 |
| `duration` | 与目标时长偏差不超过 0.3 秒 |
| `audio_present` | 有音轨；快速模式无音轨时由 `fast_mode_silent` 替代 |
| `fast_mode_silent` | 快速模式且无音轨；允许静音，替代音轨、字幕、峰值和静音比例检查 |
| `audio_not_truncated` | `audio_truncated=false` |
| `subtitles` | 至少 1 条字幕 cue |
| `quality_available` | 响度/静音/黑帧测量可用 |
| `peak_level` | 峰值不高于 0 dB |
| `silence_ratio` | 超过 0.4 为 warn，超过 0.8 为 fail |
| `black_frames` | 黑帧不超过 0 秒 |
| `receipts_present` | 至少 1 条 provider 回执，缺失为 warn |
| `receipts_redacted` | 回执不含 provider task id 或 input digest |

快速模式没有 TTS 和字幕步骤，因此始终不要求字幕。无音轨时，`audio_present`、`peak_level` 和 `silence_ratio` 也不适用，检查列表改为 `fast_mode_silent`；有音轨时仍检查音轨和峰值。普通场景仍是 13 个检查，静音快速模式是 10 个。

阈值可通过 `REM_REVIEW_*` 配置：

```text
REM_REVIEW_MAX_DURATION_DEVIATION_SECONDS=0.3
REM_REVIEW_WARN_SILENCE_RATIO=0.4
REM_REVIEW_MAX_SILENCE_RATIO=0.8
REM_REVIEW_MAX_PEAK_DB=0.0
REM_REVIEW_MAX_BLACK_SECONDS=0.0
REM_REVIEW_MIN_SUBTITLE_CUES=1
```

静音比例采用 warn/fail 两级，是因为 4 秒短片的正常配音会留下有意停顿；0.4 直接 fail 会误伤正常成片。

## 3. API

```text
GET  /api/v1/video-projects/{id}/review
POST /api/v1/video-projects/{id}/review
GET  /api/v1/video-projects/{id}/review/bundle
```

`GET review` 返回 `verdict`、`checks`、`facts`、`human_review`。普通场景 13 个检查，静音快速模式 10 个检查。`human_review` 为空表示待评审。

`POST review` 请求：

```json
{
  "reviewer": "local-reviewer",
  "decision": "pass",
  "notes": "optional"
}
```

技术门为 `fail` 时，`decision=pass` 返回 `409 REVIEW_GATE_BLOCKED`。`revise` 和 `reject` 始终可以记录。

`GET review/bundle` 返回 ZIP：

```text
final.mp4
captions.srt
contact-sheet.jpg
review.json
receipts.json
project.json
```

评审包中的 `project.json`、`receipts.json`、`review.json` 均通过白名单投影输出（媒体引用改为包内相对路径或剥离协议/域名/查询串的标识），并对 `captions.srt` 与自由文本执行敏感 URL/绝对路径脱敏及 `safe_projection` 二次拦截；回执不含 `task_id` 和 `input_digest`。ZIP 是临时文件，响应完成后删除。

## 4. 前端

项目页在成片存在时显示质量评审面板：

- 技术 verdict 和检查项
- 当前人工结论
- 下载评审包
- 评审人、结论、备注表单

## 5. 当前真实验证

P1.7b 使用本地 Private Gate 素材完成 8 次真实运行，S2/S5/S3/S4 各两次：

| 场景 | 素材 | 两次技术 verdict | 唯一 warning |
| --- | --- | --- | --- |
| S2 | approved 商品参考图 | pass / pass | 无 |
| S5 | approved 商品参考图 | warn / warn | `silence_ratio` |
| S3 | revision-needed 源视频，内部选片 | warn / warn | `silence_ratio` |
| S4 | revision-needed 实拍素材，内部选片 | warn / warn | `silence_ratio` |

8 次运行都没有 fail，`audio_truncated=false`，字幕存在。S3/S4 的 `video_analysis` 各抽取 3 帧；最终成片 10.033 秒、720×1280 h264+aac。S2/S5 使用 approved 商品图作为 VOD AIGC 参考图。

8 份评审包已生成到本地 ignored `outputs/p1.7b/reviews/`，评审索引为 `outputs/p1.7b/review-index.md`。ZIP 中 `receipts.json` 不含 provider task id。operator 已对 8 次运行全部记录人工 `pass`；技术 warn 仍保留在评审事实中，没有被人工结论覆盖。

2026-11-08/09 生产运行：S1 产品直出技术 verdict 为 `pass`，客户已记录人工 `pass`；S5 和 S4 技术 verdict 均为 `warn`，仅 `silence_ratio`，客户已记录人工 `pass`；S6 无音轨，客户选择“允许静音”，静音门部署后技术 verdict 重算为 `pass`，客户已记录人工 `pass`；S3 动作迁移技术 verdict 为 `pass`，客户已记录人工 `pass`，接受 3.733 秒成片。

## 6. 边界

- 评审包是本机验收材料，不进入公开仓库或能力图谱。
- 技术门通过不等于品牌、权利、商业、平台或发布批准。
- S3/S4 使用的是 `revision-needed` 内部选片素材，不是发布许可；S2/S5 的参考图虽为 `approved`，仍保留人工评审。
- 人工结论由 operator 记录为 `pass`，技术 verdict 仍保留，不能由人工结论覆盖。
- 评审结论 append-only 写入 `video_project_events`，不覆盖历史。
