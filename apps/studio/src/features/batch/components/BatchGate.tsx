import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { studioApi } from "../../../api/studio";
import { NotFoundPage } from "../../../app/StatusPages";
import { SkeletonCard } from "../../../components/ui/SkeletonCard";
import { useI18n } from "../../../i18n/useI18n";

/**
 * Fail-closed gate for batch routes (Q7).
 */
export function BatchGate({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  const metaQuery = useQuery({
    queryKey: ["studio", "system", "metadata"],
    queryFn: ({ signal }) => studioApi.getMetadata({ signal }),
    staleTime: 60_000,
    retry: false,
  });

  if (metaQuery.isLoading) {
    return (
      <div
        role="status"
        aria-busy="true"
        aria-label={t("common.loading")}
        className="flex flex-col gap-md"
      >
        <SkeletonCard variant="list" />
      </div>
    );
  }

  if (metaQuery.isError || !metaQuery.data?.feature_flags?.batch_variants) {
    return <NotFoundPage />;
  }

  return <>{children}</>;
}
