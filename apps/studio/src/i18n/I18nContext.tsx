import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import {
  isLocaleLoaded,
  loadLocaleMessages,
  translate,
  type Locale,
  type TranslationKey,
} from "./messages";
import { I18nContext, type I18nContextValue } from "./useI18n";

export function I18nProvider({
  initialLocale = "zh-CN",
  children,
}: {
  initialLocale?: Locale;
  children: ReactNode;
}) {
  // Keep locale in memory only so browser storage stays clean of any app state.
  const [locale, setActiveLocale] = useState<Locale>(() =>
    isLocaleLoaded(initialLocale) ? initialLocale : "zh-CN",
  );
  const [isInitializing, setIsInitializing] = useState<boolean>(
    () => !isLocaleLoaded(initialLocale),
  );
  const [loadError, setLoadError] = useState<boolean>(false);
  const requestIdRef = useRef(0);

  useEffect(() => {
    if (isLocaleLoaded(initialLocale)) return;
    let cancelled = false;
    const reqId = (requestIdRef.current += 1);
    loadLocaleMessages(initialLocale)
      .then(() => {
        if (cancelled || requestIdRef.current !== reqId) return;
        setActiveLocale(initialLocale);
        setLoadError(false);
        setIsInitializing(false);
      })
      .catch(() => {
        if (cancelled || requestIdRef.current !== reqId) return;
        setActiveLocale("zh-CN");
        setLoadError(true);
        setIsInitializing(false);
      });
    return () => {
      cancelled = true;
    };
  }, [initialLocale]);

  useEffect(() => {
    if (globalThis.document?.documentElement) {
      globalThis.document.documentElement.lang = locale;
    }
  }, [locale]);

  const setLocale = useCallback((next: Locale) => {
    const reqId = (requestIdRef.current += 1);
    if (isLocaleLoaded(next)) {
      setLoadError(false);
      setActiveLocale(next);
      return;
    }
    // Keep displaying the previous locale until the target pack finishes loading (zero key/blank flash).
    loadLocaleMessages(next)
      .then(() => {
        if (requestIdRef.current !== reqId) return;
        setLoadError(false);
        setActiveLocale(next);
      })
      .catch(() => {
        if (requestIdRef.current !== reqId) return;
        setLoadError(true);
      });
  }, []);

  const t = useCallback((key: TranslationKey) => translate(locale, key), [locale]);

  const value = useMemo<I18nContextValue>(() => ({ locale, setLocale, t }), [locale, setLocale, t]);

  return (
    <I18nContext.Provider value={value}>
      {isInitializing ? (
        <main className="mx-auto w-full max-w-7xl p-page-padding">
          <div
            role="status"
            aria-busy="true"
            className="flex flex-col gap-md rounded-xl border border-border bg-surface p-card-padding shadow-card"
          >
            <div className="studio-skeleton-pulse h-6 w-1/2 rounded-sm bg-surface-soft" />
            <div className="studio-skeleton-pulse h-4 w-2/3 rounded-sm bg-surface-soft" />
          </div>
        </main>
      ) : (
        children
      )}
      {loadError ? (
        <div
          role="alert"
          className="studio-z-toast fixed bottom-md right-md flex max-w-sm items-center gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk shadow-card"
        >
          <span>{t("common.localeLoadError")}</span>
          <button
            type="button"
            onClick={() => setLoadError(false)}
            className="shrink-0 rounded-sm border border-risk-line bg-surface px-sm py-xs text-label-sm text-risk cursor-pointer hover:bg-risk-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            {t("common.close")}
          </button>
        </div>
      ) : null}
    </I18nContext.Provider>
  );
}
