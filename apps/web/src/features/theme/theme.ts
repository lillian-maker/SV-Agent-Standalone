import { PRODUCT_IDENTITY } from "../../config/productIdentity";
import { safeSessionGetItem, safeSessionSetItem } from "../operationRecovery";

export type ThemeMode = "light" | "dark";

export const THEME_STORAGE_KEY = `${PRODUCT_IDENTITY.slug}.theme`;

function isThemeMode(value: unknown): value is ThemeMode {
  return value === "light" || value === "dark";
}

export function resolveInitialTheme(options?: {
  persistHint?: boolean;
  readStorage?: boolean;
}): ThemeMode {
  const readStorage = options?.readStorage ?? true;
  try {
    const urlTheme = new URLSearchParams(window.location.search).get("theme");
    if (isThemeMode(urlTheme)) {
      if (options?.persistHint && readStorage) {
        safeSessionSetItem(THEME_STORAGE_KEY, urlTheme);
      }
      return urlTheme;
    }
  } catch {
    // Ignore URL parsing issues in non-browser contexts.
  }

  if (readStorage) {
    const stored = safeSessionGetItem(THEME_STORAGE_KEY);
    if (isThemeMode(stored)) {
      return stored;
    }
  }

  try {
    if (
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-color-scheme: dark)").matches
    ) {
      return "dark";
    }
  } catch {
    // Ignore matchMedia failures in sandboxed environments.
  }

  return "light";
}

export function applyTheme(theme: ThemeMode, options?: { persist?: boolean }): void {
  if (typeof document !== "undefined") {
    document.documentElement.setAttribute("data-theme", theme);
  }
  if (options?.persist) {
    safeSessionSetItem(THEME_STORAGE_KEY, theme);
  }
}

export function getCurrentTheme(): ThemeMode {
  if (typeof document !== "undefined") {
    const attr = document.documentElement.getAttribute("data-theme");
    if (isThemeMode(attr)) return attr;
  }
  return "light";
}
