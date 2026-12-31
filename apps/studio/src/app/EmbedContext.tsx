import { useMemo, type ReactNode } from "react";

import { EmbedContext, type EmbedContextPointers } from "./useEmbed";

export function EmbedProvider({
  isEmbedded = false,
  hostOrigin = null,
  contextPointers = null,
  children,
}: {
  isEmbedded?: boolean;
  hostOrigin?: string | null;
  contextPointers?: EmbedContextPointers | null;
  children: ReactNode;
}) {
  const value = useMemo(
    () => ({ isEmbedded, hostOrigin, contextPointers }),
    [isEmbedded, hostOrigin, contextPointers],
  );
  return <EmbedContext.Provider value={value}>{children}</EmbedContext.Provider>;
}
