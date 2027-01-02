from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.billing.price_card import DEFAULT_PRICE_CARD_VERSION
from app.domain.common.product_identity import load_product_identity
from app.domain.video.budget import (
    DEFAULT_MAX_CREDITS,
    DEFAULT_MAX_IMAGES,
    DEFAULT_MAX_PAID_SUBMITS,
    DEFAULT_MAX_TEXT_CALLS,
    DEFAULT_MAX_TTS_CHARACTERS,
    DEFAULT_MAX_VIDEO_SECONDS,
    BudgetLimits,
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="REM_", env_file=".env", extra="ignore")

    app_name: str = Field(default_factory=lambda: load_product_identity().api_app_name)
    app_version: str = "0.1.0"
    provider_user_agent: str = Field(
        default_factory=lambda: load_product_identity().default_user_agent("0.1.0")
    )
    environment: Literal["development", "test", "staging", "production"] = "development"
    allow_private_provider_base_urls: bool = False
    database_url: str = (
        "postgresql+asyncpg://reverse_engineer_mode:local-development-only@"
        "localhost:55432/reverse_engineer_mode"
    )
    redis_url: str = "redis://localhost:56379/0"
    script_provider: Literal["deterministic", "openai_compatible"] = "deterministic"
    script_provider_key: str = "openai"
    credential_encryption_key: SecretStr | None = None
    access_token: SecretStr | None = None
    access_token_previous: SecretStr | None = None
    access_token_tenant_id: str | None = None
    access_token_tenant_map: SecretStr | None = None
    legacy_tenant_id: str | None = None
    settings_write_token: SecretStr | None = None
    settings_write_token_previous: SecretStr | None = None
    media_ticket_ttl_seconds: int = Field(default=120, ge=10, le=900)
    # Sage Desktop Bearer OIDC, identity hashing, v3 resource tickets & break-glass (M2-3)
    sage_desktop_oidc_issuer: str | None = None
    sage_desktop_oidc_jwks_uri: str | None = None
    sage_desktop_oidc_audience: str | None = None
    sage_desktop_oidc_client_id: str | None = None
    sage_desktop_jwks_cache_ttl_seconds: int = Field(default=300, ge=10, le=3600)
    sage_desktop_jwks_timeout_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    sage_desktop_jwks_allow_private_urls: bool = False
    sage_min_desktop_version: str = "0.2.11"
    sage_min_contract_epoch: str = "1.1"
    sage_governance_write_transition_enabled: bool = False
    identity_hash_key: SecretStr | None = None
    resource_ticket_secret: SecretStr | None = None
    resource_ticket_secret_previous: SecretStr | None = None
    break_glass_access_enabled: bool = False
    # Web Studio BFF session, OIDC PKCE & D13 launch ticket adapter (B1 / ADR 0018).
    sage_web_auth_enabled: bool = False
    sage_web_oidc_public_client: bool = False
    sage_web_oidc_issuer: str | None = None
    sage_web_oidc_auth_endpoint: str | None = None
    sage_web_oidc_token_endpoint: str | None = None
    sage_web_oidc_jwks_uri: str | None = None
    sage_web_oidc_end_session_endpoint: str | None = None
    sage_web_oidc_client_id: str | None = None
    sage_web_oidc_client_secret: SecretStr | None = None
    sage_web_oidc_audience: str | None = None
    sage_web_oidc_redirect_uri: str | None = None
    sage_web_oidc_scopes: str = "openid profile email"
    sage_web_oidc_timeout_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    sage_web_oidc_allow_private_urls: bool = False
    web_session_secret: SecretStr | None = None
    web_session_secret_previous: SecretStr | None = None
    web_session_idle_ttl_seconds: int = Field(default=28800, ge=60, le=604800)
    web_session_absolute_ttl_seconds: int = Field(default=86400, ge=300, le=2592000)
    web_session_max_concurrent: int = Field(default=5, ge=1, le=50)
    web_allowed_origins: str = ""
    trusted_proxy_hops: int = Field(default=1, ge=0, le=10)
    web_ticket_auth_enabled: bool = False
    web_ticket_secret: SecretStr | None = None
    web_ticket_secret_previous: SecretStr | None = None
    web_ticket_issuer: str = "sage"
    web_ticket_audience: str = ""
    web_ticket_max_ttl_seconds: int = Field(default=120, ge=10, le=120)
    provider_test_timeout_seconds: float = Field(default=10, ge=1, le=60)
    media_download_max_bytes: int = Field(
        default=512 * 1024 * 1024,
        ge=1024,
        le=2 * 1024 * 1024 * 1024,
    )
    tts_max_audio_bytes: int = Field(
        default=20 * 1024 * 1024,
        ge=1024,
        le=200 * 1024 * 1024,
    )
    media_contact_sheet_timeout_seconds: float = Field(default=15.0, ge=1.0, le=120.0)
    video_output_dir: str = "outputs/video-generations"
    video_project_output_dir: str = "outputs/video-projects"
    video_project_asset_max_bytes: int = Field(
        default=200 * 1024 * 1024,
        ge=1024,
        le=2 * 1024 * 1024 * 1024,
    )
    review_max_duration_deviation_seconds: float = Field(default=0.3, ge=0.0, le=10.0)
    review_warn_silence_ratio: float = Field(default=0.4, ge=0.0, le=1.0)
    review_max_silence_ratio: float = Field(default=0.8, ge=0.0, le=1.0)
    review_max_peak_db: float = Field(default=0.0, ge=-60.0, le=0.0)
    review_max_black_seconds: float = Field(default=0.0, ge=0.0, le=60.0)
    review_min_subtitle_cues: int = Field(default=1, ge=0, le=100)
    video_project_budget_max_images: int = Field(default=DEFAULT_MAX_IMAGES, ge=0, le=1000)
    video_project_budget_max_video_seconds: float = Field(
        default=DEFAULT_MAX_VIDEO_SECONDS,
        ge=0.0,
        le=3600.0,
    )
    video_project_budget_max_tts_characters: int = Field(
        default=DEFAULT_MAX_TTS_CHARACTERS,
        ge=0,
        le=1_000_000,
    )
    video_project_budget_max_paid_submits: int = Field(
        default=DEFAULT_MAX_PAID_SUBMITS,
        ge=0,
        le=1000,
    )
    video_project_budget_max_text_calls: int = Field(
        default=DEFAULT_MAX_TEXT_CALLS,
        ge=0,
        le=1000,
    )
    video_project_budget_max_credits: int = Field(
        default=DEFAULT_MAX_CREDITS,
        ge=0,
        le=1_000_000,
    )
    price_card_version: str = DEFAULT_PRICE_CARD_VERSION
    # Wave-4 live charge protection lock (D-87.3 / DEC-M3-02). MUST remain False.
    store_workflow_live_charge_enabled: bool = False
    video_project_execution_lease_seconds: int = Field(default=900, ge=30, le=7200)
    video_poll_interval_seconds: float = Field(default=10, ge=1, le=120)
    video_max_polls: int = Field(default=60, ge=1, le=240)
    tencent_mps_voice_id: str = "5mZxJZhSmJTjL7GoYfYI"
    cos_bucket: str = ""
    cos_region: str = "ap-singapore"
    cos_secret_id: SecretStr | None = None
    cos_secret_key: SecretStr | None = None
    cos_prefix: str = Field(
        default_factory=lambda: load_product_identity().default_cos_prefix
    )
    cos_legacy_read_prefixes: str = ""
    cos_presign_ttl_seconds: int = Field(default=900, ge=60, le=86400)
    cos_motion_reference_presign_ttl_seconds: int = Field(default=900, ge=60, le=900)
    outbox_max_delivery_attempts: int = Field(default=10, ge=1, le=1_000)
    outbox_max_delivery_age_seconds: int = Field(default=3_600, ge=60, le=604_800)
    outbox_retry_base_seconds: int = Field(default=5, ge=1, le=3_600)
    outbox_retry_max_seconds: int = Field(default=300, ge=1, le=86_400)
    celery_task_max_retries: int = Field(default=3, ge=1, le=20)
    celery_import_soft_time_limit: int = Field(default=60, ge=5, le=3_600)
    celery_import_time_limit: int = Field(default=90, ge=10, le=3_900)
    celery_script_soft_time_limit: int = Field(default=300, ge=5, le=3_600)
    celery_script_time_limit: int = Field(default=330, ge=10, le=3_900)
    celery_video_soft_time_limit: int = Field(default=420, ge=5, le=3_600)
    celery_video_time_limit: int = Field(default=480, ge=10, le=3_900)
    celery_worker_prefetch_multiplier: int = Field(default=1, ge=1, le=16)
    celery_worker_max_tasks_per_child: int = Field(default=100, ge=1, le=10_000)
    celery_visibility_timeout: int = Field(default=1_800, ge=60, le=86_400)
    video_polls_per_invocation: int = Field(default=1, ge=1, le=240)
    mcp_api_key_map: SecretStr | None = None
    sagepack_signing_key_id: str = ""
    sagepack_signing_private_key_file: str = ""
    sagepack_public_key_ring_file: str = ""
    oauth_protected_resource_issuer: str = ""
    # Production observability, readiness probes, and global paid-call kill switch (M3-5).
    paid_calls_enabled: bool = True
    paid_calls_redis_key: str = "rem:ops:paid_calls_enabled"
    metrics_scrape_token: SecretStr | None = None
    health_ready_cache_ttl_seconds: float = Field(default=2.0, ge=0.0, le=10.0)
    health_ready_require_worker: bool = False
    health_ready_require_redis: bool = True
    cos_endpoint_url: str = ""
    log_format: Literal["json", "text"] = "json"
    log_level: str = "INFO"
    # Studio API, SSE stream, direct uploads, tenant limits & metadata links (B3 / ADR 0021).
    studio_sse_heartbeat_seconds: float = Field(default=15.0, ge=0.05, le=120.0)
    studio_sse_max_lifetime_seconds: float = Field(default=300.0, ge=1.0, le=3600.0)
    studio_sse_poll_interval_seconds: float = Field(default=1.0, ge=0.02, le=10.0)
    studio_max_concurrent_sse_per_tenant: int = Field(default=5, ge=1, le=100)
    studio_max_concurrent_projects_per_tenant: int = Field(default=3, ge=1, le=50)
    studio_write_rate_limit_per_minute: int = Field(default=60, ge=1, le=1000)
    studio_high_cost_rate_limit_per_minute: int = Field(default=20, ge=1, le=500)
    studio_upload_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    studio_upload_image_max_bytes: int = Field(
        default=20 * 1024 * 1024,
        ge=1024,
        le=100 * 1024 * 1024,
    )
    studio_upload_video_max_bytes: int = Field(
        default=200 * 1024 * 1024,
        ge=1024,
        le=500 * 1024 * 1024,
    )
    studio_billing_manage_url: str = ""
    studio_help_url: str = ""
    studio_terms_url: str = ""
    studio_privacy_url: str = ""
    # Sell price card, ledger port, waivers & platform-managed credentials (B4 / AD-6).
    sell_price_card_version: str = "sell-provisional-v1"
    sell_price_card_path: str = ""
    # Max technical-review waiver rounds per tenant per UTC day (config name kept for compat).
    credits_daily_waiver_project_limit: int = Field(default=3, ge=0, le=100)
    local_ledger_default_available_credits: int = Field(default=0, ge=0, le=10_000_000)
    store_ledger_base_url: str = ""
    store_ledger_auth_token: SecretStr | None = None
    store_ledger_timeout_seconds: float = Field(default=5.0, ge=0.5, le=60.0)
    credential_encryption_key_previous: SecretStr | None = None
    platform_managed_credentials_enabled: bool = False
    platform_managed_credentials_redis_key: str = "rem:ops:platform_managed_credentials_enabled"
    platform_managed_tokenhub_api_key: SecretStr | None = None
    platform_managed_tencent_mps_secret: SecretStr | None = None
    platform_managed_tencent_vod_aigc_secret: SecretStr | None = None
    platform_managed_openai_api_key: SecretStr | None = None
    studio_confirmation_base_url: str = ""
    # Durable MCP runtime, auth registry, limits & deliverable URL settings (B6 / AD-5).
    mcp_quote_ttl_seconds: int = Field(default=1800, ge=60, le=86400)
    mcp_appeal_window_hours: int = Field(default=72, ge=1, le=720)
    mcp_download_url_ttl_seconds: int = Field(default=600, ge=30, le=3600)
    mcp_download_secret: SecretStr | None = None
    mcp_read_rate_limit_per_minute: int = Field(default=60, ge=1, le=1000)
    mcp_write_rate_limit_per_minute: int = Field(default=20, ge=1, le=500)
    mcp_key_rate_limit_per_minute: int = Field(default=30, ge=1, le=1000)
    mcp_default_tenant_monthly_budget: int = Field(default=2000, ge=0, le=10_000_000)
    mcp_default_key_monthly_budget: int = Field(default=500, ge=0, le=10_000_000)
    mcp_default_single_run_cap: int = Field(default=500, ge=0, le=1_000_000)
    mcp_fake_store_registry_enabled: bool = False
    mcp_web_base_url: str = ""
    # Batch variants, multi-aspect-ratio, fair scheduling & tenant quotas (B8 / AD-11 / ADR 0028).
    quota_timezone: str = "Asia/Shanghai"
    quota_default_daily_credits: int = Field(default=5000, ge=0, le=100_000_000)
    quota_default_monthly_credits: int = Field(default=50000, ge=0, le=1_000_000_000)
    quota_default_single_run_credits: int = Field(default=2000, ge=0, le=100_000_000)
    quota_default_batch_credits: int = Field(default=3000, ge=0, le=100_000_000)
    quota_default_max_variants_per_batch: int = Field(default=10, ge=1, le=100)
    quota_default_max_concurrent_projects: int = Field(default=3, ge=1, le=100)
    quota_default_max_concurrent_shots: int = Field(default=4, ge=1, le=200)
    scheduler_max_batch_in_flight_per_tenant: int = Field(default=1, ge=1, le=50)
    studio_feature_batch_variants: bool = True
    studio_feature_multi_aspect_ratio: bool = True
    # Max normal in-flight time of an accepted video task:
    # ceil(60 / 1) * (10s poll + 5s reconciler interval) + 900s execution lease = 1800s.
    shared_artifact_wait_timeout_seconds: int = Field(default=1800, ge=60, le=86_400)
    # Viral replication runtime, reference video retention & preview flags (B7 / AD-10).
    viral_replication_enabled: bool = False
    viral_replication_sell_price_card_version: str = "sell-provisional-v2"
    reference_video_retention_days: int = Field(default=7, ge=1, le=90)
    reference_video_max_duration_seconds: int = Field(default=180, ge=10, le=600)
    reference_video_allow_inline_preview: bool = False
    reference_video_purge_max_defer_hours: int = Field(default=24, ge=1, le=72)
    # Avatar licensing & multilingual dubbing (B9 / AD-12 / ADR 0029).
    studio_feature_avatar_dubbing: bool = False
    avatar_dubbing_sell_price_card_version: str = "sell-provisional-v3"
    avatar_tenant_upload_enabled: bool = False
    dubbing_supported_locales: str = "zh-CN,en-US"
    avatar_dubbing_enabled_target_regions: str = "CN,US"
    avatar_provider: Literal["fake"] = "fake"
    translation_provider: Literal["fake"] = "fake"
    dubbing_tts_provider: Literal["fake"] = "fake"
    # Provisional timeout (seconds) before reconciler releases dangling standalone
    # translation / script_generation reserves after a mid-call process crash (W4-FIX1).
    standalone_reservation_timeout_seconds: int = Field(default=1800, ge=60, le=86_400)
    # Native English narration TTS (W6-I3 / W6-Q1 v1.2 §3.5.2). Default strictly fake (off).
    english_tts_provider: Literal["fake", "tencent_cloud_tts"] = "fake"
    tencent_cloud_tts_base_url: str = "https://tts.tencentcloudapi.com"
    tencent_cloud_tts_region: str = "ap-guangzhou"
    tencent_cloud_tts_voice_id: str = "501009"
    tencent_cloud_tts_sample_rate: int = Field(default=24000, ge=8000, le=24000)

    def parsed_dubbing_supported_locales(self) -> tuple[str, ...]:
        items: list[str] = []
        for raw in self.dubbing_supported_locales.split(","):
            cleaned = raw.strip()
            if cleaned and cleaned not in items:
                items.append(cleaned)
        return tuple(items)

    def parsed_avatar_dubbing_enabled_target_regions(self) -> tuple[str, ...]:
        items: list[str] = []
        for raw in self.avatar_dubbing_enabled_target_regions.split(","):
            cleaned = raw.strip().upper()
            if cleaned and cleaned not in items:
                items.append(cleaned)
        return tuple(items)

    @model_validator(mode="after")
    def _validate_celery_time_limits(self) -> "Settings":
        pairs = (
            ("import", self.celery_import_soft_time_limit, self.celery_import_time_limit),
            ("script", self.celery_script_soft_time_limit, self.celery_script_time_limit),
            ("video", self.celery_video_soft_time_limit, self.celery_video_time_limit),
        )
        for label, soft, hard in pairs:
            if hard <= soft:
                raise ValueError(
                    f"celery_{label}_time_limit ({hard}) must exceed "
                    f"celery_{label}_soft_time_limit ({soft})"
                )
        max_time_limit = max(hard for _label, _soft, hard in pairs)
        if self.celery_visibility_timeout <= max_time_limit:
            raise ValueError(
                f"celery_visibility_timeout ({self.celery_visibility_timeout}) must exceed "
                f"the maximum task time limit ({max_time_limit})"
            )
        return self

    @property
    def private_provider_base_urls_allowed(self) -> bool:
        return self.allow_private_provider_base_urls and self.environment != "production"

    @property
    def sage_jwks_private_urls_allowed(self) -> bool:
        return self.sage_desktop_jwks_allow_private_urls and self.environment != "production"

    @property
    def sage_web_oidc_private_urls_allowed(self) -> bool:
        return self.sage_web_oidc_allow_private_urls and self.environment != "production"

    def parsed_web_allowed_origins(self) -> frozenset[str]:
        origins: set[str] = set()
        for raw in self.web_allowed_origins.split(","):
            cleaned = raw.strip().rstrip("/")
            if not cleaned:
                continue
            origins.add(cleaned.lower())
        return frozenset(origins)

    @field_validator("video_project_budget_max_images", mode="before")
    @classmethod
    def _default_max_images_when_unset(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_MAX_IMAGES
        return value

    @field_validator("video_project_budget_max_video_seconds", mode="before")
    @classmethod
    def _default_max_video_seconds_when_unset(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_MAX_VIDEO_SECONDS
        return value

    @field_validator("video_project_budget_max_tts_characters", mode="before")
    @classmethod
    def _default_max_tts_characters_when_unset(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_MAX_TTS_CHARACTERS
        return value

    @field_validator("video_project_budget_max_paid_submits", mode="before")
    @classmethod
    def _default_max_paid_submits_when_unset(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_MAX_PAID_SUBMITS
        return value

    @field_validator("video_project_budget_max_text_calls", mode="before")
    @classmethod
    def _default_max_text_calls_when_unset(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_MAX_TEXT_CALLS
        return value

    @field_validator("video_project_budget_max_credits", mode="before")
    @classmethod
    def _default_max_credits_when_unset(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_MAX_CREDITS
        return value

    def parsed_cos_legacy_read_prefixes(self) -> tuple[str, ...]:
        seen: list[str] = []
        active = self.cos_prefix.strip().strip("/")
        for raw in self.cos_legacy_read_prefixes.split(","):
            cleaned = raw.strip().strip("/")
            if not cleaned or cleaned == active or cleaned in seen:
                continue
            seen.append(cleaned)
        return tuple(seen)

    def video_project_budget_limits(self) -> BudgetLimits:
        return BudgetLimits(
            max_images=self.video_project_budget_max_images,
            max_video_seconds=self.video_project_budget_max_video_seconds,
            max_tts_characters=self.video_project_budget_max_tts_characters,
            max_paid_submits=self.video_project_budget_max_paid_submits,
            max_text_calls=self.video_project_budget_max_text_calls,
            max_credits=self.video_project_budget_max_credits,
        )


settings = Settings()
