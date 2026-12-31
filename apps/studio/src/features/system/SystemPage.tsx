import { ArrowLeft } from "lucide-react";
import { Link } from "react-router-dom";

import { useI18n } from "../../i18n/useI18n";
import { getSystemMessages } from "./messages";
import { SystemLinksPanel } from "./SystemLinksPanel";

export function SystemPage() {
  const { locale } = useI18n();
  const m = getSystemMessages(locale);

  return (
    <div className="flex flex-col gap-lg">
      <header className="flex flex-wrap items-start justify-between gap-md">
        <div className="flex flex-col gap-xs">
          <h1 className="m-0 text-page-title text-on-surface">{m.pageTitle}</h1>
          <p className="m-0 text-body-sm text-on-surface-muted">{m.pageSubtitle}</p>
        </div>
        <div className="flex flex-wrap items-center gap-sm">
          <Link
            to="/account"
            className="studio-transition-fast inline-flex h-btn-height items-center gap-xs rounded-sm border border-border-strong bg-surface px-md text-label text-on-surface no-underline hover:border-primary hover:text-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            <ArrowLeft className="h-lg w-lg shrink-0" aria-hidden="true" />
            <span>{m.backToAccount}</span>
          </Link>
          <Link
            to="/create"
            className="studio-transition-fast inline-flex h-btn-height items-center gap-xs rounded-sm border border-border-strong bg-surface px-md text-label text-on-surface no-underline hover:border-primary hover:text-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            <span>{m.backToCreate}</span>
          </Link>
        </div>
      </header>

      <SystemLinksPanel />
    </div>
  );
}

export default SystemPage;
