from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.domain.products.promotion import PromotionRender

VoiceoverMode = Literal["strict_verbatim", "embedded_claim"]
VoiceoverSegmentKind = Literal["connective", "claim"]


class ShotExecutionClassHint(StrEnum):
    """Metadata-only shot type hint (routing is handled by W6-I2)."""

    T1_PRODUCT_HERO_I2V = "T1_PRODUCT_HERO_I2V"
    T2_HAND_INTERACTION_MID = "T2_HAND_INTERACTION_MID"
    T3_WORN_CONCEALED_LIFESTYLE = "T3_WORN_CONCEALED_LIFESTYLE"
    T4_PAIN_POINT_BROLL = "T4_PAIN_POINT_BROLL"
    T5_EMOTIONAL_PAYOFF = "T5_EMOTIONAL_PAYOFF"
    T6_STATIC_ENDCARD_PACKSHOT = "T6_STATIC_ENDCARD_PACKSHOT"


class VoiceoverSegment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: VoiceoverSegmentKind
    text: str
    fact_id: UUID | None = None


class ScriptPhase(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: str
    purpose: str
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)


class ScriptShot(BaseModel):
    model_config = ConfigDict(frozen=True)

    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)
    phase_key: str
    role: str | None = None
    purpose: str | None = None
    recommended_shot_class: ShotExecutionClassHint | None = None
    voiceover: str
    voiceover_segments: list[VoiceoverSegment] = Field(default_factory=list)
    visual: str
    action: str
    camera: str | None = None
    caption: str
    acceptance_shot: str
    supported_fact_ids: list[UUID]
    product_claims: list[str] = Field(default_factory=list)
    promotion: PromotionRender | None = None


class ScriptDraft(BaseModel):
    model_config = ConfigDict(frozen=True)

    target_duration_seconds: int = Field(gt=0)
    language: str
    audience: str
    snapshot_id: UUID | None = None
    voiceover_mode: VoiceoverMode = "strict_verbatim"
    phases: list[ScriptPhase]
    shots: list[ScriptShot]
    titles: list[str]
    tags: list[str]
    shooting_list: list[str]


class FindingSeverity(StrEnum):
    BLOCKING = "blocking"


class ValidationFinding(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    path: str
    message: str
    severity: FindingSeverity = FindingSeverity.BLOCKING
    evidence: str | None = None


class ValidationReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    findings: list[ValidationFinding]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def blocking(self) -> list[ValidationFinding]:
        return [item for item in self.findings if item.severity is FindingSeverity.BLOCKING]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def acceptable(self) -> bool:
        return not self.blocking
