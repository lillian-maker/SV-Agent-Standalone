import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";
import {
  readBrowserTaskDrafts,
  readBrowserTaskDraftsFrom,
} from "../../features/sv-agent/state/browserTaskDrafts";

const emptyInbox = {
  schema_version: "sv-task-inbox/v1",
  authority: "postgresql",
  ordering_policy_version: "sv-task-inbox-order/v1",
  items: [],
  truncated: false,
};

function seedLegacyDraft(draftId: string, subject: string) {
  window.sessionStorage.setItem(
    "product-video-workbench.task-drafts/v1",
    JSON.stringify({
      schema_version: "sv-task-drafts/v1",
      drafts: [
        {
          draft_id: draftId,
          subject,
          decision_question: "Which bedtime moment should the brief explore?",
          updated_at: "2026-10-21T13:00:00Z",
        },
      ],
    }),
  );
}

function inboxItem(overrides: Record<string, unknown>) {
  return {
    task_id: "24000000-0000-0000-0000-000000000001",
    task_revision: 1,
    goal_track: "product_replication",
    subject: "Decision waiting story",
    decision_question: "Which story should be tested next?",
    active_run_id: "25000000-0000-0000-0000-000000000001",
    active_run_revision: 2,
    run_state: "awaiting_approval",
    pending_decision_count: 1,
    pending_gate_kinds: ["replication_contract"],
    lane: "needs_decision",
    ordering_reason: "human_decision_required",
    priority_at: "2026-10-21T12:00:00Z",
    ...overrides,
  };
}


describe("SV-Agent Task and Decision Inbox", () => {
  it("shows persisted Tasks with their authority and ordering reason", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks", () =>
        HttpResponse.json({
          schema_version: "sv-task-inbox/v1",
          authority: "postgresql",
          ordering_policy_version: "sv-task-inbox-order/v1",
          items: [
            {
              task_id: "24000000-0000-0000-0000-000000000001",
              task_revision: 1,
              goal_track: "brand_voice_social_resonance",
              subject: "Momcozy baby reaction story",
              decision_question: "Which baby story should be tested next?",
              active_run_id: "25000000-0000-0000-0000-000000000001",
              active_run_revision: 2,
              run_state: "awaiting_approval",
              pending_decision_count: 1,
              pending_gate_kinds: ["replication_contract"],
              lane: "needs_decision",
              ordering_reason: "human_decision_required",
              priority_at: "2026-10-21T12:00:00Z",
            },
          ],
          truncated: false,
        }),
      ),
    );

    render(<TestApp initialEntries={["/tasks"]} />);

    expect(
      await screen.findByRole("heading", { name: "Task 与决定收件箱" }),
    ).toBeVisible();
    const persisted = screen.getByRole("region", { name: "已保存的 Task" });
    expect(within(persisted).getByText("PostgreSQL 权威记录")).toBeVisible();
    expect(
      await within(persisted).findByText("Momcozy baby reaction story"),
    ).toBeVisible();
    expect(within(persisted).getByText("等待你的决定")).toBeVisible();
    expect(within(persisted).getByText(/排序原因：当前有人类决定待处理/)).toBeVisible();
    expect(
      within(persisted).getByRole("link", { name: "查看审批回放（只读）" }),
    ).toHaveAttribute(
      "href",
      "/tasks/24000000-0000-0000-0000-000000000001/approval-replay",
    );
    expect(screen.queryByRole("button", { name: /render|publish|ship|渲染|发布|交付/i })).toBeNull();
  });

  it("keeps browser-local drafts separate from persisted Tasks", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks", () =>
        HttpResponse.json({
          schema_version: "sv-task-inbox/v1",
          authority: "postgresql",
          ordering_policy_version: "sv-task-inbox-order/v1",
          items: [],
          truncated: false,
        }),
      ),
    );
    window.sessionStorage.setItem(
      "product-video-workbench.task-drafts/v1",
      JSON.stringify({
        schema_version: "sv-task-drafts/v1",
        drafts: [
          {
            draft_id: "draft-local-1",
            subject: "Momcozy bedtime reaction idea",
            decision_question: "Which bedtime moment should the brief explore?",
            updated_at: "2026-10-21T13:00:00Z",
          },
        ],
      }),
    );

    render(<TestApp initialEntries={["/tasks"]} />);

    expect(await screen.findByText("还没有已保存的 Task")).toBeVisible();
    const drafts = screen.getByRole("region", { name: "浏览器本地草稿" });
    expect(within(drafts).getByText("非权威 · 本机")).toBeVisible();
    expect(within(drafts).getByText("Momcozy bedtime reaction idea")).toBeVisible();
    expect(within(drafts).getByText("尚未写入 PostgreSQL")).toBeVisible();
    expect(within(drafts).queryByText(/Task revision|Run ·/)).toBeNull();
  });

  it("labels legacy v1 drafts as not editable and offers a local clear action", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks", () =>
        HttpResponse.json({
          schema_version: "sv-task-inbox/v1",
          authority: "postgresql",
          ordering_policy_version: "sv-task-inbox-order/v1",
          items: [],
          truncated: false,
        }),
      ),
    );
    seedLegacyDraft("draft-legacy-1", "Legacy bedtime reaction idea");

    render(<TestApp initialEntries={["/tasks"]} />);

    const drafts = screen.getByRole("region", { name: "浏览器本地草稿" });
    const cards = within(drafts).getAllByRole("article");
    expect(cards).toHaveLength(1);
    const legacyCard = within(cards[0]);
    expect(legacyCard.getByText("旧版草稿，无法继续编辑")).toBeVisible();
    expect(legacyCard.getByRole("button", { name: "清除草稿" })).toBeEnabled();
    expect(legacyCard.queryByRole("link", { name: "继续编辑" })).toBeNull();
  });

  it("keeps the legacy draft card when the clear confirm is declined", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks", () => HttpResponse.json(emptyInbox)),
    );
    seedLegacyDraft("draft-legacy-1", "Legacy bedtime reaction idea");
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    try {
      const user = userEvent.setup();
      render(<TestApp initialEntries={["/tasks"]} />);

      const drafts = screen.getByRole("region", { name: "浏览器本地草稿" });
      await user.click(within(drafts).getByRole("button", { name: "清除草稿" }));

      expect(confirmSpy).toHaveBeenCalledWith(
        "将删除这条旧版本地草稿，服务器 Task 不受影响。确定删除吗？",
      );
      expect(within(drafts).getByText("Legacy bedtime reaction idea")).toBeVisible();
      expect(readBrowserTaskDrafts(window.sessionStorage).drafts).toHaveLength(1);
    } finally {
      confirmSpy.mockRestore();
    }
  });

  it("removes only the legacy draft card when the clear confirm is accepted", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks", () => HttpResponse.json(emptyInbox)),
    );
    seedLegacyDraft("draft-legacy-1", "Legacy bedtime reaction idea");
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    try {
      const user = userEvent.setup();
      render(<TestApp initialEntries={["/tasks"]} />);

      const drafts = screen.getByRole("region", { name: "浏览器本地草稿" });
      await user.click(within(drafts).getByRole("button", { name: "清除草稿" }));

      expect(confirmSpy).toHaveBeenCalledWith(
        "将删除这条旧版本地草稿，服务器 Task 不受影响。确定删除吗？",
      );
      expect(within(drafts).queryByText("Legacy bedtime reaction idea")).toBeNull();
      expect(within(drafts).getByText("当前没有可显示的本地草稿。")).toBeVisible();
      expect(readBrowserTaskDrafts(window.sessionStorage).drafts).toHaveLength(0);
    } finally {
      confirmSpy.mockRestore();
    }
  });

  it("clears unreadable local draft data from the banner action when confirmed", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks", () => HttpResponse.json(emptyInbox)),
    );
    window.sessionStorage.setItem("product-video-workbench.task-drafts/v1", "{not-json");
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    try {
      const user = userEvent.setup();
      render(<TestApp initialEntries={["/tasks"]} />);

      expect(
        await screen.findByText("已忽略无法安全读取的本地草稿；服务器 Task 不受影响。"),
      ).toBeVisible();
      await user.click(
        screen.getByRole("button", { name: "清除无法读取的本地数据" }),
      );

      expect(confirmSpy).toHaveBeenCalledWith(
        "将清除无法读取的本地草稿数据，服务器 Task 不受影响。确定清除吗？",
      );
      expect(
        screen.queryByText("已忽略无法安全读取的本地草稿；服务器 Task 不受影响。"),
      ).toBeNull();
      expect(window.sessionStorage.getItem("product-video-workbench.task-drafts/v1")).toBeNull();
    } finally {
      confirmSpy.mockRestore();
    }
  });

  it("does not render zero counts or empty-state when the API fetch fails", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks", () =>
        HttpResponse.json(
          { type: "about:blank", title: "Service Unavailable", status: 503, detail: "后端暂时不可用" },
          { status: 503 },
        ),
      ),
    );

    render(<TestApp initialEntries={["/tasks"]} />);

    // Error message must appear
    expect(await screen.findByRole("alert")).toBeVisible();
    expect(screen.getByText(/Task 读取失败/)).toBeVisible();

    // Summary must NOT show misleading zero counts during error
    const summary = screen.getByRole("region", { name: "任务状态汇总" });
    const strongs = within(summary).getAllByRole("strong");
    expect(strongs).toHaveLength(3);
    for (const s of strongs) {
      expect(s.textContent).not.toBe("0");
    }

    // Empty state must NOT render during fetch failure
    expect(screen.queryByText("还没有已保存的 Task")).toBeNull();
  });

  it("shows genuine zero when the API returns an empty list", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks", () =>
        HttpResponse.json({
          schema_version: "sv-task-inbox/v1",
          authority: "postgresql",
          ordering_policy_version: "sv-task-inbox-order/v1",
          items: [],
          truncated: false,
        }),
      ),
    );

    render(<TestApp initialEntries={["/tasks"]} />);

    expect(await screen.findByText("还没有已保存的 Task")).toBeVisible();
    const summary = screen.getByRole("region", { name: "任务状态汇总" });
    const strongs = within(summary).getAllByRole("strong");
    expect(strongs[0].textContent).toBe("0");
    expect(strongs[1].textContent).toBe("0");
    expect(strongs[2].textContent).toBe("0");
  });

  it("filters the task list from a summary card and restores it on a second click", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks", () =>
        HttpResponse.json({
          ...emptyInbox,
          items: [
            inboxItem({}),
            inboxItem({
              task_id: "24000000-0000-0000-0000-000000000002",
              subject: "Blocked evidence story",
              lane: "blocked",
              ordering_reason: "business_blocker_present",
              run_state: "blocked",
              pending_decision_count: 0,
            }),
            inboxItem({
              task_id: "24000000-0000-0000-0000-000000000003",
              subject: "Input waiting story",
              lane: "needs_input",
              ordering_reason: "user_input_required",
              run_state: null,
              pending_decision_count: 0,
            }),
            inboxItem({
              task_id: "24000000-0000-0000-0000-000000000004",
              subject: "Running agent story",
              lane: "agent_running",
              ordering_reason: "agent_work_in_progress",
              run_state: "running",
              pending_decision_count: 0,
            }),
          ],
        }),
      ),
    );

    const user = userEvent.setup();
    render(<TestApp initialEntries={["/tasks"]} />);

    const persisted = screen.getByRole("region", { name: "已保存的 Task" });
    const summary = screen.getByRole("region", { name: "任务状态汇总" });
    expect(await within(persisted).findByText("Decision waiting story")).toBeVisible();
    expect(within(persisted).getByText("Blocked evidence story")).toBeVisible();
    expect(within(persisted).getByText("Input waiting story")).toBeVisible();
    expect(within(persisted).getByText("Running agent story")).toBeVisible();

    await user.click(within(summary).getByRole("button", { name: /待决定/ }));

    expect(within(persisted).getByText("Decision waiting story")).toBeVisible();
    expect(within(persisted).queryByText("Blocked evidence story")).toBeNull();
    expect(within(persisted).queryByText("Input waiting story")).toBeNull();
    expect(within(persisted).queryByText("Running agent story")).toBeNull();
    expect(screen.getByRole("button", { name: "清除筛选" })).toBeVisible();
    // Counts stay computed from the full list while a filter is active.
    expect(
      within(summary).getAllByRole("strong").map((strong) => strong.textContent),
    ).toEqual(["1", "2", "1"]);

    await user.click(within(summary).getByRole("button", { name: /待决定/ }));

    expect(within(persisted).getByText("Blocked evidence story")).toBeVisible();
    expect(within(persisted).getByText("Running agent story")).toBeVisible();
    expect(screen.queryByRole("button", { name: "清除筛选" })).toBeNull();

    await user.click(within(summary).getByRole("button", { name: /待补充/ }));

    expect(within(persisted).queryByText("Decision waiting story")).toBeNull();
    expect(within(persisted).getByText("Blocked evidence story")).toBeVisible();
    expect(within(persisted).getByText("Input waiting story")).toBeVisible();
    expect(within(persisted).queryByText("Running agent story")).toBeNull();

    await user.click(screen.getByRole("button", { name: "清除筛选" }));

    expect(within(persisted).getByText("Decision waiting story")).toBeVisible();
    expect(within(persisted).getByText("Running agent story")).toBeVisible();
  });

  it("keeps Mission Control for lanes that do not need a decision", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks", () =>
        HttpResponse.json({
          ...emptyInbox,
          items: [
            inboxItem({
              task_id: "24000000-0000-0000-0000-0000000000aa",
              subject: "Running agent story",
              lane: "agent_running",
              ordering_reason: "agent_work_in_progress",
              run_state: "running",
              pending_decision_count: 0,
            }),
          ],
        }),
      ),
    );

    render(<TestApp initialEntries={["/tasks"]} />);

    const persisted = screen.getByRole("region", { name: "已保存的 Task" });
    expect(
      await within(persisted).findByRole("link", { name: "打开 Mission Control" }),
    ).toHaveAttribute(
      "href",
      "/tasks/24000000-0000-0000-0000-0000000000aa",
    );
    expect(within(persisted).queryByRole("link", { name: "查看审批回放（只读）" })).toBeNull();
  });

  it("shows an empty-filter state with a clear action when a filter matches zero tasks", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks", () =>
        HttpResponse.json({
          ...emptyInbox,
          items: [
            inboxItem({
              task_id: "24000000-0000-0000-0000-0000000000bb",
              subject: "Only needs decision",
              lane: "needs_decision",
            }),
          ],
        }),
      ),
    );
    const user = userEvent.setup();
    render(<TestApp initialEntries={["/tasks"]} />);
    expect(await screen.findByText("Only needs decision")).toBeVisible();

    await user.click(screen.getByRole("button", { name: /运行中/ }));
    expect(await screen.findByText("当前筛选下没有匹配的 Task")).toBeVisible();

    const persisted = screen.getByRole("region", { name: "已保存的 Task" });
    await user.click(within(persisted).getByRole("button", { name: "清除筛选" }));
    expect(await screen.findByText("Only needs decision")).toBeVisible();
  });

  it("disables the summary filter cards while the task query is in error state", async () => {
    server.use(
      http.get("/api/desktop/v1/tasks", () =>
        HttpResponse.json(
          { type: "about:blank", title: "Service Unavailable", status: 503, detail: "后端暂时不可用" },
          { status: 503 },
        ),
      ),
    );

    render(<TestApp initialEntries={["/tasks"]} />);

    expect(await screen.findByRole("alert")).toBeVisible();
    const summary = screen.getByRole("region", { name: "任务状态汇总" });
    const cards = within(summary).getAllByRole("button");
    expect(cards).toHaveLength(3);
    for (const card of cards) {
      expect(card).toBeDisabled();
    }
  });

  it("keeps the authoritative Inbox usable when browser storage is unavailable", () => {
    const throwingStorage = {
      getItem: () => {
        throw new DOMException("Storage disabled", "SecurityError");
      },
    } as unknown as Storage;

    expect(readBrowserTaskDrafts(throwingStorage)).toEqual({
      drafts: [],
      invalidDraftIgnored: true,
    });
    expect(
      readBrowserTaskDraftsFrom(() => {
        throw new DOMException("Storage blocked", "SecurityError");
      }),
    ).toEqual({ drafts: [], invalidDraftIgnored: true });
  });
});

