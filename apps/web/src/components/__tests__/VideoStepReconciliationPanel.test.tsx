import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import { VideoStepReconciliationPanel } from "../VideoStepReconciliationPanel";
import { server } from "../../test/server";

function renderPanel(onReconciled?: () => void) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <VideoStepReconciliationPanel
        projectId="project-rec-1"
        onReconciled={onReconciled}
      />
    </QueryClientProvider>,
  );
}

describe("VideoStepReconciliationPanel", () => {
  it("validates required fields and submits attach_task_id for video", async () => {
    const received: Array<{ body: Record<string, unknown>; idempotencyKey: string | null }> = [];
    let resolved = false;
    server.use(
      http.get("/api/desktop/v1/video-projects/project-rec-1/reconciliations", () =>
        HttpResponse.json({
          project_id: "project-rec-1",
          pending: resolved
            ? []
            : [
                {
                  operation: "video",
                  step_key: "seedance_clips",
                  attempt_id: "att-1",
                  legacy_attempt_sequence: null,
                  provider: "tokenhub",
                  model: "kling-video-v3",
                  status: "unreconciled",
                  error_code: "VIDEO_PROVIDER_UNAVAILABLE",
                  error_detail: "timeout",
                },
              ],
          records: resolved
            ? [
                {
                  id: "rec-1",
                  project_id: "project-rec-1",
                  step_key: "seedance_clips",
                  operation: "video",
                  attempt_id: "att-1",
                  legacy_attempt_sequence: null,
                  resolution: "attach_task_id",
                  has_external_task_id: true,
                  operator: "ops-alice",
                  evidence: "Found in provider console",
                  created_at: "2026-12-25T10:00:00Z",
                },
              ]
            : [],
        }),
      ),
      http.post(
        "/api/desktop/v1/video-projects/project-rec-1/reconciliations",
        async ({ request }) => {
          const body = (await request.json()) as Record<string, unknown>;
          received.push({
            body,
            idempotencyKey: request.headers.get("Idempotency-Key"),
          });
          resolved = true;
          return HttpResponse.json({
            id: "rec-1",
            project_id: "project-rec-1",
            step_key: "seedance_clips",
            operation: "video",
            attempt_id: "att-1",
            legacy_attempt_sequence: null,
            resolution: "attach_task_id",
            has_external_task_id: true,
            operator: body.operator,
            evidence: body.evidence,
            created_at: "2026-12-25T10:00:00Z",
          });
        },
      ),
    );

    const onReconciled = vi.fn();
    const user = userEvent.setup();
    renderPanel(onReconciled);

    expect(await screen.findByText(/VIDEO_PROVIDER_UNAVAILABLE/)).toBeVisible();

    await user.click(screen.getByRole("button", { name: "提交人工对账" }));
    expect(await screen.findByText("请填写操作人标识。")).toBeVisible();

    await user.selectOptions(screen.getByLabelText("对账结论"), "attach_task_id");
    await user.type(screen.getByLabelText("操作人"), "ops-alice");
    await user.type(screen.getByLabelText("对账依据"), "Found in provider console");
    await user.click(screen.getByRole("button", { name: "提交人工对账" }));
    expect(await screen.findByText("请填写外部任务号。")).toBeVisible();

    await user.type(screen.getByLabelText("外部任务号"), "kling-task-999");
    await user.click(screen.getByRole("button", { name: "提交人工对账" }));

    await waitFor(() => expect(received).toHaveLength(1));
    expect(received[0]?.idempotencyKey).toBeTruthy();
    expect(received[0]?.body).toMatchObject({
      attempt_id: "att-1",
      resolution: "attach_task_id",
      external_task_id: "kling-task-999",
      operator: "ops-alice",
      evidence: "Found in provider console",
    });
    expect(onReconciled).toHaveBeenCalledTimes(1);
    expect(await screen.findByText("不可变对账记录")).toBeVisible();
    expect(screen.getByText(/ops-alice/)).toBeVisible();
  });

  it("hides attach_task_id option for tts and submits confirm_not_charged", async () => {
    let submittedResolution: unknown = null;
    server.use(
      http.get("/api/desktop/v1/video-projects/project-rec-1/reconciliations", () =>
        HttpResponse.json({
          project_id: "project-rec-1",
          pending: [
            {
              operation: "tts",
              step_key: "tts_audio",
              attempt_id: "att-tts-1",
              legacy_attempt_sequence: null,
              provider: "tencent_mps",
              model: "tts-l1-v3",
              status: "unreconciled",
              error_code: "TTS_PROVIDER_UNAVAILABLE",
              error_detail: "audio url failed",
            },
          ],
          records: [],
        }),
      ),
      http.post(
        "/api/desktop/v1/video-projects/project-rec-1/reconciliations",
        async ({ request }) => {
          const body = (await request.json()) as Record<string, unknown>;
          submittedResolution = body.resolution;
          return HttpResponse.json({
            id: "rec-tts-1",
            project_id: "project-rec-1",
            step_key: "tts_audio",
            operation: "tts",
            attempt_id: "att-tts-1",
            legacy_attempt_sequence: null,
            resolution: "confirm_not_charged",
            has_external_task_id: false,
            operator: body.operator,
            evidence: body.evidence,
            created_at: "2026-12-25T10:00:00Z",
          });
        },
      ),
    );

    const user = userEvent.setup();
    renderPanel();

    expect(await screen.findByText(/tts_audio/)).toBeVisible();
    expect(screen.queryByRole("option", { name: /录入外部任务号/ })).toBeNull();
    await user.type(screen.getByLabelText("操作人"), "ops-bob");
    await user.type(screen.getByLabelText("对账依据"), "Billing shows 0 charge");
    await user.click(screen.getByRole("button", { name: "提交人工对账" }));

    await waitFor(() => expect(submittedResolution).toBe("confirm_not_charged"));
  });

  it("displays API conflict errors clearly", async () => {
    server.use(
      http.get("/api/desktop/v1/video-projects/project-rec-1/reconciliations", () =>
        HttpResponse.json({
          project_id: "project-rec-1",
          pending: [
            {
              operation: "image",
              step_key: "keyframe_images",
              attempt_id: "att-img-1",
              legacy_attempt_sequence: null,
              provider: "tencent_vod_aigc",
              model: "OG:image2_high",
              status: "unreconciled",
              error_code: "IMAGE_PROVIDER_UNAVAILABLE",
              error_detail: "timeout",
            },
          ],
          records: [],
        }),
      ),
      http.post("/api/desktop/v1/video-projects/project-rec-1/reconciliations", () =>
        HttpResponse.json(
          {
            code: "RECONCILIATION_ALREADY_RESOLVED",
            title: "Reconciliation conflict",
            detail: "Already reconciled by another operator.",
            status: 409,
          },
          { status: 409 },
        ),
      ),
    );

    const user = userEvent.setup();
    renderPanel();

    await user.type(await screen.findByLabelText("操作人"), "ops-carol");
    await user.type(screen.getByLabelText("对账依据"), "checked");
    await user.click(screen.getByRole("button", { name: "提交人工对账" }));

    expect(
      await screen.findByText("Already reconciled by another operator."),
    ).toBeVisible();
  });
});
