import { Wallet } from "lucide-react";

import { Card } from "../../components/ui/Card";
import { EmptyStateBlock } from "../../components/ui/EmptyStateBlock";
import { useI18n } from "../../i18n/useI18n";

export function BillingPage() {
  const { t } = useI18n();
  return (
    <div className="flex flex-col gap-lg">
      <header className="flex flex-wrap items-center justify-between gap-md">
        <h1 className="m-0 text-page-title text-on-surface">{t("billing.title")}</h1>
      </header>
      <Card>
        <EmptyStateBlock
          icon={Wallet}
          title={t("billing.placeholder")}
          description={t("common.placeholderSectionNotice")}
        />
      </Card>
    </div>
  );
}
export default BillingPage;
