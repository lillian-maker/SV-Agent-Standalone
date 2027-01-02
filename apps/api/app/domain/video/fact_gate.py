"""Fact-ledger gate for the S1-S5+FAST video pipeline.

Reuses the shared pure validators from ``app.domain.scripts.validation`` so the
script workflow and video pipeline enforce identical claim-to-fact, deny-set,
and prohibited-claim rules.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from app.domain.products.entities import FactStatus, ProductFact, ProductSnapshot
from app.domain.scripts.connective_rules import extract_product_name_tokens
from app.domain.scripts.models import ValidationFinding, VoiceoverMode, VoiceoverSegment
from app.domain.scripts.validation import (
    check_shot_voiceover_budget,
    normalize_claim,
    validate_bound_claim_unit,
    validate_embedded_claim_unit,
    validate_excluded_text,
    validate_prohibited_text,
)
from app.domain.video.scenes import StepKey

FactGateStage = Literal["preflight", "script", "voiceover", "subtitle"]


def normalize_localized_claim(value: str, *, locale: str | None = None) -> str:
    """Exact-match claim normalization with NFKC and shared trailing punctuation stripping."""
    del locale
    return normalize_claim(unicodedata.normalize("NFKC", value))


@dataclass(frozen=True, slots=True)
class FactSnapshotBundle:
    product_id: UUID
    snapshot: ProductSnapshot
    selected_facts: Mapping[UUID, ProductFact]
    excluded_facts: Mapping[UUID, ProductFact]
    all_snapshot_facts: Mapping[UUID, ProductFact]
    locale: str = "zh-CN"
    source_locale: str = "zh-CN"
    confirmed_translations: Mapping[UUID, str] | None = None
    market_code: str | None = None

    @property
    def is_translated_locale(self) -> bool:
        return self.locale.strip().lower() != self.source_locale.strip().lower()

    @property
    def confirm_path(self) -> str:
        return f"/products/{self.product_id}"


@dataclass(frozen=True, slots=True)
class FactGateFinding:
    stage: FactGateStage
    path: str
    rule_id: str
    message: str
    offending_text: str | None
    missing_fact_id: str | None
    missing_fact_claim: str | None
    missing_fact_status: str | None
    confirm_path: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "path": self.path,
            "rule_id": self.rule_id,
            "message": self.message,
            "offending_text": self.offending_text,
            "missing_fact_id": self.missing_fact_id,
            "missing_fact_claim": self.missing_fact_claim,
            "missing_fact_status": self.missing_fact_status,
            "confirm_path": self.confirm_path,
        }


@dataclass(frozen=True, slots=True)
class FactGateClaim:
    stage: FactGateStage
    step_key: str
    location: str
    claim_text: str
    fact_id: str
    fact_snapshot_id: str
    fact_claim_type: str
    fact_status: str
    evidence_kind: str
    evidence_locator: str
    evidence_excerpt: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "step_key": self.step_key,
            "location": self.location,
            "claim_text": self.claim_text,
            "fact_id": self.fact_id,
            "fact_snapshot_id": self.fact_snapshot_id,
            "fact_claim_type": self.fact_claim_type,
            "fact_status": self.fact_status,
            "evidence": {
                "kind": self.evidence_kind,
                "locator": self.evidence_locator,
                "excerpt": self.evidence_excerpt,
            },
        }


@dataclass(frozen=True, slots=True)
class FactGateResult:
    passed: bool
    stage: FactGateStage
    fact_snapshot_id: str | None
    product_id: str | None
    confirm_path: str | None
    claims: tuple[FactGateClaim, ...]
    findings: tuple[FactGateFinding, ...]
    binding_mode: str = "bound"
    warnings: tuple[FactGateFinding, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "stage": self.stage,
            "binding_mode": self.binding_mode,
            "product_id": self.product_id,
            "fact_snapshot_id": self.fact_snapshot_id,
            "confirm_path": self.confirm_path,
            "claims": [claim.to_dict() for claim in self.claims],
            "findings": [finding.to_dict() for finding in self.findings],
            "warnings": [warning.to_dict() for warning in self.warnings],
        }


def _claim_record(
    *,
    stage: FactGateStage,
    step_key: str,
    location: str,
    claim_text: str,
    fact: ProductFact,
) -> FactGateClaim:
    return FactGateClaim(
        stage=stage,
        step_key=step_key,
        location=location,
        claim_text=claim_text,
        fact_id=str(fact.id),
        fact_snapshot_id=str(fact.snapshot_id),
        fact_claim_type=fact.claim_type,
        fact_status=fact.status.value,
        evidence_kind=fact.evidence_kind,
        evidence_locator=fact.evidence_locator,
        evidence_excerpt=fact.evidence_excerpt,
    )


def _match_snapshot_fact_by_text(
    offending_text: str | None,
    all_facts: Mapping[UUID, ProductFact],
) -> ProductFact | None:
    if not offending_text:
        return None
    normalized = normalize_claim(offending_text)
    if not normalized:
        return None
    # Prefer exact claim matches, then substring matches against unconfirmed facts.
    for fact in all_facts.values():
        if normalize_claim(fact.claim) == normalized:
            return fact
    for fact in all_facts.values():
        fact_norm = normalize_claim(fact.claim)
        if fact_norm and (fact_norm in normalized or normalized in fact_norm):
            return fact
    return None


def _enrich_finding(
    finding: ValidationFinding,
    *,
    stage: FactGateStage,
    bundle: FactSnapshotBundle,
    fallback_text: str | None = None,
) -> FactGateFinding:
    offending = fallback_text if fallback_text is not None else finding.evidence
    matched: ProductFact | None = None

    if finding.rule_id in {"FACT_UNCONFIRMED", "FACT_WRONG_SNAPSHOT"} and finding.evidence:
        try:
            matched = bundle.all_snapshot_facts.get(UUID(finding.evidence))
        except ValueError:
            matched = None
    if matched is None:
        matched = _match_snapshot_fact_by_text(offending, bundle.all_snapshot_facts)

    message = finding.message
    if matched is not None and matched.status not in {FactStatus.CONFIRMED, FactStatus.LOCKED}:
        message = (
            f"{finding.message} (fact status is '{matched.status.value}'; "
            f"confirm it at {bundle.confirm_path})"
        )
    elif matched is None and finding.rule_id.startswith("FACT_"):
        message = (
            f"{finding.message} (no matching confirmed fact in snapshot; "
            f"add and confirm it at {bundle.confirm_path})"
        )

    return FactGateFinding(
        stage=stage,
        path=finding.path,
        rule_id=finding.rule_id,
        message=message,
        offending_text=offending,
        missing_fact_id=str(matched.id) if matched is not None else None,
        missing_fact_claim=matched.claim if matched is not None else None,
        missing_fact_status=matched.status.value if matched is not None else None,
        confirm_path=bundle.confirm_path,
    )


def _parse_fact_ids(
    raw_ids: object,
    *,
    stage: FactGateStage,
    path_prefix: str,
    bundle: FactSnapshotBundle,
    fallback_text: str | None,
) -> tuple[list[UUID], list[FactGateFinding]]:
    if not isinstance(raw_ids, list):
        return [], [
            FactGateFinding(
                stage=stage,
                path=f"{path_prefix}.supported_fact_ids",
                rule_id="FACT_UNSUPPORTED",
                message="supported_fact_ids must be a list of fact UUIDs",
                offending_text=fallback_text,
                missing_fact_id=None,
                missing_fact_claim=None,
                missing_fact_status=None,
                confirm_path=bundle.confirm_path,
            )
        ]
    parsed: list[UUID] = []
    findings: list[FactGateFinding] = []
    for raw_id in raw_ids:
        if not isinstance(raw_id, str):
            findings.append(
                FactGateFinding(
                    stage=stage,
                    path=f"{path_prefix}.supported_fact_ids",
                    rule_id="FACT_NOT_FOUND",
                    message="supported fact id must be a UUID string",
                    offending_text=str(raw_id),
                    missing_fact_id=None,
                    missing_fact_claim=None,
                    missing_fact_status=None,
                    confirm_path=bundle.confirm_path,
                )
            )
            continue
        try:
            parsed.append(UUID(raw_id))
        except ValueError:
            findings.append(
                FactGateFinding(
                    stage=stage,
                    path=f"{path_prefix}.supported_fact_ids",
                    rule_id="FACT_NOT_FOUND",
                    message="supported fact id is not a valid UUID",
                    offending_text=raw_id,
                    missing_fact_id=None,
                    missing_fact_claim=None,
                    missing_fact_status=None,
                    confirm_path=bundle.confirm_path,
                )
            )
    return parsed, findings


def _collect_consumer_visible_text_fields_for_script(
    data: Mapping[str, Any],
) -> list[tuple[str, str]]:
    """Fields that can be spoken, rendered, displayed, or published to consumers."""
    fields: list[tuple[str, str]] = []
    for key in ("voiceover", "prompt", "title", "caption", "on_screen_text"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            fields.append((key, val))
    for list_key in ("titles", "tags", "product_claims"):
        values = data.get(list_key)
        if isinstance(values, list):
            for idx, item in enumerate(values):
                if isinstance(item, str) and item.strip():
                    fields.append((f"{list_key}[{idx}]", item))
    shots = data.get("shots")
    if isinstance(shots, list):
        for idx, shot in enumerate(shots):
            if not isinstance(shot, Mapping):
                continue
            for key in ("voiceover", "caption", "on_screen_text", "visual", "action", "camera"):
                val = shot.get(key)
                if isinstance(val, str) and val.strip():
                    fields.append((f"shots[{idx}].{key}", val))
            raw_segments = shot.get("voiceover_segments")
            if isinstance(raw_segments, list):
                for sidx, seg in enumerate(raw_segments):
                    if isinstance(seg, Mapping):
                        seg_text = seg.get("text")
                        if isinstance(seg_text, str) and seg_text.strip():
                            fields.append(
                                (f"shots[{idx}].voiceover_segments[{sidx}].text", seg_text)
                            )
            claims = shot.get("product_claims")
            if isinstance(claims, list):
                for cidx, claim in enumerate(claims):
                    if isinstance(claim, str) and claim.strip():
                        fields.append((f"shots[{idx}].product_claims[{cidx}]", claim))
    return fields


def _collect_internal_note_fields_for_script(
    data: Mapping[str, Any],
) -> list[tuple[str, str]]:
    """Internal planning/commentary fields not rendered directly to consumers."""
    fields: list[tuple[str, str]] = []
    for key in ("summary", "notes"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            fields.append((key, val))
    items = data.get("items")
    if isinstance(items, list):
        for idx, item in enumerate(items):
            if isinstance(item, str) and item.strip():
                fields.append((f"items[{idx}]", item))
    return fields


def _collect_text_fields_for_script(data: Mapping[str, Any]) -> list[tuple[str, str]]:
    return [
        *_collect_consumer_visible_text_fields_for_script(data),
        *_collect_internal_note_fields_for_script(data),
    ]


def _matching_fact_for_claim(
    claim_text: str,
    candidate_fact_ids: Sequence[UUID],
    selected_facts: Mapping[UUID, ProductFact],
) -> ProductFact | None:
    target = normalize_claim(claim_text)
    for fact_id in candidate_fact_ids:
        fact = selected_facts.get(fact_id)
        if fact is not None and normalize_claim(fact.claim) == target:
            return fact
    return None


def validate_script_step_output(
    *,
    step_key: StepKey,
    data: Mapping[str, Any],
    bundle: FactSnapshotBundle,
    upstream_shots: Sequence[Mapping[str, Any]] | None = None,
    voiceover_mode: VoiceoverMode | None = None,
) -> FactGateResult:
    """Validate script, remix_script, storyboards, or bound fast_draft outputs."""
    stage: FactGateStage = "script"
    findings: list[FactGateFinding] = []
    claims: list[FactGateClaim] = []
    resolved_mode: VoiceoverMode = (
        voiceover_mode
        if voiceover_mode in {"strict_verbatim", "embedded_claim"}
        else (
            "embedded_claim"
            if data.get("voiceover_mode") == "embedded_claim"
            else "strict_verbatim"
        )
    )
    allowed_product_names = extract_product_name_tokens(bundle.snapshot.title)
    selected_ids = set(bundle.selected_facts.keys())

    if step_key is StepKey.FAST_DRAFT:
        rendered_fields: dict[str, str] = {}
        prompt_val = data.get("prompt")
        if isinstance(prompt_val, str) and prompt_val.strip():
            rendered_fields["prompt"] = prompt_val
        raw_claims = data.get("product_claims")
        product_claims = (
            [item for item in raw_claims if isinstance(item, str) and item.strip()]
            if isinstance(raw_claims, list)
            else []
        )
        supported_ids, parse_errors = _parse_fact_ids(
            data.get("supported_fact_ids"),
            stage=stage,
            path_prefix="fast_draft",
            bundle=bundle,
            fallback_text=prompt_val if isinstance(prompt_val, str) else None,
        )
        findings.extend(parse_errors)
        raw_findings = validate_bound_claim_unit(
            rendered_fields=rendered_fields,
            product_claims=product_claims,
            supported_fact_ids=supported_ids,
            facts=bundle.all_snapshot_facts,
            snapshot_id=bundle.snapshot.id,
            path_prefix="fast_draft",
        )
        for item in raw_findings:
            findings.append(
                _enrich_finding(
                    item,
                    stage=stage,
                    bundle=bundle,
                    fallback_text=item.evidence
                    or (prompt_val if isinstance(prompt_val, str) else None),
                )
            )
        for fid in supported_ids:
            if fid in bundle.all_snapshot_facts and fid not in bundle.selected_facts:
                fact = bundle.all_snapshot_facts[fid]
                findings.append(
                    FactGateFinding(
                        stage=stage,
                        path="fast_draft.supported_fact_ids",
                        rule_id="FACT_UNSUPPORTED",
                        message=(
                            "fact is not in the project's bound selected_fact_ids "
                            f"(confirm or adjust binding at {bundle.confirm_path})"
                        ),
                        offending_text=fact.claim,
                        missing_fact_id=str(fact.id),
                        missing_fact_claim=fact.claim,
                        missing_fact_status=fact.status.value,
                        confirm_path=bundle.confirm_path,
                    )
                )
        for claim_text in product_claims:
            matched_fact = _matching_fact_for_claim(
                claim_text, supported_ids, bundle.selected_facts
            )
            if matched_fact is not None:
                claims.append(
                    _claim_record(
                        stage=stage,
                        step_key=step_key.value,
                        location="fast_draft.prompt",
                        claim_text=claim_text,
                        fact=matched_fact,
                    )
                )
    else:
        shots = data.get("shots")
        if not isinstance(shots, list) or not shots:
            findings.append(
                FactGateFinding(
                    stage=stage,
                    path="shots",
                    rule_id="FACT_DECLARATION_REQUIRED",
                    message="script output must include at least one shot with bound facts",
                    offending_text=None,
                    missing_fact_id=None,
                    missing_fact_claim=None,
                    missing_fact_status=None,
                    confirm_path=bundle.confirm_path,
                )
            )
        else:
            shot_voiceovers: list[str] = []
            for idx, shot in enumerate(shots):
                if not isinstance(shot, Mapping):
                    continue
                path_prefix = f"shots[{idx}]"
                rendered_fields = {}
                vo = shot.get("voiceover")
                if isinstance(vo, str):
                    rendered_fields["voiceover"] = vo
                    if vo.strip():
                        shot_voiceovers.append(vo.strip())
                if step_key is StepKey.STORYBOARDS:
                    ost = shot.get("on_screen_text")
                    if isinstance(ost, str):
                        rendered_fields["on_screen_text"] = ost
                raw_claims = shot.get("product_claims")
                product_claims = (
                    [item for item in raw_claims if isinstance(item, str) and item.strip()]
                    if isinstance(raw_claims, list)
                    else []
                )
                supported_ids, parse_errors = _parse_fact_ids(
                    shot.get("supported_fact_ids"),
                    stage=stage,
                    path_prefix=path_prefix,
                    bundle=bundle,
                    fallback_text=vo if isinstance(vo, str) else None,
                )
                findings.extend(parse_errors)
                if resolved_mode == "embedded_claim":
                    raw_segs = shot.get("voiceover_segments")
                    seg_seq = raw_segs if isinstance(raw_segs, list) else None
                    emb_findings, emb_matched = validate_embedded_claim_unit(
                        voiceover=vo if isinstance(vo, str) else "",
                        segments=seg_seq,
                        product_claims=product_claims,
                        supported_fact_ids=supported_ids,
                        facts=bundle.all_snapshot_facts,
                        selected_fact_ids=selected_ids,
                        snapshot_id=bundle.snapshot.id,
                        path_prefix=path_prefix,
                        language=bundle.locale,
                        market_code=bundle.market_code,
                        allowed_product_names=allowed_product_names,
                        require_segments=True,
                    )
                    for item in emb_findings:
                        findings.append(
                            _enrich_finding(
                                item,
                                stage=stage,
                                bundle=bundle,
                                fallback_text=item.evidence or (vo if isinstance(vo, str) else None),
                            )
                        )
                    if step_key is StepKey.STORYBOARDS:
                        ost = shot.get("on_screen_text")
                        if isinstance(ost, str) and ost.strip():
                            ost_findings, _ = validate_embedded_claim_unit(
                                voiceover=ost,
                                segments=None,
                                product_claims=product_claims,
                                supported_fact_ids=supported_ids,
                                facts=bundle.all_snapshot_facts,
                                selected_fact_ids=selected_ids,
                                snapshot_id=bundle.snapshot.id,
                                path_prefix=f"{path_prefix}.on_screen_text",
                                language=bundle.locale,
                                market_code=bundle.market_code,
                                allowed_product_names=allowed_product_names,
                                require_segments=False,
                            )
                            for item in ost_findings:
                                findings.append(
                                    _enrich_finding(
                                        item,
                                        stage=stage,
                                        bundle=bundle,
                                        fallback_text=item.evidence or ost,
                                    )
                                )
                    for claim_text, matched_fact in emb_matched:
                        claims.append(
                            _claim_record(
                                stage=stage,
                                step_key=step_key.value,
                                location=f"{path_prefix}.voiceover",
                                claim_text=claim_text,
                                fact=matched_fact,
                            )
                        )
                else:
                    raw_findings = validate_bound_claim_unit(
                        rendered_fields=rendered_fields,
                        product_claims=product_claims,
                        supported_fact_ids=supported_ids,
                        facts=bundle.all_snapshot_facts,
                        snapshot_id=bundle.snapshot.id,
                        path_prefix=path_prefix,
                    )
                    for item in raw_findings:
                        findings.append(
                            _enrich_finding(
                                item,
                                stage=stage,
                                bundle=bundle,
                                fallback_text=item.evidence or (vo if isinstance(vo, str) else None),
                            )
                        )
                    for fid in supported_ids:
                        if fid in bundle.all_snapshot_facts and fid not in bundle.selected_facts:
                            fact = bundle.all_snapshot_facts[fid]
                            findings.append(
                                FactGateFinding(
                                    stage=stage,
                                    path=f"{path_prefix}.supported_fact_ids",
                                    rule_id="FACT_UNSUPPORTED",
                                    message=(
                                        "fact is not in the project's bound selected_fact_ids "
                                        f"(confirm or adjust binding at {bundle.confirm_path})"
                                    ),
                                    offending_text=fact.claim,
                                    missing_fact_id=str(fact.id),
                                    missing_fact_claim=fact.claim,
                                    missing_fact_status=fact.status.value,
                                    confirm_path=bundle.confirm_path,
                                )
                            )
                    for claim_text in product_claims:
                        matched_fact = _matching_fact_for_claim(
                            claim_text, supported_ids, bundle.selected_facts
                        )
                        if matched_fact is not None:
                            claims.append(
                                _claim_record(
                                    stage=stage,
                                    step_key=step_key.value,
                                    location=f"{path_prefix}.voiceover",
                                    claim_text=claim_text,
                                    fact=matched_fact,
                                )
                            )

                raw_dur = shot.get("duration_seconds")
                if (
                    isinstance(vo, str)
                    and vo.strip()
                    and isinstance(raw_dur, (int, float))
                    and not isinstance(raw_dur, bool)
                    and raw_dur > 0
                    and resolved_mode == "embedded_claim"
                ):
                    within, est_s, budget_s = check_shot_voiceover_budget(
                        vo,
                        duration_seconds=float(raw_dur),
                        language=bundle.locale,
                    )
                    if not within:
                        findings.append(
                            FactGateFinding(
                                stage=stage,
                                path=f"{path_prefix}.voiceover",
                                rule_id="VOICEOVER_OVER_BUDGET",
                                message=(
                                    f"Estimated voiceover duration ({est_s:.2f}s) exceeds "
                                    f"shot budget ({budget_s:.2f}s for {float(raw_dur):.1f}s shot)"
                                ),
                                offending_text=vo,
                                missing_fact_id=None,
                                missing_fact_claim=None,
                                missing_fact_status=None,
                                confirm_path=bundle.confirm_path,
                            )
                        )

                if upstream_shots is not None and idx < len(upstream_shots):
                    upstream_vo = upstream_shots[idx].get("voiceover")
                    if (
                        isinstance(upstream_vo, str)
                        and isinstance(vo, str)
                        and normalize_claim(vo) != normalize_claim(upstream_vo)
                    ):
                        findings.append(
                            FactGateFinding(
                                stage=stage,
                                path=f"{path_prefix}.voiceover",
                                rule_id="FACT_RENDER_MISMATCH",
                                message=(
                                    "storyboard voiceover must preserve the approved script "
                                    "voiceover verbatim"
                                ),
                                offending_text=vo,
                                missing_fact_id=None,
                                missing_fact_claim=None,
                                missing_fact_status=None,
                                confirm_path=bundle.confirm_path,
                            )
                        )

            if step_key in {StepKey.SCRIPTS, StepKey.REMIX_SCRIPT}:
                top_vo = data.get("voiceover")
                joined_vo = " ".join(shot_voiceovers)
                joined_norm_vo = " ".join(
                    norm for part in shot_voiceovers if (norm := normalize_claim(part))
                )
                if isinstance(top_vo, str) and normalize_claim(top_vo) not in {
                    normalize_claim(joined_vo),
                    normalize_claim(joined_norm_vo),
                }:
                    findings.append(
                        FactGateFinding(
                            stage=stage,
                            path="voiceover",
                            rule_id="FACT_RENDER_MISMATCH",
                            message=(
                                "top-level voiceover must equal the concatenation of bound "
                                "shot voiceovers"
                            ),
                            offending_text=top_vo,
                            missing_fact_id=None,
                            missing_fact_claim=None,
                            missing_fact_status=None,
                            confirm_path=bundle.confirm_path,
                        )
                    )

    consumer_fields = _collect_consumer_visible_text_fields_for_script(data)
    internal_fields = _collect_internal_note_fields_for_script(data)
    all_fields = [*consumer_fields, *internal_fields]
    for item in validate_excluded_text(all_fields, bundle.excluded_facts):
        findings.append(_enrich_finding(item, stage=stage, bundle=bundle))
    for item in validate_prohibited_text(consumer_fields, market_code=bundle.market_code):
        findings.append(_enrich_finding(item, stage=stage, bundle=bundle))
    warnings = [
        _enrich_finding(item, stage=stage, bundle=bundle)
        for item in validate_prohibited_text(internal_fields, market_code=bundle.market_code)
    ]

    return FactGateResult(
        passed=not findings,
        stage=stage,
        product_id=str(bundle.product_id),
        fact_snapshot_id=str(bundle.snapshot.id),
        confirm_path=bundle.confirm_path,
        claims=() if findings else tuple(claims),
        findings=tuple(findings),
        warnings=tuple(warnings),
    )


def validate_exempt_text_output(
    *,
    step_key: StepKey,
    data: Mapping[str, Any],
) -> FactGateResult:
    """Validate FAST exempt output against prohibited claims (warn-only on internal notes)."""
    del step_key
    consumer_fields = _collect_consumer_visible_text_fields_for_script(data)
    internal_fields = _collect_internal_note_fields_for_script(data)
    raw_findings = validate_prohibited_text(consumer_fields)
    raw_warnings = validate_prohibited_text(internal_fields)
    findings = tuple(
        FactGateFinding(
            stage="script",
            path=item.path,
            rule_id=item.rule_id,
            message=item.message,
            offending_text=item.evidence,
            missing_fact_id=None,
            missing_fact_claim=None,
            missing_fact_status=None,
            confirm_path=None,
        )
        for item in raw_findings
    )
    warnings = tuple(
        FactGateFinding(
            stage="script",
            path=item.path,
            rule_id=item.rule_id,
            message=item.message,
            offending_text=item.evidence,
            missing_fact_id=None,
            missing_fact_claim=None,
            missing_fact_status=None,
            confirm_path=None,
        )
        for item in raw_warnings
    )
    return FactGateResult(
        passed=not findings,
        stage="script",
        product_id=None,
        fact_snapshot_id=None,
        confirm_path=None,
        claims=(),
        findings=findings,
        binding_mode="exempt",
        warnings=warnings,
    )


def build_shot_upstream_claims_from_snapshot_shot(
    snapshot_shot: Mapping[str, Any],
    *,
    bundle: FactSnapshotBundle,
) -> list[dict[str, str]]:
    """Build per-shot upstream_claims strictly from an approved script/storyboard shot snapshot.

    Never infers claims from voiceover text. Matches declared ``supported_fact_ids``
    (or legacy ``bound_fact_ids``) and optional ``product_claims`` against confirmed/locked
    facts in ``bundle.selected_facts``.
    """
    raw_fact_ids = snapshot_shot.get("supported_fact_ids")
    if raw_fact_ids is None:
        raw_fact_ids = snapshot_shot.get("bound_fact_ids")
    ordered_ids: list[UUID] = []
    if isinstance(raw_fact_ids, Sequence) and not isinstance(raw_fact_ids, (str, bytes)):
        for raw_fid in raw_fact_ids:
            try:
                ordered_ids.append(UUID(str(raw_fid)))
            except ValueError:
                continue
    if not ordered_ids:
        return []

    selected_for_shot: list[tuple[UUID, ProductFact]] = []
    for fid in ordered_ids:
        fact = bundle.selected_facts.get(fid)
        if fact is not None and fact.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}:
            selected_for_shot.append((fid, fact))
    if not selected_for_shot:
        return []

    raw_claims = snapshot_shot.get("product_claims")
    if isinstance(raw_claims, Sequence) and not isinstance(raw_claims, (str, bytes)) and raw_claims:
        by_norm: dict[str, tuple[UUID, ProductFact]] = {}
        for fid, fact in selected_for_shot:
            by_norm.setdefault(normalize_claim(fact.claim), (fid, fact))
        claims: list[dict[str, str]] = []
        for raw_text in raw_claims:
            if not isinstance(raw_text, str):
                continue
            matched = by_norm.get(normalize_claim(raw_text))
            if matched is not None:
                claims.append({"fact_id": str(matched[0]), "claim_text": raw_text})
        return claims

    return [{"fact_id": str(fid), "claim_text": fact.claim} for fid, fact in selected_for_shot]


def validate_voiceover_for_tts(
    *,
    voiceover_text: str,
    upstream_claims: Sequence[Mapping[str, Any]],
    bundle: FactSnapshotBundle,
    echoed_text: str | None = None,
    voiceover_mode: VoiceoverMode = "strict_verbatim",
    voiceover_segments: Sequence[Mapping[str, Any] | VoiceoverSegment] | None = None,
) -> FactGateResult:
    """Validate the exact text submitted to TTS against approved bound claims."""
    stage: FactGateStage = "voiceover"
    findings: list[FactGateFinding] = []
    claims: list[FactGateClaim] = []

    text = voiceover_text.strip()
    if not text:
        findings.append(
            FactGateFinding(
                stage=stage,
                path="tts_request.text",
                rule_id="FACT_DECLARATION_REQUIRED",
                message="voiceover text is empty",
                offending_text=None,
                missing_fact_id=None,
                missing_fact_claim=None,
                missing_fact_status=None,
                confirm_path=bundle.confirm_path,
            )
        )
    elif voiceover_mode == "embedded_claim":
        fields = [("tts_request.text", text)]
        for item in validate_excluded_text(fields, bundle.excluded_facts):
            findings.append(_enrich_finding(item, stage=stage, bundle=bundle))
        for item in validate_prohibited_text(fields, market_code=bundle.market_code):
            findings.append(_enrich_finding(item, stage=stage, bundle=bundle))

        upstream_ids: list[UUID] = []
        upstream_claim_texts: list[str] = []
        for raw_claim in upstream_claims:
            raw_fid = raw_claim.get("fact_id")
            raw_txt = raw_claim.get("claim_text")
            if isinstance(raw_fid, str):
                try:
                    upstream_ids.append(UUID(raw_fid))
                except ValueError:
                    pass
            if isinstance(raw_txt, str) and raw_txt.strip():
                upstream_claim_texts.append(raw_txt.strip())

        allowed_names = extract_product_name_tokens(bundle.snapshot.title)
        localized_map = bundle.confirmed_translations if bundle.is_translated_locale else None
        emb_findings, emb_matched = validate_embedded_claim_unit(
            voiceover=text,
            segments=voiceover_segments,
            product_claims=upstream_claim_texts,
            supported_fact_ids=upstream_ids,
            facts=bundle.all_snapshot_facts,
            selected_fact_ids=set(bundle.selected_facts.keys()),
            snapshot_id=bundle.snapshot.id,
            path_prefix="tts_request",
            language=bundle.locale,
            market_code=bundle.market_code,
            allowed_product_names=allowed_names,
            require_segments=voiceover_segments is not None,
            localized_claims=localized_map,
        )
        for item in emb_findings:
            findings.append(
                _enrich_finding(
                    item,
                    stage=stage,
                    bundle=bundle,
                    fallback_text=item.evidence or text,
                )
            )
        norm_text = normalize_claim(text)
        for claim_text in upstream_claim_texts:
            if normalize_claim(claim_text) not in norm_text:
                findings.append(
                    FactGateFinding(
                        stage=stage,
                        path="tts_request.text",
                        rule_id="FACT_RENDER_MISMATCH",
                        message="voiceover text is missing an approved upstream product claim verbatim",
                        offending_text=text,
                        missing_fact_id=None,
                        missing_fact_claim=claim_text,
                        missing_fact_status=None,
                        confirm_path=bundle.confirm_path,
                    )
                )
        for claim_text, fact in emb_matched:
            claims.append(
                _claim_record(
                    stage=stage,
                    step_key=StepKey.TTS_AUDIO.value,
                    location="tts_request.text",
                    claim_text=claim_text,
                    fact=fact,
                )
            )
    else:
        fields = [("tts_request.text", text)]
        for item in validate_excluded_text(fields, bundle.excluded_facts):
            findings.append(_enrich_finding(item, stage=stage, bundle=bundle))
        for item in validate_prohibited_text(fields, market_code=bundle.market_code):
            findings.append(_enrich_finding(item, stage=stage, bundle=bundle))

        if bundle.is_translated_locale:
            confirmed_map = bundle.confirmed_translations or {}
            # When per-shot upstream_claims are provided, scope the check strictly to the
            # facts declared by that shot (never relaxing matching or skipping checks).
            if upstream_claims:
                scoped_facts: list[tuple[UUID, ProductFact]] = []
                for raw_claim in upstream_claims:
                    raw_fact_id = raw_claim.get("fact_id")
                    if not isinstance(raw_fact_id, str):
                        continue
                    try:
                        fid = UUID(raw_fact_id)
                    except ValueError:
                        continue
                    selected_fact = bundle.selected_facts.get(fid)
                    if (
                        selected_fact is not None
                        and selected_fact.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
                    ):
                        scoped_facts.append((fid, selected_fact))
                if not scoped_facts:
                    findings.append(
                        FactGateFinding(
                            stage=stage,
                            path="tts_request.text",
                            rule_id="FACT_RENDER_MISMATCH",
                            message=(
                                "Translated voiceover does not reference any confirmed bound fact "
                                f"for locale {bundle.locale}."
                            ),
                            offending_text=text,
                            missing_fact_id=None,
                            missing_fact_claim=None,
                            missing_fact_status=None,
                            confirm_path=bundle.confirm_path,
                        )
                    )
                else:
                    tx_parts: list[tuple[UUID, ProductFact, str]] = []
                    for fid, fact in scoped_facts:
                        tx = confirmed_map.get(fid)
                        if tx is None or not tx.strip():
                            findings.append(
                                FactGateFinding(
                                    stage=stage,
                                    path="tts_request.text",
                                    rule_id="FACT_TRANSLATION_UNCONFIRMED",
                                    message=(
                                        f"Bound fact {fid} has no human-confirmed translation "
                                        f"for locale {bundle.locale}."
                                    ),
                                    offending_text=fact.claim,
                                    missing_fact_id=str(fact.id),
                                    missing_fact_claim=fact.claim,
                                    missing_fact_status=fact.status.value,
                                    confirm_path=bundle.confirm_path,
                                )
                            )
                        else:
                            tx_parts.append((fid, fact, tx.strip()))
                    if not findings:
                        norm_text = normalize_localized_claim(text, locale=bundle.locale)
                        expected_joined_tx = " ".join(tx for _, _, tx in tx_parts)
                        if norm_text == normalize_localized_claim(
                            expected_joined_tx, locale=bundle.locale
                        ):
                            for _fid, fact, tx in tx_parts:
                                claims.append(
                                    _claim_record(
                                        stage=stage,
                                        step_key=StepKey.TTS_AUDIO.value,
                                        location="tts_request.text",
                                        claim_text=tx,
                                        fact=fact,
                                    )
                                )
                        else:
                            findings.append(
                                FactGateFinding(
                                    stage=stage,
                                    path="tts_request.text",
                                    rule_id="FACT_RENDER_MISMATCH",
                                    message=(
                                        "Translated voiceover does not exactly match confirmed "
                                        f"translations for locale {bundle.locale}."
                                    ),
                                    offending_text=text,
                                    missing_fact_id=None,
                                    missing_fact_claim=None,
                                    missing_fact_status=None,
                                    confirm_path=bundle.confirm_path,
                                )
                            )
            else:
                confirmed_by_norm: dict[str, ProductFact] = {}
                for fact_id, fact in bundle.selected_facts.items():
                    if fact.status not in {FactStatus.CONFIRMED, FactStatus.LOCKED}:
                        continue
                    tx = confirmed_map.get(fact_id)
                    if tx is None or not tx.strip():
                        findings.append(
                            FactGateFinding(
                                stage=stage,
                                path="tts_request.text",
                                rule_id="FACT_TRANSLATION_UNCONFIRMED",
                                message=(
                                    f"Bound fact {fact_id} has no human-confirmed translation "
                                    f"for locale {bundle.locale}."
                                ),
                                offending_text=fact.claim,
                                missing_fact_id=str(fact.id),
                                missing_fact_claim=fact.claim,
                                missing_fact_status=fact.status.value,
                                confirm_path=bundle.confirm_path,
                            )
                        )
                        continue
                    confirmed_by_norm[normalize_localized_claim(tx, locale=bundle.locale)] = fact
                if not findings:
                    norm_text = normalize_localized_claim(text, locale=bundle.locale)
                    matched_fact = confirmed_by_norm.get(norm_text)
                    if matched_fact is None:
                        # Also allow exact concatenation of confirmed translated claims in order.
                        joined_tx = " ".join(
                            confirmed_map[fid].strip()
                            for fid in bundle.selected_facts
                            if fid in confirmed_map and confirmed_map[fid].strip()
                        )
                        if joined_tx and norm_text == normalize_localized_claim(
                            joined_tx, locale=bundle.locale
                        ):
                            for fid, fact in bundle.selected_facts.items():
                                tx_text = confirmed_map.get(fid)
                                if tx_text:
                                    claims.append(
                                        _claim_record(
                                            stage=stage,
                                            step_key=StepKey.TTS_AUDIO.value,
                                            location="tts_request.text",
                                            claim_text=tx_text,
                                            fact=fact,
                                        )
                                    )
                        else:
                            findings.append(
                                FactGateFinding(
                                    stage=stage,
                                    path="tts_request.text",
                                    rule_id="FACT_RENDER_MISMATCH",
                                    message=(
                                        f"Translated voiceover does not exactly match confirmed "
                                        f"translations for locale {bundle.locale}."
                                    ),
                                    offending_text=text,
                                    missing_fact_id=None,
                                    missing_fact_claim=None,
                                    missing_fact_status=None,
                                    confirm_path=bundle.confirm_path,
                                )
                            )
                    else:
                        claims.append(
                            _claim_record(
                                stage=stage,
                                step_key=StepKey.TTS_AUDIO.value,
                                location="tts_request.text",
                                claim_text=text,
                                fact=matched_fact,
                            )
                        )
        else:
            valid_claims: list[tuple[str, ProductFact]] = []
            for raw_claim in upstream_claims:
                raw_fact_id = raw_claim.get("fact_id")
                raw_text = raw_claim.get("claim_text")
                if not isinstance(raw_fact_id, str) or not isinstance(raw_text, str):
                    continue
                try:
                    fact_id = UUID(raw_fact_id)
                except ValueError:
                    continue
                selected_fact = bundle.selected_facts.get(fact_id)
                if (
                    selected_fact is not None
                    and selected_fact.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
                    and normalize_claim(selected_fact.claim) == normalize_claim(raw_text)
                ):
                    valid_claims.append((raw_text, selected_fact))

            expected_joined = " ".join(claim_text for claim_text, _ in valid_claims)
            if not valid_claims or normalize_claim(text) != normalize_claim(expected_joined):
                matched = _match_snapshot_fact_by_text(text, bundle.all_snapshot_facts)
                if matched is not None and matched.status not in {
                    FactStatus.CONFIRMED,
                    FactStatus.LOCKED,
                }:
                    message = (
                        "voiceover text uses an unconfirmed product fact "
                        f"(status='{matched.status.value}'); confirm it at {bundle.confirm_path}"
                    )
                else:
                    message = (
                        "voiceover text does not exactly match the approved bound script claims "
                        f"(review or add confirmed facts at {bundle.confirm_path})"
                    )
                findings.append(
                    FactGateFinding(
                        stage=stage,
                        path="tts_request.text",
                        rule_id="FACT_RENDER_MISMATCH",
                        message=message,
                        offending_text=text,
                        missing_fact_id=str(matched.id) if matched is not None else None,
                        missing_fact_claim=matched.claim if matched is not None else None,
                        missing_fact_status=matched.status.value if matched is not None else None,
                        confirm_path=bundle.confirm_path,
                    )
                )
            else:
                for claim_text, fact in valid_claims:
                    claims.append(
                        _claim_record(
                            stage=stage,
                            step_key=StepKey.TTS_AUDIO.value,
                            location="tts_request.text",
                            claim_text=claim_text,
                            fact=fact,
                        )
                    )

    if echoed_text is not None and normalize_claim(echoed_text) != normalize_claim(text):
        matched = _match_snapshot_fact_by_text(echoed_text, bundle.all_snapshot_facts)
        findings.append(
            FactGateFinding(
                stage=stage,
                path="tts_output.text",
                rule_id="FACT_RENDER_MISMATCH",
                message="TTS receipt text drifted from the fact-checked voiceover text",
                offending_text=echoed_text,
                missing_fact_id=str(matched.id) if matched is not None else None,
                missing_fact_claim=matched.claim if matched is not None else None,
                missing_fact_status=matched.status.value if matched is not None else None,
                confirm_path=bundle.confirm_path,
            )
        )

    return FactGateResult(
        passed=not findings,
        stage=stage,
        product_id=str(bundle.product_id),
        fact_snapshot_id=str(bundle.snapshot.id),
        confirm_path=bundle.confirm_path,
        claims=() if findings else tuple(claims),
        findings=tuple(findings),
    )


def validate_subtitle_cues(
    *,
    cues: Sequence[tuple[float, float, str]],
    has_cta_cue: bool,
    bundle: FactSnapshotBundle,
    voiceover_mode: VoiceoverMode = "strict_verbatim",
    cue_segments: Sequence[Sequence[Mapping[str, Any] | VoiceoverSegment] | None] | None = None,
) -> FactGateResult:
    """Validate subtitle cues before writing assemble_final.srt and running FFmpeg."""
    stage: FactGateStage = "subtitle"
    findings: list[FactGateFinding] = []
    claims: list[FactGateClaim] = []
    allowed_names = extract_product_name_tokens(bundle.snapshot.title)
    selected_ids = set(bundle.selected_facts.keys())
    localized_map = bundle.confirmed_translations if bundle.is_translated_locale else None

    if bundle.is_translated_locale:
        confirmed_map = bundle.confirmed_translations or {}
        fact_by_norm: dict[str, ProductFact] = {}
        for fact_id, fact in bundle.selected_facts.items():
            if fact.status not in {FactStatus.CONFIRMED, FactStatus.LOCKED}:
                continue
            tx = confirmed_map.get(fact_id)
            if tx is not None and normalize_localized_claim(tx, locale=bundle.locale):
                fact_by_norm[normalize_localized_claim(tx, locale=bundle.locale)] = fact
    else:
        fact_by_norm = {
            normalize_claim(fact.claim): fact
            for fact in bundle.selected_facts.values()
            if fact.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
            and normalize_claim(fact.claim)
        }

    last_idx = len(cues) - 1
    for idx, (_start, _end, cue_text) in enumerate(cues):
        path = f"cues[{idx}]"
        is_cta = has_cta_cue and idx == last_idx
        fields = [(path, cue_text)]
        for item in validate_excluded_text(fields, bundle.excluded_facts):
            findings.append(_enrich_finding(item, stage=stage, bundle=bundle))
        for item in validate_prohibited_text(fields, market_code=bundle.market_code):
            findings.append(_enrich_finding(item, stage=stage, bundle=bundle))
        if is_cta:
            continue
        if voiceover_mode == "embedded_claim":
            seg_for_cue = (
                cue_segments[idx]
                if cue_segments is not None and idx < len(cue_segments)
                else None
            )
            emb_findings, emb_matched = validate_embedded_claim_unit(
                voiceover=cue_text,
                segments=seg_for_cue,
                product_claims=(),
                supported_fact_ids=(),
                facts=bundle.all_snapshot_facts,
                selected_fact_ids=selected_ids,
                snapshot_id=bundle.snapshot.id,
                path_prefix=path,
                language=bundle.locale,
                market_code=bundle.market_code,
                allowed_product_names=allowed_names,
                require_segments=seg_for_cue is not None,
                localized_claims=localized_map,
            )
            for item in emb_findings:
                findings.append(
                    _enrich_finding(
                        item,
                        stage=stage,
                        bundle=bundle,
                        fallback_text=item.evidence or cue_text,
                    )
                )
            for claim_text, emb_fact in emb_matched:
                claims.append(
                    _claim_record(
                        stage=stage,
                        step_key=StepKey.ASSEMBLE_FINAL.value,
                        location=path,
                        claim_text=claim_text,
                        fact=emb_fact,
                    )
                )
            continue

        norm_cue = (
            normalize_localized_claim(cue_text, locale=bundle.locale)
            if bundle.is_translated_locale
            else normalize_claim(cue_text)
        )
        matched_fact = fact_by_norm.get(norm_cue)
        if matched_fact is None:
            if bundle.is_translated_locale:
                findings.append(
                    FactGateFinding(
                        stage=stage,
                        path=path,
                        rule_id="FACT_RENDER_MISMATCH",
                        message=(
                            f"subtitle cue does not exactly match any human-confirmed "
                            f"translation for locale {bundle.locale}"
                        ),
                        offending_text=cue_text,
                        missing_fact_id=None,
                        missing_fact_claim=None,
                        missing_fact_status=None,
                        confirm_path=bundle.confirm_path,
                    )
                )
                continue
            candidate = _match_snapshot_fact_by_text(cue_text, bundle.all_snapshot_facts)
            if candidate is not None and candidate.status not in {
                FactStatus.CONFIRMED,
                FactStatus.LOCKED,
            }:
                message = (
                    "subtitle cue references an unconfirmed product fact "
                    f"(status='{candidate.status.value}'); confirm it at {bundle.confirm_path}"
                )
            else:
                message = (
                    "subtitle cue does not exactly match any bound confirmed or locked fact "
                    f"(add and confirm it at {bundle.confirm_path})"
                )
            findings.append(
                FactGateFinding(
                    stage=stage,
                    path=path,
                    rule_id="FACT_RENDER_MISMATCH",
                    message=message,
                    offending_text=cue_text,
                    missing_fact_id=str(candidate.id) if candidate is not None else None,
                    missing_fact_claim=candidate.claim if candidate is not None else None,
                    missing_fact_status=(
                        candidate.status.value if candidate is not None else None
                    ),
                    confirm_path=bundle.confirm_path,
                )
            )
            continue

        claims.append(
            _claim_record(
                stage=stage,
                step_key=StepKey.ASSEMBLE_FINAL.value,
                location=path,
                claim_text=cue_text,
                fact=matched_fact,
            )
        )

    return FactGateResult(
        passed=not findings,
        stage=stage,
        product_id=str(bundle.product_id),
        fact_snapshot_id=str(bundle.snapshot.id),
        confirm_path=bundle.confirm_path,
        claims=() if findings else tuple(claims),
        findings=tuple(findings),
    )


def build_degraded_fact_gate(
    *,
    product_id: UUID,
    fact_snapshot_id: UUID,
    degraded_facts: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    confirm_path = f"/products/{product_id}"
    findings = [
        FactGateFinding(
            stage="preflight",
            path="selected_fact_ids",
            rule_id="FACT_STATE_DEGRADED",
            message=(
                f"Bound fact {item.get('fact_id')} is no longer confirmed or locked "
                f"(status='{item.get('status')}'). Confirm it at {confirm_path}."
            ),
            offending_text=str(item.get("claim") or ""),
            missing_fact_id=str(item.get("fact_id")) if item.get("fact_id") else None,
            missing_fact_claim=str(item.get("claim")) if item.get("claim") else None,
            missing_fact_status=str(item.get("status")) if item.get("status") else None,
            confirm_path=confirm_path,
        ).to_dict()
        for item in degraded_facts
    ]
    return {
        "passed": False,
        "stage": "preflight",
        "binding_mode": "bound",
        "product_id": str(product_id),
        "fact_snapshot_id": str(fact_snapshot_id),
        "confirm_path": confirm_path,
        "claims": [],
        "findings": findings,
    }
