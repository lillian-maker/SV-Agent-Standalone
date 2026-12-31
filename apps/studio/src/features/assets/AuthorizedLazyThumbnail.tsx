import { FileText, Film, Image as ImageIcon, Mic } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { NeutralBadge } from "../../components/ui/Badge";
import { cn } from "../../lib/utils";
import { normalizeAssetKind } from "./assetKind";
import { authorizeThumbnailUrl } from "./assetsApi";

interface AuthorizedLazyThumbnailProps {
  thumbnailUrl?: string | null;
  assetKind: string;
  aspectRatio?: string | null;
  tenantId: string;
  alt: string;
  unavailableLabel: string;
  eager?: boolean;
  showAspectBadge?: boolean;
  className?: string;
}

function AssetKindIcon({ kind }: { kind: string }) {
  const normalized = normalizeAssetKind(kind);
  if (normalized === "final_video" || normalized === "video_clip") {
    return <Film className="h-6 w-6 text-primary" aria-hidden="true" />;
  }
  if (normalized === "voiceover_audio") {
    return <Mic className="h-6 w-6 text-primary" aria-hidden="true" />;
  }
  if (normalized === "subtitle_track") {
    return <FileText className="h-6 w-6 text-primary" aria-hidden="true" />;
  }
  return <ImageIcon className="h-6 w-6 text-primary" aria-hidden="true" />;
}

export function AuthorizedLazyThumbnail({
  thumbnailUrl,
  assetKind,
  aspectRatio,
  tenantId,
  alt,
  unavailableLabel,
  eager = false,
  showAspectBadge = true,
  className,
}: AuthorizedLazyThumbnailProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [inView, setInView] = useState(eager);
  const [resolved, setResolved] = useState<{ key: string; url: string | null; failed: boolean } | null>(null);

  const requestKey = thumbnailUrl ? `${tenantId}:${thumbnailUrl}` : "";

  useEffect(() => {
    if (eager || !thumbnailUrl) return;
    const node = containerRef.current;
    if (!node) return;
    if (typeof IntersectionObserver === "undefined") {
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setInView(true);
          observer.disconnect();
        }
      },
      { rootMargin: "100px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [eager, thumbnailUrl]);

  useEffect(() => {
    if (!inView || !thumbnailUrl || !requestKey) return;
    const controller = new AbortController();
    authorizeThumbnailUrl(thumbnailUrl, tenantId, { signal: controller.signal })
      .then((url) => {
        if (!controller.signal.aborted) {
          setResolved({ key: requestKey, url, failed: false });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setResolved({ key: requestKey, url: null, failed: true });
        }
      });
    return () => controller.abort();
  }, [inView, thumbnailUrl, tenantId, requestKey]);

  const current = resolved?.key === requestKey ? resolved : null;
  const innerFrameClass =
    aspectRatio === "9:16"
      ? "studio-video-stage-vertical h-full rounded-sm border border-border bg-surface-canvas"
      : aspectRatio === "1:1"
        ? "studio-video-stage-square h-full rounded-sm border border-border bg-surface-canvas"
        : "h-full w-full";

  return (
    <div
      ref={containerRef}
      className={cn(
        "relative flex h-48 w-full items-center justify-center overflow-hidden rounded-lg bg-surface-soft",
        className,
      )}
    >
      <div
        className={cn(
          "relative flex items-center justify-center overflow-hidden",
          innerFrameClass,
        )}
      >
        {current?.url && !current.failed ? (
          <img
            src={current.url}
            alt={alt}
            loading="lazy"
            decoding="async"
            onError={() => setResolved({ key: requestKey, url: null, failed: true })}
            className="h-full w-full object-cover"
          />
        ) : (
          <div
            className="flex flex-col items-center justify-center gap-xs p-md text-center"
            aria-label={unavailableLabel}
          >
            <span className="inline-flex h-10 w-10 items-center justify-center rounded-full bg-surface text-primary">
              <AssetKindIcon kind={assetKind} />
            </span>
          </div>
        )}
      </div>

      {showAspectBadge && aspectRatio ? (
        <span className="pointer-events-none absolute right-sm bottom-sm">
          <NeutralBadge className="bg-surface text-on-surface">{aspectRatio}</NeutralBadge>
        </span>
      ) : null}
    </div>
  );
}
