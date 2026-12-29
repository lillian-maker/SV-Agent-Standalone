import { enAccount, enAssets, enAuth, enBilling, enCommon, enCreate, enErrors, enProducts, enProjects } from "./locales/en-US";
import { zhAccount, zhAssets, zhAuth, zhBilling, zhCommon, zhCreate, zhErrors, zhProducts, zhProjects } from "./locales/zh-CN";

export type Locale = "zh-CN" | "en-US";

export const messages = {
  "zh-CN": {
    common: zhCommon,
    auth: zhAuth,
    create: zhCreate,
    projects: zhProjects,
    products: zhProducts,
    assets: zhAssets,
    billing: zhBilling,
    account: zhAccount,
    errors: zhErrors,
  },
  "en-US": {
    common: enCommon,
    auth: enAuth,
    create: enCreate,
    projects: enProjects,
    products: enProducts,
    assets: enAssets,
    billing: enBilling,
    account: enAccount,
    errors: enErrors,
  },
} as const;

type NamespaceMap = (typeof messages)["zh-CN"];

export type TranslationKey = {
  [NS in keyof NamespaceMap]: `${NS & string}.${keyof NamespaceMap[NS] & string}`;
}[keyof NamespaceMap];

export function translate(locale: Locale, key: TranslationKey): string {
  const [ns, name] = key.split(".") as [keyof NamespaceMap, string];
  const bundle = messages[locale][ns] as Record<string, string>;
  return bundle[name] ?? key;
}
