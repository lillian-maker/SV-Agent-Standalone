"""Seven-element video prompt compiler with model-specific dialects and sensitive-category safety guardrails (W6-I2)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.domain.video.consistency import ShotExecutionClass
from app.domain.video.subject_prompt import (
    BoundProductIdentityMissingError,
    build_minimal_product_context_lock,
    extract_product_name_from_lock,
)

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


# Official Tencent Cloud TokenHub per-model prompt length ceilings (verified 2027-01-02):
# - Kling (1823/135742, 1300/83714):
#   v4: pure EN <= 26000, pure non-EN <= 11000, mixed en/26000 + non_en/11000 <= 1 -> 11000
#   v3: i2v <= 2500, t2v/omni <= 3072 (<= 2500 recommended) -> 2500
#   motion-control-v3.0: <= 2500
# - MiniMax (1823/135737, 1300/83715): text <= 7000
# - PixVerse (1823/135325, 1300/83713): all 4 submit endpoints <= 5000
CONSERVATIVE_DEFAULT_PROMPT_MAX_LENGTH = 2500
MODEL_PROMPT_MAX_LENGTHS: dict[str, int] = {
    "kling-video-v4": 11000,
    "kling-video-v3": 2500,
    "kling-video-motion-control-v3.0": 2500,
    "minimax-video-h3": 7000,
    "pixverse-video-c1": 5000,
}


def resolve_model_prompt_max_length(model_id: str) -> int:
    """Return the official TokenHub prompt length limit for a model, defaulting conservatively."""
    normalized = model_id.strip().lower()
    if normalized in MODEL_PROMPT_MAX_LENGTHS:
        return MODEL_PROMPT_MAX_LENGTHS[normalized]
    if normalized.startswith("kling-video-v4"):
        return 11000
    if normalized.startswith("kling"):
        return 2500
    if normalized.startswith("minimax"):
        return 7000
    if normalized.startswith("pixverse"):
        return 5000
    return CONSERVATIVE_DEFAULT_PROMPT_MAX_LENGTH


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
    max_length: int | None = None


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
    return ""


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
    if "a" <= cleaned[0] <= "z":
        first_word = cleaned.split(" ", 1)[0]
        if not any("A" <= ch <= "Z" for ch in first_word[1:]):
            cleaned = cleaned[0].upper() + cleaned[1:]
    if cleaned[-1] in ".!?。！？":
        return cleaned
    return f"{cleaned}."


def _trim_to_length(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    cleaned = " ".join(text.strip().split())
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars == 1:
        return ""
    # Reserve 1 char for sentence period when trimming body text cleanly.
    cut = cleaned[: max_chars - 1].rstrip(" ,;:|/-")
    if not cut:
        return ""
    return cut if cut[-1] in ".!?。！？" else f"{cut}."


def _assemble_prompt_text(
    *,
    dialect: str,
    lock_text: str,
    kling_ref_clause: str,
    framing_text: str,
    visual_text: str,
    action_text: str,
    human_text: str,
    minimax_tag: str,
    scene_lighting_text: str,
    camera_text: str,
    avoid_clause: str,
) -> str:
    body_segments: list[str] = []
    if dialect == "minimax-h3":
        if visual_text:
            body_segments.append(_normalize_sentence(visual_text))
        if action_text:
            body_segments.append(_normalize_sentence(action_text))
        if human_text:
            body_segments.append(_normalize_sentence(human_text))
        if minimax_tag:
            body_segments.append(minimax_tag)
        if scene_lighting_text:
            body_segments.append(_normalize_sentence(scene_lighting_text))
        if camera_text:
            body_segments.append(_normalize_sentence(f"Camera: {camera_text}"))
        if framing_text:
            body_segments.append(_normalize_sentence(framing_text))
    elif dialect == "pixverse-c1":
        # PixVerse C1 responds best when the primary physical motion leads the prompt body.
        if action_text:
            body_segments.append(_normalize_sentence(action_text))
        if visual_text:
            body_segments.append(_normalize_sentence(visual_text))
        if human_text:
            body_segments.append(_normalize_sentence(human_text))
        if camera_text:
            body_segments.append(_normalize_sentence(f"Camera: {camera_text}"))
        if scene_lighting_text:
            body_segments.append(_normalize_sentence(scene_lighting_text))
        if framing_text:
            body_segments.append(_normalize_sentence(framing_text))
    else:
        if kling_ref_clause:
            body_segments.append(kling_ref_clause)
        if framing_text:
            body_segments.append(_normalize_sentence(framing_text))
        if visual_text:
            body_segments.append(_normalize_sentence(visual_text))
        if action_text:
            body_segments.append(_normalize_sentence(action_text))
        if human_text:
            body_segments.append(_normalize_sentence(human_text))
        if scene_lighting_text:
            body_segments.append(_normalize_sentence(scene_lighting_text))
        if camera_text:
            body_segments.append(_normalize_sentence(f"Camera: {camera_text}"))

    if avoid_clause:
        body_segments.append(avoid_clause)

    body = " ".join(seg for seg in body_segments if seg).strip()
    if lock_text and body:
        return f"{lock_text} {body}"
    return lock_text or body


def compile_video_prompt(inp: PromptCompileInput) -> CompiledVideoPrompt:
    """Compile a 7-element video prompt adapted to model dialect with safety-preserving truncation."""
    model_cap = resolve_model_prompt_max_length(inp.model_id)
    if inp.max_length is None:
        effective_max = model_cap
    else:
        if inp.max_length <= 0:
            raise ValueError(f"max_length must be positive, got {inp.max_length}.")
        effective_max = min(inp.max_length, model_cap)

    lock = (inp.appearance_lock or "").strip()
    required_name = (inp.product_name or "").strip()
    if required_name and lock and required_name not in lock:
        raise BoundProductIdentityMissingError(
            "Appearance lock must contain the bound product name."
        )

    exec_class = inp.execution_class
    if exec_class in {
        ShotExecutionClass.T4_PAIN_POINT_BROLL,
        ShotExecutionClass.T5_EMOTIONAL_PAYOFF,
    } and (lock or required_name):
        resolved_name = required_name or extract_product_name_from_lock(lock) or ""
        if resolved_name:
            lock = build_minimal_product_context_lock(
                product_name=resolved_name,
                mode="absent",
            )
    elif exec_class is ShotExecutionClass.T3_WORN_CONCEALED_LIFESTYLE and (lock or required_name):
        resolved_name = required_name or extract_product_name_from_lock(lock) or ""
        if resolved_name:
            lock = build_minimal_product_context_lock(
                product_name=resolved_name,
                mode="concealed",
            )

    framing = inp.framing_boundary.strip() or (
        _DEFAULT_FRAMING_BY_CLASS.get(exec_class)
        if exec_class is not None
        else f"Vertical {inp.aspect_ratio} framing; keep the primary subject clearly inside frame margins."
    ) or f"Vertical {inp.aspect_ratio} framing."

    action = inp.action.strip()
    visual = inp.visual_description.strip()
    camera = inp.camera.strip() or "gentle natural stabilized motion"
    scene_lighting = inp.shared_scene_lighting.strip()

    base_human_parts: list[str] = []
    if inp.human_and_wardrobe.strip():
        base_human_parts.append(inp.human_and_wardrobe.strip())
    elif exec_class is not None:
        base_human_parts.append(_DEFAULT_HUMAN_BY_CLASS[exec_class])
    base_human = " ".join(p for p in base_human_parts if p).strip()

    is_sensitive_pump = (inp.sensitive_category or "").strip().lower() == SENSITIVE_CATEGORY_BREAST_PUMP
    modesty_clause = BREAST_PUMP_MODESTY_CONSTRAINT if is_sensitive_pump else ""

    quality_negatives = list(DEFAULT_QUALITY_NEGATIVES)
    safety_negatives = list(BREAST_PUMP_SAFETY_NEGATIVES) if is_sensitive_pump else []
    extra_negatives = list(inp.extra_negatives)
    negative_csv = _dedupe_csv([*quality_negatives, *safety_negatives, *extra_negatives])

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

    kling_ref_clause = (
        "@image_1 defines the exact product silhouette, color, lid, and panel. Keep @image_1 consistent."
        if (
            dialect == "kling-video-v4"
            and inp.input_mode in {"reference_images", "first_frame_and_reference"}
            and inp.reference_image_count >= 1
        )
        else ""
    )
    minimax_tag = _minimax_camera_bracket_tag(camera) if dialect == "minimax-h3" else ""

    def _build(
        *,
        l_txt: str = lock,
        k_ref: str = kling_ref_clause,
        f_txt: str = framing,
        v_txt: str = visual,
        a_txt: str = action,
        bh_txt: str = base_human,
        m_tag: str = minimax_tag,
        s_txt: str = scene_lighting,
        c_txt: str = camera,
        neg_csv: str = negative_csv,
    ) -> str:
        h_txt = " ".join(p for p in (bh_txt, modesty_clause) if p).strip()
        avoid = f"Avoid: {neg_csv}." if (not supports_neg_field and neg_csv) else ""
        return _assemble_prompt_text(
            dialect=dialect,
            lock_text=l_txt,
            kling_ref_clause=k_ref,
            framing_text=f_txt,
            visual_text=v_txt,
            action_text=a_txt,
            human_text=h_txt,
            minimax_tag=m_tag,
            scene_lighting_text=s_txt,
            camera_text=c_txt,
            avoid_clause=avoid,
        )

    cur_lock = lock
    cur_kref = kling_ref_clause
    cur_framing = framing
    cur_visual = visual
    cur_action = action
    cur_base_human = base_human
    cur_mtag = minimax_tag
    cur_scene = scene_lighting
    cur_camera = camera
    cur_neg_csv = negative_csv

    final_prompt = _build()
    if len(final_prompt) > effective_max:
        # Priority truncation: shrink lowest-priority visual prose FIRST while NEVER dropping
        # product identity, breast-pump modesty clause, or safety negatives.
        without_visual = _build(v_txt="")
        if len(without_visual) <= effective_max:
            overhead = len(without_visual) + (1 if cur_visual else 0)
            budget = max(0, effective_max - overhead)
            cur_visual = _trim_to_length(cur_visual, budget)
            final_prompt = _build(v_txt=cur_visual)
            if len(final_prompt) > effective_max:
                cur_visual = ""
                final_prompt = _build(v_txt="")
        else:
            cur_visual = ""
            final_prompt = without_visual

    if len(final_prompt) > effective_max and cur_scene:
        without_scene = _build(v_txt=cur_visual, s_txt="")
        if len(without_scene) <= effective_max:
            budget = max(0, effective_max - len(without_scene) - 1)
            cur_scene = _trim_to_length(cur_scene, budget)
            final_prompt = _build(v_txt=cur_visual, s_txt=cur_scene)
        else:
            cur_scene = ""
            final_prompt = without_scene

    if len(final_prompt) > effective_max and cur_base_human:
        cur_base_human = ""
        final_prompt = _build(v_txt=cur_visual, s_txt=cur_scene, bh_txt="")

    if len(final_prompt) > effective_max and cur_action:
        without_action = _build(v_txt=cur_visual, s_txt=cur_scene, bh_txt=cur_base_human, a_txt="")
        if len(without_action) <= effective_max:
            budget = max(0, effective_max - len(without_action) - 1)
            cur_action = _trim_to_length(cur_action, budget)
            final_prompt = _build(
                v_txt=cur_visual, s_txt=cur_scene, bh_txt=cur_base_human, a_txt=cur_action
            )
        else:
            cur_action = ""
            final_prompt = without_action

    if len(final_prompt) > effective_max and cur_framing:
        without_framing = _build(
            v_txt=cur_visual,
            s_txt=cur_scene,
            bh_txt=cur_base_human,
            a_txt=cur_action,
            f_txt="",
        )
        if len(without_framing) <= effective_max:
            budget = max(0, effective_max - len(without_framing) - 1)
            cur_framing = _trim_to_length(cur_framing, budget)
            final_prompt = _build(
                v_txt=cur_visual,
                s_txt=cur_scene,
                bh_txt=cur_base_human,
                a_txt=cur_action,
                f_txt=cur_framing,
            )
        else:
            cur_framing = ""
            final_prompt = without_framing

    if len(final_prompt) > effective_max and (cur_camera or cur_kref or cur_mtag):
        cur_camera = ""
        cur_kref = ""
        cur_mtag = ""
        final_prompt = _build(
            v_txt=cur_visual,
            s_txt=cur_scene,
            bh_txt=cur_base_human,
            a_txt=cur_action,
            f_txt=cur_framing,
            c_txt="",
            k_ref="",
            m_tag="",
        )

    if len(final_prompt) > effective_max and cur_lock:
        # Preserve the bound product name in the appearance lock; strip extra visual lock prose only.
        # Never shorten T3 concealed wording so the no-device-visible safety instruction survives.
        minimal_lock = f"[Product: {required_name}]" if required_name else ""
        if (
            exec_class is not ShotExecutionClass.T3_WORN_CONCEALED_LIFESTYLE
            and minimal_lock
            and len(minimal_lock) < len(cur_lock)
        ):
            cur_lock = minimal_lock
            final_prompt = _build(
                l_txt=cur_lock,
                v_txt=cur_visual,
                s_txt=cur_scene,
                bh_txt=cur_base_human,
                a_txt=cur_action,
                f_txt=cur_framing,
                c_txt=cur_camera,
                k_ref=cur_kref,
                m_tag=cur_mtag,
            )

    if len(final_prompt) > effective_max:
        # Last resort: drop non-safety negatives, keeping ALL BREAST_PUMP_SAFETY_NEGATIVES intact.
        for candidate_neg in (
            _dedupe_csv([*quality_negatives, *safety_negatives]),
            _dedupe_csv(safety_negatives),
        ):
            cur_neg_csv = candidate_neg
            final_prompt = _build(
                l_txt=cur_lock,
                v_txt=cur_visual,
                s_txt=cur_scene,
                bh_txt=cur_base_human,
                a_txt=cur_action,
                f_txt=cur_framing,
                c_txt=cur_camera,
                k_ref=cur_kref,
                m_tag=cur_mtag,
                neg_csv=cur_neg_csv,
            )
            if len(final_prompt) <= effective_max:
                break

    if len(final_prompt) > effective_max:
        raise ValueError(
            f"max_length={effective_max} is too small to preserve mandatory product identity "
            "and safety constraints."
        )

    if required_name and required_name not in final_prompt:
        raise BoundProductIdentityMissingError(
            f"Compiled video prompt is missing bound product name: {required_name!r}."
        )
    if is_sensitive_pump:
        if BREAST_PUMP_MODESTY_CONSTRAINT not in final_prompt:
            raise ValueError("Sensitive-category modesty constraint was unexpectedly dropped.")
        if not supports_neg_field:
            for neg in BREAST_PUMP_SAFETY_NEGATIVES:
                if neg not in final_prompt:
                    raise ValueError(
                        f"Sensitive-category safety negative {neg!r} was unexpectedly dropped."
                    )

    elements = {
        "appearance_lock": cur_lock,
        "framing_boundary": cur_framing,
        "primary_action": cur_action,
        "human_and_wardrobe": " ".join(p for p in (cur_base_human, modesty_clause) if p).strip(),
        "shared_scene_lighting": cur_scene,
        "one_move_camera": cur_camera,
        "quality_and_safety_negative": cur_neg_csv,
    }
    return CompiledVideoPrompt(
        prompt=final_prompt,
        negative_prompt=cur_neg_csv,
        supports_negative_prompt_field=supports_neg_field,
        model_dialect=dialect,
        execution_class=exec_class,
        docs_references=docs,
        elements=elements,
    )
