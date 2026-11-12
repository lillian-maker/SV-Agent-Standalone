"""The paid image smoke must fail closed on a malformed provider response.

A response whose images all lack a usable url and b64_json used to print
ok:true with zero artifacts and exit 0. It now emits IMAGE_OUTPUT_INVALID
with exit 1, matching the fail-closed receipt style of the other smoke tools.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

TOOLS_DIR = Path(__file__).resolve().parents[5] / "tools"
sys.path.insert(0, str(TOOLS_DIR))
sys.path.insert(0, str(TOOLS_DIR / "video_smoke"))

from video_smoke import image as image_smoke

from app.ports.image_provider import ImageGenerationItem, ImageGenerationResult


def _args() -> argparse.Namespace:
    return argparse.Namespace(
        provider="vod_aigc",
        prompt="A white baby bottle on a clean kitchen counter",
        model=None,
        size="1024x1024",
        count=1,
        output_dir="outputs/image-smoke",
        secret_env=None,
        base_url=None,
        poll_interval=0.1,
        max_polls=1,
        confirm_paid=True,
    )


def test_empty_artifacts_fail_closed_with_a_stable_receipt(
    monkeypatch, capsys
) -> None:
    config = SimpleNamespace(base_url="https://provider.example.test", model="OG:image2_high")
    monkeypatch.setattr(image_smoke, "resolve_config", lambda *a, **k: config)
    monkeypatch.setattr(image_smoke, "require_credential", lambda *a, **k: "test-secret")
    class FakeProvider:
        async def generate(self, _request: object) -> ImageGenerationResult:
            return ImageGenerationResult(
                model="OG:image2_high",
                images=[
                    ImageGenerationItem(url=None, b64_json=None),
                    ImageGenerationItem(url="", b64_json=""),
                ],
            )

    monkeypatch.setattr(image_smoke, "_build_provider", lambda *a, **k: FakeProvider())

    exit_code = asyncio.run(image_smoke.run(_args()))

    assert exit_code == 1
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is False
    assert receipt["error"] == "IMAGE_OUTPUT_INVALID"
    assert "no usable image" in receipt["detail"]