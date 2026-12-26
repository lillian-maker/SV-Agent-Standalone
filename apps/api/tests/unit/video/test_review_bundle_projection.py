from datetime import UTC, datetime
from uuid import uuid4

from app.application.video_project_reviews import (
    REVIEW_BUNDLE_BRAND_PACKAGE_KEYS,
    REVIEW_BUNDLE_BRIEF_KEYS,
    REVIEW_BUNDLE_FACT_CLAIM_KEYS,
    REVIEW_BUNDLE_FACT_EVIDENCE_KEYS,
    REVIEW_BUNDLE_FACT_FINDING_KEYS,
    REVIEW_BUNDLE_FACT_GATE_KEYS,
    REVIEW_BUNDLE_FACT_TRACEABILITY_KEYS,
    REVIEW_BUNDLE_HUMAN_REVIEW_KEYS,
    REVIEW_BUNDLE_IMAGE_KEYS,
    REVIEW_BUNDLE_PROJECT_KEYS,
    REVIEW_BUNDLE_QUALITY_KEYS,
    REVIEW_BUNDLE_RECEIPT_KEYS,
    REVIEW_BUNDLE_RECEIPT_UNIT_KEYS,
    REVIEW_BUNDLE_STEP_DATA_KEYS,
    REVIEW_BUNDLE_STEP_KEYS,
    REVIEW_BUNDLE_STEP_OUTPUT_KEYS,
    _project_fact_traceability,
    _project_human_review,
    _project_receipt,
    _project_review_bundle_project,
)
from app.domain.common.safe_projection import assert_safe_projection_value
from app.domain.video.projects import (
    VideoProject,
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import GateKey, SceneKey, StepKey

COS_URL = (
    "https://demo-1250000000.cos.ap-singapore.myqcloud.com/motion/clip.mp4"
    "?q-sign-algorithm=sha1&q-ak=AKIDSECRET&q-sign-time=1700000000%3B1700000900"
    "&q-key-time=1700000000%3B1700000900&q-header-list=host&q-url-param-list="
    "&q-signature=sigdeadbeef&x-cos-security-token=COSTOKEN"
)
OSS_URL = (
    "https://demo.oss-cn-hangzhou.aliyuncs.com/ref.png"
    "?OSSAccessKeyId=LTAISECRET&Expires=1700000900&Signature=osssig&security-token=OSSTOKEN"
)


def test_project_json_whitelist_exact_keys_and_drops_unknown_fields() -> None:
    now = datetime.now(UTC)
    brief = {
        "product_name": "Bottle warmer",
        "selling_points": ["Fast heating", f"Ref {COS_URL}"],
        "usage_scene": "night feed",
        "tone": "warm",
        "brand_package": {
            "name": "Demo Brand",
            "tone": "gentle",
            "tagline": "Easy nights",
            "positioning": "Parents",
            "visual_style": "minimal",
            "logo_url": OSS_URL,
            "unexpected_brand_secret": "SHOULD_NOT_APPEAR",
        },
        "campaign_theme": "Winter care",
        "key_message": "Warm in minutes",
        "target_audience": "Parents",
        "product_to_feature": "Warmer",
        "influencer_name": "Creator",
        "cta_text": "Shop now",
        "brand_name": "Demo Brand",
        "product_sku": "SKU-1",
        "model_identity": "Host A",
        "scene": "Kitchen",
        "story_direction": "Morning routine",
        "prompt": f"Use clip {COS_URL}",
        "duration_seconds": 10,
        "resolution": "720p",
        "aspect_ratio": "9:16",
        "width": 720,
        "height": 1280,
        "fps": 30,
        "language": "en",
        "image_count": 2,
        "image_size": "720x1280",
        "tts_format": "mp3",
        "tts_speed": 1.0,
        "motion_video_url": COS_URL,
        "product_url": "https://example.com/product?variant=99&token=secret",
        "reference_images": [OSS_URL],
        "reused_assets": [
            {
                "asset_id": "11111111-1111-4111-8111-111111111199",
                "role": "keyframe_reference",
                "asset_kind": "keyframe_image",
                "source_project_id": "22222222-2222-4222-8222-222222222299",
                "source_product_id": "33333333-3333-4333-8333-333333333399",
                "source_fact_snapshot_id": "44444444-4444-4444-8444-444444444499",
                "sha256": "c" * 64,
                "object_key": "tenants/secret/internal/path.png",
                "url": COS_URL,
                "extra_reused_secret": "SHOULD_NOT_APPEAR",
            }
        ],
        # Unknown non-whitelisted fields must be dropped
        "api_key": "SHOULD_NOT_APPEAR",
        "extra_nested": {"q-signature": "SHOULD_NOT_APPEAR"},
    }
    assemble = VideoProjectStep(
        key=StepKey.ASSEMBLE_FINAL,
        label="Assemble",
        gate_after=GateKey.FINAL,
        status=VideoStepStatus.COMPLETED,
        output={
            "step": "assemble_final",
            "provider": "local",
            "model": "ffmpeg",
            "gate_decision": "approved",
            "gate_rationale": f"Checked {COS_URL}",
            "skipped": False,
            "reason": "none",
            "secret_output_extra": "SHOULD_NOT_APPEAR",
            "data": {
                "storage_path": "project-1/final.mp4",
                "subtitle_path": "project-1/subtitles/assemble_final.srt",
                "media_ref": "project-1/clip.mp4",
                "sha256": "a" * 64,
                "duration_seconds": 10.0,
                "width": 720,
                "height": 1280,
                "has_audio": True,
                "voiceover_duration_seconds": 8.0,
                "video_duration_seconds": 10.0,
                "audio_truncated": False,
                "has_subtitles": True,
                "subtitle_cue_count": 2,
                "size": "720x1280",
                "prompt": f"Leaked prompt {COS_URL}",
                "extra_data_field": "SHOULD_NOT_APPEAR",
                "quality": {
                    "available": True,
                    "mean_volume_db": -18.0,
                    "max_volume_db": -1.0,
                    "silence_seconds": 0.2,
                    "black_seconds": 0.0,
                    "has_audio": True,
                    "error_code": None,
                    "extra_quality": "SHOULD_NOT_APPEAR",
                },
                "images": [
                    {
                        "storage_path": "project-1/images/frame1.png",
                        "sha256": "b" * 64,
                        "width": 720,
                        "height": 1280,
                        "url": COS_URL,
                        "extra_image_field": "SHOULD_NOT_APPEAR",
                    }
                ],
            },
        },
        error_code="SOME_CODE",
        error_message=f"Provider leaked {COS_URL}",
        started_at=now,
        finished_at=now,
    )
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title=f"Title {COS_URL}",
        brief=brief,
        status=VideoProjectStatus.COMPLETED,
        steps=(assemble,),
        current_step_index=1,
        revision=2,
        created_at=now,
        updated_at=now,
    )

    projected = _project_review_bundle_project(project, subtitle_included=True)

    assert set(projected.keys()) == REVIEW_BUNDLE_PROJECT_KEYS
    assert set(projected["brief"].keys()) == REVIEW_BUNDLE_BRIEF_KEYS
    assert set(projected["brief"]["brand_package"].keys()) == REVIEW_BUNDLE_BRAND_PACKAGE_KEYS
    assert projected["brief"]["brand_package"]["logo_ref"] == "ref.png"
    assert projected["brief"]["motion_reference_ref"] == "clip.mp4"
    assert projected["brief"]["product_ref"] == "product"
    assert projected["brief"]["reference_image_refs"] == ["ref.png"]

    step = projected["steps"][0]
    assert set(step.keys()) == REVIEW_BUNDLE_STEP_KEYS
    assert "error_message" not in step
    assert set(step["output"].keys()) <= REVIEW_BUNDLE_STEP_OUTPUT_KEYS
    assert set(step["output"].keys()) == (REVIEW_BUNDLE_STEP_OUTPUT_KEYS - {"fact_gate"})
    assert set(step["output"]["data"].keys()) == REVIEW_BUNDLE_STEP_DATA_KEYS
    assert step["output"]["data"]["artifact_ref"] == "final.mp4"
    assert step["output"]["data"]["subtitle_ref"] == "captions.srt"
    assert set(step["output"]["data"]["quality"].keys()) == REVIEW_BUNDLE_QUALITY_KEYS
    assert set(step["output"]["data"]["images"][0].keys()) == REVIEW_BUNDLE_IMAGE_KEYS
    assert step["output"]["data"]["images"][0]["media_ref"] == "project-1/images/frame1.png"

    serialized = str(projected)
    assert "SHOULD_NOT_APPEAR" not in serialized
    assert "AKIDSECRET" not in serialized
    assert "LTAISECRET" not in serialized
    assert "sigdeadbeef" not in serialized
    assert "https://" not in serialized
    assert_safe_projection_value(projected)


def test_receipt_and_human_review_whitelists_drop_extra_keys_and_urls() -> None:
    receipt = _project_receipt(
        {
            "step": "tts_audio",
            "operation": "tts",
            "provider": "tencent_mps",
            "model": "tts-l1-v3",
            "status": "succeeded",
            "units": {"characters": 42, "extra_unit": 999},
            "resumed": False,
            "sha256": "c" * 64,
            "storage_path": "project-1/audio/vo.mp3",
            "storage_paths": [COS_URL],
            "estimated_cost": None,
            "cost_basis": "unpriced",
            "error_code": None,
            "task_id": "secret-task",
            "input_digest": "secret-digest",
            "raw_url": COS_URL,
            "unexpected": "SHOULD_NOT_APPEAR",
        }
    )
    assert set(receipt.keys()) == REVIEW_BUNDLE_RECEIPT_KEYS
    assert set(receipt["units"].keys()) <= REVIEW_BUNDLE_RECEIPT_UNIT_KEYS
    assert receipt["units"] == {"characters": 42}
    assert receipt["media_ref"] == "project-1/audio/vo.mp3"
    assert receipt["media_refs"] == ["clip.mp4"]
    assert "secret-task" not in str(receipt)
    assert "SHOULD_NOT_APPEAR" not in str(receipt)
    assert_safe_projection_value(receipt)

    human = _project_human_review(
        {
            "reviewer": "alice",
            "decision": "pass",
            "notes": f"Approved ref {COS_URL}",
            "technical_verdict": "pass",
            "extra_review_field": "SHOULD_NOT_APPEAR",
        }
    )
    assert human is not None
    assert set(human.keys()) == REVIEW_BUNDLE_HUMAN_REVIEW_KEYS
    assert "AKIDSECRET" not in str(human)
    assert "SHOULD_NOT_APPEAR" not in str(human)
    assert_safe_projection_value(human)


def test_fact_traceability_and_fact_gate_whitelists_redact_urls_and_drop_extras() -> None:
    fact_id = str(uuid4())
    snapshot_id = str(uuid4())
    product_id = str(uuid4())
    trace = _project_fact_traceability(
        {
            "binding_mode": "bound",
            "product_id": product_id,
            "fact_snapshot_id": snapshot_id,
            "snapshot_digest": "d" * 64,
            "selected_fact_ids": [fact_id],
            "excluded_fact_ids": [],
            "all_bound_facts_valid": True,
            "extra_secret_top": "SHOULD_NOT_APPEAR",
            "claims": [
                {
                    "stage": "script",
                    "step_key": "scripts",
                    "location": "shots[0].voiceover",
                    "claim_text": f"Fast heat {COS_URL}",
                    "fact_id": fact_id,
                    "fact_snapshot_id": snapshot_id,
                    "fact_claim_type": "feature",
                    "fact_status": "confirmed",
                    "extra_claim_secret": "SHOULD_NOT_APPEAR",
                    "evidence": {
                        "kind": "user_assertion",
                        "locator": f"/Users/alice/private.txt {OSS_URL}",
                        "excerpt": f"Spec sheet {COS_URL}",
                        "extra_ev": "SHOULD_NOT_APPEAR",
                    },
                }
            ],
        },
        binding_mode="bound",
    )
    assert set(trace.keys()) == REVIEW_BUNDLE_FACT_TRACEABILITY_KEYS
    assert set(trace["claims"][0].keys()) == REVIEW_BUNDLE_FACT_CLAIM_KEYS
    assert set(trace["claims"][0]["evidence"].keys()) == REVIEW_BUNDLE_FACT_EVIDENCE_KEYS
    assert "SHOULD_NOT_APPEAR" not in str(trace)
    assert "AKIDSECRET" not in str(trace)
    assert "LTAISECRET" not in str(trace)
    assert "/Users/alice" not in str(trace)
    assert_safe_projection_value(trace)

    legacy = _project_fact_traceability(None, binding_mode="legacy_unbound")
    assert legacy["binding_mode"] == "legacy_unbound"
    assert legacy["fact_snapshot_id"] is None
    assert legacy["claims"] == []
    assert legacy["all_bound_facts_valid"] is None

    # Also verify fact_gate projection whitelist inside project.json step output
    now = datetime.now(UTC)
    gated_step = VideoProjectStep(
        key=StepKey.SCRIPTS,
        label="Scripts",
        gate_after=GateKey.SCRIPT,
        status=VideoStepStatus.FAILED,
        output={
            "step": "scripts",
            "fact_gate": {
                "passed": False,
                "stage": "script",
                "binding_mode": "bound",
                "product_id": product_id,
                "fact_snapshot_id": snapshot_id,
                "confirm_path": f"/products/{product_id}",
                "extra_gate": "SHOULD_NOT_APPEAR",
                "claims": [],
                "findings": [
                    {
                        "stage": "script",
                        "path": "shots[0].voiceover",
                        "rule_id": "FACT_UNCONFIRMED",
                        "message": f"Check {COS_URL}",
                        "offending_text": f"Claim {OSS_URL}",
                        "missing_fact_id": fact_id,
                        "missing_fact_claim": "Pending claim",
                        "missing_fact_status": "proposed",
                        "confirm_path": f"/products/{product_id}",
                        "extra_finding": "SHOULD_NOT_APPEAR",
                    }
                ],
            },
        },
        error_code="FACT_GATE_BLOCKED",
        started_at=now,
        finished_at=now,
    )
    project = VideoProject(
        id=uuid4(),
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Bound failure",
        brief={},
        status=VideoProjectStatus.FAILED,
        steps=(gated_step,),
        current_step_index=0,
        revision=2,
        created_at=now,
        updated_at=now,
        product_id=uuid4(),
        fact_snapshot_id=uuid4(),
        fact_binding_mode="bound",  # type: ignore[arg-type]
    )
    # Use proper FactBindingMode enum
    from app.domain.video.projects import FactBindingMode

    project = VideoProject(
        id=project.id,
        scene=project.scene,
        title=project.title,
        brief=project.brief,
        status=project.status,
        steps=project.steps,
        current_step_index=project.current_step_index,
        revision=project.revision,
        created_at=project.created_at,
        updated_at=project.updated_at,
        product_id=project.product_id,
        fact_snapshot_id=project.fact_snapshot_id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=(uuid4(),),
    )
    projected = _project_review_bundle_project(project, subtitle_included=False)
    gate = projected["steps"][0]["output"]["fact_gate"]
    assert set(gate.keys()) == REVIEW_BUNDLE_FACT_GATE_KEYS
    assert set(gate["findings"][0].keys()) == REVIEW_BUNDLE_FACT_FINDING_KEYS
    assert "SHOULD_NOT_APPEAR" not in str(projected)
    assert "AKIDSECRET" not in str(projected)
    assert "LTAISECRET" not in str(projected)
    assert_safe_projection_value(projected)
