import { useI18n } from "../../i18n/I18nContext";

export function ProjectsPage() {
  const { t } = useI18n();
  return (
    <section>
      <h1>{t("projects.title")}</h1>
      <p>{t("projects.placeholder")}</p>
      <p>{t("common.skeletonNotice")}</p>
    </section>
  );
}
export default ProjectsPage;
