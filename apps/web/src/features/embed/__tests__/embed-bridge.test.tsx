import fs from "node:fs";
import path from "node:path";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  EMBED_PROTOCOL,
  findForbiddenCredentialParam,
  handleEmbedMessageEvent,
  installInMemoryEmbedAuthProvider,
  isAllowedEmbedSubworkbench,
  isValidMatterRef,
  parseAllowedFrameAncestors,
} from "../embedBridge";
import { getAuthTokenProvider, resetAuthTokenProvider } from "../../auth/tokenProvider";
import { ThemeToggle } from "../../theme/ThemeToggle";
import { applyTheme, resolveInitialTheme } from "../../theme/theme";
import { EmbedWorkbenchPage } from "../../../routes/EmbedWorkbenchPage";

afterEach(() => {
  resetAuthTokenProvider();
  vi.restoreAllMocks();
  document.documentElement.removeAttribute("data-theme");
});

describe("embedBridge security & protocol", () => {
  it("allows only the 4 controlled sub-workbenches (review, timeline-diff, media-upload, assets)", () => {
    expect(isAllowedEmbedSubworkbench("review")).toBe(true);
    expect(isAllowedEmbedSubworkbench("timeline-diff")).toBe(true);
    expect(isAllowedEmbedSubworkbench("media-upload")).toBe(true);
    expect(isAllowedEmbedSubworkbench("assets")).toBe(true);
    expect(isAllowedEmbedSubworkbench("billing")).toBe(false);
    expect(isAllowedEmbedSubworkbench("tasks")).toBe(false);
    expect(isAllowedEmbedSubworkbench("settings")).toBe(false);
  });

  it("validates matter_ref and forbids credential params in URL search or hash", () => {
    expect(isValidMatterRef("mr_AbCdEf0123456789_-xyz")).toBe(true);
    expect(isValidMatterRef("mr_short")).toBe(false);
    expect(isValidMatterRef("tok_AbCdEf0123456789_-xyz")).toBe(false);

    expect(findForbiddenCredentialParam("?matter_ref=mr_1234567890123456", "")).toBeNull();
    expect(findForbiddenCredentialParam("?token=secret", "")).toBe("token");
    expect(findForbiddenCredentialParam("?ACCESS_TOKEN=secret", "")).toBe("access_token");
    expect(findForbiddenCredentialParam("", "#ticket=abc")).toBe("ticket");
    expect(findForbiddenCredentialParam("", "#/embed/review?bearer=abc")).toBe("bearer");
  });

  it("parses only strict origin entries from embed-config.json (fail-closed)", () => {
    expect(parseAllowedFrameAncestors(null)).toEqual([]);
    expect(
      parseAllowedFrameAncestors({
        allowed_frame_ancestors: [
          "https://shell.example.com",
          "https://shell.example.com/",
          "http://127.0.0.1:15179",
          "*",
          "https://*.example.com",
          "javascript:alert(1)",
          "https://shell.example.com/path",
        ],
      }),
    ).toEqual(["https://shell.example.com", "http://127.0.0.1:15179"]);
  });

  it("ignores postMessage from disallowed origins or wrong protocol", () => {
    const onSession = vi.fn();
    const onTheme = vi.fn();
    const allowedOrigins = ["https://shell.example.com"];

    expect(
      handleEmbedMessageEvent(
        {
          origin: "https://evil.example.com",
          data: { protocol: EMBED_PROTOCOL, type: "sage.embed.session", access_token: "abc" },
        },
        { allowedOrigins, onSession, onTheme },
      ),
    ).toBe(false);
    expect(onSession).not.toHaveBeenCalled();

    expect(
      handleEmbedMessageEvent(
        {
          origin: "https://shell.example.com",
          data: { protocol: "other", type: "sage.embed.theme", theme: "dark" },
        },
        { allowedOrigins, onSession, onTheme },
      ),
    ).toBe(false);
    expect(onTheme).not.toHaveBeenCalled();

    expect(
      handleEmbedMessageEvent(
        {
          origin: "https://shell.example.com",
          data: {
            protocol: EMBED_PROTOCOL,
            type: "sage.embed.session",
            access_token: "mem-only-token",
            billing_account_id: "acct-1",
            theme: "dark",
          },
        },
        { allowedOrigins, onSession, onTheme },
      ),
    ).toBe(true);
    expect(onSession).toHaveBeenCalledWith(
      expect.objectContaining({
        accessToken: "mem-only-token",
        billingAccountId: "acct-1",
        theme: "dark",
      }),
      "https://shell.example.com",
    );
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  });

  it("stores embed session strictly in JS memory with zero browser storage calls", () => {
    const sessionGet = vi.spyOn(Storage.prototype, "getItem");
    const sessionSet = vi.spyOn(Storage.prototype, "setItem");

    const handle = installInMemoryEmbedAuthProvider({
      accessToken: "mem-token",
      billingAccountId: "bill-1",
    });

    expect(getAuthTokenProvider().mode).toBe("sage_shell");
    expect(getAuthTokenProvider().getSession().accessToken).toBe("mem-token");
    expect(getAuthTokenProvider().getSession().billingAccountId).toBe("bill-1");

    handle.dispose();
    expect(getAuthTokenProvider().mode).toBe("standalone");
    expect(sessionGet).not.toHaveBeenCalled();
    expect(sessionSet).not.toHaveBeenCalled();
  });

  it("refuses disallowed /embed/* sub-workbenches without accessing storage", () => {
    const getSpy = vi.spyOn(Storage.prototype, "getItem");
    const setSpy = vi.spyOn(Storage.prototype, "setItem");
    const queryClient = new QueryClient();

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/embed/billing?matter_ref=mr_1234567890123456"]}>
          <Routes>
            <Route path="/embed/:subworkbench" element={<EmbedWorkbenchPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(screen.getByRole("alert")).toHaveTextContent("该页面不支持受控嵌入模式");
    expect(getSpy).not.toHaveBeenCalled();
    expect(setSpy).not.toHaveBeenCalled();
  });

  it("resolves theme without storage when readStorage is false and toggles data-theme", () => {
    const getSpy = vi.spyOn(Storage.prototype, "getItem");
    const setSpy = vi.spyOn(Storage.prototype, "setItem");
    expect(resolveInitialTheme({ readStorage: false })).toBe("light");
    applyTheme("dark", { persist: false });
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(getSpy).not.toHaveBeenCalled();
    expect(setSpy).not.toHaveBeenCalled();

    render(<ThemeToggle />);
    const btn = screen.getByRole("button", { name: "切换暗色" });
    fireEvent.click(btn);
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(screen.getByRole("button", { name: "切换浅色" })).toBeInTheDocument();
  });
});

describe("Part A static CSS design-token hygiene", () => {
  const webSrc = path.resolve(process.cwd(), "src");
  const nonTokenCssFiles = [
    "styles/index.css",
    "features/sv-agent/styles/mission-control.css",
    "features/sv-agent/styles/evidence-artifacts.css",
    "features/sv-agent/styles/approval-replay.css",
    "features/sv-agent/styles/task-inbox.css",
    "features/sv-agent/styles/new-task.css",
  ];

  it("contains zero !important, zero hardcoded hex colors, zero misleading green vars, and zero dark inversion bombs", () => {
    for (const rel of nonTokenCssFiles) {
      const content = fs.readFileSync(path.join(webSrc, rel), "utf-8");
      expect(content, `${rel}: !important found`).not.toMatch(/!important/);
      expect(content, `${rel}: hardcoded hex found`).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
      expect(content, `${rel}: --evidence-green found`).not.toContain("--evidence-green");
      expect(content, `${rel}: --approval-green found`).not.toContain("--approval-green");
      expect(content, `${rel}: dark inversion bomb rgb/rgba`).not.toMatch(/rgba?\(\s*255\s*,\s*255\s*,\s*255/);
    }
  });
});
