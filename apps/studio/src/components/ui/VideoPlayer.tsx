import { Captions, Download, Pause, Play, Volume2, VolumeX } from "lucide-react";
import { useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";

import { useI18n } from "../../i18n/useI18n";
import { cn } from "../../lib/utils";

export type VideoAspectRatio = "9:16" | "16:9" | "1:1";

export interface VideoPlayerProps {
  src?: string;
  poster?: string;
  aspectRatio?: VideoAspectRatio;
  durationSeconds?: number;
  captionText?: string;
  captionsUrl?: string;
  downloadUrl?: string;
  className?: string;
  ariaLabel?: string;
}

function formatClock(seconds: number): string {
  const safe = Number.isFinite(seconds) && seconds > 0 ? Math.floor(seconds) : 0;
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

/**
 * Custom porcelain video player (F0 G-01).
 * Uses internal native <video> element with controls={false} and fully custom porcelain controls.
 * Strictly zero third-party player libraries.
 */
export function VideoPlayer({
  src,
  poster,
  aspectRatio = "16:9",
  durationSeconds = 0,
  captionText,
  captionsUrl,
  downloadUrl,
  className,
  ariaLabel,
}: VideoPlayerProps) {
  const { t } = useI18n();
  const videoRef = useRef<HTMLVideoElement>(null);
  const fillRef = useRef<HTMLDivElement>(null);

  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(false);
  const [captionsOn, setCaptionsOn] = useState(true);
  const [currentTime, setCurrentTime] = useState(0);
  const [metaDuration, setMetaDuration] = useState(0);
  const duration = metaDuration > 0 ? metaDuration : durationSeconds;

  const safeDuration = duration > 0 ? duration : durationSeconds > 0 ? durationSeconds : 1;
  const progressPercent = Math.max(0, Math.min(100, (currentTime / safeDuration) * 100));

  useLayoutEffect(() => {
    fillRef.current?.style.setProperty("--studio-progress", `${progressPercent}%`);
  }, [progressPercent]);

  const togglePlay = () => {
    const el = videoRef.current;
    if (!el || !src) {
      setPlaying((prev) => !prev);
      return;
    }
    if (el.paused) {
      const maybePromise = el.play();
      if (maybePromise && typeof maybePromise.catch === "function") {
        maybePromise.catch(() => {
          setPlaying(false);
        });
      }
      setPlaying(true);
    } else {
      el.pause();
      setPlaying(false);
    }
  };

  const toggleMute = () => {
    const next = !muted;
    setMuted(next);
    if (videoRef.current) {
      videoRef.current.muted = next;
    }
  };

  const seekTo = (nextSeconds: number) => {
    const clamped = Math.max(0, Math.min(safeDuration, nextSeconds));
    setCurrentTime(clamped);
    if (videoRef.current && src) {
      videoRef.current.currentTime = clamped;
    }
  };

  const handleSliderKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = Math.max(1, Math.round(safeDuration * 0.1));
    if (event.key === "ArrowRight") {
      event.preventDefault();
      seekTo(currentTime + step);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      seekTo(currentTime - step);
    } else if (event.key === "Home") {
      event.preventDefault();
      seekTo(0);
    } else if (event.key === "End") {
      event.preventDefault();
      seekTo(safeDuration);
    }
  };

  const handleStageKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === " " || event.key === "Enter") {
      event.preventDefault();
      togglePlay();
    }
  };

  const stageRatioClass =
    aspectRatio === "9:16"
      ? "studio-video-stage-vertical"
      : aspectRatio === "1:1"
        ? "studio-video-stage-square"
        : "studio-video-stage-landscape";

  return (
    <div className={cn("flex flex-col gap-sm", className)}>
      <div
        className={cn(
          "relative mx-auto flex w-full items-center justify-center overflow-hidden rounded-lg bg-on-surface",
          stageRatioClass,
        )}
      >
        <video
          ref={videoRef}
          src={src}
          poster={poster}
          muted={muted}
          playsInline
          preload="metadata"
          aria-label={ariaLabel ?? t("common.videoSeekLabel")}
          onTimeUpdate={() => {
            if (videoRef.current) setCurrentTime(videoRef.current.currentTime);
          }}
          onLoadedMetadata={() => {
            if (videoRef.current && Number.isFinite(videoRef.current.duration)) {
              setMetaDuration(videoRef.current.duration);
            }
          }}
          onEnded={() => setPlaying(false)}
          className="h-full w-full object-contain"
        >
          {captionsUrl && captionsOn ? (
            <track kind="captions" src={captionsUrl} default />
          ) : null}
        </video>

        {!playing ? (
          <div
            role="button"
            tabIndex={0}
            aria-label={t("common.videoPlay")}
            onClick={togglePlay}
            onKeyDown={handleStageKeyDown}
            className="absolute inset-0 flex items-center justify-center bg-transparent cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            <span className="inline-flex h-12 w-12 items-center justify-center rounded-full bg-surface text-primary shadow-card">
              <Play className="h-5 w-5" aria-hidden="true" />
            </span>
          </div>
        ) : null}

        {captionsOn && captionText ? (
          <div className="pointer-events-none absolute right-md bottom-md left-md flex justify-center">
            <span className="rounded-sm border border-on-surface-body bg-on-surface px-tooltip-px py-xs text-center text-label-sm text-on-primary">
              {captionText}
            </span>
          </div>
        ) : null}

        {duration > 0 ? (
          <span className="pointer-events-none absolute top-sm right-sm rounded-xs border border-border bg-surface px-1.5 py-0.5 text-micro text-on-surface tabular-nums">
            {formatClock(duration)}
          </span>
        ) : null}
      </div>

      {/* Custom porcelain control bar */}
      <div className="flex flex-wrap items-center gap-sm rounded-lg border border-border bg-surface px-well-px py-sm">
        <button
          type="button"
          onClick={togglePlay}
          aria-label={playing ? t("common.videoPause") : t("common.videoPlay")}
          className="studio-transition-fast inline-flex h-select-height w-select-height shrink-0 items-center justify-center rounded-sm border border-border-strong bg-surface text-on-surface cursor-pointer hover:bg-surface-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        >
          {playing ? (
            <Pause className="h-4 w-4" aria-hidden="true" />
          ) : (
            <Play className="h-4 w-4" aria-hidden="true" />
          )}
        </button>

        <span className="min-w-10 text-caption text-on-surface-body tabular-nums">
          {formatClock(currentTime)}
        </span>

        <div
          role="slider"
          tabIndex={0}
          aria-label={t("common.videoSeekLabel")}
          aria-valuemin={0}
          aria-valuemax={Math.round(safeDuration)}
          aria-valuenow={Math.round(currentTime)}
          onKeyDown={handleSliderKeyDown}
          onClick={(event) => {
            const rect = event.currentTarget.getBoundingClientRect();
            const ratio = rect.width > 0 ? (event.clientX - rect.left) / rect.width : 0;
            seekTo(ratio * safeDuration);
          }}
          className="relative flex h-6 min-w-20 flex-1 cursor-pointer items-center focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        >
          <div className="h-bar-height w-full overflow-hidden rounded-full bg-comp-neutral-soft">
            <div ref={fillRef} className="studio-progress-fill h-full rounded-full bg-chart-steel-primary" />
          </div>
        </div>

        <span className="min-w-10 text-right text-caption text-on-surface-muted tabular-nums">
          {formatClock(safeDuration)}
        </span>

        <button
          type="button"
          onClick={toggleMute}
          aria-pressed={muted}
          aria-label={muted ? t("common.videoUnmute") : t("common.videoMute")}
          className="studio-transition-fast inline-flex h-select-height w-select-height shrink-0 items-center justify-center rounded-sm border border-border-strong bg-surface text-on-surface-body cursor-pointer hover:bg-surface-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        >
          {muted ? (
            <VolumeX className="h-4 w-4" aria-hidden="true" />
          ) : (
            <Volume2 className="h-4 w-4" aria-hidden="true" />
          )}
        </button>

        <button
          type="button"
          onClick={() => setCaptionsOn((prev) => !prev)}
          aria-pressed={captionsOn}
          aria-label={captionsOn ? t("common.videoCaptionsHide") : t("common.videoCaptionsShow")}
          className={cn(
            "studio-transition-fast inline-flex h-select-height shrink-0 items-center gap-xs rounded-sm border px-sm text-label-sm whitespace-nowrap cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
            captionsOn
              ? "border-chart-steel-tertiary bg-primary-soft text-primary"
              : "border-border-strong bg-surface text-on-surface-body hover:bg-surface-soft",
          )}
        >
          <Captions className="h-4 w-4" aria-hidden="true" />
          <span>{t("common.videoCaptionsShort")}</span>
        </button>

        {downloadUrl ? (
          <a
            href={downloadUrl}
            download
            className="studio-transition-fast inline-flex h-select-height shrink-0 items-center gap-xs rounded-sm border border-border-strong bg-surface px-sm text-label-sm whitespace-nowrap text-on-surface no-underline hover:bg-surface-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            <Download className="h-4 w-4" aria-hidden="true" />
            <span>{t("common.videoDownload")}</span>
          </a>
        ) : null}
      </div>
    </div>
  );
}
