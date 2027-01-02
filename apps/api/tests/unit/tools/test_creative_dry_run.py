"""Unit tests for the zero-cost creative dry-run exporter (W6-I4)."""

from __future__ import annotations

import json
import socket
import sys
import types
from decimal import Decimal
from pathlib import Path
from typing import Any

import creative_dry_run
import httpx
import pytest

from app.domain.billing.price_card import get_default_price_card_registry
from app.domain.video.asset_hygiene import make_synthetic_png
from app.domain.video.prompt_compiler import (
    BREAST_PUMP_MODESTY_CONSTRAINT,
    BREAST_PUMP_SAFETY_NEGATIVES,
)

REPO_ROOT = Path(__file__).resolve().parents[5]
FIXTURES_DIR = REPO_ROOT / "tools" / "creative_dry_run_fixtures"
MODELS_ARG = "kling-video-v4,minimax-video-h3,pixverse-video-c1"


@pytest.mark.parametrize(
    ("facts_file", "script_file"),
    [
        ("momcozy_kleanpal_pro_facts.json", "momcozy_kleanpal_pro_script.json"),
        ("momcozy_m5_smart_facts.json", "momcozy_m5_smart_script.json"),
    ],
)
def test_momcozy_fixtures_generate_reports_pass_budget_and_block_all_four_probes(
    tmp_path: Path,
    facts_file: str,
    script_file: str,
) -> None:
    out_dir = tmp_path / "out"
    exit_code = creative_dry_run.main(
        [
            "--script",
            str(FIXTURES_DIR / script_file),
            "--facts",
            str(FIXTURES_DIR / facts_file),
            "--models",
            MODELS_ARG,
            "--tier",
            "standard",
            "--out",
            str(out_dir),
        ]
    )
    assert exit_code == 0
    report_md = (out_dir / "report.md").read_text(encoding="utf-8")
    report_json = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    ass_path = out_dir / "subtitles.ass"
    assert ass_path.is_file()

    assert report_json["outbound_request_count"] == 0
    assert "出站请求数：0" in report_md

    shots = report_json["shots"]
    assert len(shots) == 4
    for shot in shots:
        assert shot["budget"]["within_budget"] is True
        assert shot["budget"]["actual_units"] <= shot["budget"]["max_units"]

    compliance = report_json["compliance"]
    assert compliance["passed"] is True
    probes = compliance["mandatory_probes"]
    assert len(probes) == 4
    for probe in probes:
        assert probe["blocked"] is True
        assert len(probe["rule_ids"]) >= 1
    probe_texts = " ".join(p["text"] for p in probes)
    for token in ("600,000", "28.2%", "86.7%", "saves you 2 hours"):
        assert token in probe_texts


def test_over_budget_voiceover_marks_violation_and_exits_nonzero(tmp_path: Path) -> None:
    script = json.loads(
        (FIXTURES_DIR / "momcozy_kleanpal_pro_script.json").read_text(encoding="utf-8")
    )
    long_vo = (
        "Are you really tired of spending every single evening standing over the kitchen sink "
        "scrubbing messy baby bottles and pump parts by hand?"
    )
    script["shots"][0]["voiceover"] = long_vo
    script["shots"][0]["voiceover_segments"] = [{"kind": "connective", "text": long_vo}]
    script_path = tmp_path / "over_budget_script.json"
    script_path.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

    out_dir = tmp_path / "out_over"
    exit_code = creative_dry_run.main(
        [
            "--script",
            str(script_path),
            "--facts",
            str(FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json"),
            "--models",
            MODELS_ARG,
            "--tier",
            "standard",
            "--out",
            str(out_dir),
        ]
    )
    assert exit_code != 0
    report_md = (out_dir / "report.md").read_text(encoding="utf-8")
    report_json = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert "VOICEOVER_OVER_BUDGET" in report_md
    assert report_json["shots"][0]["budget"]["within_budget"] is False
    assert any(
        f["rule_id"] == "VOICEOVER_OVER_BUDGET"
        for f in report_json["compliance"]["script_findings"]
    )


def test_breast_pump_vs_bottle_washer_prompt_constraints_and_payload_snapshots(
    tmp_path: Path,
) -> None:
    m5_out = tmp_path / "m5"
    kp_out = tmp_path / "kp"
    assert (
        creative_dry_run.main(
            [
                "--script",
                str(FIXTURES_DIR / "momcozy_m5_smart_script.json"),
                "--facts",
                str(FIXTURES_DIR / "momcozy_m5_smart_facts.json"),
                "--models",
                MODELS_ARG,
                "--tier",
                "standard",
                "--out",
                str(m5_out),
            ]
        )
        == 0
    )
    assert (
        creative_dry_run.main(
            [
                "--script",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_script.json"),
                "--facts",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json"),
                "--models",
                MODELS_ARG,
                "--tier",
                "standard",
                "--out",
                str(kp_out),
            ]
        )
        == 0
    )

    m5_json = json.loads((m5_out / "report.json").read_text(encoding="utf-8"))
    for shot in m5_json["shots"][:3]:
        assert len(shot["compiled_prompts"]) == 3
        for entry in shot["compiled_prompts"]:
            prompt = entry["prompt"]
            assert entry["within_prompt_limit"] is True
            assert len(prompt) <= entry["prompt_max_length"]
            assert entry["has_modesty_constraint"] is True
            assert BREAST_PUMP_MODESTY_CONSTRAINT in prompt
            assert entry["all_safety_negatives_present"] is True
            for neg in BREAST_PUMP_SAFETY_NEGATIVES:
                assert neg in prompt
            payload_snap = entry["payload_snapshot"]
            assert payload_snap is not None
            assert payload_snap["endpoint_path"].startswith("/wand/")
            assert payload_snap["has_negative_prompt_field"] is False
            assert "negative_prompt" not in payload_snap["payload"]

    kp_json = json.loads((kp_out / "report.json").read_text(encoding="utf-8"))
    for shot in kp_json["shots"][:3]:
        assert len(shot["compiled_prompts"]) == 3
        for entry in shot["compiled_prompts"]:
            prompt = entry["prompt"]
            assert entry["has_modesty_constraint"] is False
            assert BREAST_PUMP_MODESTY_CONSTRAINT not in prompt
            for term in ("nudity", "bare chest", "cleavage", "lingerie"):
                assert term not in prompt
            assert entry["payload_snapshot"]["has_negative_prompt_field"] is False
            assert "negative_prompt" not in entry["payload_snapshot"]["payload"]


@pytest.mark.parametrize("tier", ["standard", "hd"])
def test_t6_shot_produces_no_model_payload_and_zero_cost(tmp_path: Path, tier: str) -> None:
    out_dir = tmp_path / f"t6_{tier}"
    exit_code = creative_dry_run.main(
        [
            "--script",
            str(FIXTURES_DIR / "momcozy_kleanpal_pro_script.json"),
            "--facts",
            str(FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json"),
            "--models",
            MODELS_ARG,
            "--tier",
            tier,
            "--out",
            str(out_dir),
        ]
    )
    assert exit_code == 0
    report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    t6_shot = report["shots"][3]
    assert t6_shot["execution_class"] == "T6_STATIC_ENDCARD_PACKSHOT"
    assert t6_shot["input_mode"] == "local_ffmpeg"
    assert t6_shot["calls_video_model"] is False
    assert t6_shot["compiled_prompts"] == []
    for row in report["cost_estimate"]["shot_model_costs"]:
        if row["shot_index"] == 4:
            assert row["provider_duration_seconds"] == 0
            assert row["video_cost_cny"] == "0.000000"
            assert row["payload_snapshot"] is None


def test_synthetic_image_hygiene_cleaning_unattested_and_infographic_rejection(
    tmp_path: Path,
) -> None:
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()
    hero_png = make_synthetic_png(
        200,
        250,
        bg_rgb=(248, 248, 248),
        rects=[
            (60, 80, 80, 130, (200, 210, 205)),
            (130, 10, 55, 55, (220, 40, 40)),
        ],
    )
    info_png = make_synthetic_png(
        200,
        150,
        bg_rgb=(255, 255, 255),
        rects=[(10, 10, 180, 130, (40, 90, 160))],
    )
    (img_dir / "hero_with_badge.png").write_bytes(hero_png)
    (img_dir / "infographic_chart.png").write_bytes(info_png)
    manifest = {
        "hero_with_badge.png": {
            "has_product_hero": True,
            "detected_claim_texts": ["SALES NO.1"],
            "mask_rects": [
                {"x": 125, "y": 5, "width": 65, "height": 65, "fill_rgb": [255, 255, 255]}
            ],
            "pad_rgb": [255, 255, 255],
        },
        "infographic_chart.png": {
            "has_product_hero": True,
            "is_infographic": True,
            "is_chart": True,
            "detected_claim_texts": ["86.7% less water"],
        },
    }
    (img_dir / "hygiene_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    out_dir = tmp_path / "out_imgs"
    exit_code = creative_dry_run.main(
        [
            "--script",
            str(FIXTURES_DIR / "momcozy_kleanpal_pro_script.json"),
            "--facts",
            str(FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json"),
            "--image-dir",
            str(img_dir),
            "--models",
            MODELS_ARG,
            "--tier",
            "standard",
            "--out",
            str(out_dir),
        ]
    )
    assert exit_code == 0
    report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    by_name = {item["filename"]: item for item in report["image_hygiene"]}

    hero = by_name["hero_with_badge.png"]
    assert hero["grade"] == "CLEANABLE_HERO"
    assert hero["original_sha256"] != hero["cleaned_sha256"]
    assert hero["mask_rects"] == [
        {"x": 125, "y": 5, "width": 65, "height": 65, "fill_rgb": [255, 255, 255]}
    ]
    assert hero["extended_aspect_ratio"] == "9:16"
    assert hero["claim_free_attested_by"] is None
    assert hero["attestation_passed"] is False
    assert hero["attestation_status"] == "IMAGE_CLAIM_ATTESTATION_REQUIRED"
    assert hero["cleaned_output_path"] is not None
    assert Path(hero["cleaned_output_path"]).is_file()

    info = by_name["infographic_chart.png"]
    assert info["grade"] == "REJECT_INFOGRAPHIC"
    assert info["attestation_status"] == "IMAGE_CONTAINS_UNCONFIRMED_CLAIM"
    assert info["cleaned_output_path"] is None


def test_out_inside_repo_rejected_before_writing(tmp_path: Path) -> None:
    inside_dir = REPO_ROOT / "tools" / "__w6_i4_should_not_exist__"
    if inside_dir.exists():
        pytest.fail("Unexpected pre-existing temp dir inside repo.")
    exit_code = creative_dry_run.main(
        [
            "--script",
            str(FIXTURES_DIR / "momcozy_kleanpal_pro_script.json"),
            "--facts",
            str(FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json"),
            "--models",
            MODELS_ARG,
            "--tier",
            "standard",
            "--out",
            str(inside_dir),
        ]
    )
    assert exit_code != 0
    assert not inside_dir.exists()

    link_path = tmp_path / "repo_escape_link"
    link_path.symlink_to(REPO_ROOT / "tools")
    escaped_out = link_path / "__w6_i4_link_escape__"
    exit_code_link = creative_dry_run.main(
        [
            "--script",
            str(FIXTURES_DIR / "momcozy_kleanpal_pro_script.json"),
            "--facts",
            str(FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json"),
            "--models",
            MODELS_ARG,
            "--tier",
            "standard",
            "--out",
            str(escaped_out),
        ]
    )
    assert exit_code_link != 0
    assert not (REPO_ROOT / "tools" / "__w6_i4_link_escape__").exists()


def test_zero_egress_guard_blocks_socket_httpx_and_aiohttp(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_aiohttp = types.ModuleType("aiohttp")

    class _FakeClientSession:
        async def _request(self, method: str, url: str, **_kwargs: Any) -> Any:
            return (method, url)

    class _FakeTCPConnector:
        async def _create_connection(self, *_args: Any, **_kwargs: Any) -> Any:
            return None

    fake_aiohttp.ClientSession = _FakeClientSession  # type: ignore[attr-defined]
    fake_aiohttp.TCPConnector = _FakeTCPConnector  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "aiohttp", fake_aiohttp)

    with creative_dry_run.ZeroEgressGuard() as guard:
        with pytest.raises(creative_dry_run.DryRunEgressBlockedError):
            socket.create_connection(("127.0.0.1", 9), timeout=0.1)
        with pytest.raises(creative_dry_run.DryRunEgressBlockedError):
            httpx.get("https://example.com", timeout=0.1)
        with pytest.raises(creative_dry_run.DryRunEgressBlockedError):
            fake_aiohttp.ClientSession()._request("GET", "https://example.com")  # type: ignore[attr-defined]
        assert guard.outbound_request_count == 3


def test_cost_estimate_standard_vs_hd_and_owner_cap_highlight(tmp_path: Path) -> None:
    std_out = tmp_path / "std"
    hd_out = tmp_path / "hd"
    assert (
        creative_dry_run.main(
            [
                "--script",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_script.json"),
                "--facts",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json"),
                "--models",
                MODELS_ARG,
                "--tier",
                "standard",
                "--out",
                str(std_out),
            ]
        )
        == 0
    )
    assert (
        creative_dry_run.main(
            [
                "--script",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_script.json"),
                "--facts",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json"),
                "--models",
                MODELS_ARG,
                "--tier",
                "hd",
                "--out",
                str(hd_out),
            ]
        )
        == 0
    )

    std_cost = json.loads((std_out / "report.json").read_text(encoding="utf-8"))["cost_estimate"]
    hd_cost = json.loads((hd_out / "report.json").read_text(encoding="utf-8"))["cost_estimate"]
    hd_md = (hd_out / "report.md").read_text(encoding="utf-8")

    assert std_cost["design_reference_6_videos_cny"] == "34.48"
    assert std_cost["owner_cap_cny"] == "45.00"
    assert std_cost["over_owner_cap"] is False
    assert Decimal(std_cost["projected_6_videos_cny"]) < Decimal("45.00")

    # Verify TTS cost matches PriceCardRegistry quote per character.
    reg = get_default_price_card_registry("synthetic-2026-12-v1")
    script = json.loads(
        (FIXTURES_DIR / "momcozy_kleanpal_pro_script.json").read_text(encoding="utf-8")
    )
    expected_tts = sum(
        reg.quote(
            operation="tts",
            model="tencent-tts-llm-v1",
            units={"characters": len(s["voiceover"])},
        ).estimated_cost_cny
        for s in script["shots"]
    )
    assert Decimal(std_cost["tts_total_cny"]) == expected_tts

    assert hd_cost["over_owner_cap"] is True
    assert Decimal(hd_cost["projected_6_videos_cny"]) > Decimal("45.00")
    assert "🔴" in hd_md or "超封顶" in hd_md


def test_ass_subtitles_exported_and_pass_fact_gate(tmp_path: Path) -> None:
    out_dir = tmp_path / "ass_out"
    assert (
        creative_dry_run.main(
            [
                "--script",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_script.json"),
                "--facts",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json"),
                "--models",
                MODELS_ARG,
                "--tier",
                "standard",
                "--out",
                str(out_dir),
            ]
        )
        == 0
    )
    ass_text = (out_dir / "subtitles.ass").read_text(encoding="utf-8")
    assert "PlayResX: 1080" in ass_text
    assert "PlayResY: 1920" in ass_text
    assert ",1,3.5,2,2,90,160,380,1" in ass_text
    report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert report["subtitles"]["fact_gate_passed"] is True


def test_in_repo_fixtures_contain_no_media_and_have_internal_notice() -> None:
    forbidden_exts = {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".gif"}
    json_files = list(FIXTURES_DIR.glob("*.json"))
    assert len(json_files) == 4
    for path in FIXTURES_DIR.rglob("*"):
        assert path.suffix.lower() not in forbidden_exts, f"Forbidden media in repo: {path}"
    for jf in json_files:
        data = json.loads(jf.read_text(encoding="utf-8"))
        assert "仅内部质量实验，不对外发布投放" in str(data.get("_notice", ""))


def test_f5_jpeg_conversion_uses_ffmpeg_not_sips_and_fails_clearly_if_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F5 red-light: JPEG->PNG uses ffmpeg instead of macOS sips and fails clearly when absent."""
    import shutil
    import subprocess

    tool_src = (REPO_ROOT / "tools" / "creative_dry_run.py").read_text(encoding="utf-8")
    assert "/usr/bin/sips" not in tool_src
    assert '"sips"' not in tool_src

    jpg_path = tmp_path / "sample.jpg"
    jpg_path.write_bytes(b"\xff\xd8\xff\xe0fakejpg")
    synth_png = make_synthetic_png(16, 16, bg_rgb=(250, 250, 250))
    captured_cmds: list[list[str]] = []

    def _fake_run(cmd: list[str], **_kwargs: Any) -> Any:
        captured_cmds.append(list(cmd))
        Path(cmd[-1]).write_bytes(synth_png)
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/local/bin/ffmpeg" if name == "ffmpeg" else None)
    monkeypatch.setattr(subprocess, "run", _fake_run)

    out_bytes = creative_dry_run._convert_image_to_png_bytes(jpg_path, jpg_path.read_bytes())
    assert out_bytes == synth_png
    assert len(captured_cmds) == 1
    cmd = captured_cmds[0]
    assert cmd[0] == "/usr/local/bin/ffmpeg"
    assert "-c:v" in cmd and "png" in cmd
    assert "sips" not in " ".join(cmd)

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="ffmpeg"):
        creative_dry_run._convert_image_to_png_bytes(jpg_path, jpg_path.read_bytes())


def test_f5_hygiene_report_includes_seamless_extension_pad_ratio_and_first_frame_eligibility(
    tmp_path: Path,
) -> None:
    """F5 red-light: hygiene table exposes seamless_extension, pad_ratio, 可作首帧？ and degrades T1."""
    img_dir = tmp_path / "imgs_mixed"
    img_dir.mkdir()
    seamless_png = make_synthetic_png(
        120,
        150,
        bg_rgb=(250, 250, 250),
        rects=[(30, 30, 60, 90, (120, 140, 130))],
    )
    landscape_png = make_synthetic_png(
        160,
        100,
        bg_rgb=(150, 130, 100),
    )
    (img_dir / "seamless_hero.png").write_bytes(seamless_png)
    (img_dir / "landscape_photo.png").write_bytes(landscape_png)
    (img_dir / "hygiene_manifest.json").write_text(
        json.dumps(
            {
                "seamless_hero.png": {"has_product_hero": True, "pad_rgb": [255, 255, 255]},
                "landscape_photo.png": {"has_product_hero": True, "pad_rgb": [245, 242, 236]},
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "out_mixed"
    assert (
        creative_dry_run.main(
            [
                "--script",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_script.json"),
                "--facts",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json"),
                "--image-dir",
                str(img_dir),
                "--models",
                MODELS_ARG,
                "--tier",
                "standard",
                "--out",
                str(out_dir),
            ]
        )
        == 0
    )
    report_json = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    report_md = (out_dir / "report.md").read_text(encoding="utf-8")
    by_name = {item["filename"]: item for item in report_json["image_hygiene"]}

    assert by_name["seamless_hero.png"]["seamless_extension"] is True
    assert by_name["seamless_hero.png"]["pad_ratio"] > 0.0
    assert by_name["seamless_hero.png"]["eligible_as_first_frame"] is True

    assert by_name["landscape_photo.png"]["seamless_extension"] is False
    assert by_name["landscape_photo.png"]["pad_ratio"] > 0.0
    assert by_name["landscape_photo.png"]["eligible_as_first_frame"] is False

    for col in ("seamless_extension", "pad_ratio", "可作首帧？"):
        assert col in report_md

    # Landscape-only image dir MUST degrade T1 shot 3 off first_frame to reference_images.
    land_dir = tmp_path / "imgs_land_only"
    land_dir.mkdir()
    (land_dir / "landscape_photo.png").write_bytes(landscape_png)
    (land_dir / "hygiene_manifest.json").write_text(
        json.dumps({"landscape_photo.png": {"has_product_hero": True, "pad_rgb": [245, 242, 236]}}),
        encoding="utf-8",
    )
    land_out = tmp_path / "out_land_only"
    assert (
        creative_dry_run.main(
            [
                "--script",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_script.json"),
                "--facts",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json"),
                "--image-dir",
                str(land_dir),
                "--models",
                MODELS_ARG,
                "--tier",
                "standard",
                "--out",
                str(land_out),
            ]
        )
        == 0
    )
    land_report = json.loads((land_out / "report.json").read_text(encoding="utf-8"))
    t1_shot = land_report["shots"][2]
    assert t1_shot["execution_class"] == "T1_PRODUCT_HERO_I2V"
    for entry in t1_shot["compiled_prompts"]:
        assert entry["input_mode"] == "reference_images"
        assert entry["fallback_reason"] == "first_frame_aspect_mismatch"


def test_h2_auto_pad_rgb_fixtures_and_pad_color_report_column(tmp_path: Path) -> None:
    """H2 red-light: fixtures use 'auto' for m5_1/kp_2 (keep kp_1 white) and report shows 填充色."""
    m5_facts = json.loads((FIXTURES_DIR / "momcozy_m5_smart_facts.json").read_text(encoding="utf-8"))
    kp_facts = json.loads(
        (FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json").read_text(encoding="utf-8")
    )
    assert m5_facts["image_hygiene_specs"]["m5_1.jpg"]["pad_rgb"] == "auto"
    assert kp_facts["image_hygiene_specs"]["kp_2.jpg"]["pad_rgb"] == "auto"
    assert kp_facts["image_hygiene_specs"]["kp_1.png"]["pad_rgb"] == [255, 255, 255]

    img_dir = tmp_path / "imgs_auto_pad"
    img_dir.mkdir()
    cold_hero = make_synthetic_png(
        120,
        150,
        bg_rgb=(244, 246, 248),
        rects=[(30, 30, 60, 90, (40, 50, 60))],
    )
    white_hero = make_synthetic_png(120, 150, bg_rgb=(255, 255, 255))
    busy_landscape = make_synthetic_png(
        160,
        100,
        bg_rgb=(40, 60, 80),
        rects=[
            (80, 0, 80, 50, (200, 170, 130)),
            (0, 50, 80, 50, (120, 90, 60)),
            (80, 50, 80, 50, (80, 140, 100)),
        ],
    )
    chart_reject = make_synthetic_png(120, 80, bg_rgb=(255, 255, 255))
    (img_dir / "cold_hero.png").write_bytes(cold_hero)
    (img_dir / "white_hero.png").write_bytes(white_hero)
    (img_dir / "busy_landscape.png").write_bytes(busy_landscape)
    (img_dir / "chart_reject.png").write_bytes(chart_reject)
    (img_dir / "hygiene_manifest.json").write_text(
        json.dumps(
            {
                "cold_hero.png": {"has_product_hero": True, "pad_rgb": "auto"},
                "white_hero.png": {"has_product_hero": True, "pad_rgb": [255, 255, 255]},
                "busy_landscape.png": {"has_product_hero": True, "pad_rgb": "auto"},
                "chart_reject.png": {
                    "has_product_hero": True,
                    "is_infographic": True,
                    "is_chart": True,
                },
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "out_auto_pad"
    assert (
        creative_dry_run.main(
            [
                "--script",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_script.json"),
                "--facts",
                str(FIXTURES_DIR / "momcozy_kleanpal_pro_facts.json"),
                "--image-dir",
                str(img_dir),
                "--models",
                MODELS_ARG,
                "--tier",
                "standard",
                "--out",
                str(out_dir),
            ]
        )
        == 0
    )
    report_json = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    report_md = (out_dir / "report.md").read_text(encoding="utf-8")
    by_name = {item["filename"]: item for item in report_json["image_hygiene"]}

    assert by_name["cold_hero.png"]["pad_rgb"] == [244, 246, 248]
    assert by_name["cold_hero.png"]["seamless_extension"] is True
    assert by_name["cold_hero.png"]["eligible_as_first_frame"] is True

    assert by_name["white_hero.png"]["pad_rgb"] == [255, 255, 255]
    assert by_name["white_hero.png"]["seamless_extension"] is True

    assert (
        isinstance(by_name["busy_landscape.png"]["pad_rgb"], list)
        and len(by_name["busy_landscape.png"]["pad_rgb"]) == 3
    )
    assert by_name["busy_landscape.png"]["seamless_extension"] is False
    assert by_name["busy_landscape.png"]["eligible_as_first_frame"] is False

    assert by_name["chart_reject.png"]["pad_rgb"] is None

    assert "填充色" in report_md
    assert "rgb(244, 246, 248)" in report_md
    assert "rgb(255, 255, 255)" in report_md
