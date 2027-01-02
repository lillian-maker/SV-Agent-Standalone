"""Unit tests for W6-I3 TikTok-style ASS subtitles, wrapping, highlight, and fact_gate parity."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from app.domain.products.entities import FactStatus, ProductFact, ProductSnapshot
from app.domain.video.ass_subtitles import (
    PLAY_RES_X,
    PLAY_RES_Y,
    SubtitleCue,
    extract_plain_cues_from_ass,
    render_ass_subtitles,
    resolve_subtitle_profile,
    strip_ass_tags,
    wrap_chinese_subtitle,
    wrap_english_subtitle,
)
from app.domain.video.fact_gate import FactSnapshotBundle, validate_subtitle_cues


def _make_en_bundle(claim: str) -> FactSnapshotBundle:
    now = datetime.now(UTC)
    pid = uuid4()
    sid = uuid4()
    fact = ProductFact.create(
        snapshot_id=sid,
        claim_type="feature",
        claim=claim,
        value={"text": claim},
        evidence_kind="manual",
        evidence_locator="sheet:1",
        evidence_excerpt=claim,
        confidence=0.95,
        status=FactStatus.CONFIRMED,
        updated_at=now,
    )
    snap = ProductSnapshot.create(
        id=sid,
        source_id=uuid4(),
        title="Momcozy KleanPal Pro",
        description="",
        created_at=now,
    )
    return FactSnapshotBundle(
        product_id=pid,
        snapshot=snap,
        selected_facts={fact.id: fact},
        excluded_facts={},
        all_snapshot_facts={fact.id: fact},
        market_code="US",
        locale="en-US",
        source_locale="en-US",
    )


def test_ass_profiles_match_design_v1_2_margins_and_platforms() -> None:
    tiktok = resolve_subtitle_profile("tiktok", locale="en-US")
    assert tiktok.font_size == 62
    assert tiktok.border_style == 1
    assert tiktok.primary_colour == "&H00FFFFFF"
    assert tiktok.margin_v == 380
    assert tiktok.margin_r == 160
    assert tiktok.margin_l == 90
    assert tiktok.outline == 3.5
    assert tiktok.shadow == 2.0

    brand = resolve_subtitle_profile("reels", locale="en-US", variant="brand")
    assert brand.outline == 1.5
    assert brand.shadow == 3.0

    skit_top = resolve_subtitle_profile("tiktok", locale="en-US", variant="skit_top")
    assert skit_top.alignment == 8
    assert skit_top.margin_v == 280

    douyin = resolve_subtitle_profile("douyin", locale="zh-CN")
    assert douyin.font_size == 64
    assert douyin.margin_v == 380
    assert douyin.margin_r == 160

    xhs = resolve_subtitle_profile("xiaohongshu", locale="zh-CN")
    assert xhs.font_size == 64

    wechat = resolve_subtitle_profile("wechat_channels", locale="zh-CN")
    assert wechat.font_size == 74


def test_english_wrapping_never_breaks_words_and_respects_line_width() -> None:
    text = "Rapid Wash cleans baby bottles effortlessly in nineteen short minutes"
    wrapped = wrap_english_subtitle(text, max_chars=30)
    lines = wrapped.split("\n")

    assert len(lines) >= 2
    assert all(len(line) <= 30 for line in lines)
    assert " ".join(lines) == text
    for word in text.split():
        assert any(word in line.split() for line in lines), f"Word split across lines: {word}"


def test_chinese_wrapping_respects_semantic_breaks_and_char_limit() -> None:
    text = "每天洗奶瓶手都累酸了，试试这台四合一全自动清洗机"
    wrapped = wrap_chinese_subtitle(text, max_chars=12)
    lines = wrapped.split("\n")

    assert len(lines) >= 2
    assert all(len(line) <= 13 for line in lines)
    assert "".join(lines) == text


def test_claim_highlight_and_stripped_text_pass_fact_gate() -> None:
    claim = "Rapid Wash in as little as 19 minutes"
    ass_text = render_ass_subtitles(
        [
            SubtitleCue(
                start_seconds=0.0,
                end_seconds=4.0,
                text=claim,
                kind="claim",
                highlight_terms=("Rapid Wash",),
            )
        ],
        locale="en-US",
        platform="tiktok",
    )

    assert f"PlayResX: {PLAY_RES_X}" in ass_text
    assert f"PlayResY: {PLAY_RES_Y}" in ass_text
    assert ",1,3.5,2.0,2,90,160,380,1" in ass_text or ",1,3.5,2,2,90,160,380,1" in ass_text
    assert "{\\c&H0047E3FF&}Rapid Wash{\\c&H00FFFFFF&}" in ass_text

    plain_cues = extract_plain_cues_from_ass(ass_text)
    assert len(plain_cues) == 1
    assert strip_ass_tags(plain_cues[0][2]) == claim

    gate = validate_subtitle_cues(
        cues=plain_cues,
        has_cta_cue=False,
        bundle=_make_en_bundle(claim),
    )
    assert gate.passed is True, gate.to_dict()


def test_non_claim_cue_is_not_highlighted() -> None:
    ass_text = render_ass_subtitles(
        [
            SubtitleCue(
                start_seconds=0.0,
                end_seconds=3.0,
                text="Tired of scrubbing bottles every night?",
                kind="connective",
                highlight_terms=("bottles",),
            )
        ],
        locale="en-US",
        platform="tiktok",
    )
    assert "\\c&H0047E3FF&" not in ass_text
