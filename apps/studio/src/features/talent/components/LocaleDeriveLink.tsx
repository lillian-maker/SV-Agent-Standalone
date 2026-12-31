import { Globe } from "lucide-react";
import { Link } from "react-router-dom";

import { useI18n } from "../../../i18n/useI18n";
import { getLocalesMessages } from "../../locales/messages";

export interface LocaleDeriveLinkProps {
  projectId: string;
  disabled?: boolean;
}

export function LocaleDeriveLink({ projectId, disabled = false }: LocaleDeriveLinkProps) {
  const { locale } = useI18n();
  const m = getLocalesMessages(locale);

  if (disabled) return null;

  return (
    <Link
      to={`/projects/${encodeURIComponent(projectId)}/locales`}
      data-testid="link-open-locale-derivation"
      className="studio-transition-fast inline-flex h-select-height shrink-0 items-center gap-xs rounded-sm border border-border-strong bg-surface px-sm text-label-sm font-medium text-primary no-underline hover:bg-surface-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
    >
      <Globe className="h-3.5 w-3.5" aria-hidden="true" />
      <span>{m.derivePageTitle}</span>
    </Link>
  );
}

export default LocaleDeriveLink;
