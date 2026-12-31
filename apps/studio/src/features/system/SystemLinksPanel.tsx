import { useQuery } from "@tanstack/react-query";
import { AlertCircle, ExternalLink, HelpCircle, Info, ShieldCheck } from "lucide-react";

import { ApiProblem } from "../../api/http";
import { SecondaryButton } from "../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/Card";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { SurfaceWell } from "../../components/ui/SurfaceWell";
import { PRODUCT_IDENTITY } from "../../config/productIdentity";
import { useI18n } from "../../i18n/useI18n";
import { getSystemMessages } from "./messages";
import { isSafeExternalUrl, STUDIO_APP_VERSION, systemApi } from "./systemApi";

export function SystemLinksPanel({ enabled = true }: { enabled?: boolean }) {
  const { locale } = useI18n();
  const m = getSystemMessages(locale);

  const metadataQuery = useQuery({
    queryKey: ["studio", "system", "metadata"],
    queryFn: ({ signal }) => systemApi.getMetadata({ signal }),
    enabled,
    staleTime: 60_000,
  });

  if (metadataQuery.isLoading) {
    return (
      <div className="grid grid-cols-1 gap-card-gap md:grid-cols-2">
        <SkeletonCard variant="list" />
        <SkeletonCard variant="list" />
      </div>
    );
  }

  const isForbidden =
    metadataQuery.error instanceof ApiProblem && metadataQuery.error.problem.status === 403;

  if (isForbidden) {
    return (
      <Card>
        <div role="alert" className="flex flex-col gap-xs text-risk">
          <h2 className="m-0 text-section-title text-risk">{m.forbiddenTitle}</h2>
          <p className="m-0 text-body-sm text-on-surface-body">{m.forbiddenDescription}</p>
        </div>
      </Card>
    );
  }

  const links = metadataQuery.data?.links;
  const helpUrl = isSafeExternalUrl(links?.help_url) ? links.help_url : null;
  const termsUrl = isSafeExternalUrl(links?.terms_url) ? links.terms_url : null;
  const privacyUrl = isSafeExternalUrl(links?.privacy_url) ? links.privacy_url : null;
  const productName =
    locale === "en-US" ? PRODUCT_IDENTITY.display_name_en : PRODUCT_IDENTITY.display_name_zh;

  return (
    <div className="flex flex-col gap-card-gap">
      {metadataQuery.isError ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-well-py text-body-sm text-risk"
        >
          <span className="inline-flex items-center gap-sm">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{m.loadError}</span>
          </span>
          <SecondaryButton size="sm" onClick={() => void metadataQuery.refetch()}>
            {m.retry}
          </SecondaryButton>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-card-gap lg:grid-cols-2">
        <Card>
          <CardHeader>
            <span className="inline-flex items-center gap-sm">
              <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-surface-soft text-primary">
                <HelpCircle className="h-4 w-4" aria-hidden="true" />
              </span>
              <CardTitle>{m.helpTitle}</CardTitle>
            </span>
          </CardHeader>
          <CardContent className="flex flex-col gap-md">
            <p className="m-0 text-body-sm text-on-surface-body">{m.helpDescription}</p>
            {helpUrl ? (
              <div>
                <a
                  href={helpUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="studio-transition-fast inline-flex h-btn-height items-center gap-sm rounded-sm border border-border-strong bg-surface px-md text-label text-on-surface no-underline hover:border-primary hover:text-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                >
                  <span>{m.helpAction}</span>
                  <ExternalLink className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                </a>
              </div>
            ) : (
              <SurfaceWell className="text-body-sm text-on-surface-body">
                {m.helpUnconfigured}
              </SurfaceWell>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <span className="inline-flex items-center gap-sm">
              <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-surface-soft text-primary">
                <Info className="h-4 w-4" aria-hidden="true" />
              </span>
              <CardTitle>{m.aboutTitle}</CardTitle>
            </span>
            <StatusBadge variant="provisional" showIcon={false}>
              {STUDIO_APP_VERSION}
            </StatusBadge>
          </CardHeader>
          <CardContent>
            <dl className="m-0 grid grid-cols-1 gap-sm text-body-sm sm:grid-cols-2">
              <SurfaceWell className="flex flex-col gap-xs">
                <dt className="text-caption text-on-surface-muted">{m.aboutProductLabel}</dt>
                <dd className="m-0 font-semibold text-on-surface">{productName}</dd>
              </SurfaceWell>
              <SurfaceWell className="flex flex-col gap-xs">
                <dt className="text-caption text-on-surface-muted">{m.aboutVersionLabel}</dt>
                <dd className="m-0 font-semibold text-on-surface tabular-nums">
                  {STUDIO_APP_VERSION}
                </dd>
              </SurfaceWell>
              <SurfaceWell className="flex flex-col gap-xs">
                <dt className="text-caption text-on-surface-muted">{m.aboutBuildLabel}</dt>
                <dd className="m-0 font-semibold text-on-surface">{PRODUCT_IDENTITY.short_mark}</dd>
              </SurfaceWell>
              <SurfaceWell className="flex flex-col gap-xs">
                <dt className="text-caption text-on-surface-muted">{m.aboutDescriptionLabel}</dt>
                <dd className="m-0 text-on-surface-body">
                  {locale === "en-US" ? m.aboutDescription : PRODUCT_IDENTITY.description_zh}
                </dd>
              </SurfaceWell>
            </dl>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <span className="inline-flex items-center gap-sm">
            <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-surface-soft text-primary">
              <ShieldCheck className="h-4 w-4" aria-hidden="true" />
            </span>
            <CardTitle>{m.legalTitle}</CardTitle>
          </span>
        </CardHeader>
        <CardContent className="flex flex-col gap-md">
          <p className="m-0 text-body-sm text-on-surface-body">{m.legalDescription}</p>
          <div className="grid grid-cols-1 gap-sm sm:grid-cols-2">
            <SurfaceWell className="flex items-center justify-between gap-sm">
              <span className="text-label text-on-surface">{m.termsLabel}</span>
              {termsUrl ? (
                <a
                  href={termsUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={`${m.termsLabel} (${m.openExternalLink})`}
                  className="inline-flex items-center gap-xs text-label-sm font-semibold text-primary no-underline hover:text-primary-hover focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                >
                  <span>{m.termsLabel}</span>
                  <ExternalLink className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                </a>
              ) : (
                <span className="text-caption text-on-surface-body">{m.linkUnconfigured}</span>
              )}
            </SurfaceWell>
            <SurfaceWell className="flex items-center justify-between gap-sm">
              <span className="text-label text-on-surface">{m.privacyLabel}</span>
              {privacyUrl ? (
                <a
                  href={privacyUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={`${m.privacyLabel} (${m.openExternalLink})`}
                  className="inline-flex items-center gap-xs text-label-sm font-semibold text-primary no-underline hover:text-primary-hover focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                >
                  <span>{m.privacyLabel}</span>
                  <ExternalLink className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                </a>
              ) : (
                <span className="text-caption text-on-surface-body">{m.linkUnconfigured}</span>
              )}
            </SurfaceWell>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
