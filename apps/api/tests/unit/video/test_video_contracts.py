from app.domain.video.contracts import (
    VIDEO_MODELS,
    VIDEO_ROUTES,
    video_model,
    video_route,
)
from app.domain.video.scenes import SceneKey


def test_video_catalog_contains_the_five_selected_models() -> None:
    assert {spec.model_id for spec in VIDEO_MODELS} == {
        "minimax-video-h3",
        "kling-video-v3",
        "kling-video-v4",
        "kling-video-motion-control-v3.0",
        "pixverse-video-c1",
    }


def test_every_scene_has_a_primary_and_fallback() -> None:
    assert {route.scene for route in VIDEO_ROUTES} == set(SceneKey)
    for route in VIDEO_ROUTES:
        assert video_model(route.primary)
        assert video_model(route.fallback)
        assert route.primary != route.fallback


def test_scene_routes_match_the_selected_plan() -> None:
    assert video_route(SceneKey.S1_PRODUCT_DIRECT).primary == "minimax-video-h3"
    assert video_route(SceneKey.S3_INFLUENCER_REMIX).primary == ("kling-video-motion-control-v3.0")
    assert video_route(SceneKey.FAST_MODE).fallback == "minimax-video-h3"


def test_motion_control_is_not_a_generic_text_to_video_model() -> None:
    assert video_model("kling-video-motion-control-v3.0").motion_control is True
