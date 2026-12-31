import { Component, type ReactNode } from "react";

import { useI18n } from "../i18n/useI18n";

interface ErrorBoundaryState {
  hasError: boolean;
}

interface InnerProps {
  children: ReactNode;
  title: string;
  description: string;
  retryLabel: string;
  onReset?: () => void;
}

class ErrorBoundaryInner extends Component<InnerProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch() {
    // Error details intentionally suppressed from UI; telemetry hooks attach here later.
  }

  private handleReset = () => {
    this.setState({ hasError: false });
    this.props.onReset?.();
  };

  render() {
    if (this.state.hasError) {
      return (
        <main className="flex min-h-screen items-center justify-center bg-surface-canvas p-xl">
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
        </main>
      );
    }
    return this.props.children;
  }
}

export function ErrorBoundary({
  children,
  onReset,
}: {
  children: ReactNode;
  onReset?: () => void;
}) {
  const { t } = useI18n();
  return (
    <ErrorBoundaryInner
      title={t("errors.errorBoundaryTitle")}
      description={t("errors.errorBoundaryDescription")}
      retryLabel={t("common.retry")}
      onReset={onReset}
    >
      {children}
    </ErrorBoundaryInner>
  );
}
