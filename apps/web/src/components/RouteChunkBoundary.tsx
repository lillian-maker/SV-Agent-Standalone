import { Suspense, type ReactNode } from "react";

import { ErrorBoundary } from "./ErrorBoundary";

export interface RouteChunkBoundaryProps {
  resetKey?: string;
  loadingLabel?: string;
  children: ReactNode;
}

export function RouteChunkBoundary({
  resetKey,
  loadingLabel = "正在加载页面…",
  children,
}: RouteChunkBoundaryProps) {
  return (
    <ErrorBoundary key={resetKey}>
      <Suspense
        fallback={
          <section className="page" role="status" aria-live="polite">
            <div className="state-card">{loadingLabel}</div>
          </section>
        }
      >
        {children}
      </Suspense>
    </ErrorBoundary>
  );
}
