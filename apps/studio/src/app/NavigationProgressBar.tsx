import { useI18n } from "../i18n/useI18n";
import { useNavigationProgress } from "./navigationProgress";

/**
 * Indeterminate top hairline progress bar for slow lazy-route transitions (F-ACC-1 / A1 #7).
 * Omits aria-valuenow strictly so assistive tech announces indeterminate loading.
 */
export function NavigationProgressBar() {
  const { t } = useI18n();
  const visible = useNavigationProgress();

  if (!visible) return null;

  return (
    <div
      role="progressbar"
      aria-label={t("common.loading")}
      data-testid="studio-nav-progress"
      className="studio-z-toast pointer-events-none fixed top-0 right-0 left-0 h-1 overflow-hidden bg-primary-soft"
    >
      <div className="studio-nav-bar-indicator h-full bg-primary" />
    </div>
  );
}
