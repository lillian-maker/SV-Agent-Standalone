import type { Page } from "@playwright/test";

export interface A11yAuditResult {
  theme: string;
  nestedMainCount: number;
  invalidTabs: string[];
  tinyFonts: Array<{ text: string; fontSize: number }>;
  contrastFailures: Array<{
    tag: string;
    text: string;
    ratio: number;
    required: number;
    fg: string;
    bg: string;
  }>;
  overflowAt320: boolean;
}

export async function runA11yAudit(page: Page): Promise<A11yAuditResult> {
  const desktopAudit = await page.evaluate(() => {
    function parseRgba(input: string): [number, number, number, number] | null {
      const m = input.match(
        /rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)/,
      );
      if (!m) return null;
      return [
        Number(m[1]),
        Number(m[2]),
        Number(m[3]),
        m[4] === undefined ? 1 : Number(m[4]),
      ];
    }

    function relativeLuminance(rgb: [number, number, number]): number {
      const toLinear = (c: number) => {
        const s = c / 255;
        return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
      };
      return 0.2126 * toLinear(rgb[0]) + 0.7152 * toLinear(rgb[1]) + 0.0722 * toLinear(rgb[2]);
    }

    function contrastRatio(
      fg: [number, number, number],
      bg: [number, number, number],
    ): number {
      const l1 = relativeLuminance(fg);
      const l2 = relativeLuminance(bg);
      return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    }

    function effectiveBg(el: Element): [number, number, number] {
      const layers: Array<[number, number, number, number]> = [];
      let cur: Element | null = el;
      while (cur) {
        const bg = parseRgba(getComputedStyle(cur).backgroundColor);
        if (bg && bg[3] > 0) {
          layers.push(bg);
          if (bg[3] >= 0.99) break;
        }
        cur = cur.parentElement;
      }
      const theme = document.documentElement.getAttribute("data-theme");
      let base: [number, number, number] = theme === "dark" ? [17, 20, 24] : [246, 247, 249];
      for (let i = layers.length - 1; i >= 0; i -= 1) {
        const [r, g, b, a] = layers[i];
        base = [
          Math.round(r * a + base[0] * (1 - a)),
          Math.round(g * a + base[1] * (1 - a)),
          Math.round(b * a + base[2] * (1 - a)),
        ];
      }
      return base;
    }

    const nestedMainCount = document.querySelectorAll("main main").length;

    const invalidTabs: string[] = [];
    document.querySelectorAll('[role="tab"]').forEach((tab) => {
      if (!tab.hasAttribute("aria-selected")) {
        invalidTabs.push(`missing aria-selected: ${tab.textContent?.trim() ?? ""}`);
      }
      if (!tab.closest('[role="tablist"]')) {
        invalidTabs.push(`tab outside tablist: ${tab.textContent?.trim() ?? ""}`);
      }
    });

    const tinyFonts: Array<{ text: string; fontSize: number }> = [];
    const contrastFailures: A11yAuditResult["contrastFailures"] = [];

    const candidates = document.querySelectorAll("h1, h2, h3, h4, p, a, button, label, span, strong, small, li, dt, dd, code");
    candidates.forEach((el) => {
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return;
      const style = getComputedStyle(el);
      if (style.visibility === "hidden" || style.display === "none") return;
      // Only check elements with direct non-empty text nodes to avoid double-counting wrappers.
      const directText = Array.from(el.childNodes)
        .filter((node) => node.nodeType === Node.TEXT_NODE)
        .map((node) => node.textContent ?? "")
        .join("")
        .trim();
      if (!directText) return;

      const fontSize = parseFloat(style.fontSize);
      if (Number.isFinite(fontSize) && fontSize < 11.9) {
        tinyFonts.push({ text: directText.slice(0, 40), fontSize });
      }

      if ((el as HTMLButtonElement).disabled || el.getAttribute("aria-disabled") === "true") {
        return;
      }
      const fg = parseRgba(style.color);
      if (!fg) return;
      const bg = effectiveBg(el);
      const ratio = contrastRatio([fg[0], fg[1], fg[2]], bg);
      const weight = Number(style.fontWeight) || 400;
      const isLarge = fontSize >= 24 || (fontSize >= 18.66 && weight >= 700);
      const required = isLarge ? 3.0 : 4.5;
      if (ratio + 0.05 < required) {
        contrastFailures.push({
          tag: el.tagName.toLowerCase(),
          text: directText.slice(0, 40),
          ratio: Number(ratio.toFixed(2)),
          required,
          fg: style.color,
          bg: `rgb(${bg[0]}, ${bg[1]}, ${bg[2]})`,
        });
      }
    });

    return {
      theme: document.documentElement.getAttribute("data-theme") ?? "light",
      nestedMainCount,
      invalidTabs,
      tinyFonts,
      contrastFailures,
    };
  });

  const prevViewport = page.viewportSize();
  await page.setViewportSize({ width: 320, height: 740 });
  const overflowAt320 = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
  );
  if (prevViewport) {
    await page.setViewportSize(prevViewport);
  }

  return { ...desktopAudit, overflowAt320 };
}
