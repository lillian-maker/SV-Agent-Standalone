import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  ApiProblem,
  api,
  type PendingReconciliationItem,
  type ReconciliationResolution,
} from "../api/client";

const OPERATION_LABELS: Record<string, string> = {
  video: "视频",
  image: "图像",
  tts: "配音",
};

const RESOLUTION_LABELS: Record<ReconciliationResolution, string> = {
  attach_task_id: "录入外部任务号（恢复轮询）",
  confirm_not_charged: "确认未扣费（解冻重试）",
};

let idempotencyCounter = 0;

function generateIdempotencyKey(prefix: string): string {
  const cryptoObj =
    typeof globalThis !== "undefined" ? globalThis.crypto : undefined;
  if (cryptoObj && typeof cryptoObj.randomUUID === "function") {
    return `${prefix}-${cryptoObj.randomUUID()}`;
  }
  idempotencyCounter += 1;
  return `${prefix}-${Date.now()}-${idempotencyCounter}`;
}

function errorText(error: unknown): string {
  if (error instanceof ApiProblem) return error.problem.detail;
  if (error instanceof Error) return error.message;
  return "对账请求失败，请稍后重试。";
}

function itemKey(item: PendingReconciliationItem): string {
  return item.attempt_id ?? `legacy-${item.legacy_attempt_sequence ?? "unknown"}`;
}

export interface VideoStepReconciliationPanelProps {
  projectId: string;
  onReconciled?: () => void;
}

export function VideoStepReconciliationPanel({
  projectId,
  onReconciled,
}: VideoStepReconciliationPanelProps) {
  const queryClient = useQueryClient();
  const [operator, setOperator] = useState("");
  const [evidence, setEvidence] = useState("");
  const [externalTaskId, setExternalTaskId] = useState("");
  const [resolution, setResolution] =
    useState<ReconciliationResolution>("confirm_not_charged");
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);

  const reconciliations = useQuery({
    queryKey: ["video-project-reconciliations", projectId],
    queryFn: () => api.getVideoProjectReconciliations(projectId),
    enabled: Boolean(projectId),
  });

  const pending = reconciliations.data?.pending ?? [];
  const records = reconciliations.data?.records ?? [];
  const activeItem =
    pending.find((item) => itemKey(item) === selectedKey) ?? pending[0] ?? null;
  const effectiveResolution: ReconciliationResolution =
    activeItem?.operation === "tts" ? "confirm_not_charged" : resolution;

  const submit = useMutation({
    mutationFn: async (item: PendingReconciliationItem) => {
      const trimmedOperator = operator.trim();
      const trimmedEvidence = evidence.trim();
      const trimmedTaskId = externalTaskId.trim();
      if (!trimmedOperator) {
        throw new Error("请填写操作人标识。");
      }
      if (!trimmedEvidence) {
        throw new Error("请填写对账依据（如账单流水/控制台查询结果）。");
      }
      if (effectiveResolution === "attach_task_id" && !trimmedTaskId) {
        throw new Error("请填写外部任务号。");
      }
      const key = generateIdempotencyKey(`reconcile-${itemKey(item)}`);
      return api.reconcileVideoProjectStep(
        projectId,
        {
          attempt_id: item.attempt_id,
          legacy_attempt_sequence: item.legacy_attempt_sequence,
          resolution: effectiveResolution,
          external_task_id:
            effectiveResolution === "attach_task_id" ? trimmedTaskId : null,
          operator: trimmedOperator,
          evidence: trimmedEvidence,
        },
        key,
      );
    },
    onSuccess: () => {
      setLocalError(null);
      setExternalTaskId("");
      setEvidence("");
      setSelectedKey(null);
      void queryClient.invalidateQueries({
        queryKey: ["video-project-reconciliations", projectId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["video-project", projectId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["video-project-budget", projectId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["video-project-receipts", projectId],
      });
      onReconciled?.();
    },
    onError: (err) => {
      setLocalError(errorText(err));
    },
  });

  if (reconciliations.isPending) {
    return <p className="provider-notice">正在读取待对账记录…</p>;
  }
  if (reconciliations.isError) {
    return (
      <p className="provider-error">
        对账记录读取失败：{errorText(reconciliations.error)}
      </p>
    );
  }

  return (
    <section
      className="reconciliation-panel"
      aria-label="人工对账面板"
    >
      <h3>人工对账</h3>
      {pending.length === 0 ? (
        <p className="provider-notice">当前没有待对账的未知提交。</p>
      ) : (
        <>
          {pending.length > 1 && (
            <label>
              选择待对账项
              <select
                value={activeItem ? itemKey(activeItem) : ""}
                onChange={(event) => {
                  setSelectedKey(event.target.value);
                  setLocalError(null);
                }}
              >
                {pending.map((item) => (
                  <option key={itemKey(item)} value={itemKey(item)}>
                    {OPERATION_LABELS[item.operation] ?? item.operation} ·{" "}
                    {item.step_key}
                  </option>
                ))}
              </select>
            </label>
          )}
          {activeItem && (
            <div className="reconciliation-form">
              <p className="provider-notice">
                待对账：{OPERATION_LABELS[activeItem.operation] ?? activeItem.operation}
                （{activeItem.step_key}）
                {activeItem.error_code ? ` · ${activeItem.error_code}` : ""}
              </p>
              <label>
                对账结论
                <select
                  value={effectiveResolution}
                  onChange={(event) =>
                    setResolution(event.target.value as ReconciliationResolution)
                  }
                >
                  {activeItem.operation !== "tts" && (
                    <option value="attach_task_id">
                      {RESOLUTION_LABELS.attach_task_id}
                    </option>
                  )}
                  <option value="confirm_not_charged">
                    {RESOLUTION_LABELS.confirm_not_charged}
                  </option>
                </select>
              </label>
              {effectiveResolution === "attach_task_id" && (
                <label>
                  外部任务号
                  <input
                    value={externalTaskId}
                    placeholder="填写供应商返回的 task_id"
                    onChange={(event) => setExternalTaskId(event.target.value)}
                  />
                </label>
              )}
              <label>
                操作人
                <input
                  value={operator}
                  placeholder="例如：ops-alice"
                  onChange={(event) => setOperator(event.target.value)}
                />
              </label>
              <label>
                对账依据
                <textarea
                  rows={2}
                  value={evidence}
                  placeholder="填写控制台查询结果或账单核对说明"
                  onChange={(event) => setEvidence(event.target.value)}
                />
              </label>
              <button
                className="button button-primary"
                type="button"
                disabled={submit.isPending}
                onClick={() => {
                  setLocalError(null);
                  submit.mutate(activeItem);
                }}
              >
                {submit.isPending ? "提交对账中…" : "提交人工对账"}
              </button>
              {localError && <p className="provider-error">{localError}</p>}
            </div>
          )}
        </>
      )}

      {records.length > 0 && (
        <div className="reconciliation-history">
          <h4>不可变对账记录</h4>
          <ul>
            {records.map((record) => (
              <li key={record.id}>
                <strong>
                  {OPERATION_LABELS[record.operation] ?? record.operation} ·{" "}
                  {record.step_key}
                </strong>{" "}
                — {RESOLUTION_LABELS[record.resolution]}（操作人：{record.operator}
                ）· 依据：{record.evidence}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
