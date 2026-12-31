import { AlertCircle, CheckCircle2, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { embedApi } from "../../api/embed";
import { ApiProblem } from "../../api/http";
import type {
  StudioProductListOutput,
  StudioProjectCreateInput,
  StudioProjectDetailOutput,
} from "../../api/types";
import { EmbedProvider } from "../../app/EmbedContext";
import type { EmbedContextPointers } from "../../app/useEmbed";
import { PrimaryButton, SecondaryButton } from "../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/Card";
import { CustomCheckbox } from "../../components/ui/CustomCheckbox";
import { CustomSelect } from "../../components/ui/CustomSelect";
import { SegmentedControl } from "../../components/ui/SegmentedControl";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { SurfaceWell } from "../../components/ui/SurfaceWell";
import { TextInput } from "../../components/ui/TextField";
import { useI18n } from "../../i18n/useI18n";
import { generateClientId } from "../operationRecovery";
import {
  contextPointersMatch,
  findForbiddenCredentialParam,
  formatVisibleContextParts,
  isAuxiliaryHostOriginMismatched,
  normalizeContextPointers,
  notifyParentEmbedReady,
  parseAllowedFrameAncestors,
  parseHostEmbedMessage,
  postDeliverableToHost,
  resolveReadyTargetOrigins,
  sanitizeEmbedBrowserUrl,
} from "./embedBridge";
import { EmbedTopBar } from "./EmbedTopBar";
import { getEmbedMessages, type EmbedMessages } from "./messages";

type EmbedPhase =
  | "waiting"
  | "exchanging"
  | "onboarding"
  | "project"
  | "project_error"
  | "blocked_standalone"
  | "blocked_origin"
  | "blocked_param"
  | "blocked_config"
  | "expired"
  | "forbidden_tenant"
  | "context_mismatch"
  | "cancelled";

type AspectOption = "9:16" | "16:9" | "1:1";
type DurationOption = "15" | "30";

function getAncestorOrigins(): ArrayLike<string> | undefined {
  if (typeof window === "undefined") return undefined;
  return window.location.ancestorOrigins;
}

function getBlockedCopy(
  phase: EmbedPhase,
  messages: EmbedMessages,
): { title: string; description: string } | null {
  switch (phase) {
    case "blocked_standalone":
      return {
        title: messages.blockedStandaloneTitle,
        description: messages.blockedStandaloneDescription,
      };
    case "blocked_origin":
      return {
        title: messages.blockedOriginTitle,
        description: messages.blockedOriginDescription,
      };
    case "blocked_param":
      return {
        title: messages.blockedParamTitle,
        description: messages.blockedParamDescription,
      };
    case "blocked_config":
      return {
        title: messages.blockedConfigTitle,
        description: messages.blockedConfigDescription,
      };
    case "expired":
      return {
        title: messages.expiredTitle,
        description: messages.expiredDescription,
      };
    case "forbidden_tenant":
      return {
        title: messages.forbiddenTenantTitle,
        description: messages.forbiddenTenantDescription,
      };
    case "context_mismatch":
      return {
        title: messages.contextMismatchTitle,
        description: messages.contextMismatchDescription,
      };
    case "cancelled":
      return {
        title: messages.cancelledTitle,
        description: messages.cancelledDescription,
      };
    default:
      return null;
  }
}

function detectInitialEmbedPhase(): EmbedPhase {
  if (typeof window === "undefined") return "waiting";
  if (findForbiddenCredentialParam(window.location.search, window.location.hash)) {
    return "blocked_param";
  }
  if (window.parent === window) {
    return "blocked_standalone";
  }
  return "waiting";
}

export function EmbedStudioPage() {
  const { locale, setLocale, t } = useI18n();
  const messages = getEmbedMessages(locale);

  const [phase, setPhase] = useState<EmbedPhase>(detectInitialEmbedPhase);
  const [allowedOrigins, setAllowedOrigins] = useState<string[]>([]);
  const [hostOrigin, setHostOrigin] = useState<string | null>(null);
  const [contextPointers, setContextPointers] = useState<EmbedContextPointers | null>(null);
  const [boundProject, setBoundProject] = useState<StudioProjectDetailOutput | null>(null);
  const [pendingProjectId, setPendingProjectId] = useState<string | null>(null);
  const [products, setProducts] = useState<StudioProductListOutput["items"]>([]);

  const [title, setTitle] = useState("");
  const [titleError, setTitleError] = useState<string | null>(null);
  const [selectedProductId, setSelectedProductId] = useState("");
  const [duration, setDuration] = useState<DurationOption>("15");
  const [aspectRatio, setAspectRatio] = useState<AspectOption>("9:16");
  const [fastMode, setFastMode] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const [checkingDelivery, setCheckingDelivery] = useState(false);
  const [returning, setReturning] = useState(false);
  const [returned, setReturned] = useState(false);
  const [deliveryNotice, setDeliveryNotice] = useState<string | null>(null);

  const consumedRef = useRef(false);
  const initBlockedRef = useRef(phase === "blocked_param" || phase === "blocked_standalone");
  const allowedOriginsRef = useRef<string[]>([]);
  const activeTenantIdRef = useRef<string | null>(null);

  const loadBoundProject = useCallback(
    async (projectId: string, expectedPointers: EmbedContextPointers | null) => {
      try {
        const detail = await embedApi.getEmbedStudioProject(projectId);
        if (!contextPointersMatch(expectedPointers, detail.context_pointers)) {
          setPhase("context_mismatch");
          return;
        }
        if (detail.status === "cancelled") {
          setBoundProject(detail);
          setPhase("cancelled");
          return;
        }
        setBoundProject(detail);
        setContextPointers(normalizeContextPointers(detail.context_pointers));
        setPhase("project");
      } catch (err) {
        if (err instanceof ApiProblem && err.problem.status === 401) {
          setPhase("expired");
          return;
        }
        if (err instanceof ApiProblem && err.problem.status === 403) {
          setPhase("forbidden_tenant");
          return;
        }
        setPendingProjectId(projectId);
        setPhase("project_error");
      }
    },
    [],
  );

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    sanitizeEmbedBrowserUrl();
    if (initBlockedRef.current) {
      return () => {
        active = false;
        controller.abort();
      };
    }

    void (async () => {
      const config = await embedApi.fetchEmbedConfig(controller.signal);
      if (!active) return;
      const origins = parseAllowedFrameAncestors(config);
      if (origins.length === 0) {
        setPhase("blocked_config");
        return;
      }
      if (isAuxiliaryHostOriginMismatched(origins, getAncestorOrigins(), document.referrer)) {
        setPhase("blocked_origin");
        return;
      }
      allowedOriginsRef.current = origins;
      setAllowedOrigins(origins);
      const targets = resolveReadyTargetOrigins(origins, getAncestorOrigins());
      notifyParentEmbedReady(targets);
    })();

    const handleMessage = (event: MessageEvent) => {
      const parsed = parseHostEmbedMessage(event, allowedOriginsRef.current);
      if (!parsed) return;

      if (parsed.type === "cancel") {
        setPhase("cancelled");
        return;
      }

      if (consumedRef.current) return;
      consumedRef.current = true;

      if (parsed.locale) {
        setLocale(parsed.locale);
      }
      setHostOrigin(parsed.origin);
      setContextPointers(parsed.contextPointers);
      setPhase("exchanging");

      // Keep ticket strictly inside this local call frame; never put it in state, storage, or logs.
      const ephemeralTicket = parsed.ticket;
      void (async () => {
        try {
          const session = await embedApi.exchangeLaunchTicket(ephemeralTicket, {
            signal: controller.signal,
          });
          if (!active) return;
          activeTenantIdRef.current = session.active_tenant.tenant_id;

          if (
            parsed.contextPointers?.tenant_id &&
            parsed.contextPointers.tenant_id !== session.active_tenant.tenant_id
          ) {
            try {
              await embedApi.logoutEmbedSession({ signal: controller.signal });
            } catch {
              // Best-effort cleanup of the newly issued mismatched session cookie.
            }
            if (!active) return;
            activeTenantIdRef.current = null;
            setPhase("forbidden_tenant");
            return;
          }

          await embedApi.getEmbedCsrfToken(controller.signal);
          if (!active) return;

          if (parsed.projectId) {
            setPendingProjectId(parsed.projectId);
            await loadBoundProject(parsed.projectId, parsed.contextPointers);
            return;
          }

          setPhase("onboarding");
          try {
            const productPage = await embedApi.listEmbedProducts({ signal: controller.signal });
            if (active) {
              setProducts(productPage.items);
            }
          } catch {
            // Optional product selector gracefully falls back to unlinked creation.
          }
        } catch (err) {
          if (!active) return;
          if (err instanceof ApiProblem && (err.problem.status === 401 || err.problem.status === 410)) {
            setPhase("expired");
            return;
          }
          if (err instanceof ApiProblem && err.problem.status === 403) {
            setPhase("forbidden_tenant");
            return;
          }
          setPhase("expired");
        }
      })();
    };

    window.addEventListener("message", handleMessage);
    return () => {
      active = false;
      controller.abort();
      window.removeEventListener("message", handleMessage);
    };
  }, [loadBoundProject, setLocale]);

  const productOptions = useMemo(
    () => [
      { value: "", label: messages.productNoneOption },
      ...products.map((item) => ({ value: item.product_id, label: item.title })),
    ],
    [messages.productNoneOption, products],
  );

  const visibleContextSummary = useMemo(() => {
    const parts = formatVisibleContextParts(contextPointers);
    return parts.length > 0 ? parts.join(t("common.listSeparator")) : messages.sourceMatterEmpty;
  }, [contextPointers, messages.sourceMatterEmpty, t]);

  const handleCreateProject = async () => {
    const trimmedTitle = title.trim();
    if (!trimmedTitle) {
      setTitleError(messages.projectTitleRequired);
      return;
    }
    setTitleError(null);
    setCreateError(null);
    setSubmitting(true);
    try {
      const effectiveTenantId =
        contextPointers?.tenant_id ?? activeTenantIdRef.current ?? null;
      const payload: StudioProjectCreateInput = {
        title: trimmedTitle,
        product_id: selectedProductId ? selectedProductId : null,
        target_duration_seconds: duration === "30" ? 30 : 15,
        aspect_ratio: aspectRatio,
        fast_mode: fastMode,
        context_pointers: effectiveTenantId
          ? {
              tenant_id: effectiveTenantId,
              scope_id: contextPointers?.scope_id ?? null,
              matter_id: contextPointers?.matter_id ?? null,
              case_id: contextPointers?.case_id ?? null,
              metric_version: contextPointers?.metric_version ?? null,
            }
          : null,
      };
      const created = await embedApi.createEmbedStudioProject(payload, {
        idempotencyKey: `embed-create-${generateClientId()}`,
      });
      if (!contextPointersMatch(contextPointers, created.context_pointers)) {
        setPhase("context_mismatch");
        return;
      }
      setBoundProject(created);
      setContextPointers(normalizeContextPointers(created.context_pointers));
      setReturned(false);
      setDeliveryNotice(null);
      setPhase("project");
    } catch (err) {
      if (err instanceof ApiProblem && err.problem.status === 401) {
        setPhase("expired");
        return;
      }
      if (err instanceof ApiProblem && err.problem.status === 403) {
        setPhase("forbidden_tenant");
        return;
      }
      setCreateError(messages.createProjectError);
    } finally {
      setSubmitting(false);
    }
  };

  const handleRecheckDelivery = async () => {
    if (!boundProject) return;
    setCheckingDelivery(true);
    setDeliveryNotice(null);
    try {
      const refreshed = await embedApi.getEmbedStudioProject(boundProject.id);
      if (!contextPointersMatch(contextPointers, refreshed.context_pointers)) {
        setPhase("context_mismatch");
        return;
      }
      if (refreshed.status === "cancelled") {
        setBoundProject(refreshed);
        setPhase("cancelled");
        return;
      }
      setBoundProject(refreshed);
    } catch (err) {
      if (err instanceof ApiProblem && err.problem.status === 401) {
        setPhase("expired");
        return;
      }
      setDeliveryNotice(messages.envelopeErrorNotice);
    } finally {
      setCheckingDelivery(false);
    }
  };

  const handleReturnDeliverable = async () => {
    if (!boundProject || !hostOrigin || !boundProject.delivery_envelope_ready) return;
    setReturning(true);
    setDeliveryNotice(null);
    try {
      const envelope = await embedApi.getEmbedDeliveryEnvelope(boundProject.id);
      if (!contextPointersMatch(contextPointers, envelope.context_pointers)) {
        setDeliveryNotice(messages.envelopeMismatchNotice);
        return;
      }
      const sent = postDeliverableToHost(hostOrigin, allowedOrigins, envelope);
      if (sent) {
        setReturned(true);
      } else {
        setPhase("blocked_origin");
      }
    } catch (err) {
      if (err instanceof ApiProblem && err.problem.status === 401) {
        setPhase("expired");
        return;
      }
      setDeliveryNotice(messages.envelopeErrorNotice);
    } finally {
      setReturning(false);
    }
  };

  const canReturn = Boolean(
    phase === "project" && boundProject?.delivery_envelope_ready && hostOrigin,
  );
  const blockedCopy = getBlockedCopy(phase, messages);

  return (
    <EmbedProvider isEmbedded hostOrigin={hostOrigin} contextPointers={contextPointers}>
      <div className="flex min-h-screen flex-col bg-surface-canvas text-on-surface">
        <EmbedTopBar
          messages={messages}
          contextPointers={contextPointers}
          canReturn={canReturn}
          isReturning={returning}
          onReturn={() => {
            void handleReturnDeliverable();
          }}
        />

        <main
          id="main-content"
          data-testid="embed-studio-page"
          className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-lg p-page-padding"
        >
          {phase === "waiting" || phase === "exchanging" ? (
            <Card>
              <CardHeader>
                <CardTitle>
                  {phase === "exchanging" ? messages.exchangingTitle : messages.waitingTitle}
                </CardTitle>
              </CardHeader>
              <CardContent>
                <div
                  role="status"
                  aria-busy="true"
                  className="flex flex-col gap-md"
                  data-testid="embed-loading-state"
                >
                  <p className="m-0 text-body text-on-surface-body">
                    {phase === "exchanging"
                      ? messages.exchangingDescription
                      : messages.waitingDescription}
                  </p>
                  <div className="studio-skeleton-pulse h-5 w-1/2 rounded-sm bg-surface-soft" />
                  <div className="studio-skeleton-pulse h-4 w-2/3 rounded-sm bg-surface-soft" />
                </div>
              </CardContent>
            </Card>
          ) : null}

          {blockedCopy ? (
            <Card data-testid="embed-blocked-card">
              <CardContent className="pt-card-padding">
                <div
                  role="alert"
                  className="flex items-start gap-sm rounded-md border border-risk-line bg-risk-soft p-lg text-risk"
                >
                  <AlertCircle className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
                  <div className="flex flex-col gap-xs">
                    <h1 className="m-0 text-card-title text-risk">{blockedCopy.title}</h1>
                    <p className="m-0 text-body-sm text-risk">{blockedCopy.description}</p>
                  </div>
                </div>
              </CardContent>
            </Card>
          ) : null}

          {phase === "project_error" && pendingProjectId ? (
            <Card data-testid="embed-project-error-card">
              <CardContent className="flex flex-col gap-md pt-card-padding">
                <div
                  role="alert"
                  className="flex items-start gap-sm rounded-md border border-risk-line bg-risk-soft p-lg text-risk"
                >
                  <AlertCircle className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
                  <div className="flex flex-col gap-xs">
                    <h1 className="m-0 text-card-title text-risk">
                      {messages.projectLoadErrorTitle}
                    </h1>
                    <p className="m-0 text-body-sm text-risk">
                      {messages.projectLoadErrorDescription}
                    </p>
                  </div>
                </div>
                <div>
                  <SecondaryButton
                    onClick={() => {
                      void loadBoundProject(pendingProjectId, contextPointers);
                    }}
                  >
                    <RefreshCw className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{messages.retryLoadProjectButton}</span>
                  </SecondaryButton>
                </div>
              </CardContent>
            </Card>
          ) : null}

          {phase === "onboarding" ? (
            <Card data-testid="embed-onboarding-card">
              <CardHeader>
                <h1 className="m-0 text-page-title text-on-surface">{messages.onboardingTitle}</h1>
              </CardHeader>
              <CardContent className="flex flex-col gap-lg">
                <p className="m-0 text-body text-on-surface-body">
                  {messages.onboardingDescription}
                </p>

                <SurfaceWell className="flex flex-col gap-xs">
                  <span className="text-label-sm font-medium text-on-surface">
                    {messages.sourceMatterPrefix}
                  </span>
                  <span className="text-body-sm text-on-surface-body" data-testid="embed-onboarding-context">
                    {visibleContextSummary}
                  </span>
                </SurfaceWell>

                <form
                  className="flex flex-col gap-md"
                  onSubmit={(event) => {
                    event.preventDefault();
                    void handleCreateProject();
                  }}
                >
                  <TextInput
                    id="embed-project-title"
                    label={messages.projectTitleLabel}
                    placeholder={messages.projectTitlePlaceholder}
                    value={title}
                    error={titleError ?? undefined}
                    onChange={(event) => {
                      setTitle(event.target.value);
                      if (titleError) setTitleError(null);
                    }}
                    disabled={submitting}
                  />

                  <div className="flex flex-col gap-1.5">
                    <label htmlFor="embed-product-select" className="text-label text-on-surface-body">
                      {messages.productLabel}
                    </label>
                    <CustomSelect
                      id="embed-product-select"
                      ariaLabel={messages.productLabel}
                      options={productOptions}
                      value={selectedProductId}
                      onChange={setSelectedProductId}
                      disabled={submitting}
                      className="w-full"
                    />
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <span className="text-label text-on-surface-body">{messages.durationLabel}</span>
                    <SegmentedControl<DurationOption>
                      ariaLabel={messages.durationLabel}
                      value={duration}
                      onChange={setDuration}
                      options={[
                        { value: "15", label: messages.duration15 },
                        { value: "30", label: messages.duration30 },
                      ]}
                    />
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <span className="text-label text-on-surface-body">{messages.aspectRatioLabel}</span>
                    <SegmentedControl<AspectOption>
                      ariaLabel={messages.aspectRatioLabel}
                      value={aspectRatio}
                      onChange={setAspectRatio}
                      options={[
                        { value: "9:16", label: "9:16" },
                        { value: "16:9", label: "16:9" },
                        { value: "1:1", label: "1:1" },
                      ]}
                    />
                  </div>

                  <CustomCheckbox
                    id="embed-fast-mode"
                    checked={fastMode}
                    onChange={setFastMode}
                    label={messages.fastModeLabel}
                    disabled={submitting}
                  />

                  {createError ? (
                    <div
                      role="alert"
                      className="rounded-md border border-risk-line bg-risk-soft p-md text-body-sm text-risk"
                    >
                      {createError}
                    </div>
                  ) : null}

                  <div className="pt-xs">
                    <PrimaryButton
                      type="submit"
                      data-testid="embed-create-project-btn"
                      disabled={submitting}
                    >
                      {submitting ? messages.creatingProjectButton : messages.createProjectButton}
                    </PrimaryButton>
                  </div>
                </form>
              </CardContent>
            </Card>
          ) : null}

          {phase === "project" && boundProject ? (
            <Card data-testid="embed-project-card">
              <CardHeader className="flex flex-row items-center justify-between gap-sm">
                <h1 className="m-0 text-page-title text-on-surface">{boundProject.title}</h1>
                <StatusBadge
                  variant={
                    boundProject.delivery_envelope_ready
                      ? "success"
                      : boundProject.status === "failed"
                        ? "risk"
                        : "neutral"
                  }
                >
                  {messages.projectStatusLabels[boundProject.status] ?? boundProject.status}
                </StatusBadge>
              </CardHeader>
              <CardContent className="flex flex-col gap-md">
                <SurfaceWell className="grid grid-cols-1 gap-sm text-body-sm sm:grid-cols-3">
                  <div>
                    <span className="block text-caption text-on-surface-body">
                      {messages.projectStatusLabel}
                    </span>
                    <span className="font-medium text-on-surface">
                      {messages.projectStatusLabels[boundProject.status] ?? boundProject.status}
                    </span>
                  </div>
                  <div>
                    <span className="block text-caption text-on-surface-body">
                      {messages.projectDurationLabel}
                    </span>
                    <span className="font-medium text-on-surface tabular-nums">
                      {boundProject.target_duration_seconds === 30
                        ? messages.duration30
                        : messages.duration15}
                    </span>
                  </div>
                  <div>
                    <span className="block text-caption text-on-surface-body">
                      {messages.projectAspectLabel}
                    </span>
                    <span className="font-medium text-on-surface tabular-nums">
                      {boundProject.aspect_ratio}
                    </span>
                  </div>
                </SurfaceWell>

                <p className="m-0 text-body text-on-surface-body">
                  {boundProject.delivery_envelope_ready
                    ? messages.projectReadyHint
                    : boundProject.status === "reconciling"
                      ? messages.projectReconcilingHint
                      : messages.projectPendingHint}
                </p>

                <p className="m-0 text-caption text-on-surface-muted">
                  {messages.handbackChannelNote}
                </p>

                {deliveryNotice ? (
                  <div
                    role="alert"
                    className="rounded-md border border-risk-line bg-risk-soft p-md text-body-sm text-risk"
                  >
                    {deliveryNotice}
                  </div>
                ) : null}

                {returned ? (
                  <div
                    role="status"
                    data-testid="embed-return-success"
                    className="flex items-start gap-sm rounded-md border border-chart-steel-tertiary bg-primary-soft p-md text-primary"
                  >
                    <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
                    <div className="flex flex-col gap-xs">
                      <span className="text-label font-semibold">{messages.returnSuccessTitle}</span>
                      <span className="text-body-sm">{messages.returnSuccessBody}</span>
                    </div>
                  </div>
                ) : null}

                <div className="flex flex-wrap items-center gap-sm">
                  <SecondaryButton
                    data-testid="embed-recheck-delivery-btn"
                    disabled={checkingDelivery}
                    onClick={() => {
                      void handleRecheckDelivery();
                    }}
                  >
                    <RefreshCw className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{messages.recheckDeliveryButton}</span>
                  </SecondaryButton>

                  <PrimaryButton
                    data-testid="embed-card-return-btn"
                    disabled={!canReturn || returning}
                    onClick={() => {
                      void handleReturnDeliverable();
                    }}
                  >
                    {returning ? messages.returningButton : messages.returnToHostButton}
                  </PrimaryButton>
                </div>
              </CardContent>
            </Card>
          ) : null}
        </main>
      </div>
    </EmbedProvider>
  );
}

export default EmbedStudioPage;
