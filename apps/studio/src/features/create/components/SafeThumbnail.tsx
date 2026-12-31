import { Image as ImageIcon } from "lucide-react";
import { useState } from "react";

import { cn } from "../../../lib/utils";

export interface SafeThumbnailProps {
  src: string | null | undefined;
  alt: string;
  fallbackLabel: string;
  className?: string;
}

/**
 * Thumbnail component that gracefully degrades to a neutral porcelain placeholder
 * when src is absent or points to a synthetic non-image mock response.
 */
export function SafeThumbnail({ src, alt, fallbackLabel, className }: SafeThumbnailProps) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const showImage = Boolean(src) && failedSrc !== src;

  return (
    <div
      className={cn(
        "relative flex items-center justify-center overflow-hidden rounded-md bg-surface-soft text-on-surface-body",
        className,
      )}
    >
      {showImage ? (
        <img
          src={src ?? ""}
          alt={alt}
          loading="lazy"
          className="h-full w-full object-cover"
          onError={() => setFailedSrc(src ?? null)}
        />
      ) : (
        <div
          role="img"
          aria-label={fallbackLabel}
          className="flex flex-col items-center justify-center gap-xs p-sm text-center text-on-surface-body"
        >
          <ImageIcon className="h-5 w-5 shrink-0" aria-hidden="true" />
        </div>
      )}
    </div>
  );
}
