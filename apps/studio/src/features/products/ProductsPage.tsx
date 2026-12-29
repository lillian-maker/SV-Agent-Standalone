import { useI18n } from "../../i18n/I18nContext";

export function ProductsPage() {
  const { t } = useI18n();
  return (
    <section>
      <h1>{t("products.title")}</h1>
      <p>{t("products.placeholder")}</p>
      <p>{t("common.skeletonNotice")}</p>
    </section>
  );
}
export default ProductsPage;
