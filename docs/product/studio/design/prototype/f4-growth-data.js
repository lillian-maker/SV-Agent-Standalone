/* SV Studio F4 离线原型合成示例数据（零真实客户、零品牌、零密钥、零内部地址） */
window.__F4_DATA__ = {
  rightsVersion: "vr-rights-v1",
  rightsText: {
    "zh-CN":
      "我确认已合法持有或获授权上传本参考视频，仅用于提取视频结构与节奏特征进行分析，不用于复制其画面、音频、配乐、人物肖像、商标、品牌标识或原始文案。我理解系统不会迁移原视频素材，且上传文件将仅保留有限周期后自动删除。",
    "en-US":
      "I confirm that I lawfully hold or am authorized to upload this reference video solely for extracting structural and pacing patterns for analysis, and not for copying its visuals, audio, music, likenesses, trademarks, brand marks, or original copy. I understand that original media will not be carried over and that the uploaded file will be automatically deleted after a limited retention period."
  },
  timeline: [
    { start: "0.0", end: "3.0", dimension: "hook", availability: "observed" },
    { start: "3.0", end: "8.5", dimension: "proof_demo", availability: "observed" },
    { start: "8.5", end: "12.0", dimension: "audio_cadence", availability: "unknown" },
    { start: "12.0", end: "15.0", dimension: "cta", availability: "observed" }
  ],
  pattern: {
    "zh-CN": {
      keep: ["开场 3 秒内切入核心场景", "对比式演示先结果后细节", "结尾明确行动号召节奏"],
      replace: ["商品画面与使用环境", "已确认的卖点表达", "字幕排版与配色风格"],
      prohibit: ["原视频画面与镜头切片", "原音频、配乐与人声", "原视频口播文案与品牌标识"]
    },
    "en-US": {
      keep: ["Open with the key scene within 3 seconds", "Show outcome before detail", "Clear closing call to action pacing"],
      replace: ["Product visuals and setting", "Confirmed product selling points", "Caption layout and pacing"],
      prohibit: ["Original video frames and clips", "Original audio, music, and voice", "Original copy and brand marks"]
    }
  },
  unsupportedClaims: {
    "zh-CN": ["宣称 7 天明显改善肤质（缺少商品页已确认事实支撑）", "全网销量第一（无已确认来源依据）"],
    "en-US": ["Visible skin improvement in 7 days (no confirmed fact)", "Top seller nationwide (unverified source)"]
  },
  variants: [
    { label: "开头A · 卖点1", status: "completed", ratio: "9:16", settled: 420, reserved: 0, ready: true },
    { label: "开头A · 卖点2", status: "running", ratio: "9:16", settled: 0, reserved: 420, ready: false },
    { label: "开头B · 卖点1", status: "failed", ratio: "16:9", settled: 0, reserved: 0, ready: false },
    { label: "开头B · 卖点2", status: "draft", ratio: "1:1", settled: 0, reserved: 0, ready: false },
    { label: "开头C · 组合", status: "cancelled", ratio: "9:16", settled: 0, reserved: 0, ready: false },
    { label: "开头C · 对比", status: "completed", ratio: "1:1", settled: 400, reserved: 0, ready: true }
  ],
  quotas: {
    timezone: "Asia/Shanghai",
    dailyUsed: 3200,
    dailyLimit: 5000,
    monthlyUsed: 48500,
    monthlyLimit: 50000,
    singleRunLimit: 2000,
    batchCreditLimit: 3000,
    maxVariants: 10,
    activeProjects: 2,
    maxProjects: 3,
    activeShots: 4,
    maxShots: 4
  },
  quotaErrorCodes: [
    {
      code: "QUOTA_DAILY_CREDITS_EXCEEDED",
      http: 429,
      zh: {
        limit: "今日点数上限",
        reset: "次日 00:00（Asia/Shanghai）恢复",
        action: "请明日再试、调低规格或联系管理员调整日配额"
      },
      en: {
        limit: "Daily credit limit",
        reset: "Resets tomorrow at 00:00 (Asia/Shanghai)",
        action: "Try again tomorrow, reduce scope, or contact your admin"
      }
    },
    {
      code: "QUOTA_MONTHLY_CREDITS_EXCEEDED",
      http: 429,
      zh: {
        limit: "本月点数上限",
        reset: "下月 1 日 00:00（Asia/Shanghai）恢复",
        action: "请下月再试或联系管理员调整月度配额"
      },
      en: {
        limit: "Monthly credit limit",
        reset: "Resets on the 1st of next month at 00:00 (Asia/Shanghai)",
        action: "Try again next month or ask your admin to raise the limit"
      }
    },
    {
      code: "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED",
      http: 429,
      zh: {
        limit: "单次运行点数上限",
        reset: "调整规格或提高上限后立即恢复",
        action: "请缩短时长或减少镜头数后重试"
      },
      en: {
        limit: "Single-run credit limit",
        reset: "Available once scope is reduced or limit is raised",
        action: "Shorten duration or reduce shot count and retry"
      }
    },
    {
      code: "QUOTA_BATCH_CREDITS_EXCEEDED",
      http: 429,
      zh: {
        limit: "单批次点数上限",
        reset: "减少变体或拆批后立即恢复",
        action: "请减少变体数量或拆分为多个批次提交"
      },
      en: {
        limit: "Batch credit limit",
        reset: "Available once batch size is reduced",
        action: "Remove variants or split into smaller batches"
      }
    },
    {
      code: "QUOTA_BATCH_VARIANTS_EXCEEDED",
      http: 422,
      zh: {
        limit: "单批次最大变体数",
        reset: "减少变体数后立即恢复",
        action: "请调整维度组合或拆分为多个批次"
      },
      en: {
        limit: "Max variants per batch",
        reset: "Available once variant count is reduced",
        action: "Reduce dimension combinations or split into multiple batches"
      }
    },
    {
      code: "QUOTA_CONCURRENT_SHOTS_EXCEEDED",
      http: 429,
      zh: {
        limit: "并发镜头数上限",
        reset: "部分镜头完成后自动释放（约 5 秒后重试）",
        action: "无需重复提交，系统将在槽位释放后自动续派"
      },
      en: {
        limit: "Concurrent shot limit",
        reset: "Frees automatically when running shots finish (retry about 5s)",
        action: "No need to resubmit; queued shots resume automatically"
      }
    },
    {
      code: "CONCURRENT_PROJECT_LIMIT_REACHED",
      http: 429,
      zh: {
        limit: "并发项目数上限",
        reset: "进行中项目完成后自动释放（约 10 秒后可重试）",
        action: "请等待现有项目完成或取消不需要的项目"
      },
      en: {
        limit: "Concurrent project limit",
        reset: "Frees when an active project completes (retry about 10s)",
        action: "Wait for an active project to finish or cancel unused work"
      }
    },
    {
      code: "TENANT_MONTHLY_CREDIT_QUOTA_EXCEEDED",
      http: 409,
      mapped: "QUOTA_MONTHLY_CREDITS_EXCEEDED",
      zh: {
        limit: "本月点数上限（旧码映射）",
        reset: "下月 1 日 00:00（Asia/Shanghai）恢复",
        action: "请下月再试或联系管理员调整月度预算"
      },
      en: {
        limit: "Monthly credit limit (legacy code)",
        reset: "Resets on the 1st of next month at 00:00 (Asia/Shanghai)",
        action: "Try again next month or ask your admin to raise the budget"
      }
    },
    {
      code: "SINGLE_RUN_CAP_EXCEEDED",
      http: 409,
      mapped: "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED",
      zh: {
        limit: "单次运行点数上限（旧码映射）",
        reset: "调整规格或在网页端发起后立即恢复",
        action: "请缩短时长或联系管理员提高单次上限"
      },
      en: {
        limit: "Single-run credit limit (legacy code)",
        reset: "Available once scope is reduced or limit is raised",
        action: "Adjust scope in Studio or ask your admin to raise the cap"
      }
    }
  ]
};
