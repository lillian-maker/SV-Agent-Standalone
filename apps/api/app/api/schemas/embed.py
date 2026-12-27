from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

EmbedSubworkbenchSchema = Literal["review", "timeline-diff", "media-upload", "assets"]


class EmbedClaimCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subworkbench: str = Field(min_length=1, max_length=64)
    project_id: UUID | None = None
    script_id: UUID | None = None
    control_version_id: UUID | None = None
    variant_version_id: UUID | None = None
    ttl_seconds: int = Field(default=120, ge=30, le=300)
    context_pointers: dict[str, Any] | None = None


class EmbedClaimCreatedOutput(BaseModel):
    matter_ref: str
    subworkbench: EmbedSubworkbenchSchema
    embed_path: str
    expires_at: datetime


class EmbedClaimResolveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subworkbench: str | None = Field(default=None, max_length=64)


class EmbedClaimResolvedOutput(BaseModel):
    matter_ref: str
    subworkbench: EmbedSubworkbenchSchema
    project_id: UUID | None = None
    script_id: UUID | None = None
    control_version_id: UUID | None = None
    variant_version_id: UUID | None = None
    context_pointers: dict[str, Any] | None = None
