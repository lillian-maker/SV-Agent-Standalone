/* Synthetic mock data sourced from docs/product/studio/mocks/ (W0-2) */
window.STUDIO_MOCK = {
  identity: {
    shortMark: "PVW",
    nameZh: "商品短视频工作台",
    nameEn: "Product Video Workbench"
  },
  session: {
    displayName: "林晓",
    initials: "林",
    emailMasked: "l***@example.com",
    expiresDate: "2026-12-28",
    activeTenantId: "tenant-org",
    tenants: [
      { id: "tenant-org", name: "Northwind Home", kind: "organization", role: "owner" },
      { id: "tenant-personal", name: "个人工作区", kind: "personal", role: "owner" }
    ]
  },
  metadata: {
    durations: [15, 30],
    aspectRatios: [
      { value: "9:16", labelZh: "9:16 竖版", labelEn: "9:16 Vertical" },
      { value: "16:9", labelZh: "16:9 横版", labelEn: "16:9 Landscape" },
      { value: "1:1", labelZh: "1:1 方版", labelEn: "1:1 Square" }
    ],
    transitions: [
      { value: "none", labelZh: "无转场", labelEn: "None" },
      { value: "fade", labelZh: "淡入淡出", labelEn: "Fade" },
      { value: "dissolve", labelZh: "柔和叠化", labelEn: "Dissolve" },
      { value: "wipe_left", labelZh: "向左擦除", labelEn: "Wipe left" },
      { value: "slide_left", labelZh: "向左滑动", labelEn: "Slide left" }
    ],
    voices: [
      { value: "voice-warm-zh-1", labelZh: "温暖女声", labelEn: "Warm Female" },
      { value: "voice-clear-en-1", labelZh: "Clear Studio Voice", labelEn: "Clear Studio Voice" }
    ],
    imageMaxMb: 20
  },
  products: [
    {
      id: "demo-mug",
      title: "Northwind 便携恒温随行杯（SKU-DEMO-MUG-01）",
      description: "380ml 不锈钢双层真空随行杯，适合通勤与户外。",
      updatedAt: "2026-12-27",
      facts: [
        {
          id: "fact-1",
          claimType: "feature",
          claim: "双层真空内胆设计，实测 6 小时保持温热",
          evidenceKind: "source_field",
          evidenceExcerpt: "页面结构化参数说明：双层真空保温结构，6 小时温热",
          status: "proposed",
          referencedProjectCount: 1
        },
        {
          id: "fact-2",
          claimType: "material",
          claim: "食品级 304 不锈钢内胆",
          evidenceKind: "user_assertion",
          evidenceExcerpt: "商家提交的产品包装铭牌描述",
          status: "proposed",
          referencedProjectCount: 1
        },
        {
          id: "fact-3",
          claimType: "feature",
          claim: "380ml 随身容量，放进通勤包不占地",
          evidenceKind: "source_field",
          evidenceExcerpt: "页面规格表：容量 380ml",
          status: "confirmed",
          referencedProjectCount: 1
        },
        {
          id: "fact-4",
          claimType: "feature",
          claim: "全天候 24 小时沸水不凉",
          evidenceKind: "user_assertion",
          evidenceExcerpt: "无检测报告支撑的夸大表述",
          status: "rejected",
          referencedProjectCount: 0
        }
      ]
    }
  ],
  initialShots: [
    {
      id: "shot-1",
      position: 1,
      visualPrompt: "清晨办公桌上放置白色便携随行杯，自然光柔和",
      voiceoverText: "早起通勤，一杯热咖啡能撑多久？",
      captionText: "早起通勤，热咖啡能撑多久",
      durationSeconds: 3,
      transitionType: "dissolve",
      boundFactIds: ["fact-1"],
      status: "pending",
      currentVersion: 1,
      creditsUsed: 0,
      invalidatedDownstream: false,
      errorMessage: null,
      versions: []
    },
    {
      id: "shot-2",
      position: 2,
      visualPrompt: "双层真空内胆结构切面特写，呈现干净质感",
      voiceoverText: "双层真空结构，实测 6 小时保持温热。",
      captionText: "双层真空，6 小时保温",
      durationSeconds: 3,
      transitionType: "dissolve",
      boundFactIds: ["fact-1"],
      status: "pending",
      currentVersion: 1,
      creditsUsed: 0,
      invalidatedDownstream: false,
      errorMessage: null,
      versions: []
    },
    {
      id: "shot-3",
      position: 3,
      visualPrompt: "手握随行杯倒入热茶，光线通透温暖",
      voiceoverText: "380ml 随身容量刚好够用。",
      captionText: "380ml 轻便容量",
      durationSeconds: 3,
      transitionType: "dissolve",
      boundFactIds: ["fact-3"],
      status: "pending",
      currentVersion: 1,
      creditsUsed: 0,
      invalidatedDownstream: false,
      errorMessage: null,
      versions: []
    },
    {
      id: "shot-4",
      position: 4,
      visualPrompt: "金属内胆近景展示，干净无异味",
      voiceoverText: "食品级 304 不锈钢内胆，日常更放心。",
      captionText: "食品级 304 不锈钢内胆",
      durationSeconds: 3,
      transitionType: "fade",
      boundFactIds: ["fact-2"],
      status: "pending",
      currentVersion: 1,
      creditsUsed: 0,
      invalidatedDownstream: false,
      errorMessage: null,
      versions: []
    },
    {
      id: "shot-5",
      position: 5,
      visualPrompt: "随行杯轻松装入通勤托特包，收尾品牌定格",
      voiceoverText: "轻便带走，一整天都有温热陪伴。",
      captionText: "轻便通勤，温热随行",
      durationSeconds: 3,
      transitionType: "none",
      boundFactIds: ["fact-3"],
      status: "pending",
      currentVersion: 1,
      creditsUsed: 0,
      invalidatedDownstream: false,
      errorMessage: null,
      versions: []
    }
  ],
  reviewChecks: [
    { key: "duration_tolerance", labelZh: "成片时长达标", labelEn: "Duration matches target", status: "pass", detailZh: "实际时长 15 秒，符合目标规格" },
    { key: "fact_traceability", labelZh: "卖点可追溯", labelEn: "Selling points verified", status: "pass", detailZh: "全部口播与字幕均对应已确认卖点" },
    { key: "audio_track", labelZh: "音轨完整", labelEn: "Audio track present", status: "pass", detailZh: "包含清晰人声与自动压低配乐" },
    { key: "subtitles_sync", labelZh: "字幕同步", labelEn: "Captions synced", status: "pass", detailZh: "字幕时间轴与口播一致" },
    { key: "no_black_frame", labelZh: "无异常黑帧", labelEn: "No black frames", status: "pass", detailZh: "全片画面连续无黑屏" },
    { key: "no_silence_gap", labelZh: "无异常静音", labelEn: "No silence gaps", status: "pass", detailZh: "无超过阈值的空白音段" },
    { key: "resolution_match", labelZh: "尺寸比例正确", labelEn: "Aspect ratio verified", status: "pass", detailZh: "9:16 竖版规格达标" },
    { key: "frame_rate", labelZh: "帧率稳定", labelEn: "Frame rate stable", status: "pass", detailZh: "输出流畅无卡顿" },
    { key: "transition_clean", labelZh: "转场衔接自然", labelEn: "Transitions clean", status: "pass", detailZh: "柔和叠化无撕裂" },
    { key: "volume_loudness", labelZh: "音量响度均衡", labelEn: "Loudness balanced", status: "pass", detailZh: "人声突出不刺耳" },
    { key: "no_prohibited_claim", labelZh: "无违禁表述", labelEn: "No restricted claims", status: "pass", detailZh: "未检测到夸大或违规承诺" },
    { key: "fingerprint_ready", labelZh: "指纹已登记", labelEn: "Content hash recorded", status: "pass", detailZh: "已生成唯一成片校验指纹" },
    { key: "bundle_ready", labelZh: "交付包已就绪", labelEn: "Delivery bundle ready", status: "pass", detailZh: "可随时导出并归入资产库" }
  ],
  deliveryEnvelope: {
    schemaVer: "video-delivery-envelope.v1",
    version: 1,
    contentHashPrefix: "sha256: aaaaaaaa",
    evidenceRefsCount: 2,
    acceptanceStatus: "accepted",
    knownUnknownsZh: [
      "本样例为合成演示数据，未经真实商品拍摄核验",
      "部分卖点来源为商家声明，非第三方检测机构回执"
    ],
    knownUnknownsEn: [
      "Synthetic demo sample without real physical product shoot verification",
      "Some selling points are merchant declared rather than third-party lab receipts"
    ]
  },
  assets: [
    {
      id: "asset-final",
      title: "Northwind 随行杯 15 秒成片",
      assetKind: "final_video",
      sourceProjectId: "demo-mug",
      durationSeconds: 15,
      aspectRatio: "9:16",
      downloadable: true,
      reusable: true,
      tags: ["随行杯", "竖版", "15 秒"],
      createdAt: "2026-12-27",
      knownUnknownsZh: ["合成演示素材，未经过真实拍摄核验"]
    },
    {
      id: "asset-clip-1",
      title: "开场通勤桌面镜头",
      assetKind: "clip",
      sourceProjectId: "demo-mug",
      durationSeconds: 3,
      aspectRatio: "9:16",
      downloadable: true,
      reusable: true,
      tags: ["开场", "随行杯"],
      createdAt: "2026-12-27",
      knownUnknownsZh: ["合成演示素材"]
    },
    {
      id: "asset-img-1",
      title: "Northwind 随行杯主图",
      assetKind: "keyframe_image",
      sourceProjectId: "demo-mug",
      durationSeconds: null,
      aspectRatio: "9:16",
      downloadable: true,
      reusable: true,
      tags: ["主图", "关键帧"],
      createdAt: "2026-12-27",
      knownUnknownsZh: ["合成演示素材"]
    },
    {
      id: "asset-vo-1",
      title: "温暖女声 15 秒配音轨",
      assetKind: "voiceover_audio",
      sourceProjectId: "demo-mug",
      durationSeconds: 15,
      aspectRatio: null,
      downloadable: true,
      reusable: false,
      tags: ["配音", "中文"],
      createdAt: "2026-12-27",
      knownUnknownsZh: ["合成演示音轨"]
    }
  ],
  credits: {
    available: 2480,
    reserved: 100,
    reconciling: 0,
    unitNoteZh: "1 点 = ¥0.1，所有金额按整数点记录；标“暂定”表示正式价格尚未定稿",
    unitNoteEn: "1 credit = ¥0.1, integer credits only. Provisional indicates placeholder pricing",
    projectsUsage: [
      {
        projectId: "demo-mug",
        projectTitle: "Northwind 便携恒温随行杯 15 秒竖版",
        reserved: 0,
        settled: 520,
        released: 100,
        provisional: true,
        lastEntryDate: "2026-12-27"
      }
    ],
    ledger: [
      {
        id: "led-1",
        date: "2026-12-27",
        projectTitle: "Northwind 便携恒温随行杯 15 秒竖版",
        entryType: "settle",
        credits: 20,
        labelZh: "多镜头合成与配音字幕结算",
        labelEn: "Assembly and voiceover settled",
        provisional: true
      },
      {
        id: "led-2",
        date: "2026-12-27",
        projectTitle: "Northwind 便携恒温随行杯 15 秒竖版",
        entryType: "settle",
        credits: 100,
        labelZh: "镜头 3 第 2 版生成完成结算",
        labelEn: "Shot 3 v2 settled",
        provisional: true
      },
      {
        id: "led-3",
        date: "2026-12-27",
        projectTitle: "Northwind 便携恒温随行杯 15 秒竖版",
        entryType: "release",
        credits: 100,
        labelZh: "镜头 3 生成未成功，已退回（未扣点）",
        labelEn: "Shot 3 failed, released (no charge)",
        provisional: true
      },
      {
        id: "led-4",
        date: "2026-12-27",
        projectTitle: "Northwind 便携恒温随行杯 15 秒竖版",
        entryType: "reserve",
        credits: 500,
        labelZh: "5 个镜头生成预扣",
        labelEn: "5 shots generation reserved",
        provisional: true
      }
    ]
  }
};
