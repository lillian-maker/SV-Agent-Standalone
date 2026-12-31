import { Component, type ReactNode } from "react";

import { useI18n } from "../i18n/useI18n";

interface ErrorBoundaryState {
  hasError: boolean;
  isChunkError: boolean;
  prevResetKey?: string;
}

interface InnerProps {
  children: ReactNode;
  title: string;
  description: string;
  retryLabel: string;
  resetKey?: string;
  contained?: boolean;
  onReset?: () => void;
  onChunkRetry?: () => void;
}

function isChunkLoadError(error: unknown): boolean {
  const message =
    error instanceof Error
      ? `${error.name}: ${error.message}`
      : typeof error === "string"
        ? error
        : "";
  return /Failed to fetch dynamically imported module|Importing a module script failed|ChunkLoadError|Loading chunk|Unable to preload CSS/i.test(
    message,
  );
}

class ErrorBoundaryInner extends Component<InnerProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = {
    hasError: false,
    isChunkError: false,
    prevResetKey: this.props.resetKey,
  };

  static getDerivedStateFromError(error: unknown): Partial<ErrorBoundaryState> {
    return { hasError: true, isChunkError: isChunkLoadError(error) };
  }

  static getDerivedStateFromProps(
    props: InnerProps,
    state: ErrorBoundaryState,
  ): Partial<ErrorBoundaryState> | null {
    if (props.resetKey !== state.prevResetKey) {
      return {
        hasError: false,
        isChunkError: false,
        prevResetKey: props.resetKey,
      };
    }
    return null;
  }

  componentDidCatch() {
    // Error details intentionally suppressed from UI; telemetry hooks attach here later.
  }

  private handleReset = () => {
    const { isChunkError } = this.state;
    this.setState({ hasError: false, isChunkError: false });
    if (isChunkError) {
      if (this.props.onChunkRetry) {
        this.props.onChunkRetry();
      } else {
        globalThis.location?.reload();
      }
      return;
    }
    this.props.onReset?.();
  };

  render() {
    if (this.state.hasError) {
      const alertSection = (
        <section
          role="alert"
          className="flex w-full max-w-md flex-col items-center gap-md rounded-xl border border-border bg-surface p-card-padding text-center shadow-card"
        >
          <span
            aria-hidden="true"
            className="inline-flex h-10 w-10 items-center justify-center rounded-full border border-risk-line bg-risk-soft text-card-title text-risk"
          >
            !
          </span>
          <h1 className="m-0 text-page-title text-on-surface">{this.props.title}</h1>
          <p className="m-0 text-body-sm text-on-surface-body">{this.props.description}</p>
          <button
            type="button"
            onClick={this.handleReset}
            className="studio-transition-fast inline-flex h-btn-height items-center justify-center rounded-sm border border-transparent bg-primary px-md text-label text-on-primary cursor-pointer hover:bg-primary-hover active:bg-primary-active focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            {this.props.retryLabel}
          </button>
        </section>
      );

      if (this.props.contained) {
        return (
          <div className="flex flex-1 items-center justify-center p-xl">
            {alertSection}
          </div>
        );
      }

      return (
        <main className="flex min-h-screen items-center justify-center bg-surface-canvas p-xl">
          {alertSection}
        </main>
      );
    }
    return this.props.children;
  }
}

export function ErrorBoundary({
  children,
  resetKey,
  contained,
  onReset,
  onChunkRetry,
}: {
  children: ReactNode;
  resetKey?: string;
  contained?: boolean;
  onReset?: () => void;
  onChunkRetry?: () => void;
}) {
  const { t } = useI18n();
  return (
    <ErrorBoundaryInner
      title={t("errors.errorBoundaryTitle")}
      description={t("errors.errorBoundaryDescription")}
      retryLabel={t("common.retry")}
      resetKey={resetKey}
      contained={contained}
      onReset={onReset}
      onChunkRetry={onChunkRetry}
    >
      {children}
    </ErrorBoundaryInner>
  );
}
