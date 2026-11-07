"""Allow the Tencent Cloud VOD AIGC provider credential.

Revision ID: 0018_tencent_vod_aigc_provider
Revises: 0017_tencent_mps_provider
Create Date: 2026-11-07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0018_tencent_vod_aigc_provider"
down_revision: str | None = "0017_tencent_mps_provider"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROVIDER_KEYS = (
    "'tokenhub', 'vod', 'deepseek', 'openai', 'anthropic', "
    "'poyo', 'seedance', 'siliconflow', 'tencent_mps', "
    "'tencent_vod_aigc', 'elevenlabs'"
)
_PREVIOUS_PROVIDER_KEYS = (
    "'tokenhub', 'vod', 'deepseek', 'openai', 'anthropic', "
    "'poyo', 'seedance', 'siliconflow', 'tencent_mps', 'elevenlabs'"
)


def upgrade() -> None:
    op.drop_constraint(
        "ck_provider_credentials_key",
        "provider_credentials",
        type_="check",
    )
    op.create_check_constraint(
        "ck_provider_credentials_key",
        "provider_credentials",
        f"provider_key IN ({_PROVIDER_KEYS})",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_provider_credentials_key",
        "provider_credentials",
        type_="check",
    )
    op.create_check_constraint(
        "ck_provider_credentials_key",
        "provider_credentials",
        f"provider_key IN ({_PREVIOUS_PROVIDER_KEYS})",
    )
