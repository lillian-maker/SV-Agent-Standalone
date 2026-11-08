"""Run a controlled TTS smoke.

Supports Tencent Cloud MPS TextToSpeech and the TokenHub OpenAI-compatible
/audio/speech route. Synthesis spends money and refuses to run without
--confirm-paid. It never prints the credential or the provider payload.
"""

import argparse
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from provider_config import (
    TTS_PROVIDERS,
    ResolvedSmokeConfig,
    SmokeConfigError,
    require_credential,
    require_voice,
    resolve_config,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

import httpx
from app.adapters.providers.openai_tts import OpenAITtsProvider
from app.adapters.providers.tencent_mps_tts import TencentMpsTtsProvider
from app.ports.tts_provider import TtsProvider, TtsProviderError, TtsRequest


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--provider",
        choices=tuple(TTS_PROVIDERS),
        default="tencent_mps",
        help="TTS route to exercise.",
    )
    parser.add_argument("--text", help="Text to synthesize.")
    parser.add_argument(
        "--voice-id",
        default=None,
        help="Provider voice id. Falls back to the route's voice environment variable.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Provider model id. Required for the tokenhub route.",
    )
    parser.add_argument("--format", choices=("mp3", "wav", "opus"), default="mp3")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--output-dir", default="outputs/tts-smoke")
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
    parser.add_argument(
        "--list-voices",
        action="store_true",
        help="List Tencent MPS system voices instead of synthesizing.",
    )
    parser.add_argument(
        "--confirm-paid",
        action="store_true",
        help="Required acknowledgement that synthesis creates a paid request.",
    )
    return parser.parse_args()


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def _build_provider(
    args: argparse.Namespace,
    client: httpx.AsyncClient,
    config: ResolvedSmokeConfig,
    secret: str,
) -> TtsProvider:
    if args.provider == "tokenhub":
        return OpenAITtsProvider(
            client=client,
            base_url=config.base_url,
            api_key=secret,
        )
    return TencentMpsTtsProvider(
        client=client,
        base_url=config.base_url,
        secret=secret,
    )


async def run(args: argparse.Namespace) -> int:
    if args.list_voices and args.provider != "tencent_mps":
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "TTS_LIST_VOICES_UNSUPPORTED",
                    "detail": "--list-voices is only available for tencent_mps.",
                }
            )
        )
        return 2
    if not args.list_voices and not args.confirm_paid:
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
            TTS_PROVIDERS[args.provider],
            model=args.model,
            base_url=args.base_url,
            credential_env=args.secret_env,
            environ=os.environ,
        )
        secret = require_credential(config, os.environ)
        if not args.list_voices:
            if not args.text:
                raise SmokeConfigError("TTS_TEXT_MISSING", "Pass --text.")
            voice = require_voice(config, args.voice_id, os.environ)
    except SmokeConfigError as exc:
        print(
            json.dumps(
                {"ok": False, "error": exc.code, "detail": exc.detail},
                ensure_ascii=False,
            )
        )
        return 2
    async with httpx.AsyncClient(trust_env=False) as client:
        try:
            if args.list_voices:
                voices = await TencentMpsTtsProvider(
                    client=client,
                    base_url=config.base_url,
                    secret=secret,
                ).describe_voices(page_size=20)
                print(
                    json.dumps(
                        {
                            "ok": True,
                            "voices": [
                                {
                                    "voice_id": item.get("VoiceId"),
                                    "name": item.get("Name"),
                                    "category": item.get("Category"),
                                    "gender": item.get("Gender"),
                                    "languages": item.get("Languages"),
                                }
                                for item in voices
                            ],
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 0
            provider = _build_provider(args, client, config, secret)
            result = await provider.synthesize(
                TtsRequest(
                    model=config.model,
                    text=args.text,
                    voice=voice,
                    response_format=args.format,
                    speed=args.speed,
                )
            )
        except TtsProviderError as exc:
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
    output_dir = REPO_ROOT / args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{uuid4()}.{args.format}"
    output_path.write_bytes(result.audio)
    print(
        json.dumps(
            {
                "ok": True,
                "provider": args.provider,
                "model": result.model,
                "mime_type": result.mime_type,
                "duration_seconds": result.duration_seconds,
                "storage_path": _display_path(output_path),
                "sha256": hashlib.sha256(result.audio).hexdigest(),
                "size_bytes": len(result.audio),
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
