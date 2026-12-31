"""Ledger-guarded wrapper for independent script generation LLM worker calls."""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.points_ledger import PointsLedgerService
from app.domain.billing.price_card import (
    CostCapExceeded,
    LiveChargeLockedError,
    PriceCardModelUnpriced,
    estimate_text_tokens,
    extract_text_usage_tokens,
)
from app.domain.scripts.models import ScriptDraft
from app.domain.video.budget import BudgetExceeded
from app.ports.script_provider import (
    ProviderError,
    ScriptGenerationRequest,
    ScriptProvider,
)
from app.ports.tenant_quota import QuotaExceededError


class ScriptLedgerBlockedError(ProviderError):
    code = "BUDGET_CREDITS_LIMIT"

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message, attempt_count=0)
        self.code = code


class LedgerGuardedScriptProvider:
    """Wrap an external ScriptProvider so every call writes scope_type='script_generation' entries."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        job_id: UUID,
        provider: ScriptProvider,
        model: str,
        provider_label: str = "openai_compatible",
        max_tokens: int = 2500,
        project_id: UUID | None = None,
        sell_price_card_version: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._job_id = job_id
        self._provider = provider
        self._model = model
        self._provider_label = provider_label
        self._max_tokens = max_tokens
        self._project_id = project_id
        self._sell_price_card_version = sell_price_card_version

    async def generate(self, request: ScriptGenerationRequest) -> ScriptDraft:
        prompt_text = request.model_dump_json()
        est_in, est_out = estimate_text_tokens(prompt_text, max_output_tokens=self._max_tokens)
        reservation_id = uuid4()
        idempotency_key = hashlib.sha256(
            f"script_generation:{self._job_id}:{reservation_id}".encode()
        ).hexdigest()[:48]

        try:
            async with self._session_factory() as session, session.begin():
                if self._project_id is not None:
                    from app.adapters.db.video_project_repository import VideoProjectRepository

                    draft = await VideoProjectRepository(session).get_for_update(
                        self._project_id
                    )
                    if draft is None:
                        raise ScriptLedgerBlockedError(
                            "VIDEO_PROJECT_NOT_FOUND",
                            "The owning draft project no longer exists.",
                        )
                    if draft.cancelled_at is not None or draft.cancel_requested_at is not None:
                        raise ScriptLedgerBlockedError(
                            "PROJECT_CANCELLED",
                            "The owning draft project was cancelled.",
                        )
                    if draft.archived_at is not None:
                        promoted = draft.brief.get("promoted_to_project_id")
                        if promoted:
                            raise ScriptLedgerBlockedError(
                                "DRAFT_PROJECT_ALREADY_PROMOTED",
                                "The owning draft project was already promoted.",
                            )
                        raise ScriptLedgerBlockedError(
                            "PROJECT_ARCHIVED",
                            "The owning draft project was archived.",
                        )
                    ledger = PointsLedgerService(
                        session,
                        sell_price_card_version=self._sell_price_card_version
                        or draft.sell_price_card_version,
                    )
                    await ledger.reserve_sell(
                        reservation_id=reservation_id,
                        idempotency_key=idempotency_key,
                        scope_type="video_project",
                        operation="text",
                        provider=self._provider_label,
                        model=self._model,
                        units={"prompt_tokens": est_in, "completion_tokens": est_out},
                        project_id=self._project_id,
                        job_id=self._job_id,
                        step_key="script.generate",
                    )
                else:
                    ledger = PointsLedgerService(session)
                    await ledger.reserve(
                        reservation_id=reservation_id,
                        idempotency_key=idempotency_key,
                        scope_type="script_generation",
                        operation="text",
                        provider=self._provider_label,
                        model=self._model,
                        units={"prompt_tokens": est_in, "completion_tokens": est_out},
                        job_id=self._job_id,
                        step_key="script.generate",
                    )
        except (
            BudgetExceeded,
            CostCapExceeded,
            PriceCardModelUnpriced,
            LiveChargeLockedError,
            QuotaExceededError,
        ) as exc:
            raise ScriptLedgerBlockedError(exc.code, str(exc)) from exc

        try:
            script_draft = await self._provider.generate(request)
        except ProviderError as exc:
            outcome = getattr(exc, "submit_outcome", "unknown")
            if outcome == "not_accepted":
                async with self._session_factory() as session, session.begin():
                    await PointsLedgerService(session).release(
                        reservation_id=reservation_id,
                        outcome="rejected_not_accepted",
                        reason_code=exc.code,
                    )
            # Outcome unknown keeps the reservation open until reconciled.
            raise
        except Exception:
            # Unexpected exception keeps reservation open (fail closed).
            raise

        usage: dict[str, Any] | None = getattr(self._provider, "last_usage", None)
        used_in, used_out, estimated = extract_text_usage_tokens(
            usage,
            prompt_text=prompt_text,
            output_text=script_draft.model_dump_json(),
        )
        async with self._session_factory() as session, session.begin():
            await PointsLedgerService(
                session, sell_price_card_version=self._sell_price_card_version
            ).settle(
                reservation_id=reservation_id,
                actual_units={
                    "prompt_tokens": used_in,
                    "completion_tokens": used_out,
                },
                outcome="succeeded",
                usage_estimated=estimated,
            )
        return script_draft
