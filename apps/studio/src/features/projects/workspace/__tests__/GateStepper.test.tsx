import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../../../i18n/I18nContext";
import { GateStepper } from "../components/GateStepper";

describe("GateStepper (OBS-06)", () => {
  it("renders approved upstream gates and awaiting_decision final gate instead of pending", () => {
    render(
      <I18nProvider initialLocale="zh-CN">
        <GateStepper
          gates={[
            { gate_key: "script", status: "approved", updated_at: "2026-12-31T00:00:00Z" },
            { gate_key: "keyframes", status: "approved", updated_at: "2026-12-31T00:00:00Z" },
            { gate_key: "clips", status: "approved", updated_at: "2026-12-31T00:00:00Z" },
            { gate_key: "final", status: "awaiting_decision", updated_at: null },
          ]}
          onApprove={vi.fn()}
          onRequestRevise={vi.fn()}
        />
      </I18nProvider>,
    );

    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(4);
    expect(items[0]).toHaveAttribute("data-gate-status", "approved");
    expect(items[1]).toHaveAttribute("data-gate-status", "approved");
    expect(items[2]).toHaveAttribute("data-gate-status", "approved");
    expect(items[3]).toHaveAttribute("data-gate-status", "awaiting_decision");
    expect(screen.queryByText("待生成")).not.toBeInTheDocument();
  });
});
