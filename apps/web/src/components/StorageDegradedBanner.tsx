import { useState, useSyncExternalStore } from "react";

import {
  isStorageDegraded,
  subscribeStorageDegraded,
} from "../features/operationRecovery";

export function StorageDegradedBanner() {
  const degraded = useSyncExternalStore(
    subscribeStorageDegraded,
    isStorageDegraded,
    () => false,
  );
  const [dismissed, setDismissed] = useState(false);

  if (!degraded || dismissed) return null;

  return (
    <div className="state-card" role="status" aria-live="polite">
      <span>
        当前环境无法访问浏览器本地存储，草稿与会话状态仅在当前页面内存中保留，刷新后可能丢失。
      </span>{" "}
      <button
        type="button"
        className="button button-secondary"
        onClick={() => setDismissed(true)}
      >
        知道了
      </button>
    </div>
  );
}
