import { Clapperboard } from "lucide-react";

import { Card } from "../../components/ui/Card";
import { EmptyStateBlock } from "../../components/ui/EmptyStateBlock";
import { useI18n } from "../../i18n/useI18n";

export function ProjectsPage() {
  const { t } = useI18n();
  return (
    <div className="flex flex-col gap-lg">
      <header className="flex flex-wrap items-center justify-between gap-md">
        <h1 className="m-0 text-page-title text-on-surface">{t("projects.title")}</h1>
      </header>
      <Card>
        <EmptyStateBlock
          icon={Clapperboard}
          title={t("projects.placeholder")}
          description={t("common.placeholderSectionNotice")}
        />
      </Card>
    </div>
  );
}
export default ProjectsPage;
