import { useEffect, useRef, useState } from "react";

import {
  buildMediaPath,
  getAuthorizedMediaUrl,
  isAbortError,
  type MediaResource,
} from "../api/client";
import { useI18n } from "../i18n/useI18n";
import { SecondaryButton } from "./ui/Button";
import { VideoPlayer, type VideoAspectRatio } from "./ui/VideoPlayer";

type TicketState =
  | { key: string; status: "ready"; url: string }
  | { key: string; status: "error" };

export function AuthorizedVideo({
  resource,
  aspectRatio = "16:9",
  poster,
  durationSeconds,
  captionText,
}: {
  resource: MediaResource;
  aspectRatio?: VideoAspectRatio;
  poster?: string;
  durationSeconds?: number;
  captionText?: string;
}) {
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
      <div
        role="alert"
        className="flex flex-wrap items-center justify-between gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-well-py text-body-sm text-risk"
      >
        <span>{t("common.videoTicketError")}</span>
        <SecondaryButton
          variant="destructive"
          size="sm"
          onClick={() => setAttempt((value) => value + 1)}
        >
          {t("common.videoRetry")}
        </SecondaryButton>
      </div>
    );
  }

  if (current?.status !== "ready") {
    return (
      <div
        role="status"
        className="rounded-lg bg-surface-canvas px-well-px py-well-py text-body-sm text-on-surface-muted"
      >
        {t("common.videoLoading")}
      </div>
    );
  }

  return (
    <VideoPlayer
      src={current.url}
      poster={poster}
      aspectRatio={aspectRatio}
      durationSeconds={durationSeconds}
      captionText={captionText}
    />
  );
}
