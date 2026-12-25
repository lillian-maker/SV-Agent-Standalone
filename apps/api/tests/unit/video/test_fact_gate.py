from decimal import Decimal
from uuid import uuid4

from app.domain.products.entities import FactStatus, ProductFact, ProductSnapshot
from app.domain.video.fact_gate import (
    FactSnapshotBundle,
    validate_exempt_text_output,
    validate_script_step_output,
    validate_subtitle_cues,
    validate_voiceover_for_tts,
)
from app.domain.video.scenes import StepKey


def _bundle() -> tuple[FactSnapshotBundle, ProductFact, ProductFact, ProductFact]:
    source_id = uuid4()
    snapshot = ProductSnapshot.create(
        source_id=source_id,
        title="Demo Kettle",
        description="Stainless steel kettle",
        category_path=("kitchen",),
        images=(),
        price_amount=Decimal("49.99"),
        price_currency="USD",
    )
    confirmed = ProductFact.create(
        snapshot_id=snapshot.id,
        claim_type="feature",
        claim="Heats water in 90 seconds",
        value={"seconds": 90},
        evidence_kind="user_assertion",
        evidence_locator="manual-form",
        evidence_excerpt="Product spec line 3",
        confidence=Decimal(1),
    ).transition_to(FactStatus.CONFIRMED)
    proposed = ProductFact.create(
        snapshot_id=snapshot.id,
        claim_type="spec",
        claim="Holds 1.8L capacity",
        value={"liters": 1.8},
        evidence_kind="user_assertion",
        evidence_locator="manual-form",
        evidence_excerpt="Pending review note",
        confidence=Decimal(1),
    )
    excluded = ProductFact.create(
        snapshot_id=snapshot.id,
        claim_type="feature",
        claim="Dishwasher safe lid",
        value={"safe": True},
        evidence_kind="user_assertion",
        evidence_locator="manual-form",
        evidence_excerpt="Do not use in campaign",
        confidence=Decimal(1),
    ).transition_to(FactStatus.CONFIRMED)
    bundle = FactSnapshotBundle(
        product_id=source_id,
        snapshot=snapshot,
        selected_facts={confirmed.id: confirmed},
        excluded_facts={excluded.id: excluded},
        all_snapshot_facts={
            confirmed.id: confirmed,
            proposed.id: proposed,
            excluded.id: excluded,
        },
    )
    return bundle, confirmed, proposed, excluded


def test_script_gate_accepts_exact_bound_fact_and_produces_claims() -> None:
    bundle, confirmed, _proposed, _excluded = _bundle()
    result = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        data={
            "voiceover": confirmed.claim,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 4.0,
                    "visual": "Kettle steaming on counter",
                    "voiceover": confirmed.claim,
                    "product_claims": [confirmed.claim],
                    "supported_fact_ids": [str(confirmed.id)],
                }
            ],
            "summary": "Short product demo",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )

    assert result.passed is True
    assert result.findings == ()
    assert len(result.claims) == 1
    assert result.claims[0].fact_id == str(confirmed.id)
    assert result.claims[0].fact_snapshot_id == str(bundle.snapshot.id)
    assert result.claims[0].stage == "script"
    assert result.claims[0].evidence_locator == "manual-form"


def test_script_gate_blocks_unconfirmed_fact_and_points_to_missing_fact() -> None:
    bundle, _confirmed, proposed, _excluded = _bundle()
    result = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        data={
            "voiceover": proposed.claim,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 4.0,
                    "visual": "Kettle",
                    "voiceover": proposed.claim,
                    "product_claims": [proposed.claim],
                    "supported_fact_ids": [str(proposed.id)],
                }
            ],
            "summary": "",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )

    assert result.passed is False
    unconfirmed = [f for f in result.findings if f.rule_id == "FACT_UNCONFIRMED"]
    assert unconfirmed
    assert unconfirmed[0].missing_fact_id == str(proposed.id)
    assert unconfirmed[0].missing_fact_status == "proposed"
    assert unconfirmed[0].confirm_path == f"/products/{bundle.product_id}"


def test_script_gate_blocks_invented_claim_in_top_level_voiceover_and_excluded_and_prohibited() -> None:
    bundle, confirmed, _proposed, excluded = _bundle()
    result = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        data={
            "voiceover": f"{confirmed.claim} and guaranteed cheapest!",
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 4.0,
                    "visual": f"Note: {excluded.claim}",
                    "voiceover": confirmed.claim,
                    "product_claims": [confirmed.claim],
                    "supported_fact_ids": [str(confirmed.id)],
                }
            ],
            "summary": "",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )

    assert result.passed is False
    rules = {f.rule_id for f in result.findings}
    assert "FACT_RENDER_MISMATCH" in rules
    assert "FACT_EXCLUDED" in rules
    assert "CLAIM_GUARANTEE" in rules
    assert "CLAIM_PRICE" in rules


def test_voiceover_gate_blocks_brief_override_and_accepts_approved_text() -> None:
    bundle, confirmed, proposed, _excluded = _bundle()
    upstream_claims = [
        {"fact_id": str(confirmed.id), "claim_text": confirmed.claim},
    ]

    ok = validate_voiceover_for_tts(
        voiceover_text=confirmed.claim,
        upstream_claims=upstream_claims,
        bundle=bundle,
    )
    assert ok.passed is True
    assert len(ok.claims) == 1
    assert ok.claims[0].stage == "voiceover"

    blocked = validate_voiceover_for_tts(
        voiceover_text=proposed.claim,
        upstream_claims=upstream_claims,
        bundle=bundle,
    )
    assert blocked.passed is False
    assert blocked.findings[0].offending_text == proposed.claim
    assert blocked.findings[0].missing_fact_id == str(proposed.id)
    assert blocked.findings[0].missing_fact_status == "proposed"


def test_subtitle_gate_blocks_unsupported_cue_and_passes_bound_plus_cta() -> None:
    bundle, confirmed, _proposed, _excluded = _bundle()

    ok = validate_subtitle_cues(
        cues=[
            (0.0, 2.0, confirmed.claim),
            (2.0, 3.0, "Demo Brand\nShop now"),
        ],
        has_cta_cue=True,
        bundle=bundle,
    )
    assert ok.passed is True
    assert len(ok.claims) == 1
    assert ok.claims[0].stage == "subtitle"
    assert ok.claims[0].fact_id == str(confirmed.id)

    blocked = validate_subtitle_cues(
        cues=[(0.0, 2.0, "Unverified 5000W boiler")],
        has_cta_cue=False,
        bundle=bundle,
    )
    assert blocked.passed is False
    assert blocked.findings[0].offending_text == "Unverified 5000W boiler"
    assert blocked.findings[0].missing_fact_id is None
    assert blocked.findings[0].confirm_path == f"/products/{bundle.product_id}"


def test_exempt_fast_draft_still_blocks_prohibited_claims() -> None:
    blocked = validate_exempt_text_output(
        step_key=StepKey.FAST_DRAFT,
        data={"prompt": "Guaranteed cure for sleep"},
    )
    assert blocked.passed is False
    assert blocked.binding_mode == "exempt"
    assert {f.rule_id for f in blocked.findings} >= {"CLAIM_GUARANTEE", "CLAIM_MEDICAL"}
