import { Captions, Pause, Play, RefreshCw } from "lucide-react";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";

import { isAbortError } from "../../../../api/http";
import { SecondaryButton } from "../../../../components/ui/Button";
import { VideoPlayer, type VideoAspectRatio } from "../../../../components/ui/VideoPlayer";
import { workspaceApi } from "../../shared/api";
import { useWorkspaceMessages } from "../workspaceMessages";

export interface AuthorizedWorkspacePlayerProps {
  resourcePath: string;
  aspectRatio?: VideoAspectRatio;
  poster?: string;
  durationSeconds?: number;
  captionText?: string;
  captionsUrl?: string;
  downloadUrl?: string;
  ariaLabel?: string;
  /** When false (e.g. shot scrolled off-screen), releases media and skips ticket fetches. */
  active?: boolean;
  /** Max automatic ticket refreshes on <video> error events before surfacing error UI. */
  maxErrorRecoveries?: number;
  className?: string;
}

interface TicketSession {
  key: string;
  url: string;
  expiresInSeconds: number;
  generation: number;
}

/**
 * Ticket-authorized video player wrapper around F1's VideoPlayer (G-01).
 * Never builds a second player: internally renders F1's VideoPlayer and adds:
 * - proactive ticket renewal before expiry,
 * - reactive ticket renewal on <video> error while preserving playback position/state,
 * - viewport-aware teardown when `active` is false.
 */
export function AuthorizedWorkspacePlayer({
  resourcePath,
  aspectRatio = "9:16",
  poster,
  durationSeconds,
  captionText,
  captionsUrl,
  downloadUrl,
  ariaLabel,
  active = true,
  maxErrorRecoveries = 2,
  className,
}: AuthorizedWorkspacePlayerProps) {
  const m = useWorkspaceMessages();
  const containerRef = useRef<HTMLDivElement>(null);
  const renewTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const errorRecoverCountRef = useRef(0);
  const resumeStateRef = useRef<{ time: number; wasPlaying: boolean } | null>(null);

  const [session, setSession] = useState<TicketSession | null>(null);
  const [failedKey, setFailedKey] = useState<string | null>(null);
  const [manualAttempt, setManualAttempt] = useState(0);

  const requestKey = `${resourcePath}#${manualAttempt}`;

  const clearRenewTimer = useCallback(() => {
    if (renewTimerRef.current !== null) {
      clearTimeout(renewTimerRef.current);
      renewTimerRef.current = null;
    }
  }, []);

  const fetchTicketRef = useRef<
    ((key: string, signal: AbortSignal, isRenewal: boolean, generation: number) => Promise<void>) | null
  >(null);

  const fetchTicket = useCallback(
    async (
      key: string,
      signal: AbortSignal,
      isRenewal: boolean,
      generation: number,
    ) => {
      try {
        const result = await workspaceApi.authorizeResourcePath(resourcePath, { signal });
        if (signal.aborted) return;
        setFailedKey(null);
        setSession({
          key,
          url: result.url,
          expiresInSeconds: result.expiresInSeconds,
          generation,
        });

        clearRenewTimer();
        // Proactively renew before expiry; support short TTLs used in automated tests.
        const rawDelayMs =
          result.expiresInSeconds <= 5
            ? Math.max(50, Math.floor(result.expiresInSeconds * 700))
            : Math.max(500, Math.floor((result.expiresInSeconds - 5) * 1000));
        renewTimerRef.current = setTimeout(() => {
          if (!signal.aborted) {
            void fetchTicketRef.current?.(key, signal, true, generation);
          }
        }, rawDelayMs);
      } catch (error) {
        if (signal.aborted || isAbortError(error)) return;
        if (!isRenewal) {
          setFailedKey(key);
        }
      }
    },
    [resourcePath, clearRenewTimer],
  );

  useEffect(() => {
    fetchTicketRef.current = fetchTicket;
  }, [fetchTicket]);

  useEffect(() => {
    if (!active || !resourcePath) {
      clearRenewTimer();
      return;
    }
    errorRecoverCountRef.current = 0;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      if (!controller.signal.aborted) {
        void fetchTicket(requestKey, controller.signal, false, 1);
      }
    }, 0);
    return () => {
      clearTimeout(timer);
      controller.abort();
      clearRenewTimer();
    };
  }, [active, resourcePath, requestKey, fetchTicket, clearRenewTimer]);

  const current = session?.key === requestKey ? session : null;
  const isError = failedKey === requestKey;

  // Restore playback position & playing state after error-triggered ticket renewal.
  useEffect(() => {
    const resume = resumeStateRef.current;
    if (!resume || !current) return;
    resumeStateRef.current = null;
    const videoEl = containerRef.current?.querySelector("video");
    if (!videoEl) return;
    if (resume.time > 0) {
      videoEl.currentTime = resume.time;
    }
    if (resume.wasPlaying) {
      const maybePromise = videoEl.play();
      if (maybePromise && typeof maybePromise.catch === "function") {
        maybePromise.catch(() => {
          // Autoplay may be blocked in headless runtimes without user gesture.
        });
      }
    }
  }, [current]);

  const handleVideoErrorCapture = (event: React.SyntheticEvent<HTMLDivElement>) => {
    const target = event.target;
    if (!(target instanceof HTMLVideoElement) || !active) return;

    const mediaErr = target.error;
    if (mediaErr) {
      const msg = mediaErr.message ?? "";
      const isNonRetryableMediaFormat =
        mediaErr.code === 3 ||
        (mediaErr.code === 4 &&
          /DEMUXER_ERROR|PIPELINE_ERROR|Format error|Empty src|no supported source/i.test(msg));
      if (isNonRetryableMediaFormat) {
        // Keep the player controls mounted (captions, download) instead of cycling tickets.
        return;
      }
    }

    if (errorRecoverCountRef.current >= maxErrorRecoveries) {
      return;
    }
    errorRecoverCountRef.current += 1;
    resumeStateRef.current = {
      time: Number.isFinite(target.currentTime) ? target.currentTime : 0,
      wasPlaying: !target.paused,
    };
    const nextGen = (current?.generation ?? 1) + 1;
    const controller = new AbortController();
    void fetchTicket(requestKey, controller.signal, false, nextGen);
  };

  const handleContainerKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement | null;
    if (
      target &&
      (target.tagName === "BUTTON" ||
        target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.tagName === "A" ||
        target.getAttribute("role") === "slider" ||
        target.getAttribute("role") === "button")
    ) {
      return;
    }
    if (event.key === " ") {
      event.preventDefault();
      const videoEl = containerRef.current?.querySelector("video");
      if (!videoEl) return;
      if (videoEl.paused) {
        const playBtn = containerRef.current?.querySelector<HTMLButtonElement>(
          `button[aria-label="${m.finalPlayerAriaLabel}"]`,
        );
        if (playBtn) {
          playBtn.click();
        } else {
          const maybePromise = videoEl.play();
          if (maybePromise && typeof maybePromise.catch === "function") {
            maybePromise.catch(() => undefined);
          }
        }
      } else {
        videoEl.pause();
      }
    }
  };

  if (!active) {
    return null;
  }

  if (isError) {
    return (
      <div
        role="alert"
        className="flex flex-wrap items-center justify-between gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-well-py text-body-sm text-risk"
      >
        <span>{m.failAssetRightsHeadline}</span>
        <SecondaryButton
          size="sm"
          variant="destructive"
          onClick={() => setManualAttempt((n) => n + 1)}
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{m.retryLoadButton}</span>
        </SecondaryButton>
      </div>
    );
  }

  if (!current) {
    return (
      <div
        role="status"
        className="flex min-h-40 flex-col items-center justify-center gap-sm rounded-lg border border-border bg-surface-canvas px-md py-well-py text-body-sm text-on-surface-body"
      >
        <div className="flex items-center gap-sm">
          <Play className="h-4 w-4 text-primary" aria-hidden="true" />
          <Captions className="h-4 w-4 text-on-surface-muted" aria-hidden="true" />
          <Pause className="h-4 w-4 text-on-surface-muted" aria-hidden="true" />
        </div>
        <span>{m.loadingTitle}</span>
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      tabIndex={0}
      onErrorCapture={handleVideoErrorCapture}
      onKeyDown={handleContainerKeyDown}
      data-testid="authorized-workspace-player"
      data-ticket-generation={String(current.generation)}
      className={className}
    >
      <VideoPlayer
        key={current.generation}
        src={current.url}
        poster={poster}
        aspectRatio={aspectRatio}
        durationSeconds={durationSeconds}
        captionText={captionText}
        captionsUrl={captionsUrl}
        downloadUrl={downloadUrl}
        ariaLabel={ariaLabel ?? m.finalPlayerAriaLabel}
      />
    </div>
  );
}
