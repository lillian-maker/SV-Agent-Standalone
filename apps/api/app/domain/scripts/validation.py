import math
import re
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from typing import Any
from uuid import UUID

from app.domain.products.entities import FactStatus, ProductFact
from app.domain.products.promotion import PromotionRender
from app.domain.scripts.connective_rules import validate_non_claim_connective
from app.domain.scripts.creative_contract import (
    SAFE_ACCEPTANCE_SHOT,
    SAFE_ACTION,
    SAFE_PATTERN_KEYS,
    SAFE_PHASE_KEYS,
    SAFE_SHOOTING_LIST,
    SAFE_TAG,
    SAFE_TITLE_PATTERN,
    SAFE_VISUAL,
)
from app.domain.scripts.models import (
    ScriptDraft,
    ValidationFinding,
    ValidationReport,
    VoiceoverSegment,
)
from app.domain.scripts.patterns import CompiledPatternDefinition, safe_phase_purpose

VOICEOVER_BREATH_MARGIN_SECONDS = 0.25
_CJK_CHAR_RE = re.compile(r"[\u3400-\u9fff]")
_LATIN_WORD_RE = re.compile(r"\b[\w'-]+\b")

_PROHIBITED_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("CLAIM_GUARANTEE", re.compile(r"\bguarantee(?:d|s)?\b|保证|百分之百", re.IGNORECASE)),
    ("CLAIM_MEDICAL", re.compile(r"\b(?:cure|treat|heal)s?\b|治愈|治疗", re.IGNORECASE)),
    ("CLAIM_CERTIFICATION", re.compile(r"\bcertified\b|官方认证", re.IGNORECASE)),
    ("CLAIM_SCARCITY", re.compile(r"\blast chance\b|\bonly \d+ left\b|最后机会|仅剩\d+", re.IGNORECASE)),
    ("CLAIM_PRICE", re.compile(r"\bcheapest\b|全网最低|最低价", re.IGNORECASE)),
    ("CLAIM_COMPETITOR", re.compile(r"\bworse than\b|竞品都不如|碾压竞品", re.IGNORECASE)),
)

# Correction #3: country-code-only (ISO-3166-1 alpha-2) minimal synthetic examples (NO EU).
MARKET_PROHIBITED_RULES: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    "CN": (
        ("CLAIM_MARKET_CN_ABSOLUTE", re.compile(r"国家级|最高级|第一品牌|绝对有效", re.IGNORECASE)),
    ),
    "US": (
        ("CLAIM_MARKET_US_FDA", re.compile(r"\bFDA\s+approved\b|\bclinically\s+proven\s+cure\b", re.IGNORECASE)),
    ),
}


def _finding(rule_id: str, path: str, message: str, evidence: str | None = None) -> ValidationFinding:
    return ValidationFinding(rule_id=rule_id, path=path, message=message, evidence=evidence)


def _validate_structure(draft: ScriptDraft) -> list[ValidationFinding]:
    findings: list[ValidationFinding] = []
    for name in ("phases", "shots", "titles", "tags", "shooting_list"):
        if not getattr(draft, name):
            findings.append(_finding("STRUCTURE_REQUIRED", name, f"{name} must not be empty"))

    phase_keys = {phase.key for phase in draft.phases}
    for index, shot in enumerate(draft.shots):
        for field in ("voiceover", "visual", "action", "acceptance_shot"):
            if not getattr(shot, field).strip():
                findings.append(
                    _finding(
                        "STRUCTURE_REQUIRED",
                        f"shots[{index}].{field}",
                        f"{field} must not be blank",
                    )
                )
        if shot.phase_key not in phase_keys:
            findings.append(
                _finding(
                    "PHASE_UNKNOWN",
                    f"shots[{index}].phase_key",
                    "shot must reference an existing phase",
                    shot.phase_key,
                )
            )
    return findings


def _spoken_units(text: str, language: str) -> int:
    if language.lower().startswith("zh"):
        return len(_CJK_CHAR_RE.findall(text))
    return len(_LATIN_WORD_RE.findall(text))


def estimate_spoken_duration_seconds(
    text: str,
    *,
    language: str | None = None,
    speed: float = 1.0,
) -> float:
    """Shared speaking-duration estimate (zh: 4.0 han chars/s, en: 2.5 words/s)."""
    stripped = text.strip()
    if not stripped:
        return 0.0
    effective_speed = speed if speed > 0 else 1.0
    cjk_count = len(_CJK_CHAR_RE.findall(stripped))
    non_cjk_text = _CJK_CHAR_RE.sub(" ", stripped)
    latin_words = len(_LATIN_WORD_RE.findall(non_cjk_text))
    if (language and language.lower().startswith("zh")) or cjk_count > 0:
        raw_seconds = (cjk_count / 4.0) + (latin_words / 2.5)
    else:
        raw_seconds = latin_words / 2.5
    return raw_seconds / effective_speed


def shot_voiceover_budget_seconds(duration_seconds: float) -> float:
    """Available speaking window for a shot after reserving the 0.25s breathing margin."""
    return max(0.0, float(duration_seconds) - VOICEOVER_BREATH_MARGIN_SECONDS)


def shot_voiceover_max_units(duration_seconds: float, language: str) -> int:
    """Hard unit cap: floor(rate * (duration_seconds - 0.25))."""
    rate = 4.0 if language.lower().startswith("zh") else 2.5
    return max(0, math.floor(rate * shot_voiceover_budget_seconds(duration_seconds)))


def check_shot_voiceover_budget(
    text: str,
    *,
    duration_seconds: float,
    language: str | None = None,
    speed: float = 1.0,
    speaking_rate_max: float | None = None,
) -> tuple[bool, float, float]:
    """Return ``(within_budget, estimated_seconds, budget_seconds)``."""
    stripped = text.strip()
    budget = shot_voiceover_budget_seconds(duration_seconds)
    if not stripped:
        return True, 0.0, budget
    if speaking_rate_max is not None and speaking_rate_max > 0:
        effective_lang = language or "en-US"
        units = _spoken_units(stripped, effective_lang)
        effective_speed = speed if speed > 0 else 1.0
        estimated = (units / speaking_rate_max) / effective_speed
    else:
        estimated = estimate_spoken_duration_seconds(
            stripped, language=language, speed=speed
        )
    return estimated <= budget + 1e-9, estimated, budget


_TRAILING_CLAIM_PUNCTUATION = "。．.！!？?；;，,、… \t\r\n\u3000\u00a0"


def normalize_claim(value: str) -> str:
    """Normalize outer/collapsed whitespace and trailing sentence punctuation only.

    Leading punctuation and any mid-sentence character or punctuation differences
    remain distinct so claim verification never loosens exact factual matching.
    """
    collapsed = " ".join(value.casefold().split())
    return collapsed.rstrip(_TRAILING_CLAIM_PUNCTUATION).rstrip()


_normalize_claim = normalize_claim


def join_voiceover_segments(segments: Sequence[VoiceoverSegment]) -> str:
    """Join segments cleanly while preserving English spacing and CJK punctuation."""
    result = ""
    for seg in segments:
        part = seg.text
        if not part:
            continue
        if not result:
            result = part
            continue
        if (
            result[-1].isspace()
            or part[0].isspace()
            or part[0] in ".,!?;:。，！？；：、…—-"
            or result[-1] in "—-(（\"'“"
            or _CJK_CHAR_RE.search(result[-1])
            or _CJK_CHAR_RE.search(part[0])
        ):
            result += part
        else:
            result += " " + part
    return result


def _parse_voiceover_segments(
    raw_segments: Sequence[VoiceoverSegment | Mapping[str, Any]] | None,
    *,
    path_prefix: str,
) -> tuple[list[VoiceoverSegment], list[ValidationFinding]]:
    if not raw_segments:
        return [], []
    parsed: list[VoiceoverSegment] = []
    findings: list[ValidationFinding] = []
    for seg_idx, item in enumerate(raw_segments):
        seg_path = f"{path_prefix}.voiceover_segments[{seg_idx}]"
        if isinstance(item, VoiceoverSegment):
            parsed.append(item)
            continue
        if not isinstance(item, Mapping):
            findings.append(
                _finding(
                    "FACT_DECLARATION_REQUIRED",
                    seg_path,
                    "voiceover segment must be an object with kind and text",
                )
            )
            continue
        raw_kind = item.get("kind")
        raw_text = item.get("text")
        if raw_kind not in {"connective", "claim"} or not isinstance(raw_text, str):
            findings.append(
                _finding(
                    "FACT_DECLARATION_REQUIRED",
                    seg_path,
                    "voiceover segment requires kind ('connective'|'claim') and string text",
                )
            )
            continue
        raw_fact_id = item.get("fact_id")
        fact_id: UUID | None = None
        if raw_fact_id is not None:
            if isinstance(raw_fact_id, UUID):
                fact_id = raw_fact_id
            elif isinstance(raw_fact_id, str) and raw_fact_id.strip():
                try:
                    fact_id = UUID(raw_fact_id.strip())
                except ValueError:
                    findings.append(
                        _finding(
                            "FACT_NOT_FOUND",
                            f"{seg_path}.fact_id",
                            "segment fact_id is not a valid UUID",
                            raw_fact_id,
                        )
                    )
                    continue
        parsed.append(VoiceoverSegment(kind=raw_kind, text=raw_text, fact_id=fact_id))
    return parsed, findings


def derive_embedded_segments(
    text: str,
    *,
    candidate_claims: Sequence[tuple[UUID, str]],
) -> list[VoiceoverSegment]:
    """Extract longest-first exact contiguous claim matches, marking the rest connective."""
    if not text:
        return []
    ordered_claims = sorted(
        [(fid, claim.strip()) for fid, claim in candidate_claims if claim.strip()],
        key=lambda item: len(item[1]),
        reverse=True,
    )
    if not ordered_claims:
        return [VoiceoverSegment(kind="connective", text=text)]

    lowered = text.casefold()
    matches: list[tuple[int, int, UUID, str]] = []
    occupied = [False] * len(text)
    for fid, claim in ordered_claims:
        norm_claim = normalize_claim(claim)
        if not norm_claim:
            continue
        search_text = claim.casefold()
        start_pos = 0
        while True:
            idx = lowered.find(search_text, start_pos)
            if idx < 0:
                break
            end_pos = idx + len(search_text)
            if not any(occupied[idx:end_pos]):
                # Respect word boundaries for pure ASCII edges so substrings inside words never match.
                left_ok = (
                    idx == 0
                    or not search_text[0].isascii()
                    or not search_text[0].isalnum()
                    or not lowered[idx - 1].isascii()
                    or not lowered[idx - 1].isalnum()
                )
                right_ok = (
                    end_pos >= len(lowered)
                    or not search_text[-1].isascii()
                    or not search_text[-1].isalnum()
                    or not lowered[end_pos].isascii()
                    or not lowered[end_pos].isalnum()
                )
                if left_ok and right_ok:
                    for pos in range(idx, end_pos):
                        occupied[pos] = True
                    matches.append((idx, end_pos, fid, text[idx:end_pos]))
            start_pos = idx + 1

    if not matches:
        return [VoiceoverSegment(kind="connective", text=text)]

    matches.sort(key=lambda item: item[0])
    segments: list[VoiceoverSegment] = []
    cursor = 0
    for start_pos, end_pos, fid, slice_text in matches:
        if start_pos > cursor:
            segments.append(
                VoiceoverSegment(kind="connective", text=text[cursor:start_pos])
            )
        segments.append(VoiceoverSegment(kind="claim", text=slice_text, fact_id=fid))
        cursor = end_pos
    if cursor < len(text):
        segments.append(VoiceoverSegment(kind="connective", text=text[cursor:]))
    return segments


def validate_embedded_claim_unit(
    *,
    voiceover: str,
    segments: Sequence[VoiceoverSegment | Mapping[str, object]] | None,
    product_claims: Sequence[str],
    supported_fact_ids: Sequence[UUID],
    facts: Mapping[UUID, ProductFact],
    selected_fact_ids: AbstractSet[UUID] | None = None,
    snapshot_id: UUID | None = None,
    path_prefix: str,
    language: str | None = None,
    market_code: str | None = None,
    allowed_product_names: Sequence[str] = (),
    require_segments: bool = True,
    localized_claims: Mapping[UUID, str] | None = None,
) -> tuple[list[ValidationFinding], list[tuple[str, ProductFact]]]:
    """L1 + L2 embedded-claim validator shared by script validation and fact_gate (all 3 stages)."""
    findings: list[ValidationFinding] = []
    matched_claims: list[tuple[str, ProductFact]] = []

    parsed_segments, parse_findings = _parse_voiceover_segments(
        segments, path_prefix=path_prefix
    )
    findings.extend(parse_findings)

    if not parsed_segments:
        if require_segments:
            findings.append(
                _finding(
                    "FACT_DECLARATION_REQUIRED",
                    f"{path_prefix}.voiceover_segments",
                    "embedded_claim mode requires non-empty voiceover_segments",
                    voiceover,
                )
            )
            return findings, []
        if not voiceover.strip():
            return findings, []
        candidates: list[tuple[UUID, str]] = []
        source_ids = (
            list(selected_fact_ids)
            if selected_fact_ids is not None
            else list(facts.keys())
        )
        for fid in source_ids:
            fact = facts.get(fid)
            if fact is None or fact.status not in {FactStatus.CONFIRMED, FactStatus.LOCKED}:
                continue
            claim_text = localized_claims.get(fid) if localized_claims else fact.claim
            if claim_text and claim_text.strip():
                candidates.append((fid, claim_text.strip()))
        parsed_segments = derive_embedded_segments(
            voiceover, candidate_claims=candidates
        )

    # L1: Concatenation equality check (exact / space-joined / smart-joined).
    norm_vo = normalize_claim(voiceover)
    raw_concat = "".join(seg.text for seg in parsed_segments)
    space_concat = " ".join(seg.text.strip() for seg in parsed_segments if seg.text.strip())
    smart_concat = join_voiceover_segments(parsed_segments)
    if norm_vo not in {
        normalize_claim(raw_concat),
        normalize_claim(space_concat),
        normalize_claim(smart_concat),
    }:
        findings.append(
            _finding(
                "FACT_RENDER_MISMATCH",
                f"{path_prefix}.voiceover_segments",
                "voiceover_segments must concatenate exactly to voiceover",
                voiceover,
            )
        )

    declared_claims_norm = {
        normalize_claim(item) for item in product_claims if item.strip()
    }
    supported_set = set(supported_fact_ids)

    for seg_idx, seg in enumerate(parsed_segments):
        seg_path = f"{path_prefix}.voiceover_segments[{seg_idx}].text"
        if seg.kind == "connective":
            findings.extend(
                validate_non_claim_connective(
                    seg.text,
                    path=seg_path,
                    language=language,
                    market_code=market_code,
                    allowed_product_names=allowed_product_names,
                )
            )
            continue

        # kind == "claim": strict L1 anchor verification.
        norm_seg = normalize_claim(seg.text)
        if not norm_seg or norm_seg not in norm_vo:
            findings.append(
                _finding(
                    "FACT_RENDER_MISMATCH",
                    seg_path,
                    "claim segment must appear contiguously verbatim inside voiceover",
                    seg.text,
                )
            )
        if seg.fact_id is None:
            findings.append(
                _finding(
                    "FACT_UNSUPPORTED",
                    f"{path_prefix}.voiceover_segments[{seg_idx}].fact_id",
                    "claim segment requires a confirmed fact_id",
                    seg.text,
                )
            )
            continue
        fact = facts.get(seg.fact_id)
        if fact is None:
            findings.append(
                _finding(
                    "FACT_NOT_FOUND",
                    f"{path_prefix}.voiceover_segments[{seg_idx}].fact_id",
                    "claim segment fact_id does not exist",
                    str(seg.fact_id),
                )
            )
            continue
        if snapshot_id is not None and fact.snapshot_id != snapshot_id:
            findings.append(
                _finding(
                    "FACT_WRONG_SNAPSHOT",
                    f"{path_prefix}.voiceover_segments[{seg_idx}].fact_id",
                    "claim segment fact belongs to a different snapshot",
                    str(seg.fact_id),
                )
            )
            continue
        if fact.status not in {FactStatus.CONFIRMED, FactStatus.LOCKED}:
            findings.append(
                _finding(
                    "FACT_UNCONFIRMED",
                    f"{path_prefix}.voiceover_segments[{seg_idx}].fact_id",
                    "claim segment fact must be confirmed or locked",
                    str(seg.fact_id),
                )
            )
            continue
        if selected_fact_ids is not None and seg.fact_id not in selected_fact_ids:
            findings.append(
                _finding(
                    "FACT_UNSUPPORTED",
                    f"{path_prefix}.voiceover_segments[{seg_idx}].fact_id",
                    "claim segment fact is not in the project's bound selected_fact_ids",
                    str(seg.fact_id),
                )
            )
            continue
        if localized_claims is not None:
            expected_claim = localized_claims.get(seg.fact_id)
            if expected_claim is None or not expected_claim.strip():
                findings.append(
                    _finding(
                        "FACT_TRANSLATION_UNCONFIRMED",
                        seg_path,
                        f"bound fact {seg.fact_id} has no human-confirmed translation",
                        fact.claim,
                    )
                )
                continue
        else:
            expected_claim = fact.claim
        if norm_seg != normalize_claim(expected_claim):
            findings.append(
                _finding(
                    "FACT_CLAIM_MISMATCH",
                    seg_path,
                    "claim segment must match the confirmed fact claim verbatim",
                    seg.text,
                )
            )
            continue
        if declared_claims_norm and norm_seg not in declared_claims_norm:
            findings.append(
                _finding(
                    "FACT_RENDER_MISMATCH",
                    seg_path,
                    "claim segment must be declared in product_claims",
                    seg.text,
                )
            )
            continue
        if supported_set and seg.fact_id not in supported_set:
            findings.append(
                _finding(
                    "FACT_UNSUPPORTED",
                    f"{path_prefix}.voiceover_segments[{seg_idx}].fact_id",
                    "claim segment fact_id must be listed in supported_fact_ids",
                    str(seg.fact_id),
                )
            )
            continue
        matched_claims.append((seg.text, fact))

    # Ensure every declared product claim matches a referenced confirmed fact.
    if product_claims and require_segments:
        for claim_idx, claim in enumerate(product_claims):
            claim_path = f"{path_prefix}.product_claims[{claim_idx}]"
            if not supported_fact_ids:
                findings.append(
                    _finding(
                        "FACT_UNSUPPORTED",
                        claim_path,
                        "product claim requires a supported fact",
                        claim,
                    )
                )
                continue
            ref_facts = [
                fact for fid in supported_fact_ids if (fact := facts.get(fid)) is not None
            ]
            if ref_facts and all(
                normalize_claim(
                    localized_claims.get(fact.id, fact.claim)
                    if localized_claims is not None
                    else fact.claim
                )
                != normalize_claim(claim)
                for fact in ref_facts
            ):
                findings.append(
                    _finding(
                        "FACT_CLAIM_MISMATCH",
                        claim_path,
                        "declared product claim must exactly match a referenced fact",
                        claim,
                    )
                )

    return findings, matched_claims


def validate_bound_claim_unit(
    *,
    rendered_fields: Mapping[str, str],
    product_claims: Sequence[str],
    supported_fact_ids: Sequence[UUID],
    facts: Mapping[UUID, ProductFact],
    snapshot_id: UUID | None,
    path_prefix: str,
) -> list[ValidationFinding]:
    """Validate one unit's rendered text against declared claims and bound facts.

    Shared by the script validator and the video pipeline fact gate so both
    enforce identical claim-to-fact semantics without diverging rules.
    """
    findings: list[ValidationFinding] = []
    if not product_claims:
        findings.append(
            _finding(
                "FACT_DECLARATION_REQUIRED",
                f"{path_prefix}.product_claims",
                "each shot must declare its rendered product claim",
            )
        )
        return findings

    normalized_claims = {normalize_claim(item) for item in product_claims}
    for field, value in rendered_fields.items():
        rendered = value.strip()
        if rendered and normalize_claim(rendered) not in normalized_claims:
            findings.append(
                _finding(
                    "FACT_RENDER_MISMATCH",
                    f"{path_prefix}.{field}",
                    f"{field} must exactly match a declared product claim",
                    rendered,
                )
            )

    for claim_index, claim in enumerate(product_claims):
        claim_path = f"{path_prefix}.product_claims[{claim_index}]"
        if not supported_fact_ids:
            findings.append(
                _finding(
                    "FACT_UNSUPPORTED",
                    claim_path,
                    "product claim requires a supported fact",
                    claim,
                )
            )
            continue
        for fact_id in supported_fact_ids:
            fact = facts.get(fact_id)
            if fact is None:
                findings.append(
                    _finding(
                        "FACT_NOT_FOUND",
                        claim_path,
                        "supported fact does not exist",
                        str(fact_id),
                    )
                )
            elif snapshot_id is not None and fact.snapshot_id != snapshot_id:
                findings.append(
                    _finding(
                        "FACT_WRONG_SNAPSHOT",
                        claim_path,
                        "fact belongs to a different snapshot",
                        str(fact_id),
                    )
                )
            elif fact.status not in {FactStatus.CONFIRMED, FactStatus.LOCKED}:
                findings.append(
                    _finding(
                        "FACT_UNCONFIRMED",
                        claim_path,
                        "fact must be confirmed or locked",
                        str(fact_id),
                    )
                )
        referenced_facts = [
            fact for fact_id in supported_fact_ids if (fact := facts.get(fact_id)) is not None
        ]
        if referenced_facts and all(
            normalize_claim(fact.claim) != normalize_claim(claim)
            for fact in referenced_facts
        ):
            findings.append(
                _finding(
                    "FACT_CLAIM_MISMATCH",
                    claim_path,
                    "declared product claim must exactly match a referenced fact",
                    claim,
                )
            )
    return findings


def validate_excluded_text(
    fields: Sequence[tuple[str, str]],
    excluded_facts: Mapping[UUID, ProductFact],
) -> list[ValidationFinding]:
    findings: list[ValidationFinding] = []
    normalized_claims = {
        normalize_claim(fact.claim): fact.claim
        for fact in excluded_facts.values()
        if normalize_claim(fact.claim)
    }
    if not normalized_claims:
        return findings
    for path, value in fields:
        normalized_value = normalize_claim(value)
        for normalized_claim, claim in normalized_claims.items():
            if normalized_claim in normalized_value:
                findings.append(
                    _finding(
                        "FACT_EXCLUDED",
                        path,
                        "visible script text must not render an excluded fact",
                        claim,
                    )
                )
    return findings


def validate_prohibited_text(
    fields: Sequence[tuple[str, str]],
    *,
    market_code: str | None = None,
) -> list[ValidationFinding]:
    rules = list(_PROHIBITED_RULES)
    if market_code:
        region_key = market_code.strip().upper()
        rules.extend(MARKET_PROHIBITED_RULES.get(region_key, ()))
    findings: list[ValidationFinding] = []
    for path, text in fields:
        for rule_id, pattern in rules:
            match = pattern.search(text)
            if match:
                findings.append(
                    _finding(rule_id, path, "prohibited claim detected", match.group(0))
                )
    return findings


def _validate_timeline(
    draft: ScriptDraft,
    *,
    speaking_rate_max: float | None = None,
    embedded_mode: bool = False,
) -> list[ValidationFinding]:
    if not draft.shots:
        return []

    findings: list[ValidationFinding] = []
    first = draft.shots[0]
    if abs(first.start_seconds) > 0.001:
        findings.append(_finding("TIMELINE_START", "shots[0].start_seconds", "timeline must start at 0"))

    for index, shot in enumerate(draft.shots):
        if shot.end_seconds <= shot.start_seconds:
            findings.append(_finding("TIMELINE_DURATION", f"shots[{index}]", "shot duration must be positive"))
            continue

        if index:
            previous = draft.shots[index - 1]
            if shot.start_seconds < previous.end_seconds:
                findings.append(_finding("TIMELINE_OVERLAP", f"shots[{index}].start_seconds", "shots must not overlap"))
            elif shot.start_seconds - previous.end_seconds > 0.1:
                findings.append(_finding("TIMELINE_GAP", f"shots[{index}].start_seconds", "shot gap must not exceed 0.1 seconds"))

        duration = shot.end_seconds - shot.start_seconds
        if embedded_mode:
            within, _est, _budget = check_shot_voiceover_budget(
                shot.voiceover,
                duration_seconds=duration,
                language=draft.language,
                speaking_rate_max=speaking_rate_max,
            )
            if not within:
                findings.append(
                    _finding(
                        "VOICEOVER_OVER_BUDGET",
                        f"shots[{index}].voiceover",
                        "voiceover exceeds the shot speaking-rate budget (reserving 0.25s breath margin)",
                    )
                )
        else:
            units = _spoken_units(shot.voiceover, draft.language)
            rate = speaking_rate_max or (
                4.0 if draft.language.lower().startswith("zh") else 2.5
            )
            if units / rate > duration:
                findings.append(
                    _finding(
                        (
                            "VOICEOVER_RATE_EXCEEDED"
                            if speaking_rate_max is not None
                            else "VOICEOVER_TOO_LONG"
                        ),
                        f"shots[{index}].voiceover",
                        "voiceover exceeds the pattern speaking-rate budget",
                    )
                )

    if abs(draft.shots[-1].end_seconds - draft.target_duration_seconds) > 0.5:
        findings.append(_finding("TIMELINE_END", f"shots[{len(draft.shots) - 1}].end_seconds", "timeline must end within 0.5 seconds of target"))
    return findings


def _validate_factuality(
    draft: ScriptDraft,
    facts: Mapping[UUID, ProductFact],
    *,
    embedded_mode: bool = False,
    market_code: str | None = None,
    allowed_product_names: Sequence[str] = (),
) -> list[ValidationFinding]:
    findings: list[ValidationFinding] = []
    for shot_index, shot in enumerate(draft.shots):
        if embedded_mode:
            shot_findings, _ = validate_embedded_claim_unit(
                voiceover=shot.voiceover,
                segments=shot.voiceover_segments,
                product_claims=shot.product_claims,
                supported_fact_ids=shot.supported_fact_ids,
                facts=facts,
                snapshot_id=draft.snapshot_id,
                path_prefix=f"shots[{shot_index}]",
                language=draft.language,
                market_code=market_code,
                allowed_product_names=allowed_product_names,
                require_segments=True,
            )
            findings.extend(shot_findings)
            if shot.caption.strip():
                cap_findings, _ = validate_embedded_claim_unit(
                    voiceover=shot.caption,
                    segments=None,
                    product_claims=shot.product_claims,
                    supported_fact_ids=shot.supported_fact_ids,
                    facts=facts,
                    snapshot_id=draft.snapshot_id,
                    path_prefix=f"shots[{shot_index}].caption",
                    language=draft.language,
                    market_code=market_code,
                    allowed_product_names=allowed_product_names,
                    require_segments=False,
                )
                findings.extend(cap_findings)
        else:
            findings.extend(
                validate_bound_claim_unit(
                    rendered_fields={
                        "voiceover": shot.voiceover,
                        "caption": shot.caption,
                    },
                    product_claims=shot.product_claims,
                    supported_fact_ids=shot.supported_fact_ids,
                    facts=facts,
                    snapshot_id=draft.snapshot_id,
                    path_prefix=f"shots[{shot_index}]",
                )
            )
    return findings


def _validate_prohibited_claims(draft: ScriptDraft) -> list[ValidationFinding]:
    return validate_prohibited_text(_visible_text_fields(draft))


def _visible_text_fields(draft: ScriptDraft) -> list[tuple[str, str]]:
    fields: list[tuple[str, str]] = []
    fields.extend((f"phases[{index}].purpose", phase.purpose) for index, phase in enumerate(draft.phases))
    for shot_index, shot in enumerate(draft.shots):
        fields.extend(
            (f"shots[{shot_index}].{field}", getattr(shot, field))
            for field in ("voiceover", "visual", "action", "caption", "acceptance_shot")
        )
        if shot.camera is not None and shot.camera.strip():
            fields.append((f"shots[{shot_index}].camera", shot.camera))
        for seg_index, seg in enumerate(shot.voiceover_segments):
            if seg.text.strip():
                fields.append((f"shots[{shot_index}].voiceover_segments[{seg_index}].text", seg.text))
        if shot.promotion is not None:
            fields.append((f"shots[{shot_index}].promotion.text", shot.promotion.text))
        fields.extend(
            (f"shots[{shot_index}].product_claims[{claim_index}]", claim)
            for claim_index, claim in enumerate(shot.product_claims)
        )
    for field in ("titles", "tags", "shooting_list"):
        fields.extend(
            (f"{field}[{index}]", value)
            for index, value in enumerate(getattr(draft, field))
        )
    return fields


def _validate_promotion_slot(
    draft: ScriptDraft,
    *,
    promotion: PromotionRender | None,
    pattern_definition: CompiledPatternDefinition | None,
) -> list[ValidationFinding]:
    findings: list[ValidationFinding] = []
    expected_index = len(draft.shots) - 1
    allows_promotion = (
        pattern_definition is not None
        and pattern_definition.cta_policy.mode == "server_promotion_final_cta"
    )
    for index, shot in enumerate(draft.shots):
        if promotion is None:
            if shot.promotion is not None:
                findings.append(
                    _finding("PROMOTION_UNAUTHORIZED", f"shots[{index}].promotion", "no promotion is authorized")
                )
            continue
        if not allows_promotion or index != expected_index or shot.role != "cta":
            if shot.promotion is not None or (allows_promotion and index == expected_index):
                findings.append(
                    _finding("PROMOTION_SLOT_INVALID", f"shots[{index}].promotion", "promotion is permitted only in the final CTA shot")
                )
            continue
        if shot.promotion != promotion:
            findings.append(
                _finding("PROMOTION_RENDER_MISMATCH", f"shots[{index}].promotion", "promotion must match the server-rendered fact")
            )
    return findings


def _validate_excluded_facts(
    draft: ScriptDraft, excluded_facts: Mapping[UUID, ProductFact]
) -> list[ValidationFinding]:
    return validate_excluded_text(_visible_text_fields(draft), excluded_facts)


def _validate_creative_contract(
    draft: ScriptDraft,
    *,
    creative_pattern_key: str | None,
    phase_sequence: tuple[str, ...] | None,
    pattern_definition: CompiledPatternDefinition | None,
) -> list[ValidationFinding]:
    findings: list[ValidationFinding] = []
    if pattern_definition is not None:
        expected_phase_sequence = list(pattern_definition.phase_sequence)
        expected_shot_phase_sequence = [
            shot.phase_key for shot in pattern_definition.shots
        ]
        expected_shot_roles = list(pattern_definition.shot_roles)
        if [phase.key for phase in draft.phases] != expected_phase_sequence:
            findings.append(
                _finding(
                    "CREATIVE_PATTERN_MISMATCH",
                    "phases",
                    "phase sequence must exactly match the persisted creative pattern",
                )
            )
        if [shot.phase_key for shot in draft.shots] != expected_shot_phase_sequence:
            findings.append(
                _finding(
                    "CREATIVE_SHOT_PLAN_MISMATCH",
                    "shots",
                    "shot phase order must exactly match the compiled pattern plan",
                )
            )
        if [shot.role for shot in draft.shots] != expected_shot_roles:
            findings.append(
                _finding(
                    "CREATIVE_SHOT_PLAN_MISMATCH",
                    "shots",
                    "shot roles must exactly match the compiled pattern plan",
                )
            )
        total_weight = sum(item.budget_weight for item in pattern_definition.shots)
        for index, shot in enumerate(draft.shots):
            if index >= len(pattern_definition.shots):
                break
            expected_duration = (
                draft.target_duration_seconds
                * pattern_definition.shots[index].budget_weight
                / total_weight
            )
            if abs((shot.end_seconds - shot.start_seconds) - expected_duration) > 0.5:
                findings.append(
                    _finding(
                        "TIMELINE_BUDGET_MISMATCH",
                        f"shots[{index}]",
                        "shot duration must match the compiled pattern budget",
                    )
                )
        expected_purposes = [phase.purpose for phase in pattern_definition.phases]
        allowed_phase_keys: set[str] | frozenset[str] = set(expected_phase_sequence)
        copy = pattern_definition.server_owned_copy
        preserve_visuals = (
            pattern_definition.is_v2_contract
            or pattern_definition.preserve_shot_visuals
        )
        expected_shot_fields = (
            {}
            if preserve_visuals
            else {
                "visual": copy.visual,
                "action": copy.action,
                "acceptance_shot": copy.acceptance_shot,
            }
        )
        allowed_tags: set[str] | frozenset[str] = {pattern_definition.key, copy.tag_suffix}
        allowed_shooting_list = set(copy.shooting_list)
    else:
        expected_purposes = []
        allowed_phase_keys = set(phase_sequence) if phase_sequence else SAFE_PHASE_KEYS
        expected_shot_fields = {
            "visual": SAFE_VISUAL,
            "action": SAFE_ACTION,
            "acceptance_shot": SAFE_ACCEPTANCE_SHOT,
        }
        allowed_tags = (
            {creative_pattern_key, SAFE_TAG}
            if creative_pattern_key is not None
            else SAFE_PATTERN_KEYS | {SAFE_TAG}
        )
        allowed_shooting_list = set(SAFE_SHOOTING_LIST)
    if pattern_definition is None and phase_sequence is not None:
        if [phase.key for phase in draft.phases] != list(phase_sequence):
            findings.append(
                _finding(
                    "CREATIVE_PATTERN_MISMATCH",
                    "phases",
                    "phase sequence must exactly match the persisted creative pattern",
                )
            )
        if [shot.phase_key for shot in draft.shots] != list(phase_sequence):
            findings.append(
                _finding(
                    "CREATIVE_PATTERN_MISMATCH",
                    "shots",
                    "shot phase order must exactly match the persisted creative pattern",
                )
            )
    for index, phase in enumerate(draft.phases):
        if phase.key not in allowed_phase_keys:
            findings.append(
                _finding(
                    "CREATIVE_FIELD_UNTRUSTED",
                    f"phases[{index}].key",
                    "phase key must come from the server-owned creative contract",
                    phase.key,
                )
            )
        elif phase.purpose != (
            expected_purposes[index]
            if pattern_definition is not None and index < len(expected_purposes)
            else safe_phase_purpose(phase.key)
        ):
            findings.append(
                _finding(
                    "CREATIVE_FIELD_UNTRUSTED",
                    f"phases[{index}].purpose",
                    "phase purpose must come from the server-owned creative contract",
                    phase.purpose,
                )
            )

    for index, shot in enumerate(draft.shots):
        for field, expected in expected_shot_fields.items():
            value = getattr(shot, field)
            if value != expected:
                findings.append(
                    _finding(
                        "CREATIVE_FIELD_UNTRUSTED",
                        f"shots[{index}].{field}",
                        f"{field} must come from the server-owned creative contract",
                        value,
                    )
                )

    for index, title in enumerate(draft.titles):
        title_is_server_owned = (
            title == pattern_definition.server_owned_copy.title
            if pattern_definition is not None
            else SAFE_TITLE_PATTERN.fullmatch(title) is not None
        )
        if not title_is_server_owned:
            findings.append(
                _finding(
                    "CREATIVE_FIELD_UNTRUSTED",
                    f"titles[{index}]",
                    "title must come from the server-owned creative contract",
                    title,
                )
            )
    for index, tag in enumerate(draft.tags):
        if tag not in allowed_tags:
            findings.append(
                _finding(
                    "CREATIVE_FIELD_UNTRUSTED",
                    f"tags[{index}]",
                    "tag must come from the server-owned creative contract",
                    tag,
                )
            )
    for index, item in enumerate(draft.shooting_list):
        if item not in allowed_shooting_list:
            findings.append(
                _finding(
                    "CREATIVE_FIELD_UNTRUSTED",
                    f"shooting_list[{index}]",
                    "shooting-list item must come from the server-owned creative contract",
                    item,
                )
            )
    return findings


def validate_script(
    draft: ScriptDraft,
    facts: Mapping[UUID, ProductFact],
    *,
    excluded_facts: Mapping[UUID, ProductFact] | None = None,
    creative_pattern_key: str | None = None,
    phase_sequence: tuple[str, ...] | None = None,
    pattern_definition: CompiledPatternDefinition | None = None,
    promotion: PromotionRender | None = None,
    market_code: str | None = None,
    allowed_product_names: Sequence[str] = (),
) -> ValidationReport:
    compiled_pattern = (
        pattern_definition
        if pattern_definition is not None and pattern_definition.is_compiled_contract
        else None
    )
    embedded_mode = draft.voiceover_mode == "embedded_claim" or (
        compiled_pattern is not None
        and (
            compiled_pattern.is_v2_contract
            or compiled_pattern.voiceover_mode == "embedded_claim"
        )
    )
    legacy_phase_sequence = (
        pattern_definition.phase_sequence
        if pattern_definition is not None and not pattern_definition.is_compiled_contract
        else phase_sequence
    )
    legacy_pattern_key = (
        pattern_definition.key
        if pattern_definition is not None and not pattern_definition.is_compiled_contract
        else creative_pattern_key
    )
    findings = [
        *_validate_structure(draft),
        *_validate_timeline(
            draft,
            speaking_rate_max=(
                compiled_pattern.speaking_rate.max
                if compiled_pattern is not None
                else None
            ),
            embedded_mode=embedded_mode,
        ),
        *_validate_factuality(
            draft,
            facts,
            embedded_mode=embedded_mode,
            market_code=market_code,
            allowed_product_names=allowed_product_names,
        ),
        *_validate_excluded_facts(draft, excluded_facts or {}),
        *_validate_creative_contract(
            draft,
            creative_pattern_key=legacy_pattern_key,
            phase_sequence=legacy_phase_sequence,
            pattern_definition=compiled_pattern,
        ),
        *_validate_promotion_slot(
            draft,
            promotion=promotion,
            pattern_definition=compiled_pattern,
        ),
        *_validate_prohibited_claims(draft),
    ]
    return ValidationReport(findings=sorted(findings, key=lambda item: (item.path, item.rule_id)))
