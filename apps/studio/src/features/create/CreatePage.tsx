import { useI18n } from "../../i18n/I18nContext";

export function CreatePage() {
  const { t } = useI18n();
  return (
    <section>
      <h1>{t("create.title")}</h1>
      <p>{t("create.placeholder")}</p>
      <p>{t("common.skeletonNotice")}</p>
    </section>
  );
}
export default CreatePage;
