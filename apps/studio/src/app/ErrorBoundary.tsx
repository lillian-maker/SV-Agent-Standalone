import { Component, type ReactNode } from "react";

import { useI18n } from "../i18n/I18nContext";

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
        <main role="alert">
          <h1>{this.props.title}</h1>
          <p>{this.props.description}</p>
          <button type="button" onClick={this.handleReset}>
            {this.props.retryLabel}
          </button>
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
