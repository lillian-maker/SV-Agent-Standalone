import { useI18n } from "../../i18n/I18nContext";

export function BillingPage() {
  const { t } = useI18n();
  return (
    <section>
      <h1>{t("billing.title")}</h1>
      <p>{t("billing.placeholder")}</p>
      <p>{t("common.skeletonNotice")}</p>
    </section>
  );
}
export default BillingPage;
