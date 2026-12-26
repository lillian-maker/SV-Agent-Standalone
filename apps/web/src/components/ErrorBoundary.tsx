import { Component, type ErrorInfo, type ReactNode } from "react";

interface ErrorBoundaryProps {
  children: ReactNode;
  onReload?: () => void;
}

interface ErrorBoundaryState {
  hasError: boolean;
  isChunkError: boolean;
}

const CHUNK_LOAD_ERROR_PATTERN =
  /chunkloaderror|failed to fetch dynamically imported module|importing a module script failed|error loading dynamically imported module/i;

function isChunkLoadError(error: unknown): boolean {
  if (!(error instanceof Error)) return false;
  return (
    error.name === "ChunkLoadError" ||
    CHUNK_LOAD_ERROR_PATTERN.test(error.message)
  );
}

export class ErrorBoundary extends Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  state: ErrorBoundaryState = { hasError: false, isChunkError: false };

  static getDerivedStateFromError(error: unknown): ErrorBoundaryState {
    return {
      hasError: true,
      isChunkError: isChunkLoadError(error),
    };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(
      "Unhandled render error",
      error.name,
      info.componentStack ? info.componentStack.slice(0, 500) : "",
    );
  }

  handleReset = () => {
    this.setState({ hasError: false, isChunkError: false });
  };

  handleReload = () => {
    if (this.props.onReload) {
      this.props.onReload();
      return;
    }
    window.location.reload();
  };

  render() {
    if (!this.state.hasError) return this.props.children;
    if (this.state.isChunkError) {
      return (
        <section className="page" role="alert" aria-live="assertive">
          <div className="state-card state-error">
            <h1>页面已更新，请刷新</h1>
            <p>检测到新版本已发布，当前页面引用的旧分包已失效。刷新即可加载最新版本，服务器数据未被修改。</p>
            <div className="form-actions">
              <button
                type="button"
                className="button button-primary"
                onClick={this.handleReload}
              >
                刷新页面
              </button>
              <a className="button button-secondary" href="/">
                返回首页
              </a>
            </div>
          </div>
        </section>
      );
    }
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
