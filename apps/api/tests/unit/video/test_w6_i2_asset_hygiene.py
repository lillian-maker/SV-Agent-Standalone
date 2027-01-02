"""W6-I2 red-light unit tests: deterministic product image hygiene gate & attestation port."""

from __future__ import annotations

import base64
import hashlib
import struct
import zlib
from pathlib import Path
from typing import Any

import pytest

from app.domain.video.asset_hygiene import (
    IMAGE_CLAIM_ATTESTATION_REQUIRED,
    IMAGE_CONTAINS_UNCONFIRMED_CLAIM,
    AssetHygieneGrade,
    CropRect,
    ImageAssetMetadata,
    ImageHygieneError,
    ManualAttestationClaimChecker,
    MaskRect,
    ProductImageHygieneRecord,
    attest_hygiene_record,
    classify_product_image,
    clean_product_image_bytes,
    enforce_product_image_hygiene,
    read_png_rgb,
)
from app.domain.video.subject_prompt import select_primary_product_image


def _raw_test_png(
    width: int,
    height: int,
    *,
    bg_rgb: tuple[int, int, int] = (255, 255, 255),
    rects: tuple[tuple[int, int, int, int, tuple[int, int, int]], ...] = (),
) -> bytes:
    """Minimal pure-Python 8-bit RGB PNG builder for test fixtures (zero external media)."""
    buf = bytearray(width * height * 3)
    for idx in range(0, len(buf), 3):
        buf[idx] = bg_rgb[0]
        buf[idx + 1] = bg_rgb[1]
        buf[idx + 2] = bg_rgb[2]
    for rx, ry, rw, rh, (r, g, b) in rects:
        for y in range(max(0, ry), min(height, ry + rh)):
            row_start = y * width * 3
            for x in range(max(0, rx), min(width, rx + rw)):
                off = row_start + x * 3
                buf[off] = r
                buf[off + 1] = g
                buf[off + 2] = b

    raw = bytearray()
    stride = width * 3
    for y in range(height):
        raw.append(0)
        raw.extend(buf[y * stride : (y + 1) * stride])

    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw))) + _chunk(b"IEND", b"")


def _pixel_at(rgb: bytes | bytearray, width: int, x: int, y: int) -> tuple[int, int, int]:
    off = (y * width + x) * 3
    return (rgb[off], rgb[off + 1], rgb[off + 2])


@pytest.mark.parametrize(
    ("filename", "kwargs"),
    [
        (
            "kp_3_synthetic.png",
            {
                "has_product_hero": False,
                "is_infographic": True,
                "detected_claim_texts": ("600,000+ families worldwide", "Mom's Choice Award"),
                "text_coverage_ratio": 0.55,
            },
        ),
        (
            "kp_4_synthetic.png",
            {
                "has_product_hero": True,
                "is_collage": True,
                "is_infographic": True,
                "detected_claim_texts": ("72h",),
                "text_coverage_ratio": 0.45,
            },
        ),
        (
            "kp_5_synthetic.png",
            {
                "has_product_hero": True,
                "is_xray_render": True,
                "detected_claim_texts": ("26 multi-angle jets",),
                "text_coverage_ratio": 0.30,
            },
        ),
        (
            "kp_6_synthetic.png",
            {
                "has_product_hero": False,
                "is_collage": True,
                "detected_claim_texts": ("All accessories included",),
                "text_coverage_ratio": 0.25,
            },
        ),
        (
            "kp_7_synthetic.png",
            {
                "has_product_hero": True,
                "is_infographic": True,
                "detected_claim_texts": ("22,000Pa", "212F", "19 minutes"),
                "text_coverage_ratio": 0.60,
            },
        ),
        (
            "kp_8_synthetic.png",
            {
                "has_product_hero": False,
                "is_chart": True,
                "is_infographic": True,
                "detected_claim_texts": ("18.8L vs 2.5L", "Uses 86.7% less water"),
                "text_coverage_ratio": 0.50,
            },
        ),
    ],
)
def test_infographic_kp3_to_kp8_rejected_as_reject_infographic(
    filename: str, kwargs: dict[str, Any]
) -> None:
    meta = ImageAssetMetadata(width=1200, height=814, filename=filename, **kwargs)
    grade, reason = classify_product_image(meta)
    assert grade is AssetHygieneGrade.REJECT_INFOGRAPHIC
    assert reason is not None

    png = _raw_test_png(120, 80)
    with pytest.raises(ImageHygieneError) as exc_info:
        clean_product_image_bytes(png, grade=grade)
    assert exc_info.value.code == IMAGE_CONTAINS_UNCONFIRMED_CLAIM

    rec = ProductImageHygieneRecord(
        original_sha256=hashlib.sha256(png).hexdigest(),
        cleaned_sha256=hashlib.sha256(png).hexdigest(),
        grade=grade,
        cleaned_image_url="https://cdn.example.test/infographic.png",
        rejection_reason=reason,
    )
    check = enforce_product_image_hygiene(rec, image_bytes=png)
    assert check.passed is False
    assert check.error_code == IMAGE_CONTAINS_UNCONFIRMED_CLAIM


def test_clean_raw_classification() -> None:
    meta = ImageAssetMetadata(
        width=1080,
        height=1920,
        filename="clean_hero.png",
        has_product_hero=True,
        text_coverage_ratio=0.0,
    )
    grade, reason = classify_product_image(meta)
    assert grade is AssetHygieneGrade.CLEAN_RAW
    assert reason is None


def test_cleanable_hero_mask_crop_extend_and_attestation_lifecycle() -> None:
    # Synthetic hero image (kp_1 / m5_1 combined):
    # - Product body in center: sage-green rectangle (x=40..80, y=30..90), RGB=(120, 150, 130)
    # - Top-right corner claim badge: bright red (x=88..116, y=4..24), RGB=(220, 30, 30)
    # - Bottom ~28% award/app strip: blue (x=0..120, y=108..150), RGB=(20, 60, 200)
    raw = _raw_test_png(
        120,
        150,
        bg_rgb=(255, 255, 255),
        rects=(
            (40, 30, 40, 60, (120, 150, 130)),
            (88, 4, 28, 20, (220, 30, 30)),
            (0, 108, 120, 42, (20, 60, 200)),
        ),
    )
    meta = ImageAssetMetadata(
        width=120,
        height=150,
        filename="hero_with_badge_and_bar.png",
        has_product_hero=True,
        badge_regions=(MaskRect(88, 4, 28, 20, (255, 255, 255)),),
        text_regions=(CropRect(0, 108, 120, 42),),
        detected_claim_texts=("SALES NO.1",),
        text_coverage_ratio=0.18,
    )
    grade, _ = classify_product_image(meta)
    assert grade is AssetHygieneGrade.CLEANABLE_HERO

    # Mask top-right badge to white, deterministically crop bottom 28% (keep y=0..108), extend to 9:16.
    crop = CropRect(x=0, y=0, width=120, height=108)
    mask = MaskRect(x=88, y=4, width=28, height=20, fill_rgb=(255, 255, 255))
    cleaned_bytes, record = clean_product_image_bytes(
        raw,
        grade=grade,
        crop_rect=crop,
        mask_rects=(mask,),
        target_aspect=(9, 16),
        pad_rgb=(250, 248, 245),
    )

    assert record.original_sha256 == hashlib.sha256(raw).hexdigest()
    assert record.cleaned_sha256 == hashlib.sha256(cleaned_bytes).hexdigest()
    assert record.original_sha256 != record.cleaned_sha256
    assert record.crop_rect == crop
    assert record.mask_rects == (mask,)
    assert record.extended_aspect_ratio == "9:16"

    # Verify pixel-exact invariants: badge masked, bottom bar removed, product body untouched, ~9:16 aspect.
    cw, ch, rgb = read_png_rgb(cleaned_bytes)
    assert cw == 120
    assert abs((cw / ch) - (9 / 16)) < 0.01
    pad_top = (ch - 108) // 2
    assert _pixel_at(rgb, cw, 100, pad_top + 10) == (255, 255, 255)  # top-right badge wiped
    assert _pixel_at(rgb, cw, 60, pad_top + 60) == (120, 150, 130)  # product body intact
    assert _pixel_at(rgb, cw, 10, 5) == (250, 248, 245)  # top extended warm studio pad
    assert _pixel_at(rgb, cw, 10, ch - 5) == (250, 248, 245)  # bottom extended warm studio pad

    # Unattested cleaned image MUST be blocked with IMAGE_CLAIM_ATTESTATION_REQUIRED.
    checker = ManualAttestationClaimChecker()
    unattested = checker.verify(record, image_bytes=cleaned_bytes)
    assert unattested.passed is False
    assert unattested.error_code == IMAGE_CLAIM_ATTESTATION_REQUIRED

    # After manual attestation, MUST pass and retain both SHA-256 digests + coordinates.
    attested = attest_hygiene_record(
        record,
        attested_by="qa-reviewer",
        attested_at="2027-01-02T12:00:00+00:00",
    )
    ok = checker.verify(attested, image_bytes=cleaned_bytes)
    assert ok.passed is True
    assert ok.error_code is None
    assert attested.original_sha256 == record.original_sha256
    assert attested.cleaned_sha256 == record.cleaned_sha256
    assert attested.crop_rect == crop
    assert attested.mask_rects == (mask,)

    # Tampering a single byte of the cleaned image MUST fail sha256 match.
    tampered = bytearray(cleaned_bytes)
    tampered[-1] ^= 0x01
    tampered_res = checker.verify(attested, image_bytes=bytes(tampered))
    assert tampered_res.passed is False
    assert tampered_res.error_code == IMAGE_CLAIM_ATTESTATION_REQUIRED


def test_select_primary_product_image_never_passes_through_unattested_storefront_image() -> None:
    raw_url = "https://momcozy.com/cdn/shop/files/kp_1.png"
    selected, reason = select_primary_product_image(snapshot_images=(raw_url,), brief={})
    assert selected is None
    assert reason == IMAGE_CLAIM_ATTESTATION_REQUIRED

    # Reject infographic entry in brief hygiene metadata.
    rejected_url, rejected_reason = select_primary_product_image(
        snapshot_images=(raw_url,),
        brief={
            "product_image_hygiene": [
                {
                    "original_sha256": "a" * 64,
                    "cleaned_sha256": "b" * 64,
                    "grade": AssetHygieneGrade.REJECT_INFOGRAPHIC.value,
                    "cleaned_image_url": raw_url,
                    "rejection_reason": "infographic",
                }
            ]
        },
    )
    assert rejected_url is None
    assert rejected_reason == IMAGE_CONTAINS_UNCONFIRMED_CLAIM

    # Attested data URI with exact matching sha256 passes; tampered data URI fails.
    clean_png = _raw_test_png(32, 32, bg_rgb=(250, 248, 245))
    clean_sha = hashlib.sha256(clean_png).hexdigest()
    data_uri = "data:image/png;base64," + base64.b64encode(clean_png).decode("ascii")
    ok_url, ok_reason = select_primary_product_image(
        snapshot_images=(raw_url,),
        brief={
            "product_image_hygiene": [
                {
                    "original_sha256": "c" * 64,
                    "cleaned_sha256": clean_sha,
                    "grade": AssetHygieneGrade.CLEANABLE_HERO.value,
                    "cleaned_image_url": data_uri,
                    "claim_free_attested_by": "qa-reviewer",
                    "claim_free_attested_at": "2027-01-02T12:00:00+00:00",
                }
            ]
        },
    )
    assert ok_url == data_uri
    assert ok_reason is None

    bad_url, bad_reason = select_primary_product_image(
        snapshot_images=(raw_url,),
        brief={
            "product_image_hygiene": [
                {
                    "original_sha256": "c" * 64,
                    "cleaned_sha256": "d" * 64,  # mismatch against data URI bytes
                    "grade": AssetHygieneGrade.CLEANABLE_HERO.value,
                    "cleaned_image_url": data_uri,
                    "claim_free_attested_by": "qa-reviewer",
                    "claim_free_attested_at": "2027-01-02T12:00:00+00:00",
                }
            ]
        },
    )
    assert bad_url is None
    assert bad_reason == IMAGE_CLAIM_ATTESTATION_REQUIRED


def test_select_primary_product_image_keeps_inaccessible_reason_when_only_local_paths() -> None:
    url, reason = select_primary_product_image(
        snapshot_images=("/api/v1/uploads/local-only/file",),
        brief={},
    )
    assert url is None
    assert reason == "product_image_url_not_provider_accessible"
    assert not Path("/nonexistent").exists()


def test_b3_https_hygiene_record_fails_closed_with_unverifiable_bytes() -> None:
    """B3 red-light: attested https record without verifiable bytes MUST fail closed."""
    clean_png = _raw_test_png(32, 32, bg_rgb=(240, 240, 240))
    clean_sha = hashlib.sha256(clean_png).hexdigest()
    rec = ProductImageHygieneRecord(
        original_sha256="a" * 64,
        cleaned_sha256=clean_sha,
        grade=AssetHygieneGrade.CLEAN_RAW,
        cleaned_image_url="https://cdn.example.test/cleaned.png",
        claim_free_attested_by="qa-reviewer",
        claim_free_attested_at="2027-01-02T12:00:00+00:00",
    )

    checker = ManualAttestationClaimChecker()
    no_bytes = checker.verify(rec, image_bytes=None)
    assert no_bytes.passed is False
    assert no_bytes.error_code == IMAGE_CLAIM_ATTESTATION_REQUIRED
    assert "unverifiable bytes" in (no_bytes.reason or "").lower()

    selected, reason = select_primary_product_image(
        (),
        {"product_image_hygiene": [rec.to_dict()]},
    )
    assert selected is None
    assert reason == IMAGE_CLAIM_ATTESTATION_REQUIRED

    # Passing verified raw bytes directly still succeeds when SHA-256 matches.
    with_bytes = checker.verify(rec, image_bytes=clean_png)
    assert with_bytes.passed is True
    assert with_bytes.error_code is None


def _raw_test_rgba_png(
    width: int,
    height: int,
    *,
    bg_rgba: tuple[int, int, int, int] = (0, 0, 0, 0),
    rects: tuple[tuple[int, int, int, int, tuple[int, int, int, int]], ...] = (),
) -> bytes:
    """Minimal pure-Python 8-bit RGBA (color_type=6) PNG builder for test fixtures."""
    buf = bytearray(width * height * 4)
    for idx in range(0, len(buf), 4):
        buf[idx] = bg_rgba[0]
        buf[idx + 1] = bg_rgba[1]
        buf[idx + 2] = bg_rgba[2]
        buf[idx + 3] = bg_rgba[3]
    for rx, ry, rw, rh, (r, g, b, a) in rects:
        for y in range(max(0, ry), min(height, ry + rh)):
            row_start = y * width * 4
            for x in range(max(0, rx), min(width, rx + rw)):
                off = row_start + x * 4
                buf[off] = r
                buf[off + 1] = g
                buf[off + 2] = b
                buf[off + 3] = a

    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(buf[y * stride : (y + 1) * stride])

    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(raw)))
        + _chunk(b"IEND", b"")
    )


def _raw_test_gray_alpha_png(
    width: int,
    height: int,
    *,
    bg_ga: tuple[int, int] = (0, 0),
    rects: tuple[tuple[int, int, int, int, tuple[int, int]], ...] = (),
) -> bytes:
    """Minimal pure-Python 8-bit grayscale+alpha (color_type=4) PNG builder for test fixtures."""
    buf = bytearray(width * height * 2)
    for idx in range(0, len(buf), 2):
        buf[idx] = bg_ga[0]
        buf[idx + 1] = bg_ga[1]
    for rx, ry, rw, rh, (g, a) in rects:
        for y in range(max(0, ry), min(height, ry + rh)):
            row_start = y * width * 2
            for x in range(max(0, rx), min(width, rx + rw)):
                off = row_start + x * 2
                buf[off] = g
                buf[off + 1] = a

    raw = bytearray()
    stride = width * 2
    for y in range(height):
        raw.append(0)
        raw.extend(buf[y * stride : (y + 1) * stride])

    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 4, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(raw)))
        + _chunk(b"IEND", b"")
    )


def test_f1_read_png_rgb_composites_rgba_and_gray_alpha_and_rejects_non_png() -> None:
    """F1 red-light: RGBA & gray+alpha composite onto background_rgb; non-PNG raises IMAGE_FORMAT_UNSUPPORTED."""
    from app.domain.video.asset_hygiene import IMAGE_FORMAT_UNSUPPORTED

    rgba_png = _raw_test_rgba_png(
        80,
        100,
        bg_rgba=(0, 0, 0, 0),
        rects=(
            (25, 25, 30, 50, (40, 120, 200, 255)),
            (10, 10, 4, 4, (0, 0, 0, 128)),
        ),
    )
    w, h, rgb = read_png_rgb(rgba_png)
    assert (w, h) == (80, 100)
    assert _pixel_at(rgb, w, 2, 2) == (255, 255, 255)
    assert _pixel_at(rgb, w, 77, 97) == (255, 255, 255)
    assert _pixel_at(rgb, w, 40, 50) == (40, 120, 200)
    semi = _pixel_at(rgb, w, 11, 11)
    assert all(126 <= c <= 129 for c in semi), f"Unexpected semi-transparent pixel: {semi}"

    # Cleaning RGBA hero onto white 9:16 canvas keeps transparent border white, never black.
    cleaned_bytes, record = clean_product_image_bytes(
        rgba_png,
        grade=AssetHygieneGrade.CLEANABLE_HERO,
        target_aspect=(9, 16),
        pad_rgb=(255, 255, 255),
    )
    cw, ch, crgb = read_png_rgb(cleaned_bytes)
    pad_top = (ch - 100) // 2
    assert _pixel_at(crgb, cw, 2, 2) == (255, 255, 255)
    assert _pixel_at(crgb, cw, 2, pad_top + 2) == (255, 255, 255)
    assert _pixel_at(crgb, cw, 40, pad_top + 50) == (40, 120, 200)
    assert record.seamless_extension is True
    assert record.pad_ratio > 0.0

    # Grayscale + alpha (color_type=4) composited onto default white and custom warm studio bg.
    ga_png = _raw_test_gray_alpha_png(
        40,
        40,
        bg_ga=(0, 0),
        rects=((10, 10, 20, 20, (100, 255)),),
    )
    gw, _gh, grgb_white = read_png_rgb(ga_png)
    assert _pixel_at(grgb_white, gw, 2, 2) == (255, 255, 255)
    assert _pixel_at(grgb_white, gw, 20, 20) == (100, 100, 100)

    _, _, grgb_warm = read_png_rgb(ga_png, background_rgb=(250, 248, 245))
    assert _pixel_at(grgb_warm, gw, 2, 2) == (250, 248, 245)
    assert _pixel_at(grgb_warm, gw, 20, 20) == (100, 100, 100)

    # Non-PNG inputs raise explicit IMAGE_FORMAT_UNSUPPORTED.
    for bad in (b"\xff\xd8\xff\xe0\x00\x10JFIF", b"not-a-png"):
        with pytest.raises(ImageHygieneError) as exc_info:
            read_png_rgb(bad)
        assert exc_info.value.code == IMAGE_FORMAT_UNSUPPORTED


def test_f2_seamless_extension_detection_and_legacy_record_compat() -> None:
    """F2 red-light: border match determines seamless_extension; legacy records default False."""
    # Landscape non-solid photo -> seamless_extension=False, pad_ratio > 0.5
    landscape_png = _raw_test_png(
        160,
        100,
        bg_rgb=(160, 140, 110),
        rects=((0, 0, 80, 100, (120, 118, 96)),),
    )
    _, land_rec = clean_product_image_bytes(
        landscape_png,
        grade=AssetHygieneGrade.CLEANABLE_HERO,
        target_aspect=(9, 16),
        pad_rgb=(245, 242, 236),
    )
    assert land_rec.seamless_extension is False
    assert land_rec.pad_ratio > 0.5

    # White-bg product photo -> seamless_extension=True, 0 < pad_ratio < 0.5
    white_hero = _raw_test_png(
        120,
        150,
        bg_rgb=(248, 248, 248),
        rects=((30, 30, 60, 90, (110, 140, 125)),),
    )
    _, white_rec = clean_product_image_bytes(
        white_hero,
        grade=AssetHygieneGrade.CLEANABLE_HERO,
        target_aspect=(9, 16),
        pad_rgb=(250, 248, 245),
    )
    assert white_rec.seamless_extension is True
    assert 0.0 < white_rec.pad_ratio < 0.5

    # Transparent RGBA product photo -> seamless_extension=True
    rgba_hero = _raw_test_rgba_png(
        120,
        150,
        bg_rgba=(0, 0, 0, 0),
        rects=((30, 30, 60, 90, (110, 140, 125, 255)),),
    )
    _, rgba_rec = clean_product_image_bytes(
        rgba_hero,
        grade=AssetHygieneGrade.CLEANABLE_HERO,
        target_aspect=(9, 16),
        pad_rgb=(255, 255, 255),
    )
    assert rgba_rec.seamless_extension is True
    assert rgba_rec.pad_ratio > 0.0

    # Native 9:16 photo with textured edges (no padding required) -> pad_ratio == 0.0, seamless_extension=True
    native_9x16 = _raw_test_png(90, 160, bg_rgb=(40, 80, 120))
    _, native_rec = clean_product_image_bytes(
        native_9x16,
        grade=AssetHygieneGrade.CLEAN_RAW,
        target_aspect=(9, 16),
        pad_rgb=(255, 255, 255),
    )
    assert native_rec.pad_ratio == 0.0
    assert native_rec.seamless_extension is True

    # to_dict / from_mapping round-trip + attest preservation
    as_dict = land_rec.to_dict()
    assert as_dict["seamless_extension"] is False
    assert as_dict["pad_ratio"] == land_rec.pad_ratio
    restored = ProductImageHygieneRecord.from_mapping(white_rec.to_dict())
    assert restored.seamless_extension is True
    assert restored.pad_ratio == white_rec.pad_ratio

    attested = attest_hygiene_record(
        white_rec,
        attested_by="qa-reviewer",
        attested_at="2027-01-02T12:00:00+00:00",
    )
    assert attested.seamless_extension is True
    assert attested.pad_ratio == white_rec.pad_ratio

    # Legacy record missing seamless_extension / pad_ratio defaults to False / 0.0
    legacy = ProductImageHygieneRecord.from_mapping(
        {
            "original_sha256": "a" * 64,
            "cleaned_sha256": "b" * 64,
            "grade": AssetHygieneGrade.CLEANABLE_HERO.value,
        }
    )
    assert legacy.seamless_extension is False
    assert legacy.pad_ratio == 0.0


def test_h1_auto_pad_rgb_samples_border_median_and_eliminates_seam_color_diff() -> None:
    """H1 red-light: pad_rgb='auto' samples 4-edge median after mask/crop and eliminates seam jump."""
    # Cold-white studio background (244, 246, 248) + dark center block.
    cold_png = _raw_test_png(
        120,
        150,
        bg_rgb=(244, 246, 248),
        rects=((30, 30, 60, 90, (40, 50, 60)),),
    )
    cleaned_auto, rec_auto = clean_product_image_bytes(
        cold_png,
        grade=AssetHygieneGrade.CLEANABLE_HERO,
        target_aspect=(9, 16),
        pad_rgb="auto",
    )
    assert rec_auto.pad_rgb == [244, 246, 248]
    assert rec_auto.seamless_extension is True

    cw, ch, rgb_auto = read_png_rgb(cleaned_auto)
    pad_top = (ch - 150) // 2
    assert pad_top > 0
    for x in range(cw):
        top_diff = max(
            abs(_pixel_at(rgb_auto, cw, x, pad_top - 1)[c] - _pixel_at(rgb_auto, cw, x, pad_top)[c])
            for c in range(3)
        )
        bot_diff = max(
            abs(
                _pixel_at(rgb_auto, cw, x, pad_top + 149)[c]
                - _pixel_at(rgb_auto, cw, x, pad_top + 150)[c]
            )
            for c in range(3)
        )
        assert top_diff <= 2, f"Top seam diff {top_diff} > 2 at x={x}"
        assert bot_diff <= 2, f"Bottom seam diff {bot_diff} > 2 at x={x}"

    # Same image with hardcoded warm white (250, 248, 245) MUST have seam diff > 2.
    cleaned_warm, rec_warm = clean_product_image_bytes(
        cold_png,
        grade=AssetHygieneGrade.CLEANABLE_HERO,
        target_aspect=(9, 16),
        pad_rgb=(250, 248, 245),
    )
    assert rec_warm.pad_rgb == [250, 248, 245]
    ww, wh, rgb_warm = read_png_rgb(cleaned_warm)
    w_pad_top = (wh - 150) // 2
    warm_top_diffs = [
        max(
            abs(
                _pixel_at(rgb_warm, ww, x, w_pad_top - 1)[c]
                - _pixel_at(rgb_warm, ww, x, w_pad_top)[c]
            )
            for c in range(3)
        )
        for x in range(ww)
    ]
    warm_bot_diffs = [
        max(
            abs(
                _pixel_at(rgb_warm, ww, x, w_pad_top + 149)[c]
                - _pixel_at(rgb_warm, ww, x, w_pad_top + 150)[c]
            )
            for c in range(3)
        )
        for x in range(ww)
    ]
    assert max(warm_top_diffs) > 2
    assert max(warm_bot_diffs) > 2

    # Landscape lifestyle-like image with noisy/heterogeneous edges -> auto still False.
    noisy_landscape = _raw_test_png(
        160,
        100,
        bg_rgb=(40, 60, 80),
        rects=(
            (80, 0, 80, 50, (200, 170, 130)),
            (0, 50, 80, 50, (120, 90, 60)),
            (80, 50, 80, 50, (80, 140, 100)),
        ),
    )
    _, noisy_rec = clean_product_image_bytes(
        noisy_landscape,
        grade=AssetHygieneGrade.CLEANABLE_HERO,
        target_aspect=(9, 16),
        pad_rgb="auto",
    )
    assert isinstance(noisy_rec.pad_rgb, list) and len(noisy_rec.pad_rgb) == 3
    assert noisy_rec.seamless_extension is False

    # RGBA and grayscale+alpha composite onto white BEFORE sampling border median.
    rgba_png = _raw_test_rgba_png(
        120,
        150,
        bg_rgba=(0, 0, 0, 0),
        rects=((30, 30, 60, 90, (40, 50, 60, 255)),),
    )
    _, rgba_rec = clean_product_image_bytes(
        rgba_png,
        grade=AssetHygieneGrade.CLEANABLE_HERO,
        target_aspect=(9, 16),
        pad_rgb="auto",
    )
    assert rgba_rec.pad_rgb == [255, 255, 255]
    assert rgba_rec.seamless_extension is True

    ga_png = _raw_test_gray_alpha_png(
        120,
        150,
        bg_ga=(0, 0),
        rects=((30, 30, 60, 90, (90, 255)),),
    )
    _, ga_rec = clean_product_image_bytes(
        ga_png,
        grade=AssetHygieneGrade.CLEANABLE_HERO,
        target_aspect=(9, 16),
        pad_rgb="auto",
    )
    assert ga_rec.pad_rgb == [255, 255, 255]
    assert ga_rec.seamless_extension is True

    # Mask and crop MUST execute BEFORE border sampling.
    masked_cropped_png = _raw_test_png(
        120,
        150,
        bg_rgb=(244, 246, 248),
        rects=(
            (30, 25, 60, 60, (40, 50, 60)),
            (80, 0, 40, 20, (220, 30, 30)),
            (0, 110, 120, 40, (20, 40, 200)),
        ),
    )
    _, mc_rec = clean_product_image_bytes(
        masked_cropped_png,
        grade=AssetHygieneGrade.CLEANABLE_HERO,
        crop_rect=CropRect(x=0, y=0, width=120, height=110),
        mask_rects=(MaskRect(x=80, y=0, width=40, height=20, fill_rgb=(244, 246, 248)),),
        target_aspect=(9, 16),
        pad_rgb="auto",
    )
    assert mc_rec.pad_rgb == [244, 246, 248]
    assert mc_rec.seamless_extension is True

    # to_dict / from_mapping / attest_hygiene_record preserve pad_rgb; legacy records default None.
    assert rec_auto.to_dict()["pad_rgb"] == [244, 246, 248]
    restored = ProductImageHygieneRecord.from_mapping(rec_auto.to_dict())
    assert restored.pad_rgb == [244, 246, 248]
    attested = attest_hygiene_record(
        rec_auto,
        attested_by="qa",
        attested_at="2027-01-02T12:00:00+00:00",
    )
    assert attested.pad_rgb == [244, 246, 248]

    legacy_no_pad = ProductImageHygieneRecord.from_mapping(
        {
            "original_sha256": "a" * 64,
            "cleaned_sha256": "b" * 64,
            "grade": AssetHygieneGrade.CLEANABLE_HERO.value,
        }
    )
    assert legacy_no_pad.pad_rgb is None

    # Invalid string raises ValueError.
    with pytest.raises(ValueError, match="auto"):
        clean_product_image_bytes(
            cold_png,
            grade=AssetHygieneGrade.CLEANABLE_HERO,
            pad_rgb="bogus",  # type: ignore[arg-type]
        )
