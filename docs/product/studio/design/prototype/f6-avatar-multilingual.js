/* Interactive offline state controller for SV Studio F6 prototype. */
(function () {
  var data = window.__F6_DATA__;
  var state = {
    module: "talent",
    scene: "normal",
    locale: "zh-CN",
    shotKind: "avatar_talking_head",
    targetRegion: "US",
    targetLocale: "en-US",
    selectedAvatar: "av-1",
    selectedVoice: "vc-1",
    lipSync: true,
    deriveMode: "dub_only",
    disclosureCn: false,
    visibleBadge: true,
    optedOut: false,
    optOutDialogOpen: false,
    openDropdown: null,
    editingTransId: null,
    translations: data.translations.map(function (t) { return Object.assign({}, t); })
  };

  function tr(key) {
    return (data.copy[state.locale] && data.copy[state.locale][key]) || key;
  }

  function esc(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function sceneDefs() {
    if (state.module === "talent") {
      return [
        { id: "normal", label: state.locale === "zh-CN" ? "正常可用" : "Eligible assets" },
        { id: "empty", label: state.locale === "zh-CN" ? "地区无可用资产" : "Empty filtered list" },
        { id: "license_error", label: state.locale === "zh-CN" ? "授权过期拦截" : "License expired error" }
      ];
    }
    if (state.module === "translations") {
      return [
        { id: "normal", label: state.locale === "zh-CN" ? "待确认/已确认/驳回" : "Mixed review states" },
        { id: "prohibited", label: state.locale === "zh-CN" ? "命中禁用词拦截" : "Prohibited term blocked" }
      ];
    }
    if (state.module === "locales") {
      return [
        { id: "normal", label: state.locale === "zh-CN" ? "预估与部分失败" : "Estimate & partial fail" },
        { id: "unconfirmed", label: state.locale === "zh-CN" ? "译文未确认引导" : "Unconfirmed guide" }
      ];
    }
    return [
      { id: "normal", label: state.locale === "zh-CN" ? "CN 强制角标" : "CN mandatory badge" },
      { id: "non_cn", label: state.locale === "zh-CN" ? "非 CN 可确认关闭" : "Non-CN opt-out" },
      { id: "opted_out", label: state.locale === "zh-CN" ? "非 CN 已关闭" : "Non-CN opted out" }
    ];
  }

  function renderSelect(id, label, valueText, options, disabled) {
    var isOpen = state.openDropdown === id && !disabled;
    var optsHtml = isOpen
      ? '<div class="f6-select-popover" role="listbox" aria-label="' + esc(label) + '">' +
        options.map(function (opt) {
          var sel = opt.selected ? " is-selected" : "";
          return '<button type="button" role="option" aria-selected="' + (opt.selected ? "true" : "false") + '" class="f6-select-option' + sel + '" data-select-id="' + esc(id) + '" data-value="' + esc(opt.value) + '">' +
            '<span>' + esc(opt.label) + '</span>' +
            (opt.meta ? '<span class="f6-option-meta">' + esc(opt.meta) + '</span>' : '') +
            '</button>';
        }).join("") +
        '</div>'
      : "";
    return '<div class="f6-field">' +
      '<span class="f6-label">' + esc(label) + '</span>' +
      '<button type="button" role="combobox" aria-label="' + esc(label) + '" aria-expanded="' + (isOpen ? "true" : "false") + '" aria-haspopup="listbox" class="f6-select-trigger" data-toggle-select="' + esc(id) + '"' + (disabled ? " disabled" : "") + '>' +
      '<span>' + esc(valueText) + '</span>' +
      '<span aria-hidden="true">▾</span>' +
      '</button>' + optsHtml +
      '</div>';
  }

  function renderTalent() {
    var eligibleAvatars = state.scene === "empty" ? [] : data.avatars.filter(function (a) {
      return a.regions.indexOf(state.targetRegion) >= 0 && a.locales.indexOf(state.targetLocale) >= 0;
    });
    var eligibleVoices = state.scene === "empty" ? [] : data.voices.filter(function (v) {
      return v.regions.indexOf(state.targetRegion) >= 0 && v.locales.indexOf(state.targetLocale) >= 0;
    });
    var activeAvatar = eligibleAvatars.find(function (a) { return a.id === state.selectedAvatar; }) || eligibleAvatars[0];
    var activeVoice = eligibleVoices.find(function (v) { return v.id === state.selectedVoice; }) || eligibleVoices[0];
    var kindLabel = function (k) {
      if (k === "avatar_talking_head") return tr("shotAvatar");
      if (k === "product_holding_live") return tr("shotHolding");
      return tr("shotStandard");
    };

    var shotsHtml = data.shots.map(function (s, idx) {
      var badgeCls = s.kind === "standard_gen" ? "f6-badge-neutral" : "f6-badge-steel";
      return '<div class="f6-shot-card' + (idx === 0 ? " is-selected" : "") + '">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
        '<strong>#' + s.pos + ' ' + esc(s.title[state.locale]) + '</strong>' +
        '<span class="f6-badge ' + badgeCls + '">' + esc(kindLabel(s.kind)) + '</span>' +
        '</div>' +
        '<div class="f6-muted">' + s.duration + 's · ' + esc(s.locale) + ' · ' + esc(s.region) + '</div>' +
        '</div>';
    }).join("");

    var errBanner = state.scene === "license_error"
      ? '<div class="f6-alert f6-alert-risk" role="alert"><span>' + esc(tr("licenseExpiredErr")) + '</span><span class="f6-badge f6-badge-risk">TALENT_LICENSE_EXPIRED</span></div>'
      : "";

    var avatarBlock = eligibleAvatars.length > 0
      ? renderSelect("avatar", tr("avatarSelect"), activeAvatar.label, eligibleAvatars.map(function (a) {
          return {
            value: a.id,
            label: a.label,
            meta: tr("regions") + ": " + a.regions.join(", ") + " · " + tr("expires") + ": " + a.expires,
            selected: activeAvatar && a.id === activeAvatar.id
          };
        }), false)
      : '<div class="f6-field"><span class="f6-label">' + esc(tr("avatarSelect")) + '</span><div class="f6-well" role="status">' + esc(tr("emptyAvatarReason")) + '</div></div>';

    var voiceBlock = eligibleVoices.length > 0
      ? renderSelect("voice", tr("voiceSelect"), activeVoice.label, eligibleVoices.map(function (v) {
          return {
            value: v.id,
            label: v.label,
            meta: tr("regions") + ": " + v.regions.join(", ") + " · " + tr("expires") + ": " + v.expires,
            selected: activeVoice && v.id === activeVoice.id
          };
        }), false)
      : '<div class="f6-field"><span class="f6-label">' + esc(tr("voiceSelect")) + '</span><div class="f6-well" role="status">' + esc(tr("emptyVoiceReason")) + '</div></div>';

    return '<div class="f6-page-header"><div><h1 class="f6-page-title">' + esc(tr("talentTitle")) + '</h1>' +
      '<p class="f6-page-sub">' + esc(tr("talentSub")) + '</p></div></div>' +
      errBanner +
      '<div class="f6-card"><h2 class="f6-card-title">' + (state.locale === "zh-CN" ? "分镜列表" : "Storyboard shots") + '</h2>' +
      '<div class="f6-grid-3">' + shotsHtml + '</div></div>' +
      '<div class="f6-card"><h2 class="f6-card-title">' + (state.locale === "zh-CN" ? "镜头详情抽屉（数字人与音色）" : "Shot detail drawer (avatar & voice)") + '</h2>' +
      '<div class="f6-grid-3">' +
      renderSelect("shotKind", tr("shotType"), kindLabel(state.shotKind), [
        { value: "standard_gen", label: tr("shotStandard"), selected: state.shotKind === "standard_gen" },
        { value: "avatar_talking_head", label: tr("shotAvatar"), selected: state.shotKind === "avatar_talking_head" },
        { value: "product_holding_live", label: tr("shotHolding"), selected: state.shotKind === "product_holding_live" }
      ], false) +
      renderSelect("locale", tr("locale"), state.targetLocale, [
        { value: "zh-CN", label: "zh-CN", selected: state.targetLocale === "zh-CN" },
        { value: "en-US", label: "en-US", selected: state.targetLocale === "en-US" }
      ], false) +
      renderSelect("region", tr("targetRegion"), state.targetRegion, [
        { value: "CN", label: "CN", selected: state.targetRegion === "CN" },
        { value: "US", label: "US", selected: state.targetRegion === "US" },
        { value: "GLOBAL", label: "GLOBAL", selected: state.targetRegion === "GLOBAL" }
      ], false) +
      '</div>' +
      '<div class="f6-grid-2">' + avatarBlock + voiceBlock + '</div>' +
      '<label class="f6-checkbox-row" data-toggle-check="lipSync">' +
      '<button type="button" role="checkbox" id="f6-lipsync-check" aria-checked="' + (state.lipSync ? "true" : "false") + '" class="f6-checkbox">' + (state.lipSync ? "✓" : "") + '</button>' +
      '<span><strong>' + esc(tr("lipSync")) + '</strong><br /><span class="f6-muted">' + esc(tr("noPreviewNote")) + '</span></span>' +
      '</label>' +
      '<div class="f6-estimate-bar">' +
      '<div><span class="f6-muted">' + esc(tr("estimateLabel")) + '</span> <span class="f6-badge f6-badge-steel">' + esc(tr("provisional")) + '</span><br />' +
      '<span class="f6-estimate-value">300</span> <span class="f6-muted">' + esc(tr("creditsUnit")) + '</span></div>' +
      '<div class="f6-row-actions">' +
      '<button type="button" class="f6-btn-secondary">' + esc(tr("saveShot")) + '</button>' +
      '<button type="button" class="f6-btn-primary"' + (eligibleAvatars.length === 0 ? " disabled" : "") + '>' + esc(tr("genShot")) + '</button>' +
      '</div></div></div>';
  }

  function renderTranslations() {
    var pendingCount = state.translations.filter(function (t) { return t.status === "proposed"; }).length;
    var pendingBanner = pendingCount > 0
      ? '<div class="f6-alert f6-alert-steel" role="status"><span>' + esc(tr("pendingBannerPrefix") + " " + pendingCount + " " + tr("pendingBannerSuffix")) + '</span></div>'
      : "";
    var prohibitedBanner = state.scene === "prohibited"
      ? '<div class="f6-alert f6-alert-risk" role="alert"><div><strong>' + esc(tr("prohibitedTitle")) + '</strong><br />' + esc(tr("prohibitedBody")) + '</div><span class="f6-badge f6-badge-risk">TRANSLATION_MARKET_PROHIBITED</span></div>'
      : "";

    var statusBadge = function (st) {
      if (st === "confirmed") return '<span class="f6-badge f6-badge-steel">' + esc(tr("statusConfirmed")) + '</span>';
      if (st === "rejected") return '<span class="f6-badge f6-badge-risk">' + esc(tr("statusRejected")) + '</span>';
      if (st === "locked") return '<span class="f6-badge f6-badge-steel">' + esc(tr("statusLocked")) + '</span>';
      return '<span class="f6-badge f6-badge-neutral">' + esc(tr("statusProposed")) + '</span>';
    };
    var originLabel = function (orig) {
      if (orig === "human_edited") return tr("originHuman");
      if (orig === "human_entered") return tr("originEntered");
      return tr("originMachine");
    };

    var rowsHtml = state.translations.map(function (row) {
      var isEditing = state.editingTransId === row.id;
      var targetCell = isEditing
        ? '<textarea class="f6-textarea" id="f6-edit-' + esc(row.id) + '">' + esc(row.translated) + '</textarea>'
        : '<span>' + esc(row.translated) + '</span>';
      var actionCell = isEditing
        ? '<button type="button" class="f6-btn-primary" data-save-trans="' + esc(row.id) + '">' + esc(tr("btnSaveConfirm")) + '</button>' +
          '<button type="button" class="f6-btn-secondary" data-cancel-trans="1">' + esc(tr("btnCancel")) + '</button>'
        : row.status === "proposed"
          ? '<button type="button" class="f6-btn-secondary" data-edit-trans="' + esc(row.id) + '">' + esc(tr("btnEdit")) + '</button>' +
            '<button type="button" class="f6-btn-primary" data-confirm-trans="' + esc(row.id) + '">' + esc(tr("btnConfirm")) + '</button>' +
            '<button type="button" class="f6-btn-danger" data-reject-trans="' + esc(row.id) + '">' + esc(tr("btnReject")) + '</button>'
          : row.status === "confirmed"
            ? '<button type="button" class="f6-btn-secondary" data-edit-trans="' + esc(row.id) + '">' + esc(tr("btnEdit")) + '</button>' +
              '<button type="button" class="f6-btn-primary" data-lock-trans="' + esc(row.id) + '">' + esc(tr("btnLock")) + '</button>' +
              '<button type="button" class="f6-btn-danger" data-reject-trans="' + esc(row.id) + '">' + esc(tr("btnReject")) + '</button>'
            : row.status === "rejected"
              ? '<button type="button" class="f6-btn-secondary" data-edit-trans="' + esc(row.id) + '">' + esc(tr("btnEdit")) + '</button>' +
                '<button type="button" class="f6-btn-primary" data-confirm-trans="' + esc(row.id) + '">' + esc(tr("btnConfirm")) + '</button>'
              : '<span class="f6-muted">' + esc(tr("lockedReason")) + '</span>';
      return '<tr>' +
        '<td data-verbatim="true">' + esc(row.source) + '</td>' +
        '<td>' + targetCell + '</td>' +
        '<td><div style="display:flex;flex-direction:column;gap:4px;">' + statusBadge(row.status) + '<span class="f6-muted">' + esc(originLabel(row.origin)) + '</span></div></td>' +
        '<td><div class="f6-row-actions">' + actionCell + '</div></td>' +
        '</tr>';
    }).join("");

    return '<div class="f6-page-header"><div><h1 class="f6-page-title">' + esc(tr("transTitle")) + '</h1>' +
      '<p class="f6-page-sub">' + esc(tr("transSub")) + '</p></div>' +
      '<button type="button" class="f6-btn-primary">' + esc(tr("generateDraft")) + '</button></div>' +
      prohibitedBanner + pendingBanner +
      '<div class="f6-card"><div class="f6-table-wrap"><table class="f6-table">' +
      '<thead><tr><th>' + esc(tr("colSource")) + '</th><th>' + esc(tr("colTarget")) + '</th><th>' + esc(tr("colStatus")) + '</th><th>' + esc(tr("colAction")) + '</th></tr></thead>' +
      '<tbody>' + rowsHtml + '</tbody></table></div></div>';
  }

  function renderLocales() {
    var unconfirmedBanner = state.scene === "unconfirmed"
      ? '<div class="f6-alert f6-alert-risk" role="alert"><div><strong>' + esc(tr("unconfirmedTitle")) + '</strong><br />' + esc(tr("unconfirmedBody")) + '</div><button type="button" class="f6-btn-secondary" data-jump="translations">' + esc(tr("btnGoTrans")) + '</button></div>'
      : "";

    var childrenHtml = data.derivedChildren.map(function (c) {
      var badgeCls = c.status === "failed" ? "f6-badge-risk" : c.status === "completed" ? "f6-badge-steel" : "f6-badge-neutral";
      var stText = c.status === "failed" ? tr("statusFailed") : c.status === "completed" ? tr("statusCompleted") : tr("statusRunning");
      var modeText = c.mode === "dub_and_lipsync" ? tr("modeDubLipsync") : tr("modeDubOnly");
      var failureBlock = c.status === "failed"
        ? '<div class="f6-alert f6-alert-risk" role="alert"><span>' + esc(tr("failReasonExpired")) + '</span><div class="f6-row-actions"><button type="button" class="f6-btn-secondary">' + esc(tr("btnChangeVoice")) + '</button><button type="button" class="f6-btn-secondary">' + esc(tr("btnOpenChild")) + '</button></div></div>'
        : '';
      return '<div class="f6-shot-card" id="f6-child-' + esc(c.id) + '">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
        '<strong>' + esc(c.locale) + ' · ' + esc(c.region) + '</strong>' +
        '<span class="f6-badge ' + badgeCls + '">' + esc(stText) + '</span>' +
        '</div>' +
        '<div class="f6-muted">' + esc(modeText) + ' · ' + c.credits + ' ' + esc(tr("creditsUnit")) + ' (' + esc(tr("provisional")) + ')</div>' +
        '<div class="f6-progress-track"><div class="f6-progress-fill" style="width:' + c.progress + '%;"></div></div>' +
        failureBlock +
        (c.status === "completed"
          ? '<div class="f6-row-actions"><button type="button" class="f6-btn-secondary">' + esc(tr("btnPreview")) + '</button><button type="button" class="f6-btn-primary">' + esc(tr("btnDownload")) + '</button></div>'
          : '') +
        '</div>';
    }).join("");

    var deriveIsCn = state.targetRegion === "CN";
    var deriveChecked = deriveIsCn ? true : !state.optedOut;
    var eligibleVoicesD = data.voices.filter(function (v) {
      return v.regions.indexOf(state.targetRegion) >= 0 || state.targetRegion === "GLOBAL";
    });
    var activeVoiceD = eligibleVoicesD[0] || data.voices[0];
    var eligibleAvatarsD = data.avatars.filter(function (a) {
      return a.regions.indexOf(state.targetRegion) >= 0 || state.targetRegion === "GLOBAL";
    });
    var activeAvatarD = eligibleAvatarsD[0] || data.avatars[0];

    return '<div class="f6-page-header"><div><h1 class="f6-page-title">' + esc(tr("deriveTitle")) + '</h1>' +
      '<p class="f6-page-sub">' + esc(tr("deriveSub")) + '</p></div></div>' +
      unconfirmedBanner +
      '<div class="f6-card">' +
      '<div class="f6-grid-3">' +
      renderSelect("deriveLocale", tr("locale"), "en-US", [{ value: "en-US", label: "en-US", selected: true }], false) +
      renderSelect("deriveRegion", tr("targetRegion"), state.targetRegion, [
        { value: "US", label: "US", selected: state.targetRegion === "US" },
        { value: "CN", label: "CN", selected: state.targetRegion === "CN" },
        { value: "GLOBAL", label: "GLOBAL", selected: state.targetRegion === "GLOBAL" }
      ], false) +
      '<div class="f6-field"><span class="f6-label">' + esc(tr("deriveMode")) + '</span>' +
      '<div class="f6-segment" role="group" aria-label="' + esc(tr("deriveMode")) + '">' +
      '<button type="button" class="f6-seg-btn' + (state.deriveMode === "dub_only" ? " is-active" : "") + '" data-mode="dub_only">' + esc(tr("modeDubOnly")) + '</button>' +
      '<button type="button" class="f6-seg-btn' + (state.deriveMode === "dub_and_lipsync" ? " is-active" : "") + '" data-mode="dub_and_lipsync">' + esc(tr("modeDubLipsync")) + '</button>' +
      '</div></div></div>' +
      '<div class="f6-grid-2">' +
      renderSelect("deriveVoice", tr("voiceSelect") + " (" + tr("voiceRequiredHint") + ")", activeVoiceD.label, eligibleVoicesD.map(function (v) {
        return { value: v.id, label: v.label, meta: tr("regions") + ": " + v.regions.join(", ") + " · " + tr("expires") + ": " + v.expires, selected: v.id === activeVoiceD.id };
      }), false) +
      renderSelect("deriveAvatar", tr("avatarSelect") + (state.deriveMode === "dub_and_lipsync" ? " (" + tr("avatarRequiredHint") + ")" : ""), activeAvatarD.label, eligibleAvatarsD.map(function (a) {
        return { value: a.id, label: a.label, meta: tr("regions") + ": " + a.regions.join(", ") + " · " + tr("expires") + ": " + a.expires, selected: a.id === activeAvatarD.id };
      }), false) +
      '</div>' +
      '<label class="f6-checkbox-row' + (deriveIsCn ? " is-disabled" : "") + '" data-toggle-derive-disclosure="1">' +
      '<button type="button" role="checkbox" id="f6-derive-disclosure-check" aria-checked="' + (deriveChecked ? "true" : "false") + '" aria-disabled="' + (deriveIsCn ? "true" : "false") + '" class="f6-checkbox">' + (deriveChecked ? "✓" : "") + '</button>' +
      '<span><strong>' + esc(tr("visibleBadgeLabel")) + '</strong><br /><span class="f6-muted">' + esc(deriveIsCn ? tr("cnMandatoryNote") : tr("nonCnDefaultNote")) + '</span></span>' +
      '</label>' +
      '<div class="f6-estimate-bar">' +
      '<div><span class="f6-muted">' + esc(tr("estimateLabel")) + '</span> <span class="f6-badge f6-badge-steel">' + esc(tr("provisional")) + '</span><br />' +
      '<span class="f6-estimate-value">120</span> <span class="f6-muted">' + esc(tr("creditsUnit")) + '</span></div>' +
      '<div class="f6-row-actions">' +
      '<button type="button" class="f6-btn-secondary">' + esc(tr("btnEstimate")) + '</button>' +
      '<button type="button" class="f6-btn-primary">' + esc(tr("btnDerive")) + '</button>' +
      '</div></div></div>' +
      '<div class="f6-card">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">' +
      '<h2 class="f6-card-title">' + esc(tr("derivedListTitle")) + '</h2>' +
      '<button type="button" class="f6-badge f6-badge-risk" data-jump-failed="f6-child-c-2" style="cursor:pointer;">' + esc(tr("partialSummary") + " · " + tr("partialJump")) + '</button></div>' +
      '<p class="f6-muted" style="margin:0;">' + esc(tr("pollNote")) + '</p>' +
      '<div class="f6-grid-2">' + childrenHtml + '</div></div>';
  }

  function renderDisclosure() {
    var isCn = state.scene === "normal";
    var isOptedOut = state.scene === "opted_out" || state.optedOut;
    var checked = isCn ? true : !isOptedOut;
    var disabled = isCn;
    var badgeText = isCn ? "AI 生成" : "AI-generated";
    var statusBadge = isCn
      ? '<span class="f6-badge f6-badge-steel">' + esc(tr("badgeMandatoryLabel") + " · " + badgeText) + '</span>'
      : checked
        ? '<span class="f6-badge f6-badge-steel">' + esc(tr("badgeActiveLabel") + " · " + badgeText) + '</span>'
        : '<span class="f6-badge f6-badge-risk">' + esc(tr("badgeOffLabel")) + '</span>';

    return '<div class="f6-page-header"><div><h1 class="f6-page-title">' + esc(tr("disclosureTitle")) + '</h1>' +
      '<p class="f6-page-sub">' + esc(tr("disclosureSub")) + '</p></div></div>' +
      '<div class="f6-card">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">' +
      '<h2 class="f6-card-title">' + esc(tr("targetRegion")) + ': ' + (isCn ? "CN" : "US") + '</h2>' +
      statusBadge + '</div>' +
      '<label class="f6-checkbox-row' + (disabled ? " is-disabled" : "") + '" data-toggle-disclosure="1">' +
      '<button type="button" role="checkbox" id="f6-disclosure-check" aria-checked="' + (checked ? "true" : "false") + '" aria-disabled="' + (disabled ? "true" : "false") + '" class="f6-checkbox">' + (checked ? "✓" : "") + '</button>' +
      '<span><strong>' + esc(tr("visibleBadgeLabel")) + '</strong><br /><span class="f6-muted">' + esc(isCn ? tr("cnMandatoryNote") : tr("nonCnDefaultNote")) + '</span></span>' +
      '</label>' +
      '<div class="f6-well">' + esc(tr("implicitAlwaysNote")) + '</div>' +
      '<p class="f6-muted" style="margin:0;">' + esc(tr("nextAssemblyNote")) + '</p>' +
      '</div>';
  }

  function renderDialog() {
    var root = document.getElementById("f6-dialog-root");
    if (!state.optOutDialogOpen) {
      root.innerHTML = "";
      return;
    }
    root.innerHTML = '<div class="f6-dialog-backdrop" role="presentation">' +
      '<div class="f6-dialog" role="dialog" aria-modal="true" aria-labelledby="f6-optout-title">' +
      '<h2 class="f6-card-title" id="f6-optout-title">' + esc(tr("optOutModalTitle")) + '</h2>' +
      '<p style="margin:0;">' + esc(tr("optOutModalBody")) + '</p>' +
      '<div class="f6-row-actions" style="justify-content:flex-end;">' +
      '<button type="button" class="f6-btn-secondary" id="f6-optout-cancel">' + esc(tr("optOutCancel")) + '</button>' +
      '<button type="button" class="f6-btn-danger" id="f6-optout-confirm">' + esc(tr("optOutConfirm")) + '</button>' +
      '</div></div></div>';
  }

  function render() {
    document.documentElement.lang = state.locale;
    document.querySelectorAll("[data-i18n]").forEach(function (el) {
      el.textContent = tr(el.getAttribute("data-i18n"));
    });
    document.querySelectorAll("[data-nav]").forEach(function (btn) {
      if (btn.getAttribute("data-nav") === state.module) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    });
    document.querySelectorAll("[data-lang]").forEach(function (btn) {
      btn.classList.toggle("is-active", btn.getAttribute("data-lang") === state.locale);
    });

    var scenes = sceneDefs();
    var sceneList = document.getElementById("f6-scene-list");
    sceneList.innerHTML = scenes.map(function (sc) {
      return '<button type="button" class="f6-scene-chip' + (state.scene === sc.id ? " is-active" : "") + '" data-scene="' + sc.id + '">' + esc(sc.label) + '</button>';
    }).join("");

    var main = document.getElementById("main-content");
    if (state.module === "talent") main.innerHTML = renderTalent();
    else if (state.module === "translations") main.innerHTML = renderTranslations();
    else if (state.module === "locales") main.innerHTML = renderLocales();
    else main.innerHTML = renderDisclosure();

    renderDialog();
  }

  document.addEventListener("click", function (ev) {
    var target = ev.target;
    var navBtn = target.closest("[data-nav]");
    if (navBtn) {
      state.module = navBtn.getAttribute("data-nav");
      state.scene = "normal";
      state.openDropdown = null;
      state.optedOut = false;
      state.optOutDialogOpen = false;
      render();
      return;
    }
    var langBtn = target.closest("[data-lang]");
    if (langBtn) {
      state.locale = langBtn.getAttribute("data-lang");
      render();
      return;
    }
    var sceneBtn = target.closest("[data-scene]");
    if (sceneBtn) {
      state.scene = sceneBtn.getAttribute("data-scene");
      state.optedOut = state.scene === "opted_out";
      state.optOutDialogOpen = false;
      render();
      return;
    }
    var jumpBtn = target.closest("[data-jump]");
    if (jumpBtn) {
      state.module = jumpBtn.getAttribute("data-jump");
      state.scene = "normal";
      render();
      return;
    }
    var toggleSel = target.closest("[data-toggle-select]");
    if (toggleSel) {
      var sid = toggleSel.getAttribute("data-toggle-select");
      state.openDropdown = state.openDropdown === sid ? null : sid;
      render();
      return;
    }
    var optBtn = target.closest("[data-select-id]");
    if (optBtn) {
      var id = optBtn.getAttribute("data-select-id");
      var val = optBtn.getAttribute("data-value");
      if (id === "shotKind") state.shotKind = val;
      if (id === "locale") state.targetLocale = val;
      if (id === "region" || id === "deriveRegion") state.targetRegion = val;
      if (id === "avatar") state.selectedAvatar = val;
      if (id === "voice") state.selectedVoice = val;
      state.openDropdown = null;
      render();
      return;
    }
    var modeBtn = target.closest("[data-mode]");
    if (modeBtn) {
      state.deriveMode = modeBtn.getAttribute("data-mode");
      render();
      return;
    }
    if (target.closest("[data-toggle-check='lipSync']")) {
      state.lipSync = !state.lipSync;
      render();
      return;
    }
    if (target.closest("[data-toggle-disclosure]") || target.closest("[data-toggle-derive-disclosure]")) {
      if (state.module === "disclosure" && state.scene === "normal") return;
      if (state.module === "locales" && state.targetRegion === "CN") return;
      if (!state.optedOut && state.scene !== "opted_out") {
        state.optOutDialogOpen = true;
      } else {
        state.optedOut = false;
        if (state.module === "disclosure") state.scene = "non_cn";
      }
      render();
      return;
    }
    var lockBtn = target.closest("[data-lock-trans]");
    if (lockBtn) {
      var lid = lockBtn.getAttribute("data-lock-trans");
      var li = state.translations.find(function (t) { return t.id === lid; });
      if (li && li.status === "confirmed") li.status = "locked";
      render();
      return;
    }
    var failJump = target.closest("[data-jump-failed]");
    if (failJump) {
      var fEl = document.getElementById(failJump.getAttribute("data-jump-failed"));
      if (fEl && typeof fEl.scrollIntoView === "function") fEl.scrollIntoView({ behavior: "smooth" });
      return;
    }
    if (target.id === "f6-optout-cancel") {
      state.optOutDialogOpen = false;
      render();
      return;
    }
    if (target.id === "f6-optout-confirm") {
      state.optOutDialogOpen = false;
      state.optedOut = true;
      state.scene = "opted_out";
      render();
      return;
    }
    var editBtn = target.closest("[data-edit-trans]");
    if (editBtn) {
      state.editingTransId = editBtn.getAttribute("data-edit-trans");
      render();
      return;
    }
    if (target.closest("[data-cancel-trans]")) {
      state.editingTransId = null;
      render();
      return;
    }
    var saveBtn = target.closest("[data-save-trans]");
    if (saveBtn) {
      var sid2 = saveBtn.getAttribute("data-save-trans");
      var ta = document.getElementById("f6-edit-" + sid2);
      var item = state.translations.find(function (t) { return t.id === sid2; });
      if (item && ta && ta.value.trim()) {
        item.translated = ta.value.trim();
        item.status = "confirmed";
        item.origin = "human_edited";
      }
      state.editingTransId = null;
      render();
      return;
    }
    var confBtn = target.closest("[data-confirm-trans]");
    if (confBtn) {
      var cid = confBtn.getAttribute("data-confirm-trans");
      var ci = state.translations.find(function (t) { return t.id === cid; });
      if (ci) ci.status = "confirmed";
      render();
      return;
    }
    var rejBtn = target.closest("[data-reject-trans]");
    if (rejBtn) {
      var rid = rejBtn.getAttribute("data-reject-trans");
      var ri = state.translations.find(function (t) { return t.id === rid; });
      if (ri) ri.status = "rejected";
      render();
      return;
    }
  });

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") {
      if (state.optOutDialogOpen) {
        state.optOutDialogOpen = false;
        render();
      } else if (state.openDropdown) {
        state.openDropdown = null;
        render();
      }
    }
  });

  window.__F6_PROTO__ = { state: state, render: render };
  render();
})();
