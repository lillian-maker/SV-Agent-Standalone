/* SV Studio offline clickable prototype (zero external deps, zero fetch, zero native select/checkbox) */
(function () {
  "use strict";

  var M = window.STUDIO_MOCK;

  var ICONS = {
    create: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14M5 12h14"/></svg>',
    projects: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 4v6"/></svg>',
    products: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M20.59 13.41l-7.17 7.17a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z"/><line x1="7" y1="7" x2="7.01" y2="7"/></svg>',
    assets: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/></svg>',
    billing: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20"/></svg>',
    check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>',
    chevronDown: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>',
    upload: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>',
    play: '<svg viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>',
    pause: '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>',
    refresh: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>',
    alert: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>',
    film: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="M7 4v16M17 4v16M2 12h20"/></svg>',
    audio: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>',
    close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
    download: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>',
    lock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>',
    arrowLeft: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><line x1="19" y1="12" x2="5" y2="12"/><polyline points="12 19 5 12 12 5"/></svg>',
    arrowRight: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><line x1="5" y1="12" x2="19" y2="12"/><polyline points="12 5 19 12 12 19"/></svg>'
  };

  var I18N = {
    "zh-CN": {
      skip: "跳到主要内容",
      navCreate: "创作",
      navProjects: "项目",
      navProducts: "商品",
      navAssets: "资产库",
      navBilling: "点数",
      navBillingFull: "用量与点数",
      navAccount: "账户",
      provisional: "暂定",
      creditsUnit: "点",
      createTitle: "开始一条商品短视频",
      createSub: "贴上商品链接、上传图片或写一句想法，预计消耗与卖点核对都在开工前清晰呈现",
      modeUrl: "商品链接",
      modeMedia: "商品图文",
      modeIdea: "想法描述",
      urlLabel: "公开商品页面链接",
      urlPh: "https://shop.example.com/items/mug-01",
      ideaLabel: "写下想法与希望强调的场景",
      ideaPh: "例如：强调通勤 6 小时保温与 380ml 轻便容量，适合上班族早晨咖啡场景",
      dropHint: "拖入商品图片，或点击选择文件",
      dropLimit: "支持 PNG、JPG、WEBP，单张不超过 20 MB",
      duration: "目标时长",
      aspectRatio: "画面尺寸",
      fastMode: "快速模式（跳过分镜逐项确认）",
      fastModeTip: "若暂无已确认卖点，系统仍会停在卖点核对页以保证表述有据",
      estimateLabel: "预计消耗",
      availableLabel: "当前可用",
      startBtn: "开始生成",
      recentProjects: "最近项目",
      viewAllProjects: "查看全部项目",
      projectsTitle: "项目",
      newVideo: "新建视频",
      showArchived: "包含已归档",
      searchProjects: "搜索项目名称",
      allStatus: "全部状态",
      productsTitle: "商品与卖点",
      factsRule: "只有已确认或已锁定的卖点可用于口播和字幕，待确认与已驳回卖点会被拦截",
      goWorkspace: "进入项目分镜",
      backToWorkspace: "返回项目工作区",
      confirmSelected: "确认所选卖点",
      lockSelected: "锁定所选",
      rejectSelected: "驳回所选",
      srcField: "页面结构化提取",
      srcManual: "商家填写",
      stProposed: "待确认",
      stConfirmed: "已确认",
      stRejected: "已驳回",
      stLocked: "已锁定",
      stPending: "待生成",
      stGenerating: "生成中",
      stSucceeded: "已完成",
      stFailed: "生成失败",
      stCancelled: "已取消",
      stReconciling: "等待对账",
      stAwaitingGate: "待确认",
      stCompleted: "已完成",
      stDraft: "草稿",
      gateScript: "脚本",
      gateKeyframes: "关键帧",
      gateClips: "片段",
      gateFinal: "成片",
      approveScript: "批准脚本并继续",
      generateAll: "生成全部镜头",
      assembleBtn: "合成成片",
      cancelProject: "取消项目",
      regenerateShot: "重新生成",
      editShot: "编辑详情",
      movePrev: "前移",
      moveNext: "后移",
      addShot: "添加镜头",
      deleteShot: "删除镜头",
      wsStateDemo: "状态演示",
      assetsTitle: "资产库",
      billingTitle: "用量与点数",
      accountTitle: "账户",
      loginTitle: "登录商品短视频工作台",
      loginBtn: "使用 Sage 账号登录",
      logoutBtn: "退出登录",
      switchLang: "English",
      close: "关闭",
      saveChanges: "保存修改",
      downloadVideo: "下载成片",
      downloadBundle: "下载交付包",
      deliveryInfo: "交付信息",
      openAssets: "查看资产库",
      savedInAssets: "成片已自动存入资产库",
      retry: "重试",
      backCreate: "回到创作首页",
      workspaceTitle: "Northwind 便携恒温随行杯 15 秒竖版",
      play: "播放",
      pause: "暂停",
      captionsOn: "字幕已开",
      captionsOff: "字幕已关",
      resetFilters: "重置筛选"
    },
    "en-US": {
      skip: "Skip to main content",
      navCreate: "Create",
      navProjects: "Projects",
      navProducts: "Products",
      navAssets: "Assets",
      navBilling: "Credits",
      navBillingFull: "Credits & Usage",
      navAccount: "Account",
      provisional: "Provisional",
      creditsUnit: "credits",
      createTitle: "Create a product video",
      createSub: "Paste a product URL, upload media, or write an idea. Credit estimates and verified claims stay visible before you start",
      modeUrl: "Product link",
      modeMedia: "Product media",
      modeIdea: "Idea brief",
      urlLabel: "Public product page URL",
      urlPh: "https://shop.example.com/items/mug-01",
      ideaLabel: "Describe highlights and key scene",
      ideaPh: "Example: 6-hour insulation and 380ml compact size for daily commute",
      dropHint: "Drop product images here, or click to select",
      dropLimit: "PNG, JPG, WEBP up to 20 MB per image",
      duration: "Duration",
      aspectRatio: "Aspect ratio",
      fastMode: "Fast mode (skip manual storyboard review)",
      fastModeTip: "If no confirmed selling points exist yet, you will still stop at Selling Points review",
      estimateLabel: "Estimated",
      availableLabel: "Available",
      startBtn: "Start creating",
      recentProjects: "Recent projects",
      viewAllProjects: "View all projects",
      projectsTitle: "Projects",
      newVideo: "New video",
      showArchived: "Show archived",
      searchProjects: "Search projects",
      allStatus: "All statuses",
      productsTitle: "Products & Selling Points",
      factsRule: "Only confirmed or locked selling points may be used in voiceover and captions",
      goWorkspace: "Open storyboard",
      backToWorkspace: "Back to workspace",
      confirmSelected: "Confirm selected",
      lockSelected: "Lock selected",
      rejectSelected: "Reject selected",
      srcField: "Structured data",
      srcManual: "Merchant declared",
      stProposed: "Pending review",
      stConfirmed: "Confirmed",
      stRejected: "Rejected",
      stLocked: "Locked",
      stPending: "Pending",
      stGenerating: "Generating",
      stSucceeded: "Completed",
      stFailed: "Failed",
      stCancelled: "Cancelled",
      stReconciling: "Reconciling",
      stAwaitingGate: "Awaiting review",
      stCompleted: "Completed",
      stDraft: "Draft",
      gateScript: "Script",
      gateKeyframes: "Keyframes",
      gateClips: "Clips",
      gateFinal: "Final",
      approveScript: "Approve script",
      generateAll: "Generate all",
      assembleBtn: "Assemble video",
      cancelProject: "Cancel project",
      regenerateShot: "Regenerate",
      editShot: "Edit details",
      movePrev: "Earlier",
      moveNext: "Later",
      addShot: "Add shot",
      deleteShot: "Delete",
      wsStateDemo: "State view",
      assetsTitle: "Assets",
      billingTitle: "Credits & Usage",
      accountTitle: "Account",
      loginTitle: "Sign in to Product Video Workbench",
      loginBtn: "Sign in with Sage Account",
      logoutBtn: "Sign out",
      switchLang: "中文",
      close: "Close",
      saveChanges: "Save changes",
      downloadVideo: "Download video",
      downloadBundle: "Download bundle",
      deliveryInfo: "Delivery info",
      openAssets: "Open Assets",
      savedInAssets: "Final video is saved in Assets",
      retry: "Retry",
      backCreate: "Go to Create",
      workspaceTitle: "Northwind Insulated Mug 15s Vertical",
      play: "Play",
      pause: "Pause",
      captionsOn: "Captions on",
      captionsOff: "Captions off",
      resetFilters: "Reset filters"
    }
  };

  var state = {
    locale: "zh-CN",
    route: "/create",
    tenantId: M.session.activeTenantId,
    intentMode: "product_url",
    productUrl: "https://shop.example.com/items/mug-01",
    ideaText: "",
    uploadedFiles: ["mug-hero.png"],
    duration: 15,
    aspectRatio: "9:16",
    fastMode: false,
    createError: null,
    selectedFactIds: ["fact-1", "fact-2"],
    highlightFactId: null,
    facts: JSON.parse(JSON.stringify(M.products[0].facts)),
    fromWorkspace: false,
    projectStatusFilter: "all",
    projectSearch: "",
    showArchived: false,
    wsMode: "normal", // normal | loading | empty | error | forbidden | partial | generating | cancelled | reconciling
    gates: { script: "awaiting_decision", keyframes: "pending", clips: "pending", final: "pending" },
    projectStatus: "awaiting_gate",
    creditsAvailable: M.credits.available,
    creditsReserved: 0,
    creditsSettled: 0,
    creditsReleased: 0,
    creditsReconciling: 0,
    shots: JSON.parse(JSON.stringify(M.initialShots)),
    drawerShotId: null,
    deliveryModalOpen: false,
    cancelModalOpen: false,
    finalReady: false,
    playerPlaying: false,
    playerSeconds: 0,
    captionsEnabled: true,
    assetFilter: "all",
    assetProductFilter: "all",
    assetSearch: "",
    selectedAssetId: null,
    billingEntryFilter: "all",
    billingMonth: "2026-12",
    toastDismissed: false,
    activeJobCount: 0,
    activeJobDone: 0,
    activeJobTotal: 5,
    activeJobRisk: false,
    noticeText: null,
    timers: []
  };

  function t(key) {
    return (I18N[state.locale] && I18N[state.locale][key]) || I18N["zh-CN"][key] || key;
  }

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function clearTimers() {
    while (state.timers.length) {
      clearTimeout(state.timers.pop());
    }
  }

  function calcEstimate() {
    return state.duration === 30 ? 960 : 520;
  }

  function parseRouteFromHash() {
    var h = (window.location.hash || "#/create").replace(/^#/, "");
    if (!h || h === "/") return "/create";
    return h;
  }

  function navigate(route, opts) {
    opts = opts || {};
    closeAllPopovers();
    state.noticeText = opts.notice || null;
    if (route.indexOf("#fact-") !== -1) {
      var parts = route.split("#fact-");
      route = parts[0];
      state.highlightFactId = "fact-" + parts[1];
    } else if (!opts.keepHighlight) {
      state.highlightFactId = null;
    }
    state.route = route;
    if (window.location.hash !== "#" + route) {
      window.location.hash = "#" + route;
    }
    render();
    var main = document.getElementById("main-content");
    if (main && !opts.keepFocus) {
      main.focus({ preventScroll: true });
    }
  }

  function getActiveTenant() {
    return M.session.tenants.find(function (x) { return x.id === state.tenantId; }) || M.session.tenants[0];
  }

  function getFact(id) {
    return state.facts.find(function (f) { return f.id === id; }) || null;
  }

  function confirmedFactsCount() {
    return state.facts.filter(function (f) { return f.status === "confirmed" || f.status === "locked"; }).length;
  }

  function statusBadge(status) {
    var map = {
      pending: { cls: "badge-neutral", label: t("stPending") },
      draft: { cls: "badge-neutral", label: t("stDraft") },
      awaiting_gate: { cls: "badge-steel", label: t("stAwaitingGate") },
      awaiting_decision: { cls: "badge-steel", label: t("stAwaitingGate") },
      generating: { cls: "badge-steel", label: t("stGenerating") },
      running: { cls: "badge-steel", label: t("stGenerating") },
      succeeded: { cls: "badge-steel", label: t("stSucceeded"), icon: ICONS.check },
      completed: { cls: "badge-steel", label: t("stCompleted"), icon: ICONS.check },
      failed: { cls: "badge-risk", label: t("stFailed"), icon: ICONS.alert },
      cancelled: { cls: "badge-neutral", label: t("stCancelled") },
      reconciling: { cls: "badge-risk", label: t("stReconciling"), icon: ICONS.alert },
      proposed: { cls: "badge-neutral", label: t("stProposed") },
      confirmed: { cls: "badge-steel", label: t("stConfirmed"), icon: ICONS.check },
      locked: { cls: "badge-steel", label: t("stLocked"), icon: ICONS.lock },
      rejected: { cls: "badge-risk", label: t("stRejected") }
    };
    var info = map[status] || { cls: "badge-neutral", label: status };
    return '<span class="badge ' + info.cls + '" role="status">' + (info.icon || "") + '<span>' + esc(info.label) + '</span></span>';
  }

  function closeAllPopovers() {
    var popRoot = document.getElementById("popover-root");
    if (popRoot) popRoot.innerHTML = "";
  }

  function openCustomSelect(triggerEl, options, selectedValue, onSelect, ariaLabel) {
    closeAllPopovers();
    var popRoot = document.getElementById("popover-root");
    var rect = triggerEl.getBoundingClientRect();
    var pop = document.createElement("div");
    pop.className = "select-popover";
    pop.setAttribute("role", "listbox");
    pop.setAttribute("aria-label", ariaLabel || "Options");

    var hasSearch = options.length >= 8;
    var filterText = "";
    var focusedIdx = Math.max(0, options.findIndex(function (o) { return o.value === selectedValue; }));

    function paintOptions() {
      var list = options.filter(function (o) {
        if (!filterText) return true;
        return o.label.toLowerCase().indexOf(filterText.toLowerCase()) !== -1;
      });
      var existing = pop.querySelector(".select-list-inner");
      if (!existing) {
        existing = document.createElement("div");
        existing.className = "select-list-inner";
        pop.appendChild(existing);
      }
      existing.innerHTML = list.map(function (o, idx) {
        var sel = o.value === selectedValue;
        var foc = idx === focusedIdx;
        return '<button type="button" role="option" aria-selected="' + sel + '" data-val="' + esc(o.value) + '" class="select-option' + (sel ? " is-selected" : "") + (foc ? " is-focused" : "") + '"><span>' + esc(o.label) + '</span>' + (sel ? ICONS.check : "") + '</button>';
      }).join("");
      existing.querySelectorAll(".select-option").forEach(function (btn) {
        btn.addEventListener("click", function () {
          var v = btn.getAttribute("data-val");
          closeAllPopovers();
          onSelect(v);
          triggerEl.focus();
        });
      });
    }

    if (hasSearch) {
      var inp = document.createElement("input");
      inp.type = "text";
      inp.className = "select-search";
      inp.setAttribute("aria-label", state.locale === "zh-CN" ? "搜索选项" : "Filter options");
      inp.placeholder = state.locale === "zh-CN" ? "搜索选项" : "Search options";
      inp.addEventListener("input", function () {
        filterText = inp.value;
        focusedIdx = 0;
        paintOptions();
      });
      pop.appendChild(inp);
    }

    paintOptions();
    popRoot.appendChild(pop);

    var popH = pop.offsetHeight || 200;
    var spaceBelow = window.innerHeight - rect.bottom;
    var top = spaceBelow < popH + 12 && rect.top > popH + 12 ? rect.top - popH - 6 : rect.bottom + 6;
    var left = Math.min(Math.max(8, rect.left), window.innerWidth - Math.max(rect.width, 180) - 8);
    pop.style.top = Math.max(8, top) + "px";
    pop.style.left = left + "px";
    pop.style.minWidth = Math.max(rect.width, 168) + "px";

    var firstOpt = pop.querySelector(".select-search") || pop.querySelector(".select-option.is-selected") || pop.querySelector(".select-option");
    if (firstOpt) firstOpt.focus();

    pop.addEventListener("keydown", function (e) {
      var btns = Array.prototype.slice.call(pop.querySelectorAll(".select-option"));
      if (e.key === "Escape") {
        e.preventDefault();
        closeAllPopovers();
        triggerEl.focus();
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        focusedIdx = Math.min(btns.length - 1, focusedIdx + 1);
        paintOptions();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        focusedIdx = Math.max(0, focusedIdx - 1);
        paintOptions();
      } else if (e.key === "Enter" && btns[focusedIdx]) {
        e.preventDefault();
        btns[focusedIdx].click();
      }
    });
  }

  function openAccountMenu(triggerEl) {
    closeAllPopovers();
    var popRoot = document.getElementById("popover-root");
    var rect = triggerEl.getBoundingClientRect();
    var pop = document.createElement("div");
    pop.className = "select-popover";
    pop.setAttribute("role", "menu");
    pop.setAttribute("aria-label", t("navAccount"));

    var tenantButtons = M.session.tenants.map(function (tn) {
      var active = tn.id === state.tenantId;
      return '<button type="button" role="menuitem" class="select-option' + (active ? " is-selected" : "") + '" data-tenant="' + esc(tn.id) + '"><span>' + esc(tn.name) + '</span>' + (active ? ICONS.check : "") + '</button>';
    }).join("");

    pop.innerHTML =
      '<div style="padding:6px 10px 8px;border-bottom:1px solid #ECEEF2;margin-bottom:4px;">' +
        '<div style="font-size:13px;font-weight:600;color:#0F172A;">' + esc(M.session.displayName) + '</div>' +
        '<div class="caption">' + esc(M.session.emailMasked) + '</div>' +
      '</div>' +
      '<div class="caption" style="padding:4px 10px;">' + (state.locale === "zh-CN" ? "切换团队" : "Workspace") + '</div>' +
      tenantButtons +
      '<hr class="divider" style="margin:6px 0;">' +
      '<button type="button" role="menuitem" class="select-option" data-act="lang"><span>' + esc(t("switchLang")) + '</span></button>' +
      '<button type="button" role="menuitem" class="select-option" data-act="account"><span>' + esc(t("navAccount")) + '</span></button>' +
      '<button type="button" role="menuitem" class="select-option" data-act="logout" style="color:#C24838;"><span>' + esc(t("logoutBtn")) + '</span></button>';

    popRoot.appendChild(pop);
    var popW = pop.offsetWidth || 210;
    var popH = pop.offsetHeight || 220;
    var top = rect.bottom + popH + 12 > window.innerHeight ? Math.max(8, rect.top - popH - 6) : rect.bottom + 6;
    var left = rect.left + popW > window.innerWidth - 8 ? Math.max(8, window.innerWidth - popW - 8) : Math.max(8, rect.left);
    pop.style.top = top + "px";
    pop.style.left = left + "px";

    pop.querySelectorAll("[data-tenant]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.tenantId = btn.getAttribute("data-tenant");
        closeAllPopovers();
        render();
      });
    });
    pop.querySelector("[data-act='lang']").addEventListener("click", function () {
      state.locale = state.locale === "zh-CN" ? "en-US" : "zh-CN";
      document.documentElement.lang = state.locale;
      closeAllPopovers();
      render();
    });
    pop.querySelector("[data-act='account']").addEventListener("click", function () {
      navigate("/account");
    });
    pop.querySelector("[data-act='logout']").addEventListener("click", function () {
      navigate("/login");
    });

    var first = pop.querySelector("button");
    if (first) first.focus();
    pop.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeAllPopovers();
        triggerEl.focus();
      }
    });
  }

  function openInfoTooltip(triggerEl, text) {
    closeAllPopovers();
    var popRoot = document.getElementById("popover-root");
    var rect = triggerEl.getBoundingClientRect();
    var tip = document.createElement("div");
    tip.className = "tooltip-glass";
    tip.setAttribute("role", "tooltip");
    tip.textContent = text;
    popRoot.appendChild(tip);
    var h = tip.offsetHeight || 50;
    var top = window.innerHeight - rect.bottom < h + 12 ? Math.max(8, rect.top - h - 6) : rect.bottom + 6;
    var left = Math.min(Math.max(8, rect.left - 8), window.innerWidth - 270);
    tip.style.top = top + "px";
    tip.style.left = left + "px";
  }

  function renderCheckbox(id, checked, label, extraAttr) {
    return (
      '<button type="button" role="checkbox" id="' + esc(id) + '" aria-checked="' + (checked ? "true" : "false") + '" class="cb-row" ' + (extraAttr || "") + '>' +
        '<span class="cb-box" aria-hidden="true">' + (checked ? ICONS.check : "") + '</span>' +
        '<span>' + esc(label) + '</span>' +
      '</button>'
    );
  }

  function renderCustomSelectButton(id, label, value, ariaLabel) {
    return (
      '<button type="button" class="select-trigger" id="' + esc(id) + '" aria-haspopup="listbox" aria-expanded="false" aria-label="' + esc(ariaLabel + " " + label) + '" data-value="' + esc(value) + '">' +
        '<span>' + esc(label) + '</span>' + ICONS.chevronDown +
      '</button>'
    );
  }

  function renderNavLinks(kind) {
    var items = [
      { path: "/create", label: t("navCreate"), full: t("navCreate"), icon: ICONS.create },
      { path: "/projects", label: t("navProjects"), full: t("navProjects"), icon: ICONS.projects },
      { path: "/products", label: t("navProducts"), full: t("navProducts"), icon: ICONS.products },
      { path: "/assets", label: t("navAssets"), full: t("navAssets"), icon: ICONS.assets },
      { path: "/billing", label: t("navBilling"), full: t("navBillingFull"), icon: ICONS.billing }
    ];
    return items.map(function (it) {
      var active = state.route === it.path || state.route.indexOf(it.path + "/") === 0;
      var cls = kind === "rail" ? "rail-item" : "topbar-link";
      return '<a href="#' + it.path + '" class="' + cls + (active ? " is-active" : "") + '" title="' + esc(it.full) + '"' + (active ? ' aria-current="page"' : '') + '>' + it.icon + '<span>' + esc(it.label) + '</span></a>';
    }).join("");
  }

  function renderShell(innerHtml, isAuth) {
    if (isAuth) {
      return '<main id="main-content" class="main-content is-auth" tabindex="-1">' + innerHtml + '</main>';
    }
    var appName = state.locale === "zh-CN" ? M.identity.nameZh : M.identity.nameEn;
    return (
      '<aside class="sidebar-rail" aria-label="' + esc(appName) + '">' +
        '<button type="button" class="brand-mark" id="brand-rail-btn" title="' + esc(appName) + '" aria-label="' + esc(M.identity.shortMark + " " + appName) + '">' + esc(M.identity.shortMark) + '</button>' +
        '<nav class="rail-nav" aria-label="' + (state.locale === "zh-CN" ? "主导航" : "Primary navigation") + '">' + renderNavLinks("rail") + '</nav>' +
        '<div class="rail-footer">' +
          '<button type="button" class="avatar-btn" id="avatar-rail-btn" aria-haspopup="menu" aria-label="' + esc(t("navAccount")) + '">' + esc(M.session.initials) + '</button>' +
        '</div>' +
      '</aside>' +
      '<div class="main-wrap">' +
        '<header class="topbar-narrow">' +
          '<div class="topbar-left">' +
            '<button type="button" class="topbar-brand" id="brand-top-btn" aria-label="' + esc(M.identity.shortMark + " " + appName) + '">' + esc(M.identity.shortMark) + '</button>' +
            '<nav class="topbar-nav" aria-label="' + (state.locale === "zh-CN" ? "主导航" : "Primary navigation") + '">' + renderNavLinks("top") + '</nav>' +
          '</div>' +
          '<div class="topbar-right">' +
            '<button type="button" class="avatar-btn" id="avatar-top-btn" aria-haspopup="menu" aria-label="' + esc(t("navAccount")) + '">' + esc(M.session.initials) + '</button>' +
          '</div>' +
        '</header>' +
        '<main id="main-content" class="main-content" tabindex="-1">' + innerHtml + '</main>' +
      '</div>'
    );
  }

  /* ================= PAGE: LOGIN ================= */
  function viewLogin() {
    var name = state.locale === "zh-CN" ? M.identity.nameZh : M.identity.nameEn;
    return (
      '<section class="auth-card" aria-labelledby="login-heading">' +
        '<div class="row-wrap">' +
          '<div class="brand-mark" style="margin-bottom:0;" aria-hidden="true">' + esc(M.identity.shortMark) + '</div>' +
          '<div>' +
            '<h1 class="page-title" id="login-heading">' + esc(t("loginTitle")) + '</h1>' +
            '<p class="muted-on-white" style="margin:2px 0 0;">' + esc(name) + '</p>' +
          '</div>' +
        '</div>' +
        '<p class="body-sm" style="margin:0;">' + (state.locale === "zh-CN" ? "使用 Sage 账号登录后直接进入工作台，卖点核对有据可查，成片生成全程可追溯。" : "Sign in with your Sage account to create verified product videos with transparent credit tracking.") + '</p>' +
        '<button type="button" class="btn btn-primary" id="btn-login-submit">' + esc(t("loginBtn")) + '</button>' +
        '<div class="row-between caption">' +
          '<span>' + (state.locale === "zh-CN" ? "1 点 = ¥0.1（演示为暂定合成数据）" : "1 credit = ¥0.1 (synthetic demo data)") + '</span>' +
          '<button type="button" class="btn-link" id="btn-login-lang">' + esc(t("switchLang")) + '</button>' +
        '</div>' +
      '</section>'
    );
  }

  /* ================= PAGE: CREATE ================= */
  function viewCreate() {
    var est = calcEstimate();
    var arObj = M.metadata.aspectRatios.find(function (a) { return a.value === state.aspectRatio; }) || M.metadata.aspectRatios[0];
    var arLabel = state.locale === "zh-CN" ? arObj.labelZh : arObj.labelEn;

    var inputArea = "";
    if (state.intentMode === "product_url") {
      inputArea =
        '<div>' +
          '<label class="field-label" for="create-url-input">' + esc(t("urlLabel")) + '</label>' +
          '<input class="text-input" id="create-url-input" type="url" value="' + esc(state.productUrl) + '" placeholder="' + esc(t("urlPh")) + '">' +
        '</div>';
    } else if (state.intentMode === "product_media") {
      inputArea =
        '<div class="dropzone" id="create-dropzone" role="button" tabindex="0" aria-label="' + esc(t("dropHint")) + '">' +
          '<span class="icon-chip">' + ICONS.upload + '</span>' +
          '<div style="font-size:13.5px;font-weight:500;color:#0F172A;">' + esc(t("dropHint")) + '</div>' +
          '<div class="caption">' + esc(t("dropLimit")) + '</div>' +
        '</div>' +
        '<div class="row-wrap" style="margin-top:8px;">' +
          state.uploadedFiles.map(function (f) {
            return '<span class="badge badge-steel">' + ICONS.check + '<span>' + esc(f) + '</span></span>';
          }).join("") +
        '</div>';
    } else {
      inputArea =
        '<div>' +
          '<label class="field-label" for="create-idea-input">' + esc(t("ideaLabel")) + '</label>' +
          '<textarea class="text-area" id="create-idea-input" placeholder="' + esc(t("ideaPh")) + '">' + esc(state.ideaText) + '</textarea>' +
        '</div>';
    }

    var errBox = state.createError
      ? '<div class="alert-box alert-risk" role="alert"><span>' + esc(state.createError) + '</span></div>'
      : "";

    var recentStatus = state.finalReady ? "completed" : state.projectStatus;
    var recentDone = state.shots.filter(function (s) { return s.status === "succeeded"; }).length;

    return (
      '<div class="page-header">' +
        '<div class="page-header-meta">' +
          '<h1 class="page-title">' + esc(t("createTitle")) + '</h1>' +
          '<p class="muted-on-white" style="margin:0;">' + esc(t("createSub")) + '</p>' +
        '</div>' +
      '</div>' +

      '<section class="card stack-lg" aria-label="' + esc(t("createTitle")) + '">' +
        '<div class="row-between">' +
          '<div class="segment-track" role="tablist" aria-label="' + (state.locale === "zh-CN" ? "输入方式" : "Input mode") + '">' +
            '<button type="button" role="tab" aria-selected="' + (state.intentMode === "product_url") + '" class="segment-btn' + (state.intentMode === "product_url" ? " is-active" : "") + '" data-mode="product_url">' + esc(t("modeUrl")) + '</button>' +
            '<button type="button" role="tab" aria-selected="' + (state.intentMode === "product_media") + '" class="segment-btn' + (state.intentMode === "product_media" ? " is-active" : "") + '" data-mode="product_media">' + esc(t("modeMedia")) + '</button>' +
            '<button type="button" role="tab" aria-selected="' + (state.intentMode === "idea_text") + '" class="segment-btn' + (state.intentMode === "idea_text" ? " is-active" : "") + '" data-mode="idea_text">' + esc(t("modeIdea")) + '</button>' +
          '</div>' +
        '</div>' +

        inputArea +
        errBox +

        '<div class="row-between">' +
          '<div class="row-wrap">' +
            '<div class="row-wrap">' +
              '<span class="caption">' + esc(t("duration")) + '</span>' +
              '<div class="segment-track" role="tablist" aria-label="' + esc(t("duration")) + '">' +
                '<button type="button" role="tab" aria-selected="' + (state.duration === 15) + '" class="segment-btn' + (state.duration === 15 ? " is-active" : "") + '" data-dur="15">' + (state.locale === "zh-CN" ? "15 秒" : "15s") + '</button>' +
                '<button type="button" role="tab" aria-selected="' + (state.duration === 30) + '" class="segment-btn' + (state.duration === 30 ? " is-active" : "") + '" data-dur="30">' + (state.locale === "zh-CN" ? "30 秒" : "30s") + '</button>' +
              '</div>' +
            '</div>' +
            '<div class="row-wrap">' +
              '<span class="caption">' + esc(t("aspectRatio")) + '</span>' +
              renderCustomSelectButton("create-ar-select", arLabel, state.aspectRatio, t("aspectRatio")) +
            '</div>' +
            '<div class="row-wrap">' +
              renderCheckbox("create-fast-mode", state.fastMode, t("fastMode")) +
              '<button type="button" class="info-dot" id="fast-mode-info" aria-label="' + esc(t("fastModeTip")) + '">!</button>' +
            '</div>' +
          '</div>' +
        '</div>' +

        '<div class="surface-well estimate-bar">' +
          '<div class="estimate-left">' +
            '<span class="body-sm">' + esc(t("estimateLabel")) + '</span>' +
            '<strong class="kpi-md">' + est + ' ' + esc(t("creditsUnit")) + '</strong>' +
            '<span class="badge badge-steel">' + esc(t("provisional")) + '</span>' +
            '<span class="muted-on-white">' + esc(t("availableLabel")) + ' ' + state.creditsAvailable.toLocaleString() + ' ' + esc(t("creditsUnit")) + '（1 点 = ¥0.1）</span>' +
          '</div>' +
          '<button type="button" class="btn btn-primary" id="btn-create-submit">' + esc(t("startBtn")) + ICONS.arrowRight + '</button>' +
        '</div>' +
      '</section>' +

      '<section class="stack-md" aria-labelledby="recent-heading">' +
        '<div class="row-between">' +
          '<h2 class="card-title" id="recent-heading">' + esc(t("recentProjects")) + '</h2>' +
          '<button type="button" class="btn-link" id="btn-view-all-projects">' + esc(t("viewAllProjects")) + '</button>' +
        '</div>' +
        '<div class="grid-projects">' +
          '<article class="card card-compact stack-sm">' +
            '<div class="shot-thumb ' + (state.finalReady ? "is-ready" : "") + '">' + ICONS.film + '<span class="shot-thumb-meta">' + state.duration + 's · ' + esc(state.aspectRatio) + '</span></div>' +
            '<div class="row-between">' +
              '<h3 class="section-title">' + esc(t("workspaceTitle")) + '</h3>' +
              statusBadge(recentStatus) +
            '</div>' +
            '<div class="row-between caption">' +
              '<span>' + recentDone + '/' + state.shots.length + (state.locale === "zh-CN" ? " 镜头完成" : " shots") + '</span>' +
              '<span>2026-12-27</span>' +
            '</div>' +
            '<button type="button" class="btn btn-secondary btn-sm" id="btn-open-recent">' + esc(t("goWorkspace")) + '</button>' +
          '</article>' +
        '</div>' +
      '</section>'
    );
  }

  /* ================= PAGE: PROJECTS ================= */
  function viewProjects() {
    var statusOpts = [
      { value: "all", label: t("allStatus") },
      { value: "awaiting_gate", label: t("stAwaitingGate") },
      { value: "running", label: t("stGenerating") },
      { value: "completed", label: t("stCompleted") },
      { value: "failed", label: t("stFailed") },
      { value: "cancelled", label: t("stCancelled") }
    ];
    var curOpt = statusOpts.find(function (o) { return o.value === state.projectStatusFilter; }) || statusOpts[0];
    var curStatus = state.finalReady ? "completed" : state.projectStatus;
    var doneCount = state.shots.filter(function (s) { return s.status === "succeeded"; }).length;
    var list = [
      {
        id: "demo-mug",
        title: t("workspaceTitle"),
        status: curStatus,
        duration: state.duration,
        ar: state.aspectRatio,
        done: doneCount,
        total: state.shots.length,
        credits: state.creditsSettled || 520,
        updatedAt: "2026-12-27"
      }
    ].filter(function (p) {
      if (state.projectStatusFilter !== "all" && p.status !== state.projectStatusFilter) return false;
      if (state.projectSearch && p.title.toLowerCase().indexOf(state.projectSearch.toLowerCase()) === -1) return false;
      return true;
    });

    var gridHtml = list.length
      ? '<div class="grid-projects">' + list.map(function (p) {
          var pct = p.total ? Math.round((p.done / p.total) * 100) : 0;
          return (
            '<article class="card card-compact stack-sm">' +
              '<div class="shot-thumb ' + (p.status === "completed" ? "is-ready" : "") + '">' + ICONS.film + '<span class="shot-thumb-meta">' + p.duration + 's · ' + esc(p.ar) + '</span></div>' +
              '<div class="row-between"><h2 class="section-title">' + esc(p.title) + '</h2>' + statusBadge(p.status) + '</div>' +
              '<div class="progress-track" role="progressbar" aria-label="' + esc(p.title) + '" aria-valuenow="' + pct + '" aria-valuemin="0" aria-valuemax="100"><div class="progress-fill" style="width:' + pct + '%;"></div></div>' +
              '<div class="row-between caption"><span>' + p.done + '/' + p.total + (state.locale === "zh-CN" ? " 镜头" : " shots") + '</span><span>' + p.credits + ' ' + esc(t("creditsUnit")) + '（' + esc(t("provisional")) + '）</span></div>' +
              '<div class="row-between"><span class="caption">' + p.updatedAt + '</span><button type="button" class="btn btn-primary btn-sm" data-open-proj="demo-mug">' + esc(t("goWorkspace")) + '</button></div>' +
            '</article>'
          );
        }).join("") + '</div>'
      : '<div class="card empty-state">' +
          '<div class="empty-icon">' + ICONS.film + '</div>' +
          '<h2 class="section-title">' + (state.locale === "zh-CN" ? "没有符合筛选条件的项目" : "No matching projects") + '</h2>' +
          '<p class="muted-on-white" style="margin:0;">' + (state.locale === "zh-CN" ? "重置筛选即可查看全部视频项目" : "Reset filters to see all video projects") + '</p>' +
          '<button type="button" class="btn btn-secondary" id="btn-reset-proj-filter">' + esc(t("resetFilters")) + '</button>' +
        '</div>';

    return (
      '<div class="page-header">' +
        '<h1 class="page-title">' + esc(t("projectsTitle")) + '</h1>' +
        '<button type="button" class="btn btn-primary" id="btn-new-video">' + ICONS.create + '<span>' + esc(t("newVideo")) + '</span></button>' +
      '</div>' +
      '<div class="sticky-bar">' +
        '<div class="row-wrap">' +
          renderCustomSelectButton("proj-status-select", curOpt.label, state.projectStatusFilter, t("allStatus")) +
          '<input type="search" class="text-input" id="proj-search-input" style="width:220px;height:32px;font-size:12.5px;" value="' + esc(state.projectSearch) + '" placeholder="' + esc(t("searchProjects")) + '" aria-label="' + esc(t("searchProjects")) + '">' +
        '</div>' +
        renderCheckbox("proj-archived-cb", state.showArchived, t("showArchived")) +
      '</div>' +
      gridHtml
    );
  }

  /* ================= PAGE: PRODUCTS & FACTS ================= */
  function viewProducts() {
    var prod = M.products[0];
    var noticeHtml = state.noticeText
      ? '<div class="alert-box alert-steel" role="status"><span>' + esc(state.noticeText) + '</span></div>'
      : "";
    var allSel = state.facts.every(function (f) { return state.selectedFactIds.indexOf(f.id) !== -1; });

    var rowsHtml = state.facts.map(function (f) {
      var checked = state.selectedFactIds.indexOf(f.id) !== -1;
      var hl = state.highlightFactId === f.id;
      var srcText = f.evidenceKind === "source_field" ? t("srcField") : t("srcManual");
      var srcCls = f.evidenceKind === "source_field" ? "badge-steel" : "badge-neutral";
      var usableNote = f.status === "proposed"
        ? '<div class="caption" style="color:#C24838;margin-top:4px;">' + (state.locale === "zh-CN" ? "待确认卖点不可用于口播与字幕，请先确认" : "Unavailable for voiceover until confirmed") + '</div>'
        : "";
      return (
        '<tr class="' + (hl ? "is-highlight" : "") + '" id="row-' + esc(f.id) + '">' +
          '<td>' + renderCheckbox("cb-fact-" + f.id, checked, "", 'data-fact-cb="' + esc(f.id) + '" aria-label="' + esc(f.claim) + '"') + '</td>' +
          '<td>' +
            '<p class="fact-quote" data-verbatim="true">' + esc(f.claim) + '</p>' +
            '<div class="caption" style="margin-top:4px;" data-verbatim="true">' + esc(f.evidenceExcerpt) + '</div>' +
            usableNote +
          '</td>' +
          '<td><span class="badge ' + srcCls + '">' + esc(srcText) + '</span></td>' +
          '<td>' + statusBadge(f.status) + '</td>' +
          '<td class="num-col">' + f.referencedProjectCount + '</td>' +
          '<td>' +
            '<div class="row-wrap">' +
              '<button type="button" class="btn btn-secondary btn-sm" data-fact-act="confirmed" data-fact-id="' + esc(f.id) + '">' + (state.locale === "zh-CN" ? "确认" : "Confirm") + '</button>' +
              '<button type="button" class="btn btn-secondary btn-sm" data-fact-act="locked" data-fact-id="' + esc(f.id) + '">' + (state.locale === "zh-CN" ? "锁定" : "Lock") + '</button>' +
              '<button type="button" class="btn btn-danger btn-sm" data-fact-act="rejected" data-fact-id="' + esc(f.id) + '">' + (state.locale === "zh-CN" ? "驳回" : "Reject") + '</button>' +
            '</div>' +
          '</td>' +
        '</tr>'
      );
    }).join("");

    return (
      '<div class="page-header">' +
        '<div class="page-header-meta">' +
          '<h1 class="page-title">' + esc(t("productsTitle")) + '</h1>' +
          '<p class="muted-on-white" style="margin:0;">' + esc(prod.title) + '</p>' +
        '</div>' +
        '<div class="row-wrap">' +
          (state.fromWorkspace ? '<button type="button" class="btn btn-secondary" id="btn-back-ws">' + ICONS.arrowLeft + '<span>' + esc(t("backToWorkspace")) + '</span></button>' : '') +
          '<button type="button" class="btn btn-primary" id="btn-facts-go-ws">' + esc(t("goWorkspace")) + ICONS.arrowRight + '</button>' +
        '</div>' +
      '</div>' +
      noticeHtml +
      '<div class="alert-box alert-neutral">' +
        '<span>' + esc(t("factsRule")) + '</span>' +
        '<span class="badge badge-steel">' + (state.locale === "zh-CN" ? "已可用 " : "Usable ") + confirmedFactsCount() + '/' + state.facts.length + '</span>' +
      '</div>' +
      '<section class="card stack-md" aria-label="' + esc(t("productsTitle")) + '">' +
        '<div class="row-between">' +
          '<div class="row-wrap">' +
            renderCheckbox("cb-fact-all", allSel, state.locale === "zh-CN" ? "全选" : "Select all") +
            '<span class="muted-on-white">' + (state.locale === "zh-CN" ? "已选 " + state.selectedFactIds.length + " 条" : state.selectedFactIds.length + " selected") + '</span>' +
          '</div>' +
          '<div class="row-wrap">' +
            '<button type="button" class="btn btn-primary btn-sm" id="btn-batch-confirm">' + esc(t("confirmSelected")) + '</button>' +
            '<button type="button" class="btn btn-secondary btn-sm" id="btn-batch-lock">' + esc(t("lockSelected")) + '</button>' +
            '<button type="button" class="btn btn-danger btn-sm" id="btn-batch-reject">' + esc(t("rejectSelected")) + '</button>' +
          '</div>' +
        '</div>' +
        '<div class="table-wrap">' +
          '<table class="data-table">' +
            '<thead><tr>' +
              '<th scope="col" style="width:40px;"><span class="sr-only">' + (state.locale === "zh-CN" ? "选择" : "Select") + '</span></th>' +
              '<th scope="col">' + (state.locale === "zh-CN" ? "卖点与来源说明" : "Selling point & evidence") + '</th>' +
              '<th scope="col">' + (state.locale === "zh-CN" ? "来源" : "Source") + '</th>' +
              '<th scope="col">' + (state.locale === "zh-CN" ? "状态" : "Status") + '</th>' +
              '<th scope="col" class="num-col">' + (state.locale === "zh-CN" ? "引用项目" : "Projects") + '</th>' +
              '<th scope="col">' + (state.locale === "zh-CN" ? "操作" : "Actions") + '</th>' +
            '</tr></thead>' +
            '<tbody>' + rowsHtml + '</tbody>' +
          '</table>' +
        '</div>' +
      '</section>'
    );
  }

  /* ================= PAGE: PROJECT WORKSPACE ================= */
  function viewWorkspace() {
    var modeOpts = [
      { value: "normal", label: state.locale === "zh-CN" ? "正常流程" : "Normal flow" },
      { value: "loading", label: state.locale === "zh-CN" ? "加载中" : "Loading" },
      { value: "empty", label: state.locale === "zh-CN" ? "空状态" : "Empty" },
      { value: "error", label: state.locale === "zh-CN" ? "错误态" : "Error" },
      { value: "forbidden", label: state.locale === "zh-CN" ? "无权限 403" : "Forbidden 403" },
      { value: "partial", label: state.locale === "zh-CN" ? "部分失败" : "Partial failure" },
      { value: "generating", label: state.locale === "zh-CN" ? "生成中" : "Generating" },
      { value: "cancelled", label: state.locale === "zh-CN" ? "已取消" : "Cancelled" },
      { value: "reconciling", label: state.locale === "zh-CN" ? "等待对账" : "Reconciling" }
    ];
    var curModeLabel = (modeOpts.find(function (o) { return o.value === state.wsMode; }) || modeOpts[0]).label;

    var headerBar =
      '<div class="page-header">' +
        '<div class="row-wrap">' +
          '<button type="button" class="btn btn-secondary btn-sm" id="btn-ws-back">' + ICONS.arrowLeft + '<span>' + esc(t("navProjects")) + '</span></button>' +
          '<h1 class="page-title">' + esc(t("workspaceTitle")) + '</h1>' +
        '</div>' +
        '<div class="row-wrap">' +
          '<span class="caption">' + esc(t("wsStateDemo")) + '</span>' +
          renderCustomSelectButton("ws-mode-select", curModeLabel, state.wsMode, t("wsStateDemo")) +
        '</div>' +
      '</div>';

    if (state.wsMode === "loading") {
      return headerBar +
        '<div class="card stack-md">' +
          '<div class="skeleton-block" style="height:40px;width:100%;"></div>' +
          '<div class="storyboard-grid">' +
            '<div class="skeleton-block" style="height:220px;"></div>' +
            '<div class="skeleton-block" style="height:220px;"></div>' +
            '<div class="skeleton-block" style="height:220px;"></div>' +
            '<div class="skeleton-block" style="height:220px;"></div>' +
          '</div>' +
        '</div>';
    }
    if (state.wsMode === "empty") {
      return headerBar +
        '<div class="card empty-state">' +
          '<div class="empty-icon">' + ICONS.film + '</div>' +
          '<h2 class="section-title">' + (state.locale === "zh-CN" ? "还没有分镜镜头" : "No shots yet") + '</h2>' +
          '<p class="muted-on-white" style="margin:0;">' + (state.locale === "zh-CN" ? "添加第一个镜头，即可开始编排脚本与生成画面" : "Add your first shot to start storyboarding") + '</p>' +
          '<button type="button" class="btn btn-primary" id="btn-empty-add-shot">' + esc(t("addShot")) + '</button>' +
        '</div>';
    }
    if (state.wsMode === "error") {
      return headerBar +
        '<div class="alert-box alert-risk" role="alert">' +
          '<span>' + (state.locale === "zh-CN" ? "未能加载项目详情，当前未产生任何新扣点，请点击重试" : "Failed to load project details. No new credits were charged. Please retry") + '</span>' +
          '<button type="button" class="btn btn-secondary btn-sm" id="btn-ws-retry">' + esc(t("retry")) + '</button>' +
        '</div>';
    }
    if (state.wsMode === "forbidden") {
      return headerBar +
        '<div class="card empty-state">' +
          '<div class="empty-icon" style="background:#FFF4F2;color:#C24838;">' + ICONS.alert + '</div>' +
          '<h2 class="section-title">' + (state.locale === "zh-CN" ? "当前团队无权访问此项目" : "No permission to view this project") + '</h2>' +
          '<p class="muted-on-white" style="margin:0;">' + (state.locale === "zh-CN" ? "请切换至所属团队，或返回项目列表" : "Switch workspace or return to Projects") + '</p>' +
          '<button type="button" class="btn btn-secondary" id="btn-ws-back-list">' + esc(t("navProjects")) + '</button>' +
        '</div>';
    }

    var noticeHtml = state.noticeText
      ? '<div class="alert-box alert-steel" role="status"><span>' + esc(state.noticeText) + '</span></div>'
      : "";

    var stateBanner = "";
    if (state.wsMode === "cancelled") {
      stateBanner = '<div class="alert-box alert-neutral" role="status"><span>' +
        (state.locale === "zh-CN"
          ? "项目已取消：2 个已完成镜头保留 · 2 个已取消（退回 200 点） · 1 个等待对账"
          : "Project cancelled: 2 completed kept · 2 cancelled (200 credits released) · 1 reconciling") +
        '</span></div>';
    } else if (state.wsMode === "reconciling") {
      stateBanner = '<div class="alert-box alert-risk" role="alert"><span>' +
        (state.locale === "zh-CN"
          ? "等待对账：镜头 3 的调用结果待核实，核实前对应 100 点先冻结，请勿重复提交"
          : "Pending reconciliation: Shot 3 result is being verified. 100 credits are held. Do not resubmit") +
        '</span></div>';
    } else if (state.wsMode === "partial") {
      stateBanner = '<div class="alert-box alert-risk" role="alert"><span>' +
        (state.locale === "zh-CN"
          ? "镜头 3 生成失败，预扣 100 点已自动退回（未扣点）。其余 4 个已完成镜头不受影响，可单独重试镜头 3"
          : "Shot 3 failed and 100 reserved credits were released. Other 4 completed shots are safe") +
        '</span></div>';
    }

    var allDone = state.shots.every(function (s) { return s.status === "succeeded"; });
    var totalSec = state.shots.reduce(function (acc, s) { return acc + s.durationSeconds; }, 0);
    var resCredits = state.wsMode === "reconciling" ? 100 : state.creditsReserved;
    var primaryCta = "";
    if (state.gates.script === "awaiting_decision") {
      primaryCta = '<button type="button" class="btn btn-primary btn-sm" id="btn-approve-script">' + esc(t("approveScript")) + '</button>';
    } else if (allDone && !state.finalReady) {
      primaryCta = '<button type="button" class="btn btn-primary btn-sm" id="btn-assemble">' + esc(t("assembleBtn")) + '（20 ' + esc(t("creditsUnit")) + ' ' + esc(t("provisional")) + '）</button>';
    } else if (!state.finalReady) {
      primaryCta = '<button type="button" class="btn btn-primary btn-sm" id="btn-generate-all">' + esc(t("generateAll")) + '（500 ' + esc(t("creditsUnit")) + ' ' + esc(t("provisional")) + '）</button>';
    }

    var topBar =
      '<div class="sticky-bar">' +
        '<div class="row-wrap">' +
          statusBadge(state.finalReady ? "completed" : state.projectStatus) +
          '<span class="body-sm">' + totalSec + 's · ' + esc(state.aspectRatio) + ' · ' + state.shots.length + (state.locale === "zh-CN" ? " 镜头" : " shots") + '</span>' +
          '<span class="badge badge-neutral">' +
            (state.locale === "zh-CN"
              ? "预扣 " + resCredits + " · 已结算 " + state.creditsSettled + " · 已退回 " + state.creditsReleased + "（暂定）"
              : "Reserved " + resCredits + " · Settled " + state.creditsSettled + " · Released " + state.creditsReleased + " (Provisional)") +
          '</span>' +
        '</div>' +
        '<div class="row-wrap">' +
          primaryCta +
          (state.finalReady ? '' : '<button type="button" class="btn btn-secondary btn-sm" id="btn-cancel-proj">' + esc(t("cancelProject")) + '</button>') +
        '</div>' +
      '</div>';

    var gateKeys = [
      { k: "script", label: t("gateScript") },
      { k: "keyframes", label: t("gateKeyframes") },
      { k: "clips", label: t("gateClips") },
      { k: "final", label: t("gateFinal") }
    ];
    var stepperHtml = '<div class="gate-stepper" aria-label="' + (state.locale === "zh-CN" ? "四道人工闸门" : "Review gates") + '">' +
      gateKeys.map(function (g, idx) {
        var st = state.gates[g.k];
        var cls = st === "approved" ? "is-done" : (st === "awaiting_decision" ? "is-active" : "");
        return (
          '<div class="gate-step ' + cls + '">' +
            '<span class="gate-circle">' + (st === "approved" ? ICONS.check : (idx + 1)) + '</span>' +
            '<div style="min-width:0;">' +
              '<div style="font-size:12.5px;font-weight:600;color:#0F172A;">' + esc(g.label) + '</div>' +
              '<div class="caption">' + (st === "approved" ? (state.locale === "zh-CN" ? "已通过" : "Approved") : (st === "awaiting_decision" ? (state.locale === "zh-CN" ? "待确认" : "Awaiting") : (state.locale === "zh-CN" ? "未开始" : "Pending"))) + '</div>' +
            '</div>' +
          '</div>'
        );
      }).join("") +
    '</div>';

    var cardsHtml = state.shots.map(function (s, idx) {
      var isFail = s.status === "failed";
      var isRec = s.status === "reconciling";
      var isGen = s.status === "generating";
      var isDone = s.status === "succeeded";
      var thumbCls = isDone ? "is-ready" : (isFail || isRec ? "is-failed" : "");
      var invNote = s.invalidatedDownstream
        ? '<div class="caption" style="color:#396397;">' + (state.locale === "zh-CN" ? "文案已修改，需重新生成" : "Copy changed, regenerate") + '</div>'
        : "";
      var errNote = s.errorMessage
        ? '<div class="caption" style="color:#C24838;">' + esc(s.errorMessage) + '</div>'
        : "";
      var progressHtml = isGen
        ? '<div class="progress-track" role="progressbar" aria-valuenow="55" aria-valuemin="0" aria-valuemax="100" aria-label="' + (state.locale === "zh-CN" ? "生成进度" : "Progress") + '"><div class="progress-fill" style="width:55%;"></div></div>'
        : "";

      return (
        '<article class="shot-card' + (isFail ? " is-failed" : "") + (state.drawerShotId === s.id ? " is-selected" : "") + '" data-shot-card="' + esc(s.id) + '">' +
          '<div class="row-between">' +
            '<span class="caption" style="font-weight:600;color:#0F172A;">' + (state.locale === "zh-CN" ? "镜头 " + (idx + 1) + " · v" + s.currentVersion : "Shot " + (idx + 1) + " · v" + s.currentVersion) + '</span>' +
            statusBadge(s.status) +
          '</div>' +
          '<div class="shot-thumb ' + thumbCls + '">' +
            (isDone ? ICONS.film : (isFail || isRec ? ICONS.alert : ICONS.film)) +
            '<span class="shot-thumb-meta">' + s.durationSeconds + 's</span>' +
          '</div>' +
          progressHtml +
          '<p class="shot-vo" data-verbatim="true">' + esc(s.voiceoverText) + '</p>' +
          errNote +
          invNote +
          '<div class="shot-actions">' +
            '<button type="button" class="btn btn-secondary btn-sm" data-edit-shot="' + esc(s.id) + '">' + esc(t("editShot")) + '</button>' +
            ((isFail || isDone) && !isRec ? '<button type="button" class="btn ' + (isFail ? "btn-primary" : "btn-secondary") + ' btn-sm" data-regen-shot="' + esc(s.id) + '">' + ICONS.refresh + '<span>' + esc(t("regenerateShot")) + '</span></button>' : '') +
            '<button type="button" class="btn btn-secondary btn-sm" data-move-shot="' + esc(s.id) + '" data-dir="-1" ' + (idx === 0 ? "disabled" : "") + ' aria-label="' + esc(t("movePrev")) + '">←</button>' +
            '<button type="button" class="btn btn-secondary btn-sm" data-move-shot="' + esc(s.id) + '" data-dir="1" ' + (idx === state.shots.length - 1 ? "disabled" : "") + ' aria-label="' + esc(t("moveNext")) + '">→</button>' +
          '</div>' +
        '</article>'
      );
    }).join("");

    var finalSection = "";
    if (state.finalReady) {
      var curShotCap = state.shots[Math.min(state.shots.length - 1, Math.floor(state.playerSeconds / 3))];
      var capText = curShotCap ? curShotCap.captionText : "";
      finalSection =
        '<section class="card stack-lg" aria-labelledby="final-heading">' +
          '<div class="row-between">' +
            '<div class="row-wrap">' +
              '<h2 class="card-title" id="final-heading">' + (state.locale === "zh-CN" ? "成片预览与技术评审（13/13 通过）" : "Final video & Quality check (13/13 passed)") + '</h2>' +
              '<span class="badge badge-steel">' + ICONS.check + '<span>' + esc(t("savedInAssets")) + '</span></span>' +
            '</div>' +
            '<div class="row-wrap">' +
              '<button type="button" class="btn btn-primary btn-sm" id="btn-dl-video">' + ICONS.download + '<span>' + esc(t("downloadVideo")) + '</span></button>' +
              '<button type="button" class="btn btn-secondary btn-sm" id="btn-dl-bundle">' + esc(t("downloadBundle")) + '</button>' +
              '<button type="button" class="btn btn-secondary btn-sm" id="btn-open-delivery">' + esc(t("deliveryInfo")) + '</button>' +
              '<button type="button" class="btn btn-secondary btn-sm" id="btn-final-assets">' + esc(t("openAssets")) + '</button>' +
            '</div>' +
          '</div>' +
          '<div class="player-frame">' +
            '<div>' +
              '<div class="player-stage">' +
                '<div class="row-between"><span class="micro">9:16</span><span class="micro">' + String(state.playerSeconds).padStart(2, "0") + 's / 15s</span></div>' +
                '<button type="button" class="player-play-center" id="btn-player-toggle" aria-label="' + esc(state.playerPlaying ? t("pause") : t("play")) + '">' + (state.playerPlaying ? ICONS.pause : ICONS.play) + '</button>' +
                (state.captionsEnabled ? '<div class="player-stage-caption">' + esc(capText) + '</div>' : '<div></div>') +
              '</div>' +
              '<div class="player-controls">' +
                '<button type="button" class="btn btn-secondary btn-sm" id="btn-caption-toggle">' + esc(state.captionsEnabled ? t("captionsOn") : t("captionsOff")) + '</button>' +
                '<div style="flex:1;min-width:80px;"><div class="progress-track"><div class="progress-fill" style="width:' + Math.round((state.playerSeconds / 15) * 100) + '%;"></div></div></div>' +
              '</div>' +
            '</div>' +
            '<div class="stack-md">' +
              '<h3 class="section-title">' + (state.locale === "zh-CN" ? "13 项技术评审清单" : "13-item quality checklist") + '</h3>' +
              '<div class="checks-grid">' +
                M.reviewChecks.map(function (c) {
                  return '<div class="check-item"><span style="color:#396397;flex-shrink:0;">' + ICONS.check + '</span><div><div style="font-weight:600;color:#0F172A;">' + esc(state.locale === "zh-CN" ? c.labelZh : c.labelEn) + '</div>' + (state.locale === "zh-CN" ? '<div class="caption">' + esc(c.detailZh) + '</div>' : '') + '</div></div>';
                }).join("") +
              '</div>' +
            '</div>' +
          '</div>' +
        '</section>';
    }

    var drawerHtml = "";
    if (state.drawerShotId) {
      var shot = state.shots.find(function (x) { return x.id === state.drawerShotId; });
      if (shot) {
        var tr = M.metadata.transitions.find(function (x) { return x.value === shot.transitionType; }) || M.metadata.transitions[0];
        var trLabel = state.locale === "zh-CN" ? tr.labelZh : tr.labelEn;
        drawerHtml =
          '<div class="backdrop-mask" id="drawer-mask"></div>' +
          '<aside class="drawer-panel" role="dialog" aria-modal="true" aria-labelledby="drawer-title">' +
            '<div class="drawer-header">' +
              '<h2 class="card-title" id="drawer-title">' + (state.locale === "zh-CN" ? "镜头 " + shot.position + " 详情（v" + shot.currentVersion + "）" : "Shot " + shot.position + " details (v" + shot.currentVersion + ")") + '</h2>' +
              '<button type="button" class="btn btn-secondary btn-sm" id="btn-drawer-close" aria-label="' + esc(t("close")) + '">' + ICONS.close + '</button>' +
            '</div>' +
            '<div class="drawer-body">' +
              '<div><label class="field-label" for="edit-visual">' + (state.locale === "zh-CN" ? "画面描述" : "Visual prompt") + '</label><textarea class="text-area" id="edit-visual">' + esc(shot.visualPrompt) + '</textarea></div>' +
              '<div><label class="field-label" for="edit-vo">' + (state.locale === "zh-CN" ? "口播文案" : "Voiceover") + '</label><textarea class="text-area" id="edit-vo">' + esc(shot.voiceoverText) + '</textarea></div>' +
              '<div><label class="field-label" for="edit-cap">' + (state.locale === "zh-CN" ? "字幕文案" : "Captions") + '</label><input class="text-input" id="edit-cap" value="' + esc(shot.captionText) + '"></div>' +
              '<div class="row-between">' +
                '<span class="field-label" style="margin:0;">' + (state.locale === "zh-CN" ? "转场效果" : "Transition") + '</span>' +
                renderCustomSelectButton("drawer-tr-select", trLabel, shot.transitionType, state.locale === "zh-CN" ? "转场效果" : "Transition") +
              '</div>' +
              '<div class="surface-well stack-sm">' +
                '<div class="section-title">' + (state.locale === "zh-CN" ? "绑定卖点（可回跳核对）" : "Linked selling points") + '</div>' +
                shot.boundFactIds.map(function (fid) {
                  var f = getFact(fid);
                  if (!f) return "";
                  return '<div class="row-between"><span class="body-sm" data-verbatim="true">' + esc(f.claim) + '</span><button type="button" class="btn-link" data-jump-fact="' + esc(fid) + '">' + (state.locale === "zh-CN" ? "查看确认记录" : "View record") + '</button></div>';
                }).join("") +
              '</div>' +
              '<div class="stack-sm">' +
                '<div class="section-title">' + (state.locale === "zh-CN" ? "历史版本" : "Version history") + '</div>' +
                (shot.versions.length ? shot.versions.map(function (v) {
                  return '<div class="surface-well row-between"><span class="body-sm">v' + v.version + '</span>' + statusBadge(v.status) + '<span class="caption">' + v.credits + ' ' + esc(t("creditsUnit")) + '</span></div>';
                }).join("") : '<div class="caption">' + (state.locale === "zh-CN" ? "尚无历史生成版本" : "No previous versions") + '</div>') +
              '</div>' +
            '</div>' +
            '<div class="drawer-footer">' +
              '<button type="button" class="btn btn-danger btn-sm" id="btn-drawer-delete">' + esc(t("deleteShot")) + '</button>' +
              '<div class="row-wrap">' +
                '<button type="button" class="btn btn-secondary btn-sm" id="btn-drawer-regen">' + esc(t("regenerateShot")) + '（100 ' + esc(t("creditsUnit")) + ' ' + esc(t("provisional")) + '）</button>' +
                '<button type="button" class="btn btn-primary btn-sm" id="btn-drawer-save">' + esc(t("saveChanges")) + '</button>' +
              '</div>' +
            '</div>' +
          '</aside>';
      }
    }

    return (
      headerBar +
      noticeHtml +
      stateBanner +
      topBar +
      stepperHtml +
      '<section class="card stack-md" aria-labelledby="sb-heading">' +
        '<div class="row-between">' +
          '<h2 class="card-title" id="sb-heading">' + (state.locale === "zh-CN" ? "分镜条（可逐镜编辑、排序与重生成）" : "Storyboard (edit, reorder, or regenerate per shot)") + '</h2>' +
          '<button type="button" class="btn btn-secondary btn-sm" id="btn-add-shot">' + ICONS.create + '<span>' + esc(t("addShot")) + '</span></button>' +
        '</div>' +
        '<div class="storyboard-grid">' + cardsHtml + '</div>' +
      '</section>' +
      finalSection +
      drawerHtml
    );
  }

  /* ================= PAGE: ASSETS ================= */
  function viewAssets() {
    var filtered = M.assets.filter(function (a) {
      if (state.assetFilter !== "all" && a.assetKind !== state.assetFilter) return false;
      if (state.assetSearch && a.title.toLowerCase().indexOf(state.assetSearch.toLowerCase()) === -1) return false;
      return true;
    });
    var kindLabel = function (k) {
      var m = {
        final_video: state.locale === "zh-CN" ? "成片" : "Final video",
        clip: state.locale === "zh-CN" ? "片段" : "Clip",
        keyframe_image: state.locale === "zh-CN" ? "图片" : "Image",
        voiceover_audio: state.locale === "zh-CN" ? "配音" : "Voiceover"
      };
      return m[k] || k;
    };

    var assetDrawer = "";
    if (state.selectedAssetId) {
      var cur = M.assets.find(function (x) { return x.id === state.selectedAssetId; });
      if (cur) {
        assetDrawer =
          '<div class="backdrop-mask" id="asset-mask"></div>' +
          '<aside class="drawer-panel" role="dialog" aria-modal="true" aria-labelledby="asset-drawer-title">' +
            '<div class="drawer-header"><h2 class="card-title" id="asset-drawer-title">' + esc(cur.title) + '</h2><button type="button" class="btn btn-secondary btn-sm" id="btn-asset-close">' + ICONS.close + '</button></div>' +
            '<div class="drawer-body">' +
              '<div class="asset-thumb is-steel">' + (cur.assetKind === "voiceover_audio" ? ICONS.audio : ICONS.film) + '</div>' +
              '<div class="row-wrap"><span class="badge badge-steel">' + esc(kindLabel(cur.assetKind)) + '</span>' + (cur.durationSeconds ? '<span class="badge badge-neutral">' + cur.durationSeconds + 's</span>' : '') + '<span class="caption">' + cur.createdAt + '</span></div>' +
              '<div class="surface-well stack-sm"><div class="section-title">' + (state.locale === "zh-CN" ? "已知说明" : "Known limitations") + '</div>' + cur.knownUnknownsZh.map(function (u) { return '<div class="body-sm">' + esc(u) + '</div>'; }).join("") + '</div>' +
            '</div>' +
            '<div class="drawer-footer">' +
              '<button type="button" class="btn btn-secondary btn-sm" id="btn-asset-src">' + (state.locale === "zh-CN" ? "查看来源项目" : "Source project") + '</button>' +
              '<button type="button" class="btn btn-primary btn-sm" id="btn-asset-dl">' + esc(t("downloadVideo")) + '</button>' +
            '</div>' +
          '</aside>';
      }
    }

    return (
      '<div class="page-header"><h1 class="page-title">' + esc(t("assetsTitle")) + '</h1></div>' +
      '<div class="sticky-bar">' +
        '<div class="segment-track" role="tablist" aria-label="' + (state.locale === "zh-CN" ? "资产类型" : "Asset type") + '">' +
          ["all", "final_video", "clip", "keyframe_image", "voiceover_audio"].map(function (k) {
            var lbl = k === "all" ? (state.locale === "zh-CN" ? "全部" : "All") : kindLabel(k);
            return '<button type="button" role="tab" aria-selected="' + (state.assetFilter === k) + '" class="segment-btn' + (state.assetFilter === k ? " is-active" : "") + '" data-asset-kind="' + k + '">' + esc(lbl) + '</button>';
          }).join("") +
        '</div>' +
        '<input type="search" class="text-input" id="asset-search-input" style="width:220px;height:32px;font-size:12.5px;" value="' + esc(state.assetSearch) + '" placeholder="' + (state.locale === "zh-CN" ? "搜索资产名称" : "Search assets") + '" aria-label="' + (state.locale === "zh-CN" ? "搜索资产名称" : "Search assets") + '">' +
      '</div>' +
      '<div class="grid-projects">' +
        filtered.map(function (a) {
          return (
            '<article class="card card-compact stack-sm">' +
              '<div class="asset-thumb ' + (a.assetKind === "final_video" ? "is-steel" : "") + '">' + (a.assetKind === "voiceover_audio" ? ICONS.audio : ICONS.film) + '</div>' +
              '<div class="row-between"><h2 class="section-title">' + esc(a.title) + '</h2><span class="badge badge-neutral">' + esc(kindLabel(a.assetKind)) + '</span></div>' +
              '<div class="row-between caption"><span>' + a.createdAt + '</span><span>' + (a.durationSeconds ? a.durationSeconds + "s" : (a.aspectRatio || "")) + '</span></div>' +
              '<button type="button" class="btn btn-secondary btn-sm" data-open-asset="' + esc(a.id) + '">' + (state.locale === "zh-CN" ? "预览详情" : "Preview") + '</button>' +
            '</article>'
          );
        }).join("") +
      '</div>' +
      assetDrawer
    );
  }

  /* ================= PAGE: BILLING ================= */
  function viewBilling() {
    var monthOpts = [
      { value: "2026-12", label: "2026-12" },
      { value: "2026-11", label: "2026-11" }
    ];
    var filteredLedger = M.credits.ledger.filter(function (l) {
      if (state.billingEntryFilter !== "all" && l.entryType !== state.billingEntryFilter) return false;
      return true;
    });
    var entryBadge = function (et) {
      if (et === "settle") return '<span class="badge badge-steel">' + (state.locale === "zh-CN" ? "已结算" : "Settled") + '</span>';
      if (et === "release") return '<span class="badge badge-steel">' + (state.locale === "zh-CN" ? "已退回（未扣点）" : "Released") + '</span>';
      return '<span class="badge badge-neutral">' + (state.locale === "zh-CN" ? "预扣" : "Reserved") + '</span>';
    };

    return (
      '<div class="page-header">' +
        '<div class="page-header-meta">' +
          '<h1 class="page-title">' + esc(t("billingTitle")) + '</h1>' +
          '<p class="muted-on-white" style="margin:0;">' + esc(state.locale === "zh-CN" ? M.credits.unitNoteZh : M.credits.unitNoteEn) + '</p>' +
        '</div>' +
        renderCustomSelectButton("billing-month-select", state.billingMonth, state.billingMonth, state.locale === "zh-CN" ? "选择月份" : "Month") +
      '</div>' +
      '<div class="grid-3">' +
        '<div class="card stack-sm"><div class="muted-on-white">' + (state.locale === "zh-CN" ? "可用点数" : "Available credits") + '</div><div class="kpi-xl">' + state.creditsAvailable.toLocaleString() + '</div><div class="caption">1 点 = ¥0.1</div></div>' +
        '<div class="card stack-sm"><div class="muted-on-white">' + (state.locale === "zh-CN" ? "预扣中" : "Reserved") + '</div><div class="kpi-xl">' + (state.creditsReserved || M.credits.reserved) + '</div><div class="caption">' + (state.locale === "zh-CN" ? "失败自动退回，不扣点" : "Released on failure") + '</div></div>' +
        '<div class="card stack-sm"><div class="muted-on-white">' + (state.locale === "zh-CN" ? "等待对账冻结" : "Held for verification") + '</div><div class="kpi-xl">' + state.creditsReconciling + '</div><div class="caption">' + (state.locale === "zh-CN" ? "结果核实前冻结不重扣" : "Held until verified") + '</div></div>' +
      '</div>' +
      '<section class="card stack-md">' +
        '<div class="row-between"><h2 class="card-title">' + (state.locale === "zh-CN" ? "按类别用量分布（2026-12）" : "Usage breakdown (2026-12)") + '</h2><span class="badge badge-steel">' + esc(t("provisional")) + '</span></div>' +
        '<div class="stacked-bar" role="img" aria-label="' + (state.locale === "zh-CN" ? "用量占比" : "Usage share") + '">' +
          '<div class="stacked-seg-1" style="width:94%;"></div>' +
          '<div class="stacked-seg-2" style="width:4%;"></div>' +
          '<div class="stacked-seg-3" style="width:2%;"></div>' +
        '</div>' +
        '<div class="row-wrap">' +
          '<span class="mini-legend"><span class="legend-dot" style="background:#628BB8;"></span>' + (state.locale === "zh-CN" ? "镜头生成 500 点" : "Shot generation 500") + '</span>' +
          '<span class="mini-legend"><span class="legend-dot" style="background:#96B5D6;"></span>' + (state.locale === "zh-CN" ? "合成与配音字幕 20 点" : "Assembly & voiceover 20") + '</span>' +
          '<span class="mini-legend"><span class="legend-dot" style="background:#CBD5E1;"></span>' + (state.locale === "zh-CN" ? "其他 0 点" : "Other 0") + '</span>' +
        '</div>' +
      '</section>' +
      '<section class="card stack-md">' +
        '<div class="row-between">' +
          '<h2 class="card-title">' + (state.locale === "zh-CN" ? "账目明细" : "Credit ledger") + '</h2>' +
          '<div class="segment-track" role="tablist" aria-label="' + (state.locale === "zh-CN" ? "账目类型" : "Entry type") + '">' +
            ["all", "reserve", "settle", "release"].map(function (et) {
              var l = et === "all" ? (state.locale === "zh-CN" ? "全部" : "All") : (et === "reserve" ? (state.locale === "zh-CN" ? "预扣" : "Reserve") : (et === "settle" ? (state.locale === "zh-CN" ? "已结算" : "Settled") : (state.locale === "zh-CN" ? "已退回" : "Released")));
              return '<button type="button" role="tab" aria-selected="' + (state.billingEntryFilter === et) + '" class="segment-btn' + (state.billingEntryFilter === et ? " is-active" : "") + '" data-ledger-filter="' + et + '">' + esc(l) + '</button>';
            }).join("") +
          '</div>' +
        '</div>' +
        '<div class="table-wrap"><table class="data-table"><thead><tr>' +
          '<th scope="col">' + (state.locale === "zh-CN" ? "日期" : "Date") + '</th>' +
          '<th scope="col">' + (state.locale === "zh-CN" ? "项目" : "Project") + '</th>' +
          '<th scope="col">' + (state.locale === "zh-CN" ? "类型" : "Type") + '</th>' +
          '<th scope="col">' + (state.locale === "zh-CN" ? "说明" : "Description") + '</th>' +
          '<th scope="col" class="num-col">' + (state.locale === "zh-CN" ? "点数" : "Credits") + '</th>' +
        '</tr></thead><tbody>' +
          filteredLedger.map(function (l) {
            return '<tr><td>' + l.date + '</td><td>' + esc(l.projectTitle) + '</td><td>' + entryBadge(l.entryType) + '</td><td>' + esc(state.locale === "zh-CN" ? l.labelZh : l.labelEn) + '</td><td class="num-col">' + l.credits + '</td></tr>';
          }).join("") +
        '</tbody></table></div>' +
      '</section>'
    );
  }

  /* ================= PAGE: ACCOUNT ================= */
  function viewAccount() {
    var cur = getActiveTenant();
    return (
      '<div class="page-header"><h1 class="page-title">' + esc(t("accountTitle")) + '</h1></div>' +
      '<div class="grid-2">' +
        '<section class="card stack-md">' +
          '<h2 class="card-title">' + (state.locale === "zh-CN" ? "个人资料" : "Profile") + '</h2>' +
          '<div class="row-wrap"><div class="avatar-btn" aria-hidden="true">' + esc(M.session.initials) + '</div><div><div style="font-weight:600;color:#0F172A;">' + esc(M.session.displayName) + '</div><div class="muted-on-white">' + esc(M.session.emailMasked) + '</div></div></div>' +
          '<div class="caption">' + (state.locale === "zh-CN" ? "当前会话有效期至 " : "Session valid until ") + M.session.expiresDate + '</div>' +
        '</section>' +
        '<section class="card stack-md">' +
          '<h2 class="card-title">' + (state.locale === "zh-CN" ? "语言与安全" : "Language & security") + '</h2>' +
          '<div class="row-between"><span class="body-sm">' + (state.locale === "zh-CN" ? "界面语言" : "Language") + '</span>' +
            '<div class="segment-track" role="tablist" aria-label="' + (state.locale === "zh-CN" ? "界面语言" : "Language") + '">' +
              '<button type="button" role="tab" aria-selected="' + (state.locale === "zh-CN") + '" class="segment-btn' + (state.locale === "zh-CN" ? " is-active" : "") + '" data-set-lang="zh-CN">中文</button>' +
              '<button type="button" role="tab" aria-selected="' + (state.locale === "en-US") + '" class="segment-btn' + (state.locale === "en-US" ? " is-active" : "") + '" data-set-lang="en-US">English</button>' +
            '</div>' +
          '</div>' +
          '<div class="row-wrap"><button type="button" class="btn btn-danger btn-sm" id="btn-acc-logout">' + esc(t("logoutBtn")) + '</button></div>' +
        '</section>' +
      '</div>' +
      '<section class="card stack-md">' +
        '<h2 class="card-title">' + (state.locale === "zh-CN" ? "所属团队（当前：" + cur.name + "）" : "Workspaces (active: " + cur.name + ")") + '</h2>' +
        '<div class="stack-sm">' +
          M.session.tenants.map(function (tn) {
            var active = tn.id === state.tenantId;
            return '<div class="surface-well row-between"><div><div style="font-weight:600;color:#0F172A;">' + esc(tn.name) + '</div><div class="caption">' + (tn.kind === "organization" ? (state.locale === "zh-CN" ? "团队工作区 · 所有者" : "Team · Owner") : (state.locale === "zh-CN" ? "个人工作区 · 所有者" : "Personal · Owner")) + '</div></div>' + (active ? '<span class="badge badge-steel">' + ICONS.check + '<span>' + (state.locale === "zh-CN" ? "当前使用" : "Active") + '</span></span>' : '<button type="button" class="btn btn-secondary btn-sm" data-switch-tenant="' + esc(tn.id) + '">' + (state.locale === "zh-CN" ? "切换至此团队" : "Switch") + '</button>') + '</div>';
          }).join("") +
        '</div>' +
      '</section>'
    );
  }

  /* ================= MODALS & GLOBAL TASK TOAST ================= */
  function renderModals() {
    var root = document.getElementById("modal-root");
    if (!root) return;
    if (state.deliveryModalOpen) {
      var env = M.deliveryEnvelope;
      var unknowns = state.locale === "zh-CN" ? env.knownUnknownsZh : env.knownUnknownsEn;
      root.innerHTML =
        '<div class="modal-backdrop"><div class="modal-mask" id="modal-mask"></div>' +
        '<div class="modal-dialog" role="dialog" aria-modal="true" aria-labelledby="deliv-title">' +
          '<div class="row-between"><h2 class="card-title" id="deliv-title">' + esc(t("deliveryInfo")) + '</h2><button type="button" class="btn btn-secondary btn-sm" id="btn-modal-close">' + ICONS.close + '</button></div>' +
          '<div class="surface-well stack-sm">' +
            '<div class="row-between"><span class="body-sm">' + (state.locale === "zh-CN" ? "验收状态" : "Acceptance") + '</span><span class="badge badge-steel">' + ICONS.check + '<span>' + (state.locale === "zh-CN" ? "已通过" : "Accepted") + '</span></span></div>' +
            '<div class="row-between"><span class="body-sm">' + (state.locale === "zh-CN" ? "引用证据数" : "Evidence refs") + '</span><span class="body-sm">' + env.evidenceRefsCount + '</span></div>' +
            '<div class="row-between"><span class="body-sm">' + (state.locale === "zh-CN" ? "内容指纹" : "Fingerprint") + '</span><span class="caption">' + esc(env.contentHashPrefix) + '</span></div>' +
          '</div>' +
          '<div class="stack-sm"><div class="section-title">' + (state.locale === "zh-CN" ? "已知说明" : "Known limitations") + '</div>' + unknowns.map(function (u) { return '<div class="body-sm">' + esc(u) + '</div>'; }).join("") + '</div>' +
          '<div class="row-between"><span></span><button type="button" class="btn btn-primary btn-sm" id="btn-modal-ok">' + esc(t("close")) + '</button></div>' +
        '</div></div>';
      document.getElementById("modal-mask").onclick = closeModal;
      document.getElementById("btn-modal-close").onclick = closeModal;
      document.getElementById("btn-modal-ok").onclick = closeModal;
      document.getElementById("btn-modal-close").focus();
      return;
    }
    if (state.cancelModalOpen) {
      root.innerHTML =
        '<div class="modal-backdrop"><div class="modal-mask" id="modal-mask"></div>' +
        '<div class="modal-dialog" role="dialog" aria-modal="true" aria-labelledby="cancel-title">' +
          '<h2 class="card-title" id="cancel-title">' + (state.locale === "zh-CN" ? "确认取消本项目？" : "Cancel this project?") + '</h2>' +
          '<p class="body-sm" style="margin:0;">' + (state.locale === "zh-CN" ? "已完成的镜头会保留，未开始或取消的镜头预扣点数会自动退回；如存在结果不明的调用会进入等待对账。" : "Completed shots are kept and unused reserved credits are released automatically.") + '</p>' +
          '<div class="row-between"><button type="button" class="btn btn-secondary btn-sm" id="btn-cancel-no">' + (state.locale === "zh-CN" ? "继续保留" : "Keep running") + '</button><button type="button" class="btn btn-danger btn-sm" id="btn-cancel-yes">' + (state.locale === "zh-CN" ? "确认取消" : "Confirm cancel") + '</button></div>' +
        '</div></div>';
      document.getElementById("modal-mask").onclick = closeModal;
      document.getElementById("btn-cancel-no").onclick = closeModal;
      document.getElementById("btn-cancel-yes").onclick = function () {
        clearTimers();
        state.wsMode = "cancelled";
        state.projectStatus = "cancelled";
        state.activeJobCount = 0;
        state.cancelModalOpen = false;
        render();
      };
      document.getElementById("btn-cancel-no").focus();
      return;
    }
    root.innerHTML = "";
  }

  function closeModal() {
    state.deliveryModalOpen = false;
    state.cancelModalOpen = false;
    renderModals();
  }

  function renderToast() {
    var root = document.getElementById("toast-root");
    if (!root) return;
    if (state.route === "/login" || state.toastDismissed || state.activeJobCount === 0) {
      root.innerHTML = "";
      return;
    }
    var pct = Math.round((state.activeJobDone / state.activeJobTotal) * 100);
    root.innerHTML =
      '<div class="task-toast' + (state.activeJobRisk ? " is-risk" : "") + '" role="status">' +
        '<div class="row-between">' +
          '<strong style="font-size:12.5px;color:#0F172A;">' + (state.locale === "zh-CN" ? "后台任务进行中" : "Background task") + '</strong>' +
          '<button type="button" class="btn-link" id="toast-dismiss">' + esc(t("close")) + '</button>' +
        '</div>' +
        '<div class="caption">' + state.activeJobDone + '/' + state.activeJobTotal + (state.locale === "zh-CN" ? " 镜头完成 · 切换页面不会中断" : " shots ready · Safe to navigate away") + '</div>' +
        '<div class="progress-track"><div class="progress-fill' + (state.activeJobRisk ? " is-risk" : "") + '" style="width:' + pct + '%;"></div></div>' +
        '<button type="button" class="btn-link" id="toast-goto-ws">' + esc(t("backToWorkspace")) + '</button>' +
      '</div>';
    document.getElementById("toast-dismiss").onclick = function () { state.toastDismissed = true; renderToast(); };
    document.getElementById("toast-goto-ws").onclick = function () { navigate("/projects/demo-mug"); };
  }

  /* ================= SIMULATION ACTIONS ================= */
  function startGenerateAllSimulation() {
    clearTimers();
    state.wsMode = "generating";
    state.projectStatus = "running";
    state.creditsReserved = 500;
    state.creditsSettled = 0;
    state.creditsReleased = 0;
    state.finalReady = false;
    state.activeJobCount = 1;
    state.activeJobDone = 0;
    state.activeJobTotal = state.shots.length;
    state.activeJobRisk = false;
    state.toastDismissed = false;
    state.shots.forEach(function (s) {
      s.status = "generating";
      s.errorMessage = null;
    });
    render();

    var seq = [
      { delay: 450, shotIdx: 0, status: "succeeded" },
      { delay: 850, shotIdx: 1, status: "succeeded" },
      { delay: 1200, shotIdx: 2, status: "failed" },
      { delay: 1550, shotIdx: 3, status: "succeeded" },
      { delay: 1900, shotIdx: 4, status: "succeeded" }
    ];
    seq.forEach(function (step) {
      var tid = setTimeout(function () {
        var sh = state.shots[step.shotIdx];
        if (!sh) return;
        sh.status = step.status;
        if (step.status === "succeeded") {
          sh.creditsUsed = 100;
          state.creditsReserved = Math.max(0, state.creditsReserved - 100);
          state.creditsSettled += 100;
          state.activeJobDone += 1;
          sh.versions.unshift({ version: sh.currentVersion, status: "succeeded", credits: 100 });
        } else {
          sh.creditsUsed = 0;
          state.creditsReserved = Math.max(0, state.creditsReserved - 100);
          state.creditsReleased += 100;
          state.activeJobRisk = true;
          sh.errorMessage = state.locale === "zh-CN"
            ? "生成未成功，预扣 100 点已退回（未扣点）"
            : "Failed, 100 credits released";
          sh.versions.unshift({ version: sh.currentVersion, status: "failed", credits: 0 });
        }
        if (step.delay === 1900) {
          state.wsMode = "partial";
          state.projectStatus = "awaiting_gate";
          state.gates.keyframes = "approved";
          state.activeJobCount = 0;
        }
        render();
      }, step.delay);
      state.timers.push(tid);
    });
  }

  function regenerateShot(shotId) {
    var sh = state.shots.find(function (x) { return x.id === shotId; });
    if (!sh) return;
    sh.currentVersion += 1;
    sh.status = "generating";
    sh.errorMessage = null;
    sh.invalidatedDownstream = false;
    state.creditsReserved += 100;
    state.activeJobCount = 1;
    state.activeJobRisk = false;
    state.activeJobDone = state.shots.filter(function (x) { return x.status === "succeeded"; }).length;
    state.toastDismissed = false;
    state.drawerShotId = null;
    render();
    var tid = setTimeout(function () {
      sh.status = "succeeded";
      sh.creditsUsed = 100;
      state.creditsReserved = Math.max(0, state.creditsReserved - 100);
      state.creditsSettled += 100;
      sh.versions.unshift({ version: sh.currentVersion, status: "succeeded", credits: 100 });
      state.wsMode = "normal";
      state.activeJobCount = 0;
      state.gates.clips = "approved";
      state.noticeText = state.locale === "zh-CN"
        ? "镜头 " + sh.position + " 第 " + sh.currentVersion + " 版生成完成，其余镜头不受影响"
        : "Shot " + sh.position + " v" + sh.currentVersion + " completed";
      render();
    }, 800);
    state.timers.push(tid);
  }

  function applyWorkspaceDemoMode(mode) {
    clearTimers();
    state.wsMode = mode;
    state.activeJobCount = 0;
    state.noticeText = null;
    if (mode === "partial") {
      state.gates = { script: "approved", keyframes: "approved", clips: "pending", final: "pending" };
      state.projectStatus = "awaiting_gate";
      state.creditsReserved = 0;
      state.creditsSettled = 400;
      state.creditsReleased = 100;
      state.finalReady = false;
      state.shots.forEach(function (s, idx) {
        s.status = idx === 2 ? "failed" : "succeeded";
        s.errorMessage = idx === 2 ? (state.locale === "zh-CN" ? "生成未成功，预扣 100 点已退回（未扣点）" : "Failed, 100 credits released") : null;
      });
    } else if (mode === "generating") {
      state.gates = { script: "approved", keyframes: "pending", clips: "pending", final: "pending" };
      state.projectStatus = "running";
      state.creditsReserved = 300;
      state.creditsSettled = 200;
      state.creditsReleased = 0;
      state.finalReady = false;
      state.activeJobCount = 1;
      state.activeJobDone = 2;
      state.activeJobRisk = false;
      state.toastDismissed = false;
      state.shots.forEach(function (s, idx) {
        s.status = idx < 2 ? "succeeded" : "generating";
        s.errorMessage = null;
      });
    } else if (mode === "cancelled") {
      state.projectStatus = "cancelled";
      state.creditsReserved = 0;
      state.creditsSettled = 200;
      state.creditsReleased = 200;
      state.finalReady = false;
      state.shots.forEach(function (s, idx) {
        s.status = idx < 2 ? "succeeded" : (idx === 4 ? "reconciling" : "cancelled");
        s.errorMessage = null;
      });
    } else if (mode === "reconciling") {
      state.projectStatus = "reconciling";
      state.creditsReserved = 100;
      state.creditsSettled = 400;
      state.creditsReleased = 0;
      state.finalReady = false;
      state.shots.forEach(function (s, idx) {
        s.status = idx === 2 ? "reconciling" : "succeeded";
        s.errorMessage = idx === 2 ? (state.locale === "zh-CN" ? "结果核实前对应 100 点先冻结" : "100 credits held while verifying") : null;
      });
    } else if (mode === "normal") {
      state.gates = { script: "awaiting_decision", keyframes: "pending", clips: "pending", final: "pending" };
      state.projectStatus = "awaiting_gate";
      state.creditsReserved = 0;
      state.creditsSettled = 0;
      state.creditsReleased = 0;
      state.finalReady = false;
      state.shots = JSON.parse(JSON.stringify(M.initialShots));
    }
    render();
  }

  /* ================= RENDER & BIND ================= */
  function render() {
    var skipEl = document.getElementById("skip-link");
    if (skipEl) skipEl.textContent = t("skip");

    var isAuth = state.route === "/login";
    var bodyHtml = "";
    if (state.route === "/login") bodyHtml = viewLogin();
    else if (state.route === "/create") bodyHtml = viewCreate();
    else if (state.route === "/projects") bodyHtml = viewProjects();
    else if (state.route.indexOf("/projects/") === 0) bodyHtml = viewWorkspace();
    else if (state.route === "/products" || state.route.indexOf("/products/") === 0) bodyHtml = viewProducts();
    else if (state.route === "/assets") bodyHtml = viewAssets();
    else if (state.route === "/billing") bodyHtml = viewBilling();
    else if (state.route === "/account") bodyHtml = viewAccount();
    else bodyHtml = viewCreate();

    document.getElementById("app").innerHTML = renderShell(bodyHtml, isAuth);
    bindEvents();
    renderModals();
    renderToast();
  }

  function bindEvents() {
    var on = function (id, ev, fn) {
      var el = document.getElementById(id);
      if (el) el.addEventListener(ev, fn);
    };

    on("brand-rail-btn", "click", function () { navigate("/create"); });
    on("brand-top-btn", "click", function () { navigate("/create"); });
    on("avatar-rail-btn", "click", function () { openAccountMenu(this); });
    on("avatar-top-btn", "click", function () { openAccountMenu(this); });

    // Login
    on("btn-login-submit", "click", function () { navigate("/create"); });
    on("btn-login-lang", "click", function () {
      state.locale = state.locale === "zh-CN" ? "en-US" : "zh-CN";
      document.documentElement.lang = state.locale;
      render();
    });

    // Create
    document.querySelectorAll("[data-mode]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.intentMode = btn.getAttribute("data-mode");
        state.createError = null;
        render();
      });
    });
    document.querySelectorAll("[data-dur]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.duration = parseInt(btn.getAttribute("data-dur"), 10);
        render();
      });
    });
    on("create-url-input", "input", function () { state.productUrl = this.value; });
    on("create-idea-input", "input", function () { state.ideaText = this.value; });
    on("create-dropzone", "click", function () {
      if (state.uploadedFiles.length < 3) {
        state.uploadedFiles.push("mug-detail-" + (state.uploadedFiles.length + 1) + ".png");
        render();
      }
    });
    on("create-ar-select", "click", function () {
      var opts = M.metadata.aspectRatios.map(function (a) {
        return { value: a.value, label: state.locale === "zh-CN" ? a.labelZh : a.labelEn };
      });
      openCustomSelect(this, opts, state.aspectRatio, function (v) { state.aspectRatio = v; render(); }, t("aspectRatio"));
    });
    on("create-fast-mode", "click", function () { state.fastMode = !state.fastMode; render(); });
    on("fast-mode-info", "click", function () { openInfoTooltip(this, t("fastModeTip")); });
    on("btn-create-submit", "click", function () {
      if (state.intentMode === "product_url" && !state.productUrl.trim()) {
        state.createError = state.locale === "zh-CN" ? "请输入公开商品页面链接，当前未扣点" : "Please enter a product URL. No credits were charged";
        render();
        return;
      }
      if (state.intentMode === "idea_text" && !state.ideaText.trim()) {
        state.createError = state.locale === "zh-CN" ? "请输入商品亮点或场景想法，当前未扣点" : "Please enter an idea brief. No credits were charged";
        render();
        return;
      }
      state.createError = null;
      if (state.fastMode && confirmedFactsCount() > 0) {
        state.gates.script = "approved";
        navigate("/projects/demo-mug", { notice: state.locale === "zh-CN" ? "快速模式已启动：复用已确认卖点，正在后台生成镜头" : "Fast mode started using confirmed selling points" });
        startGenerateAllSimulation();
      } else {
        state.fromWorkspace = false;
        navigate("/products/demo-mug", { notice: state.fastMode ? (state.locale === "zh-CN" ? "暂无足够已确认卖点，已为您停在卖点核对页" : "Stopped at selling points review before fast generation") : (state.locale === "zh-CN" ? "已提取商品卖点，请勾选确认后进入分镜" : "Extracted selling points ready for review") });
      }
    });
    on("btn-view-all-projects", "click", function () { navigate("/projects"); });
    on("btn-open-recent", "click", function () { navigate("/projects/demo-mug"); });

    // Projects
    on("btn-new-video", "click", function () { navigate("/create"); });
    on("proj-status-select", "click", function () {
      var opts = [
        { value: "all", label: t("allStatus") },
        { value: "awaiting_gate", label: t("stAwaitingGate") },
        { value: "running", label: t("stGenerating") },
        { value: "completed", label: t("stCompleted") },
        { value: "failed", label: t("stFailed") },
        { value: "cancelled", label: t("stCancelled") }
      ];
      openCustomSelect(this, opts, state.projectStatusFilter, function (v) { state.projectStatusFilter = v; render(); }, t("allStatus"));
    });
    on("proj-search-input", "input", function () { state.projectSearch = this.value; render(); });
    on("proj-archived-cb", "click", function () { state.showArchived = !state.showArchived; render(); });
    on("btn-reset-proj-filter", "click", function () { state.projectStatusFilter = "all"; state.projectSearch = ""; render(); });
    document.querySelectorAll("[data-open-proj]").forEach(function (b) {
      b.addEventListener("click", function () { navigate("/projects/demo-mug"); });
    });

    // Products & Facts
    on("btn-back-ws", "click", function () { navigate("/projects/demo-mug"); });
    on("btn-facts-go-ws", "click", function () { navigate("/projects/demo-mug"); });
    on("cb-fact-all", "click", function () {
      var allSelected = state.facts.every(function (f) { return state.selectedFactIds.indexOf(f.id) !== -1; });
      state.selectedFactIds = allSelected ? [] : state.facts.map(function (f) { return f.id; });
      render();
    });
    document.querySelectorAll("[data-fact-cb]").forEach(function (cb) {
      cb.addEventListener("click", function () {
        var fid = cb.getAttribute("data-fact-cb");
        var idx = state.selectedFactIds.indexOf(fid);
        if (idx === -1) state.selectedFactIds.push(fid);
        else state.selectedFactIds.splice(idx, 1);
        render();
      });
    });
    document.querySelectorAll("[data-fact-act]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var fid = btn.getAttribute("data-fact-id");
        var st = btn.getAttribute("data-fact-act");
        var f = getFact(fid);
        if (f) f.status = st;
        state.noticeText = state.locale === "zh-CN" ? "卖点状态已更新" : "Selling point updated";
        render();
      });
    });
    ["confirmed", "locked", "rejected"].forEach(function (st) {
      var idMap = { confirmed: "btn-batch-confirm", locked: "btn-batch-lock", rejected: "btn-batch-reject" };
      on(idMap[st], "click", function () {
        state.selectedFactIds.forEach(function (fid) {
          var f = getFact(fid);
          if (f) f.status = st;
        });
        state.noticeText = state.locale === "zh-CN" ? "已批量更新 " + state.selectedFactIds.length + " 条卖点" : "Updated " + state.selectedFactIds.length + " selling points";
        render();
      });
    });

    // Workspace
    on("btn-ws-back", "click", function () { navigate("/projects"); });
    on("btn-ws-back-list", "click", function () { navigate("/projects"); });
    on("btn-ws-retry", "click", function () { applyWorkspaceDemoMode("normal"); });
    on("btn-empty-add-shot", "click", function () { applyWorkspaceDemoMode("normal"); });
    on("ws-mode-select", "click", function () {
      var opts = [
        { value: "normal", label: state.locale === "zh-CN" ? "正常流程" : "Normal flow" },
        { value: "loading", label: state.locale === "zh-CN" ? "加载中" : "Loading" },
        { value: "empty", label: state.locale === "zh-CN" ? "空状态" : "Empty" },
        { value: "error", label: state.locale === "zh-CN" ? "错误态" : "Error" },
        { value: "forbidden", label: state.locale === "zh-CN" ? "无权限 403" : "Forbidden 403" },
        { value: "partial", label: state.locale === "zh-CN" ? "部分失败" : "Partial failure" },
        { value: "generating", label: state.locale === "zh-CN" ? "生成中" : "Generating" },
        { value: "cancelled", label: state.locale === "zh-CN" ? "已取消" : "Cancelled" },
        { value: "reconciling", label: state.locale === "zh-CN" ? "等待对账" : "Reconciling" }
      ];
      openCustomSelect(this, opts, state.wsMode, function (v) { applyWorkspaceDemoMode(v); }, t("wsStateDemo"));
    });
    on("btn-approve-script", "click", function () {
      state.gates.script = "approved";
      state.projectStatus = "awaiting_gate";
      state.noticeText = state.locale === "zh-CN" ? "脚本已批准，现在可以点击“生成全部镜头”" : "Script approved. You can now generate all shots";
      render();
    });
    on("btn-generate-all", "click", startGenerateAllSimulation);
    on("btn-assemble", "click", function () {
      state.gates.final = "approved";
      state.projectStatus = "completed";
      state.creditsSettled += 20;
      state.finalReady = true;
      state.playerSeconds = 0;
      state.noticeText = state.locale === "zh-CN" ? "合成完成，13 项技术评审全部通过，成片已自动存入资产库" : "Assembly complete, 13/13 checks passed, saved to Assets";
      render();
    });
    on("btn-cancel-proj", "click", function () { state.cancelModalOpen = true; renderModals(); });
    on("btn-add-shot", "click", function () {
      var n = state.shots.length + 1;
      state.shots.push({
        id: "shot-" + Date.now(),
        position: n,
        visualPrompt: state.locale === "zh-CN" ? "杯盖密封防漏特写镜头" : "Close-up of leak-proof lid",
        voiceoverText: state.locale === "zh-CN" ? "密封设计，放包里不担心漏水。" : "Leak-proof seal for daily bags.",
        captionText: state.locale === "zh-CN" ? "密封防漏更安心" : "Leak-proof seal",
        durationSeconds: 3,
        transitionType: "fade",
        boundFactIds: ["fact-1"],
        status: "pending",
        currentVersion: 1,
        creditsUsed: 0,
        invalidatedDownstream: false,
        errorMessage: null,
        versions: []
      });
      render();
    });
    document.querySelectorAll("[data-edit-shot]").forEach(function (b) {
      b.addEventListener("click", function () {
        state.drawerShotId = b.getAttribute("data-edit-shot");
        render();
        var closeBtn = document.getElementById("btn-drawer-close");
        if (closeBtn) closeBtn.focus();
      });
    });
    document.querySelectorAll("[data-regen-shot]").forEach(function (b) {
      b.addEventListener("click", function () { regenerateShot(b.getAttribute("data-regen-shot")); });
    });
    document.querySelectorAll("[data-move-shot]").forEach(function (b) {
      b.addEventListener("click", function () {
        var sid = b.getAttribute("data-move-shot");
        var dir = parseInt(b.getAttribute("data-dir"), 10);
        var idx = state.shots.findIndex(function (x) { return x.id === sid; });
        var target = idx + dir;
        if (idx >= 0 && target >= 0 && target < state.shots.length) {
          var tmp = state.shots[idx];
          state.shots[idx] = state.shots[target];
          state.shots[target] = tmp;
          state.shots.forEach(function (x, i) { x.position = i + 1; });
          render();
        }
      });
    });

    // Shot drawer
    on("drawer-mask", "click", function () { state.drawerShotId = null; render(); });
    on("btn-drawer-close", "click", function () { state.drawerShotId = null; render(); });
    on("drawer-tr-select", "click", function () {
      var sh = state.shots.find(function (x) { return x.id === state.drawerShotId; });
      if (!sh) return;
      var opts = M.metadata.transitions.map(function (tr) {
        return { value: tr.value, label: state.locale === "zh-CN" ? tr.labelZh : tr.labelEn };
      });
      openCustomSelect(this, opts, sh.transitionType, function (v) { sh.transitionType = v; render(); }, "Transition");
    });
    document.querySelectorAll("[data-jump-fact]").forEach(function (b) {
      b.addEventListener("click", function () {
        var fid = b.getAttribute("data-jump-fact");
        state.fromWorkspace = true;
        state.drawerShotId = null;
        navigate("/products/demo-mug#fact-" + fid.replace("fact-", ""));
      });
    });
    on("btn-drawer-save", "click", function () {
      var sh = state.shots.find(function (x) { return x.id === state.drawerShotId; });
      if (!sh) return;
      var vis = document.getElementById("edit-visual");
      var vo = document.getElementById("edit-vo");
      var cap = document.getElementById("edit-cap");
      if (vis) sh.visualPrompt = vis.value;
      if (vo && vo.value !== sh.voiceoverText) {
        sh.voiceoverText = vo.value;
        if (sh.status === "succeeded") sh.invalidatedDownstream = true;
      }
      if (cap) sh.captionText = cap.value;
      state.drawerShotId = null;
      render();
    });
    on("btn-drawer-regen", "click", function () { regenerateShot(state.drawerShotId); });
    on("btn-drawer-delete", "click", function () {
      if (state.shots.length <= 1) return;
      state.shots = state.shots.filter(function (x) { return x.id !== state.drawerShotId; });
      state.shots.forEach(function (x, i) { x.position = i + 1; });
      state.drawerShotId = null;
      render();
    });

    // Final video controls
    on("btn-player-toggle", "click", function () {
      state.playerPlaying = !state.playerPlaying;
      if (state.playerPlaying) {
        state.playerSeconds = (state.playerSeconds + 3) % 15;
      }
      render();
    });
    on("btn-caption-toggle", "click", function () { state.captionsEnabled = !state.captionsEnabled; render(); });
    on("btn-open-delivery", "click", function () { state.deliveryModalOpen = true; renderModals(); });
    on("btn-final-assets", "click", function () { navigate("/assets"); });
    on("btn-dl-video", "click", function () {
      state.noticeText = state.locale === "zh-CN" ? "演示原型：已模拟触发成片下载（离线模式不联网）" : "Demo prototype: simulated video download";
      render();
    });
    on("btn-dl-bundle", "click", function () {
      state.noticeText = state.locale === "zh-CN" ? "演示原型：已模拟触发 .sagepack 交付包下载" : "Demo prototype: simulated .sagepack download";
      render();
    });

    // Assets
    document.querySelectorAll("[data-asset-kind]").forEach(function (b) {
      b.addEventListener("click", function () { state.assetFilter = b.getAttribute("data-asset-kind"); render(); });
    });
    on("asset-search-input", "input", function () { state.assetSearch = this.value; render(); });
    document.querySelectorAll("[data-open-asset]").forEach(function (b) {
      b.addEventListener("click", function () { state.selectedAssetId = b.getAttribute("data-open-asset"); render(); });
    });
    on("asset-mask", "click", function () { state.selectedAssetId = null; render(); });
    on("btn-asset-close", "click", function () { state.selectedAssetId = null; render(); });
    on("btn-asset-src", "click", function () { state.selectedAssetId = null; navigate("/projects/demo-mug"); });
    on("btn-asset-dl", "click", function () { state.selectedAssetId = null; render(); });

    // Billing
    on("billing-month-select", "click", function () {
      openCustomSelect(this, [{ value: "2026-12", label: "2026-12" }, { value: "2026-11", label: "2026-11" }], state.billingMonth, function (v) { state.billingMonth = v; render(); }, "Month");
    });
    document.querySelectorAll("[data-ledger-filter]").forEach(function (b) {
      b.addEventListener("click", function () { state.billingEntryFilter = b.getAttribute("data-ledger-filter"); render(); });
    });

    // Account
    document.querySelectorAll("[data-set-lang]").forEach(function (b) {
      b.addEventListener("click", function () {
        state.locale = b.getAttribute("data-set-lang");
        document.documentElement.lang = state.locale;
        render();
      });
    });
    document.querySelectorAll("[data-switch-tenant]").forEach(function (b) {
      b.addEventListener("click", function () { state.tenantId = b.getAttribute("data-switch-tenant"); render(); });
    });
    on("btn-acc-logout", "click", function () { navigate("/login"); });
  }

  document.addEventListener("click", function (e) {
    if (!e.target.closest("#popover-root") && !e.target.closest(".select-trigger") && !e.target.closest(".avatar-btn") && !e.target.closest(".info-dot")) {
      closeAllPopovers();
    }
  });

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      closeAllPopovers();
      if (state.deliveryModalOpen || state.cancelModalOpen) closeModal();
      else if (state.drawerShotId) { state.drawerShotId = null; render(); }
      else if (state.selectedAssetId) { state.selectedAssetId = null; render(); }
    }
  });

  window.addEventListener("hashchange", function () {
    var r = parseRouteFromHash();
    if (r !== state.route) {
      state.route = r;
      render();
    }
  });

  // Init
  state.route = parseRouteFromHash();
  window.__STUDIO_PROTO__ = { state: state, navigate: navigate, applyWorkspaceDemoMode: applyWorkspaceDemoMode };
  render();
})();
