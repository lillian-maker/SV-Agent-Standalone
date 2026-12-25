from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.db.base import Base

_PROVIDER_KEYS = (
    "'tokenhub', 'vod', 'deepseek', 'openai', 'anthropic', "
    "'poyo', 'seedance', 'siliconflow', 'tencent_mps', "
    "'tencent_vod_aigc', 'elevenlabs'"
)


class ProviderCredentialRecord(Base):
    __tablename__ = "provider_credentials"
    __table_args__ = (
        CheckConstraint(
            f"provider_key IN ({_PROVIDER_KEYS})",
            name="ck_provider_credentials_key",
        ),
        CheckConstraint("revision >= 1", name="ck_provider_credentials_revision"),
        CheckConstraint(
            "octet_length(encrypted_api_key) BETWEEN 1 AND 8192",
            name="ck_provider_credentials_ciphertext_size",
        ),
        CheckConstraint(
            "octet_length(base_url) BETWEEN 1 AND 2048",
            name="ck_provider_credentials_base_url_size",
        ),
        CheckConstraint(
            "octet_length(model) BETWEEN 1 AND 200",
            name="ck_provider_credentials_model_size",
        ),
        CheckConstraint(
            "char_length(key_last4) <= 4",
            name="ck_provider_credentials_last4_size",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "tenants.id",
            ondelete="RESTRICT",
            name="fk_provider_credentials_tenant_id",
        ),
        primary_key=True,
    )
    provider_key: Mapped[str] = mapped_column(String(32), primary_key=True)
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    encrypted_api_key: Mapped[str] = mapped_column(Text, nullable=False)
    key_last4: Mapped[str] = mapped_column(String(4), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
