import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ConfirmDialog } from "../ConfirmDialog";
import { ErrorStateCard } from "../ErrorStateCard";

describe("ConfirmDialog", () => {
  it("renders accessible modal dialog, cancels on Escape, and confirms cleanly", async () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    const user = userEvent.setup();

    render(
      <ConfirmDialog
        open
        title="确认删除"
        description="此操作无法撤销。"
        confirmLabel="确定删除"
        variant="danger"
        onConfirm={onConfirm}
        onCancel={onCancel}
      />,
    );

    const dialog = screen.getByRole("dialog", { name: "确认删除" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onCancel).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: "确定删除" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
});

describe("ErrorStateCard", () => {
  it("shows title, code, last-updated time, and invokes retry handler", async () => {
    const onRetry = vi.fn();
    const user = userEvent.setup();

    render(
      <ErrorStateCard
        title="读取失败"
        message="后端暂时不可用"
        code="DATABASE_UNAVAILABLE"
        lastUpdatedAt="2026年12月26日 12:00"
        onRetry={onRetry}
      />,
    );

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("读取失败");
    expect(alert).toHaveTextContent("DATABASE_UNAVAILABLE");
    expect(alert).toHaveTextContent("2026年12月26日 12:00");
    await user.click(screen.getByRole("button", { name: "重试读取" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});
