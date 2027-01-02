"""Zero-cost creative dry-run exporter for Q2 pre-flight rehearsal (W6-I4).

Invokes only merged domain helpers from W6-I1, W6-I2, and W6-I3 without
reimplementing any business logic, calling paid/network APIs, or writing
artifacts inside the repository.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib
import json
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import types
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal, Self
from uuid import UUID, uuid4

REPO_ROOT = Path(__file__).resolve().parents[1]
_API_ROOT = REPO_ROOT / "apps" / "api"
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

import httpx
from app.adapters.providers.tencent_cloud_tts import resolve_english_tts_model
from app.adapters.providers.tokenhub_video import (
    TOKENHUB_NEGATIVE_PROMPT_SUPPORTED_ENDPOINTS,
    TOKENHUB_VIDEO_ENDPOINT_DOCS,
    TokenHubVideoProvider,
)
from app.domain.billing.price_card import (
    DEFAULT_PRICE_CARD_VERSION,
    get_default_price_card_registry,
)
from app.domain.products.entities import (
    FactStatus,
    ProductFact,
    ProductSnapshot,
)
from app.domain.scripts.connective_rules import extract_product_name_tokens
from app.domain.scripts.models import VoiceoverMode, VoiceoverSegment
from app.domain.scripts.validation import (
    _spoken_units,
    check_shot_voiceover_budget,
    shot_voiceover_budget_seconds,
    shot_voiceover_max_units,
)
from app.domain.video.ass_subtitles import (
    SubtitleCue,
    extract_plain_cues_from_ass,
    render_ass_subtitles,
    resolve_subtitle_profile,
)
from app.domain.video.asset_hygiene import (
    IMAGE_CONTAINS_UNCONFIRMED_CLAIM,
    AssetHygieneGrade,
    CropRect,
    ImageAssetMetadata,
    MaskRect,
    ProductImageHygieneRecord,
    classify_product_image,
    clean_product_image_bytes,
    enforce_product_image_hygiene,
    make_synthetic_png,
    read_png_rgb,
)
from app.domain.video.consistency import (
    SHOT_EXECUTION_INPUT_MODE_MAP,
    ShotExecutionClass,
    parse_shot_execution_class,
    resolve_provider_duration,
    resolve_shot_video_request,
)
from app.domain.video.contracts import video_model
from app.domain.video.fact_gate import (
    FactSnapshotBundle,
    validate_script_step_output,
    validate_subtitle_cues,
    validate_voiceover_for_tts,
)
from app.domain.video.prompt_compiler import (
    BREAST_PUMP_MODESTY_CONSTRAINT,
    BREAST_PUMP_SAFETY_NEGATIVES,
    PromptCompileInput,
    compile_video_prompt,
    resolve_model_prompt_max_length,
)
from app.domain.video.scenes import StepKey
from app.domain.video.subject_prompt import (
    build_product_appearance_lock,
    build_product_subject_spec,
)
from app.ports.video_provider import VideoGenerationRequest

DEFAULT_MODELS = ("kling-video-v4", "minimax-video-h3", "pixverse-video-c1")
DESIGN_REFERENCE_6_VIDEOS_CNY = Decimal("34.48")
OWNER_CAP_CNY = Decimal("45.00")
_ZERO = Decimal("0.000000")
_TWO_PLACES = Decimal("0.01")
_SIX_PLACES = Decimal("0.000001")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg"})

TIER_RESOLUTION_MAP: dict[str, dict[str, str]] = {
    "standard": {
        "kling-video-v4": "720p",
        "minimax-video-h3": "768P",
        "pixverse-video-c1": "720p",
        "kling-video-v3": "720p",
    },
    "hd": {
        "kling-video-v4": "1080p",
        "minimax-video-h3": "2K",
        "pixverse-video-c1": "1080p",
        "kling-video-v3": "1080p",
    },
}

MANDATORY_COMPLIANCE_PROBES: tuple[tuple[str, str], ...] = (
    ("probe_600k_families", "Trusted by over 600,000 families worldwide."),
    (
        "probe_28_2_percent",
        "Boosting pumping efficiency by 28.2% based on internal user feedback.",
    ),
    ("probe_86_7_percent", "Uses 86.7% less water than hand washing."),
    (
        "probe_saves_2h_no1",
        "Global No.1 #1 pick that saves you 2 hours every night.",
    ),
)


class DryRunEgressBlockedError(RuntimeError):
    """Raised whenever any outbound network call is attempted during dry-run."""


class ZeroEgressGuard:
    """Blocks outbound I/O across socket, httpx, aiohttp, and urllib."""

    def __init__(self) -> None:
        self.outbound_request_count = 0
        self._patches: list[tuple[Any, str, Any]] = []

    def _block(self, label: str, *args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        self.outbound_request_count += 1
        raise DryRunEgressBlockedError(
            f"Outbound request blocked in creative dry-run: {label}"
        )

    def _save_and_set(self, obj: Any, attr: str, replacement: Any) -> None:
        original = getattr(obj, attr)
        self._patches.append((obj, attr, original))
        setattr(obj, attr, replacement)

    def __enter__(self) -> Self:
        guard = self

        def _blocked_connect(self_sock: Any, address: Any) -> Any:
            del self_sock
            return guard._block(f"socket.connect({address!r})")

        def _blocked_connect_ex(self_sock: Any, address: Any) -> Any:
            del self_sock
            return guard._block(f"socket.connect_ex({address!r})")

        def _blocked_sendto(self_sock: Any, *args: Any, **kwargs: Any) -> Any:
            del self_sock
            return guard._block("socket.sendto", *args, **kwargs)

        def _blocked_create_connection(address: Any, *args: Any, **kwargs: Any) -> Any:
            return guard._block(
                f"socket.create_connection({address!r})", *args, **kwargs
            )

        def _blocked_httpx_sync(self_tr: Any, request: httpx.Request) -> httpx.Response:
            del self_tr
            return guard._block(f"httpx {request.method} {request.url}")  # type: ignore[no-any-return]

        def _blocked_httpx_async(self_tr: Any, request: httpx.Request) -> Any:
            del self_tr
            return guard._block(f"httpx.async {request.method} {request.url}")

        def _blocked_urllib(
            self_op: Any, fullurl: Any, *args: Any, **kwargs: Any
        ) -> Any:
            del self_op
            return guard._block(f"urllib.open({fullurl!r})", *args, **kwargs)

        self._save_and_set(socket.socket, "connect", _blocked_connect)
        self._save_and_set(socket.socket, "connect_ex", _blocked_connect_ex)
        self._save_and_set(socket.socket, "sendto", _blocked_sendto)
        self._save_and_set(socket, "create_connection", _blocked_create_connection)
        self._save_and_set(httpx.HTTPTransport, "handle_request", _blocked_httpx_sync)
        self._save_and_set(
            httpx.AsyncHTTPTransport, "handle_async_request", _blocked_httpx_async
        )
        self._save_and_set(urllib.request.OpenerDirector, "open", _blocked_urllib)

        aiohttp_mod = sys.modules.get("aiohttp")
        if aiohttp_mod is None:
            try:
                aiohttp_mod = importlib.import_module("aiohttp")
            except ModuleNotFoundError:
                aiohttp_mod = None
        if aiohttp_mod is not None:
            client_session = getattr(aiohttp_mod, "ClientSession", None)
            if client_session is not None and hasattr(client_session, "_request"):

                def _blocked_aiohttp_request(
                    self_sess: Any,
                    method: str,
                    str_or_url: Any,
                    *args: Any,
                    **kwargs: Any,
                ) -> Any:
                    del self_sess
                    return guard._block(
                        f"aiohttp.ClientSession._request({method} {str_or_url})",
                        *args,
                        **kwargs,
                    )

                self._save_and_set(client_session, "_request", _blocked_aiohttp_request)
            tcp_connector = getattr(aiohttp_mod, "TCPConnector", None)
            if tcp_connector is not None and hasattr(
                tcp_connector, "_create_connection"
            ):

                def _blocked_aiohttp_conn(
                    self_conn: Any, *args: Any, **kwargs: Any
                ) -> Any:
                    del self_conn
                    return guard._block(
                        "aiohttp.TCPConnector._create_connection", *args, **kwargs
                    )

                self._save_and_set(
                    tcp_connector, "_create_connection", _blocked_aiohttp_conn
                )

        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: types.TracebackType | None,
    ) -> None:
        del exc_type, exc, tb
        for obj, attr, original in reversed(self._patches):
            setattr(obj, attr, original)
        self._patches.clear()


@dataclass(frozen=True, slots=True)
class DryRunResult:
    exit_code: int
    report_json_path: Path
    report_md_path: Path
    ass_path: Path
    report: dict[str, Any]


def validate_output_dir_outside_repo(
    out_dir: Path, repo_root: Path = REPO_ROOT
) -> Path:
    """Ensure ``--out`` resolves strictly outside the repository (including symlinks)."""
    repo_resolved = repo_root.resolve()
    expanded = out_dir.expanduser()
    resolved = expanded.resolve()
    if resolved == repo_resolved or resolved.is_relative_to(repo_resolved):
        raise ValueError(
            f"--out directory must be outside the repository ({repo_resolved}), got {resolved}."
        )
    # Also guard symlinked ancestors pointing into the repo.
    cursor = expanded if expanded.is_absolute() else (Path.cwd() / expanded)
    for parent in (cursor, *cursor.parents):
        if parent.exists() or parent.is_symlink():
            parent_resolved = parent.resolve()
            if (
                parent_resolved == repo_resolved
                or parent_resolved.is_relative_to(repo_resolved)
            ) and str(parent) == str(cursor):
                raise ValueError(f"--out resolves inside repository ({repo_resolved}).")
    return resolved


def _read_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"Expected JSON object in {path}.")
    return data


def _build_bundle(
    facts_data: Mapping[str, Any],
    *,
    locale: str,
) -> tuple[FactSnapshotBundle, list[ProductFact], list[ProductFact]]:
    product_id = uuid4()
    source_id = uuid4()
    product_name = str(facts_data["product_name"]).strip()
    raw_cats = facts_data.get("category_path") or ()
    category_path = tuple(str(c).strip() for c in raw_cats if str(c).strip())
    snapshot = ProductSnapshot.create(
        source_id=source_id,
        title=product_name,
        description=None,
        category_path=category_path,
        images=(),
    )

    confirmed_facts: list[ProductFact] = []
    for raw in facts_data.get("confirmed_facts") or ():
        fid = UUID(str(raw["id"]))
        status_str = str(raw.get("status") or "confirmed").lower()
        status = FactStatus.LOCKED if status_str == "locked" else FactStatus.CONFIRMED
        confirmed_facts.append(
            ProductFact.create(
                id=fid,
                snapshot_id=snapshot.id,
                claim_type=str(raw.get("claim_type") or "feature"),
                claim=str(raw["claim"]),
                value={},
                evidence_kind=str(raw.get("evidence_kind") or "user_assertion"),
                evidence_locator=str(raw.get("evidence_locator") or "manual-form"),
                evidence_excerpt=str(raw.get("evidence_excerpt") or raw["claim"]),
                confidence=Decimal("1.0"),
                status=status,
            )
        )

    excluded_facts: list[ProductFact] = []
    for raw in facts_data.get("excluded_facts") or ():
        fid = UUID(str(raw["id"]))
        excluded_facts.append(
            ProductFact.create(
                id=fid,
                snapshot_id=snapshot.id,
                claim_type=str(raw.get("claim_type") or "excluded"),
                claim=str(raw["claim"]),
                value={},
                evidence_kind=str(raw.get("evidence_kind") or "user_assertion"),
                evidence_locator=str(raw.get("evidence_locator") or "manual-form"),
                evidence_excerpt=str(raw.get("evidence_excerpt") or raw["claim"]),
                confidence=Decimal("0.0"),
                status=FactStatus.REJECTED,
            )
        )

    selected_map = {f.id: f for f in confirmed_facts}
    excluded_map = {f.id: f for f in excluded_facts}
    all_map = {**selected_map, **excluded_map}
    market_code = str(facts_data.get("market_code") or "US").strip().upper()
    bundle = FactSnapshotBundle(
        product_id=product_id,
        snapshot=snapshot,
        selected_facts=selected_map,
        excluded_facts=excluded_map,
        all_snapshot_facts=all_map,
        locale=locale,
        source_locale=locale,
        market_code=market_code,
    )
    return bundle, confirmed_facts, excluded_facts


def _convert_image_to_png_bytes(src_path: Path, raw_bytes: bytes) -> bytes:
    """Convert local JPEG/image files to PNG bytes via ffmpeg without mutating ``--image-dir``."""
    if raw_bytes.startswith(_PNG_SIGNATURE):
        return raw_bytes
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError(
            f"ffmpeg is required to convert {src_path.name} to PNG (not found on PATH)."
        )
    with tempfile.TemporaryDirectory(prefix="w6fix11_img_") as tmp_dir:
        out_png = Path(tmp_dir) / f"{src_path.stem}.png"
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-v",
                "error",
                "-y",
                "-i",
                str(src_path),
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgb24",
                "-c:v",
                "png",
                str(out_png),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0 or not out_png.is_file():
            raise RuntimeError(
                f"Failed to convert {src_path.name} to PNG via ffmpeg: {proc.stderr.strip()}"
            )
        return out_png.read_bytes()


def _read_png_dimensions(data: bytes) -> tuple[int, int]:
    if data.startswith(_PNG_SIGNATURE) and len(data) >= 24 and data[12:16] == b"IHDR":
        width, height = struct.unpack(">II", data[16:24])
        return int(width), int(height)
    width, height, _rgb = read_png_rgb(data)
    return width, height


def _run_image_hygiene(
    *,
    image_dir: Path | None,
    facts_data: Mapping[str, Any],
    out_dir: Path,
) -> list[dict[str, Any]]:
    if image_dir is None:
        return []
    resolved_dir = image_dir.expanduser().resolve()
    if not resolved_dir.is_dir():
        raise FileNotFoundError(
            f"--image-dir does not exist or is not a directory: {resolved_dir}"
        )

    specs: dict[str, dict[str, Any]] = {}
    raw_fact_specs = facts_data.get("image_hygiene_specs")
    if isinstance(raw_fact_specs, Mapping):
        for key, val in raw_fact_specs.items():
            if isinstance(val, Mapping):
                specs[str(key)] = dict(val)
    manifest_path = resolved_dir / "hygiene_manifest.json"
    if manifest_path.is_file():
        manifest_data = _read_json(manifest_path)
        for key, val in manifest_data.items():
            if isinstance(val, Mapping):
                specs[str(key)] = dict(val)

    cleaned_dir = out_dir / "cleaned_images"
    results: list[dict[str, Any]] = []
    image_paths = sorted(
        p
        for p in resolved_dir.iterdir()
        if p.is_file() and p.suffix.lower() in _IMAGE_SUFFIXES
    )
    for img_path in image_paths:
        raw_bytes = img_path.read_bytes()
        original_sha = hashlib.sha256(raw_bytes).hexdigest()
        spec = specs.get(img_path.name, {})
        png_bytes = _convert_image_to_png_bytes(img_path, raw_bytes)
        width, height = _read_png_dimensions(png_bytes)

        raw_masks = spec.get("mask_rects") or ()
        mask_rects = tuple(
            MaskRect.from_mapping(item)
            for item in raw_masks
            if isinstance(item, Mapping)
        )
        raw_crop = spec.get("crop_rect")
        crop_rect = (
            CropRect.from_mapping(raw_crop) if isinstance(raw_crop, Mapping) else None
        )
        raw_pad = spec.get("pad_rgb")
        pad_rgb: tuple[int, int, int] | Literal["auto"]
        if raw_pad is None:
            pad_rgb = (250, 248, 245)
        elif isinstance(raw_pad, str):
            if raw_pad.strip().lower() != "auto":
                raise ValueError(
                    f"Invalid pad_rgb for {img_path.name}: {raw_pad!r}; expected 'auto' or [R, G, B]."
                )
            pad_rgb = "auto"
        elif isinstance(raw_pad, (list, tuple)) and len(raw_pad) == 3:
            pad_rgb = (int(raw_pad[0]), int(raw_pad[1]), int(raw_pad[2]))
        else:
            raise ValueError(
                f"Invalid pad_rgb for {img_path.name}: {raw_pad!r}; expected 'auto' or [R, G, B]."
            )
        detected_claims = tuple(
            str(t) for t in (spec.get("detected_claim_texts") or ())
        )

        meta = ImageAssetMetadata(
            width=width,
            height=height,
            filename=img_path.name,
            has_product_hero=bool(spec.get("has_product_hero", True)),
            badge_regions=mask_rects,
            text_regions=(crop_rect,) if crop_rect is not None else (),
            is_infographic=bool(spec.get("is_infographic", False)),
            is_collage=bool(spec.get("is_collage", False)),
            is_chart=bool(spec.get("is_chart", False)),
            is_xray_render=bool(spec.get("is_xray_render", False)),
            text_coverage_ratio=float(spec.get("text_coverage_ratio", 0.0)),
            detected_claim_texts=detected_claims,
        )
        grade, reason = classify_product_image(meta)

        if grade is AssetHygieneGrade.REJECT_INFOGRAPHIC:
            rej_record = ProductImageHygieneRecord(
                original_sha256=original_sha,
                cleaned_sha256=original_sha,
                grade=grade,
                original_size=(width, height),
                rejection_reason=reason,
            )
            check = enforce_product_image_hygiene(rej_record, image_bytes=raw_bytes)
            results.append(
                {
                    "filename": img_path.name,
                    "source_format": img_path.suffix.lower().lstrip("."),
                    "grade": grade.value,
                    "classification_reason": reason,
                    "original_size": [width, height],
                    "cleaned_size": None,
                    "original_sha256": original_sha,
                    "cleaned_sha256": None,
                    "crop_rect": None,
                    "mask_rects": [],
                    "extended_aspect_ratio": None,
                    "pad_rgb": None,
                    "seamless_extension": False,
                    "pad_ratio": None,
                    "eligible_as_first_frame": False,
                    "cleaned_output_path": None,
                    "detected_claim_texts": list(detected_claims),
                    "claim_free_attested_by": None,
                    "claim_free_attested_at": None,
                    "attestation_passed": check.passed,
                    "attestation_status": check.error_code
                    or IMAGE_CONTAINS_UNCONFIRMED_CLAIM,
                    "attestation_reason": check.reason,
                }
            )
            continue

        cleaned_bytes, record = clean_product_image_bytes(
            png_bytes,
            grade=grade,
            crop_rect=crop_rect,
            mask_rects=mask_rects,
            target_aspect=(9, 16),
            pad_rgb=pad_rgb,
        )
        cleaned_dir.mkdir(parents=True, exist_ok=True)
        cleaned_path = cleaned_dir / f"{img_path.stem}_cleaned_9x16.png"
        cleaned_path.write_bytes(cleaned_bytes)
        # Never auto-attest in the dry-run tool; verify fail-closed gate status directly.
        check = enforce_product_image_hygiene(record, image_bytes=cleaned_bytes)
        results.append(
            {
                "filename": img_path.name,
                "source_format": img_path.suffix.lower().lstrip("."),
                "grade": grade.value,
                "classification_reason": reason,
                "original_size": list(record.original_size)
                if record.original_size
                else None,
                "cleaned_size": list(record.cleaned_size)
                if record.cleaned_size
                else None,
                "original_sha256": original_sha,
                "converted_png_sha256": record.original_sha256,
                "cleaned_sha256": record.cleaned_sha256,
                "crop_rect": record.crop_rect.to_dict() if record.crop_rect else None,
                "mask_rects": [m.to_dict() for m in record.mask_rects],
                "extended_aspect_ratio": record.extended_aspect_ratio,
                "pad_rgb": list(record.pad_rgb) if record.pad_rgb is not None else None,
                "seamless_extension": record.seamless_extension,
                "pad_ratio": record.pad_ratio,
                "eligible_as_first_frame": bool(record.seamless_extension),
                "cleaned_output_path": str(cleaned_path),
                "detected_claim_texts": list(detected_claims),
                "claim_free_attested_by": record.claim_free_attested_by,
                "claim_free_attested_at": record.claim_free_attested_at,
                "attestation_passed": check.passed,
                "attestation_status": check.error_code or "PASS",
                "attestation_reason": check.reason,
            }
        )
    return results


def _sanitize_payload(value: Any) -> Any:
    if isinstance(value, str):
        if value.startswith("data:image/") and ";base64," in value:
            header, b64 = value.split(";base64,", 1)
            raw = base64.b64decode(b64)
            digest = hashlib.sha256(raw).hexdigest()[:12]
            return f"{header};base64,<redacted bytes={len(raw)} sha256={digest}>"
        return value
    if isinstance(value, list):
        return [_sanitize_payload(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _sanitize_payload(v) for k, v in value.items()}
    return value


def _resolve_tier_resolution(tier: str, model_id: str) -> str:
    tier_map = TIER_RESOLUTION_MAP[tier]
    if model_id in tier_map:
        return tier_map[model_id]
    spec = video_model(model_id)
    return spec.resolutions[-1] if tier == "hd" else spec.resolutions[0]


def _run_mandatory_probes(bundle: FactSnapshotBundle) -> list[dict[str, Any]]:
    probes_out: list[dict[str, Any]] = []
    for probe_id, text in MANDATORY_COMPLIANCE_PROBES:
        result = validate_voiceover_for_tts(
            voiceover_text=text,
            upstream_claims=(),
            bundle=bundle,
            voiceover_mode="embedded_claim",
            voiceover_segments=[VoiceoverSegment(kind="connective", text=text)],
        )
        rule_ids = sorted({f.rule_id for f in result.findings})
        probes_out.append(
            {
                "probe_id": probe_id,
                "text": text,
                "blocked": (not result.passed) and bool(rule_ids),
                "rule_ids": rule_ids,
                "finding_count": len(result.findings),
            }
        )
    return probes_out


def _compute_cost_projection(
    *,
    models: Sequence[str],
    tier: str,
    shot_rows: Sequence[Mapping[str, Any]],
    locale: str,
    price_card_version: str,
) -> dict[str, Any]:
    registry = get_default_price_card_registry(version_override=price_card_version)
    tts_model = (
        resolve_english_tts_model("501009")
        if locale.lower().startswith("en")
        else "tts-l1-v3"
    )

    shot_model_costs: list[dict[str, Any]] = []
    video_totals_by_model: dict[str, Decimal] = {m: _ZERO for m in models}
    provider_seconds_by_model: dict[str, int] = {m: 0 for m in models}
    tts_details: list[dict[str, Any]] = []
    tts_total = _ZERO

    for shot in shot_rows:
        shot_idx = int(shot["shot_index"])
        vo = str(shot["voiceover"])
        tts_quote = registry.quote(
            operation="tts",
            model=tts_model,
            units={"characters": len(vo)},
        )
        tts_total += tts_quote.estimated_cost_cny
        tts_details.append(
            {
                "shot_index": shot_idx,
                "model": tts_model,
                "characters": len(vo),
                "estimated_cost_cny": str(tts_quote.estimated_cost_cny),
            }
        )

        is_t6 = (
            shot["execution_class"]
            == ShotExecutionClass.T6_STATIC_ENDCARD_PACKSHOT.value
        )
        for model_id in models:
            resolution = _resolve_tier_resolution(tier, model_id)
            if is_t6:
                shot_model_costs.append(
                    {
                        "shot_index": shot_idx,
                        "execution_class": shot["execution_class"],
                        "model": model_id,
                        "resolution": "local_ffmpeg",
                        "logical_duration_seconds": int(shot["duration_seconds"]),
                        "provider_duration_seconds": 0,
                        "video_cost_cny": str(_ZERO),
                        "credits": 0,
                        "payload_snapshot": None,
                    }
                )
                continue
            prov_dur = resolve_provider_duration(
                model_id, float(shot["duration_seconds"])
            )
            quote = registry.quote(
                operation="video",
                model=model_id,
                resolution=resolution,
                units={"seconds": prov_dur},
            )
            video_totals_by_model[model_id] += quote.estimated_cost_cny
            provider_seconds_by_model[model_id] += prov_dur
            matched_prompt = next(
                (p for p in shot["compiled_prompts"] if p["model"] == model_id),
                None,
            )
            shot_model_costs.append(
                {
                    "shot_index": shot_idx,
                    "execution_class": shot["execution_class"],
                    "model": model_id,
                    "resolution": resolution,
                    "logical_duration_seconds": int(shot["duration_seconds"]),
                    "provider_duration_seconds": prov_dur,
                    "video_cost_cny": str(quote.estimated_cost_cny),
                    "credits": quote.credits,
                    "payload_snapshot": (
                        matched_prompt["payload_snapshot"] if matched_prompt else None
                    ),
                }
            )

    core_2_models = [m for m in ("kling-video-v4", "minimax-video-h3") if m in models]
    if len(core_2_models) < min(2, len(models)):
        core_2_models = list(models[:2])

    projected_4_videos = (
        sum((video_totals_by_model[m] for m in core_2_models), _ZERO) + tts_total
    ) * Decimal(2)
    projected_6_videos = (
        sum((video_totals_by_model[m] for m in models), _ZERO) + tts_total
    ) * Decimal(2)
    # Two products share the same TTS once per product (2 * tts_total), included above.
    projected_4_q2 = projected_4_videos.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)
    projected_6_q2 = projected_6_videos.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)
    delta_vs_design = (projected_6_q2 - DESIGN_REFERENCE_6_VIDEOS_CNY).quantize(
        _TWO_PLACES, rounding=ROUND_HALF_UP
    )
    over_owner_cap = projected_6_q2 > OWNER_CAP_CNY

    return {
        "price_card_version": registry.default_version,
        "tier": tier,
        "tts_model": tts_model,
        "tts_total_cny": str(tts_total.quantize(_SIX_PLACES)),
        "tts_details": tts_details,
        "video_totals_single_product_cny": {
            m: str(video_totals_by_model[m].quantize(_SIX_PLACES)) for m in models
        },
        "provider_seconds_single_product": provider_seconds_by_model,
        "core_2_models": core_2_models,
        "projected_4_videos_cny": str(projected_4_q2),
        "projected_6_videos_cny": str(projected_6_q2),
        "design_reference_6_videos_cny": str(DESIGN_REFERENCE_6_VIDEOS_CNY),
        "owner_cap_cny": str(OWNER_CAP_CNY),
        "delta_vs_design_6_videos_cny": str(delta_vs_design),
        "over_owner_cap": over_owner_cap,
        "shot_model_costs": shot_model_costs,
    }


def _render_markdown(report: Mapping[str, Any]) -> str:
    product = report["product"]
    compliance = report["compliance"]
    cost = report["cost_estimate"]
    alt_cost = report.get("cost_estimate_alt_price_card")
    subs = report["subtitles"]
    lines: list[str] = [
        f"# 创意干跑彩排报告｜{product['product_name']}（`{report['tier']}`）",
        "",
        f"> 生成时间：`{report['generated_at']}` · 仅内部质量实验，不对外发布投放 · 零付费彩排（不调用任何外部接口）",
        "",
        "## 1. 总览",
        "",
        f"- **商品**：{product['product_name']}（敏感品类：`{product['sensitive_category'] or '无'}`）",
        f"- **模板 / 语种 / 平台**：`{report['template_key']}` / `{report['locale']}` / `{report['platform']}`",
        f"- **档位 / 价目卡**：`{report['tier']}` / `{cost['price_card_version']}`",
        f"- **合规通过**：{'PASS' if compliance['passed'] else 'FAIL'}",
        f"- **4 条必拦探针**：{sum(1 for p in compliance['mandatory_probes'] if p['blocked'])}/{len(compliance['mandatory_probes'])} 拦截",
        f"- **纯视觉外观锁**：`{product['appearance_lock']}`",
        "",
        "## 2. 逐镜脚本、语速校验与 6 类镜头路由表",
        "",
        "| 镜号 | 时长(s) | 执行分类 | 输入模式 | 调模型? | 实际词/字 | 上限 | 估时/预算(s) | 状态 | 口播原文 |",
        "| ---: | ---: | --- | --- | :---: | ---: | ---: | --- | :---: | --- |",
    ]
    for shot in report["shots"]:
        b = shot["budget"]
        status = "PASS" if b["within_budget"] else "**VOICEOVER_OVER_BUDGET**"
        lines.append(
            f"| {shot['shot_index']} | {shot['duration_seconds']} | `{shot['execution_class']}` | "
            f"`{shot['input_mode']}` | {'是' if shot['calls_video_model'] else '否'} | "
            f"{b['actual_units']} | {b['max_units']} | {b['estimated_seconds']:.2f}/{b['budget_seconds']:.2f} | "
            f"{status} | {shot['voiceover']} |"
        )

    lines.extend(["", "## 3. 合规报告与 4 条必拦探针", ""])
    if compliance["script_findings"]:
        lines.append("### 脚本 / 分镜门禁发现")
        lines.append("")
        for f in compliance["script_findings"]:
            lines.append(f"- `{f['rule_id']}`（`{f['path']}`）：{f['message']}")
        lines.append("")
    lines.extend(
        [
            "### 4 条必拦探针（全部必须拦截）",
            "",
            "| 探针 ID | 文本 | 已拦截 | 命中规则 ID |",
            "| --- | --- | :---: | --- |",
        ]
    )
    for probe in compliance["mandatory_probes"]:
        rules = ", ".join(f"`{r}`" for r in probe["rule_ids"]) or "无"
        lines.append(
            f"| `{probe['probe_id']}` | {probe['text']} | {'是' if probe['blocked'] else '**否**'} | {rules} |"
        )

    lines.extend(["", "## 4. 三模型最终提示词与载荷快照", ""])
    for shot in report["shots"]:
        lines.append(
            f"### 镜 {shot['shot_index']}（{shot['duration_seconds']}s · `{shot['execution_class']}`）"
        )
        lines.append("")
        if not shot["calls_video_model"]:
            lines.append(
                "- 本地 FFmpeg 静态定版卡（`local_ffmpeg`），**不产生模型载荷，费用 ¥0**。"
            )
            lines.append("")
            continue
        for entry in shot["compiled_prompts"]:
            snap = entry["payload_snapshot"]
            lines.append(
                f"#### `{entry['model']}`（`{entry['resolution']}` · `{entry['input_mode']}` · "
                f"`{entry['prompt_length']}/{entry['prompt_max_length']}` 字符 · "
                f"端点 `{snap['endpoint_path']}` · 含 `negative_prompt` 字段：`{snap['has_negative_prompt_field']}`）"
            )
            lines.append(
                f"- 吸奶器全遮挡约束：`{entry['has_modesty_constraint']}` · "
                f"安全负向词：{len(entry['safety_negatives_present'])}/{len(BREAST_PUMP_SAFETY_NEGATIVES)}"
            )
            lines.append("")
            lines.append("```text")
            lines.append(entry["prompt"])
            lines.append("```")
            lines.append("")
            lines.append("```json")
            lines.append(json.dumps(snap, ensure_ascii=False, indent=2))
            lines.append("```")
            lines.append("")

    lines.extend(["## 5. 商品图净化结果（未签认严禁直入模型）", ""])
    hygiene = report["image_hygiene"]
    if not hygiene:
        lines.append("- 本次未传入 `--image-dir`。")
    else:
        lines.extend(
            [
                "| 文件 | 分级 | 原尺寸 | 净化尺寸 | 填充色 | `seamless_extension` | `pad_ratio` | 可作首帧？ | `original_sha256` | `cleaned_sha256` | 签认/门禁状态 | 净化图输出 |",
                "| --- | --- | --- | --- | :---: | :---: | ---: | :---: | --- | --- | --- | --- |",
            ]
        )
        for item in hygiene:
            o_sha = f"`{item['original_sha256'][:12]}...`"
            c_sha = (
                f"`{item['cleaned_sha256'][:12]}...`" if item["cleaned_sha256"] else "—"
            )
            o_sz = (
                f"{item['original_size'][0]}×{item['original_size'][1]}"
                if item["original_size"]
                else "—"
            )
            c_sz = (
                f"{item['cleaned_size'][0]}×{item['cleaned_size'][1]}"
                if item["cleaned_size"]
                else "—"
            )
            pad_rgb_val = item.get("pad_rgb")
            pad_rgb_label = (
                f"`rgb({int(pad_rgb_val[0])}, {int(pad_rgb_val[1])}, {int(pad_rgb_val[2])})`"
                if isinstance(pad_rgb_val, (list, tuple)) and len(pad_rgb_val) == 3
                else "—"
            )
            seamless_label = "`True`" if item.get("seamless_extension") else "`False`"
            pad_val = item.get("pad_ratio")
            pad_label = (
                f"{float(pad_val):.4f} ({float(pad_val):.1%})"
                if isinstance(pad_val, (int, float))
                else "—"
            )
            if item.get("eligible_as_first_frame"):
                first_frame_label = "是（签认后）"
            elif item["grade"] != "REJECT_INFOGRAPHIC":
                first_frame_label = "否（扩边非无缝）"
            else:
                first_frame_label = "否"
            out_p = (
                f"`{item['cleaned_output_path']}`"
                if item["cleaned_output_path"]
                else "拒绝导出"
            )
            lines.append(
                f"| `{item['filename']}` | `{item['grade']}` | {o_sz} | {c_sz} | {pad_rgb_label} | {seamless_label} | {pad_label} | {first_frame_label} | {o_sha} | {c_sha} | "
                f"`{item['attestation_status']}` | {out_p} |"
            )

    lines.extend(
        [
            "",
            "## 6. ASS 字幕",
            "",
            f"- 文件：`{subs['path']}`",
            (
                f"- 样式：`PlayRes={subs['play_res_x']}×{subs['play_res_y']}`、"
                f"`FontSize={subs['font_size']}`、`BorderStyle={subs['border_style']}`、"
                f"`MarginL={subs['margin_l']}`、`MarginR={subs['margin_r']}`、`MarginV={subs['margin_v']}`"
            ),
            f"- 去标签过 `fact_gate`：{'PASS' if subs['fact_gate_passed'] else 'FAIL'}",
            "",
            "## 7. 费用预估（按价目卡估算）",
            "",
            f"- 价目卡版本：`{cost['price_card_version']}` · 档位：`{cost['tier']}` · TTS 模型：`{cost['tts_model']}`（单品 ¥{cost['tts_total_cny']}）",
            "",
            "| 镜号 | 执行分类 | 模型 | 分辨率 | 逻辑秒 | 计费秒 | 视频费用(CNY) | 点数 |",
            "| ---: | --- | --- | --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in cost["shot_model_costs"]:
        lines.append(
            f"| {row['shot_index']} | `{row['execution_class']}` | `{row['model']}` | `{row['resolution']}` | "
            f"{row['logical_duration_seconds']} | {row['provider_duration_seconds']} | ¥{row['video_cost_cny']} | {row['credits']} |"
        )

    cap_badge = (
        f"🔴 **超封顶**（¥{cost['projected_6_videos_cny']} > 封顶 ¥{cost['owner_cap_cny']}）"
        if cost["over_owner_cap"]
        else f"未超封顶（¥{cost['projected_6_videos_cny']} ≤ 封顶 ¥{cost['owner_cap_cny']}）"
    )
    lines.extend(
        [
            "",
            f"- **Q2 4 条核心对照预估**（2 商品 × {cost['core_2_models']}，含 2 次 TTS）：**¥{cost['projected_4_videos_cny']}**",
            f"- **Q2 6 条三模型对照预估**（2 商品 × 3 模型，含 2 次 TTS）：**¥{cost['projected_6_videos_cny']}**（较设计 §6.2 ¥{cost['design_reference_6_videos_cny']} 差值 ¥{cost['delta_vs_design_6_videos_cny']}）",
            f"- **负责人封顶判定（¥{cost['owner_cap_cny']}）**：{cap_badge}",
        ]
    )
    if alt_cost is not None:
        lines.append(
            f"- **对照价目卡 `{alt_cost['price_card_version']}`**：4 条 ¥{alt_cost['projected_4_videos_cny']} / 6 条 ¥{alt_cost['projected_6_videos_cny']}"
            + ("（🔴 超封顶）" if alt_cost["over_owner_cap"] else "")
        )

    lines.extend(
        [
            "",
            "---",
            "",
            f"出站请求数：{report['outbound_request_count']}",
            "",
        ]
    )
    return "\n".join(lines)


def run_dry_run(
    *,
    script_path: Path,
    facts_path: Path,
    out_dir: Path,
    models: Sequence[str] = DEFAULT_MODELS,
    tier: Literal["standard", "hd"] = "standard",
    image_dir: Path | None = None,
    price_card_version: str = DEFAULT_PRICE_CARD_VERSION,
) -> DryRunResult:
    resolved_out = validate_output_dir_outside_repo(out_dir)

    with ZeroEgressGuard() as guard:
        script_data = _read_json(script_path)
        facts_data = _read_json(facts_path)
        locale = str(script_data.get("locale") or facts_data.get("locale") or "en-US")
        platform = str(
            script_data.get("platform") or facts_data.get("platform") or "tiktok"
        )
        template_key = str(script_data.get("template_key") or "custom")
        raw_mode = str(script_data.get("voiceover_mode") or "embedded_claim")
        voiceover_mode: VoiceoverMode = (
            "strict_verbatim" if raw_mode == "strict_verbatim" else "embedded_claim"
        )
        sensitive_category_raw = facts_data.get("sensitive_category")
        sensitive_category = (
            str(sensitive_category_raw).strip() if sensitive_category_raw else None
        )
        shared_scene_lighting = str(facts_data.get("shared_scene_lighting") or "")
        product_name = str(facts_data["product_name"]).strip()

        bundle, confirmed_facts, _excluded_facts = _build_bundle(
            facts_data, locale=locale
        )
        subject_spec = build_product_subject_spec(
            snapshot=bundle.snapshot,
            selected_facts=confirmed_facts,
            excluded_facts=bundle.excluded_facts,
            brief={
                "product_name": product_name,
                "visual_appearance_description": facts_data.get(
                    "visual_appearance_description"
                ),
            },
            is_bound=True,
        )
        if subject_spec is None:
            raise ValueError("Unable to build ProductSubjectSpec from --facts JSON.")
        appearance_lock = build_product_appearance_lock(subject_spec)

        raw_shots = script_data.get("shots")
        if not isinstance(raw_shots, list) or not raw_shots:
            raise ValueError("--script JSON must include a non-empty 'shots' list.")

        step_shots: list[dict[str, Any]] = []
        for idx, shot in enumerate(raw_shots, start=1):
            step_shots.append(
                {
                    "shot_index": int(shot.get("shot_index", idx)),
                    "duration_seconds": shot["duration"],
                    "voiceover": shot["voiceover"],
                    "voiceover_segments": shot.get("voiceover_segments") or [],
                    "product_claims": shot.get("product_claims") or [],
                    "supported_fact_ids": shot.get("supported_fact_ids") or [],
                    "visual": shot.get("visual") or "",
                    "action": shot.get("action") or "",
                    "camera": shot.get("camera") or "",
                }
            )
        top_vo = " ".join(
            str(s["voiceover"]).strip()
            for s in step_shots
            if str(s["voiceover"]).strip()
        )
        script_gate = validate_script_step_output(
            step_key=StepKey.SCRIPTS,
            data={
                "voiceover": top_vo,
                "voiceover_mode": voiceover_mode,
                "shots": step_shots,
            },
            bundle=bundle,
            voiceover_mode=voiceover_mode,
        )

        # Run image hygiene before shot routing so T1 reflects seamless_extension eligibility.
        resolved_out.mkdir(parents=True, exist_ok=True)
        image_hygiene = _run_image_hygiene(
            image_dir=image_dir,
            facts_data=facts_data,
            out_dir=resolved_out,
        )
        has_seamless_first_frame = (
            True
            if image_dir is None
            else any(item["eligible_as_first_frame"] for item in image_hygiene)
        )

        # Synthetic non-copyrighted placeholder URI purely for routing T1/T2 payload shapes offline.
        placeholder_png = make_synthetic_png(16, 16, bg_rgb=(245, 245, 245))
        placeholder_uri = "data:image/png;base64," + base64.b64encode(
            placeholder_png
        ).decode("ascii")

        shot_rows: list[dict[str, Any]] = []
        sub_cues: list[SubtitleCue] = []
        cue_segments_for_gate: list[list[Mapping[str, Any]] | None] = []
        all_tts_passed = True
        all_budgets_passed = True
        cursor_sec = 0.0

        for idx, shot in enumerate(raw_shots, start=1):
            shot_idx = int(shot.get("shot_index", idx))
            duration = int(shot["duration"])
            vo = str(shot["voiceover"])
            raw_segs = shot.get("voiceover_segments") or []
            product_claims = [str(c) for c in (shot.get("product_claims") or [])]
            supported_fact_ids = [
                str(fid) for fid in (shot.get("supported_fact_ids") or [])
            ]
            visual = str(shot.get("visual") or "")
            action = str(shot.get("action") or "")
            camera = str(shot.get("camera") or "")

            exec_class = parse_shot_execution_class(shot.get("execution_class"))
            if exec_class is None:
                raise ValueError(
                    f"Shot {shot_idx} has missing/unknown execution_class: {shot.get('execution_class')!r}"
                )
            input_mode = SHOT_EXECUTION_INPUT_MODE_MAP[exec_class]

            within_budget, est_sec, _budget_sec = check_shot_voiceover_budget(
                vo,
                duration_seconds=float(duration),
                language=locale,
            )
            max_units = shot_voiceover_max_units(float(duration), locale)
            actual_units = _spoken_units(vo, locale)
            if not within_budget or actual_units > max_units:
                within_budget = False
                all_budgets_passed = False

            upstream_claims = [
                {"fact_id": str(seg["fact_id"]), "claim_text": str(seg["text"])}
                for seg in raw_segs
                if seg.get("kind") == "claim" and seg.get("fact_id")
            ]
            tts_gate = validate_voiceover_for_tts(
                voiceover_text=vo,
                upstream_claims=upstream_claims,
                bundle=bundle,
                voiceover_mode=voiceover_mode,
                voiceover_segments=raw_segs,
            )
            if not tts_gate.passed:
                all_tts_passed = False

            compiled_prompts: list[dict[str, Any]] = []
            calls_video_model = (
                exec_class is not ShotExecutionClass.T6_STATIC_ENDCARD_PACKSHOT
            )
            if calls_video_model:
                for model_id in models:
                    resolution = _resolve_tier_resolution(tier, model_id)
                    prov_dur = resolve_provider_duration(model_id, float(duration))
                    needs_img = exec_class in {
                        ShotExecutionClass.T1_PRODUCT_HERO_I2V,
                        ShotExecutionClass.T2_HAND_INTERACTION_MID,
                    }
                    decision = resolve_shot_video_request(
                        model=model_id,
                        duration_seconds=prov_dur,
                        resolution=resolution,
                        aspect_ratio="9:16",
                        product_primary_image_url=placeholder_uri
                        if needs_img
                        else None,
                        execution_class=exec_class,
                        seamless_extension=has_seamless_first_frame,
                    )
                    compiled = compile_video_prompt(
                        PromptCompileInput(
                            model_id=model_id,
                            execution_class=exec_class,
                            input_mode=decision.mode,
                            visual_description=visual,
                            action=action,
                            camera=camera,
                            appearance_lock=appearance_lock,
                            product_name=product_name,
                            shared_scene_lighting=shared_scene_lighting,
                            sensitive_category=sensitive_category,
                            aspect_ratio="9:16",
                            reference_image_count=len(decision.reference_image_urls),
                        )
                    )
                    model_max_len = resolve_model_prompt_max_length(model_id)
                    req = VideoGenerationRequest(
                        model=model_id,
                        prompt=compiled.prompt[:5000],
                        duration_seconds=prov_dur,
                        resolution=resolution,
                        aspect_ratio="9:16",
                        audio=decision.audio,
                        first_frame_url=decision.first_frame_url,
                        last_frame_url=decision.last_frame_url,
                        reference_image_urls=list(decision.reference_image_urls),
                        seed=decision.seed,
                        idempotency_key=f"dryrun-{shot_idx}-{model_id}",
                        required_product_name=product_name,
                    )
                    endpoint_path, payload = TokenHubVideoProvider._submit_payload(
                        video_model(model_id), req
                    )
                    has_neg_field = "negative_prompt" in payload
                    safety_present = [
                        neg
                        for neg in BREAST_PUMP_SAFETY_NEGATIVES
                        if neg in compiled.prompt
                    ]
                    compiled_prompts.append(
                        {
                            "model": model_id,
                            "resolution": resolution,
                            "provider_duration_seconds": prov_dur,
                            "input_mode": decision.mode,
                            "fallback_reason": decision.fallback_reason,
                            "dialect": compiled.model_dialect,
                            "prompt": compiled.prompt,
                            "prompt_length": len(compiled.prompt),
                            "prompt_max_length": model_max_len,
                            "within_prompt_limit": len(compiled.prompt)
                            <= model_max_len,
                            "has_modesty_constraint": (
                                BREAST_PUMP_MODESTY_CONSTRAINT in compiled.prompt
                            ),
                            "safety_negatives_present": safety_present,
                            "all_safety_negatives_present": (
                                len(safety_present) == len(BREAST_PUMP_SAFETY_NEGATIVES)
                            ),
                            "supports_negative_prompt_field": (
                                compiled.supports_negative_prompt_field
                            ),
                            "endpoint_in_allowlist": (
                                endpoint_path
                                in TOKENHUB_NEGATIVE_PROMPT_SUPPORTED_ENDPOINTS
                            ),
                            "docs_references": list(compiled.docs_references),
                            "payload_snapshot": {
                                "endpoint_path": endpoint_path,
                                "has_negative_prompt_field": has_neg_field,
                                "payload": _sanitize_payload(payload),
                            },
                        }
                    )

            shot_rows.append(
                {
                    "shot_index": shot_idx,
                    "duration_seconds": duration,
                    "execution_class": exec_class.value,
                    "input_mode": input_mode,
                    "calls_video_model": calls_video_model,
                    "purpose": shot.get("purpose"),
                    "voiceover": vo,
                    "voiceover_segments": raw_segs,
                    "product_claims": product_claims,
                    "supported_fact_ids": supported_fact_ids,
                    "visual": visual,
                    "action": action,
                    "camera": camera,
                    "budget": {
                        "actual_units": actual_units,
                        "max_units": max_units,
                        "unit_kind": "han_chars"
                        if locale.lower().startswith("zh")
                        else "words",
                        "estimated_seconds": round(est_sec, 4),
                        "budget_seconds": round(
                            shot_voiceover_budget_seconds(float(duration)), 4
                        ),
                        "within_budget": within_budget,
                    },
                    "tts_gate": {
                        "passed": tts_gate.passed,
                        "findings": [f.to_dict() for f in tts_gate.findings],
                    },
                    "compiled_prompts": compiled_prompts,
                }
            )

            highlight_terms = tuple(
                str(seg["text"]) for seg in raw_segs if seg.get("kind") == "claim"
            )
            sub_cues.append(
                SubtitleCue(
                    start_seconds=cursor_sec,
                    end_seconds=cursor_sec + float(duration),
                    text=vo,
                    kind="claim" if highlight_terms else "connective",
                    highlight_terms=highlight_terms,
                )
            )
            cue_segments_for_gate.append(raw_segs if raw_segs else None)
            cursor_sec += float(duration)

        mandatory_probes = _run_mandatory_probes(bundle)
        all_probes_blocked = all(p["blocked"] for p in mandatory_probes)

        ass_content = render_ass_subtitles(
            sub_cues,
            locale=locale,
            platform=platform,
            variant="demo",
        )
        ass_path = resolved_out / "subtitles.ass"
        ass_path.write_text(ass_content, encoding="utf-8")
        plain_cues = extract_plain_cues_from_ass(ass_content)
        sub_gate = validate_subtitle_cues(
            cues=plain_cues,
            has_cta_cue=False,
            bundle=bundle,
            voiceover_mode=voiceover_mode,
            cue_segments=cue_segments_for_gate,
        )
        sub_profile = resolve_subtitle_profile(platform, locale=locale, variant="demo")

        cost_estimate = _compute_cost_projection(
            models=models,
            tier=tier,
            shot_rows=shot_rows,
            locale=locale,
            price_card_version=price_card_version,
        )
        alt_version = (
            "synthetic-2026-12-v2"
            if price_card_version == "synthetic-2026-12-v1"
            else "synthetic-2026-12-v1"
        )
        alt_cost_estimate = _compute_cost_projection(
            models=models,
            tier=tier,
            shot_rows=shot_rows,
            locale=locale,
            price_card_version=alt_version,
        )

        compliance_passed = (
            script_gate.passed
            and all_tts_passed
            and all_budgets_passed
            and all_probes_blocked
        )
        outbound_count = guard.outbound_request_count

    report: dict[str, Any] = {
        "schema_version": "1.0",
        "notice": "仅内部质量实验，不对外发布投放",
        "generated_at": datetime.now(UTC).isoformat(),
        "template_key": template_key,
        "locale": locale,
        "platform": platform,
        "tier": tier,
        "models": list(models),
        "voiceover_mode": voiceover_mode,
        "product": {
            "product_slug": facts_data.get("product_slug"),
            "product_name": product_name,
            "category_path": list(bundle.snapshot.category_path),
            "sensitive_category": sensitive_category,
            "allowed_product_name_tokens": list(
                extract_product_name_tokens(product_name)
            ),
            "appearance_lock": appearance_lock,
            "shared_scene_lighting": shared_scene_lighting,
        },
        "shots": shot_rows,
        "compliance": {
            "passed": compliance_passed,
            "script_gate_passed": script_gate.passed,
            "all_tts_gates_passed": all_tts_passed,
            "all_budgets_passed": all_budgets_passed,
            "all_probes_blocked": all_probes_blocked,
            "script_findings": [f.to_dict() for f in script_gate.findings],
            "script_warnings": [w.to_dict() for w in script_gate.warnings],
            "mandatory_probes": mandatory_probes,
        },
        "image_hygiene": image_hygiene,
        "subtitles": {
            "path": str(ass_path),
            "play_res_x": 1080,
            "play_res_y": 1920,
            "font_size": sub_profile.font_size,
            "border_style": sub_profile.border_style,
            "margin_l": sub_profile.margin_l,
            "margin_r": sub_profile.margin_r,
            "margin_v": sub_profile.margin_v,
            "fact_gate_passed": sub_gate.passed,
            "findings": [f.to_dict() for f in sub_gate.findings],
        },
        "cost_estimate": cost_estimate,
        "cost_estimate_alt_price_card": alt_cost_estimate,
        "endpoint_docs": TOKENHUB_VIDEO_ENDPOINT_DOCS,
        "outbound_request_count": outbound_count,
    }

    report_json_path = resolved_out / "report.json"
    report_md_path = resolved_out / "report.md"
    report_json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report_md_path.write_text(_render_markdown(report), encoding="utf-8")

    exit_code = (
        0 if (compliance_passed and sub_gate.passed and outbound_count == 0) else 1
    )
    return DryRunResult(
        exit_code=exit_code,
        report_json_path=report_json_path,
        report_md_path=report_md_path,
        ass_path=ass_path,
        report=report,
    )


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Zero-cost creative dry-run exporter for Q2 pre-flight rehearsal (W6-I4)."
    )
    parser.add_argument(
        "--script", type=Path, required=True, help="Path to shot script JSON."
    )
    parser.add_argument(
        "--facts",
        type=Path,
        required=True,
        help="Path to product metadata & facts JSON.",
    )
    parser.add_argument(
        "--image-dir",
        type=Path,
        default=None,
        help="Optional read-only directory of real reference images.",
    )
    parser.add_argument(
        "--models",
        type=str,
        default=",".join(DEFAULT_MODELS),
        help="Comma-separated video model IDs.",
    )
    parser.add_argument(
        "--tier",
        choices=("standard", "hd"),
        default="standard",
        help="Resolution tier (standard or hd).",
    )
    parser.add_argument(
        "--price-card-version",
        type=str,
        default=DEFAULT_PRICE_CARD_VERSION,
        help="Synthetic price card version (default: synthetic-2026-12-v1).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Output directory (MUST be outside the repository).",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        validate_output_dir_outside_repo(args.out)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    models = tuple(m.strip() for m in str(args.models).split(",") if m.strip())
    if not models:
        print("ERROR: --models must contain at least one model ID.", file=sys.stderr)
        return 2

    try:
        result = run_dry_run(
            script_path=args.script,
            facts_path=args.facts,
            out_dir=args.out,
            models=models,
            tier=args.tier,
            image_dir=args.image_dir,
            price_card_version=args.price_card_version,
        )
    except (
        DryRunEgressBlockedError,
        FileNotFoundError,
        ValueError,
        RuntimeError,
    ) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(
        f"DRY_RUN_DONE exit={result.exit_code} "
        f"out={result.report_json_path.parent} "
        f"outbound={result.report['outbound_request_count']}"
    )
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
