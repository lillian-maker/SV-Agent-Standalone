import { X } from "lucide-react";
import { lazy, Suspense, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { PrimaryButton, SecondaryButton } from "../../../../components/ui/Button";
import { CustomCheckbox } from "../../../../components/ui/CustomCheckbox";
import { CustomSelect } from "../../../../components/ui/CustomSelect";
import { StatusBadge } from "../../../../components/ui/StatusBadge";
import { SurfaceWell } from "../../../../components/ui/SurfaceWell";
import { Textarea, TextInput } from "../../../../components/ui/TextField";
import { useI18n } from "../../../../i18n/useI18n";
import {
  localizeKnownUnknowns,
  localizeProducerRole,
  localizeTransitionLabel,
  localizeVoiceLabel,
} from "../../../shared/backendI18n";
import type {
  AssembleInput,
  BudgetOverrideInput,
  DeliveryEnvelopeOutput,
  GateKey,
  ShotCreateRequest,
  StudioMetadataOutput,
  TransitionType,
} from "../../shared/types";
import { interpolate, useWorkspaceMessages } from "../workspaceMessages";
import type { ShotB9Fields } from "../../../talent/api";

const LazyShotTalentSection = lazy(() => import("../../../talent/components/ShotTalentSection"));

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export interface WorkspaceConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  variant?: "default" | "destructive";
  confirmLabel?: string;
  cancelLabel?: string;
  onConfirm: () => void;
  children?: ReactNode;
}

/**
 * Feature-local accessible dialog avoiding shared ConfirmDialog's Tailwind v4
 * `max-w-md` token collision (`--spacing-md: 14px`). Uses numeric `max-w-112` (448px).
 */
export function WorkspaceConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  variant = "default",
  confirmLabel,
  cancelLabel,
  onConfirm,
  children,
}: WorkspaceConfirmDialogProps) {
  const { t } = useI18n();
  const titleId = useId();
  const descId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;

    const focusFirst = () => {
      const first = dialogRef.current?.querySelector<HTMLElement>(FOCUSABLE_SELECTOR);
      first?.focus();
    };
    const timer = window.setTimeout(focusFirst, 0);

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onOpenChange(false);
        return;
      }
      if (event.key === "Tab" && dialogRef.current) {
        const focusables = [
          ...dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
        ];
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("keydown", handleKeyDown);
      previousFocusRef.current?.focus();
    };
  }, [open, onOpenChange]);

  if (!open || typeof document === "undefined") {
    return null;
  }

  return createPortal(
    <div className="studio-z-modal fixed inset-0 flex items-center justify-center p-xl">
      <div
        aria-hidden="true"
        className="studio-backdrop fixed inset-0"
        onClick={() => onOpenChange(false)}
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
        className="relative z-10 flex max-h-full w-full max-w-112 flex-col gap-md overflow-y-auto rounded-xl border border-border bg-surface p-xl shadow-card"
      >
        <div className="flex items-start justify-between gap-sm">
          <h2 id={titleId} className="m-0 text-card-title text-on-surface">
            {title}
          </h2>
          <button
            type="button"
            aria-label={t("common.dialogCloseLabel")}
            onClick={() => onOpenChange(false)}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-sm border-0 bg-transparent text-on-surface-body cursor-pointer hover:bg-surface-soft hover:text-on-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <p id={descId} className="m-0 text-body-sm text-on-surface-body">
          {description}
        </p>

        {children}

        <div className="mt-xs flex flex-wrap items-center justify-end gap-sm">
          <SecondaryButton onClick={() => onOpenChange(false)}>
            {cancelLabel ?? t("common.cancel")}
          </SecondaryButton>
          {variant === "destructive" ? (
            <SecondaryButton
              variant="destructive"
              onClick={() => {
                onConfirm();
                onOpenChange(false);
              }}
            >
              {confirmLabel ?? t("common.confirm")}
            </SecondaryButton>
          ) : (
            <PrimaryButton
              onClick={() => {
                onConfirm();
                onOpenChange(false);
              }}
            >
              {confirmLabel ?? t("common.confirm")}
            </PrimaryButton>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}

export function GateReviseDialog({
  gateKey,
  open,
  onOpenChange,
  onSubmit,
}: {
  gateKey: GateKey | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSubmit: (gateKey: GateKey, rationale: string) => void;
}) {
  const m = useWorkspaceMessages();
  const [rationale, setRationale] = useState("");
  const [error, setError] = useState<string | null>(null);

  return (
    <WorkspaceConfirmDialog
      open={open && Boolean(gateKey)}
      onOpenChange={(next) => {
        if (!next) {
          setRationale("");
          setError(null);
        }
        onOpenChange(next);
      }}
      title={m.gateReviseDialogTitle}
      description={m.gateReviseDialogDesc}
      variant="destructive"
      confirmLabel={m.gateReviseConfirmButton}
      cancelLabel={m.goBackLabel}
      onConfirm={() => {
        if (!gateKey) return;
        const clean = rationale.trim();
        if (!clean) {
          setError(m.gateReviseRationaleRequired);
          return;
        }
        onSubmit(gateKey, clean);
        setRationale("");
        setError(null);
        onOpenChange(false);
      }}
    >
      <Textarea
        label={m.gateReviseRationaleLabel}
        placeholder={m.gateReviseRationalePlaceholder}
        value={rationale}
        error={error ?? undefined}
        onChange={(event) => {
          setError(null);
          setRationale(event.target.value);
        }}
      />
    </WorkspaceConfirmDialog>
  );
}

export function AssembleDialog({
  open,
  metadata,
  onOpenChange,
  onConfirm,
}: {
  open: boolean;
  metadata: StudioMetadataOutput | null;
  onOpenChange: (open: boolean) => void;
  onConfirm: (input: AssembleInput) => void;
}) {
  const { locale } = useI18n();
  const m = useWorkspaceMessages();
  const transitions = metadata?.transitions ?? [];
  const voices = metadata?.voices ?? [];
  const [transitionType, setTransitionType] = useState<TransitionType>(
    (transitions[0]?.key as TransitionType | undefined) ?? "dissolve",
  );
  const [voiceId, setVoiceId] = useState(voices[0]?.id ?? "");
  const [enableMusic, setEnableMusic] = useState(true);

  return (
    <WorkspaceConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title={m.assembleDialogTitle}
      description={m.assembleDialogDesc}
      confirmLabel={m.assembleConfirmButton}
      cancelLabel={m.goBackLabel}
      onConfirm={() => {
        onConfirm({
          transition_type: transitionType,
          voice_id: voiceId || null,
          enable_background_music: enableMusic,
        });
        onOpenChange(false);
      }}
    >
      <div className="flex flex-col gap-md">
        {transitions.length > 0 ? (
          <div className="flex flex-col gap-xs">
            <label htmlFor="assemble-transition" className="text-label font-medium text-on-surface">
              {m.assembleTransitionLabel}
            </label>
            <CustomSelect
              id="assemble-transition"
              ariaLabel={m.assembleTransitionLabel}
              options={transitions.map((item) => ({
                value: item.key,
                label: localizeTransitionLabel(item, locale),
              }))}
              value={transitionType}
              onChange={(next) => setTransitionType(next as TransitionType)}
            />
          </div>
        ) : null}

        {voices.length > 0 ? (
          <div className="flex flex-col gap-xs">
            <label htmlFor="assemble-voice" className="text-label font-medium text-on-surface">
              {m.assembleVoiceLabel}
            </label>
            <CustomSelect
              id="assemble-voice"
              ariaLabel={m.assembleVoiceLabel}
              options={voices.map((item) => ({
                value: item.id,
                label: localizeVoiceLabel(item, locale),
              }))}
              value={voiceId}
              onChange={setVoiceId}
            />
          </div>
        ) : null}

        <CustomCheckbox
          checked={enableMusic}
          onChange={setEnableMusic}
          label={m.assembleMusicLabel}
        />
      </div>
    </WorkspaceConfirmDialog>
  );
}

export function AddShotDialog({
  open,
  position,
  metadata,
  onOpenChange,
  onSubmit,
}: {
  open: boolean;
  position: number;
  metadata: StudioMetadataOutput | null;
  onOpenChange: (open: boolean) => void;
  onSubmit: (input: ShotCreateRequest) => void;
}) {
  const { locale } = useI18n();
  const m = useWorkspaceMessages();
  const [visualPrompt, setVisualPrompt] = useState("");
  const [voiceoverText, setVoiceoverText] = useState("");
  const [captionText, setCaptionText] = useState("");
  const [durationText, setDurationText] = useState("3");
  const [transitionType, setTransitionType] = useState<TransitionType>("fade");
  const [error, setError] = useState<string | null>(null);
  const showAvatarFeatures = Boolean(metadata?.feature_flags?.avatar_dubbing);
  const [talentFields, setTalentFields] = useState<ShotB9Fields>({
    shot_kind: "standard_gen",
    locale: "zh-CN",
    target_region: null,
    avatar_asset_id: null,
    avatar_owner_scope: null,
    voice_asset_id: null,
    voice_owner_scope: null,
    lip_sync_enabled: false,
  });

  const transitions = metadata?.transitions ?? [];

  return (
    <WorkspaceConfirmDialog
      open={open}
      onOpenChange={(next) => {
        if (!next) setError(null);
        onOpenChange(next);
      }}
      title={m.addShotDialogTitle}
      description={m.addShotDialogDesc}
      confirmLabel={m.addShotConfirmButton}
      cancelLabel={m.goBackLabel}
      onConfirm={() => {
        const dur = Number(durationText.trim());
        if (!Number.isInteger(dur) || dur < 1 || dur > 30) {
          setError(m.drawerDurationInvalid);
          return;
        }
        onSubmit({
          position,
          visual_prompt: visualPrompt.trim() || m.shotTitle.replace("{position}", String(position)),
          voiceover_text: voiceoverText.trim(),
          caption_text: captionText.trim(),
          duration_seconds: dur,
          transition_type: transitionType,
          ...(showAvatarFeatures
            ? {
                ...talentFields,
                locale: talentFields.locale ?? undefined,
              }
            : {}),
        });
        setVisualPrompt("");
        setVoiceoverText("");
        setCaptionText("");
        setDurationText("3");
        setError(null);
        onOpenChange(false);
      }}
    >
      <div className="flex flex-col gap-sm">
        <Textarea
          label={m.drawerVisualLabel}
          placeholder={m.drawerVisualPlaceholder}
          value={visualPrompt}
          onChange={(event) => setVisualPrompt(event.target.value)}
        />
        <Textarea
          label={m.drawerVoiceoverLabel}
          placeholder={m.drawerVoiceoverPlaceholder}
          value={voiceoverText}
          onChange={(event) => setVoiceoverText(event.target.value)}
        />
        <TextInput
          label={m.drawerCaptionLabel}
          placeholder={m.drawerCaptionPlaceholder}
          value={captionText}
          onChange={(event) => setCaptionText(event.target.value)}
        />
        <div className="grid grid-cols-2 gap-sm">
          <TextInput
            label={m.drawerDurationLabel}
            inputMode="numeric"
            value={durationText}
            error={error ?? undefined}
            onChange={(event) => {
              setError(null);
              setDurationText(event.target.value);
            }}
          />
          {transitions.length > 0 ? (
            <div className="flex flex-col gap-xs">
              <label htmlFor="add-shot-transition" className="text-label font-medium text-on-surface">
                {m.drawerTransitionLabel}
              </label>
              <CustomSelect
                id="add-shot-transition"
                ariaLabel={m.drawerTransitionLabel}
                options={transitions.map((item) => ({
                value: item.key,
                label: localizeTransitionLabel(item, locale),
              }))}
                value={transitionType}
                onChange={(next) => setTransitionType(next as TransitionType)}
              />
            </div>
          ) : null}
        </div>
        {showAvatarFeatures ? (
          <Suspense fallback={null}>
            <LazyShotTalentSection
              value={talentFields}
              durationSeconds={Number(durationText) > 0 ? Number(durationText) : 3}
              onChange={setTalentFields}
            />
          </Suspense>
        ) : null}
      </div>
    </WorkspaceConfirmDialog>
  );
}

export function BudgetOverrideDialog({
  open,
  onOpenChange,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSubmit: (input: BudgetOverrideInput) => void;
}) {
  const m = useWorkspaceMessages();
  const [additionalCredits, setAdditionalCredits] = useState("");
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);

  return (
    <WorkspaceConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title={m.budgetDialogTitle}
      description={m.budgetDialogDesc}
      confirmLabel={m.budgetConfirmButton}
      cancelLabel={m.goBackLabel}
      onConfirm={() => {
        if (!confirmed || !reason.trim()) return;
        const parsed = Number(additionalCredits.trim());
        onSubmit({
          confirmed: true,
          additional_credits: Number.isFinite(parsed) && parsed > 0 ? Math.floor(parsed) : undefined,
          reason: reason.trim(),
        });
        setAdditionalCredits("");
        setReason("");
        setConfirmed(false);
        onOpenChange(false);
      }}
    >
      <div className="flex flex-col gap-sm">
        <TextInput
          label={m.budgetAdditionalCreditsLabel}
          inputMode="numeric"
          value={additionalCredits}
          onChange={(event) => setAdditionalCredits(event.target.value)}
        />
        <Textarea
          label={m.budgetReasonLabel}
          placeholder={m.budgetReasonPlaceholder}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
        <CustomCheckbox
          checked={confirmed}
          onChange={setConfirmed}
          label={m.budgetConfirmCheckbox}
        />
      </div>
    </WorkspaceConfirmDialog>
  );
}

export function DeliveryInfoDialog({
  open,
  envelope,
  onOpenChange,
}: {
  open: boolean;
  envelope: DeliveryEnvelopeOutput | null;
  onOpenChange: (open: boolean) => void;
}) {
  const { locale } = useI18n();
  const m = useWorkspaceMessages();

  const statusText = envelope
    ? envelope.acceptance_status === "accepted"
      ? m.deliveryStatusAccepted
      : envelope.acceptance_status === "rework_required"
        ? m.deliveryStatusRework
        : envelope.acceptance_status === "rejected"
          ? m.deliveryStatusRejected
          : m.deliveryStatusPending
    : m.deliveryStatusPending;

  return (
    <WorkspaceConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title={m.deliveryDialogTitle}
      description={m.deliveryDialogDesc}
      confirmLabel={m.goBackLabel}
      cancelLabel={m.drawerCloseLabel}
      onConfirm={() => onOpenChange(false)}
    >
      {envelope ? (
        <div className="flex flex-col gap-sm" data-testid="delivery-info-content">
          <SurfaceWell className="flex flex-col gap-xs">
            <div className="flex items-center justify-between gap-sm">
              <span className="text-caption text-on-surface-body">{m.deliveryStatusLabel}</span>
              <StatusBadge
                variant={envelope.acceptance_status === "accepted" ? "success" : "provisional"}
              >
                {statusText}
              </StatusBadge>
            </div>
            <div className="flex items-center justify-between gap-sm">
              <span className="text-caption text-on-surface-body">{m.deliveryVersionLabel}</span>
              <span className="text-body-sm font-medium text-on-surface tabular-nums">
                {interpolate(m.shotVersionTag, { version: envelope.version })}
              </span>
            </div>
            <div className="flex items-center justify-between gap-sm">
              <span className="text-caption text-on-surface-body">{m.deliveryProducerLabel}</span>
              <span className="text-body-sm text-on-surface">
                {localizeProducerRole(envelope, locale, {
                  defaultRole: m.deliveryProducerDefault,
                  fallbackRole: m.deliveryProducerFallback,
                })}
              </span>
            </div>
          </SurfaceWell>

          <div className="flex flex-col gap-xs">
            <span className="text-label-sm font-semibold text-on-surface">
              {m.deliveryContentHashLabel}
            </span>
            <code className="break-all rounded-sm bg-surface-soft px-sm py-xs text-caption text-on-surface-body">
              {envelope.content_hash}
            </code>
          </div>

          <div className="flex flex-col gap-xs">
            <span className="text-label-sm font-semibold text-on-surface">
              {m.deliveryUnknownsLabel}
            </span>
            {envelope.known_unknowns.length === 0 ? (
              <p className="m-0 text-body-sm text-on-surface-body">{m.deliveryUnknownsEmpty}</p>
            ) : (
              <ul className="m-0 flex list-disc flex-col gap-xs pl-lg text-body-sm text-on-surface-body">
                {localizeKnownUnknowns(envelope.known_unknowns, locale).map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            )}
          </div>
        </div>
      ) : (
        <p className="m-0 text-body-sm text-on-surface-body">{m.deliveryNotReadyNotice}</p>
      )}
    </WorkspaceConfirmDialog>
  );
}
