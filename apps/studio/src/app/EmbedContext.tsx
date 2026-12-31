import { useMemo, type ReactNode } from "react";

import { EmbedContext } from "./useEmbed";

export function EmbedProvider({
  isEmbedded = false,
  children,
}: {
  isEmbedded?: boolean;
  children: ReactNode;
}) {
  const value = useMemo(() => ({ isEmbedded }), [isEmbedded]);
  return <EmbedContext.Provider value={value}>{children}</EmbedContext.Provider>;
}
