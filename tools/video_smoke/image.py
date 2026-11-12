"""Run a controlled image generation smoke.

Supports Tencent Cloud VOD AIGC and the TokenHub OpenAI-compatible route.
This tool spends money. It refuses to run without --confirm-paid.
It never prints the provider credential or the provider output URL.
"""

import argparse
import asyncio
import base64
import binascii
import hashlib
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from provider_config import (
    IMAGE_PROVIDERS,
    ResolvedSmokeConfig,
    SmokeConfigError,
    require_credential,
    resolve_config,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

import httpx
from app.adapters.media.http_intake import HttpMediaIntake
from app.adapters.providers.tencent_vod_aigc_image import (
    TencentVodAigcImageProvider,
)
from app.adapters.providers.tokenhub_image import TokenHubImageProvider
from app.ports.image_provider import (
    ImageGenerationRequest,
    ImageProvider,
    ImageProviderError,
)
from app.ports.media_intake import MediaIntakeError


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--provider",
        choices=tuple(IMAGE_PROVIDERS),
        default="vod_aigc",
        help="Image route to exercise.",
    )
    parser.add_argument("--prompt", required=True)
    parser.add_argument(
        "--model",
        default=None,
        help="Provider model id. Required for the tokenhub route.",
    )
    parser.add_argument("--size", default="1024x1024")
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--output-dir", default="outputs/image-smoke")
    parser.add_argument(
        "--secret-env",
        default=None,
        help="Environment variable holding the provider credential.",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="Override the provider base URL.",
    )
    parser.add_argument("--poll-interval", type=float, default=5.0)
    parser.add_argument("--max-polls", type=int, default=120)
    parser.add_argument(
        "--confirm-paid",
        action="store_true",
        help="Required acknowledgement that this creates a paid image task.",
    )
    return parser.parse_args()


def _build_provider(
    args: argparse.Namespace,
    client: httpx.AsyncClient,
    config: ResolvedSmokeConfig,
    secret: str,
) -> ImageProvider:
    if args.provider == "tokenhub":
        return TokenHubImageProvider(
            client=client,
            base_url=config.base_url,
            api_key=secret,
        )
    return TencentVodAigcImageProvider(
        client=client,
        base_url=config.base_url,
        secret=secret,
        poll_interval_seconds=args.poll_interval,
        max_polls=args.max_polls,
    )


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def _write_base64_image(encoded: str, output_dir: Path) -> dict[str, object] | None:
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return None
    if not data:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime_type, suffix = "image/png", ".png"
    else:
        mime_type, suffix = "application/octet-stream", ".bin"
    sha256 = hashlib.sha256(data).hexdigest()
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{sha256[:32]}{suffix}"
    path.write_bytes(data)
    return {
        "storage_path": _display_path(path),
        "sha256": sha256,
        "size_bytes": len(data),
        "mime_type": mime_type,
    }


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
    try:
        config = resolve_config(
            IMAGE_PROVIDERS[args.provider],
            model=args.model,
            base_url=args.base_url,
            credential_env=args.secret_env,
            environ=os.environ,
        )
        secret = require_credential(config, os.environ)
    except SmokeConfigError as exc:
        print(
            json.dumps(
                {"ok": False, "error": exc.code, "detail": exc.detail},
                ensure_ascii=False,
            )
        )
        return 2
    async with httpx.AsyncClient(trust_env=False) as client:
        provider = _build_provider(args, client, config, secret)
        try:
            result = await provider.generate(
                ImageGenerationRequest(
                    model=config.model,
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
            for image in result.images:
                if image.url:
                    media = await intake.download(image.url, output_dir)
                    artifacts.append(
                        {
                            "storage_path": _display_path(media.path),
                            "sha256": media.sha256,
                            "size_bytes": media.size_bytes,
                            "mime_type": media.mime_type,
                        }
                    )
                elif image.b64_json:
                    artifact = _write_base64_image(image.b64_json, output_dir)
                    if artifact:
                        artifacts.append(artifact)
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
        if not artifacts:
            # Fail closed: a response whose images all lack a usable url or
            # decodable b64 payload is a malformed provider answer, not a
            # successful smoke. Emitting ok:true with zero artifacts would
            # hide it behind a green exit code.
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": "IMAGE_OUTPUT_INVALID",
                        "detail": (
                            "The provider response contained no usable image "
                            f"(n={len(result.images)}, all without url or decodable b64_json)."
                        ),
                    },
                    ensure_ascii=False,
                )
            )
            return 1
    print(
        json.dumps(
            {
                "ok": True,
                "provider": args.provider,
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
