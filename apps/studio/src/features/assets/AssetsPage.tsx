import { useI18n } from "../../i18n/I18nContext";

export function AssetsPage() {
  const { t } = useI18n();
  return (
    <section>
      <h1>{t("assets.title")}</h1>
      <p>{t("assets.placeholder")}</p>
      <p>{t("common.skeletonNotice")}</p>
    </section>
  );
}
export default AssetsPage;
