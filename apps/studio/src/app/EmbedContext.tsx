import { createContext, useContext, useMemo, type ReactNode } from "react";

/**
 * Controlled embed mode hook point reserved for F5.
 * Skeleton mode always operates as standalone web studio (isEmbedded: false).
 */
export interface EmbedContextValue {
  isEmbedded: boolean;
}

const EmbedContext = createContext<EmbedContextValue>({ isEmbedded: false });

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

export function useEmbed(): EmbedContextValue {
  return useContext(EmbedContext);
}
