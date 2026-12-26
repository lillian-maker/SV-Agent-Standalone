import type { ReactNode } from "react";

export interface ErrorStateCardProps {
  title: string;
  message: string;
  code?: string;
  lastUpdatedAt?: string | null;
  onRetry?: () => void;
  retryLabel?: string;
  actions?: ReactNode;
  className?: string;
}

export function ErrorStateCard({
  title,
  message,
  code,
  lastUpdatedAt,
  onRetry,
  retryLabel = "重试读取",
  actions,
  className,
}: ErrorStateCardProps) {
  const classes = ["state-card", "state-error", "error-state-card", className]
    .filter(Boolean)
    .join(" ");
  return (
    <div className={classes} role="alert">
      <h2>{title}</h2>
      <p>{message}</p>
      {code && (
        <p className="error-state-meta">
          错误码：<code>{code}</code>
        </p>
      )}
      {lastUpdatedAt && (
        <p className="error-state-meta">上次成功读取：{lastUpdatedAt}</p>
      )}
      {(onRetry || actions) && (
        <div className="error-state-actions">
          {onRetry && (
            <button
              type="button"
              className="button button-secondary"
              onClick={onRetry}
            >
              {retryLabel}
            </button>
          )}
          {actions}
        </div>
      )}
    </div>
  );
}
