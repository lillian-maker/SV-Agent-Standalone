import { useQuery } from "@tanstack/react-query";
import { Check, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { ApiProblem } from "../../../api/http";
import { PrimaryButton, SecondaryButton } from "../../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../../components/ui/Card";
import { ConfirmDialog } from "../../../components/ui/ConfirmDialog";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { SurfaceWell } from "../../../components/ui/SurfaceWell";
import { generateClientId } from "../../operationRecovery";
import { replicateApi } from "../api";
import type { ReplicateMessages } from "../messages";

export interface StoryboardReviewCardProps {
  storyboardId: string;
  m: ReplicateMessages;
  onApprovalChanged: () => void;
  onCreateProject: () => void;
  creatingProject: boolean;
  hasProject: boolean;
  onOpenProject: () => void;
  onError: (code: string, retryAfterSeconds?: number) => void;
}

/**
 * Inline storyboard review with secondary confirmation dialogs and anti-double-submit locks (Q6).
 */
export function StoryboardReviewCard({
  storyboardId,
  m,
  onApprovalChanged,
  onCreateProject,
  creatingProject,
  hasProject,
  onOpenProject,
  onError,
}: StoryboardReviewCardProps) {
  const [confirmDecision, setConfirmDecision] = useState<"approved" | "rejected" | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const approvalKeyRef = useRef<{ decision: "approved" | "rejected"; key: string } | null>(null);

  useEffect(() => {
    approvalKeyRef.current = null;
  }, [storyboardId]);

  const previewQuery = useQuery({
    queryKey: ["studio", "replicate-storyboard", storyboardId],
    queryFn: ({ signal }) => replicateApi.getStoryboard(storyboardId, { signal }),
    retry: false,
  });

  const approvalQuery = useQuery({
    queryKey: ["studio", "replicate-storyboard-approval", storyboardId],
    queryFn: ({ signal }) => replicateApi.getStoryboardApproval(storyboardId, { signal }),
    retry: false,
  });

  const approvalStatus = approvalQuery.data?.status ?? "unreviewed";
  const isApproved = approvalStatus === "approved";
  const isRejected = approvalStatus === "rejected";

  const handleConfirmDecision = async (decision: "approved" | "rejected") => {
    if (submitting) return;
    setSubmitting(true);
    const key =
      approvalKeyRef.current?.decision === decision
        ? approvalKeyRef.current.key
        : generateClientId();
    approvalKeyRef.current = { decision, key };
    try {
      await replicateApi.submitStoryboardApproval(
        storyboardId,
        { decision },
        { idempotencyKey: key },
      );
      approvalKeyRef.current = null;
      await approvalQuery.refetch();
      onApprovalChanged();
    } catch (err) {
      if (err instanceof ApiProblem) {
        onError(err.problem.code, err.problem.retry_after_seconds);
      } else {
        onError("GENERIC");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const shots = previewQuery.data?.shots ?? [];

  return (
    <Card data-testid="vr-storyboard-review-card">
      <CardHeader>
        <div className="flex flex-wrap items-center gap-sm">
          <CardTitle>{m.storyboardHeading}</CardTitle>
          <StatusBadge variant={isApproved ? "success" : isRejected ? "risk" : "neutral"}>
            {isApproved
              ? m.storyboardStatusApproved
              : isRejected
                ? m.storyboardStatusRejected
                : m.storyboardStatusPending}
          </StatusBadge>
        </div>

        <div className="flex flex-wrap items-center gap-sm">
          {!isApproved && !hasProject ? (
            <>
              <SecondaryButton
                size="sm"
                variant="destructive"
                disabled={submitting}
                onClick={() => setConfirmDecision("rejected")}
                data-testid="vr-storyboard-reject-btn"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{m.storyboardRejectBtn}</span>
              </SecondaryButton>
              <PrimaryButton
                size="sm"
                loading={submitting}
                disabled={submitting}
                onClick={() => setConfirmDecision("approved")}
                data-testid="vr-storyboard-approve-btn"
              >
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{m.storyboardApproveBtn}</span>
              </PrimaryButton>
            </>
          ) : null}

          {hasProject ? (
            <PrimaryButton size="sm" onClick={onOpenProject} data-testid="vr-open-project-btn">
              <span>{m.createProjectCreatedLink}</span>
            </PrimaryButton>
          ) : (
            <PrimaryButton
              size="sm"
              loading={creatingProject}
              disabled={!isApproved || creatingProject}
              aria-describedby={!isApproved ? "vr-create-project-disabled-hint" : undefined}
              onClick={onCreateProject}
              data-testid="vr-create-project-btn"
            >
              <span>{m.createProjectBtn}</span>
            </PrimaryButton>
          )}
        </div>
      </CardHeader>

      <CardContent className="flex flex-col gap-md">
        {!isApproved && !hasProject ? (
          <span
            id="vr-create-project-disabled-hint"
            className="text-caption text-on-surface-muted"
          >
            {m.createProjectDisabledHint}
          </span>
        ) : null}
        <span className="text-caption text-on-surface-muted">{m.scriptGateNote}</span>

        {shots.length > 0 ? (
          <div className="grid grid-cols-1 gap-sm md:grid-cols-2">
            {shots.map((shot) => {
              const durationSeconds = Math.max(0, shot.end_seconds - shot.start_seconds);
              return (
                <SurfaceWell key={shot.index} className="flex flex-col gap-xs">
                  <div className="flex items-center justify-between gap-sm">
                    <strong className="text-label font-semibold text-on-surface">
                      {`${m.storyboardShotPrefix} ${shot.index}`}
                    </strong>
                    <span className="text-caption text-on-surface-muted">
                      {`${durationSeconds} ${m.shotDurationSuffix}`}
                    </span>
                  </div>
                  <p className="m-0 text-body-sm text-on-surface-body">{shot.visual}</p>
                </SurfaceWell>
              );
            })}
          </div>
        ) : null}
      </CardContent>

      <ConfirmDialog
        open={confirmDecision === "approved"}
        onOpenChange={(open) => {
          if (!open) setConfirmDecision(null);
        }}
        title={m.storyboardApproveDialogTitle}
        description={m.storyboardApproveDialogDesc}
        confirmLabel={m.storyboardApproveBtn}
        onConfirm={() => {
          void handleConfirmDecision("approved");
        }}
      />

      <ConfirmDialog
        open={confirmDecision === "rejected"}
        onOpenChange={(open) => {
          if (!open) setConfirmDecision(null);
        }}
        title={m.storyboardRejectDialogTitle}
        description={m.storyboardRejectDialogDesc}
        variant="destructive"
        confirmLabel={m.storyboardRejectBtn}
        onConfirm={() => {
          void handleConfirmDecision("rejected");
        }}
      />
    </Card>
  );
}
