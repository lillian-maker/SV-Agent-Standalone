/* SV Studio F4 离线原型交互脚本 — 断网可开、零外部请求、零原生表单控件 */
(function () {
  var DATA = window.__F4_DATA__;
  var state = {
    locale: "zh-CN",
    scene: "01-create-reference",
    rightsChecked: false,
    batchBalanceMode: "sufficient",
    batchStatus: "running",
    aspectMode: "crop_reframe",
    aspectAnchor: "center",
    selectedRatios: { "16:9": true, "1:1": false },
    selectedQuotaCode: DATA.quotaErrorCodes[0].code
  };

  var I18N = {
    "zh-CN": {
      skip: "跳到主要内容",
      navCreate: "创作",
      navProjects: "项目",
      navProducts: "商品",
      navAssets: "资产库",
      navBilling: "用量与点数",
      brandLabel: "商品短视频工作台",
      protoLang: "English",
      scenes: [
        { id: "01-create-reference", label: "参考视频创建" },
        { id: "02-replication-detail", label: "复刻拆解详情" },
        { id: "03-replication-purged", label: "参考已清除" },
        { id: "04-create-batch", label: "批量配置预估" },
        { id: "05-batch-detail-running", label: "批量进度与对比" },
        { id: "06-batch-detail-paused", label: "批量暂停与部分失败" },
        { id: "07-multi-aspect-drawer", label: "多尺寸抽屉" },
        { id: "08-billing-quotas", label: "配额卡片与超限" }
      ]
    },
    "en-US": {
      skip: "Skip to main content",
      navCreate: "Create",
      navProjects: "Projects",
      navProducts: "Products",
      navAssets: "Assets",
      navBilling: "Credits",
      brandLabel: "Product Video Studio",
      protoLang: "中文",
      scenes: [
        { id: "01-create-reference", label: "Ref upload" },
        { id: "02-replication-detail", label: "Remake detail" },
        { id: "03-replication-purged", label: "Ref purged" },
        { id: "04-create-batch", label: "Batch setup" },
        { id: "05-batch-detail-running", label: "Batch progress" },
        { id: "06-batch-detail-paused", label: "Batch paused" },
        { id: "07-multi-aspect-drawer", label: "Aspect drawer" },
        { id: "08-billing-quotas", label: "Quotas" }
      ]
    }
  };

  function esc(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmt(num) {
    return new Intl.NumberFormat(state.locale).format(num);
  }

  function announce(msg) {
    var live = document.getElementById("f4-live");
    if (live) live.textContent = msg;
  }

  function navActiveKey() {
    if (state.scene === "08-billing-quotas") return "billing";
    if (state.scene === "01-create-reference" || state.scene === "04-create-batch") return "create";
    return "projects";
  }

  function renderNav() {
    var t = I18N[state.locale];
    var active = navActiveKey();
    var items = [
      { key: "create", label: t.navCreate, scene: "01-create-reference" },
      { key: "projects", label: t.navProjects, scene: "02-replication-detail" },
      { key: "products", label: t.navProducts, scene: "02-replication-detail" },
      { key: "assets", label: t.navAssets, scene: "07-multi-aspect-drawer" },
      { key: "billing", label: t.navBilling, scene: "08-billing-quotas" }
    ];
    var railBtns = items
      .map(function (it) {
        return (
          '<button type="button" class="rail-btn' +
          (active === it.key ? " is-active" : "") +
          '" data-scene="' +
          it.scene +
          '" aria-current="' +
          (active === it.key ? "page" : "false") +
          '"><span>' +
          esc(it.label) +
          "</span></button>"
        );
      })
      .join("");
    var topBtns = items
      .map(function (it) {
        return (
          '<button type="button" class="topbar-link' +
          (active === it.key ? " is-active" : "") +
          '" data-scene="' +
          it.scene +
          '">' +
          esc(it.label) +
          "</button>"
        );
      })
      .join("");
    return (
      '<aside class="sidebar-rail" aria-label="' +
      esc(t.brandLabel) +
      '">' +
      '<div class="brand-mark" aria-hidden="true">PVW</div>' +
      '<nav class="rail-list" aria-label="Main">' +
      railBtns +
      "</nav></aside>" +
      '<header class="topbar-narrow">' +
      '<div class="brand-mark" aria-hidden="true">PVW</div>' +
      '<nav class="topbar-links" aria-label="Main">' +
      topBtns +
      "</nav></header>"
    );
  }

  function renderProtoBar() {
    var t = I18N[state.locale];
    var chips = t.scenes
      .map(function (s) {
        return (
          '<button type="button" class="proto-chip' +
          (state.scene === s.id ? " is-active" : "") +
          '" data-scene="' +
          s.id +
          '">' +
          esc(s.label) +
          "</button>"
        );
      })
      .join("");
    return (
      '<div class="proto-bar" role="region" aria-label="F4 Prototype Scene Switcher">' +
      '<div class="proto-bar-group">' +
      chips +
      "</div>" +
      '<div class="proto-bar-group">' +
      '<button type="button" class="proto-chip" id="f4-toggle-lang">' +
      esc(t.protoLang) +
      "</button></div></div>"
    );
  }

  function renderCreateReference() {
    var zh = state.locale === "zh-CN";
    return (
      '<div class="page-header">' +
      '<h1 class="page-title">' + (zh ? "开始一条商品短视频" : "Create a product video") + "</h1>" +
      '<span class="badge badge-steel">' + (zh ? "F4 爆款复刻入口" : "F4 Reference Remake") + "</span>" +
      "</div>" +
      '<section class="card">' +
      '<div class="seg-track" role="tablist" aria-label="' + (zh ? "创作输入模式" : "Creation input mode") + '">' +
      '<button type="button" class="seg-btn" role="tab" aria-selected="false">' + (zh ? "商品链接" : "Product link") + "</button>" +
      '<button type="button" class="seg-btn" role="tab" aria-selected="false">' + (zh ? "商品图文" : "Product media") + "</button>" +
      '<button type="button" class="seg-btn" role="tab" aria-selected="false">' + (zh ? "想法描述" : "Idea brief") + "</button>" +
      '<button type="button" class="seg-btn is-active" role="tab" aria-selected="true">' + (zh ? "参考视频" : "Reference video") + "</button>" +
      "</div>" +
      '<div class="dropzone">' +
      '<strong class="section-title">' + (zh ? "拖入参考视频文件或点击选择" : "Drop a reference video file or browse") + "</strong>" +
      '<span class="muted-on-white">' +
      (zh ? "仅支持直传分析结构，参考视频仅保留 7 天，到期自动清除；不提供原视频下载" : "Direct upload for structural analysis only; retained for 7 days then purged; downloads disabled") +
      "</span>" +
      '<span class="badge badge-neutral">MP4 / MOV</span>' +
      "</div>" +
      '<div class="well">' +
      '<div class="row-between">' +
      '<strong class="section-title">' + (zh ? "参考视频权利声明" : "Reference video rights declaration") + "</strong>" +
      "</div>" +
      '<p class="body-sm">' + esc(DATA.rightsText[state.locale]) + "</p>" +
      '<button type="button" class="check-row" id="f4-rights-checkbox" role="checkbox" aria-checked="' +
      (state.rightsChecked ? "true" : "false") +
      '">' +
      '<span class="check-box" aria-hidden="true">' + (state.rightsChecked ? "✓" : "") + "</span>" +
      "<span>" + (zh ? "我已阅读并同意上述参考视频权利声明" : "I have read and agree to the reference video rights declaration above") + "</span>" +
      "</button>" +
      "</div>" +
      '<div class="well">' +
      '<div class="row-between">' +
      '<div class="row-wrap">' +
      '<span class="body-sm">' + (zh ? "拆解预估 " + fmt(60) + " 点 · 套用预估 " + fmt(120) + " 点" : "Analyze " + fmt(60) + " credits · Adapt " + fmt(120) + " credits") + "</span>" +
      '<span class="badge badge-steel">' + (zh ? "暂定" : "Provisional") + "</span>" +
      "</div>" +
      '<div class="col-gap" style="align-items:flex-end">' +
      '<button type="button" class="btn-primary" id="f4-vr-submit"' +
      (state.rightsChecked ? "" : ' disabled aria-describedby="f4-rights-reason"') +
      ">" + (zh ? "开始结构拆解" : "Analyze structure") + "</button>" +
      (state.rightsChecked
        ? ""
        : '<span id="f4-rights-reason" class="muted-on-white">' + (zh ? "请先勾选权利声明后提交" : "Confirm the rights declaration to continue") + "</span>") +
      "</div></div></div></section>"
    );
  }

  function renderReplicationDetail(purged) {
    var zh = state.locale === "zh-CN";
    var pat = DATA.pattern[state.locale];
    var claims = DATA.unsupportedClaims[state.locale];
    var timelineRows = DATA.timeline
      .map(function (seg) {
        var isUnknown = seg.availability !== "observed";
        return (
          "<tr>" +
          "<td>" + seg.start + "s - " + seg.end + "s</td>" +
          "<td>" + esc(seg.dimension) + "</td>" +
          "<td>" +
          (isUnknown
            ? '<span class="badge badge-neutral">' + (zh ? "未知" : "Unknown") + "</span>"
            : '<span class="badge badge-steel">' + (zh ? "已观测" : "Observed") + "</span>") +
          "</td></tr>"
        );
      })
      .join("");
    return (
      '<div class="page-header">' +
      '<div class="row-wrap">' +
      '<h1 class="page-title">' + (zh ? "爆款复刻详情" : "Reference remake detail") + "</h1>" +
      '<span class="badge ' + (purged ? "badge-risk" : "badge-steel") + '">' +
      (purged ? (zh ? "参考视频已清除" : "Reference purged") : (zh ? "已拆解" : "Analyzed")) +
      "</span></div>" +
      '<div class="row-wrap">' +
      '<button type="button" class="btn-secondary" data-scene="02-replication-detail"' + (purged ? " disabled" : "") + ">" +
      (zh ? "冻结合同" : "Lock contract") + "</button>" +
      '<button type="button" class="btn-primary"' + (purged ? " disabled" : "") + ">" +
      (zh ? "套用到我的商品" : "Adapt to my product") + "</button>" +
      "</div></div>" +
      (purged
        ? '<div class="alert-risk" role="alert"><strong>' +
          (zh ? "参考视频已按保留期清除" : "Reference video purged per retention policy") +
          "</strong><span>" +
          (zh ? "原视频超过 7 天保留期已自动删除，预览与重新拆解已禁用，历史结构分析仍可只读查看" : "The source video passed the 7-day retention window and was removed; preview and re-analysis are disabled while historical structure stays read-only") +
          "</span></div>"
        : '<div class="alert-steel" role="status"><strong>' +
          (zh ? "当前环境不支持预览或下载参考视频" : "Reference video preview and download unavailable") +
          "</strong><span>" +
          (zh ? "出于版权最小化保护，不提供原视频下载；以下仅展示结构与节奏分析结果" : "Downloads are disabled to minimize copyright retention; structural findings remain visible below") +
          "</span></div>") +
      '<section class="card">' +
      '<div class="row-between">' +
      '<h2 class="card-title">' + (zh ? "时间轴结构要素" : "Structural timeline") + "</h2>" +
      '<span class="badge badge-neutral">' + (zh ? "口播转写：未知" : "Transcript: Unknown") + "</span>" +
      "</div>" +
      '<table class="data-table">' +
      "<thead><tr>" +
      '<th scope="col">' + (zh ? "时间段" : "Time range") + "</th>" +
      '<th scope="col">' + (zh ? "结构维度" : "Dimension") + "</th>" +
      '<th scope="col">' + (zh ? "可用性" : "Availability") + "</th>" +
      "</tr></thead><tbody>" +
      timelineRows +
      "</tbody></table></section>" +
      '<section class="card">' +
      '<h2 class="card-title">' + (zh ? "学什么 / 可替换 / 不学什么" : "Keep / Replace / Do not copy") + "</h2>" +
      '<div class="grid-3">' +
      '<div class="pattern-col"><strong class="section-title">' + (zh ? "学什么" : "Keep") + '</strong><ul class="pattern-list">' +
      pat.keep.map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("") +
      "</ul></div>" +
      '<div class="pattern-col"><strong class="section-title">' + (zh ? "可替换" : "Replace") + '</strong><ul class="pattern-list">' +
      pat.replace.map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("") +
      "</ul></div>" +
      '<div class="pattern-col is-risk"><strong class="section-title">' + (zh ? "不学什么" : "Do not copy") + '</strong><ul class="pattern-list">' +
      pat.prohibit.map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("") +
      "</ul></div></div></section>" +
      '<section class="card">' +
      '<div class="row-between">' +
      '<h2 class="card-title">' + (zh ? "卖点映射与无法支持的宣称" : "Fact mapping & unsupported claims") + "</h2>" +
      '<a href="#products">' + (zh ? "去补充和确认卖点" : "Add or confirm selling points") + "</a>" +
      "</div>" +
      '<div class="alert-risk" role="alert">' +
      claims
        .map(function (c) {
          return "<div><strong>" + (zh ? "无法支持，不会出现在成片里：" : "Unsupported, will not appear in final video: ") + "</strong>" + esc(c) + "</div>";
        })
        .join("") +
      "</div></section>"
    );
  }

  function renderCreateBatch() {
    var zh = state.locale === "zh-CN";
    var balMsg =
      state.batchBalanceMode === "insufficient"
        ? '<div class="alert-risk" role="alert">' + (zh ? "余额不够跑完整批，请先充值或减少变体数量" : "Insufficient balance to run the entire batch; top up or reduce variants") + "</div>"
        : state.batchBalanceMode === "unknown"
          ? '<div class="alert-steel" role="status">' + (zh ? "暂时无法获取余额，已按服务端预估展示总点数" : "Unable to load balance right now; showing estimated credits") + "</div>"
          : "";
    return (
      '<div class="page-header">' +
      '<h1 class="page-title">' + (zh ? "批量生成多版本" : "Generate batch variants") + "</h1>" +
      '<div class="seg-track" role="tablist" aria-label="' + (zh ? "余额状态预览" : "Balance preview state") + '">' +
      '<button type="button" role="tab" aria-selected="' + (state.batchBalanceMode === "sufficient" ? "true" : "false") + '" class="seg-btn' + (state.batchBalanceMode === "sufficient" ? " is-active" : "") + '" data-bal="sufficient">' + (zh ? "余额充足" : "Sufficient") + "</button>" +
      '<button type="button" role="tab" aria-selected="' + (state.batchBalanceMode === "insufficient" ? "true" : "false") + '" class="seg-btn' + (state.batchBalanceMode === "insufficient" ? " is-active" : "") + '" data-bal="insufficient">' + (zh ? "余额不足" : "Insufficient") + "</button>" +
      '<button type="button" role="tab" aria-selected="' + (state.batchBalanceMode === "unknown" ? "true" : "false") + '" class="seg-btn' + (state.batchBalanceMode === "unknown" ? " is-active" : "") + '" data-bal="unknown">' + (zh ? "余额未知" : "Unavailable") + "</button>" +
      "</div></div>" +
      '<section class="card">' +
      '<div class="grid-2">' +
      '<div class="col-gap"><strong class="section-title">' + (zh ? "开头文案（Hooks）" : "Opening hooks") + '</strong><div class="tag-list">' +
      '<span class="tag-pill is-selected">' + (zh ? "痛点直击" : "Pain hook") + '</span>' +
      '<span class="tag-pill is-selected">' + (zh ? "结果前置" : "Result first") + "</span></div></div>" +
      '<div class="col-gap"><strong class="section-title">' + (zh ? "卖点组合（已确认）" : "Confirmed fact sets") + '</strong><div class="tag-list">' +
      '<span class="tag-pill is-selected">' + (zh ? "核心卖点组 A" : "Core set A") + '</span>' +
      '<span class="tag-pill is-selected">' + (zh ? "对比卖点组 B" : "Proof set B") + "</span></div></div>" +
      '<div class="col-gap"><strong class="section-title">' + (zh ? "风格（Styles）" : "Styles") + '</strong><div class="tag-list">' +
      '<span class="tag-pill is-selected">' + (zh ? "真实口播" : "Direct presenter") + "</span></div></div>" +
      '<div class="col-gap"><strong class="section-title">' + (zh ? "画面尺寸（Aspect ratios）" : "Aspect ratios") + '</strong><div class="tag-list">' +
      '<span class="tag-pill is-selected">9:16</span><span class="tag-pill is-selected">1:1</span></div></div>' +
      "</div>" +
      balMsg +
      '<div class="well">' +
      '<div class="row-between">' +
      '<div class="row-wrap">' +
      '<span class="body-sm">' + (zh ? "预计总点数 " : "Estimated total ") + "<strong>" + fmt(2100) + "</strong></span>" +
      '<span class="body-sm">' + (zh ? "每变体均摊 " : "Avg per variant ") + "<strong>" + fmt(420) + "</strong></span>" +
      '<span class="body-sm">' + (zh ? "共享节省 " : "Shared savings ") + "<strong>" + fmt(500) + "</strong></span>" +
      '<span class="badge badge-steel">' + (zh ? "暂定" : "Provisional") + "</span>" +
      "</div>" +
      '<button type="button" class="btn-primary">' + (zh ? "提交批量任务" : "Start batch") + "</button>" +
      "</div></div></section>"
    );
  }

  function renderBatchDetail(isPaused) {
    var zh = state.locale === "zh-CN";
    var cards = DATA.variants
      .map(function (v) {
        var badgeCls =
          v.status === "completed"
            ? "badge-steel"
            : v.status === "failed"
              ? "badge-risk"
              : "badge-neutral";
        var statusTxt =
          v.status === "completed"
            ? zh ? "已完成" : "Completed"
            : v.status === "running"
              ? zh ? "生成中" : "Running"
              : v.status === "failed"
                ? zh ? "失败" : "Failed"
                : v.status === "cancelled"
                  ? zh ? "已取消" : "Cancelled"
                  : zh ? "排队中" : "Queued";
        return (
          '<article class="variant-card">' +
          '<div class="row-between">' +
          "<strong>" + esc(v.label) + "</strong>" +
          '<span class="badge ' + badgeCls + '">' + esc(statusTxt) + "</span>" +
          "</div>" +
          '<div class="row-between muted-on-white"><span>' + esc(v.ratio) + "</span><span>" + fmt(v.settled || v.reserved) + (zh ? " 点" : " credits") + "</span></div>" +
          '<div class="progress-track" role="progressbar" aria-label="' + esc(v.label) + '" aria-valuenow="' + (v.status === "completed" ? "100" : v.status === "running" ? "55" : "0") + '" aria-valuemin="0" aria-valuemax="100">' +
          '<div class="progress-fill' + (v.status === "failed" ? " is-risk" : "") + '" style="width:' + (v.status === "completed" ? "100" : v.status === "running" ? "55" : v.status === "failed" ? "100" : "0") + '%"></div>' +
          "</div>" +
          "</article>"
        );
      })
      .join("");
    return (
      '<div class="page-header">' +
      '<div class="row-wrap">' +
      '<h1 class="page-title">' + (zh ? "批量任务详情" : "Batch run detail") + "</h1>" +
      '<span class="badge ' + (isPaused ? "badge-risk" : "badge-steel") + '">' +
      (isPaused ? (zh ? "余额不足已暂停" : "Paused (insufficient credits)") : (zh ? "生成中" : "Running")) +
      "</span>" +
      '<span class="badge badge-neutral">' + (zh ? "实时进度（单连接）" : "Live updates (single stream)") + "</span>" +
      "</div>" +
      '<div class="row-wrap">' +
      (isPaused
        ? '<button type="button" class="btn-primary">' + (zh ? "继续生成" : "Resume batch") + "</button>"
        : '<button type="button" class="btn-secondary btn-risk-outline">' + (zh ? "取消整批" : "Cancel batch") + "</button>") +
      '<button type="button" class="btn-secondary">' + (zh ? "对比已选" : "Compare selected") + "</button>" +
      "</div></div>" +
      (isPaused
        ? '<div class="alert-risk" role="alert"><strong>' +
          (zh ? "余额不足，批次已暂停" : "Insufficient credits; batch paused") +
          "</strong><span>" +
          (zh ? "已完成变体已保留，充值后可点击继续生成从断点恢复；失败变体可单独排查" : "Completed variants are preserved. Top up and resume from where the batch paused.") +
          "</span></div>"
        : "") +
      '<section class="card">' +
      '<div class="row-between">' +
      '<h2 class="card-title">' + (zh ? "变体进度（6 个示例，支持 100 变体窗口化滚动）" : "Variant progress (6 shown, windowed for up to 100)") + "</h2>" +
      '<span class="muted-on-white">' + (zh ? "已结算 " + fmt(820) + " / 预估 " + fmt(2100) + " 点" : "Settled " + fmt(820) + " / Estimated " + fmt(2100) + " credits") + "</span>" +
      "</div>" +
      '<div class="variant-grid">' + cards + "</div></section>"
    );
  }

  function renderMultiAspectDrawer() {
    var zh = state.locale === "zh-CN";
    return (
      '<div class="page-header">' +
      '<h1 class="page-title">' + (zh ? "项目工作区 · 成片交付区" : "Project workspace · Final delivery") + "</h1>" +
      '<button type="button" class="btn-secondary">' + (zh ? "生成多尺寸" : "Generate aspect ratios") + "</button>" +
      "</div>" +
      '<div class="workspace-split">' +
      '<section class="card">' +
      '<div class="row-between">' +
      '<h2 class="card-title">' + (zh ? "当前成片（9:16）" : "Source final video (9:16)") + "</h2>" +
      '<span class="badge badge-steel">' + (zh ? "已通过 13/13 检查" : "Passed 13/13 checks") + "</span>" +
      "</div>" +
      '<div class="well">' +
      '<span class="body-sm">' + (zh ? "成片区仅新增一个「生成多尺寸」入口按钮，不修改镜头卡片与状态映射" : "Minimal entry button added to FinalDeliverySection without altering shot cards") + "</span>" +
      "</div></section>" +
      '<aside class="drawer-panel" role="dialog" aria-labelledby="f4-aspect-title">' +
      '<div class="row-between">' +
      '<h2 id="f4-aspect-title" class="card-title">' + (zh ? "生成多尺寸版本" : "Derive aspect ratios") + "</h2>" +
      '<span class="badge badge-neutral">ESC</span>' +
      "</div>" +
      '<div class="col-gap"><strong class="section-title">' + (zh ? "选择 1 到 2 个目标尺寸" : "Select 1 to 2 target ratios") + "</strong>" +
      '<button type="button" class="check-row" data-ratio="16:9" role="checkbox" aria-checked="' + (state.selectedRatios["16:9"] ? "true" : "false") + '">' +
      '<span class="check-box" aria-hidden="true">' + (state.selectedRatios["16:9"] ? "✓" : "") + "</span><span>16:9</span></button>" +
      '<button type="button" class="check-row" data-ratio="1:1" role="checkbox" aria-checked="' + (state.selectedRatios["1:1"] ? "true" : "false") + '">' +
      '<span class="check-box" aria-hidden="true">' + (state.selectedRatios["1:1"] ? "✓" : "") + "</span><span>1:1</span></button>" +
      "</div>" +
      '<div class="col-gap"><strong class="section-title">' + (zh ? "派生模式" : "Derivation mode") + "</strong>" +
      '<div class="seg-track" role="tablist" aria-label="' + (zh ? "派生模式" : "Derivation mode") + '">' +
      '<button type="button" role="tab" aria-selected="' + (state.aspectMode === "crop_reframe" ? "true" : "false") + '" class="seg-btn' + (state.aspectMode === "crop_reframe" ? " is-active" : "") + '" data-aspect-mode="crop_reframe">' + (zh ? "智能裁切" : "Smart reframe") + "</button>" +
      '<button type="button" role="tab" aria-selected="' + (state.aspectMode === "regenerate" ? "true" : "false") + '" class="seg-btn' + (state.aspectMode === "regenerate" ? " is-active" : "") + '" data-aspect-mode="regenerate">' + (zh ? "重生成" : "Regenerate") + "</button>" +
      "</div></div>" +
      (state.aspectMode === "crop_reframe"
        ? '<div class="col-gap"><strong class="section-title">' + (zh ? "裁切锚点" : "Crop anchor") + "</strong>" +
          '<div class="seg-track" role="tablist" aria-label="' + (zh ? "裁切锚点" : "Crop anchor") + '">' +
          '<button type="button" role="tab" aria-selected="' + (state.aspectAnchor === "center" ? "true" : "false") + '" class="seg-btn' + (state.aspectAnchor === "center" ? " is-active" : "") + '" data-anchor="center">' + (zh ? "居中" : "Center") + "</button>" +
          '<button type="button" role="tab" aria-selected="' + (state.aspectAnchor === "top" ? "true" : "false") + '" class="seg-btn' + (state.aspectAnchor === "top" ? " is-active" : "") + '" data-anchor="top">' + (zh ? "靠上" : "Top") + "</button>" +
          '<button type="button" role="tab" aria-selected="' + (state.aspectAnchor === "bottom" ? "true" : "false") + '" class="seg-btn' + (state.aspectAnchor === "bottom" ? " is-active" : "") + '" data-anchor="bottom">' + (zh ? "靠下" : "Bottom") + "</button>" +
          "</div></div>"
        : "") +
      '<div class="well"><span class="body-sm">' +
      (zh ? "当前模式按服务端暂定价计费，提交后显示精确预估；当前可用 " + fmt(5000) + " 点" : "Charged at server provisional rate; exact estimate shown after submit. Available " + fmt(5000) + " credits") +
      "</span></div>" +
      '<button type="button" class="btn-primary">' + (zh ? "开始派生" : "Start derivation") + "</button>" +
      '<div class="well"><strong class="section-title">' + (zh ? "已派生子项目" : "Derived child projects") + "</strong>" +
      '<div class="row-between"><span class="body-sm">16:9</span><span class="badge badge-steel">' + (zh ? "已完成 · 可下载" : "Completed · Download") + "</span></div>" +
      "</div></aside></div>"
    );
  }

  function renderBillingQuotas() {
    var zh = state.locale === "zh-CN";
    var q = DATA.quotas;
    var activeErr = DATA.quotaErrorCodes.find(function (e) {
      return e.code === state.selectedQuotaCode;
    }) || DATA.quotaErrorCodes[0];
    var errInfo = zh ? activeErr.zh : activeErr.en;
    var errChips = DATA.quotaErrorCodes
      .map(function (e) {
        return (
          '<button type="button" class="proto-chip' +
          (state.selectedQuotaCode === e.code ? " is-active" : "") +
          '" data-qcode="' + e.code + '">' +
          esc(e.code.replace("QUOTA_", "").replace("_EXCEEDED", "")) +
          "</button>"
        );
      })
      .join("");
    return (
      '<div class="page-header">' +
      '<h1 class="page-title">' + (zh ? "用量与点数 · 并发与额度上限" : "Credits & Usage · Quota Limits") + "</h1>" +
      '<span class="badge badge-neutral">' + (zh ? "默认配额" : "Default policy") + " · " + esc(q.timezone) + "</span>" +
      "</div>" +
      '<section class="card">' +
      '<div class="row-between">' +
      '<h2 class="card-title">' + (zh ? "并发与额度上限" : "Concurrency & Quota Limits") + "</h2>" +
      '<span class="muted-on-white">' + (zh ? "按 " + q.timezone + " 计算重置窗口" : "Reset window timezone: " + q.timezone) + "</span>" +
      "</div>" +
      '<div class="grid-2">' +
      '<div class="well"><div class="row-between"><strong>' + (zh ? "今日点数" : "Daily credits") + "</strong><span>" + fmt(q.dailyUsed) + " / " + fmt(q.dailyLimit) + "</span></div>" +
      '<div class="progress-track" role="progressbar" aria-label="Daily credits" aria-valuenow="64" aria-valuemin="0" aria-valuemax="100"><div class="progress-fill" style="width:64%"></div></div>' +
      '<span class="body-sm">' + (zh ? "次日 00:00 重置" : "Resets tomorrow at 00:00") + "</span></div>" +
      '<div class="well"><div class="row-between"><strong>' + (zh ? "本月点数" : "Monthly credits") + "</strong><span>" + fmt(q.monthlyUsed) + " / " + fmt(q.monthlyLimit) + "</span></div>" +
      '<div class="progress-track" role="progressbar" aria-label="Monthly credits" aria-valuenow="97" aria-valuemin="0" aria-valuemax="100"><div class="progress-fill" style="width:97%"></div></div>' +
      '<span class="body-sm">' + (zh ? "下月 1 日 00:00 重置" : "Resets on the 1st of next month at 00:00") + "</span></div>" +
      '<div class="well"><div class="row-between"><strong>' + (zh ? "并发项目" : "Concurrent projects") + "</strong><span>" + fmt(q.activeProjects) + " / " + fmt(q.maxProjects) + "</span></div>" +
      '<div class="progress-track" role="progressbar" aria-label="Concurrent projects" aria-valuenow="67" aria-valuemin="0" aria-valuemax="100"><div class="progress-fill" style="width:67%"></div></div></div>' +
      '<div class="well"><div class="row-between"><strong>' + (zh ? "并发镜头" : "Concurrent shots") + '</strong><span class="badge badge-risk">' + fmt(q.activeShots) + " / " + fmt(q.maxShots) + " · " + (zh ? "已达上限" : "Limit reached") + "</span></div>" +
      '<div class="progress-track" role="progressbar" aria-label="Concurrent shots" aria-valuenow="100" aria-valuemin="0" aria-valuemax="100"><div class="progress-fill is-risk" style="width:100%"></div></div></div>' +
      "</div>" +
      '<div class="grid-3">' +
      '<div class="well"><span class="body-sm">' + (zh ? "单次上限" : "Single-run limit") + '</span><span class="kpi-md">' + fmt(q.singleRunLimit) + "</span></div>" +
      '<div class="well"><span class="body-sm">' + (zh ? "单批次上限" : "Batch credit limit") + '</span><span class="kpi-md">' + fmt(q.batchCreditLimit) + "</span></div>" +
      '<div class="well"><span class="body-sm">' + (zh ? "单批最大变体" : "Max batch variants") + '</span><span class="kpi-md">' + fmt(q.maxVariants) + "</span></div>" +
      "</div></section>" +
      '<section class="card">' +
      '<h2 class="card-title">' + (zh ? "全局配额超限提示预览（9 个错误码）" : "Global quota exceeded guidance (9 codes)") + "</h2>" +
      '<div class="proto-bar-group">' + errChips + "</div>" +
      '<div class="alert-risk" role="alert">' +
      "<strong>" + (zh ? "已达到" : "Reached ") + esc(errInfo.limit) + "（HTTP " + activeErr.http + "）</strong>" +
      "<span>" + (zh ? "恢复时间：" : "Recovery: ") + esc(errInfo.reset) + "</span>" +
      "<span>" + (zh ? "您可以：" : "What to do: ") + esc(errInfo.action) + "</span>" +
      "</div></section>"
    );
  }

  function renderMain() {
    switch (state.scene) {
      case "02-replication-detail":
        return renderReplicationDetail(false);
      case "03-replication-purged":
        return renderReplicationDetail(true);
      case "04-create-batch":
        return renderCreateBatch();
      case "05-batch-detail-running":
        return renderBatchDetail(false);
      case "06-batch-detail-paused":
        return renderBatchDetail(true);
      case "07-multi-aspect-drawer":
        return renderMultiAspectDrawer();
      case "08-billing-quotas":
        return renderBillingQuotas();
      default:
        return renderCreateReference();
    }
  }

  function render() {
    var root = document.getElementById("f4-app");
    var t = I18N[state.locale];
    var skip = document.getElementById("f4-skip-link");
    if (skip) skip.textContent = t.skip;
    document.documentElement.lang = state.locale;
    root.innerHTML =
      renderNav() +
      '<div class="main-column">' +
      renderProtoBar() +
      '<main id="main-content" class="main-content">' +
      renderMain() +
      "</main></div>";
    bindEvents();
  }

  function bindEvents() {
    document.querySelectorAll("[data-scene]").forEach(function (el) {
      el.addEventListener("click", function () {
        state.scene = el.getAttribute("data-scene");
        render();
      });
    });
    var langBtn = document.getElementById("f4-toggle-lang");
    if (langBtn) {
      langBtn.addEventListener("click", function () {
        state.locale = state.locale === "zh-CN" ? "en-US" : "zh-CN";
        render();
      });
    }
    var rightsBtn = document.getElementById("f4-rights-checkbox");
    if (rightsBtn) {
      rightsBtn.addEventListener("click", function () {
        state.rightsChecked = !state.rightsChecked;
        announce(state.rightsChecked ? "Rights confirmed" : "Rights unchecked");
        render();
      });
    }
    document.querySelectorAll("[data-bal]").forEach(function (el) {
      el.addEventListener("click", function () {
        state.batchBalanceMode = el.getAttribute("data-bal");
        render();
      });
    });
    document.querySelectorAll("[data-aspect-mode]").forEach(function (el) {
      el.addEventListener("click", function () {
        state.aspectMode = el.getAttribute("data-aspect-mode");
        render();
      });
    });
    document.querySelectorAll("[data-anchor]").forEach(function (el) {
      el.addEventListener("click", function () {
        state.aspectAnchor = el.getAttribute("data-anchor");
        render();
      });
    });
    document.querySelectorAll("[data-ratio]").forEach(function (el) {
      el.addEventListener("click", function () {
        var r = el.getAttribute("data-ratio");
        state.selectedRatios[r] = !state.selectedRatios[r];
        render();
      });
    });
    document.querySelectorAll("[data-qcode]").forEach(function (el) {
      el.addEventListener("click", function () {
        state.selectedQuotaCode = el.getAttribute("data-qcode");
        render();
      });
    });
  }

  window.__F4_PROTO__ = { state: state, render: render };
  render();
})();
