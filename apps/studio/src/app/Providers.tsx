import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { I18nProvider } from "../i18n/I18nContext";
import { EmbedProvider } from "./EmbedContext";
import { ErrorBoundary } from "./ErrorBoundary";

export function Providers({
  queryClient: providedClient,
  children,
}: {
  queryClient?: QueryClient;
  children: ReactNode;
}) {
  const [defaultClient] = useState(
    () =>
      providedClient ??
      new QueryClient({
        defaultOptions: {
          queries: {
            retry: 1,
            refetchOnWindowFocus: false,
          },
        },
      }),
  );

  return (
    <I18nProvider>
      <ErrorBoundary>
        <EmbedProvider>
          <QueryClientProvider client={defaultClient}>{children}</QueryClientProvider>
        </EmbedProvider>
      </ErrorBoundary>
    </I18nProvider>
  );
}
