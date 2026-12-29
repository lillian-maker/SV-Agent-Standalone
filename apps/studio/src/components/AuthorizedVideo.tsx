import { useEffect, useRef, useState } from "react";

import {
  buildMediaPath,
  getAuthorizedMediaUrl,
  isAbortError,
  type MediaResource,
} from "../api/client";
import { useI18n } from "../i18n/I18nContext";

type TicketState =
  | { key: string; status: "ready"; url: string }
  | { key: string; status: "error" };

export function AuthorizedVideo({ resource }: { resource: MediaResource }) {
  const { t } = useI18n();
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
      <div role="alert">
        <span>{t("common.videoTicketError")}</span>{" "}
        <button type="button" onClick={() => setAttempt((value) => value + 1)}>
          {t("common.videoRetry")}
        </button>
      </div>
    );
  }

  if (current?.status !== "ready") {
    return <p>{t("common.videoLoading")}</p>;
  }

  return <video controls src={current.url} />;
}
