import { createRequire } from "node:module";
import { expect, test, type Page } from "@playwright/test";

const require = createRequire(import.meta.url);
const axeSource: string = require("axe-core").source;
const devBaseURL = process.env.STUDIO_DEV_E2E_BASE_URL ?? "http://127.0.0.1:15176";

async function assertShowcaseRedlines(page: Page) {
  await page.evaluate(axeSource);
  const res = await page.evaluate(async () => {
    const win = window as unknown as {
      axe: { run: () => Promise<{ violations: Array<{ id: string; impact?: string }> }> };
    };
    const axeRes = await win.axe.run();
    return {
      overflow: document.documentElement.scrollWidth > window.innerWidth,
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
      nativeControls: document.querySelectorAll('select, input[type="checkbox"], input[type="radio"]').length,
      nativeVideoControls: document.querySelectorAll("video[controls]").length,
      violations: axeRes.violations,
    };
  });
  expect(res.overflow, `horizontal overflow: ${res.scrollWidth} > ${res.innerWidth}`).toBe(false);
  expect(res.nativeControls).toBe(0);
  expect(res.nativeVideoControls).toBe(0);
  expect(res.violations).toEqual([]);
}

test("dev component showcase passes dual-viewport redlines and full keyboard operation", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const externalRequests: string[] = [];
  const notFoundUrls: string[] = [];

  page.on("response", (res) => {
    if (res.status() >= 400) notFoundUrls.push(`${res.status()} ${res.url()}`);
  });

  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(String(err)));
  page.on("request", (req) => {
    const url = req.url();
    if (/^https?:\/\//.test(url) && !url.startsWith(devBaseURL)) {
      externalRequests.push(url);
    }
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${devBaseURL}/dev/components`);
  await expect(page.getByTestId("studio-component-showcase")).toBeVisible();

  // Verify all 18 showcase sections (covering all 24 UI components) exist.
  for (const id of [
    "showcase-buttons",
    "showcase-segmented",
    "showcase-surfaces",
    "showcase-select",
    "showcase-checkbox",
    "showcase-badges",
    "showcase-nav",
    "showcase-tooltip",
    "showcase-inputs",
    "showcase-dialog",
    "showcase-table",
    "showcase-progress",
    "showcase-video",
    "showcase-upload",
    "showcase-credit",
    "showcase-skeleton",
    "showcase-empty",
    "showcase-taskbar",
  ]) {
    await expect(page.getByTestId(id)).toBeVisible();
  }

  // Dual-viewport redlines: 1440x900 and 1024x768.
  await assertShowcaseRedlines(page);
  await page.setViewportSize({ width: 1024, height: 768 });
  await assertShowcaseRedlines(page);

  // Keyboard operation sweep at 1440x900.
  await page.setViewportSize({ width: 1440, height: 900 });

  // 1. SegmentedControl: ArrowRight / Home / End
  const segSection = page.getByTestId("showcase-segmented");
  const tabGrid = segSection.getByRole("tab", { name: "网格" });
  await tabGrid.focus();
  await page.keyboard.press("ArrowRight");
  await expect(segSection.getByRole("tab", { name: "列表" })).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("End");
  await expect(segSection.getByRole("tab", { name: "时间线" })).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("Home");
  await expect(tabGrid).toHaveAttribute("aria-selected", "true");

  // 2. CustomSelect (normal 4-item): Enter open, ArrowDown, Enter select, Escape restores focus
  const ratioSelect = page.getByTestId("showcase-select-ratio");
  await ratioSelect.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("listbox")).toBeVisible();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(ratioSelect).toHaveText("横屏 16:9");
  await expect(ratioSelect).toBeFocused();

  await page.keyboard.press("Space");
  await expect(page.getByRole("listbox")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("listbox")).toHaveCount(0);
  await expect(ratioSelect).toBeFocused();

  // 3. CustomSelect (searchable 10-item): type to filter, ArrowDown/Enter
  const marketSelect = page.getByTestId("showcase-select-market");
  await marketSelect.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("searchbox")).toBeFocused();
  await page.keyboard.type("日本");
  await page.keyboard.press("Enter");
  await expect(marketSelect).toHaveText("日本站");

  // 4. CustomCheckbox: Space toggles unchecked -> checked -> unchecked
  const cb = page.locator("#showcase-cb-unchecked");
  await cb.focus();
  await expect(cb).toHaveAttribute("aria-checked", "false");
  await page.keyboard.press("Space");
  await expect(cb).toHaveAttribute("aria-checked", "true");
  await page.keyboard.press("Space");
  await expect(cb).toHaveAttribute("aria-checked", "false");

  // 5. GlassTooltip: focus opens, Escape dismisses
  const tipBtn = page.getByTestId("showcase-tooltip").getByRole("button");
  await tipBtn.focus();
  await expect(page.getByRole("tooltip")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("tooltip")).toHaveCount(0);

  // 6. ConfirmDialog: Enter opens, card width >= 320px at both viewports, Tab traps focus inside, Escape closes and restores focus
  const openDialogBtn = page.getByTestId("showcase-dialog").getByRole("button", { name: "打开常规确认弹窗" });
  await openDialogBtn.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect
    .poll(async () => Math.round((await dialog.boundingBox())?.width ?? 0), {
      message: "ConfirmDialog@1440 width must be >= 320px",
    })
    .toBeGreaterThanOrEqual(320);
  await page.setViewportSize({ width: 1024, height: 768 });
  await expect
    .poll(async () => Math.round((await dialog.boundingBox())?.width ?? 0), {
      message: "ConfirmDialog@1024 width must be >= 320px",
    })
    .toBeGreaterThanOrEqual(320);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.keyboard.press("Tab");
  const activeInDialog = await page.evaluate(() =>
    Boolean(document.activeElement?.closest('[role="dialog"]')),
  );
  expect(activeInDialog).toBe(true);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(openDialogBtn).toBeFocused();

  // 7. DataTable sort button: Enter toggles sort direction
  const sortBtn = page.getByTestId("showcase-table").getByRole("button", { name: "预估点数" });
  await sortBtn.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("showcase-table").locator('th[aria-sort="descending"]')).toHaveCount(1);

  // 8. VideoPlayer: Space toggles play state, ArrowRight moves slider, Enter toggles captions
  const videoCard = page.getByTestId("showcase-video");
  const playBtn = videoCard.getByRole("button", { name: "播放" }).nth(1);
  await playBtn.focus();
  await page.keyboard.press("Enter");
  await expect(videoCard.getByRole("button", { name: "暂停" }).first()).toBeVisible();

  const slider = videoCard.getByRole("slider").first();
  await slider.focus();
  await page.keyboard.press("ArrowRight");
  await expect(slider).not.toHaveAttribute("aria-valuenow", "0");

  const ccBtn = videoCard.getByRole("button", { name: "关闭字幕" }).first();
  await ccBtn.focus();
  await page.keyboard.press("Enter");
  await expect(videoCard.getByRole("button", { name: "开启字幕" }).first()).toHaveAttribute(
    "aria-pressed",
    "false",
  );

  // 9. GlobalTaskBar: Enter collapses and re-expands
  const taskCard = page.getByTestId("showcase-taskbar");
  const collapseBtn = taskCard.getByRole("button", { name: "收起" }).first();
  await collapseBtn.focus();
  await page.keyboard.press("Enter");
  const expandBtn = taskCard.getByRole("button", { name: /展开/ }).first();
  await expect(expandBtn).toBeVisible();
  await expandBtn.focus();
  await page.keyboard.press("Enter");
  await expect(taskCard.getByRole("button", { name: "收起" }).first()).toBeVisible();

  expect(externalRequests).toEqual([]);
  expect(notFoundUrls).toEqual([]);
  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});
