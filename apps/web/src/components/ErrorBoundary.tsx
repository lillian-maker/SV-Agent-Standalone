import { Component, type ErrorInfo, type ReactNode } from "react";

interface ErrorBoundaryProps {
  children: ReactNode;
}

interface ErrorBoundaryState {
  hasError: boolean;
}

export class ErrorBoundary extends Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  state: ErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(
      "Unhandled render error",
      error.name,
      info.componentStack ? info.componentStack.slice(0, 500) : "",
    );
  }

  handleReset = () => {
    this.setState({ hasError: false });
  };

  render() {
    if (!this.state.hasError) return this.props.children;
    return (
      <section className="page" role="alert" aria-live="assertive">
        <div className="state-card state-error">
          <h1>页面发生意外错误</h1>
          <p>界面渲染遇到问题，但服务器上的数据未被修改。请尝试重试当前视图或返回首页。</p>
          <div className="form-actions">
            <button
              type="button"
              className="button button-primary"
              onClick={this.handleReset}
            >
              重试当前视图
            </button>
            <a className="button button-secondary" href="/">
              返回首页
            </a>
          </div>
        </div>
      </section>
    );
  }
}
