import { AlertCircle, Check, Lock, X } from "lucide-react";
import type { RefObject } from "react";
import { Link } from "react-router-dom";

import type { FactStatus, StudioProductDetailOutput } from "../../../api/types";
import { NeutralBadge, RiskBadge } from "../../../components/ui/Badge";
import { SecondaryButton } from "../../../components/ui/Button";
import { CustomCheckbox } from "../../../components/ui/CustomCheckbox";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { cn } from "../../../lib/utils";
import { pluralEn } from "../../shared/pluralize";
import { useProductsMessages } from "../messages";

export type StudioFactItem = StudioProductDetailOutput["facts"][number];

const MAX_DISPLAYED_REFERENCED_PROJECTS = 5;

export interface SellingPointRowProps {
  fact: StudioFactItem;
  selected: boolean;
  highlighted: boolean;
  busy: boolean;
  rowRef?: RefObject<HTMLDivElement | null>;
  onSelectChange: (checked: boolean) => void;
  onRequestTransition: (fact: StudioFactItem, nextStatus: FactStatus) => void;
}

export function SellingPointRow({
  fact,
  selected,
  highlighted,
  busy,
  rowRef,
  onSelectChange,
  onRequestTransition,
}: SellingPointRowProps) {
  const { t, formatCount } = useProductsMessages();
  const isLocked = fact.status === "locked";
  const isProposed = fact.status === "proposed";
  const isRejected = fact.status === "rejected";
  const isConfirmed = fact.status === "confirmed";
  const isSourceField = fact.evidence_kind === "source_field";

  const referencedList = (fact.referenced_projects ?? []).slice(0, MAX_DISPLAYED_REFERENCED_PROJECTS);
  const totalRefCount = fact.referenced_project_count ?? referencedList.length;
  const remainingCount = Math.max(0, totalRefCount - referencedList.length);

  return (
    <div
      ref={rowRef}
      id={`fact-${fact.id}`}
      tabIndex={highlighted ? -1 : undefined}
      data-testid={`fact-row-${fact.id}`}
      data-highlighted={highlighted ? "true" : "false"}
      className={cn(
        "studio-transition-fast flex flex-col gap-sm rounded-lg border px-md py-md transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
        highlighted
          ? "border-primary bg-primary-soft"
          : isProposed
            ? "border-border-strong bg-surface"
            : "border-border bg-surface",
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-md">
        <div className="flex min-w-0 flex-1 items-start gap-sm">
          <div className="pt-0.5">
            <CustomCheckbox
              checked={selected}
              onChange={onSelectChange}
              disabled={isLocked || busy}
              ariaLabel={t("rowSelectLabel", { claim: fact.claim })}
            />
          </div>

          <div className="flex min-w-0 flex-1 flex-col gap-xs">
            <div className="flex flex-wrap items-center gap-xs">
              <p
                data-verbatim="true"
                className="m-0 text-body font-medium text-on-surface"
              >
                {fact.claim}
              </p>
              {isConfirmed ? (
                <StatusBadge variant="success">{t("statusConfirmed")}</StatusBadge>
              ) : isLocked ? (
                <StatusBadge variant="provisional" showIcon={false}>
                  <Lock className="h-3 w-3 shrink-0" aria-hidden="true" />
                  <span>{t("statusLocked")}</span>
                </StatusBadge>
              ) : isRejected ? (
                <RiskBadge>{t("statusRejected")}</RiskBadge>
              ) : (
                <NeutralBadge>{t("statusProposed")}</NeutralBadge>
              )}
              <NeutralBadge>
                {isSourceField ? t("sourceFieldBadge") : t("sourceUserBadge")}
              </NeutralBadge>
            </div>

            {isProposed ? (
              <p className="m-0 flex items-center gap-xs text-caption text-on-surface-body">
                <AlertCircle className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
                <span>{t("unconfirmedWarning")}</span>
              </p>
            ) : null}

            {isRejected ? (
              <p className="m-0 flex items-center gap-xs text-caption text-risk">
                <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{t("rejectedWarning")}</span>
              </p>
            ) : null}

            <p className="m-0 text-caption text-on-surface-body">
              <span className="font-semibold">{t("evidencePrefix")}</span>
              <span data-verbatim="true">{fact.evidence_excerpt}</span>
            </p>

            <div className="flex flex-wrap items-center gap-xs text-caption text-on-surface-body">
              <span className="font-semibold">{t("referencedHeading")}</span>
              {referencedList.length > 0 ? (
                <>
                  {referencedList.map((proj) => (
                    <Link
                      key={proj.project_id}
                      to={`/projects/${proj.project_id}`}
                      className="rounded-sm bg-surface-soft px-xs py-0.5 text-caption text-primary no-underline hover:underline"
                    >
                      {proj.title}
                    </Link>
                  ))}
                  {remainingCount > 0 ? (
                    <NeutralBadge>
                      {t("referencedMoreTemplate", {
                        n: formatCount(remainingCount),
                        projectWord: pluralEn(remainingCount, "project"),
                      })}
                    </NeutralBadge>
                  ) : null}
                </>
              ) : totalRefCount > 0 ? (
                <NeutralBadge>
                  {t("referencedMoreTemplate", {
                    n: formatCount(totalRefCount),
                    projectWord: pluralEn(totalRefCount, "project"),
                  })}
                </NeutralBadge>
              ) : (
                <span>{t("referencedNone")}</span>
              )}
            </div>
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-xs">
          <SecondaryButton
            size="sm"
            disabled={isLocked || isConfirmed || busy}
            onClick={() => onRequestTransition(fact, "confirmed")}
          >
            <Check className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t("actionConfirm")}</span>
          </SecondaryButton>

          <SecondaryButton
            size="sm"
            disabled={isLocked || isRejected || busy}
            onClick={() => onRequestTransition(fact, "rejected")}
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t("actionReject")}</span>
          </SecondaryButton>

          <SecondaryButton
            size="sm"
            disabled={isLocked || isRejected || busy}
            onClick={() => onRequestTransition(fact, "locked")}
          >
            <Lock className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t("actionLock")}</span>
          </SecondaryButton>
        </div>
      </div>
    </div>
  );
}
