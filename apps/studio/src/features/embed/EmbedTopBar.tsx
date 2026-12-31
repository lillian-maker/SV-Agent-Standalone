import { Globe, Info, Send } from "lucide-react";
import { useId, useState } from "react";

import type { EmbedContextPointers } from "../../app/useEmbed";
import { NeutralBadge } from "../../components/ui/Badge";
import { PrimaryButton, SecondaryButton } from "../../components/ui/Button";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { StickyBar } from "../../components/ui/StickyBar";
import { SurfaceWell } from "../../components/ui/SurfaceWell";
import { useI18n } from "../../i18n/useI18n";
import { formatVisibleContextParts } from "./embedBridge";
import type { EmbedMessages } from "./messages";

export interface EmbedTopBarProps {
  messages: EmbedMessages;
  contextPointers: EmbedContextPointers | null;
  canReturn: boolean;
  isReturning: boolean;
  onReturn: () => void;
}

export function EmbedTopBar({
  messages,
  contextPointers,
  canReturn,
  isReturning,
  onReturn,
}: EmbedTopBarProps) {
  const { t, locale, setLocale } = useI18n();
  const [contextOpen, setContextOpen] = useState(false);
  const disabledHintId = useId();
  const visibleParts = formatVisibleContextParts(contextPointers);
  const summaryText =
    visibleParts.length > 0
      ? visibleParts.join(t("common.listSeparator"))
      : messages.sourceMatterEmpty;

  return (
    <>
      <StickyBar data-testid="embed-topbar" className="rounded-none border-x-0 border-t-0">
        <div className="flex min-w-0 flex-wrap items-center gap-sm">
          <NeutralBadge data-testid="embed-mode-badge">
            {t("common.embedModeLabel")}
          </NeutralBadge>
          <span className="truncate text-label-sm text-on-surface-body" data-testid="embed-source-summary">
            {messages.sourceMatterPrefix}
            {t("common.listSeparator")}
            {summaryText}
          </span>
          {contextPointers ? (
            <SecondaryButton
              size="sm"
              data-testid="embed-view-context-btn"
              onClick={() => setContextOpen(true)}
            >
              <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{messages.viewContextButton}</span>
            </SecondaryButton>
          ) : null}
        </div>

        <div className="flex shrink-0 items-center gap-sm">
          <SecondaryButton
            size="sm"
            data-testid="embed-locale-toggle"
            onClick={() => setLocale(locale === "zh-CN" ? "en-US" : "zh-CN")}
          >
            <Globe className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{locale === "zh-CN" ? t("common.localeEn") : t("common.localeZh")}</span>
          </SecondaryButton>

          <PrimaryButton
            size="sm"
            data-testid="embed-return-btn"
            disabled={!canReturn || isReturning}
            aria-describedby={!canReturn ? disabledHintId : undefined}
            onClick={onReturn}
          >
            <Send className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              {isReturning ? messages.returningButton : messages.returnToHostButton}
            </span>
          </PrimaryButton>
          {!canReturn ? (
            <span id={disabledHintId} className="sr-only">
              {messages.returnDisabledHint}
            </span>
          ) : null}
        </div>
      </StickyBar>

      <ConfirmDialog
        open={contextOpen}
        onOpenChange={setContextOpen}
        title={messages.contextDialogTitle}
        description={messages.contextDialogDescription}
        confirmLabel={t("common.close")}
        cancelLabel={t("common.close")}
        onConfirm={() => setContextOpen(false)}
      >
        <SurfaceWell className="flex flex-col gap-sm">
          <p className="m-0 text-body-sm text-on-surface-body">
            {messages.contextDialogReadOnlyNote}
          </p>
          <dl className="m-0 grid grid-cols-1 gap-xs text-body-sm">
            <div className="flex items-center justify-between gap-sm">
              <dt className="text-on-surface-body">{messages.contextFieldMatter}</dt>
              <dd className="m-0 font-medium text-on-surface tabular-nums">
                {contextPointers?.matter_id ?? messages.contextFieldEmpty}
              </dd>
            </div>
            <div className="flex items-center justify-between gap-sm">
              <dt className="text-on-surface-body">{messages.contextFieldCase}</dt>
              <dd className="m-0 font-medium text-on-surface tabular-nums">
                {contextPointers?.case_id ?? messages.contextFieldEmpty}
              </dd>
            </div>
            <div className="flex items-center justify-between gap-sm">
              <dt className="text-on-surface-body">{messages.contextFieldScope}</dt>
              <dd className="m-0 font-medium text-on-surface tabular-nums">
                {contextPointers?.scope_id ?? messages.contextFieldEmpty}
              </dd>
            </div>
            <div className="flex items-center justify-between gap-sm">
              <dt className="text-on-surface-body">{messages.contextFieldMetricVersion}</dt>
              <dd className="m-0 font-medium text-on-surface tabular-nums">
                {contextPointers?.metric_version ?? messages.contextFieldEmpty}
              </dd>
            </div>
            <div className="flex items-center justify-between gap-sm">
              <dt className="text-on-surface-body">{messages.contextFieldTenantStatus}</dt>
              <dd className="m-0 font-medium text-primary">
                {contextPointers?.tenant_id
                  ? messages.contextTenantAligned
                  : messages.contextTenantNotBound}
              </dd>
            </div>
          </dl>
        </SurfaceWell>
      </ConfirmDialog>
    </>
  );
}
