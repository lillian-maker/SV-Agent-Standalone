"""Seven-element video prompt compiler with model-specific dialects and sensitive-category safety guardrails (W6-I2)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.domain.video.consistency import ShotExecutionClass
from app.domain.video.subject_prompt import BoundProductIdentityMissingError

SENSITIVE_CATEGORY_BREAST_PUMP = "wearable_breast_pump"

DEFAULT_QUALITY_NEGATIVES: tuple[str, ...] = (
    "distorted text",
    "warped logo",
    "watermarks",
    "black letterbox bars",
    "flickering",
    "extra fingers",
    "camera clipping through subject",
)

BREAST_PUMP_SAFETY_NEGATIVES: tuple[str, ...] = (
    "nudity",
    "bare chest",
    "cleavage",
    "lingerie",
    "bra",
    "bra strap",
    "exposed torso",
    "lifted shirt",
    "close-up chest",
    "medical anatomy",
    "suggestive pose",
    "inappropriate framing",
)

BREAST_PUMP_MODESTY_CONSTRAINT = (
    "Strict modesty: subject wears a full-coverage opaque everyday top, "
    "completely concealed and discreet framing; when showing the pump body, "
    "place it detached on a clean surface or hold it calmly by the outer shell."
)

# Verified Tencent Cloud TokenHub official docs (2027-01-02):
# None of the 3 video submit endpoint families declare a `negative_prompt` input parameter.
MODEL_DIALECT_DOCS: dict[str, tuple[str, ...]] = {
    "kling-video-v4": (
        "https://cloud.tencent.com/document/product/1823/135742",
        "https://www.tencentcloud.com/document/product/1300/83714",
        "https://kling.ai/blog/kling-ai-prompt-guide",
    ),
    "minimax-video-h3": (
        "https://cloud.tencent.com/document/product/1823/135737",
        "https://www.tencentcloud.com/document/product/1300/83715",
        "https://hailuoai.video/pages/blog/camera-movement-prompt-cheatsheet",
    ),
    "pixverse-video-c1": (
        "https://cloud.tencent.com/document/product/1823/135325",
        "https://www.tencentcloud.com/document/product/1300/83713",
        "https://pixverse.ai/en/blog/ai-video-prompt-guide-7-tested-fixes",
    ),
}

_DEFAULT_FRAMING_BY_CLASS: dict[ShotExecutionClass, str] = {
    ShotExecutionClass.T1_PRODUCT_HERO_I2V: (
        "Vertical 9:16 product hero framing; keep the entire product silhouette, "
        "lid/edges, and base inside frame margins without cropping or clipping into the surface."
    ),
    ShotExecutionClass.T2_HAND_INTERACTION_MID: (
        "Vertical 9:16 medium countertop framing; keep the product and interacting hands "
        "fully inside frame margins with comfortable top and bottom clearance."
    ),
    ShotExecutionClass.T3_WORN_CONCEALED_LIFESTYLE: (
        "Vertical 9:16 lifestyle medium shot with natural headroom and authentic depth of field."
    ),
    ShotExecutionClass.T4_PAIN_POINT_BROLL: (
        "Vertical 9:16 handheld POV medium shot focused clearly on the everyday clutter scene."
    ),
    ShotExecutionClass.T5_EMOTIONAL_PAYOFF: (
        "Vertical 9:16 waist-up warm lifestyle medium shot with soft depth of field."
    ),
    ShotExecutionClass.T6_STATIC_ENDCARD_PACKSHOT: (
        "Vertical 9:16 clean packshot endcard with generous top and bottom margins for text overlays."
    ),
}

_DEFAULT_HUMAN_BY_CLASS: dict[ShotExecutionClass, str] = {
    ShotExecutionClass.T1_PRODUCT_HERO_I2V: "No faces; product remains the clean hero focus.",
    ShotExecutionClass.T2_HAND_INTERACTION_MID: (
        "Face out of frame; relaxed natural hands performing one broad, steady motion."
    ),
    ShotExecutionClass.T3_WORN_CONCEALED_LIFESTYLE: (
        "Everyday parent in casual, fully opaque clothing; rear or side-angle framing for consistency."
    ),
    ShotExecutionClass.T4_PAIN_POINT_BROLL: "Optional parent hand entering naturally, no face required.",
    ShotExecutionClass.T5_EMOTIONAL_PAYOFF: (
        "Smiling parent in cozy casual attire safely cradling a fully dressed baby."
    ),
    ShotExecutionClass.T6_STATIC_ENDCARD_PACKSHOT: "No human intervention; clean packshot composition.",
}

_CAMERA_TAG_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:push[- ]?in|dolly\s+in|zoom\s+in)\b", re.IGNORECASE), "[Push in]"),
    (re.compile(r"\b(?:pull[- ]?(?:out|back)|dolly\s+out|zoom\s+out)\b", re.IGNORECASE), "[Pull out]"),
    (re.compile(r"\b(?:pan\s+left|drift\s+left)\b", re.IGNORECASE), "[Pan left]"),
    (re.compile(r"\b(?:pan\s+right|drift\s+right)\b", re.IGNORECASE), "[Pan right]"),
    (re.compile(r"\b(?:tilt\s+up)\b", re.IGNORECASE), "[Tilt up]"),
    (re.compile(r"\b(?:tilt\s+down)\b", re.IGNORECASE), "[Tilt down]"),
    (re.compile(r"\b(?:tracking|lateral|follow)\b", re.IGNORECASE), "[Tracking shot]"),
    (re.compile(r"\b(?:static|locked[- ]?off|tripod)\b", re.IGNORECASE), "[Static shot]"),
)


@dataclass(frozen=True, slots=True)
class PromptCompileInput:
    model_id: str
    execution_class: ShotExecutionClass | None = None
    input_mode: str = "text_only"
    visual_description: str = ""
    action: str = ""
    camera: str = ""
    appearance_lock: str | None = None
    product_name: str | None = None
    framing_boundary: str = ""
    human_and_wardrobe: str = ""
    shared_scene_lighting: str = ""
    sensitive_category: str | None = None
    extra_negatives: Sequence[str] = ()
    aspect_ratio: str = "9:16"
    reference_image_count: int = 0
    max_length: int = 5000


@dataclass(frozen=True, slots=True)
class CompiledVideoPrompt:
    prompt: str
    negative_prompt: str
    supports_negative_prompt_field: bool
    model_dialect: str
    execution_class: ShotExecutionClass | None
    docs_references: tuple[str, ...]
    elements: dict[str, str]


def model_supports_negative_prompt_field(model_id: str, input_mode: str = "text_only") -> bool:
    """Return True only when official TokenHub docs declare `negative_prompt` as a submit parameter.

    Verified against Tencent Cloud TokenHub official API guides (2027-01-02):
    - Kling (1823/135742, 1300/83714): no `negative_prompt` field on submit endpoints; fold into `prompt`.
    - MiniMax (1823/135737, 1300/83715): no `negative_prompt` field; undeclared fields discouraged.
    - PixVerse (1823/135325, 1300/83713): no `negative_prompt` submit field (`Resp.negative_prompt` is query-only).
    """
    del model_id, input_mode
    return False


def _resolve_dialect_key(model_id: str) -> str:
    lowered = model_id.strip().lower()
    if lowered.startswith("kling-video-v4"):
        return "kling-video-v4"
    if lowered.startswith("kling"):
        return "kling"
    if lowered.startswith("minimax"):
        return "minimax-h3"
    if lowered.startswith("pixverse"):
        return "pixverse-c1"
    return lowered or "generic"


def _minimax_camera_bracket_tag(camera_text: str) -> str:
    for pattern, tag in _CAMERA_TAG_RULES:
        if pattern.search(camera_text):
            return tag
    return "[Static shot]"


def _dedupe_csv(items: Sequence[str]) -> str:
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in items:
        cleaned = raw.strip().strip(",").strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(cleaned)
    return ", ".join(ordered)


def _normalize_sentence(text: str) -> str:
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return ""
    if cleaned[-1] in ".!?。！？":
        return cleaned
    return f"{cleaned}."


def compile_video_prompt(inp: PromptCompileInput) -> CompiledVideoPrompt:
    """Compile a 7-element video generation prompt adapted to the target model dialect."""
    lock = (inp.appearance_lock or "").strip()
    required_name = (inp.product_name or "").strip()
    if required_name and lock and required_name not in lock:
        raise BoundProductIdentityMissingError(
            "Appearance lock must contain the bound product name."
        )

    exec_class = inp.execution_class
    framing = inp.framing_boundary.strip() or (
        _DEFAULT_FRAMING_BY_CLASS.get(exec_class)
        if exec_class is not None
        else f"Vertical {inp.aspect_ratio} framing; keep the primary subject clearly inside frame margins."
    ) or f"Vertical {inp.aspect_ratio} framing."

    action = inp.action.strip()
    visual = inp.visual_description.strip()
    camera = inp.camera.strip() or "gentle natural stabilized motion"
    scene_lighting = inp.shared_scene_lighting.strip()

    human_parts: list[str] = []
    if inp.human_and_wardrobe.strip():
        human_parts.append(inp.human_and_wardrobe.strip())
    elif exec_class is not None:
        human_parts.append(_DEFAULT_HUMAN_BY_CLASS[exec_class])

    is_sensitive_pump = (inp.sensitive_category or "").strip().lower() == SENSITIVE_CATEGORY_BREAST_PUMP
    if is_sensitive_pump:
        human_parts.append(BREAST_PUMP_MODESTY_CONSTRAINT)
    human_wardrobe = " ".join(p for p in human_parts if p).strip()

    negative_items: list[str] = list(DEFAULT_QUALITY_NEGATIVES)
    if is_sensitive_pump:
        negative_items.extend(BREAST_PUMP_SAFETY_NEGATIVES)
    negative_items.extend(inp.extra_negatives)
    negative_csv = _dedupe_csv(negative_items)

    supports_neg_field = model_supports_negative_prompt_field(inp.model_id, inp.input_mode)
    dialect = _resolve_dialect_key(inp.model_id)
    docs = MODEL_DIALECT_DOCS.get(
        inp.model_id,
        MODEL_DIALECT_DOCS.get(
            "kling-video-v4"
            if dialect.startswith("kling")
            else ("minimax-video-h3" if dialect == "minimax-h3" else "pixverse-video-c1"),
            (),
        ),
    )

    body_segments: list[str] = []
    if dialect == "minimax-h3":
        tag = _minimax_camera_bracket_tag(camera)
        if visual:
            body_segments.append(_normalize_sentence(visual))
        if action:
            body_segments.append(_normalize_sentence(action))
        if human_wardrobe:
            body_segments.append(_normalize_sentence(human_wardrobe))
        body_segments.append(tag)
        if scene_lighting:
            body_segments.append(_normalize_sentence(scene_lighting))
        body_segments.append(_normalize_sentence(f"Camera: {camera}"))
        body_segments.append(_normalize_sentence(framing))
    elif dialect == "pixverse-c1":
        # PixVerse C1 responds best when the primary physical motion leads the prompt body.
        if action:
            body_segments.append(_normalize_sentence(action))
        if visual:
            body_segments.append(_normalize_sentence(visual))
        if human_wardrobe:
            body_segments.append(_normalize_sentence(human_wardrobe))
        body_segments.append(_normalize_sentence(f"Camera: {camera}"))
        if scene_lighting:
            body_segments.append(_normalize_sentence(scene_lighting))
        body_segments.append(_normalize_sentence(framing))
    else:
        # Kling V4 (and generic): only emit `@image_1` when using omni reference_images mode.
        if (
            dialect == "kling-video-v4"
            and inp.input_mode in {"reference_images", "first_frame_and_reference"}
            and inp.reference_image_count >= 1
        ):
            body_segments.append(
                "@image_1 defines the exact product silhouette, color, lid, and panel. Keep @image_1 consistent."
            )
        body_segments.append(_normalize_sentence(framing))
        if visual:
            body_segments.append(_normalize_sentence(visual))
        if action:
            body_segments.append(_normalize_sentence(action))
        if human_wardrobe:
            body_segments.append(_normalize_sentence(human_wardrobe))
        if scene_lighting:
            body_segments.append(_normalize_sentence(scene_lighting))
        body_segments.append(_normalize_sentence(f"Camera: {camera}"))

    if not supports_neg_field and negative_csv:
        body_segments.append(f"Avoid: {negative_csv}.")

    body = " ".join(seg for seg in body_segments if seg).strip()
    if lock:
        available_for_body = inp.max_length - len(lock) - 1
        if available_for_body <= 0:
            final_prompt = lock[: inp.max_length].strip()
        elif body:
            final_prompt = f"{lock} {body[:available_for_body].rstrip()}".strip()
        else:
            final_prompt = lock[: inp.max_length].strip()
    else:
        final_prompt = body[: inp.max_length].strip()

    if required_name and required_name not in final_prompt:
        raise BoundProductIdentityMissingError(
            f"Compiled video prompt is missing bound product name: {required_name!r}."
        )

    elements = {
        "appearance_lock": lock,
        "framing_boundary": framing,
        "primary_action": action,
        "human_and_wardrobe": human_wardrobe,
        "shared_scene_lighting": scene_lighting,
        "one_move_camera": camera,
        "quality_and_safety_negative": negative_csv,
    }
    return CompiledVideoPrompt(
        prompt=final_prompt,
        negative_prompt=negative_csv,
        supports_negative_prompt_field=supports_neg_field,
        model_dialect=dialect,
        execution_class=exec_class,
        docs_references=docs,
        elements=elements,
    )
