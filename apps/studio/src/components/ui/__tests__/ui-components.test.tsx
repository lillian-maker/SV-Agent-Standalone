import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { Clapperboard } from "lucide-react";
import { createRef, useState } from "react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  ConfirmDialog,
  CreditEstimateBar,
  CustomCheckbox,
  CustomSelect,
  DataTable,
  EmptyStateBlock,
  GlassTooltip,
  GlobalTaskBar,
  NeutralBadge,
  PrimaryButton,
  ProgressBar,
  RiskBadge,
  SecondaryButton,
  SegmentedControl,
  SkeletonCard,
  StatusBadge,
  StickyBar,
  SurfaceWell,
  Textarea,
  TextInput,
  UploadDropzone,
  VideoPlayer,
} from "../index";

function renderWithProviders(ui: React.ReactElement) {
  return render(
    <I18nProvider>
      <MemoryRouter>{ui}</MemoryRouter>
    </I18nProvider>,
  );
}

describe("design system UI components", () => {
  it("renders buttons, badges, surfaces, progress, skeleton, and empty state with zero axe violations", async () => {
    const { container } = renderWithProviders(
      <main>
        <Card>
          <CardHeader>
            <CardTitle>卡片标题</CardTitle>
          </CardHeader>
          <CardContent>
            <PrimaryButton>主操作</PrimaryButton>
            <PrimaryButton loading>加载中</PrimaryButton>
            <SecondaryButton variant="destructive">危险操作</SecondaryButton>
            <SurfaceWell>浅底槽</SurfaceWell>
            <StickyBar sticky={false}>工具栏</StickyBar>
            <RiskBadge>失败</RiskBadge>
            <NeutralBadge>草稿</NeutralBadge>
            <StatusBadge variant="success">已完成</StatusBadge>
            <StatusBadge variant="provisional">暂定</StatusBadge>
            <ProgressBar value={60} label="进度" />
            <SkeletonCard variant="list" />
            <EmptyStateBlock
              icon={Clapperboard}
              title="空状态"
              description="暂无数据"
              actionLabel="去创作"
              onAction={() => {}}
            />
          </CardContent>
        </Card>
      </main>,
    );

    expect(screen.getByRole("progressbar", { name: "进度" })).toHaveAttribute("aria-valuenow", "60");
    expect(screen.getByRole("button", { name: "加载中" })).toHaveAttribute("aria-busy", "true");
    expect(container.querySelectorAll("select, input[type='checkbox'], input[type='radio']").length).toBe(0);
    const results = await axe.run(container);
    expect(results.violations).toEqual([]);
  });

  it("supports keyboard navigation on SegmentedControl and CustomCheckbox", async () => {
    const user = userEvent.setup();
    function Harness() {
      const [val, setVal] = useState("a");
      const [checked, setChecked] = useState(false);
      return (
        <div>
          <SegmentedControl
            ariaLabel="模式"
            value={val}
            onChange={setVal}
            options={[
              { value: "a", label: "选项一" },
              { value: "b", label: "选项二" },
              { value: "c", label: "选项三" },
            ]}
          />
          <CustomCheckbox checked={checked} onChange={setChecked} label="同意条款" />
          <span data-testid="seg-val">{val}</span>
        </div>
      );
    }

    renderWithProviders(<Harness />);
    const tabA = screen.getByRole("tab", { name: "选项一" });
    tabA.focus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByTestId("seg-val")).toHaveTextContent("b");
    await user.keyboard("{End}");
    expect(screen.getByTestId("seg-val")).toHaveTextContent("c");

    const cb = screen.getByRole("checkbox", { name: "同意条款" });
    expect(cb).toHaveAttribute("aria-checked", "false");
    cb.focus();
    await user.keyboard(" ");
    expect(cb).toHaveAttribute("aria-checked", "true");
  });

  it("enables built-in search for CustomSelect when options >= 8 and supports keyboard selection", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    const options = Array.from({ length: 10 }, (_, idx) => ({
      value: `opt-${idx + 1}`,
      label: `市场 ${idx + 1}`,
    }));

    renderWithProviders(
      <div>
        <label htmlFor="market-sel">市场</label>
        <CustomSelect id="market-sel" ariaLabel="市场" options={options} value="opt-1" onChange={onChange} />
      </div>,
    );

    const trigger = screen.getByRole("combobox", { name: "市场" });
    await user.click(trigger);
    const search = screen.getByRole("searchbox");
    await user.type(search, "市场 9");
    expect(screen.getByRole("option", { name: "市场 9" })).toBeVisible();
    await user.keyboard("{Enter}");
    expect(onChange).toHaveBeenCalledWith("opt-9");
    await waitFor(() => expect(trigger).toHaveFocus());
  });

  it("opens and dismisses GlassTooltip and ConfirmDialog via keyboard", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    function Harness() {
      const [open, setOpen] = useState(false);
      return (
        <div>
          <GlassTooltip content="口径提示">
            <PrimaryButton onClick={() => setOpen(true)}>打开弹窗</PrimaryButton>
          </GlassTooltip>
          <ConfirmDialog
            open={open}
            onOpenChange={setOpen}
            title="确认删除"
            description="删除后不可恢复"
            variant="destructive"
            onConfirm={onConfirm}
          />
        </div>
      );
    }

    renderWithProviders(<Harness />);
    const trigger = screen.getByRole("button", { name: "打开弹窗" });
    trigger.focus();
    await waitFor(() => expect(screen.getByRole("tooltip")).toHaveTextContent("口径提示"));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("tooltip")).not.toBeInTheDocument());

    await user.click(trigger);
    expect(screen.getByRole("dialog", { name: "确认删除" })).toBeVisible();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("renders CreditEstimateBar with mandatory provisional badge, thousands separators, and handles null balance", () => {
    const { rerender } = renderWithProviders(
      <CreditEstimateBar estimatedCredits={80} provisional availableCredits={null} />,
    );
    expect(screen.getByText("80")).toBeVisible();
    expect(screen.getByText("暂定")).toBeVisible();
    expect(screen.getByText("余额暂不可用")).toBeVisible();

    rerender(
      <I18nProvider key="zh-CN" initialLocale="zh-CN">
        <MemoryRouter>
          <CreditEstimateBar estimatedCredits={12480} provisional availableCredits={105000} />
        </MemoryRouter>
      </I18nProvider>,
    );
    expect(screen.getByText("12,480")).toBeVisible();
    expect(screen.getByText(/105,000/)).toBeVisible();

    rerender(
      <I18nProvider key="en-US" initialLocale="en-US">
        <MemoryRouter>
          <CreditEstimateBar estimatedCredits={12480} provisional={false} availableCredits={30} />
        </MemoryRouter>
      </I18nProvider>,
    );
    expect(screen.getByText("12,480")).toBeVisible();
    expect(screen.queryByText("Provisional")).not.toBeInTheDocument();
    expect(screen.getByText("Insufficient balance")).toBeVisible();
  });

  it("renders VideoPlayer without native controls, supports captions toggle, UploadDropzone validates, and GlobalTaskBar collapses", async () => {
    const user = userEvent.setup();
    const onFileSelect = vi.fn();
    const { container } = renderWithProviders(
      <div>
        <VideoPlayer durationSeconds={15} captionText="字幕内容" />
        <UploadDropzone
          accept=".png"
          acceptedFormatsLabel="PNG"
          maxSizeBytes={100}
          maxSizeLabel="100B"
          onFileSelect={onFileSelect}
        />
        <DataTable
          caption="数据表"
          columns={[
            { key: "name", header: "名称", sortable: true, render: (r: { id: string; name: string }) => r.name },
          ]}
          rows={[{ id: "1", name: "项目一" }]}
          getRowKey={(r) => r.id}
        />
        <TextInput label="标题" error="必填" />
        <Textarea label="文案" />
        <GlobalTaskBar
          inlinePreview
          tasks={[{ id: "t1", projectId: "p1", title: "测试任务", summary: "运行中", progress: 40, status: "running" }]}
        />
      </div>,
    );

    const video = container.querySelector("video");
    expect(video).not.toBeNull();
    expect(video?.hasAttribute("controls")).toBe(false);

    const ccBtn = screen.getByRole("button", { name: "关闭字幕" });
    await user.click(ccBtn);
    expect(screen.getByRole("button", { name: "开启字幕" })).toHaveAttribute("aria-pressed", "false");

    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    await user.upload(fileInput, new File(["x".repeat(200)], "big.png", { type: "image/png" }));
    expect(screen.getByText("文件超出大小上限，请重新选择。")).toBeVisible();
    expect(onFileSelect).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "收起" }));
    expect(screen.getByRole("button", { name: /展开/ })).toBeVisible();
  });

  it("forwards refs on TextInput and Textarea and supports focus()", () => {
    const inputRef = createRef<HTMLInputElement>();
    const textareaRef = createRef<HTMLTextAreaElement>();
    renderWithProviders(
      <div>
        <TextInput ref={inputRef} label="Ref输入框" />
        <Textarea ref={textareaRef} label="Ref文本域" />
      </div>,
    );
    expect(inputRef.current).toBeInstanceOf(HTMLInputElement);
    inputRef.current?.focus();
    expect(inputRef.current).toHaveFocus();

    expect(textareaRef.current).toBeInstanceOf(HTMLTextAreaElement);
    textareaRef.current?.focus();
    expect(textareaRef.current).toHaveFocus();
  });

  it("GlobalTaskBar pill includes status words, announces new failure politely once, and handles Escape strictly inside panel", async () => {
    const user = userEvent.setup();
    const { rerender } = renderWithProviders(
      <div>
        <button type="button">outside-btn</button>
        <GlobalTaskBar
          inlinePreview
          defaultCollapsed
          tasks={[
            { id: "t1", projectId: "p1", title: "随行杯短视频", summary: "正在生成", progress: 40, status: "running" },
          ]}
        />
      </div>,
    );

    const pill = screen.getByRole("button", { name: /生成中.*随行杯短视频/ });
    expect(pill).toHaveAttribute("aria-expanded", "false");

    // Transition to failed while collapsed -> polite live region announces once
    rerender(
      <I18nProvider>
        <MemoryRouter>
          <div>
            <button type="button">outside-btn</button>
            <GlobalTaskBar
              inlinePreview
              defaultCollapsed
              tasks={[
                { id: "t1", projectId: "p1", title: "随行杯短视频", summary: "生成失败", status: "failed" },
              ]}
            />
          </div>
        </MemoryRouter>
      </I18nProvider>,
    );
    const failedPill = screen.getByRole("button", { name: /1 个任务失败.*随行杯短视频/ });
    expect(failedPill).toBeVisible();
    const liveRegion = screen.getByRole("status");
    expect(liveRegion).toHaveAttribute("aria-live", "polite");
    expect(liveRegion).toHaveTextContent("后台任务失败：随行杯短视频");

    // Re-render with identical failed task must not duplicate text or change live region
    rerender(
      <I18nProvider>
        <MemoryRouter>
          <div>
            <button type="button">outside-btn</button>
            <GlobalTaskBar
              inlinePreview
              defaultCollapsed
              tasks={[
                { id: "t1", projectId: "p1", title: "随行杯短视频", summary: "生成失败重试提示", status: "failed" },
              ]}
            />
          </div>
        </MemoryRouter>
      </I18nProvider>,
    );
    expect(liveRegion).toHaveTextContent(/^后台任务失败：随行杯短视频$/);

    // Expand panel
    await user.click(failedPill);
    expect(screen.getByRole("button", { name: "收起" })).toHaveAttribute("aria-expanded", "true");

    // Escape pressed while focus is OUTSIDE panel must NOT collapse it
    const outsideBtn = screen.getByRole("button", { name: "outside-btn" });
    outsideBtn.focus();
    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: "收起" })).toBeVisible();

    // Escape pressed while focus is INSIDE panel collapses and restores focus to pill
    const collapseBtn = screen.getByRole("button", { name: "收起" });
    collapseBtn.focus();
    await user.keyboard("{Escape}");
    const restoredPill = screen.getByRole("button", { name: /1 个任务失败.*随行杯短视频/ });
    expect(restoredPill).toHaveAttribute("aria-expanded", "false");
    await waitFor(() => expect(restoredPill).toHaveFocus());
  });

  it("renders English GlobalTaskBar status word pill and polite failure announcement", () => {
    const { rerender } = render(
      <I18nProvider initialLocale="en-US">
        <MemoryRouter>
          <GlobalTaskBar
            inlinePreview
            defaultCollapsed
            tasks={[
              { id: "t1", projectId: "p1", title: "Tumbler Video", summary: "In progress", progress: 50, status: "running" },
            ]}
          />
        </MemoryRouter>
      </I18nProvider>,
    );
    expect(screen.getByRole("button", { name: /Generating.*Tumbler Video/ })).toBeVisible();

    rerender(
      <I18nProvider initialLocale="en-US">
        <MemoryRouter>
          <GlobalTaskBar
            inlinePreview
            defaultCollapsed
            tasks={[
              { id: "t1", projectId: "p1", title: "Tumbler Video", summary: "Failed", status: "failed" },
            ]}
          />
        </MemoryRouter>
      </I18nProvider>,
    );
    expect(screen.getByRole("button", { name: /1 failed.*Tumbler Video/ })).toBeVisible();
    expect(screen.getByRole("status")).toHaveTextContent("Background task failed: Tumbler Video");
  });

  it("joins multiple newly failed task titles using locale-specific listSeparator", () => {
    const zhRender = render(
      <I18nProvider initialLocale="zh-CN">
        <MemoryRouter>
          <GlobalTaskBar
            inlinePreview
            defaultCollapsed
            tasks={[
              { id: "t1", projectId: "p1", title: "任务甲", summary: "运行中", status: "running" },
              { id: "t2", projectId: "p2", title: "任务乙", summary: "运行中", status: "running" },
            ]}
          />
        </MemoryRouter>
      </I18nProvider>,
    );
    zhRender.rerender(
      <I18nProvider initialLocale="zh-CN">
        <MemoryRouter>
          <GlobalTaskBar
            inlinePreview
            defaultCollapsed
            tasks={[
              { id: "t1", projectId: "p1", title: "任务甲", summary: "失败", status: "failed" },
              { id: "t2", projectId: "p2", title: "任务乙", summary: "失败", status: "failed" },
            ]}
          />
        </MemoryRouter>
      </I18nProvider>,
    );
    expect(screen.getByRole("status")).toHaveTextContent(/^后台任务失败：任务甲、任务乙$/);
    zhRender.unmount();

    const enRender = render(
      <I18nProvider initialLocale="en-US">
        <MemoryRouter>
          <GlobalTaskBar
            inlinePreview
            defaultCollapsed
            tasks={[
              { id: "t1", projectId: "p1", title: "Task A", summary: "Running", status: "running" },
              { id: "t2", projectId: "p2", title: "Task B", summary: "Running", status: "running" },
            ]}
          />
        </MemoryRouter>
      </I18nProvider>,
    );
    enRender.rerender(
      <I18nProvider initialLocale="en-US">
        <MemoryRouter>
          <GlobalTaskBar
            inlinePreview
            defaultCollapsed
            tasks={[
              { id: "t1", projectId: "p1", title: "Task A", summary: "Failed", status: "failed" },
              { id: "t2", projectId: "p2", title: "Task B", summary: "Failed", status: "failed" },
            ]}
          />
        </MemoryRouter>
      </I18nProvider>,
    );
    expect(screen.getByRole("status")).toHaveTextContent(/^Background task failed: Task A, Task B$/);
  });
});
