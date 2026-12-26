import { useEffect, useState } from "react";

import { applyTheme, resolveInitialTheme, type ThemeMode } from "./theme";

export function ThemeToggle() {
  const [theme, setTheme] = useState<ThemeMode>(() => resolveInitialTheme());

  useEffect(() => {
    applyTheme(theme, { persist: false });
  }, [theme]);

  const isDark = theme === "dark";

  function handleToggle() {
    const next: ThemeMode = isDark ? "light" : "dark";
    setTheme(next);
    applyTheme(next, { persist: true });
  }

  return (
    <button
      type="button"
      className="theme-toggle"
      aria-pressed={isDark}
      onClick={handleToggle}
    >
      {isDark ? "切换浅色" : "切换暗色"}
    </button>
  );
}
