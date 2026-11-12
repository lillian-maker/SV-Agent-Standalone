"""Run one controlled TokenHub video smoke.

This tool spends money. It refuses to run without --confirm-paid.
It never prints the provider output URL or the API key.
"""

import argparse
import asyncio
import base64
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

import httpx
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.adapters.media.http_intake import HttpMediaIntake
from app.adapters.providers.tokenhub_video import TokenHubVideoProvider
from app.application.video_generation import (
    VideoGenerationFailed,
    VideoGenerationService,
    VideoGenerationTimeout,
)
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoOutputInvalid,
    VideoProviderError,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="pixverse-video-c1")
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--duration", type=int, default=1)
    parser.add_argument("--resolution", default="360p")
    parser.add_argument("--aspect-ratio", default="9:16")
    parser.add_argument(
        "--first-frame",
        type=Path,
        help="Local image encoded as a base64 data URI.",
    )
    parser.add_argument(
        "--last-frame",
        type=Path,
        help="Local image encoded as a base64 data URI.",
    )
    parser.add_argument(
        "--reference-image",
        type=Path,
        action="append",
        default=[],
        help="Repeatable local reference image encoded as a base64 data URI.",
    )
    parser.add_argument("--reference-video", help="Public HTTPS reference video URL.")
    parser.add_argument("--base-video", help="Public HTTPS base video URL.")
    parser.add_argument(
        "--motion-video", help="Public HTTPS motion reference video URL."
    )
    parser.add_argument(
        "--character-orientation",
        choices=("image", "video"),
        default="video",
    )
    parser.add_argument("--output-dir", default="outputs/video-smoke")
    parser.add_argument("--poll-interval", type=float, default=5.0)
    parser.add_argument("--max-polls", type=int, default=60)
    parser.add_argument(
        "--api-key-env",
        default="REM_TOKENHUB_API_KEY",
        help="Environment variable that holds the TokenHub API key.",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get(
            "REM_TOKENHUB_BASE_URL", "https://tokenhub.tencentmaas.com/v1"
        ),
    )
    parser.add_argument(
        "--confirm-paid",
        action="store_true",
        help="Required acknowledgement that this call creates a paid provider task.",
    )
    return parser.parse_args()


_IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def _data_uri(path: Path | None) -> str | None:
    if path is None:
        return None
    mime = _IMAGE_MIME.get(path.suffix.lower())
    if mime is None:
        raise SystemExit(f"Unsupported image type: {path.suffix}")
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


async def run(args: argparse.Namespace) -> int:
    if not args.confirm_paid:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "PAID_SMOKE_NOT_CONFIRMED",
                    "detail": "Pass --confirm-paid to acknowledge the provider charge.",
                }
            )
        )
        return 2
    api_key = os.environ.get(args.api_key_env, "").strip()
    if not api_key:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "TOKENHUB_API_KEY_MISSING",
                    "detail": f"Set {args.api_key_env} before running.",
                }
            )
        )
        return 2
    reference_images: list[str] = []
    for path in args.reference_image:
        uri = _data_uri(path)
        if uri is not None:
            reference_images.append(uri)
    request = VideoGenerationRequest(
        model=args.model,
        prompt=args.prompt,
        duration_seconds=args.duration,
        resolution=args.resolution,
        aspect_ratio=args.aspect_ratio,
        first_frame_url=_data_uri(args.first_frame),
        last_frame_url=_data_uri(args.last_frame),
        reference_image_urls=reference_images,
        reference_video_url=args.reference_video,
        base_video_url=args.base_video,
        motion_video_url=args.motion_video,
        character_orientation=args.character_orientation,
        idempotency_key=f"video-smoke-{uuid4()}",
    )
    async with httpx.AsyncClient(trust_env=False) as client:
        service = VideoGenerationService(
            TokenHubVideoProvider(
                client=client,
                base_url=args.base_url,
                api_key=api_key,
            ),
            HttpMediaIntake(client),
            FfprobeMediaProbe(),
            poll_interval_seconds=args.poll_interval,
            max_polls=args.max_polls,
        )
        try:
            result = await service.generate(request, REPO_ROOT / args.output_dir)
        except VideoGenerationFailed as exc:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": exc.code,
                        "provider_code": exc.status.error_code,
                        "detail": str(exc),
                    },
                    ensure_ascii=False,
                )
            )
            return 1
        except VideoGenerationTimeout as exc:
            print(
                json.dumps(
                    {"ok": False, "error": exc.code, "detail": str(exc)},
                    ensure_ascii=False,
                )
            )
            return 1
        except VideoOutputInvalid as exc:
            print(
                json.dumps(
                    {"ok": False, "error": "VIDEO_OUTPUT_INVALID", "detail": str(exc)},
                    ensure_ascii=False,
                )
            )
            return 1
        except VideoProviderError as exc:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": exc.code,
                        "detail": str(exc),
                        "attempt_count": exc.attempt_count,
                    },
                    ensure_ascii=False,
                )
            )
            return 1
    artifact = result.artifact
    print(
        json.dumps(
            {
                "ok": True,
                "provider": result.submission.provider,
                "model": result.submission.model,
                "task_id": result.submission.task_id,
                "state": result.status.state.value,
                "artifact": {
                    "path": str(artifact.path.relative_to(REPO_ROOT)),
                    "sha256": artifact.sha256,
                    "size_bytes": artifact.size_bytes,
                    "mime_type": artifact.mime_type,
                    "duration_seconds": artifact.duration_seconds,
                    "width": artifact.width,
                    "height": artifact.height,
                    "video_codec": artifact.video_codec,
                    "has_audio": artifact.has_audio,
                },
                "credits": result.status.credits,
                "usage": result.status.usage,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def main() -> int:
    return asyncio.run(run(parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
