import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import {
  api,
  type ApprovalDecision,
  type ApprovalGateKind,
  type ApprovalReplayProjection,
  type EvidenceArtifactType,
  type ReplayTimelineKind,
} from "../api/client";
import "../features/sv-agent/styles/approval-replay.css";

const artifactLabels: Record<EvidenceArtifactType, string> = {
  reference_bundle: "参考素材包",
  decomposition_map: "内容拆解图",
  pattern_hypothesis: "爆款机制假设",
  replication_plan: "复刻计划",
  fact_map: "事实绑定图",
  replication_contract: "复刻合同",
  adaptation_package: "品牌适配包",
  media_integrity_record: "媒体完整性记录",
  replication_finding: "复刻结论",
};

const decisionLabels: Record<ApprovalDecision, string> = {
  approve: "批准",
  reject: "拒绝",
  request_evidence: "请求补充证据",
  stop: "停止",
};

const timelineLabels: Record<ReplayTimelineKind, string> = {
  task_event: "Task 状态",
  plan_revision: "RunPlan",
  artifact_revision: "版本化产物",
  approval_request: "批准请求",
  tool_run: "ToolRun",
  decision: "人工决定",
};

const nonEffectLabels: Record<string, string> = {
  does_not_write_postgresql: "不会写入 PostgreSQL。",
  does_not_decide_approvals: "不会代替人工作出批准决定。",
  does_not_advance_task_or_run: "不会推进 Task 或 Run。",
  does_not_call_providers: "不会调用模型或其他供应商。",
  does_not_render_or_publish: "不会生成、渲染或发布视频。",
};

const gateKindLabels: Record<ApprovalGateKind, string> = {
  fact: "事实绑定门禁",
  replication_contract: "复刻合同门禁",
  storyboard: "Storyboard 门禁",
  reference_rights: "参考素材权利门禁",
  child_safety: "儿童安全门禁",
  media_integrity: "媒体完整性门禁",
  source_use: "来源使用范围门禁",
  originality: "原创性门禁",
  legal: "法务门禁",
  commercial: "商业门禁",
  platform: "平台门禁",
  deployment: "部署门禁",
  production: "生产发布门禁",
};

const statementKeyLabels: Record<string, string> = {
  code: "代码",
  condition: "条件",
  effect: "效果",
  field: "字段",
  limitation: "限制",
  message: "说明",
  proof_level: "证明级别",
  source_kind: "来源类型",
  state: "状态",
  status: "状态",
  summary: "摘要",
};

const statementValueLabels: Record<string, string> = {
  allow_next_read_only_stage: "允许进入下一个只读阶段",
  artifact_digest: "产物摘要",
  bounded: "已限定边界",
  close_storyboard_review: "关闭 Storyboard 复核",
  commercial_approval: "商业批准",
  local_review_only: "仅限本地复核",
  publish: "发布",
  reviewed: "已复核",
  superseded_scope: "已被取代的范围",
  task_revision: "Task 修订版本",
};

const statementPattern = /^([a-z_]+): (.+)$/;
const machineTokenPattern = /^[a-z0-9_.:-]+$/;

function StatementText({ statement }: { statement: string }) {
  const match = statementPattern.exec(statement);
  if (!match) {
    return <>{statement}</>;
  }
  const keyLabel = statementKeyLabels[match[1]];
  if (!keyLabel) {
    return <>{statement}</>;
  }
  const value = match[2];
  const valueLabel = statementValueLabels[value];
  if (valueLabel) {
    return <>{keyLabel}：{valueLabel}</>;
  }
  if (machineTokenPattern.test(value)) {
    return <>{keyLabel}：<code>{value}</code></>;
  }
  return <>{keyLabel}：{value}</>;
}

function formatTime(value: string) {
  return new Intl.DateTimeFormat("zh-CN", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

function ListBlock({
  title,
  items,
  empty,
}: {
  title: string;
  items: string[];
  empty: string;
}) {
  return (
    <div className="approval-list-block">
      <h4>{title}</h4>
      {items.length > 0 ? (
        <ul>{items.map((item, index) => <li key={`${item}:${index}`}><StatementText statement={item} /></li>)}</ul>
      ) : (
        <p>{empty}</p>
      )}
    </div>
  );
}

function ApprovalCard({
  approval,
}: {
  approval: ApprovalReplayProjection["approvals"][number];
}) {
  const artifactLabel =
    artifactLabels[approval.target_artifact_type] ?? approval.target_artifact_type;
  const rawStatements = [
    ...approval.predicted_effects,
    ...approval.explicit_non_effects,
    ...approval.evidence,
    ...approval.limitations,
    ...approval.stale_conditions,
  ];
  const stateLabel = approval.decision_state === "pending"
    ? "等待人工决定"
    : approval.decision
      ? decisionLabels[approval.decision]
      : "已记录决定";

  return (
    <article
      className={`approval-card approval-card-${approval.scope_state}`}
      aria-label={`${artifactLabel} v${approval.target_version}`}
    >
      <header>
        <div>
          <small>{gateKindLabels[approval.gate_kind] ?? "其他门禁"}</small>
          <h3>{artifactLabel} · v{approval.target_version}</h3>
        </div>
        <div className="approval-card-state">
          <strong>{stateLabel}</strong>
          {approval.scope_state === "stale" && (
            <span>已失效，仅保留历史事实</span>
          )}
        </div>
      </header>

      <div className="approval-card-grid">
        <ListBlock
          title="如果决定通过，会发生什么"
          items={approval.predicted_effects}
          empty="没有声明后续效果。"
        />
        <ListBlock
          title="无论如何都不会发生什么"
          items={approval.explicit_non_effects}
          empty="没有额外声明。"
        />
        <ListBlock title="判断依据" items={approval.evidence} empty="没有可展示的依据。" />
        <ListBlock title="已知限制" items={approval.limitations} empty="没有额外限制。" />
        <ListBlock
          title="何时失效"
          items={approval.stale_conditions}
          empty="没有声明失效条件。"
        />
      </div>

      <details className="approval-binding-details">
        <summary>查看版本绑定</summary>
        <dl>
          <div><dt>请求版本</dt><dd>v{approval.request_version}</dd></div>
          <div><dt>Task revision</dt><dd>{approval.audit.task_revision}</dd></div>
          <div><dt>Run revision</dt><dd>{approval.audit.run_revision}</dd></div>
          <div><dt>门禁类型</dt><dd><code>{approval.gate_kind}</code></dd></div>
        </dl>
        {rawStatements.length > 0 && (
          <dl>
            {rawStatements.map((statement, index) => (
              <div key={`${statement}:${index}`}>
                <dt>原始声明 {index + 1}</dt>
                <dd><code>{statement}</code></dd>
              </div>
            ))}
          </dl>
        )}
      </details>
    </article>
  );
}

export function ApprovalReplayPage() {
  const { taskId } = useParams<"taskId">();
  const workspace = useQuery({
    queryKey: ["tasks", "approval-replay", taskId],
    queryFn: ({ signal }) => api.getSvAgentApprovalReplay(taskId!, { signal }),
    enabled: Boolean(taskId),
  });
  const [pagedEntries, setPagedEntries] = useState<
    ApprovalReplayProjection["timeline"]["entries"]
  >([]);
  const [pagedCursor, setPagedCursor] = useState<{
    taskId: string;
    snapshotThrough: number;
    nextAfter: number | null;
    truncated: boolean;
  } | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null);

  if (!taskId) {
    return <div className="page state-card state-error" role="alert">Task 标识缺失。</div>;
  }
  if (workspace.isPending) {
    return <div className="page state-card">正在读取批准与回放…</div>;
  }

  const data = workspace.data ?? null;
  const lastSuccessAt = workspace.dataUpdatedAt > 0
    ? formatTime(new Date(workspace.dataUpdatedAt).toISOString())
    : null;

  if (!data) {
    return (
      <section className="approval-page">
        <div className="approval-frame">
          <header className="approval-hero">
            <div>
              <Link className="back-link" to={`/tasks/${encodeURIComponent(taskId)}`}>
                ← 返回 Mission Control
              </Link>
              <h1>批准与回放</h1>
              <p>先判断批准请求是否仍然有效，再按同一事件截止点回看发生过什么。</p>
            </div>
            <div className="approval-authority">
              <strong>PostgreSQL 权威投影</strong>
              {lastSuccessAt && <span>数据截至：{lastSuccessAt}</span>}
            </div>
          </header>
          <div className="state-card state-error recovery-card" role="alert">
            <h2>批准与回放读取失败</h2>
            <p>没有批准、Task、Run 或产物被修改。</p>
            <button
              className="button button-secondary"
              type="button"
              onClick={() => void workspace.refetch()}
            >
              重试读取
            </button>
            {lastSuccessAt && <p>上次成功读取：{lastSuccessAt}</p>}
          </div>
        </div>
      </section>
    );
  }

  const activeCursor =
    pagedCursor &&
    pagedCursor.taskId === taskId &&
    pagedCursor.snapshotThrough === data.timeline.snapshot_through_sequence
      ? pagedCursor
      : null;
  const mergedTimelineEntries = (() => {
    const bySeq = new Map<
      number,
      ApprovalReplayProjection["timeline"]["entries"][number]
    >();
    for (const entry of data.timeline.entries) {
      bySeq.set(entry.event_sequence, entry);
    }
    if (activeCursor) {
      for (const entry of pagedEntries) {
        bySeq.set(entry.event_sequence, entry);
      }
    }
    return [...bySeq.values()].sort((a, b) => a.event_sequence - b.event_sequence);
  })();
  const timelineNextAfter = activeCursor
    ? activeCursor.nextAfter
    : data.timeline.next_after_sequence;
  const timelineTruncated = activeCursor
    ? activeCursor.truncated
    : data.timeline.truncated;

  async function handleLoadMoreTimeline() {
    if (!taskId || timelineNextAfter === null || loadingMore || !data) return;
    const throughSequence = data.timeline.snapshot_through_sequence;
    setLoadingMore(true);
    setLoadMoreError(null);
    try {
      const nextPage = await api.getSvAgentApprovalReplay(taskId, {
        after_sequence: timelineNextAfter,
        through_sequence: throughSequence,
        limit: 200,
      });
      setPagedEntries((prev) => {
        const base = activeCursor ? prev : [];
        const map = new Map(base.map((entry) => [entry.event_sequence, entry]));
        for (const entry of nextPage.timeline.entries) {
          map.set(entry.event_sequence, entry);
        }
        return [...map.values()].sort((a, b) => a.event_sequence - b.event_sequence);
      });
      setPagedCursor({
        taskId,
        snapshotThrough: throughSequence,
        nextAfter: nextPage.timeline.next_after_sequence,
        truncated: nextPage.timeline.truncated,
      });
    } catch {
      setLoadMoreError("后续回放记录加载失败，请重试。");
    } finally {
      setLoadingMore(false);
    }
  }

  return (
    <section className="approval-page">
      <div className="approval-frame">
        <header className="approval-hero">
          <div>
            <Link className="back-link" to={`/tasks/${encodeURIComponent(taskId)}`}>
              ← 返回 Mission Control
            </Link>
            <h1>{data.task.subject}的批准与回放</h1>
            <p>先判断批准请求是否仍然有效，再按同一事件截止点回看发生过什么。</p>
          </div>
          <div className="approval-authority">
            <strong>PostgreSQL 权威投影</strong>
            <span>Task revision {data.task.task_revision}</span>
            <span>{data.run ? `Run revision ${data.run.run_revision}` : "尚未创建 Run"}</span>
            {lastSuccessAt && <span>数据截至：{lastSuccessAt}</span>}
          </div>
        </header>

        {workspace.isError && (
          <div className="state-card state-error recovery-card" role="alert">
            <h2>批准与回放刷新失败</h2>
            <p>以下仍为上次成功读取的内容，没有批准、Task、Run 或产物被修改。</p>
            <button
              className="button button-secondary"
              type="button"
              onClick={() => void workspace.refetch()}
            >
              重试读取
            </button>
            {lastSuccessAt && <p>上次成功读取：{lastSuccessAt}</p>}
          </div>
        )}

        <section className="approval-summary" aria-labelledby="approval-summary-heading">
          <div>
            <h2 id="approval-summary-heading">现在需要关注什么</h2>
          </div>
          <div className="approval-summary-metrics">
            <article><strong>{data.summary.pending} 个待决定</strong></article>
            <article><strong>{data.summary.decided} 个已记录决定</strong></article>
            <article><strong>{data.summary.stale} 个已失效范围</strong></article>
          </div>
          <p>本页不会提交任何人工决定。</p>
        </section>

        <div className="approval-layout">
          <main className="approval-main">
            <section className="approval-requests" aria-label="批准请求">
              <div className="approval-section-heading">
                <div>
                  <h2>批准请求</h2>
                </div>
                <span>决定词汇：{data.decision_vocabulary.map((item) => decisionLabels[item]).join(" / ")}</span>
              </div>

              {data.approvals_truncated && (
                <p className="approval-notice" role="status">只显示当前安全上限内的批准请求。</p>
              )}
              {data.approvals.length > 0 ? (
                <div className="approval-card-list">
                  {data.approvals.map((approval, index) => (
                    <ApprovalCard
                      approval={approval}
                      key={`${approval.gate_kind}:${approval.target_artifact_type}:${approval.target_version}:${approval.request_version}:${index}`}
                    />
                  ))}
                </div>
              ) : (
                <div className="approval-empty">当前没有已记录的批准请求。</div>
              )}
            </section>

            <section className="approval-timeline" aria-label="事实回放">
              <div className="approval-section-heading">
                <div>
                  <h2>事实回放</h2>
                </div>
                <span>截至事件序号 {data.timeline.snapshot_through_sequence}</span>
              </div>
              {timelineTruncated && (
                <p className="approval-notice" role="status">
                  当前快照还有更多历史事件；可点击下方按钮继续分页加载。
                </p>
              )}
              {mergedTimelineEntries.length > 0 ? (
                <ol>
                  {mergedTimelineEntries.map((entry) => (
                    <li key={entry.event_sequence}>
                      <span className="approval-timeline-marker" aria-hidden="true" />
                      <article>
                        <small>{timelineLabels[entry.kind]}</small>
                        <p>{entry.summary}</p>
                        <details className="approval-audit-details">
                          <summary>查看安全审计信息</summary>
                          <div>事件序号 {entry.event_sequence}</div>
                          <div>事件类型 {entry.event_type}</div>
                          <div>Task revision {entry.task_revision}</div>
                          {entry.run_revision !== null && (
                            <div>Run revision {entry.run_revision}</div>
                          )}
                        </details>
                      </article>
                    </li>
                  ))}
                </ol>
              ) : (
                <div className="approval-empty">当前权威快照没有可回放事件。</div>
              )}
              {timelineNextAfter !== null && (
                <div className="approval-timeline-pagination">
                  {loadMoreError && (
                    <p className="inline-error" role="alert">{loadMoreError}</p>
                  )}
                  <button
                    type="button"
                    className="button button-secondary"
                    disabled={loadingMore}
                    onClick={() => void handleLoadMoreTimeline()}
                  >
                    {loadingMore ? "正在加载…" : "加载更多回放记录"}
                  </button>
                </div>
              )}
            </section>
          </main>

          <aside className="approval-side" aria-label="回放边界">
            <section>
              <h2>这一页不会做什么</h2>
              <ul>
                {data.explicit_non_effects.map((item) => (
                  <li key={item}>{nonEffectLabels[item] ?? <>不会执行未声明的写入或外部动作。<code>{item}</code></>}</li>
                ))}
              </ul>
            </section>
            <section>
              <h2>继续核对依据</h2>
              <p>如果要判断一项请求是否合理，先回到证据与产物页核对版本和证据边界。</p>
              <Link
                className="button button-secondary"
                to={`/tasks/${encodeURIComponent(taskId)}/evidence`}
              >
                查看证据与产物
              </Link>
            </section>
          </aside>
        </div>
      </div>
    </section>
  );
}
