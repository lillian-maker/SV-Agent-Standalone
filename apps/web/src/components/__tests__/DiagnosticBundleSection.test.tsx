import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { server } from "../../test/server";
import { DiagnosticBundleSection } from "../DiagnosticBundleSection";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("DiagnosticBundleSection", () => {
  it("does not trigger any request on mount and downloads ZIP only on click", async () => {
    let calls = 0;
    server.use(
      http.post("/api/desktop/v1/diagnostics/bundle", () => {
        calls += 1;
        return new HttpResponse(new Uint8Array([80, 75, 3, 4]), {
          status: 200,
          headers: {
            "Content-Type": "application/zip",
            "Content-Disposition": 'attachment; filename="diagnostic-bundle.zip"',
          },
        });
      }),
    );

    const createObjectUrl = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:test-zip");
    const revokeObjectUrl = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});

    render(<DiagnosticBundleSection />);
    expect(calls).toBe(0);

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "导出脱敏诊断包（ZIP）" }));

    await waitFor(() => expect(calls).toBe(1));
    expect(await screen.findByRole("status")).toHaveTextContent("脱敏诊断包已下载到本地");
    expect(createObjectUrl).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(revokeObjectUrl).toHaveBeenCalledTimes(1);
  });

  it("shows a governance-role refusal message when server returns 403", async () => {
    server.use(
      http.post("/api/desktop/v1/diagnostics/bundle", () =>
        HttpResponse.json(
          { error: { code: "ROLE_FORBIDDEN", message: "forbidden" } },
          { status: 403 },
        ),
      ),
    );

    render(<DiagnosticBundleSection />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "导出脱敏诊断包（ZIP）" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "仅工作区治理角色（owner / billing_admin）可导出诊断包。",
    );
  });
});
