"""Deterministic product image hygiene gate, pure-Python PNG transforms, and claim-attestation port (W6-I2)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
import struct
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from statistics import median
from typing import Any, Literal, Protocol

IMAGE_CLAIM_ATTESTATION_REQUIRED = "IMAGE_CLAIM_ATTESTATION_REQUIRED"
IMAGE_CONTAINS_UNCONFIRMED_CLAIM = "IMAGE_CONTAINS_UNCONFIRMED_CLAIM"
IMAGE_FORMAT_UNSUPPORTED = "IMAGE_FORMAT_UNSUPPORTED"

# Seamless 9:16 border-matching thresholds (calibrated against Momcozy real refs + synthetic fixtures):
# - kp_1.png (RGBA -> white pad): mean_diff=0.0, match_ratio=1.000
# - m5_1.jpg (cropped studio white -> warm pad): mean_diff=5.07, match_ratio=0.956
# - kp_2.jpg (cropped landscape kitchen -> warm pad): mean_diff=121.15, match_ratio=0.000
SEAMLESS_BORDER_PIXEL_MAX_DIFF = 25
SEAMLESS_BORDER_MEAN_MAX_DIFF = 20.0
SEAMLESS_BORDER_MIN_MATCH_RATIO = 0.85

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_HIGH_TEXT_COVERAGE_REJECT_THRESHOLD = 0.35


class AssetHygieneGrade(StrEnum):
    CLEAN_RAW = "CLEAN_RAW"
    CLEANABLE_HERO = "CLEANABLE_HERO"
    REJECT_INFOGRAPHIC = "REJECT_INFOGRAPHIC"


class ImageHygieneError(ValueError):
    """Raised when a product image violates deterministic hygiene or attestation rules."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class CropRect:
    x: int
    y: int
    width: int
    height: int

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> CropRect:
        return cls(
            x=int(raw["x"]),
            y=int(raw["y"]),
            width=int(raw["width"]),
            height=int(raw["height"]),
        )


@dataclass(frozen=True, slots=True)
class MaskRect:
    x: int
    y: int
    width: int
    height: int
    fill_rgb: tuple[int, int, int] = (255, 255, 255)

    def to_dict(self) -> dict[str, Any]:
        return {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "fill_rgb": list(self.fill_rgb),
        }

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> MaskRect:
        fill_raw = raw.get("fill_rgb", (255, 255, 255))
        fill = (int(fill_raw[0]), int(fill_raw[1]), int(fill_raw[2]))
        return cls(
            x=int(raw["x"]),
            y=int(raw["y"]),
            width=int(raw["width"]),
            height=int(raw["height"]),
            fill_rgb=fill,
        )


@dataclass(frozen=True, slots=True)
class ImageAssetMetadata:
    width: int
    height: int
    filename: str = ""
    source_url: str | None = None
    has_product_hero: bool = True
    badge_regions: tuple[MaskRect, ...] = ()
    text_regions: tuple[CropRect, ...] = ()
    is_infographic: bool = False
    is_collage: bool = False
    is_chart: bool = False
    is_xray_render: bool = False
    text_coverage_ratio: float = 0.0
    detected_claim_texts: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ProductImageHygieneRecord:
    original_sha256: str
    cleaned_sha256: str
    grade: AssetHygieneGrade
    cleaned_image_url: str | None = None
    crop_rect: CropRect | None = None
    mask_rects: tuple[MaskRect, ...] = ()
    original_size: tuple[int, int] | None = None
    cleaned_size: tuple[int, int] | None = None
    extended_aspect_ratio: str | None = None
    claim_free_attested_by: str | None = None
    claim_free_attested_at: str | None = None
    rejection_reason: str | None = None
    seamless_extension: bool = False
    pad_ratio: float = 0.0
    pad_rgb: list[int] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "original_sha256": self.original_sha256,
            "cleaned_sha256": self.cleaned_sha256,
            "grade": self.grade.value,
            "cleaned_image_url": self.cleaned_image_url,
            "crop_rect": self.crop_rect.to_dict() if self.crop_rect is not None else None,
            "mask_rects": [m.to_dict() for m in self.mask_rects],
            "original_size": list(self.original_size) if self.original_size is not None else None,
            "cleaned_size": list(self.cleaned_size) if self.cleaned_size is not None else None,
            "extended_aspect_ratio": self.extended_aspect_ratio,
            "claim_free_attested_by": self.claim_free_attested_by,
            "claim_free_attested_at": self.claim_free_attested_at,
            "rejection_reason": self.rejection_reason,
            "seamless_extension": self.seamless_extension,
            "pad_ratio": self.pad_ratio,
            "pad_rgb": list(self.pad_rgb) if self.pad_rgb is not None else None,
        }
        return payload

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> ProductImageHygieneRecord:
        raw_grade = str(raw.get("grade") or "").strip().upper()
        try:
            grade = AssetHygieneGrade(raw_grade)
        except ValueError as exc:
            raise ImageHygieneError(
                IMAGE_CLAIM_ATTESTATION_REQUIRED,
                f"Unknown product image hygiene grade: {raw.get('grade')!r}.",
            ) from exc
        raw_crop = raw.get("crop_rect")
        crop = CropRect.from_mapping(raw_crop) if isinstance(raw_crop, Mapping) else None
        raw_masks = raw.get("mask_rects") or ()
        masks = tuple(
            MaskRect.from_mapping(item) for item in raw_masks if isinstance(item, Mapping)
        )
        orig_size_raw = raw.get("original_size")
        clean_size_raw = raw.get("cleaned_size")
        orig_size = (
            (int(orig_size_raw[0]), int(orig_size_raw[1]))
            if isinstance(orig_size_raw, (list, tuple)) and len(orig_size_raw) == 2
            else None
        )
        clean_size = (
            (int(clean_size_raw[0]), int(clean_size_raw[1]))
            if isinstance(clean_size_raw, (list, tuple)) and len(clean_size_raw) == 2
            else None
        )
        attested_by = raw.get("claim_free_attested_by")
        attested_at = raw.get("claim_free_attested_at")
        cleaned_url = raw.get("cleaned_image_url")
        rejection_reason = raw.get("rejection_reason")
        ext_ratio = raw.get("extended_aspect_ratio")
        raw_seamless = raw.get("seamless_extension")
        seamless_extension = raw_seamless if isinstance(raw_seamless, bool) else False
        raw_pad = raw.get("pad_ratio")
        pad_ratio = (
            float(raw_pad)
            if isinstance(raw_pad, (int, float)) and not isinstance(raw_pad, bool)
            else 0.0
        )
        raw_pad_rgb = raw.get("pad_rgb")
        pad_rgb: list[int] | None = (
            [int(raw_pad_rgb[0]), int(raw_pad_rgb[1]), int(raw_pad_rgb[2])]
            if (
                isinstance(raw_pad_rgb, (list, tuple))
                and len(raw_pad_rgb) == 3
                and all(
                    isinstance(c, int) and not isinstance(c, bool) and 0 <= c <= 255
                    for c in raw_pad_rgb
                )
            )
            else None
        )
        return cls(
            original_sha256=str(raw.get("original_sha256") or "").strip().lower(),
            cleaned_sha256=str(raw.get("cleaned_sha256") or "").strip().lower(),
            grade=grade,
            cleaned_image_url=str(cleaned_url).strip() if isinstance(cleaned_url, str) and cleaned_url.strip() else None,
            crop_rect=crop,
            mask_rects=masks,
            original_size=orig_size,
            cleaned_size=clean_size,
            extended_aspect_ratio=str(ext_ratio).strip() if isinstance(ext_ratio, str) and ext_ratio.strip() else None,
            claim_free_attested_by=str(attested_by).strip() if isinstance(attested_by, str) and attested_by.strip() else None,
            claim_free_attested_at=str(attested_at).strip() if isinstance(attested_at, str) and attested_at.strip() else None,
            rejection_reason=str(rejection_reason).strip() if isinstance(rejection_reason, str) and rejection_reason.strip() else None,
            seamless_extension=seamless_extension,
            pad_ratio=pad_ratio,
            pad_rgb=pad_rgb,
        )


@dataclass(frozen=True, slots=True)
class ImageClaimCheckResult:
    passed: bool
    error_code: str | None = None
    reason: str | None = None
    checker: str = "manual_attestation"


class ProductImageClaimChecker(Protocol):
    """Port for secondary claim verification before a product image enters a video model."""

    def verify(
        self,
        record: ProductImageHygieneRecord,
        *,
        image_bytes: bytes | None = None,
    ) -> ImageClaimCheckResult: ...


def _is_valid_iso8601(value: str | None) -> bool:
    if not value or not value.strip():
        return False
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return False
    return parsed.tzinfo is not None


def decode_image_data_uri(uri: str) -> bytes | None:
    """Decode a base64 data:image/* URI to raw bytes, or return None if not a valid data URI."""
    cleaned = uri.strip()
    if not cleaned.startswith("data:image/") or ";base64," not in cleaned:
        return None
    _header, b64_payload = cleaned.split(";base64,", 1)
    try:
        return base64.b64decode(b64_payload, validate=True)
    except (binascii.Error, ValueError):
        return None


class ManualAttestationClaimChecker:
    """Default zero-dependency, fail-closed claim checker backed by human review attestation."""

    name = "manual_attestation"

    def verify(
        self,
        record: ProductImageHygieneRecord,
        *,
        image_bytes: bytes | None = None,
    ) -> ImageClaimCheckResult:
        if record.grade is AssetHygieneGrade.REJECT_INFOGRAPHIC:
            return ImageClaimCheckResult(
                passed=False,
                error_code=IMAGE_CONTAINS_UNCONFIRMED_CLAIM,
                reason=record.rejection_reason or "Image classified as REJECT_INFOGRAPHIC.",
                checker=self.name,
            )
        if not record.claim_free_attested_by:
            return ImageClaimCheckResult(
                passed=False,
                error_code=IMAGE_CLAIM_ATTESTATION_REQUIRED,
                reason="Missing claim_free_attested_by reviewer sign-off.",
                checker=self.name,
            )
        if not _is_valid_iso8601(record.claim_free_attested_at):
            return ImageClaimCheckResult(
                passed=False,
                error_code=IMAGE_CLAIM_ATTESTATION_REQUIRED,
                reason="Missing or invalid ISO-8601 claim_free_attested_at timestamp.",
                checker=self.name,
            )
        if not _SHA256_RE.match(record.cleaned_sha256):
            return ImageClaimCheckResult(
                passed=False,
                error_code=IMAGE_CLAIM_ATTESTATION_REQUIRED,
                reason="Missing or invalid 64-hex cleaned_sha256 digest.",
                checker=self.name,
            )
        actual_bytes = image_bytes
        if actual_bytes is None and record.cleaned_image_url and record.cleaned_image_url.startswith("data:image/"):
            actual_bytes = decode_image_data_uri(record.cleaned_image_url)
            if actual_bytes is None:
                return ImageClaimCheckResult(
                    passed=False,
                    error_code=IMAGE_CLAIM_ATTESTATION_REQUIRED,
                    reason="Unable to decode cleaned_image_url data URI for SHA-256 verification.",
                    checker=self.name,
                )
        if actual_bytes is None:
            return ImageClaimCheckResult(
                passed=False,
                error_code=IMAGE_CLAIM_ATTESTATION_REQUIRED,
                reason=(
                    "Cannot verify cleaned_sha256: unverifiable bytes "
                    "(provide raw image_bytes or a base64 data:image/* cleaned_image_url)."
                ),
                checker=self.name,
            )
        actual_sha = hashlib.sha256(actual_bytes).hexdigest()
        if actual_sha != record.cleaned_sha256:
            return ImageClaimCheckResult(
                passed=False,
                error_code=IMAGE_CLAIM_ATTESTATION_REQUIRED,
                reason=(
                    f"cleaned_sha256 mismatch (recorded={record.cleaned_sha256[:12]}..., "
                    f"actual={actual_sha[:12]}...)."
                ),
                checker=self.name,
            )
        return ImageClaimCheckResult(passed=True, checker=self.name)


def classify_product_image(meta: ImageAssetMetadata) -> tuple[AssetHygieneGrade, str | None]:
    """Deterministically grade a product image as CLEAN_RAW, CLEANABLE_HERO, or REJECT_INFOGRAPHIC."""
    if not meta.has_product_hero:
        return AssetHygieneGrade.REJECT_INFOGRAPHIC, "missing_product_hero"
    if meta.is_chart:
        return AssetHygieneGrade.REJECT_INFOGRAPHIC, "comparison_chart_infographic"
    if meta.is_collage:
        return AssetHygieneGrade.REJECT_INFOGRAPHIC, "multi_panel_collage"
    if meta.is_xray_render:
        return AssetHygieneGrade.REJECT_INFOGRAPHIC, "xray_or_cutaway_render"
    if meta.is_infographic:
        return AssetHygieneGrade.REJECT_INFOGRAPHIC, "infographic_layout"
    if meta.text_coverage_ratio >= _HIGH_TEXT_COVERAGE_REJECT_THRESHOLD:
        return (
            AssetHygieneGrade.REJECT_INFOGRAPHIC,
            f"text_coverage_exceeds_threshold({meta.text_coverage_ratio:.2f})",
        )
    if meta.badge_regions or meta.text_regions or meta.detected_claim_texts or meta.text_coverage_ratio > 0.0:
        return AssetHygieneGrade.CLEANABLE_HERO, "requires_deterministic_clean_and_attestation"
    return AssetHygieneGrade.CLEAN_RAW, None


def attest_hygiene_record(
    record: ProductImageHygieneRecord,
    *,
    attested_by: str,
    attested_at: str | None = None,
) -> ProductImageHygieneRecord:
    """Attach human claim-free attestation metadata to a non-rejected hygiene record."""
    if record.grade is AssetHygieneGrade.REJECT_INFOGRAPHIC:
        raise ImageHygieneError(
            IMAGE_CONTAINS_UNCONFIRMED_CLAIM,
            "Cannot attest a REJECT_INFOGRAPHIC image for video input.",
        )
    reviewer = attested_by.strip()
    if not reviewer:
        raise ImageHygieneError(
            IMAGE_CLAIM_ATTESTATION_REQUIRED,
            "claim_free_attested_by must not be blank.",
        )
    ts = attested_at.strip() if attested_at else datetime.now(UTC).isoformat()
    if not _is_valid_iso8601(ts):
        raise ImageHygieneError(
            IMAGE_CLAIM_ATTESTATION_REQUIRED,
            f"claim_free_attested_at must be a timezone-aware ISO-8601 timestamp: {ts!r}.",
        )
    return ProductImageHygieneRecord(
        original_sha256=record.original_sha256,
        cleaned_sha256=record.cleaned_sha256,
        grade=record.grade,
        cleaned_image_url=record.cleaned_image_url,
        crop_rect=record.crop_rect,
        mask_rects=record.mask_rects,
        original_size=record.original_size,
        cleaned_size=record.cleaned_size,
        extended_aspect_ratio=record.extended_aspect_ratio,
        claim_free_attested_by=reviewer,
        claim_free_attested_at=ts,
        rejection_reason=record.rejection_reason,
        seamless_extension=record.seamless_extension,
        pad_ratio=record.pad_ratio,
        pad_rgb=list(record.pad_rgb) if record.pad_rgb is not None else None,
    )


def enforce_product_image_hygiene(
    record: ProductImageHygieneRecord,
    *,
    image_bytes: bytes | None = None,
    checker: ProductImageClaimChecker | None = None,
) -> ImageClaimCheckResult:
    """Run the configured claim checker (default: ManualAttestationClaimChecker)."""
    active_checker = checker if checker is not None else ManualAttestationClaimChecker()
    return active_checker.verify(record, image_bytes=image_bytes)


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def read_png_rgb(
    data: bytes,
    *,
    background_rgb: tuple[int, int, int] = (255, 255, 255),
) -> tuple[int, int, bytearray]:
    """Read an 8-bit non-interlaced PNG (color_type 0/2/4/6) using stdlib only (filters 0-4).

    Alpha-bearing formats (RGBA=6, grayscale+alpha=4) are composited over ``background_rgb``.
    Non-PNG or unsupported PNG payloads raise ``ImageHygieneError(IMAGE_FORMAT_UNSUPPORTED, ...)``.
    """
    if not data.startswith(_PNG_SIGNATURE):
        raise ImageHygieneError(IMAGE_FORMAT_UNSUPPORTED, "Input bytes are not a valid PNG.")
    pos = len(_PNG_SIGNATURE)
    width = 0
    height = 0
    bit_depth = 0
    color_type = 0
    interlace = 0
    idat_parts: list[bytes] = []
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk_start = pos + 8
        chunk_end = chunk_start + length
        if chunk_end + 4 > len(data):
            raise ImageHygieneError(IMAGE_FORMAT_UNSUPPORTED, "Truncated PNG chunk.")
        payload = data[chunk_start:chunk_end]
        pos = chunk_end + 4
        if ctype == b"IHDR":
            if len(payload) != 13:
                raise ImageHygieneError(IMAGE_FORMAT_UNSUPPORTED, "Invalid PNG IHDR length.")
            width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(
                ">IIBBBBB", payload
            )
        elif ctype == b"IDAT":
            idat_parts.append(payload)
        elif ctype == b"IEND":
            break
    if width <= 0 or height <= 0 or bit_depth != 8 or interlace != 0:
        raise ImageHygieneError(
            IMAGE_FORMAT_UNSUPPORTED,
            f"Unsupported PNG format (size={width}x{height}, depth={bit_depth}, interlace={interlace}).",
        )
    bpp_by_color_type = {0: 1, 2: 3, 4: 2, 6: 4}
    bpp = bpp_by_color_type.get(color_type)
    if bpp is None:
        raise ImageHygieneError(
            IMAGE_FORMAT_UNSUPPORTED,
            f"Unsupported PNG color type {color_type}; expected 8-bit gray (0), RGB (2), gray+alpha (4), or RGBA (6).",
        )
    try:
        raw = zlib.decompress(b"".join(idat_parts))
    except zlib.error as exc:
        raise ImageHygieneError(IMAGE_FORMAT_UNSUPPORTED, f"Corrupt PNG deflate stream: {exc}.") from exc
    stride = width * bpp
    expected_len = height * (1 + stride)
    if len(raw) != expected_len:
        raise ImageHygieneError(IMAGE_FORMAT_UNSUPPORTED, "Corrupt PNG scanline length.")

    recon = bytearray(height * stride)
    for y in range(height):
        filt = raw[y * (1 + stride)]
        row_src = raw[y * (1 + stride) + 1 : (y + 1) * (1 + stride)]
        row_dst = y * stride
        prev_dst = (y - 1) * stride
        for i in range(stride):
            x_val = row_src[i]
            left = recon[row_dst + i - bpp] if i >= bpp else 0
            up = recon[prev_dst + i] if y > 0 else 0
            up_left = recon[prev_dst + i - bpp] if (y > 0 and i >= bpp) else 0
            if filt == 0:
                val = x_val
            elif filt == 1:
                val = (x_val + left) & 0xFF
            elif filt == 2:
                val = (x_val + up) & 0xFF
            elif filt == 3:
                val = (x_val + ((left + up) >> 1)) & 0xFF
            elif filt == 4:
                val = (x_val + _paeth_predictor(left, up, up_left)) & 0xFF
            else:
                raise ImageHygieneError(IMAGE_FORMAT_UNSUPPORTED, f"Unsupported PNG filter {filt}.")
            recon[row_dst + i] = val

    if color_type == 2:
        return width, height, recon

    bg_r, bg_g, bg_b = background_rgb
    pixel_count = width * height
    rgb = bytearray(pixel_count * 3)
    if color_type == 0:
        for idx in range(pixel_count):
            g = recon[idx]
            dst = idx * 3
            rgb[dst] = g
            rgb[dst + 1] = g
            rgb[dst + 2] = g
        return width, height, rgb

    if color_type == 4:
        for idx in range(pixel_count):
            gray = recon[idx * 2]
            alpha = recon[idx * 2 + 1]
            dst = idx * 3
            if alpha == 255:
                rgb[dst] = gray
                rgb[dst + 1] = gray
                rgb[dst + 2] = gray
            elif alpha == 0:
                rgb[dst] = bg_r
                rgb[dst + 1] = bg_g
                rgb[dst + 2] = bg_b
            else:
                inv_a = 255 - alpha
                rgb[dst] = (gray * alpha + bg_r * inv_a + 127) // 255
                rgb[dst + 1] = (gray * alpha + bg_g * inv_a + 127) // 255
                rgb[dst + 2] = (gray * alpha + bg_b * inv_a + 127) // 255
        return width, height, rgb

    # color_type == 6 (RGBA)
    for idx in range(pixel_count):
        src = idx * 4
        alpha = recon[src + 3]
        dst = idx * 3
        if alpha == 255:
            rgb[dst] = recon[src]
            rgb[dst + 1] = recon[src + 1]
            rgb[dst + 2] = recon[src + 2]
        elif alpha == 0:
            rgb[dst] = bg_r
            rgb[dst + 1] = bg_g
            rgb[dst + 2] = bg_b
        else:
            inv_a = 255 - alpha
            rgb[dst] = (recon[src] * alpha + bg_r * inv_a + 127) // 255
            rgb[dst + 1] = (recon[src + 1] * alpha + bg_g * inv_a + 127) // 255
            rgb[dst + 2] = (recon[src + 2] * alpha + bg_b * inv_a + 127) // 255
    return width, height, rgb


def write_png_rgb(width: int, height: int, rgb: bytes | bytearray) -> bytes:
    """Write an 8-bit RGB PNG using stdlib only."""
    if len(rgb) != width * height * 3:
        raise ValueError("RGB buffer length does not match width * height * 3.")
    stride = width * 3
    raw = bytearray(height * (1 + stride))
    for y in range(height):
        raw[y * (1 + stride)] = 0
        src_start = y * stride
        dst_start = y * (1 + stride) + 1
        raw[dst_start : dst_start + stride] = rgb[src_start : src_start + stride]

    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    return _PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def make_synthetic_png(
    width: int,
    height: int,
    *,
    bg_rgb: tuple[int, int, int] = (255, 255, 255),
    rects: Sequence[tuple[int, int, int, int, tuple[int, int, int]]] = (),
) -> bytes:
    """Generate a deterministic synthetic PNG placeholder (zero external copyrighted media)."""
    buf = bytearray(width * height * 3)
    buf[0::3] = bytes([bg_rgb[0]]) * (width * height)
    buf[1::3] = bytes([bg_rgb[1]]) * (width * height)
    buf[2::3] = bytes([bg_rgb[2]]) * (width * height)
    for rx, ry, rw, rh, (r, g, b) in rects:
        x0 = max(0, rx)
        x1 = min(width, rx + rw)
        span = x1 - x0
        if span <= 0:
            continue
        row_bytes = bytes((r, g, b)) * span
        for y in range(max(0, ry), min(height, ry + rh)):
            start = (y * width + x0) * 3
            buf[start : start + span * 3] = row_bytes
    return write_png_rgb(width, height, buf)


def _apply_mask_rect(rgb: bytearray, width: int, height: int, mask: MaskRect) -> None:
    x0 = max(0, mask.x)
    y0 = max(0, mask.y)
    x1 = min(width, mask.x + mask.width)
    y1 = min(height, mask.y + mask.height)
    span = x1 - x0
    if span <= 0 or y1 <= y0:
        return
    fill_row = bytes(mask.fill_rgb) * span
    for y in range(y0, y1):
        start = (y * width + x0) * 3
        rgb[start : start + span * 3] = fill_row


def _apply_crop_rect(rgb: bytearray, width: int, height: int, crop: CropRect) -> tuple[int, int, bytearray]:
    if crop.x < 0 or crop.y < 0 or crop.width <= 0 or crop.height <= 0:
        raise ImageHygieneError(IMAGE_CLAIM_ATTESTATION_REQUIRED, f"Invalid crop_rect: {crop}.")
    if crop.x + crop.width > width or crop.y + crop.height > height:
        raise ImageHygieneError(
            IMAGE_CLAIM_ATTESTATION_REQUIRED,
            f"crop_rect {crop} exceeds image bounds {width}x{height}.",
        )
    out = bytearray(crop.width * crop.height * 3)
    src_stride = width * 3
    dst_stride = crop.width * 3
    for row in range(crop.height):
        src_start = (crop.y + row) * src_stride + crop.x * 3
        dst_start = row * dst_stride
        out[dst_start : dst_start + dst_stride] = rgb[src_start : src_start + dst_stride]
    return crop.width, crop.height, out


def _extend_to_aspect_ratio(
    rgb: bytearray,
    width: int,
    height: int,
    target_aspect: tuple[int, int],
    pad_rgb: tuple[int, int, int],
) -> tuple[int, int, bytearray]:
    aw, ah = target_aspect
    if aw <= 0 or ah <= 0:
        raise ValueError("target_aspect values must be positive integers.")
    current_ratio = width / height
    desired_ratio = aw / ah
    if abs(current_ratio - desired_ratio) <= 0.005:
        return width, height, rgb
    if current_ratio > desired_ratio:
        new_w = width
        new_h = max(height, round(width * ah / aw))
    else:
        new_h = height
        new_w = max(width, round(height * aw / ah))
    out = bytearray(new_w * new_h * 3)
    out[0::3] = bytes([pad_rgb[0]]) * (new_w * new_h)
    out[1::3] = bytes([pad_rgb[1]]) * (new_w * new_h)
    out[2::3] = bytes([pad_rgb[2]]) * (new_w * new_h)
    offset_x = (new_w - width) // 2
    offset_y = (new_h - height) // 2
    src_stride = width * 3
    dst_stride = new_w * 3
    for y in range(height):
        src_start = y * src_stride
        dst_start = (offset_y + y) * dst_stride + offset_x * 3
        out[dst_start : dst_start + src_stride] = rgb[src_start : src_start + src_stride]
    return new_w, new_h, out


def _sample_border_median_rgb(
    rgb: bytearray,
    width: int,
    height: int,
) -> tuple[int, int, int]:
    """Sample all unique pixels along the 4 image borders and return per-channel median RGB."""
    if width <= 0 or height <= 0:
        return (255, 255, 255)
    rs: list[int] = []
    gs: list[int] = []
    bs: list[int] = []

    def _collect(x: int, y: int) -> None:
        off = (y * width + x) * 3
        rs.append(rgb[off])
        gs.append(rgb[off + 1])
        bs.append(rgb[off + 2])

    for x in range(width):
        _collect(x, 0)
        if height > 1:
            _collect(x, height - 1)
    for y in range(1, height - 1):
        _collect(0, y)
        if width > 1:
            _collect(width - 1, y)

    if not rs:
        return (255, 255, 255)
    return (
        max(0, min(255, round(median(rs)))),
        max(0, min(255, round(median(gs)))),
        max(0, min(255, round(median(bs)))),
    )


def _is_border_seamless(
    rgb: bytearray,
    width: int,
    height: int,
    pad_rgb: tuple[int, int, int],
) -> bool:
    """Return True when all 4 edges of the unpadded image blend smoothly into ``pad_rgb``."""
    if width <= 0 or height <= 0:
        return False
    pr, pg, pb = pad_rgb
    total_delta = 0
    match_count = 0
    count = 0

    def _accumulate(x: int, y: int) -> None:
        nonlocal total_delta, match_count, count
        off = (y * width + x) * 3
        dr = abs(rgb[off] - pr)
        dg = abs(rgb[off + 1] - pg)
        db = abs(rgb[off + 2] - pb)
        delta = max(dr, dg, db)
        total_delta += delta
        if delta <= SEAMLESS_BORDER_PIXEL_MAX_DIFF:
            match_count += 1
        count += 1

    for x in range(width):
        _accumulate(x, 0)
        if height > 1:
            _accumulate(x, height - 1)
    for y in range(1, height - 1):
        _accumulate(0, y)
        if width > 1:
            _accumulate(width - 1, y)

    if count == 0:
        return False
    mean_diff = total_delta / count
    match_ratio = match_count / count
    return (mean_diff <= SEAMLESS_BORDER_MEAN_MAX_DIFF) and (
        match_ratio >= SEAMLESS_BORDER_MIN_MATCH_RATIO
    )


def clean_product_image_bytes(
    raw_bytes: bytes,
    *,
    grade: AssetHygieneGrade,
    crop_rect: CropRect | None = None,
    mask_rects: Sequence[MaskRect] = (),
    target_aspect: tuple[int, int] | None = (9, 16),
    pad_rgb: tuple[int, int, int] | Literal["auto"] = (250, 248, 245),
    cleaned_image_url: str | None = None,
) -> tuple[bytes, ProductImageHygieneRecord]:
    """Deterministically mask, crop, and aspect-pad a product PNG without altering product body pixels.

    When ``pad_rgb="auto"``, RGBA/grayscale+alpha inputs are first composited onto white,
    masks and crop are applied, and the padding color is taken as the per-channel median
    of all pixels along the 4 edges of the post-crop image.
    """
    if grade is AssetHygieneGrade.REJECT_INFOGRAPHIC:
        raise ImageHygieneError(
            IMAGE_CONTAINS_UNCONFIRMED_CLAIM,
            "REJECT_INFOGRAPHIC images cannot be cleaned or passed to video generation.",
        )
    is_auto_pad = False
    if isinstance(pad_rgb, str):
        if pad_rgb.strip().lower() != "auto":
            raise ValueError(
                f"Unsupported pad_rgb string {pad_rgb!r}; expected 'auto' or an RGB 3-tuple."
            )
        is_auto_pad = True
        decode_bg = (255, 255, 255)
    else:
        decode_bg = (int(pad_rgb[0]), int(pad_rgb[1]), int(pad_rgb[2]))

    original_sha = hashlib.sha256(raw_bytes).hexdigest()
    orig_w, orig_h, rgb = read_png_rgb(raw_bytes, background_rgb=decode_bg)

    applied_masks = tuple(mask_rects)
    for mask in applied_masks:
        _apply_mask_rect(rgb, orig_w, orig_h, mask)

    cur_w, cur_h = orig_w, orig_h
    if crop_rect is not None:
        cur_w, cur_h, rgb = _apply_crop_rect(rgb, cur_w, cur_h, crop_rect)

    resolved_pad_rgb = (
        _sample_border_median_rgb(rgb, cur_w, cur_h) if is_auto_pad else decode_bg
    )

    extended_ratio: str | None = None
    pad_ratio = 0.0
    seamless_extension = False
    if target_aspect is not None:
        pre_w, pre_h = cur_w, cur_h
        new_w, new_h, padded_rgb = _extend_to_aspect_ratio(
            rgb, cur_w, cur_h, target_aspect, resolved_pad_rgb
        )
        if new_w == pre_w and new_h == pre_h:
            pad_ratio = 0.0
            seamless_extension = True
        else:
            pad_ratio = round(1.0 - (pre_w * pre_h) / (new_w * new_h), 4)
            seamless_extension = _is_border_seamless(rgb, pre_w, pre_h, resolved_pad_rgb)
        cur_w, cur_h, rgb = new_w, new_h, padded_rgb
        extended_ratio = f"{target_aspect[0]}:{target_aspect[1]}"
    else:
        pad_ratio = 0.0
        seamless_extension = abs((cur_w / cur_h) - (9 / 16)) <= 0.005

    cleaned_bytes = write_png_rgb(cur_w, cur_h, rgb)
    cleaned_sha = hashlib.sha256(cleaned_bytes).hexdigest()
    record = ProductImageHygieneRecord(
        original_sha256=original_sha,
        cleaned_sha256=cleaned_sha,
        grade=grade,
        cleaned_image_url=cleaned_image_url,
        crop_rect=crop_rect,
        mask_rects=applied_masks,
        original_size=(orig_w, orig_h),
        cleaned_size=(cur_w, cur_h),
        extended_aspect_ratio=extended_ratio,
        seamless_extension=seamless_extension,
        pad_ratio=pad_ratio,
        pad_rgb=list(resolved_pad_rgb),
    )
    return cleaned_bytes, record
