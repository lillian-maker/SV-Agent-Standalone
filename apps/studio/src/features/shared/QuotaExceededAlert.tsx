import { AlertCircle } from "lucide-react";
import { Link } from "react-router-dom";

import { useI18n } from "../../i18n/useI18n";
import { cn } from "../../lib/utils";
import { resolveQuotaErrorGuidance } from "./quotaErrors";

export interface QuotaExceededAlertProps {
  code: string | null | undefined;
  retryAfterSeconds?: number;
  quotaTimezone?: string | null;
  hideBillingLink?: boolean;
  className?: string;
  testId?: string;
}

/**
 * Global quota-exceeded alert banner (not gated by feature flags).
 * Shows which limit was hit, when it recovers (based on quota_timezone), and what the user can do.
 */
export function QuotaExceededAlert({
  code,
  retryAfterSeconds,
  quotaTimezone,
  hideBillingLink = false,
  className,
  testId = "quota-exceeded-alert",
}: QuotaExceededAlertProps) {
  const { locale } = useI18n();
  const guidance = resolveQuotaErrorGuidance(
    { code, retryAfterSeconds },
    locale,
    quotaTimezone,
  );
  if (!guidance) return null;

  return (
    <div
      role="alert"
      data-testid={testId}
      data-quota-code={guidance.canonicalCode}
      className={cn(
        "flex flex-col gap-xs rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk",
        className,
      )}
    >
      <div className="flex items-start gap-sm">
        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-risk" aria-hidden="true" />
        <div className="flex min-w-0 flex-col gap-xs">
          <strong className="text-label font-semibold text-risk">{guidance.title}</strong>
          <span className="text-body-sm text-on-surface-body">{guidance.recoveryText}</span>
          <span className="text-body-sm text-on-surface-body">{guidance.actionText}</span>
          {guidance.showBillingLink && !hideBillingLink ? (
            <Link
              to="/billing"
              className="mt-xs inline-flex w-fit text-label-sm font-medium text-primary underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
            >
              {guidance.billingLinkLabel}
            </Link>
          ) : null}
        </div>
      </div>
    </div>
  );
}
