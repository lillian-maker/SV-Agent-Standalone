from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

ProviderKindValue = Literal["text", "image", "video", "voice", "music"]
ProviderVerificationStatus = Literal["unconfigured", "configured_unverified", "verified"]
ProviderProbeCategory = Literal[
    "ok",
    "auth_error",
    "rate_limited",
    "quota_exceeded",
    "timeout",
    "network_error",
    "endpoint_error",
    "unsupported",
]
SettingsWriteAccessModeValue = Literal[
    "oidc_governance",
    "settings_token_required",
    "forbidden",
]


class SetupWizardRequirementOutput(BaseModel):
    key: str
    title: str
    provider_key: str
    required_for: list[str]
    optional_backup_provider_keys: list[str] = Field(default_factory=list)
    status: ProviderVerificationStatus
    description: str


class SetupWizardSceneReadinessOutput(BaseModel):
    scene_code: str
    scene_key: str
    label: str
    required_providers: list[str]
    missing_providers: list[str]
    unverified_providers: list[str]
    ready: bool


class SetupWizardOutput(BaseModel):
    requirements: list[SetupWizardRequirementOutput]
    scenes: list[SetupWizardSceneReadinessOutput]
    fast_mode_ready: bool
    all_scenes_ready: bool
    ready_for_first_project: bool


class ProviderSettingOutput(BaseModel):
    provider_key: str
    label: str
    role: str
    kinds: list[ProviderKindValue]
    base_url: str
    model: str
    candidate_models: list[str]
    configured: bool
    masked_key: str | None
    source: Literal["database", "environment"] | None
    enabled: bool
    revision: int | None
    updated_at: datetime | None
    probe_supported: bool = True
    probe_proof_scope: str = ""
    manual_verification_hint: str | None = None
    verification_status: ProviderVerificationStatus = "unconfigured"
    verified_at: datetime | None = None
    last_probe_category: ProviderProbeCategory | None = None
    last_probe_detail: str | None = None


class ProviderSettingListOutput(BaseModel):
    providers: list[ProviderSettingOutput]
    encryption_configured: bool
    write_protected: bool
    write_access_mode: SettingsWriteAccessModeValue = "settings_token_required"
    can_write_settings: bool = True
    paid_calls_enabled: bool = True
    paid_calls_source: str = "env"
    live_charge_enabled: bool = False
    setup_wizard: SetupWizardOutput


class ProviderSettingUpdateInput(BaseModel):
    base_url: str = Field(min_length=1, max_length=2048)
    model: str = Field(min_length=1, max_length=200)
    api_key: str | None = Field(default=None, max_length=8192)
    enabled: bool = True


class ProviderTestOutput(BaseModel):
    provider_key: str
    ok: bool
    detail: str
    category: ProviderProbeCategory = "ok"
    checked_at: datetime | None = None
    proof_scope: str = ""


class ProviderDeleteOutput(BaseModel):
    provider_key: str
    deleted: bool


class TtsVoiceOutput(BaseModel):
    voice_id: str
    name: str
    category: str | None = None
    gender: str | None = None
    languages: list[str] = Field(default_factory=list)
    compatible: bool | None = None


class TtsVoiceListOutput(BaseModel):
    verified_voice_id: str
    warning: str
    voices: list[TtsVoiceOutput]
