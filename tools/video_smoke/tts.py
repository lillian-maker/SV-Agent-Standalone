"""Run a controlled Tencent Cloud MPS TTS smoke.

The synthesis path spends money. It refuses to run without --confirm-paid.
It never prints the SecretId, SecretKey, or the provider payload.
"""

import argparse
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

import httpx
from app.adapters.providers.tencent_mps_tts import TencentMpsTtsProvider
from app.ports.tts_provider import TtsProviderError, TtsRequest


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--text", help="Text to synthesize.")
    parser.add_argument(
        "--voice-id",
        default=os.environ.get("REM_TENCENT_MPS_VOICE_ID", ""),
        help="Tencent MPS / ElevenLabs VoiceId.",
    )
    parser.add_argument("--model", default="tts-l1-v3")
    parser.add_argument("--format", choices=("mp3", "wav", "opus"), default="mp3")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--output-dir", default="outputs/tts-smoke")
    parser.add_argument(
        "--secret-env",
        default="REM_TENCENT_MPS_SECRET",
        help="Environment variable holding SecretId:SecretKey.",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get(
            "REM_TENCENT_MPS_BASE_URL", "https://mps.tencentcloudapi.com"
        ),
    )
    parser.add_argument(
        "--list-voices",
        action="store_true",
        help="List system voices instead of synthesizing.",
    )
    parser.add_argument(
        "--confirm-paid",
        action="store_true",
        help="Required acknowledgement that synthesis creates a paid request.",
    )
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    secret = os.environ.get(args.secret_env, "").strip()
    if not secret:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "TENCENT_MPS_SECRET_MISSING",
                    "detail": f"Set {args.secret_env} before running.",
                }
            )
        )
        return 2
    async with httpx.AsyncClient(trust_env=False) as client:
        provider = TencentMpsTtsProvider(
            client=client,
            base_url=args.base_url,
            secret=secret,
        )
        try:
            if args.list_voices:
                voices = await provider.describe_voices(page_size=20)
                print(
                    json.dumps(
                        {
                            "ok": True,
                            "voices": [
                                {
                                    "voice_id": voice.get("VoiceId"),
                                    "name": voice.get("Name"),
                                    "category": voice.get("Category"),
                                    "gender": voice.get("Gender"),
                                    "languages": voice.get("Languages"),
                                }
                                for voice in voices
                            ],
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 0
            if not args.text:
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "error": "TTS_TEXT_MISSING",
                            "detail": "Pass --text or use --list-voices.",
                        }
                    )
                )
                return 2
            if not args.voice_id:
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "error": "TTS_VOICE_MISSING",
                            "detail": "Pass --voice-id or set REM_TENCENT_MPS_VOICE_ID.",
                        }
                    )
                )
                return 2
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
            result = await provider.synthesize(
                TtsRequest(
                    model=args.model,
                    text=args.text,
                    voice=args.voice_id,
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
                "model": result.model,
                "mime_type": result.mime_type,
                "duration_seconds": result.duration_seconds,
                "storage_path": str(output_path.relative_to(REPO_ROOT)),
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
