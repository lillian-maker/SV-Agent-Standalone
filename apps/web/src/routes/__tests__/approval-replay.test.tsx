import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";

const taskId = "31000000-0000-0000-0000-000000000001";

const workspace = {
  schema_version: "sv-approval-replay/v1",
  authority: "postgresql",
  task: {
    task_id: taskId,
    task_revision: 3,
    subject: "换尿布反应挑战",
  },
  run: {
    run_id: "31000000-0000-0000-0000-000000000002",
    run_revision: 4,
    state: "awaiting_approval",
  },
  summary: {
    pending: 1,
    decided: 1,
    stale: 1,
  },
  decision_vocabulary: ["approve", "reject", "request_evidence", "stop"],
  decision_available: false,
  approvals: [
    {
      request_version: 2,
      gate_kind: "replication_contract",
      target_artifact_type: "replication_contract",
      target_version: 2,
      decision_state: "pending",
      scope_state: "current",
      predicted_effects: ["effect: allow_next_read_only_stage"],
      explicit_non_effects: ["effect: publish"],
      evidence: ["status: bounded"],
      limitations: ["code: local_review_only"],
      stale_conditions: ["field: artifact_digest"],
      decision: null,
      decided_at: null,
      audit: { task_revision: 3, run_revision: 4 },
    },
    {
      request_version: 2,
      gate_kind: "replication_contract",
      target_artifact_type: "adaptation_package",
      target_version: 1,
      decision_state: "decided",
      scope_state: "stale",
      predicted_effects: ["effect: close_storyboard_review"],
      explicit_non_effects: ["effect: commercial_approval"],
      evidence: ["status: reviewed"],
      limitations: ["code: superseded_scope"],
      stale_conditions: ["field: task_revision"],
      decision: "request_evidence",
      decided_at: "2026-10-21T09:12:00Z",
      audit: { task_revision: 2, run_revision: 3 },
    },
  ],
  approvals_truncated: false,
  timeline: {
    snapshot_through_sequence: 9,
    next_after_sequence: null,
    truncated: false,
    entries: [
      {
        event_sequence: 5,
        kind: "plan_revision",
        event_type: "run.plan_recorded.v1",
        summary: "RunPlan v2 已记录。",
        task_revision: 3,
        run_revision: 4,
      },
      {
        event_sequence: 6,
        kind: "tool_run",
        event_type: "tool_run.completed.v1",
        summary: "只读工具执行完成。",
        task_revision: 3,
        run_revision: 4,
      },
      {
        event_sequence: 7,
        kind: "artifact_revision",
        event_type: "artifact.recorded.v1",
        summary: "replication_contract v2 已记录。",
        task_revision: 3,
        run_revision: 4,
      },
      {
        event_sequence: 8,
        kind: "approval_request",
        event_type: "approval.requested.v1",
        summary: "replication_contract 批准请求 v2 已记录。",
        task_revision: 3,
        run_revision: 4,
      },
      {
        event_sequence: 9,
        kind: "decision",
        event_type: "human_decision.recorded.v1",
        summary: "人工决定 request_evidence 已记录。",
        task_revision: 2,
        run_revision: 3,
      },
    ],
  },
  explicit_non_effects: [
    "does_not_write_postgresql",
    "does_not_decide_approvals",
    "does_not_advance_task_or_run",
    "does_not_call_providers",
    "does_not_render_or_publish",
  ],
} as const;

describe("SV-Agent Approval and Replay", () => {
  it("shows version-bound approval cards and a GET-only factual timeline", async () => {
    const methods: string[] = [];
    server.use(
      http.get("/api/desktop/v1/tasks/:taskId/replay", ({ params, request }) => {
        expect(params.taskId).toBe(taskId);
        methods.push(request.method);
        return HttpResponse.json(workspace);
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={[`/tasks/${taskId}/approval-replay`]} />);

    expect(
      await screen.findByRole("heading", { name: "换尿布反应挑战的批准与回放" }),
    ).toBeVisible();
    expect(screen.getByText("PostgreSQL 权威投影")).toBeVisible();
    expect(screen.getByText(/^数据截至：/)).toBeVisible();
    expect(screen.getByText("1 个待决定")).toBeVisible();
    expect(screen.getByText("1 个已记录决定")).toBeVisible();
    expect(screen.getByText("1 个已失效范围")).toBeVisible();

    const approvals = screen.getByRole("region", { name: "批准请求" });
    expect(within(approvals).getByText("复刻合同 · v2")).toBeVisible();
    expect(within(approvals).getByText("品牌适配包 · v1")).toBeVisible();
    expect(within(approvals).getAllByText("复刻合同门禁")).toHaveLength(2);
    expect(within(approvals).getByText("等待人工决定")).toBeVisible();
    expect(within(approvals).getByText("已失效，仅保留历史事实")).toBeVisible();
    expect(within(approvals).getByText("请求补充证据")).toBeVisible();
    expect(within(approvals).getByText("效果：允许进入下一个只读阶段")).toBeVisible();
    expect(within(approvals).getByText("效果：发布")).toBeVisible();
    expect(within(approvals).getByText("状态：已限定边界")).toBeVisible();
    expect(within(approvals).getByText("代码：仅限本地复核")).toBeVisible();
    expect(within(approvals).getByText("字段：产物摘要")).toBeVisible();

    const rawGateKinds = within(approvals).getAllByText("replication_contract", {
      selector: "code",
    });
    expect(rawGateKinds).toHaveLength(2);
    rawGateKinds.forEach((element) => expect(element).not.toBeVisible());
    const rawStatement = within(approvals).getByText(
      "effect: allow_next_read_only_stage",
    );
    expect(rawStatement).not.toBeVisible();
    await user.click(screen.getAllByText("查看版本绑定")[0]);
    expect(rawStatement).toBeVisible();
    expect(rawGateKinds[0]).toBeVisible();

    expect(screen.queryByRole("button", { name: /批准|拒绝|请求补充证据|停止/ })).toBeNull();
    expect(screen.getByText("本页不会提交任何人工决定。" )).toBeVisible();

    const timeline = screen.getByRole("region", { name: "事实回放" });
    const items = within(timeline).getAllByRole("listitem");
    expect(items).toHaveLength(5);
    expect(items.map((item) => item.textContent)).toEqual([
      expect.stringContaining("RunPlan v2 已记录。"),
      expect.stringContaining("只读工具执行完成。"),
      expect.stringContaining("replication_contract v2 已记录。"),
      expect.stringContaining("replication_contract 批准请求 v2 已记录。"),
      expect.stringContaining("人工决定 request_evidence 已记录。"),
    ]);

    const auditSequence = screen.getByText("事件序号 5");
    expect(auditSequence).not.toBeVisible();
    await user.click(screen.getAllByText("查看安全审计信息")[0]);
    expect(auditSequence).toBeVisible();
    expect(screen.queryByText(/[a-f0-9]{64}/i)).toBeNull();
    expect(screen.queryByText(taskId)).toBeNull();
    expect(methods).toEqual(["GET"]);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("shows a block-level read error inside the page frame and retries the same GET", async () => {
    let requests = 0;
    const methods: string[] = [];
    server.use(
      http.get("/api/desktop/v1/tasks/:taskId/replay", ({ request }) => {
        requests += 1;
        methods.push(request.method);
        if (requests === 1) {
          return HttpResponse.json(
            {
              type: "about:blank",
              title: "Service Unavailable",
              status: 503,
              detail: "The authoritative store is unavailable.",
              code: "DATABASE_UNAVAILABLE",
              request_id: "safe-request-id",
            },
            { status: 503 },
          );
        }
        return HttpResponse.json(workspace);
      }),
    );
    const user = userEvent.setup();

    render(<TestApp initialEntries={[`/tasks/${taskId}/approval-replay`]} />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveClass("state-card", "state-error", "recovery-card");
    expect(within(alert).getByRole("heading", { name: "批准与回放读取失败" })).toBeVisible();
    expect(within(alert).getByText("没有批准、Task、Run 或产物被修改。")).toBeVisible();
    expect(
      screen.getByRole("link", { name: "← 返回 Mission Control" }),
    ).toBeVisible();
    expect(screen.getByText("PostgreSQL 权威投影")).toBeVisible();
    expect(within(alert).queryByText(/上次成功读取：/)).toBeNull();
    expect(screen.queryByText(taskId)).toBeNull();
    await user.click(within(alert).getByRole("button", { name: "重试读取" }));

    expect(
      await screen.findByRole("heading", { name: "换尿布反应挑战的批准与回放" }),
    ).toBeVisible();
    expect(methods).toEqual(["GET", "GET"]);
  });

  it("falls back to neutral labels with raw tokens when an enum is unknown", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks/:taskId/replay", () =>
        HttpResponse.json({
          ...workspace,
          approvals: [
            {
              ...workspace.approvals[0],
              gate_kind: "quantum_review",
              predicted_effects: ["effect: teleport_to_production"],
              explicit_non_effects: [],
              evidence: [],
              limitations: ["需要人工复核权利范围"],
              stale_conditions: [],
            },
          ],
        }),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={[`/tasks/${taskId}/approval-replay`]} />);

    await screen.findByRole("heading", { name: "换尿布反应挑战的批准与回放" });
    const approvals = screen.getByRole("region", { name: "批准请求" });
    expect(within(approvals).getByText("其他门禁")).toBeVisible();
    const rawEffect = within(approvals).getByText("teleport_to_production");
    expect(rawEffect.tagName).toBe("CODE");
    expect(rawEffect).toBeVisible();
    expect(within(approvals).getByText("效果：")).toBeVisible();
    expect(
      within(approvals).getAllByText("需要人工复核权利范围"),
    ).toHaveLength(2);
    const rawGateKind = within(approvals).getByText("quantum_review");
    expect(rawGateKind).not.toBeVisible();
    const rawStatement = within(approvals).getByText(
      "effect: teleport_to_production",
    );
    expect(rawStatement).not.toBeVisible();
    await user.click(screen.getByText("查看版本绑定"));
    expect(rawGateKind).toBeVisible();
    expect(rawStatement).toBeVisible();
  });

  it("keeps task identity and the last-good read time when a refetch fails", async () => {
    let requests = 0;
    server.use(
      http.get("/api/desktop/v1/tasks/:taskId/replay", () => {
        requests += 1;
        if (requests > 1) {
          return HttpResponse.json(
            {
              type: "about:blank",
              title: "Service Unavailable",
              status: 503,
              detail: "The authoritative store is unavailable.",
              code: "DATABASE_UNAVAILABLE",
              request_id: "safe-request-id",
            },
            { status: 503 },
          );
        }
        return HttpResponse.json(workspace);
      }),
    );

    render(<TestApp initialEntries={[`/tasks/${taskId}/approval-replay`]} />);
    expect(
      await screen.findByRole("heading", { name: "换尿布反应挑战的批准与回放" }),
    ).toBeVisible();

    fireEvent(window, new Event("visibilitychange"));

    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText(/没有批准、Task、Run 或产物被修改。/)).toBeVisible();
    expect(
      screen.getByRole("heading", { name: "换尿布反应挑战的批准与回放" }),
    ).toBeVisible();
    expect(screen.getByText("PostgreSQL 权威投影")).toBeVisible();
    expect(screen.getAllByText("Task revision 3").length).toBeGreaterThan(0);
    expect(within(alert).getByText(/上次成功读取：/)).toBeVisible();
    expect(screen.getAllByText(/^数据截至：/).length).toBeGreaterThan(0);
    // Last-good approval cards and timeline remain visible on refetch error.
    expect(screen.getByRole("region", { name: "批准请求" })).toBeVisible();
    expect(screen.getByRole("region", { name: "事实回放" })).toBeVisible();
  });

  it("loads additional replay entries, deduplicates overlapping sequences, and retries inline on failure", async () => {
    let pageCalls = 0;
    server.use(
      http.get("/api/desktop/v1/tasks/:taskId/replay", ({ request }) => {
        const url = new URL(request.url);
        const after = url.searchParams.get("after_sequence");
        if (!after) {
          return HttpResponse.json({
            ...workspace,
            timeline: {
              snapshot_through_sequence: 11,
              next_after_sequence: 9,
              truncated: true,
              entries: workspace.timeline.entries,
            },
          });
        }
        pageCalls += 1;
        expect(url.searchParams.get("through_sequence")).toBe("11");
        if (pageCalls === 1) {
          return HttpResponse.json({ detail: "boom" }, { status: 503 });
        }
        return HttpResponse.json({
          ...workspace,
          timeline: {
            snapshot_through_sequence: 11,
            next_after_sequence: null,
            truncated: false,
            entries: [
              // Overlapping seq 9 should be deduplicated
              workspace.timeline.entries[4],
              {
                event_sequence: 10,
                kind: "decision",
                event_type: "human_decision.recorded.v1",
                summary: "后续记录 seq 10。",
                task_revision: 3,
                run_revision: 4,
              },
              {
                event_sequence: 11,
                kind: "decision",
                event_type: "human_decision.recorded.v1",
                summary: "后续记录 seq 11。",
                task_revision: 3,
                run_revision: 4,
              },
            ],
          },
        });
      }),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={[`/tasks/${taskId}/approval-replay`]} />);
    expect(await screen.findByText("RunPlan v2 已记录。")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "加载更多回放记录" }));
    expect(await screen.findByText("后续回放记录加载失败，请重试。")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "加载更多回放记录" }));
    expect(await screen.findByText("后续记录 seq 10。")).toBeVisible();
    expect(screen.getByText("后续记录 seq 11。")).toBeVisible();
    // Deduplicated: seq 5..11 = 7 items total
    const timeline = screen.getByRole("region", { name: "事实回放" });
    expect(within(timeline).getAllByRole("listitem")).toHaveLength(7);
    expect(screen.queryByRole("button", { name: "加载更多回放记录" })).toBeNull();
  });
});
