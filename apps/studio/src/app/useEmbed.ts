import { createContext, useContext } from "react";

/**
 * Controlled embed mode hook point reserved for F5.
 * Standalone web studio always operates with isEmbedded: false.
 */
export interface EmbedContextValue {
  isEmbedded: boolean;
}

export const EmbedContext = createContext<EmbedContextValue>({ isEmbedded: false });

export function useEmbed(): EmbedContextValue {
  return useContext(EmbedContext);
}
