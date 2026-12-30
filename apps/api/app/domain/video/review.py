from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReviewThresholds:
    max_duration_deviation_seconds: float = 0.3
    multi_shot_duration_deviation_seconds: float = 0.5
    warn_silence_ratio: float = 0.4
    max_silence_ratio: float = 0.8
    max_peak_db: float = 0.0
    max_black_seconds: float = 0.0
    min_subtitle_cues: int = 1


@dataclass(frozen=True, slots=True)
class ReviewFacts:
    target_duration_seconds: float
    duration_seconds: float | None
    has_audio: bool | None
    has_subtitles: bool
    subtitle_cue_count: int
    audio_truncated: bool
    quality_available: bool
    mean_volume_db: float | None
    max_volume_db: float | None
    silence_seconds: float | None
    black_seconds: float | None
    failed_steps: int
    receipt_count: int
    receipts_redacted: bool
    artifact_present: bool
    artifact_sha256_matches: bool
    fact_binding_mode: str = "legacy_unbound"
    fact_traceability_valid: bool | None = None
    fact_claim_count: int = 0
    shot_count: int = 0
    failed_shots: int = 0
    reconciling_shots: int = 0
    assembly_stale: bool = False
    has_music: bool = False
    voiceover_duration_seconds: float | None = None
    has_voiceover_text: bool = False
    black_intervals: tuple[tuple[float, float], ...] = ()
    fade_transition_windows: tuple[tuple[float, float], ...] = ()
    # B9 conditional checks (opt-in; default None skips check for legacy projects).
    lip_sync_checked: bool = False
    lip_sync_av_delta_seconds: float | None = None
    lip_sync_transcript_overlap: float | None = None
    lip_sync_timing_offset_seconds: float | None = None
    translation_fact_checked: bool = False
    translation_fact_valid: bool | None = None
    translation_unconfirmed_count: int = 0
    talent_rights_checked: bool = False
    talent_rights_valid: bool | None = None
    talent_rights_invalid_count: int = 0


@dataclass(frozen=True, slots=True)
class ReviewCheck:
    key: str
    label: str
    status: str
    observed: object
    threshold: object
    detail: str


@dataclass(frozen=True, slots=True)
class ReviewEvaluation:
    verdict: str
    checks: tuple[ReviewCheck, ...]


def _check(
    *,
    key: str,
    label: str,
    passed: bool,
    observed: object,
    threshold: object,
    detail: str,
    warn: bool = False,
) -> ReviewCheck:
    return ReviewCheck(
        key=key,
        label=label,
        status="pass" if passed else ("warn" if warn else "fail"),
        observed=observed,
        threshold=threshold,
        detail=detail,
    )


def _effective_black_seconds(facts: ReviewFacts) -> float | None:
    if facts.black_seconds is None:
        return None
    if not facts.black_intervals or not facts.fade_transition_windows:
        return facts.black_seconds
    total = 0.0
    for start, end in facts.black_intervals:
        duration = max(0.0, end - start)
        in_fade = any(
            start >= (w_start - 0.15)
            and end <= (w_end + 0.15)
            and duration <= (w_end - w_start) + 0.2
            for w_start, w_end in facts.fade_transition_windows
        )
        if not in_fade:
            total += duration
    return round(total, 3)


def evaluate_review(
    facts: ReviewFacts,
    thresholds: ReviewThresholds,
    *,
    allow_silent: bool = False,
) -> ReviewEvaluation:
    silent_fast_mode = allow_silent and facts.has_audio is not True
    duration_tolerance = (
        max(
            thresholds.max_duration_deviation_seconds,
            thresholds.multi_shot_duration_deviation_seconds,
        )
        if (facts.shot_count > 1 or facts.target_duration_seconds >= 15.0)
        else thresholds.max_duration_deviation_seconds
    )
    effective_black = _effective_black_seconds(facts)
    checks: list[ReviewCheck] = [
        _check(
            key="artifact_present",
            label="成片存在",
            passed=facts.artifact_present,
            observed=facts.artifact_present,
            threshold=True,
            detail="The assembled artifact is stored in the controlled output root.",
        ),
        _check(
            key="artifact_sha256",
            label="成片 SHA-256",
            passed=facts.artifact_sha256_matches,
            observed=facts.artifact_sha256_matches,
            threshold=True,
            detail="The stored artifact hash matches the recorded assembly hash.",
        ),
        _check(
            key="failed_steps",
            label="失败步骤",
            passed=facts.failed_steps == 0,
            observed=facts.failed_steps,
            threshold=0,
            detail="No project step may be in a failed state.",
        ),
        _check(
            key="duration",
            label="目标时长",
            passed=(
                facts.duration_seconds is not None
                and abs(facts.duration_seconds - facts.target_duration_seconds)
                <= duration_tolerance
            ),
            observed=facts.duration_seconds,
            threshold={
                "target": facts.target_duration_seconds,
                "max_deviation": duration_tolerance,
            },
            detail="The final duration must stay within the target tolerance.",
        ),
        _check(
            key="audio_present",
            label="音轨存在",
            passed=facts.has_audio is True,
            observed=facts.has_audio,
            threshold=True,
            detail="The final artifact must contain an audio stream.",
        ),
        _check(
            key="audio_not_truncated",
            label="配音未截断",
            passed=not facts.audio_truncated,
            observed=facts.audio_truncated,
            threshold=False,
            detail="The recorded voiceover must not exceed the final video duration.",
        ),
        _check(
            key="subtitles",
            label="字幕存在",
            passed=(
                facts.has_subtitles and facts.subtitle_cue_count >= thresholds.min_subtitle_cues
            ),
            observed={
                "present": facts.has_subtitles,
                "cues": facts.subtitle_cue_count,
            },
            threshold={"min_cues": thresholds.min_subtitle_cues},
            detail="At least one readable subtitle cue must be present.",
        ),
        _check(
            key="quality_available",
            label="质量事实可用",
            passed=facts.quality_available,
            observed=facts.quality_available,
            threshold=True,
            detail="Loudness, silence and black-frame measurements must be available.",
        ),
        _check(
            key="peak_level",
            label="峰值电平",
            passed=(
                facts.max_volume_db is not None and facts.max_volume_db <= thresholds.max_peak_db
            ),
            observed=facts.max_volume_db,
            threshold={"max_db": thresholds.max_peak_db},
            detail="The measured peak must not exceed the configured ceiling.",
        ),
    ]
    if allow_silent:
        checks = [check for check in checks if check.key != "subtitles"]
    if silent_fast_mode:
        checks = [check for check in checks if check.key not in {"audio_present", "peak_level"}]
        checks.insert(
            4,
            _check(
                key="fast_mode_silent",
                label="快速模式静音",
                passed=True,
                observed={
                    "has_audio": facts.has_audio,
                    "has_subtitles": facts.has_subtitles,
                },
                threshold={"allowed": True},
                detail=(
                    "Fast mode is allowed to be silent; audio, subtitle, peak "
                    "and silence checks are not applicable."
                ),
            ),
        )
    if not silent_fast_mode:
        silence_ratio = (
            facts.silence_seconds / facts.duration_seconds
            if facts.silence_seconds is not None
            and facts.duration_seconds is not None
            and facts.duration_seconds > 0
            else None
        )
        if silence_ratio is None or silence_ratio > thresholds.max_silence_ratio:
            silence_status = "fail"
        elif silence_ratio > thresholds.warn_silence_ratio:
            silence_status = "warn"
        else:
            silence_status = "pass"
        checks.append(
            ReviewCheck(
                key="silence_ratio",
                label="静音比例",
                status=silence_status,
                observed=silence_ratio,
                threshold={
                    "warn_ratio": thresholds.warn_silence_ratio,
                    "max_ratio": thresholds.max_silence_ratio,
                },
                detail=(
                    "Short clips can contain intentional pauses. Ratios above the "
                    "warning threshold require human review; above the maximum fail."
                ),
            )
        )
    checks.extend(
        [
            _check(
                key="black_frames",
                label="黑帧",
                passed=(
                    effective_black is not None
                    and effective_black <= thresholds.max_black_seconds
                ),
                observed=effective_black,
                threshold={"max_seconds": thresholds.max_black_seconds},
                detail="The measured black-frame duration must stay within the limit.",
            ),
            _check(
                key="receipts_present",
                label="Provider 回执",
                passed=facts.receipt_count > 0,
                observed=facts.receipt_count,
                threshold={"min": 1},
                detail="At least one provider receipt should be present.",
                warn=True,
            ),
            _check(
                key="receipts_redacted",
                label="回执脱敏",
                passed=facts.receipts_redacted,
                observed=facts.receipts_redacted,
                threshold=True,
                detail="Receipts must not expose provider task ids or input digests.",
            ),
        ]
    )
    if facts.shot_count > 0:
        checks.append(
            _check(
                key="shots_complete",
                label="镜头完整性",
                passed=(
                    facts.failed_shots == 0
                    and facts.reconciling_shots == 0
                    and not facts.assembly_stale
                ),
                observed={
                    "shot_count": facts.shot_count,
                    "failed_shots": facts.failed_shots,
                    "reconciling_shots": facts.reconciling_shots,
                    "assembly_stale": facts.assembly_stale,
                },
                threshold={
                    "failed_shots": 0,
                    "reconciling_shots": 0,
                    "assembly_stale": False,
                },
                detail=(
                    "All shots must be completed without pending reconciliation "
                    "and the final assembly must not be stale."
                ),
            )
        )
    if facts.has_music and not silent_fast_mode and facts.has_voiceover_text:
        checks.append(
            _check(
                key="voiceover_present",
                label="口播音轨存在",
                passed=(
                    facts.voiceover_duration_seconds is not None
                    and facts.voiceover_duration_seconds > 0
                ),
                observed=facts.voiceover_duration_seconds,
                threshold={"min_seconds": 0.01},
                detail=(
                    "When background music is enabled on a narrated video, "
                    "a non-empty voiceover track must be present."
                ),
            )
        )
    if facts.fact_binding_mode == "bound":
        checks.append(
            _check(
                key="fact_traceability",
                label="事实追溯",
                passed=facts.fact_traceability_valid is True,
                observed={
                    "valid": facts.fact_traceability_valid,
                    "claim_count": facts.fact_claim_count,
                },
                threshold={"valid": True},
                detail=(
                    "Bound video projects must keep all bound facts confirmed/locked "
                    "and trace product claims to their source fact IDs."
                ),
            )
        )
    if facts.lip_sync_checked:
        delta_ok = (
            facts.lip_sync_av_delta_seconds is not None
            and facts.lip_sync_av_delta_seconds <= 0.35
        )
        overlap_ok = (
            facts.lip_sync_transcript_overlap is not None
            and facts.lip_sync_transcript_overlap >= 0.80
        )
        offset_ok = (
            facts.lip_sync_timing_offset_seconds is not None
            and facts.lip_sync_timing_offset_seconds <= 0.50
        )
        checks.append(
            _check(
                key="lip_sync_alignment",
                label="口型与配音时间轴对齐",
                passed=delta_ok and overlap_ok and offset_ok,
                observed={
                    "av_delta_seconds": facts.lip_sync_av_delta_seconds,
                    "transcript_overlap": facts.lip_sync_transcript_overlap,
                    "timing_offset_seconds": facts.lip_sync_timing_offset_seconds,
                },
                threshold={
                    "max_av_delta_seconds": 0.35,
                    "min_transcript_overlap": 0.80,
                    "max_timing_offset_seconds": 0.50,
                },
                detail=(
                    "Verifies audio/video duration delta and ASR transcript alignment "
                    "against localized subtitles. Visual pixel-level lip sync stays in known_unknowns."
                ),
            )
        )
    if facts.translation_fact_checked:
        checks.append(
            _check(
                key="translation_fact_consistency",
                label="翻译卖点一致性",
                passed=(
                    facts.translation_fact_valid is True
                    and facts.translation_unconfirmed_count == 0
                ),
                observed={
                    "valid": facts.translation_fact_valid,
                    "unconfirmed_count": facts.translation_unconfirmed_count,
                },
                threshold={"valid": True, "unconfirmed_count": 0},
                detail=(
                    "Localized voiceover and captions must exactly match human-confirmed "
                    "product_fact_translations with no market-prohibited claims."
                ),
            )
        )
    if facts.talent_rights_checked:
        checks.append(
            _check(
                key="talent_rights_valid",
                label="肖像与声音授权有效",
                passed=(
                    facts.talent_rights_valid is True
                    and facts.talent_rights_invalid_count == 0
                ),
                observed={
                    "valid": facts.talent_rights_valid,
                    "invalid_count": facts.talent_rights_invalid_count,
                },
                threshold={"valid": True, "invalid_count": 0},
                detail=(
                    "All referenced avatar likeness and voice licenses must remain "
                    "approved, authorized, unexpired, and valid for target_region and locale."
                ),
            )
        )
    if any(check.status == "fail" for check in checks):
        verdict = "fail"
    elif any(check.status == "warn" for check in checks):
        verdict = "warn"
    else:
        verdict = "pass"
    return ReviewEvaluation(verdict=verdict, checks=tuple(checks))
