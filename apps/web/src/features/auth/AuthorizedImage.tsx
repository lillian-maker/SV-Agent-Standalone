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

export function AuthorizedImage({
  resource,
  alt,
  className,
}: {
  resource: MediaResource;
  alt: string;
  className?: string;
}) {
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
        <span>图片访问票据获取失败，请重试。</span>{" "}
        <button
          className="button button-secondary"
          type="button"
          onClick={() => setAttempt((value) => value + 1)}
        >
          重试加载图片
        </button>
      </div>
    );
  }

  if (current?.status !== "ready") {
    return <span className="muted">正在加载图片…</span>;
  }

  return <img className={className} src={current.url} alt={alt} />;
}
