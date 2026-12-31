import { Check, CircleDot, XCircle } from "lucide-react";

import { SecondaryButton, PrimaryButton } from "../../../../components/ui/Button";
import { Card } from "../../../../components/ui/Card";
import { StatusBadge } from "../../../../components/ui/StatusBadge";
import { cn } from "../../../../lib/utils";
import { getGateStatusVariant } from "../../shared/statusMap";
import type { GateKey, GateStateSummary } from "../../shared/types";
import { interpolate, useWorkspaceMessages, type WorkspaceMessages } from "../workspaceMessages";

const ORDERED_GATES: GateKey[] = ["script", "keyframes", "clips", "final"];

function gateLabel(key: GateKey, m: WorkspaceMessages): string {
  switch (key) {
    case "script":
      return m.gateScript;
    case "keyframes":
      return m.gateKeyframes;
    case "clips":
      return m.gateClips;
    case "final":
      return m.gateFinal;
  }
}

function gateStatusLabel(status: GateStateSummary["status"], m: WorkspaceMessages): string {
  switch (status) {
    case "approved":
      return m.statusApproved;
    case "awaiting_decision":
      return m.statusAwaitingGate;
    case "revise":
      return m.statusRevise;
    case "rejected":
      return m.statusRejected;
    default:
      return m.statusPending;
  }
}

export interface GateStepperProps {
  gates: GateStateSummary[];
  disabled?: boolean;
  onApprove: (gateKey: GateKey) => void;
  onRequestRevise: (gateKey: GateKey) => void;
}

/**
 * Four-stage manual review gate stepper (F0 G-03).
 * Uses semantic <ol> + <li> (never aria-label on a roleless div) and respects G-14/G-15.
 */
export function GateStepper({
  gates,
  disabled = false,
  onApprove,
  onRequestRevise,
}: GateStepperProps) {
  const m = useWorkspaceMessages();
  const byKey = new Map<GateKey, GateStateSummary>();
  for (const gate of gates) {
    byKey.set(gate.gate_key, gate);
  }

  const awaitingGate = ORDERED_GATES.find(
    (key) => byKey.get(key)?.status === "awaiting_decision",
  );

  return (
    <Card compact className="flex flex-col gap-md">
      <ol
        aria-label={m.gatesRegionLabel}
        className="m-0 grid list-none grid-cols-2 gap-sm p-0 lg:grid-cols-4"
      >
        {ORDERED_GATES.map((key, index) => {
          const gate = byKey.get(key) ?? {
            gate_key: key,
            status: "pending" as const,
            updated_at: null,
          };
          const isApproved = gate.status === "approved";
          const isAwaiting = gate.status === "awaiting_decision";
          const isRejected = gate.status === "rejected" || gate.status === "revise";
          const label = gateLabel(key, m);

          return (
            <li
              key={key}
              aria-current={isAwaiting ? "step" : undefined}
              data-gate-key={key}
              data-gate-status={gate.status}
              className={cn(
                "flex items-center gap-sm rounded-lg border px-md py-sm",
                isApproved
                  ? "border-chart-steel-tertiary bg-primary-soft"
                  : isAwaiting
                    ? "border-primary bg-surface"
                    : isRejected
                      ? "border-risk-line bg-risk-soft"
                      : "border-border bg-surface-canvas",
              )}
            >
              <span
                className={cn(
                  "inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-label-sm font-semibold tabular-nums",
                  isApproved
                    ? "bg-primary text-on-primary"
                    : isAwaiting
                      ? "bg-primary-soft text-primary"
                      : isRejected
                        ? "bg-risk text-on-primary"
                        : "bg-comp-neutral-soft text-on-surface-body",
                )}
              >
                {isApproved ? (
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                ) : isAwaiting ? (
                  <CircleDot className="h-3.5 w-3.5" aria-hidden="true" />
                ) : isRejected ? (
                  <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  index + 1
                )}
              </span>

              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center justify-between gap-xs">
                  <span className="text-label font-semibold text-on-surface">{label}</span>
                  <StatusBadge variant={getGateStatusVariant(gate.status)} showIcon={false}>
                    {gateStatusLabel(gate.status, m)}
                  </StatusBadge>
                </div>
                <span
                  className={cn(
                    "text-caption tabular-nums",
                    isApproved ? "text-primary" : isRejected ? "text-risk" : "text-on-surface-muted",
                  )}
                >
                  {interpolate(m.gateStepNumberLabel, { index: index + 1 })}
                </span>
              </div>
            </li>
          );
        })}
      </ol>

      {awaitingGate ? (
        <div className="flex flex-wrap items-center justify-between gap-sm border-t border-border pt-sm">
          <span className="text-body-sm font-medium text-on-surface">
            {interpolate(m.gateAwaitingHint, { gate: gateLabel(awaitingGate, m) })}
          </span>
          <div className="flex flex-wrap items-center gap-sm">
            <SecondaryButton
              size="sm"
              variant="destructive"
              disabled={disabled}
              onClick={() => onRequestRevise(awaitingGate)}
              data-testid={`gate-revise-${awaitingGate}`}
            >
              {m.gateReviseButton}
            </SecondaryButton>
            <PrimaryButton
              size="sm"
              disabled={disabled}
              onClick={() => onApprove(awaitingGate)}
              data-testid={`gate-approve-${awaitingGate}`}
            >
              <Check className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{m.gateApproveButton}</span>
            </PrimaryButton>
          </div>
        </div>
      ) : null}
    </Card>
  );
}
