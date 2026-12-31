import {
  AlertCircle,
  ExternalLink,
  History,
  RefreshCw,
  Trash2,
  X,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { ApiProblem } from "../../../../api/http";
import { PrimaryButton, SecondaryButton } from "../../../../components/ui/Button";
import { CustomSelect } from "../../../../components/ui/CustomSelect";
import { StatusBadge } from "../../../../components/ui/StatusBadge";
import { SurfaceWell } from "../../../../components/ui/SurfaceWell";
import { Textarea, TextInput } from "../../../../components/ui/TextField";
import { useI18n } from "../../../../i18n/useI18n";
import { cn } from "../../../../lib/utils";
import { workspaceApi } from "../../shared/api";
import { projectQueryKeys } from "../../shared/queryKeys";
import {
  classifyWorkspaceFailure,
  formatCredits,
  getEditInvalidationWarning,
  getShotStatusVariant,
  isFactConfirmed,
  sanitizeSellerText,
} from "../../shared/statusMap";
import { localizeTransitionLabel } from "../../../shared/backendI18n";
import { formatCreditsUnit, localeColon } from "../../../shared/pluralize";
import type {
  ShotDraftValues,
  ShotOutput,
  ShotUpdateRequest,
  StudioMetadataOutput,
  TransitionType,
} from "../../shared/types";
import { interpolate, useWorkspaceMessages, type WorkspaceMessages } from "../workspaceMessages";
import { AuthorizedWorkspacePlayer } from "./AuthorizedWorkspacePlayer";
import { isB9ErrorCode, mapB9Error } from "../../../talent/errorMap";
import type { ShotB9Fields } from "../../../talent/w4Fix2Compat";

const LazyShotTalentSection = lazy(() => import("../../../talent/components/ShotTalentSection"));
const LazyShotKindBadge = lazy(() => import("../../../talent/components/ShotKindBadge"));

function factStatusLabel(status: string, m: WorkspaceMessages): string {
  switch (status) {
    case "confirmed":
      return m.statusFactConfirmed;
    case "locked":
      return m.statusFactLocked;
    case "rejected":
      return m.statusFactRejected;
    default:
      return m.statusFactProposed;
  }
}

function versionStatusLabel(status: string, m: WorkspaceMessages): string {
  switch (status) {
    case "succeeded":
    case "completed":
      return m.statusSucceeded;
    case "failed":
      return m.statusFailed;
    case "generating":
      return m.statusGenerating;
    case "queued":
      return m.statusQueued;
    case "reconciling":
      return m.statusReconciling;
    case "cancelled":
      return m.statusCancelled;
    default:
      return m.statusPending;
  }
}

const DEFAULT_TRANSITIONS: Array<{ key: TransitionType; label: string }> = [
  { key: "none", label: "none" },
  { key: "fade", label: "fade" },
  { key: "dissolve", label: "dissolve" },
  { key: "wipe_left", label: "wipe_left" },
  { key: "slide_left", label: "slide_left" },
];

export interface ShotDetailDrawerProps {
  projectId: string;
  productId: string | null | undefined;
  shot: ShotOutput | null;
  open: boolean;
  hasFinalVideo: boolean;
  isLegacyReadOnly: boolean;
  metadata: StudioMetadataOutput | null;
  singleShotEstimate: number | null;
  provisional: boolean;
  isSaving: boolean;
  isSubmittingRegen: boolean;
  saveError: unknown;
  onClose: () => void;
  onSave: (shotId: string, patch: ShotUpdateRequest) => Promise<void>;
  onRegenerate: (shotId: string, reason?: string) => void;
  onGenerate: (shotId: string) => void;
  onRequestDelete: (shot: ShotOutput) => void;
}

export function ShotDetailDrawer({
  projectId,
  productId,
  shot,
  open,
  hasFinalVideo,
  isLegacyReadOnly,
  metadata,
  singleShotEstimate,
  provisional,
  isSaving,
  isSubmittingRegen,
  saveError,
  onClose,
  onSave,
  onRegenerate,
  onGenerate,
  onRequestDelete,
}: ShotDetailDrawerProps) {
  const { locale } = useI18n();
  const m = useWorkspaceMessages();
  const dialogRef = useRef<HTMLDivElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);

  const [draft, setDraft] = useState<ShotDraftValues | null>(() =>
    shot
      ? {
          visual_prompt: shot.visual_prompt,
          voiceover_text: shot.voiceover_text,
          caption_text: shot.caption_text,
          duration_seconds: shot.duration_seconds,
          transition_type: shot.transition_type,
          bound_fact_ids: [...shot.bound_fact_ids],
        }
      : null,
  );
  const [durationText, setDurationText] = useState(() =>
    shot ? String(shot.duration_seconds) : "",
  );
  const [durationError, setDurationError] = useState<string | null>(null);
  const [regenReason, setRegenReason] = useState("");
  const [savedNotice, setSavedNotice] = useState(false);
  const [previewVersion, setPreviewVersion] = useState<number | null>(null);
  const showAvatarFeatures = Boolean(metadata?.feature_flags?.avatar_dubbing);
  const shotB9 = shot as (ShotOutput & ShotB9Fields) | null;
  const [talentFields, setTalentFields] = useState<ShotB9Fields>(() => ({
    shot_kind: shotB9?.shot_kind ?? "standard_gen",
    avatar_asset_id: shotB9?.avatar_asset_id ?? null,
    avatar_owner_scope: shotB9?.avatar_owner_scope ?? null,
    voice_asset_id: shotB9?.voice_asset_id ?? null,
    voice_owner_scope: shotB9?.voice_owner_scope ?? null,
    locale: shotB9?.locale ?? "zh-CN",
    target_region: shotB9?.target_region ?? null,
    lip_sync_enabled: Boolean(shotB9?.lip_sync_enabled),
  }));

  // Focus heading on open, trap Tab focus, and close on Escape.
  useEffect(() => {
    if (!open || !shot) return;
    const focusTimer = setTimeout(() => {
      titleRef.current?.focus();
    }, 0);

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key === "Tab" && dialogRef.current) {
        const focusable = Array.from(
          dialogRef.current.querySelectorAll<HTMLElement>(
            'button:not([disabled]), a[href], input:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
          ),
        ).filter((el) => el.offsetParent !== null);
        if (focusable.length === 0) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        const active = document.activeElement as HTMLElement | null;
        if (event.shiftKey) {
          if (active === first || active === titleRef.current || !dialogRef.current.contains(active)) {
            event.preventDefault();
            last.focus();
          }
        } else if (active === last || !dialogRef.current.contains(active)) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    document.addEventListener("keydown", onKeyDown);
    return () => {
      clearTimeout(focusTimer);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open, shot, onClose]);

  const versionsQuery = useQuery({
    queryKey: projectQueryKeys.shotVersions(projectId, shot?.id ?? ""),
    queryFn: ({ signal }) => workspaceApi.listShotVersions(projectId, shot!.id, { signal }),
    enabled: open && Boolean(shot?.id),
  });

  const transitionOptions = useMemo(() => {
    const items = metadata?.transitions?.length
      ? metadata.transitions
      : DEFAULT_TRANSITIONS;
    return items.map((item) => ({
      value: item.key,
      label: localizeTransitionLabel(item, locale),
    }));
  }, [locale, metadata]);

  if (!open || !shot || !draft) return null;

  const boundFacts = shot.bound_facts ?? [];
  const unconfirmedFacts = boundFacts.filter((fact) => !isFactConfirmed(fact.status));
  const hasUnconfirmedFacts = unconfirmedFacts.length > 0;
  const firstUnconfirmed = unconfirmedFacts[0] ?? null;

  const parsedDuration = Number(durationText);
  const draftWithDuration: ShotDraftValues = {
    ...draft,
    duration_seconds:
      Number.isInteger(parsedDuration) && parsedDuration >= 1 && parsedDuration <= 30
        ? parsedDuration
        : draft.duration_seconds,
  };

  const invalidationKind = getEditInvalidationWarning(shot, draftWithDuration, hasFinalVideo);
  const invalidationMessage =
    invalidationKind === "all_downstream"
      ? m.drawerInvalidationAll
      : invalidationKind === "voiceover_and_final"
        ? m.drawerInvalidationVoiceover
        : invalidationKind === "shot_and_final"
          ? m.drawerInvalidationVisual
          : null;

  const serverSaveFailure = saveError
    ? (() => {
        const errCode = saveError instanceof ApiProblem ? saveError.problem.code : "UNKNOWN_ERROR";
        const errDetail = saveError instanceof ApiProblem ? saveError.problem.detail : null;
        if (isB9ErrorCode(errCode)) {
          const mapped = mapB9Error(errCode, locale);
          return {
            code: mapped.code,
            headline: mapped.headline,
            creditImpact: "",
            nextAction: mapped.action,
            retryable: !mapped.isQuota,
            requiresFactConfirm: mapped.code === "FACT_TRANSLATION_UNCONFIRMED",
            requiresBudgetOverride: false,
            requiresBilling: mapped.code === "INSUFFICIENT_CREDITS",
          };
        }
        return classifyWorkspaceFailure(errCode, errDetail, m, locale);
      })()
    : null;

  const shotFailure =
    shot.status === "failed" || shot.latest_error_code
      ? isB9ErrorCode(shot.latest_error_code)
        ? (() => {
            const mapped = mapB9Error(shot.latest_error_code, locale);
            return {
              code: mapped.code,
              headline: mapped.headline,
              creditImpact: "",
              nextAction: mapped.action,
              retryable: !mapped.isQuota,
              requiresFactConfirm: mapped.code === "FACT_TRANSLATION_UNCONFIRMED",
              requiresBudgetOverride: false,
              requiresBilling: mapped.code === "INSUFFICIENT_CREDITS",
            };
          })()
        : classifyWorkspaceFailure(shot.latest_error_code, shot.latest_user_message, m, locale)
      : null;

  const isReconciling =
    shot.status === "reconciling" || shot.status === "pending_reconciliation";
  const isGenerating = shot.status === "generating" || shot.status === "regenerating";
  const isQueued = shot.status === "queued";
  const isActive = isGenerating || isQueued;
  const isDoneOrFailed =
    shot.status === "succeeded" ||
    shot.status === "completed" ||
    shot.status === "failed" ||
    shot.status === "cancelled";

  const handleSave = async () => {
    setSavedNotice(false);
    const dur = Number(durationText.trim());
    if (!Number.isInteger(dur) || dur < 1 || dur > 30) {
      setDurationError(m.drawerDurationInvalid);
      return;
    }
    setDurationError(null);
    try {
      await onSave(shot.id, {
        visual_prompt: draft.visual_prompt,
        voiceover_text: draft.voiceover_text,
        caption_text: draft.caption_text,
        duration_seconds: dur,
        transition_type: draft.transition_type,
        bound_fact_ids: draft.bound_fact_ids,
        ...(showAvatarFeatures ? talentFields : {}),
      });
      setSavedNotice(true);
    } catch {
      // Failure details are surfaced inline through the saveError prop while keeping user input intact.
    }
  };

  const versions = versionsQuery.data?.items ?? [];

  return (
    <div className="studio-z-drawer fixed inset-0 flex justify-end overflow-hidden">
      <div
        aria-hidden="true"
        onClick={onClose}
        className="studio-backdrop absolute inset-0"
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="shot-detail-drawer-title"
        data-testid="shot-detail-drawer"
        className="relative flex h-full max-h-full min-h-0 w-full max-w-100 flex-col overflow-hidden border-l border-border bg-surface shadow-card"
      >
        {/* Header */}
        <header className="flex items-center justify-between gap-sm border-b border-border px-xl py-md">
          <div className="flex min-w-0 items-center gap-sm">
            <h2
              ref={titleRef}
              id="shot-detail-drawer-title"
              tabIndex={-1}
              className="m-0 truncate text-card-title text-on-surface focus:outline-none"
            >
              {interpolate(m.drawerTitle, { position: shot.position })}
            </h2>
            {showAvatarFeatures ? (
              <Suspense fallback={null}>
                <LazyShotKindBadge shotKind={talentFields.shot_kind} />
              </Suspense>
            ) : null}
            <StatusBadge variant={getShotStatusVariant(shot.status)} showIcon={false}>
              {versionStatusLabel(shot.status, m)}
            </StatusBadge>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={m.drawerCloseLabel}
            data-testid="drawer-close-btn"
            className="studio-transition-fast inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-sm border border-border-strong bg-surface text-on-surface-body cursor-pointer hover:bg-surface-soft hover:text-on-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </header>

        {/* Scrollable body */}
        <div className="flex min-h-0 flex-1 flex-col gap-md overflow-y-auto px-xl py-lg">
          {/* Failure explanation block */}
          {shotFailure ? (
            <div
              role="alert"
              data-testid="drawer-failure-panel"
              className="flex flex-col gap-xs rounded-lg border border-risk-line bg-risk-soft p-md text-body-sm text-risk"
            >
              <div className="flex items-center gap-xs font-semibold">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{m.drawerFailureHeading}</span>
              </div>
              <p className="m-0">{shotFailure.headline}</p>
              <p className="m-0 text-caption">
                {`${m.drawerFailureCreditLabel}${localeColon(locale)}${shotFailure.creditImpact}`}
              </p>
              <p className="m-0 text-caption">
                {`${m.drawerFailureActionLabel}${localeColon(locale)}${shotFailure.nextAction}`}
              </p>
            </div>
          ) : null}

          {isReconciling ? (
            <div
              role="alert"
              className="rounded-lg border border-risk-line bg-risk-soft p-md text-body-sm text-risk"
            >
              {m.reconcilingShotExplain}
            </div>
          ) : null}

          {/* Unconfirmed selling point pre-submit warning */}
          {hasUnconfirmedFacts ? (
            <div
              role="alert"
              data-testid="drawer-unconfirmed-fact-warning"
              className="flex flex-col gap-xs rounded-lg border border-risk-line bg-risk-soft p-md text-body-sm text-risk"
            >
              <span>{m.drawerFactUnconfirmedWarning}</span>
              {productId && firstUnconfirmed ? (
                <Link
                  to={`/products/${encodeURIComponent(productId)}#fact-${encodeURIComponent(firstUnconfirmed.fact_id)}`}
                  className="inline-flex items-center gap-xs text-label-sm font-semibold text-primary no-underline hover:underline"
                >
                  <span>{m.drawerFactConfirmEntry}</span>
                  <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              ) : null}
            </div>
          ) : null}

          {/* Server save failure (keeps user draft intact) */}
          {serverSaveFailure ? (
            <div
              role="alert"
              data-testid="drawer-save-error"
              className="flex flex-col gap-xs rounded-lg border border-risk-line bg-risk-soft p-md text-body-sm text-risk"
            >
              <span className="font-semibold">{serverSaveFailure.headline}</span>
              <span className="text-caption">{serverSaveFailure.creditImpact}</span>
              <span className="text-caption">{serverSaveFailure.nextAction}</span>
              {serverSaveFailure.requiresFactConfirm && productId ? (
                <Link
                  to={`/products/${encodeURIComponent(productId)}${firstUnconfirmed ? `#fact-${encodeURIComponent(firstUnconfirmed.fact_id)}` : ""}`}
                  className="inline-flex items-center gap-xs text-label-sm font-semibold text-primary no-underline hover:underline"
                >
                  <span>{m.drawerFactConfirmEntry}</span>
                  <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              ) : null}
            </div>
          ) : null}

          {/* Editable fields */}
          <Textarea
            label={m.drawerVisualLabel}
            placeholder={m.drawerVisualPlaceholder}
            value={draft.visual_prompt}
            readOnly={isLegacyReadOnly || isActive}
            onChange={(event) => {
              setSavedNotice(false);
              setDraft((prev) => (prev ? { ...prev, visual_prompt: event.target.value } : prev));
            }}
          />

          <Textarea
            label={m.drawerVoiceoverLabel}
            placeholder={m.drawerVoiceoverPlaceholder}
            value={draft.voiceover_text}
            readOnly={isLegacyReadOnly || isActive}
            onChange={(event) => {
              setSavedNotice(false);
              setDraft((prev) => (prev ? { ...prev, voiceover_text: event.target.value } : prev));
            }}
          />

          <TextInput
            label={m.drawerCaptionLabel}
            placeholder={m.drawerCaptionPlaceholder}
            value={draft.caption_text}
            readOnly={isLegacyReadOnly || isActive}
            onChange={(event) => {
              setSavedNotice(false);
              setDraft((prev) => (prev ? { ...prev, caption_text: event.target.value } : prev));
            }}
          />

          <div className="grid grid-cols-2 gap-sm">
            <TextInput
              label={m.drawerDurationLabel}
              inputMode="numeric"
              value={durationText}
              error={durationError ?? undefined}
              readOnly={isLegacyReadOnly || isActive}
              onChange={(event) => {
                setSavedNotice(false);
                setDurationError(null);
                setDurationText(event.target.value);
              }}
            />

            <div className="flex flex-col gap-xs">
              <label htmlFor="drawer-transition-select" className="text-label font-medium text-on-surface">
                {m.drawerTransitionLabel}
              </label>
              <CustomSelect
                id="drawer-transition-select"
                ariaLabel={m.drawerTransitionLabel}
                options={transitionOptions}
                value={draft.transition_type}
                disabled={isLegacyReadOnly || isActive}
                onChange={(next) => {
                  setSavedNotice(false);
                  setDraft((prev) =>
                    prev ? { ...prev, transition_type: next as TransitionType } : prev,
                  );
                }}
              />
            </div>
          </div>

          {showAvatarFeatures ? (
            <Suspense fallback={null}>
              <LazyShotTalentSection
                value={talentFields}
                durationSeconds={draftWithDuration.duration_seconds}
                disabled={isLegacyReadOnly || isActive}
                onChange={(next) => {
                  setSavedNotice(false);
                  setTalentFields(next);
                }}
              />
            </Suspense>
          ) : null}

          {/* Pre-save downstream invalidation notice */}
          {invalidationMessage ? (
            <div
              role="status"
              data-testid="drawer-invalidation-warning"
              className="rounded-lg border border-chart-steel-tertiary bg-primary-soft px-md py-sm text-body-sm text-primary"
            >
              {invalidationMessage}
            </div>
          ) : null}

          {savedNotice && !serverSaveFailure ? (
            <div
              role="status"
              className="rounded-lg border border-chart-steel-tertiary bg-primary-soft px-md py-sm text-body-sm text-primary"
            >
              {m.drawerSaveSuccess}
            </div>
          ) : null}

          {/* Bound selling points (C-01 product_id + C-02 bound_facts) */}
          <SurfaceWell className="flex flex-col gap-sm">
            <h3 className="m-0 text-section-title text-on-surface">{m.drawerFactsHeading}</h3>
            {boundFacts.length === 0 ? (
              <p className="m-0 text-body-sm text-on-surface-body">{m.drawerFactsEmpty}</p>
            ) : (
              <ul className="m-0 flex list-none flex-col gap-sm p-0">
                {boundFacts.map((fact) => {
                  const confirmed = isFactConfirmed(fact.status);
                  return (
                    <li
                      key={fact.fact_id}
                      className="flex flex-wrap items-center justify-between gap-sm rounded-sm border border-border bg-surface px-sm py-xs"
                    >
                      <div className="flex min-w-0 flex-wrap items-center gap-xs">
                        <span data-verbatim="true" className="text-body-sm text-on-surface">
                          {fact.claim}
                        </span>
                        <StatusBadge
                          variant={confirmed ? "success" : "risk"}
                          showIcon={false}
                        >
                          {factStatusLabel(fact.status, m)}
                        </StatusBadge>
                      </div>
                      {productId ? (
                        <Link
                          to={`/products/${encodeURIComponent(productId)}#fact-${encodeURIComponent(fact.fact_id)}`}
                          className="inline-flex shrink-0 items-center gap-xs text-caption font-medium text-primary no-underline hover:underline"
                          data-testid={`fact-jump-${fact.fact_id}`}
                        >
                          <span>{m.drawerFactJumpLink}</span>
                          <ExternalLink className="h-3 w-3" aria-hidden="true" />
                        </Link>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            )}
          </SurfaceWell>

          {/* Optional regeneration reason */}
          {!isLegacyReadOnly && !isReconciling && !isActive && isDoneOrFailed ? (
            <TextInput
              label={m.drawerRegenReasonLabel}
              placeholder={m.drawerRegenReasonPlaceholder}
              value={regenReason}
              onChange={(event) => setRegenReason(event.target.value)}
            />
          ) : null}

          {/* Version history (read-only replay; NO "set as current version" button per contract) */}
          <section className="flex flex-col gap-sm" aria-labelledby="shot-versions-heading">
            <div className="flex items-center gap-xs">
              <History className="h-4 w-4 text-primary" aria-hidden="true" />
              <h3 id="shot-versions-heading" className="m-0 text-section-title text-on-surface">
                {m.drawerVersionsHeading}
              </h3>
            </div>

            {versionsQuery.isLoading ? (
              <p className="m-0 text-body-sm text-on-surface-muted">{m.drawerVersionsLoading}</p>
            ) : versions.length === 0 ? (
              <p className="m-0 text-body-sm text-on-surface-muted">{m.drawerVersionsEmpty}</p>
            ) : (
              <ul className="m-0 flex list-none flex-col gap-sm p-0">
                {versions.map((ver) => {
                  const isPreviewed = previewVersion === ver.version;
                  const safeVerErr = ver.error_code
                    ? classifyWorkspaceFailure(ver.error_code, null, m, locale).headline
                    : null;
                  const cleanDate = sanitizeSellerText(ver.created_at.slice(0, 10)) ?? ver.created_at.slice(0, 10);

                  return (
                    <li
                      key={ver.version}
                      className={cn(
                        "flex flex-col gap-xs rounded-lg border p-sm",
                        ver.status === "failed"
                          ? "border-risk-line bg-risk-soft"
                          : "border-border bg-surface-canvas",
                      )}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-xs">
                        <div className="flex items-center gap-xs">
                          <span className="text-label font-semibold text-on-surface tabular-nums">
                            {interpolate(m.drawerVersionItem, { version: ver.version })}
                          </span>
                          <StatusBadge
                            variant={getShotStatusVariant(ver.status)}
                            showIcon={false}
                          >
                            {versionStatusLabel(ver.status, m)}
                          </StatusBadge>
                        </div>
                        <span className="text-caption text-on-surface-body tabular-nums">
                          {`${formatCredits(locale, ver.credits_charged)} ${formatCreditsUnit(locale, ver.credits_charged)}`}
                        </span>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-xs">
                        <span className="text-caption text-on-surface-body tabular-nums">
                          {cleanDate}
                        </span>
                        {ver.clip_url ? (
                          <button
                            type="button"
                            onClick={() =>
                              setPreviewVersion(isPreviewed ? null : ver.version)
                            }
                            className="border-0 bg-transparent p-0 text-caption font-medium text-primary cursor-pointer hover:underline focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                          >
                            {isPreviewed ? m.drawerVersionHidePreview : m.drawerVersionPreview}
                          </button>
                        ) : (
                          <span className="text-caption text-on-surface-body">
                            {m.drawerVersionNoMedia}
                          </span>
                        )}
                      </div>

                      {safeVerErr ? (
                        <p className="m-0 text-caption text-risk">{safeVerErr}</p>
                      ) : null}

                      {isPreviewed && ver.clip_url ? (
                        <AuthorizedWorkspacePlayer
                          resourcePath={ver.clip_url}
                          aspectRatio="16:9"
                          durationSeconds={shot.duration_seconds}
                          active={isPreviewed}
                        />
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </div>

        {/* Footer actions */}
        {!isLegacyReadOnly ? (
          <footer className="flex flex-wrap items-center justify-between gap-sm border-t border-border px-xl py-md">
            <SecondaryButton
              size="sm"
              variant="destructive"
              disabled={isActive}
              onClick={() => onRequestDelete(shot)}
              data-testid="drawer-delete-btn"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{m.drawerDeleteButton}</span>
            </SecondaryButton>

            <div className="flex flex-wrap items-center gap-sm">
              {!isReconciling && !isActive ? (
                <SecondaryButton
                  size="sm"
                  loading={isSubmittingRegen}
                  disabled={isSubmittingRegen}
                  onClick={() =>
                    isDoneOrFailed
                      ? onRegenerate(shot.id, regenReason.trim() || undefined)
                      : onGenerate(shot.id)
                  }
                  data-testid="drawer-regen-btn"
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>
                    {singleShotEstimate !== null
                      ? `${isDoneOrFailed ? m.shotRegenerateButton : m.shotGenerateButton} (${formatCredits(locale, singleShotEstimate)} ${formatCreditsUnit(locale, singleShotEstimate)}${provisional ? ` · ${m.provisionalBadge}` : ""})`
                      : isDoneOrFailed
                        ? m.shotRegenerateButton
                        : m.shotGenerateButton}
                  </span>
                </SecondaryButton>
              ) : null}

              <PrimaryButton
                size="sm"
                loading={isSaving}
                disabled={isSaving || isActive}
                onClick={() => {
                  void handleSave();
                }}
                data-testid="drawer-save-btn"
              >
                {m.drawerSaveButton}
              </PrimaryButton>
            </div>
          </footer>
        ) : null}
      </div>
    </div>
  );
}
