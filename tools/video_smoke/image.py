"""Run a controlled Tencent Cloud VOD AIGC image smoke.

This tool spends money. It refuses to run without --confirm-paid.
It never prints the SecretId, SecretKey, or provider output URL.
"""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

import httpx
from app.adapters.media.http_intake import HttpMediaIntake
from app.adapters.providers.tencent_vod_aigc_image import (
    TencentVodAigcImageProvider,
)
from app.ports.image_provider import ImageGenerationRequest, ImageProviderError
from app.ports.media_intake import MediaIntakeError


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--model", default="OG:image2_high")
    parser.add_argument("--size", default="1024x1024")
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--output-dir", default="outputs/image-smoke")
    parser.add_argument(
        "--secret-env",
        default="REM_TENCENT_VOD_AIGC_SECRET",
        help="Environment variable holding SubAppId:SecretId:SecretKey.",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get(
            "REM_TENCENT_VOD_AIGC_BASE_URL",
            "https://vod.tencentcloudapi.com",
        ),
    )
    parser.add_argument("--poll-interval", type=float, default=5.0)
    parser.add_argument("--max-polls", type=int, default=120)
    parser.add_argument(
        "--confirm-paid",
        action="store_true",
        help="Required acknowledgement that this creates a paid image task.",
    )
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    if not args.confirm_paid:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "PAID_SMOKE_NOT_CONFIRMED",
                    "detail": "Pass --confirm-paid to acknowledge the charge.",
                }
            )
        )
        return 2
    secret = os.environ.get(args.secret_env, "").strip()
    if not secret:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "TENCENT_VOD_AIGC_SECRET_MISSING",
                    "detail": f"Set {args.secret_env} before running.",
                }
            )
        )
        return 2
    async with httpx.AsyncClient(trust_env=False) as client:
        provider = TencentVodAigcImageProvider(
            client=client,
            base_url=args.base_url,
            secret=secret,
            poll_interval_seconds=args.poll_interval,
            max_polls=args.max_polls,
        )
        try:
            result = await provider.generate(
                ImageGenerationRequest(
                    model=args.model,
                    prompt=args.prompt,
                    size=args.size,
                    n=args.count,
                    response_format="url",
                    idempotency_key=f"image-smoke-{uuid4()}",
                )
            )
            output_dir = REPO_ROOT / args.output_dir
            intake = HttpMediaIntake(client)
            artifacts = []
            for index, image in enumerate(result.images):
                if not image.url:
                    continue
                media = await intake.download(image.url, output_dir)
                artifacts.append(
                    {
                        "storage_path": str(media.path.relative_to(REPO_ROOT)),
                        "sha256": media.sha256,
                        "size_bytes": media.size_bytes,
                        "mime_type": media.mime_type,
                    }
                )
        except ImageProviderError as exc:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": exc.code,
                        "detail": str(exc),
                    },
                    ensure_ascii=False,
                )
            )
            return 1
        except MediaIntakeError as exc:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": exc.code,
                        "detail": str(exc),
                    },
                    ensure_ascii=False,
                )
            )
            return 1
    print(
        json.dumps(
            {
                "ok": True,
                "model": result.model,
                "provider_task_id": result.provider_task_id,
                "artifacts": artifacts,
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
