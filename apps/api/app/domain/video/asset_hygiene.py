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
from typing import Any, Protocol

IMAGE_CLAIM_ATTESTATION_REQUIRED = "IMAGE_CLAIM_ATTESTATION_REQUIRED"
IMAGE_CONTAINS_UNCONFIRMED_CLAIM = "IMAGE_CONTAINS_UNCONFIRMED_CLAIM"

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


def read_png_rgb(data: bytes) -> tuple[int, int, bytearray]:
    """Read an 8-bit non-interlaced RGB/RGBA PNG using stdlib only (filters 0-4)."""
    if not data.startswith(_PNG_SIGNATURE):
        raise ImageHygieneError(IMAGE_CLAIM_ATTESTATION_REQUIRED, "Input bytes are not a valid PNG.")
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
            raise ImageHygieneError(IMAGE_CLAIM_ATTESTATION_REQUIRED, "Truncated PNG chunk.")
        payload = data[chunk_start:chunk_end]
        pos = chunk_end + 4
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(
                ">IIBBBBB", payload
            )
        elif ctype == b"IDAT":
            idat_parts.append(payload)
        elif ctype == b"IEND":
            break
    if width <= 0 or height <= 0 or bit_depth != 8 or interlace != 0:
        raise ImageHygieneError(
            IMAGE_CLAIM_ATTESTATION_REQUIRED,
            f"Unsupported PNG format (size={width}x{height}, depth={bit_depth}, interlace={interlace}).",
        )
    if color_type == 2:
        bpp = 3
    elif color_type == 6:
        bpp = 4
    else:
        raise ImageHygieneError(
            IMAGE_CLAIM_ATTESTATION_REQUIRED,
            f"Unsupported PNG color type {color_type}; expected 8-bit RGB (2) or RGBA (6).",
        )
    raw = zlib.decompress(b"".join(idat_parts))
    stride = width * bpp
    expected_len = height * (1 + stride)
    if len(raw) != expected_len:
        raise ImageHygieneError(IMAGE_CLAIM_ATTESTATION_REQUIRED, "Corrupt PNG scanline length.")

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
                raise ImageHygieneError(IMAGE_CLAIM_ATTESTATION_REQUIRED, f"Unsupported PNG filter {filt}.")
            recon[row_dst + i] = val

    if bpp == 3:
        return width, height, recon

    rgb = bytearray(width * height * 3)
    for idx in range(width * height):
        rgb[idx * 3] = recon[idx * 4]
        rgb[idx * 3 + 1] = recon[idx * 4 + 1]
        rgb[idx * 3 + 2] = recon[idx * 4 + 2]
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


def clean_product_image_bytes(
    raw_bytes: bytes,
    *,
    grade: AssetHygieneGrade,
    crop_rect: CropRect | None = None,
    mask_rects: Sequence[MaskRect] = (),
    target_aspect: tuple[int, int] | None = (9, 16),
    pad_rgb: tuple[int, int, int] = (250, 248, 245),
    cleaned_image_url: str | None = None,
) -> tuple[bytes, ProductImageHygieneRecord]:
    """Deterministically mask, crop, and aspect-pad a product PNG without altering product body pixels."""
    if grade is AssetHygieneGrade.REJECT_INFOGRAPHIC:
        raise ImageHygieneError(
            IMAGE_CONTAINS_UNCONFIRMED_CLAIM,
            "REJECT_INFOGRAPHIC images cannot be cleaned or passed to video generation.",
        )
    original_sha = hashlib.sha256(raw_bytes).hexdigest()
    orig_w, orig_h, rgb = read_png_rgb(raw_bytes)

    applied_masks = tuple(mask_rects)
    for mask in applied_masks:
        _apply_mask_rect(rgb, orig_w, orig_h, mask)

    cur_w, cur_h = orig_w, orig_h
    if crop_rect is not None:
        cur_w, cur_h, rgb = _apply_crop_rect(rgb, cur_w, cur_h, crop_rect)

    extended_ratio: str | None = None
    if target_aspect is not None:
        cur_w, cur_h, rgb = _extend_to_aspect_ratio(rgb, cur_w, cur_h, target_aspect, pad_rgb)
        extended_ratio = f"{target_aspect[0]}:{target_aspect[1]}"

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
    )
    return cleaned_bytes, record
