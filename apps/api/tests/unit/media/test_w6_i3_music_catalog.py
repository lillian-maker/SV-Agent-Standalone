"""Unit tests for W6-I3 background music catalog and project selection."""

from __future__ import annotations

from pathlib import Path

from app.domain.media.music_catalog import (
    build_synthetic_bgm_filter,
    list_music_tracks,
    resolve_project_music_selection,
    select_music_track,
)


def test_music_catalog_filters_by_market_code_and_uses_no_bundled_audio() -> None:
    us_tracks = list_music_tracks(market_code="US")
    cn_tracks = list_music_tracks(market_code="CN")

    assert len(us_tracks) >= 1
    assert len(cn_tracks) >= 1
    assert all(t.source_kind == "local_synth" for t in (*us_tracks, *cn_tracks))
    assert any("US" in t.market_codes for t in us_tracks)
    assert any("CN" in t.market_codes for t in cn_tracks)

    picked = select_music_track(market_code="US", mood="bright")
    assert picked is not None
    assert "US" in picked.market_codes or "GLOBAL" in picked.market_codes

    expr = build_synthetic_bgm_filter(picked, duration_seconds=6.0)
    assert expr.startswith("aevalsrc=")
    assert "d=6.000" in expr


def test_resolve_project_music_selection_returns_none_when_unselected() -> None:
    path, mix = resolve_project_music_selection(
        brief={"language": "en-US", "target_region": "US"},
        work_dir=Path("/tmp/unused-w6i3"),
        duration_seconds=15.0,
    )
    assert path is None
    assert mix.music_volume == 0.18
    assert mix.enable_music_ducking is True
    assert mix.music_fade_in_seconds == 0.3
    assert mix.music_fade_out_seconds == 0.8


def test_resolve_project_music_selection_respects_disable_flag(tmp_path: Path) -> None:
    custom = tmp_path / "bgm.wav"
    custom.write_bytes(b"RIFF")

    path, mix = resolve_project_music_selection(
        brief={
            "music_path": str(custom),
            "enable_background_music": False,
        },
        work_dir=tmp_path,
        duration_seconds=15.0,
    )
    assert path is None
    assert mix.enable_music_ducking is False


def test_resolve_project_music_selection_uses_explicit_path_and_design_defaults(
    tmp_path: Path,
) -> None:
    custom = tmp_path / "bgm.wav"
    custom.write_bytes(b"RIFF")

    path, mix = resolve_project_music_selection(
        brief={"music_path": str(custom)},
        work_dir=tmp_path,
        duration_seconds=15.0,
    )
    assert path == custom.resolve()
    assert mix.music_volume == 0.18
    assert mix.enable_music_ducking is True
    assert mix.music_fade_in_seconds == 0.3
    assert mix.music_fade_out_seconds == 0.8
