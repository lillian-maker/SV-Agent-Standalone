import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { I18nProvider } from "../../i18n/I18nContext";
import { ErrorBoundary } from "../ErrorBoundary";
import { ForbiddenPage, NotFoundPage, SessionExpiredPage } from "../StatusPages";

function ThrowOnce({ flag }: { flag: { shouldThrow: boolean } }) {
  if (flag.shouldThrow) {
    throw new Error("boom");
  }
  return <p>ok</p>;
}

describe("Status pages, ErrorBoundary, and baseline accessibility", () => {
  it("renders 404, 403, and session expired pages with zero axe violations", async () => {
    const views = [
      { el: <NotFoundPage />, heading: /404/ },
      { el: <ForbiddenPage />, heading: /403/ },
      { el: <SessionExpiredPage />, heading: /会话已过期/ },
    ];

    for (const view of views) {
      const { container, unmount } = render(
        <I18nProvider>
          <MemoryRouter initialEntries={["/session-expired?return_to=%2Fprojects"]}>
            {view.el}
          </MemoryRouter>
        </I18nProvider>,
      );
      expect(screen.getByRole("heading", { name: view.heading })).toBeVisible();
      const results = await axe.run(container);
      expect(results.violations).toEqual([]);
      unmount();
    }
  });

  it("catches render errors in ErrorBoundary and recovers on retry", async () => {
    const user = userEvent.setup();
    const flag = { shouldThrow: true };
    const origError = console.error;
    console.error = () => {};

    try {
      render(
        <I18nProvider>
          <ErrorBoundary onReset={() => { flag.shouldThrow = false; }}>
            <ThrowOnce flag={flag} />
          </ErrorBoundary>
        </I18nProvider>,
      );
      expect(screen.getByRole("alert")).toBeVisible();
      await user.click(screen.getByRole("button", { name: "重试" }));
      expect(screen.getByText("ok")).toBeVisible();
    } finally {
      console.error = origError;
    }
  });
});
