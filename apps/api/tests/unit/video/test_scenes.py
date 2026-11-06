from app.domain.video.scenes import (
    SCENE_CATALOG,
    GateKey,
    SceneKey,
    StepKey,
    scene_definition,
)


def test_catalog_contains_the_six_short_video_factory_scenes() -> None:
    assert {scene.code for scene in SCENE_CATALOG} == {"S1", "S2", "S3", "S4", "S5", "FAST"}
    assert {scene.key for scene in SCENE_CATALOG} == set(SceneKey)


def test_s1_exposes_the_twelve_step_four_gate_flow() -> None:
    s1 = scene_definition(SceneKey.S1_PRODUCT_DIRECT)

    assert len(s1.steps) == 12
    assert s1.gates == (
        GateKey.SCRIPT,
        GateKey.KEYFRAME,
        GateKey.CLIP,
        GateKey.FINAL,
    )
    assert s1.steps[0].key is StepKey.STRATEGY
    assert s1.steps[-1].key is StepKey.AUDIT


def test_each_scene_has_unique_steps_and_declared_inputs() -> None:
    for scene in SCENE_CATALOG:
        keys = [step.key for step in scene.steps]
        assert len(keys) == len(set(keys)), scene.key
        assert scene.required_inputs, scene.key
        assert scene.description, scene.key


def test_fast_mode_is_the_minimal_three_provider_chain() -> None:
    fast = scene_definition(SceneKey.FAST_MODE)

    assert [step.key for step in fast.steps] == [
        StepKey.FAST_DRAFT,
        StepKey.SEEDANCE_CLIPS,
        StepKey.ASSEMBLE_FINAL,
        StepKey.AUDIT,
    ]


def test_influencer_remix_starts_from_video_analysis() -> None:
    remix = scene_definition(SceneKey.S3_INFLUENCER_REMIX)

    assert remix.steps[0].key is StepKey.VIDEO_ANALYSIS
    assert remix.steps[2].gate_after is GateKey.SCRIPT
