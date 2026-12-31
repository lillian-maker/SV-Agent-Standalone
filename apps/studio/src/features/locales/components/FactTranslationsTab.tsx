import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowLeft, Lock, Sparkles } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { PrimaryButton, SecondaryButton } from "../../../components/ui/Button";
import { Card } from "../../../components/ui/Card";
import { CustomSelect } from "../../../components/ui/CustomSelect";
import { EmptyStateBlock } from "../../../components/ui/EmptyStateBlock";
import { SkeletonCard } from "../../../components/ui/SkeletonCard";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { Textarea } from "../../../components/ui/TextField";
import { useI18n } from "../../../i18n/useI18n";
import { generateClientId } from "../../operationRecovery";
import { mapB9UnknownError } from "../../talent/errorMap";
import { getTalentMessages } from "../../talent/messages";
import { SUPPORTED_LOCALES, TARGET_REGION_OPTIONS } from "../../talent/w4Fix2Compat";
import { localesApi, type FactTranslationItem } from "../api";
import { getLocalesMessages } from "../messages";
import { mapTranslationOrigin, mapTranslationStatus } from "../statusMap";

export interface FactTranslationsTabProps {
  productId: string;
  sourceLocale?: string;
  sourceClaimsById: Record<string, string>;
  fromProjectId?: string | null;
}

export function FactTranslationsTab({
  productId,
  sourceLocale = "zh-CN",
  sourceClaimsById,
  fromProjectId,
}: FactTranslationsTabProps) {
  const { locale: uiLocale } = useI18n();
  const m = getLocalesMessages(uiLocale);
  const tm = getTalentMessages(uiLocale);
  const queryClient = useQueryClient();

  const availableTargetLocales = useMemo(
    () => SUPPORTED_LOCALES.filter((loc) => loc !== sourceLocale),
    [sourceLocale],
  );
  const [targetLocale, setTargetLocale] = useState<string>(
    availableTargetLocales[0] ?? "en-US",
  );
  const [targetRegion, setTargetRegion] = useState<string>("US");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState<string>("");
  const [editError, setEditError] = useState<string | null>(null);
  const [isGenerating, setIsGenerating] = useState(false);
  const [busyRowId, setBusyRowId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<{ code: string; headline: string; action: string } | null>(null);
  const [lastCharged, setLastCharged] = useState<{ credits: number; provisional: boolean } | null>(null);

  // Reuse same Idempotency-Key when retrying the same generate/confirm submission; clear on success.
  const generateKeyRef = useRef<string | null>(null);
  const confirmKeysRef = useRef<Map<string, string>>(new Map());

  const queryKey = ["studio", "fact-translations", productId, targetLocale] as const;
  const listQuery = useQuery({
    queryKey,
    queryFn: ({ signal }) => localesApi.listFactTranslations(productId, targetLocale, { signal }),
    enabled: Boolean(productId && targetLocale),
    staleTime: 10_000,
  });

  const items = listQuery.data?.items ?? [];
  const pendingCount = items.filter((item) => item.status === "proposed").length;
  const numFmt = useMemo(() => new Intl.NumberFormat(uiLocale), [uiLocale]);

  const handleGenerate = async () => {
    setActionError(null);
    setLastCharged(null);
    setIsGenerating(true);
    const key = generateKeyRef.current ?? `trans-gen-${generateClientId()}`;
    generateKeyRef.current = key;
    try {
      const res = await localesApi.generateFactTranslations(
        productId,
        {
          target_locale: targetLocale,
          target_region: targetRegion || null,
          project_id: fromProjectId || null,
        },
        key,
      );
      generateKeyRef.current = null;
      if (typeof res.credits_charged === "number") {
        setLastCharged({ credits: res.credits_charged, provisional: res.provisional });
      }
      await queryClient.invalidateQueries({ queryKey });
    } catch (err) {
      const mapped = mapB9UnknownError(err, uiLocale);
      setActionError({ code: mapped.code, headline: mapped.headline, action: mapped.action });
    } finally {
      setIsGenerating(false);
    }
  };

  const handleDecision = async (
    row: FactTranslationItem,
    decision: "confirm" | "reject" | "lock",
    translatedClaim?: string,
  ) => {
    setActionError(null);
    setEditError(null);
    if (translatedClaim !== undefined && !translatedClaim.trim()) {
      setEditError(m.editEmptyError);
      return;
    }
    const opSig = `${row.id}:${decision}:${translatedClaim ?? ""}`;
    const key = confirmKeysRef.current.get(opSig) ?? `trans-confirm-${generateClientId()}`;
    confirmKeysRef.current.set(opSig, key);
    setBusyRowId(row.id);
    try {
      await localesApi.confirmFactTranslation(
        productId,
        row.id,
        {
          decision,
          translated_claim: translatedClaim !== undefined ? translatedClaim.trim() : undefined,
          target_region: targetRegion || null,
        },
        key,
      );
      confirmKeysRef.current.delete(opSig);
      if (editingId === row.id) {
        setEditingId(null);
        setEditDraft("");
      }
      await queryClient.invalidateQueries({ queryKey });
    } catch (err) {
      const mapped = mapB9UnknownError(err, uiLocale);
      setActionError({ code: mapped.code, headline: mapped.headline, action: mapped.action });
    } finally {
      setBusyRowId(null);
    }
  };

  const localeOptions = useMemo(
    () => availableTargetLocales.map((loc) => ({ value: loc, label: loc })),
    [availableTargetLocales],
  );
  const regionOptions = useMemo(
    () =>
      TARGET_REGION_OPTIONS.map((code) => ({
        value: code,
        label: tm.regionNames[code] ?? code,
      })),
    [tm],
  );

  return (
    <div className="flex flex-col gap-md" data-testid="fact-translations-tab">
      {fromProjectId ? (
        <div>
          <Link
            to={`/projects/${encodeURIComponent(fromProjectId)}/locales`}
            data-testid="back-to-locale-derivation"
            className="inline-flex items-center gap-xs text-label-sm font-semibold text-primary no-underline hover:underline"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{m.backToDerive}</span>
          </Link>
        </div>
      ) : null}

      <Card className="flex flex-col gap-md">
        <div className="flex flex-wrap items-start justify-between gap-md">
          <div className="flex flex-col gap-xs">
            <h2 className="m-0 text-card-title text-on-surface">{m.transTitle}</h2>
            <p className="m-0 text-body-sm text-on-surface-muted">{m.transSubtitle}</p>
          </div>
          <PrimaryButton
            loading={isGenerating}
            disabled={isGenerating}
            onClick={() => void handleGenerate()}
            data-testid="btn-generate-translations"
          >
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{isGenerating ? m.generatingDraftBtn : m.generateDraftBtn}</span>
          </PrimaryButton>
        </div>

        <div className="grid grid-cols-1 gap-sm sm:grid-cols-2">
          <div className="flex flex-col gap-xs">
            <span className="text-label-sm font-medium text-on-surface-body">
              {m.targetLocaleLabel}
            </span>
            <CustomSelect
              ariaLabel={m.targetLocaleLabel}
              options={localeOptions}
              value={targetLocale}
              onChange={(next) => {
                setTargetLocale(next);
                setEditingId(null);
                setActionError(null);
              }}
            />
          </div>

          <div className="flex flex-col gap-xs">
            <span className="text-label-sm font-medium text-on-surface-body">
              {m.targetRegionLabel}
            </span>
            <CustomSelect
              ariaLabel={m.targetRegionLabel}
              options={regionOptions}
              value={targetRegion}
              onChange={(next) => {
                setTargetRegion(next);
                setActionError(null);
              }}
            />
            <span className="text-caption text-on-surface-muted">{m.targetRegionOptional}</span>
          </div>
        </div>
      </Card>

      {actionError ? (
        <div
          role="alert"
          data-testid="translations-error-banner"
          data-error-code={actionError.code}
          className="flex flex-wrap items-start justify-between gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          <div className="flex items-start gap-xs">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <div className="flex flex-col gap-xs">
              <strong className="font-semibold">
                {actionError.code === "TRANSLATION_MARKET_PROHIBITED"
                  ? m.prohibitedBannerTitle
                  : actionError.headline}
              </strong>
              <span>
                {actionError.code === "TRANSLATION_MARKET_PROHIBITED"
                  ? m.prohibitedBannerBody
                  : actionError.action}
              </span>
            </div>
          </div>
        </div>
      ) : null}

      {lastCharged ? (
        <div
          role="status"
          data-testid="translations-charged-banner"
          className="flex flex-wrap items-center gap-xs rounded-lg border border-chart-steel-tertiary bg-primary-soft px-md py-sm text-body-sm text-primary"
        >
          <span>
            {`${m.chargedBannerPrefix} ${numFmt.format(lastCharged.credits)} ${m.chargedBannerSuffix}`}
          </span>
          {lastCharged.provisional ? (
            <StatusBadge variant="provisional" showIcon={false}>
              {m.provisionalLabel}
            </StatusBadge>
          ) : null}
        </div>
      ) : null}

      {pendingCount > 0 ? (
        <div
          role="status"
          aria-live="polite"
          data-testid="translations-pending-banner"
          className="rounded-lg border border-chart-steel-tertiary bg-primary-soft px-md py-sm text-body-sm text-primary"
        >
          {m.pendingBannerPrefix
            ? `${m.pendingBannerPrefix} ${numFmt.format(pendingCount)} ${m.pendingBannerSuffix}`
            : `${numFmt.format(pendingCount)} ${m.pendingBannerSuffix}`}
        </div>
      ) : null}

      <Card>
        {listQuery.isLoading ? (
          <SkeletonCard variant="table" />
        ) : listQuery.isError ? (
          <EmptyStateBlock
            icon={AlertCircle}
            title={mapB9UnknownError(listQuery.error, uiLocale).headline}
            description={mapB9UnknownError(listQuery.error, uiLocale).action}
            actionLabel={tm.retryLabel}
            onAction={() => void listQuery.refetch()}
          />
        ) : items.length === 0 ? (
          <EmptyStateBlock
            icon={Sparkles}
            title={m.emptyTransTitle}
            description={m.emptyTransDesc}
            actionLabel={m.generateDraftBtn}
            onAction={() => void handleGenerate()}
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse">
              <thead>
                <tr className="border-b border-border text-left text-caption font-semibold text-on-surface-muted">
                  <th className="px-sm py-sm">{m.colSource}</th>
                  <th className="px-sm py-sm">{m.colTarget}</th>
                  <th className="px-sm py-sm">{m.colStatus}</th>
                  <th className="px-sm py-sm">{m.colActions}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((row) => {
                  const st = mapTranslationStatus(row.status, m);
                  const originLabel = mapTranslationOrigin(row.origin, m);
                  const isEditing = editingId === row.id;
                  const isBusy = busyRowId === row.id;
                  const sourceClaim = sourceClaimsById[row.fact_id] ?? row.translated_claim;

                  return (
                    <tr
                      key={row.id}
                      data-testid={`translation-row-${row.id}`}
                      data-status={row.status}
                      className="border-b border-border align-top text-body-sm text-on-surface-body"
                    >
                      <td className="min-w-44 px-sm py-md" data-verbatim="true">
                        {sourceClaim}
                      </td>
                      <td className="min-w-52 px-sm py-md">
                        {isEditing ? (
                          <Textarea
                            label={m.colTarget}
                            value={editDraft}
                            error={editError ?? undefined}
                            onChange={(event) => {
                              setEditError(null);
                              setEditDraft(event.target.value);
                            }}
                          />
                        ) : (
                          <span>{row.translated_claim}</span>
                        )}
                      </td>
                      <td className="px-sm py-md">
                        <div className="flex flex-col items-start gap-xs">
                          <StatusBadge variant={st.variant} showIcon={false}>
                            {st.label}
                          </StatusBadge>
                          <span className="text-caption text-on-surface-muted">{originLabel}</span>
                        </div>
                      </td>
                      <td className="px-sm py-md">
                        <div className="flex flex-wrap items-center gap-xs">
                          {isEditing ? (
                            <>
                              <PrimaryButton
                                size="sm"
                                disabled={isBusy}
                                onClick={() => void handleDecision(row, "confirm", editDraft)}
                                data-testid={`btn-save-confirm-${row.id}`}
                              >
                                {m.btnSaveConfirm}
                              </PrimaryButton>
                              <SecondaryButton
                                size="sm"
                                disabled={isBusy}
                                onClick={() => {
                                  setEditingId(null);
                                  setEditDraft("");
                                  setEditError(null);
                                }}
                              >
                                {m.btnCancel}
                              </SecondaryButton>
                            </>
                          ) : row.status === "proposed" ? (
                            <>
                              <SecondaryButton
                                size="sm"
                                disabled={isBusy}
                                onClick={() => {
                                  setEditingId(row.id);
                                  setEditDraft(row.translated_claim);
                                  setEditError(null);
                                }}
                                data-testid={`btn-edit-${row.id}`}
                              >
                                {m.btnEdit}
                              </SecondaryButton>
                              <PrimaryButton
                                size="sm"
                                disabled={isBusy}
                                onClick={() => void handleDecision(row, "confirm")}
                                data-testid={`btn-confirm-${row.id}`}
                              >
                                {m.btnConfirm}
                              </PrimaryButton>
                              <SecondaryButton
                                size="sm"
                                variant="destructive"
                                disabled={isBusy}
                                onClick={() => void handleDecision(row, "reject")}
                                data-testid={`btn-reject-${row.id}`}
                              >
                                {m.btnReject}
                              </SecondaryButton>
                            </>
                          ) : row.status === "confirmed" ? (
                            <>
                              <SecondaryButton
                                size="sm"
                                disabled={isBusy}
                                onClick={() => {
                                  setEditingId(row.id);
                                  setEditDraft(row.translated_claim);
                                  setEditError(null);
                                }}
                                data-testid={`btn-edit-${row.id}`}
                              >
                                {m.btnEdit}
                              </SecondaryButton>
                              <PrimaryButton
                                size="sm"
                                disabled={isBusy}
                                onClick={() => void handleDecision(row, "lock")}
                                data-testid={`btn-lock-${row.id}`}
                              >
                                {m.btnLock}
                              </PrimaryButton>
                              <SecondaryButton
                                size="sm"
                                variant="destructive"
                                disabled={isBusy}
                                onClick={() => void handleDecision(row, "reject")}
                                data-testid={`btn-reject-${row.id}`}
                              >
                                {m.btnReject}
                              </SecondaryButton>
                            </>
                          ) : row.status === "rejected" ? (
                            <>
                              <SecondaryButton
                                size="sm"
                                disabled={isBusy}
                                onClick={() => {
                                  setEditingId(row.id);
                                  setEditDraft(row.translated_claim);
                                  setEditError(null);
                                }}
                                data-testid={`btn-edit-${row.id}`}
                              >
                                {m.btnEdit}
                              </SecondaryButton>
                              <PrimaryButton
                                size="sm"
                                disabled={isBusy}
                                onClick={() => void handleDecision(row, "confirm")}
                                data-testid={`btn-confirm-${row.id}`}
                              >
                                {m.btnConfirm}
                              </PrimaryButton>
                            </>
                          ) : row.status === "locked" ? (
                            <span className="inline-flex items-center gap-xs text-caption text-on-surface-muted">
                              <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>{m.lockedReason}</span>
                            </span>
                          ) : (
                            <span className="text-caption text-on-surface-muted">
                              {m.statusUnknown}
                            </span>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

export default FactTranslationsTab;
