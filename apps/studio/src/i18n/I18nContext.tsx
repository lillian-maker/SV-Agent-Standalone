import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import { translate, type Locale, type TranslationKey } from "./messages";
import { I18nContext, type I18nContextValue } from "./useI18n";

export function I18nProvider({
  initialLocale = "zh-CN",
  children,
}: {
  initialLocale?: Locale;
  children: ReactNode;
}) {
  // Keep locale in memory only so browser storage stays clean of any app state.
  const [locale, setLocale] = useState<Locale>(initialLocale);

  useEffect(() => {
    if (globalThis.document?.documentElement) {
      globalThis.document.documentElement.lang = locale;
    }
  }, [locale]);

  const t = useCallback((key: TranslationKey) => translate(locale, key), [locale]);

  const value = useMemo<I18nContextValue>(() => ({ locale, setLocale, t }), [locale, t]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}
