import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { I18nProvider } from "../../i18n/I18nContext";
import { resetStudioMockState } from "../../mocks/handlers";
import { server } from "../../mocks/server";
import { AuthorizedVideo } from "../AuthorizedVideo";

describe("AuthorizedVideo", () => {
  it("requests a resource ticket via CSRF-protected API and renders video", async () => {
    resetStudioMockState({ signedIn: true });
    const { container } = render(
      <I18nProvider>
        <AuthorizedVideo
          resource={{
            kind: "video_project_artifact",
            projectId: "22222222-2222-4222-8222-222222222201",
          }}
        />
      </I18nProvider>,
    );

    await waitFor(() => {
      const video = container.querySelector("video");
      expect(video).not.toBeNull();
      expect(video?.getAttribute("src")).toBe(
        "/api/v1/video-projects/22222222-2222-4222-8222-222222222201/artifact",
      );
    });
  });

  it("shows alert and retries when ticket issuance fails", async () => {
    resetStudioMockState({ signedIn: true });
    let attempts = 0;
    server.use(
      http.post("/api/v1/auth/resource-tickets", () => {
        attempts += 1;
        if (attempts === 1) {
          return HttpResponse.json(
            {
              type: "/problems/err",
              title: "Err",
              status: 500,
              detail: "Temporary failure",
              code: "INTERNAL",
              request_id: "req-rt-1",
            },
            { status: 500 },
          );
        }
        return HttpResponse.json({
          resource_path: "/api/v1/video-projects/proj-1/artifact",
          expires_in_seconds: 300,
        });
      }),
    );

    const user = userEvent.setup();
    const { container } = render(
      <I18nProvider>
        <AuthorizedVideo resource={{ kind: "video_project_artifact", projectId: "proj-1" }} />
      </I18nProvider>,
    );

    await waitFor(() => expect(screen.getByRole("alert")).toBeVisible());
    await user.click(screen.getByRole("button", { name: "重试加载视频" }));
    await waitFor(() => expect(container.querySelector("video")).not.toBeNull());
  });
});
