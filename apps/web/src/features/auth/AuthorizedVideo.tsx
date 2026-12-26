import { useEffect, useRef, useState } from "react";

import {
  buildMediaPath,
  getAuthorizedMediaUrl,
  isAbortError,
  type MediaResource,
} from "../../api/client";

type TicketState =
  | { key: string; status: "ready"; url: string }
  | { key: string; status: "error" };

export function AuthorizedVideo({ resource }: { resource: MediaResource }) {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<TicketState | null>(null);
  const resourceRef = useRef(resource);
  const resourceKey = buildMediaPath(resource);
  const requestKey = `${resourceKey}#${attempt}`;

  useEffect(() => {
    resourceRef.current = resource;
  });

  useEffect(() => {
    const controller = new AbortController();
    getAuthorizedMediaUrl(resourceRef.current, { signal: controller.signal })
      .then((url) => {
        if (!controller.signal.aborted) {
          setState({ key: requestKey, status: "ready", url });
        }
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || isAbortError(error)) {
          return;
        }
        setState({ key: requestKey, status: "error" });
      });
    return () => {
      controller.abort();
    };
  }, [resourceKey, requestKey]);

  const current = state?.key === requestKey ? state : null;

  if (current?.status === "error") {
    return (
      <div className="inline-error" role="alert">
        <span>媒体访问票据获取失败，请确认访问凭据有效后重试。</span>{" "}
        <button
          className="button button-secondary"
          type="button"
          onClick={() => setAttempt((value) => value + 1)}
        >
          重试加载视频
        </button>
      </div>
    );
  }

  if (current?.status !== "ready") {
    return <p className="muted">正在准备成片预览…</p>;
  }

  return <video controls src={current.url} />;
}
