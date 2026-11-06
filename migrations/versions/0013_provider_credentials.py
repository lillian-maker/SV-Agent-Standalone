"""Add encrypted provider credentials configured from the settings UI.

Revision ID: 0013_provider_credentials
Revises: 0012_sv_agent_persistence
Create Date: 2026-11-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013_provider_credentials"
down_revision: str | None = "0012_sv_agent_persistence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROVIDER_KEYS = (
    "'tokenhub', 'vod', 'deepseek', 'openai', 'anthropic', "
    "'poyo', 'seedance', 'siliconflow', 'elevenlabs'"
)


def upgrade() -> None:
    op.create_table(
        "provider_credentials",
        sa.Column("provider_key", sa.String(length=32), primary_key=True),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("model", sa.String(length=200), nullable=False),
        sa.Column("encrypted_api_key", sa.Text(), nullable=False),
        sa.Column("key_last4", sa.String(length=4), nullable=False),
        sa.Column(
            "enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column(
            "revision", sa.Integer(), nullable=False, server_default=sa.text("1")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"provider_key IN ({_PROVIDER_KEYS})",
            name="ck_provider_credentials_key",
        ),
        sa.CheckConstraint("revision >= 1", name="ck_provider_credentials_revision"),
        sa.CheckConstraint(
            "octet_length(encrypted_api_key) BETWEEN 1 AND 8192",
            name="ck_provider_credentials_ciphertext_size",
        ),
        sa.CheckConstraint(
            "octet_length(base_url) BETWEEN 1 AND 2048",
            name="ck_provider_credentials_base_url_size",
        ),
        sa.CheckConstraint(
            "octet_length(model) BETWEEN 1 AND 200",
            name="ck_provider_credentials_model_size",
        ),
        sa.CheckConstraint(
            "char_length(key_last4) <= 4",
            name="ck_provider_credentials_last4_size",
        ),
    )


def downgrade() -> None:
    op.drop_table("provider_credentials")
