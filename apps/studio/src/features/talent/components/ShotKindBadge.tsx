import { StatusBadge } from "../../../components/ui/StatusBadge";
import { useI18n } from "../../../i18n/useI18n";
import { getTalentMessages } from "../messages";
import type { ShotKind } from "../w4Fix2Compat";

export interface ShotKindBadgeProps {
  shotKind: ShotKind | string | null | undefined;
}

export function ShotKindBadge({ shotKind }: ShotKindBadgeProps) {
  const { locale } = useI18n();
  const m = getTalentMessages(locale);

  if (!shotKind || shotKind === "standard_gen") {
    return (
      <StatusBadge variant="neutral" showIcon={false} data-testid="shot-kind-badge">
        {m.shotKindStandard}
      </StatusBadge>
    );
  }
  if (shotKind === "avatar_talking_head") {
    return (
      <StatusBadge variant="provisional" showIcon={false} data-testid="shot-kind-badge">
        {m.shotKindAvatar}
      </StatusBadge>
    );
  }
  if (shotKind === "product_holding_live") {
    return (
      <StatusBadge variant="provisional" showIcon={false} data-testid="shot-kind-badge">
        {m.shotKindHolding}
      </StatusBadge>
    );
  }
  console.warn(`Unknown shot_kind: ${shotKind}`);
  return (
    <StatusBadge variant="neutral" showIcon={false} data-testid="shot-kind-badge">
      {m.shotKindUnknown}
    </StatusBadge>
  );
}

export default ShotKindBadge;
