import { WifiOff } from "lucide-react";

import { useI18n } from "../i18n/useI18n";
import { useOnlineStatus } from "./useOnlineStatus";

export function OfflineBanner() {
  const { t } = useI18n();
  const online = useOnlineStatus();

  if (online) return null;

  return (
    <div
      role="alert"
      className="flex items-center gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-label-sm text-risk"
    >
      <WifiOff className="h-lg w-lg shrink-0" aria-hidden="true" />
      <span>{t("common.offlineNotice")}</span>
    </div>
  );
}
