import { Suspense, type ReactNode } from "react";

import { ErrorBoundary } from "./ErrorBoundary";

export interface RouteChunkBoundaryProps {
  resetKey?: string;
  loadingLabel?: string;
  onReload?: () => void;
  children: ReactNode;
}

export function RouteChunkBoundary({
  resetKey,
  loadingLabel = "正在加载页面…",
  onReload,
  children,
}: RouteChunkBoundaryProps) {
  return (
    <ErrorBoundary key={resetKey} onReload={onReload}>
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
