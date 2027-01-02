from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from app.domain.scripts.audience import AudienceProfileKey, audience_context
from app.domain.scripts.models import ShotExecutionClassHint, VoiceoverMode

PATTERN_CONTRACT_VERSION: Literal["p1.3c"] = "p1.3c"
PATTERN_V2_CONTRACT_VERSION: Literal["p2.0"] = "p2.0"
_COMPILED_PATTERN_CONTRACT_VERSIONS = frozenset(
    {"p1.3a", "p1.3b", PATTERN_CONTRACT_VERSION, PATTERN_V2_CONTRACT_VERSION}
)
PatternLanguage = Literal["en", "en-US", "zh-CN"]
SUPPORTED_PATTERN_LANGUAGES: tuple[PatternLanguage, ...] = ("en", "zh-CN")
V2_SUPPORTED_PATTERN_LANGUAGES: tuple[PatternLanguage, ...] = ("en-US", "en", "zh-CN")
_SUPPORTED_LANGUAGES = frozenset({"en", "en-US", "zh-CN"})
_FACT_BOUND_FIELDS = (
    "voiceover",
    "caption",
    "product_claims",
    "supported_fact_ids",
)
_V2_FACT_BOUND_FIELDS = (
    "voiceover",
    "voiceover_segments",
    "caption",
    "product_claims",
    "supported_fact_ids",
)
_SERVER_OWNED_FIELDS = (
    "phase.purpose",
    "visual",
    "action",
    "acceptance_shot",
    "titles",
    "tags",
    "shooting_list",
)
_V2_SERVER_OWNED_FIELDS = (
    "phase.purpose",
    "titles",
    "tags",
    "shooting_list",
)
_ACCEPTANCE_CHECKS = (
    "phase_order",
    "shot_plan",
    "timeline_budget",
    "speaking_rate",
    "fact_binding",
    "excluded_deny_set",
    "server_owned_copy",
)


class ServerOwnedCopyDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    visual: str
    action: str
    acceptance_shot: str
    title: str
    tag_suffix: str
    shooting_list: tuple[str, ...]


DEFAULT_SERVER_OWNED_COPY = ServerOwnedCopyDefinition(
    visual="Show the product clearly.",
    action="Demonstrate the referenced product fact.",
    acceptance_shot="The product and action are clearly visible.",
    title="Fact-led product script",
    tag_suffix="product-demo",
    shooting_list=("product", "clean background", "close-up detail"),
)


class PatternCompileError(ValueError):
    pass


class PatternPhaseDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    purpose: str
    shot_role: str
    fact_role: Literal["required_selected"] = "required_selected"


class PatternShotDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    phase_key: str
    role: str
    fact_role: Literal["required_selected"] = "required_selected"
    budget_weight: int = Field(ge=1)
    purpose: str | None = None
    recommended_shot_class: ShotExecutionClassHint | None = None

    def model_dump(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        data: dict[str, Any] = super().model_dump(*args, **kwargs)
        if data.get("purpose") is None:
            data.pop("purpose", None)
        if data.get("recommended_shot_class") is None:
            data.pop("recommended_shot_class", None)
        return data


class SpeakingRateDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    unit: Literal["words_per_second", "han_characters_per_second"]
    max: float = Field(gt=0)


class FieldPolicyDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fact_bound: tuple[str, ...]
    server_owned: tuple[str, ...]


class CtaPolicyDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["server_generic_no_offer", "server_promotion_final_cta"]


class AudiencePolicyDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["record_only", "server_owned_profile"] = "record_only"
    allowed_slots: tuple[str, ...] = ()
    profile_key: AudienceProfileKey | None = None


class CompiledPatternDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: str
    key: str
    version: str
    name: str
    hook_type: str
    duration_seconds: int = Field(gt=0)
    language: PatternLanguage
    phases: tuple[PatternPhaseDefinition, ...] = Field(min_length=1)
    shots: tuple[PatternShotDefinition, ...] = Field(min_length=1)
    speaking_rate: SpeakingRateDefinition
    field_policy: FieldPolicyDefinition
    server_owned_copy: ServerOwnedCopyDefinition
    cta_policy: CtaPolicyDefinition
    audience_policy: AudiencePolicyDefinition
    acceptance_checks: tuple[str, ...]
    voiceover_mode: VoiceoverMode = "strict_verbatim"
    preserve_shot_visuals: bool = False

    def model_dump(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        data: dict[str, Any] = super().model_dump(*args, **kwargs)
        if data.get("voiceover_mode") == "strict_verbatim":
            data.pop("voiceover_mode", None)
        if data.get("preserve_shot_visuals") is False:
            data.pop("preserve_shot_visuals", None)
        raw_shots = data.get("shots")
        if isinstance(raw_shots, list):
            for shot_dict in raw_shots:
                if isinstance(shot_dict, dict):
                    if shot_dict.get("purpose") is None:
                        shot_dict.pop("purpose", None)
                    if shot_dict.get("recommended_shot_class") is None:
                        shot_dict.pop("recommended_shot_class", None)
        return data

    @property
    def phase_sequence(self) -> tuple[str, ...]:
        return tuple(phase.key for phase in self.phases)

    @property
    def is_compiled_contract(self) -> bool:
        return self.contract_version in _COMPILED_PATTERN_CONTRACT_VERSIONS

    @property
    def is_v2_contract(self) -> bool:
        return self.contract_version == PATTERN_V2_CONTRACT_VERSION

    @property
    def shot_roles(self) -> tuple[str, ...]:
        return tuple(shot.role for shot in self.shots)


@dataclass(frozen=True, slots=True)
class DurationShotPlan:
    phase_key: str
    role: str
    budget_weight: int
    purpose: str | None = None
    recommended_shot_class: ShotExecutionClassHint | None = None


@dataclass(frozen=True, slots=True)
class DurationPatternPlan:
    duration_seconds: int
    phase_sequence: tuple[str, ...]
    shots: tuple[DurationShotPlan, ...]

    @property
    def shot_roles(self) -> tuple[str, ...]:
        return tuple(shot.role for shot in self.shots)


@dataclass(frozen=True, slots=True)
class CreativePattern:
    key: str
    version: str
    name: str
    hook_type: str
    duration_plans: tuple[DurationPatternPlan, ...]
    is_v2: bool = False

    @property
    def supported_durations(self) -> tuple[int, ...]:
        return tuple(plan.duration_seconds for plan in self.duration_plans)

    @property
    def all_phase_keys(self) -> frozenset[str]:
        return frozenset(
            phase_key
            for plan in self.duration_plans
            for phase_key in plan.phase_sequence
        )

    def plan_for(self, duration_seconds: int) -> DurationPatternPlan:
        plan = next(
            (
                item
                for item in self.duration_plans
                if item.duration_seconds == duration_seconds
            ),
            None,
        )
        if plan is None:
            raise PatternCompileError(f"duration is not supported: {duration_seconds}")
        return plan

    def compile(
        self,
        *,
        duration_seconds: int,
        language: str,
        audience_profile_key: AudienceProfileKey = "general",
    ) -> CompiledPatternDefinition:
        if language not in _SUPPORTED_LANGUAGES:
            raise PatternCompileError(f"language is not supported: {language}")
        plan = self.plan_for(duration_seconds)
        _validate_plan(plan)
        audience = audience_context(audience_profile_key)
        primary_roles = {
            phase_key: next(
                shot.role for shot in plan.shots if shot.phase_key == phase_key
            )
            for phase_key in plan.phase_sequence
        }
        is_v2 = self.is_v2
        return CompiledPatternDefinition(
            contract_version=(
                PATTERN_V2_CONTRACT_VERSION if is_v2 else PATTERN_CONTRACT_VERSION
            ),
            key=self.key,
            version=self.version,
            name=self.name,
            hook_type=self.hook_type,
            duration_seconds=duration_seconds,
            language=cast(PatternLanguage, language),
            phases=tuple(
                PatternPhaseDefinition(
                    key=phase_key,
                    purpose=safe_phase_purpose(phase_key),
                    shot_role=primary_roles[phase_key],
                )
                for phase_key in plan.phase_sequence
            ),
            shots=tuple(
                PatternShotDefinition(
                    phase_key=shot.phase_key,
                    role=shot.role,
                    budget_weight=shot.budget_weight,
                    purpose=shot.purpose,
                    recommended_shot_class=shot.recommended_shot_class,
                )
                for shot in plan.shots
            ),
            speaking_rate=SpeakingRateDefinition(
                unit=(
                    "han_characters_per_second"
                    if language == "zh-CN"
                    else "words_per_second"
                ),
                max=4.0 if language == "zh-CN" else 2.5,
            ),
            field_policy=FieldPolicyDefinition(
                fact_bound=_V2_FACT_BOUND_FIELDS if is_v2 else _FACT_BOUND_FIELDS,
                server_owned=_V2_SERVER_OWNED_FIELDS if is_v2 else _SERVER_OWNED_FIELDS,
            ),
            server_owned_copy=ServerOwnedCopyDefinition(
                visual=f"Show the product clearly in {audience.scene_context}.",
                action=f"Demonstrate the referenced product fact beside {audience.generic_prop}.",
                acceptance_shot=(
                    "The product and action are clearly visible during "
                    f"{audience.routine_moment}."
                ),
                title=f"Fact-led product script · {audience.label}",
                tag_suffix=f"product-demo-{audience.profile_key}",
                shooting_list=("product", audience.scene_context, audience.generic_prop),
            ),
            cta_policy=CtaPolicyDefinition(
                mode=(
                    "server_promotion_final_cta"
                    if self.key == "offer_cta"
                    else "server_generic_no_offer"
                )
            ),
            audience_policy=AudiencePolicyDefinition(
                mode="server_owned_profile",
                allowed_slots=(
                    ("titles", "tags", "shooting_list")
                    if is_v2
                    else (
                        "visual",
                        "action",
                        "acceptance_shot",
                        "titles",
                        "tags",
                        "shooting_list",
                    )
                ),
                profile_key=audience.profile_key,
            ),
            acceptance_checks=_ACCEPTANCE_CHECKS,
            voiceover_mode="embedded_claim" if is_v2 else "strict_verbatim",
            preserve_shot_visuals=is_v2,
        )


def _plan(
    duration_seconds: int,
    phase_sequence: tuple[str, ...],
    shots: tuple[tuple[str, str], ...],
    weights: tuple[int, ...],
) -> DurationPatternPlan:
    return DurationPatternPlan(
        duration_seconds=duration_seconds,
        phase_sequence=phase_sequence,
        shots=tuple(
            DurationShotPlan(
                phase_key=phase_key,
                role=role,
                budget_weight=weights[index],
            )
            for index, (phase_key, role) in enumerate(shots)
        ),
    )


_SHORT_WEIGHTS = (2, 4, 5, 4)
_MEDIUM_WEIGHTS = (3, 5, 5, 6, 6, 5)
_LONG_WEIGHTS = (4, 5, 6, 7, 7, 6, 5, 5)


CREATIVE_PATTERNS: tuple[CreativePattern, ...] = (
    CreativePattern(
        "problem_solution",
        "1.3",
        "Problem / Solution",
        "pain",
        (
            _plan(
                15,
                ("hook", "solution", "cta"),
                (("hook", "problem"), ("solution", "demo"), ("solution", "result"), ("cta", "cta")),
                _SHORT_WEIGHTS,
            ),
            _plan(
                30,
                ("hook", "problem", "solution", "cta"),
                (("hook", "problem"), ("problem", "problem"), ("problem", "demo"), ("solution", "demo"), ("solution", "result"), ("cta", "cta")),
                _MEDIUM_WEIGHTS,
            ),
            _plan(
                45,
                ("hook", "problem", "solution", "proof", "cta"),
                (("hook", "problem"), ("problem", "problem"), ("problem", "demo"), ("solution", "demo"), ("solution", "result"), ("proof", "proof"), ("proof", "detail"), ("cta", "cta")),
                _LONG_WEIGHTS,
            ),
        ),
    ),
    CreativePattern(
        "demo_first",
        "1.3",
        "Demo First",
        "result",
        (
            _plan(15, ("hook", "demo", "cta"), (("hook", "result"), ("demo", "steps"), ("demo", "detail"), ("cta", "cta")), _SHORT_WEIGHTS),
            _plan(30, ("hook", "demo", "proof", "cta"), (("hook", "result"), ("demo", "steps"), ("demo", "steps"), ("proof", "detail"), ("proof", "detail"), ("cta", "cta")), _MEDIUM_WEIGHTS),
            _plan(45, ("hook", "demo", "proof", "comparison", "cta"), (("hook", "result"), ("demo", "steps"), ("demo", "steps"), ("proof", "detail"), ("proof", "detail"), ("comparison", "proof"), ("comparison", "detail"), ("cta", "cta")), _LONG_WEIGHTS),
        ),
    ),
    CreativePattern(
        "before_after",
        "1.3",
        "Before / After",
        "contrast",
        (
            _plan(15, ("hook", "contrast", "cta"), (("hook", "before"), ("contrast", "transition"), ("contrast", "after"), ("cta", "cta")), _SHORT_WEIGHTS),
            _plan(30, ("hook", "before", "after", "cta"), (("hook", "before"), ("before", "before"), ("before", "transition"), ("after", "transition"), ("after", "after"), ("cta", "cta")), _MEDIUM_WEIGHTS),
            _plan(45, ("hook", "before", "after", "proof", "cta"), (("hook", "before"), ("before", "before"), ("before", "transition"), ("after", "transition"), ("after", "after"), ("proof", "proof"), ("proof", "detail"), ("cta", "cta")), _LONG_WEIGHTS),
        ),
    ),
    CreativePattern(
        "listicle",
        "1.3",
        "Listicle",
        "number",
        (
            _plan(15, ("hook", "items", "cta"), (("hook", "hook"), ("items", "item"), ("items", "item"), ("cta", "cta")), _SHORT_WEIGHTS),
            _plan(30, ("hook", "items", "recap", "cta"), (("hook", "hook"), ("items", "item"), ("items", "item"), ("items", "item"), ("recap", "item"), ("cta", "cta")), _MEDIUM_WEIGHTS),
            _plan(45, ("hook", "items", "proof", "recap", "cta"), (("hook", "hook"), ("items", "item"), ("items", "item"), ("items", "item"), ("proof", "detail"), ("proof", "detail"), ("recap", "item"), ("cta", "cta")), _LONG_WEIGHTS),
        ),
    ),
    CreativePattern(
        "testimonial",
        "1.3",
        "Testimonial",
        "experience",
        (
            _plan(15, ("hook", "experience", "cta"), (("hook", "person"), ("experience", "product"), ("experience", "usage"), ("cta", "cta")), _SHORT_WEIGHTS),
            _plan(30, ("hook", "context", "experience", "cta"), (("hook", "person"), ("context", "product"), ("context", "product"), ("experience", "usage"), ("experience", "usage"), ("cta", "cta")), _MEDIUM_WEIGHTS),
            _plan(45, ("hook", "context", "experience", "proof", "cta"), (("hook", "person"), ("context", "product"), ("context", "product"), ("experience", "usage"), ("experience", "usage"), ("proof", "proof"), ("proof", "detail"), ("cta", "cta")), _LONG_WEIGHTS),
        ),
    ),
    CreativePattern(
        "myth_busting",
        "1.3",
        "Myth Busting",
        "myth",
        (
            _plan(15, ("hook", "fact", "cta"), (("hook", "claim"), ("fact", "evidence"), ("fact", "demo"), ("cta", "cta")), _SHORT_WEIGHTS),
            _plan(30, ("hook", "myth", "fact", "cta"), (("hook", "claim"), ("myth", "evidence"), ("myth", "evidence"), ("fact", "demo"), ("fact", "demo"), ("cta", "cta")), _MEDIUM_WEIGHTS),
            _plan(45, ("hook", "myth", "fact", "proof", "cta"), (("hook", "claim"), ("myth", "evidence"), ("myth", "evidence"), ("fact", "demo"), ("fact", "demo"), ("proof", "proof"), ("proof", "detail"), ("cta", "cta")), _LONG_WEIGHTS),
        ),
    ),
    CreativePattern(
        "offer_cta",
        "1.3",
        "Offer / CTA",
        "offer",
        (
            _plan(15, ("hook", "benefits", "cta"), (("hook", "product"), ("benefits", "benefit"), ("benefits", "benefit"), ("cta", "cta")), _SHORT_WEIGHTS),
            _plan(30, ("hook", "benefits", "offer", "cta"), (("hook", "product"), ("benefits", "benefit"), ("benefits", "benefit"), ("offer", "offer"), ("offer", "offer"), ("cta", "cta")), _MEDIUM_WEIGHTS),
            _plan(45, ("hook", "benefits", "offer", "proof", "cta"), (("hook", "product"), ("benefits", "benefit"), ("benefits", "benefit"), ("offer", "offer"), ("offer", "offer"), ("proof", "proof"), ("proof", "detail"), ("cta", "cta")), _LONG_WEIGHTS),
        ),
    ),
)


def _v2_plan(
    duration_seconds: int,
    phase_sequence: tuple[str, ...],
    shots: tuple[tuple[str, str, str, ShotExecutionClassHint], ...],
    weights: tuple[int, ...],
) -> DurationPatternPlan:
    return DurationPatternPlan(
        duration_seconds=duration_seconds,
        phase_sequence=phase_sequence,
        shots=tuple(
            DurationShotPlan(
                phase_key=phase_key,
                role=role,
                budget_weight=weights[index],
                purpose=purpose,
                recommended_shot_class=shot_class,
            )
            for index, (phase_key, role, purpose, shot_class) in enumerate(shots)
        ),
    )


_V2_SHORT_WEIGHTS = (3, 4, 4, 4)
_V2_MEDIUM_WEIGHTS = (3, 5, 6, 6, 5, 5)
_T1 = ShotExecutionClassHint.T1_PRODUCT_HERO_I2V
_T2 = ShotExecutionClassHint.T2_HAND_INTERACTION_MID
_T3 = ShotExecutionClassHint.T3_WORN_CONCEALED_LIFESTYLE
_T4 = ShotExecutionClassHint.T4_PAIN_POINT_BROLL
_T5 = ShotExecutionClassHint.T5_EMOTIONAL_PAYOFF
_T6 = ShotExecutionClassHint.T6_STATIC_ENDCARD_PACKSHOT

V2_CREATIVE_PATTERNS: tuple[CreativePattern, ...] = (
    CreativePattern(
        "pov_pain_demo_v2",
        "2.0",
        "POV Pain to Demo (v2)",
        "pain_pov",
        (
            _v2_plan(
                15,
                ("hook", "solution", "cta"),
                (
                    ("hook", "problem", "hook", _T4),
                    ("solution", "demo", "demo", _T2),
                    ("solution", "hero", "hero", _T1),
                    ("cta", "cta", "payoff_cta", _T5),
                ),
                _V2_SHORT_WEIGHTS,
            ),
            _v2_plan(
                30,
                ("hook", "problem", "solution", "cta"),
                (
                    ("hook", "problem", "hook", _T4),
                    ("problem", "problem", "pain_escalation", _T4),
                    ("solution", "demo", "demo", _T2),
                    ("solution", "hero", "hero", _T1),
                    ("solution", "result", "result", _T2),
                    ("cta", "cta", "payoff_cta", _T5),
                ),
                _V2_MEDIUM_WEIGHTS,
            ),
        ),
        is_v2=True,
    ),
    CreativePattern(
        "discreet_lifestyle_v2",
        "2.0",
        "Discreet Lifestyle Montage (v2)",
        "identity",
        (
            _v2_plan(
                15,
                ("hook", "lifestyle", "cta"),
                (
                    ("hook", "person", "hook", _T3),
                    ("lifestyle", "lifestyle", "lifestyle", _T3),
                    ("lifestyle", "utility", "utility", _T2),
                    ("cta", "cta", "packshot_cta", _T1),
                ),
                _V2_SHORT_WEIGHTS,
            ),
            _v2_plan(
                30,
                ("hook", "lifestyle", "product", "cta"),
                (
                    ("hook", "person", "hook", _T3),
                    ("lifestyle", "lifestyle", "lifestyle_outdoor", _T3),
                    ("lifestyle", "lifestyle", "lifestyle_home", _T3),
                    ("product", "utility", "utility", _T2),
                    ("product", "hero", "hero", _T1),
                    ("cta", "cta", "packshot_cta", _T6),
                ),
                _V2_MEDIUM_WEIGHTS,
            ),
        ),
        is_v2=True,
    ),
    CreativePattern(
        "skit_reveal_v2",
        "2.0",
        "Skit Question & Reveal (v2)",
        "question_reveal",
        (
            _v2_plan(
                15,
                ("hook", "reveal", "cta"),
                (
                    ("hook", "question", "hook_question", _T3),
                    ("reveal", "contrast", "reaction_contrast", _T3),
                    ("reveal", "reveal", "product_reveal", _T1),
                    ("cta", "cta", "payoff_cta", _T6),
                ),
                _V2_SHORT_WEIGHTS,
            ),
            _v2_plan(
                30,
                ("hook", "reaction", "reveal", "cta"),
                (
                    ("hook", "question", "hook_question", _T3),
                    ("reaction", "contrast", "reaction_contrast", _T3),
                    ("reveal", "reveal", "product_reveal", _T2),
                    ("reveal", "hero", "hero", _T1),
                    ("cta", "payoff", "payoff", _T5),
                    ("cta", "cta", "payoff_cta", _T6),
                ),
                _V2_MEDIUM_WEIGHTS,
            ),
        ),
        is_v2=True,
    ),
    CreativePattern(
        "benefit_list_v2",
        "2.0",
        "Fast Benefit List (v2)",
        "benefit_list",
        (
            _v2_plan(
                15,
                ("hook", "items", "cta"),
                (
                    ("hook", "hook", "hook", _T4),
                    ("items", "item", "demo", _T2),
                    ("items", "item", "hero", _T1),
                    ("cta", "cta", "payoff_cta", _T6),
                ),
                _V2_SHORT_WEIGHTS,
            ),
            _v2_plan(
                30,
                ("hook", "items", "recap", "cta"),
                (
                    ("hook", "hook", "hook", _T4),
                    ("items", "item", "demo", _T2),
                    ("items", "item", "hero", _T1),
                    ("items", "item", "demo", _T2),
                    ("recap", "payoff", "payoff", _T5),
                    ("cta", "cta", "payoff_cta", _T6),
                ),
                _V2_MEDIUM_WEIGHTS,
            ),
        ),
        is_v2=True,
    ),
)

ALL_CREATIVE_PATTERNS: tuple[CreativePattern, ...] = (
    *CREATIVE_PATTERNS,
    *V2_CREATIVE_PATTERNS,
)


def get_creative_pattern(key: str) -> CreativePattern | None:
    return next((item for item in ALL_CREATIVE_PATTERNS if item.key == key), None)


def is_v2_pattern_key(key: str | None) -> bool:
    if not key:
        return False
    pattern = get_creative_pattern(key)
    return bool(pattern is not None and pattern.is_v2)


def _validate_plan(plan: DurationPatternPlan) -> None:
    if not plan.phase_sequence or not plan.shots:
        raise PatternCompileError("pattern plan must include phases and shots")
    if len(set(plan.phase_sequence)) != len(plan.phase_sequence):
        raise PatternCompileError("pattern phase keys must be unique")
    if sum(shot.budget_weight for shot in plan.shots) != plan.duration_seconds:
        raise PatternCompileError("pattern shot weights must sum to the target duration")
    phase_indexes = {phase_key: index for index, phase_key in enumerate(plan.phase_sequence)}
    shot_indexes = []
    for shot in plan.shots:
        if shot.phase_key not in phase_indexes:
            raise PatternCompileError("pattern shot references an unknown phase")
        shot_indexes.append(phase_indexes[shot.phase_key])
    if shot_indexes != sorted(shot_indexes):
        raise PatternCompileError("pattern shots must follow phase order")
    if set(shot_indexes) != set(range(len(plan.phase_sequence))):
        raise PatternCompileError("every pattern phase must own at least one shot")


def safe_phase_purpose(phase_key: str) -> str:
    return phase_key.replace("_", " ").title()


def compile_pattern(
    key: str,
    *,
    duration_seconds: int,
    language: str,
    audience_profile_key: AudienceProfileKey = "general",
) -> CompiledPatternDefinition:
    pattern = get_creative_pattern(key)
    if pattern is None:
        raise PatternCompileError(f"pattern is not supported: {key}")
    return pattern.compile(
        duration_seconds=duration_seconds,
        language=language,
        audience_profile_key=audience_profile_key,
    )


def load_persisted_pattern_definition(
    value: Mapping[str, object],
    *,
    pattern_key: str,
    pattern_version: str,
    duration_seconds: int,
    language: str,
) -> CompiledPatternDefinition:
    if value.get("contract_version") in _COMPILED_PATTERN_CONTRACT_VERSIONS:
        compiled = CompiledPatternDefinition.model_validate(value)
        if (
            compiled.key != pattern_key
            or compiled.version != pattern_version
            or compiled.duration_seconds != duration_seconds
            or compiled.language != language
        ):
            raise PatternCompileError("persisted pattern identity does not match generation")
        expected_unit = "han_characters_per_second" if language == "zh-CN" else "words_per_second"
        if compiled.speaking_rate.unit != expected_unit:
            raise PatternCompileError("persisted pattern speaking rate does not match language")
        return compiled

    try:
        hook_type = str(value["hook_type"])
        raw_phase_sequence = value["phase_sequence"]
        raw_shot_roles = value["shot_roles"]
    except KeyError as exc:
        raise PatternCompileError("persisted legacy pattern is unavailable") from exc
    if (
        not isinstance(raw_phase_sequence, Sequence)
        or isinstance(raw_phase_sequence, str)
        or not isinstance(raw_shot_roles, Sequence)
        or isinstance(raw_shot_roles, str)
    ):
        raise PatternCompileError("persisted legacy pattern is unavailable")
    phase_sequence = tuple(str(item) for item in raw_phase_sequence)
    shot_roles = tuple(str(item) for item in raw_shot_roles)
    if not phase_sequence or len(phase_sequence) != len(shot_roles):
        raise PatternCompileError("persisted legacy pattern plan is invalid")
    return CompiledPatternDefinition(
        contract_version=f"legacy-v{pattern_version}",
        key=pattern_key,
        version=pattern_version,
        name=pattern_key,
        hook_type=hook_type,
        duration_seconds=duration_seconds,
        language=cast(PatternLanguage, language),
        phases=tuple(
            PatternPhaseDefinition(
                key=phase_key,
                purpose=safe_phase_purpose(phase_key),
                shot_role=shot_roles[index],
            )
            for index, phase_key in enumerate(phase_sequence)
        ),
        shots=tuple(
            PatternShotDefinition(phase_key=phase_key, role=shot_roles[index], budget_weight=1)
            for index, phase_key in enumerate(phase_sequence)
        ),
        speaking_rate=SpeakingRateDefinition(
            unit=(
                "han_characters_per_second"
                if language == "zh-CN"
                else "words_per_second"
            ),
            max=4.0 if language == "zh-CN" else 2.5,
        ),
        field_policy=FieldPolicyDefinition(
            fact_bound=_FACT_BOUND_FIELDS,
            server_owned=_SERVER_OWNED_FIELDS,
        ),
        server_owned_copy=DEFAULT_SERVER_OWNED_COPY,
        cta_policy=CtaPolicyDefinition(mode="server_generic_no_offer"),
        audience_policy=AudiencePolicyDefinition(mode="record_only"),
        acceptance_checks=_ACCEPTANCE_CHECKS,
    )
