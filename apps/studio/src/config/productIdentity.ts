export interface ProductIdentity {
  display_name_zh: string;
  display_name_en: string;
  slug: string;
  short_mark: string;
  api_name_suffix: string;
  service_suffix: string;
  description_zh: string;
}

declare const __PRODUCT_IDENTITY__: ProductIdentity;

export const PRODUCT_IDENTITY: ProductIdentity = __PRODUCT_IDENTITY__;
