import { useQuery } from "@tanstack/react-query";
import { AlertCircle } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { ApiProblem } from "../../../api/http";
import { productsApi } from "../../../api/products";
import type { BatchEstimateOutput } from "../../../api/types";
import { PrimaryButton, SecondaryButton } from "../../../components/ui/Button";
import { CustomCheckbox } from "../../../components/ui/CustomCheckbox";
import { CustomSelect } from "../../../components/ui/CustomSelect";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { SurfaceWell } from "../../../components/ui/SurfaceWell";
import { Textarea, TextInput } from "../../../components/ui/TextField";
import { useI18n } from "../../../i18n/useI18n";
import { generateClientId } from "../../operationRecovery";
import { QuotaExceededAlert } from "../../shared/QuotaExceededAlert";
import { isQuotaErrorCode } from "../../shared/quotaErrors";
import { batchApi, type BatchMatrixInput } from "../api";
import { getBatchMessages, localizeBatchError } from "../messages";

export interface CreateBatchPanelProps {
  targetDuration: 15 | 30;
}

const ALL_RATIOS: Array<"9:16" | "16:9" | "1:1"> = ["9:16", "16:9", "1:1"];

export function CreateBatchPanel({ targetDuration }: CreateBatchPanelProps) {
  const { locale } = useI18n();
  const m = getBatchMessages(locale);
  const navigate = useNavigate();
  const numFmt = new Intl.NumberFormat(locale);

  const [title, setTitle] = useState("");
  const [productId, setProductId] = useState("");
  const [hooksText, setHooksText] = useState("");
  const [stylesText, setStylesText] = useState(m.batchStylesDefault);
  const [selectedFactIds, setSelectedFactIds] = useState<string[]>([]);
  const [selectedRatios, setSelectedRatios] = useState<Array<"9:16" | "16:9" | "1:1">>(["9:16"]);
  const [estimate, setEstimate] = useState<BatchEstimateOutput | null>(null);
  const [estimating, setEstimating] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorCode, setErrorCode] = useState<string | null>(null);
  const [retryAfterSeconds, setRetryAfterSeconds] = useState<number | undefined>(undefined);

  const createKeyRef = useRef<string | null>(null);

  const productsQuery = useQuery({
    queryKey: ["studio", "products", "for-batch"],
    queryFn: ({ signal }) => productsApi.listStudioProducts({ limit: 50 }, { signal }),
    retry: false,
  });

  const productDetailQuery = useQuery({
    queryKey: ["studio", "product-detail", productId],
    queryFn: ({ signal }) => productsApi.getStudioProduct(productId, { signal }),
    enabled: Boolean(productId),
    retry: false,
  });

  const productOptions = useMemo(
    () => (productsQuery.data?.items ?? []).map((p) => ({ value: p.product_id, label: p.title })),
    [productsQuery.data?.items],
  );

  const confirmedFacts = useMemo(
    () =>
      (productDetailQuery.data?.facts ?? []).filter(
        (f) => f.status === "confirmed" || f.status === "locked",
      ),
    [productDetailQuery.data?.facts],
  );

  const hooks = useMemo(
    () =>
      hooksText
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean),
    [hooksText],
  );
  const styles = useMemo(
    () =>
      stylesText
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean),
    [stylesText],
  );

  const effectiveStyles = styles.length > 0 ? styles : [m.batchStylesDefault];
  const factSubsets = useMemo(
    () => (selectedFactIds.length > 0 ? [selectedFactIds] : []),
    [selectedFactIds],
  );

  const computedVariantCount =
    hooks.length * factSubsets.length * effectiveStyles.length * selectedRatios.length;

  const canBuildMatrix =
    Boolean(productId) &&
    hooks.length > 0 &&
    selectedFactIds.length > 0 &&
    selectedRatios.length > 0 &&
    computedVariantCount >= 1 &&
    computedVariantCount <= 100;

  const buildPayload = (): BatchMatrixInput => ({
    product_id: productId,
    title: title.trim() || `${m.listTitle}`,
    target_duration_seconds: targetDuration,
    hooks,
    fact_subsets: factSubsets,
    styles: effectiveStyles,
    aspect_ratios: selectedRatios,
    auto_start: true,
  });

  const handleEstimate = async () => {
    if (!canBuildMatrix || estimating) return;
    setEstimating(true);
    setErrorCode(null);
    setRetryAfterSeconds(undefined);
    try {
      const res = await batchApi.estimate(buildPayload());
      setEstimate(res);
    } catch (err) {
      setEstimate(null);
      if (err instanceof ApiProblem) {
        setErrorCode(err.problem.code);
        setRetryAfterSeconds(err.problem.retry_after_seconds);
      } else {
        setErrorCode("GENERIC");
      }
    } finally {
      setEstimating(false);
    }
  };

  const handleSubmit = async () => {
    if (!canBuildMatrix || submitting) return;
    setSubmitting(true);
    setErrorCode(null);
    setRetryAfterSeconds(undefined);
    const key = createKeyRef.current ?? generateClientId();
    createKeyRef.current = key;
    try {
      const created = await batchApi.create(buildPayload(), { idempotencyKey: key });
      createKeyRef.current = null;
      navigate(`/batches/${encodeURIComponent(created.id)}`);
    } catch (err) {
      if (err instanceof ApiProblem) {
        setErrorCode(err.problem.code);
        setRetryAfterSeconds(err.problem.retry_after_seconds);
      } else {
        setErrorCode("GENERIC");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const avgPerVariant =
    estimate && estimate.variant_count > 0
      ? Math.round(estimate.estimated_credits / estimate.variant_count)
      : 0;

  return (
    <div className="flex flex-col gap-md" data-testid="create-batch-panel">
      <div className="grid grid-cols-1 gap-md md:grid-cols-2">
        <TextInput
          id="batch-title-input"
          label={m.batchTitleLabel}
          value={title}
          placeholder={m.batchTitlePlaceholder}
          onChange={(e) => {
            setTitle(e.target.value);
            createKeyRef.current = null;
          }}
        />
        <div className="flex flex-col gap-xs">
          <span className="text-label-sm font-medium text-on-surface">{m.batchProductLabel}</span>
          <CustomSelect
            id="batch-product-select"
            ariaLabel={m.batchProductLabel}
            placeholder={m.batchProductPlaceholder}
            value={productId}
            options={productOptions}
            onChange={(val) => {
              setProductId(val);
              setSelectedFactIds([]);
              setEstimate(null);
              createKeyRef.current = null;
            }}
          />
        </div>
      </div>

      <div className="grid grid-cols-1 gap-md md:grid-cols-2">
        <Textarea
          id="batch-hooks-input"
          label={m.batchHooksLabel}
          rows={3}
          value={hooksText}
          placeholder={m.batchHooksPlaceholder}
          onChange={(e) => {
            setHooksText(e.target.value);
            setEstimate(null);
            createKeyRef.current = null;
          }}
        />
        <Textarea
          id="batch-styles-input"
          label={m.batchStylesLabel}
          rows={3}
          value={stylesText}
          onChange={(e) => {
            setStylesText(e.target.value);
            setEstimate(null);
            createKeyRef.current = null;
          }}
        />
      </div>

      <SurfaceWell className="flex flex-col gap-sm">
        <div className="flex flex-wrap items-center justify-between gap-sm">
          <span className="text-label font-medium text-on-surface">{m.batchFactsLabel}</span>
          <Link
            to={productId ? `/products/${encodeURIComponent(productId)}` : "/products"}
            className="text-label-sm font-medium text-primary hover:underline"
          >
            {m.batchNoProductLink}
          </Link>
        </div>
        {confirmedFacts.length === 0 ? (
          <span className="text-body-sm text-on-surface-body">{m.batchFactsEmpty}</span>
        ) : (
          <div className="flex flex-col gap-xs">
            {confirmedFacts.map((fact) => (
              <CustomCheckbox
                key={fact.id}
                id={`batch-fact-${fact.id}`}
                checked={selectedFactIds.includes(fact.id)}
                onChange={(checked) => {
                  setSelectedFactIds((prev) =>
                    checked ? [...new Set([...prev, fact.id])] : prev.filter((id) => id !== fact.id),
                  );
                  setEstimate(null);
                  createKeyRef.current = null;
                }}
                label={fact.claim}
              />
            ))}
          </div>
        )}
      </SurfaceWell>

      <div className="flex flex-wrap items-center justify-between gap-md">
        <div className="flex flex-wrap items-center gap-md">
          <span className="text-label-sm font-medium text-on-surface">{m.batchRatiosLabel}</span>
          {ALL_RATIOS.map((ratio) => (
            <CustomCheckbox
              key={ratio}
              id={`batch-ratio-${ratio}`}
              checked={selectedRatios.includes(ratio)}
              onChange={(checked) => {
                setSelectedRatios((prev) =>
                  checked
                    ? [...new Set([...prev, ratio])]
                    : prev.filter((item) => item !== ratio),
                );
                setEstimate(null);
                createKeyRef.current = null;
              }}
              label={ratio}
            />
          ))}
        </div>
        <span className="text-caption text-on-surface-muted">
          {`${m.batchVariantCountLabel}: ${numFmt.format(computedVariantCount)}`}
        </span>
      </div>

      {computedVariantCount > 100 ? (
        <div
          role="alert"
          className="rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          {m.batchMaxHint}
        </div>
      ) : null}

      {errorCode && isQuotaErrorCode(errorCode) ? (
        <QuotaExceededAlert code={errorCode} retryAfterSeconds={retryAfterSeconds} />
      ) : errorCode ? (
        <div
          role="alert"
          data-testid="batch-create-error"
          className="flex items-start gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-risk" aria-hidden="true" />
          <span>{localizeBatchError(errorCode, m)}</span>
        </div>
      ) : null}

      {estimate ? (
        <SurfaceWell className="flex flex-col gap-sm" data-testid="batch-estimate-summary">
          <div className="flex flex-wrap items-center gap-md">
            <span className="text-body-sm text-on-surface">
              {`${m.batchEstimateTotalLabel}: `}
              <strong>{`${numFmt.format(estimate.estimated_credits)} ${m.batchCreditsUnit}`}</strong>
            </span>
            <span className="text-body-sm text-on-surface-body">
              {`${m.batchEstimateAvgPrefix} ${numFmt.format(avgPerVariant)} ${m.batchEstimateAvgSuffix}`}
            </span>
            <span className="text-body-sm text-on-surface-body">
              {`${m.batchEstimateSavingsLabel}: ${numFmt.format(estimate.shared_savings_credits)} ${m.batchCreditsUnit}`}
            </span>
            <span className="text-caption text-on-surface-muted">
              {`${m.batchEstimateGrossLabel}: ${numFmt.format(estimate.gross_credits_without_sharing)} ${m.batchCreditsUnit}`}
            </span>
            {estimate.provisional ? (
              <StatusBadge variant="provisional">{m.batchEstimateProvisional}</StatusBadge>
            ) : null}
          </div>

          {estimate.sufficient_balance === false ? (
            <div
              role="alert"
              data-testid="batch-insufficient-balance-warning"
              className="rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
            >
              {m.batchBalanceInsufficient}
            </div>
          ) : estimate.sufficient_balance === null ? (
            <div
              role="status"
              data-testid="batch-unknown-balance-notice"
              className="rounded-lg border border-chart-steel-tertiary bg-primary-soft px-md py-sm text-body-sm text-primary"
            >
              {m.batchBalanceUnavailable}
            </div>
          ) : null}
        </SurfaceWell>
      ) : null}

      <div className="flex flex-wrap items-center justify-end gap-sm">
        <SecondaryButton
          loading={estimating}
          disabled={!canBuildMatrix || estimating}
          onClick={() => void handleEstimate()}
          data-testid="batch-estimate-btn"
        >
          <span>{estimating ? m.batchEstimatingBtn : m.batchEstimateBtn}</span>
        </SecondaryButton>
        <PrimaryButton
          loading={submitting}
          disabled={!canBuildMatrix || submitting}
          onClick={() => void handleSubmit()}
          data-testid="batch-submit-btn"
        >
          <span>{submitting ? m.batchSubmittingBtn : m.batchSubmitBtn}</span>
        </PrimaryButton>
      </div>
    </div>
  );
}
