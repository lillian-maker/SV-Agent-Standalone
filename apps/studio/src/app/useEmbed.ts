import { createContext, useContext } from "react";

export interface EmbedContextPointers {
  tenant_id: string | null;
  scope_id: string | null;
  matter_id: string | null;
  case_id: string | null;
  metric_version: string | null;
}

export interface EmbedContextValue {
  isEmbedded: boolean;
  hostOrigin: string | null;
  contextPointers: EmbedContextPointers | null;
}

export const EmbedContext = createContext<EmbedContextValue>({
  isEmbedded: false,
  hostOrigin: null,
  contextPointers: null,
});

export function useEmbed(): EmbedContextValue {
  return useContext(EmbedContext);
}
