import {
  zhAccount,
  zhAssets,
  zhAuth,
  zhBilling,
  zhCommon,
  zhCreate,
  zhErrors,
  zhProducts,
  zhProjects,
} from "./locales/zh-CN";

export type Locale = "zh-CN" | "en-US";

export const zhMessages = {
  common: zhCommon,
  auth: zhAuth,
  create: zhCreate,
  projects: zhProjects,
  products: zhProducts,
  assets: zhAssets,
  billing: zhBilling,
  account: zhAccount,
  errors: zhErrors,
} as const;

type NamespaceMap = typeof zhMessages;

export type LocaleBundle = {
  [NS in keyof NamespaceMap]: { [K in keyof NamespaceMap[NS]]: string };
};

export type TranslationKey = {
  [NS in keyof NamespaceMap]: `${NS & string}.${keyof NamespaceMap[NS] & string}`;
}[keyof NamespaceMap];

const loadedBundles: Partial<Record<Locale, LocaleBundle>> = {
  "zh-CN": zhMessages,
};

const inflightLoads = new Map<Locale, Promise<LocaleBundle>>();

const defaultLocaleLoader = async (locale: Locale): Promise<LocaleBundle> => {
  if (locale === "zh-CN") return zhMessages;
  const mod = await import("./locales/en-US");
  return {
    common: mod.enCommon,
    auth: mod.enAuth,
    create: mod.enCreate,
    projects: mod.enProjects,
    products: mod.enProducts,
    assets: mod.enAssets,
    billing: mod.enBilling,
    account: mod.enAccount,
    errors: mod.enErrors,
  };
};

let localeLoader: (locale: Locale) => Promise<LocaleBundle> = defaultLocaleLoader;

export function isLocaleLoaded(locale: Locale): boolean {
  return Boolean(loadedBundles[locale]);
}

export function loadLocaleMessages(locale: Locale): Promise<LocaleBundle> {
  const cached = loadedBundles[locale];
  if (cached) return Promise.resolve(cached);

  const pending = inflightLoads.get(locale);
  if (pending) return pending;

  const promise = localeLoader(locale)
    .then((bundle) => {
      loadedBundles[locale] = bundle;
      inflightLoads.delete(locale);
      return bundle;
    })
    .catch((error: unknown) => {
      inflightLoads.delete(locale);
      throw error;
    });

  inflightLoads.set(locale, promise);
  return promise;
}

export function translate(locale: Locale, key: TranslationKey): string {
  const [ns, name] = key.split(".") as [keyof NamespaceMap, string];
  const bundle = loadedBundles[locale] ?? zhMessages;
  const nsMap = bundle[ns] as Record<string, string>;
  return nsMap[name] ?? key;
}

export function setLocaleLoaderForTests(
  loader: ((locale: Locale) => Promise<LocaleBundle>) | null,
): void {
  localeLoader = loader ?? defaultLocaleLoader;
}

export function resetLocaleCacheForTests(): void {
  delete loadedBundles["en-US"];
  inflightLoads.clear();
  localeLoader = defaultLocaleLoader;
}
