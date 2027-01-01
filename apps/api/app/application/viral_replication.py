"""Commit-free application service for B7 viral replication runtime (AD-10)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import StoryboardVersionRecord
from app.adapters.db.repositories import ProductRepository
from app.adapters.db.studio_models import DirectUploadRecord
from app.adapters.db.viral_replication_models import (
    ViralReplicationContractRecord,
    ViralReplicationJobRecord,
)
from app.adapters.db.viral_replication_repository import ViralReplicationRepository
from app.application.direct_uploads import DirectUploadError, require_verified_uploads
from app.application.paid_calls_guard import ensure_paid_calls_enabled
from app.application.points_ledger import PointsLedgerService
from app.application.storyboard_reviews import StoryboardReviewService
from app.application.video_projects import StepBlocked
from app.application.video_shots import StoryboardProjectCreateCommand, VideoShotService
from app.domain.billing.sell_price_card import get_default_sell_price_card_registry
from app.domain.common.canonical import canonical_digest
from app.domain.video.scenes import SceneKey
from app.domain.viral_replication.contract_builder import (
    DEFAULT_COMPONENT_BY_MECHANISM,
    build_contract_artifacts,
)
from app.domain.viral_replication.fact_mapping import (
    UnconfirmedFactBindingError,
    map_reference_claims_to_facts,
    validate_selected_fact_ids_confirmed,
)
from app.domain.viral_replication.originality import resolve_fingerprint_hmac_key
from app.domain.viral_replication.rights import (
    RightsDeclarationError,
    parse_persisted_rights_declaration,
    validate_rights_declaration,
)
from app.settings import settings

VIRAL_REPLICATION_DECOMPOSE_EVENT = "viral_replication.decompose.v1"
VIRAL_REPLICATION_ADAPT_EVENT = "viral_replication.adapt.v1"
VIRAL_REPLICATION_DECOMPOSE_TASK = "app.worker.tasks.run_viral_replication_decompose"
VIRAL_REPLICATION_ADAPT_TASK = "app.worker.tasks.run_viral_replication_adapt"


class ViralReplicationError(Exception):
    def __init__(self, code: str, status: int, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.status = status
        self.detail = detail


@dataclass(frozen=True, slots=True)
class ViralReplicationStageDispatch:
    job_id: UUID
    status: str
    stage: str
    credits_reserved: int
    sell_price_card_version: str
    provisional: bool


@dataclass(frozen=True, slots=True)
class ViralReplicationCreateProjectResult:
    job_id: UUID
    video_project_id: UUID
    storyboard_version_id: UUID
    status: str
    script_gate_required: bool = True


@dataclass(frozen=True, slots=True)
class ViralReplicationReconcileResult:
    job_id: UUID
    status: str
    decision: Literal["confirm_charged", "confirm_not_charged"]
    reservation_id: UUID | None
    stage: str | None
    error_code: str


def _ensure_enabled() -> None:
    if not settings.viral_replication_enabled:
        raise ViralReplicationError(
            "VIRAL_REPLICATION_NOT_ENABLED",
            422,
            "Viral replication is not enabled in this environment.",
        )


def _validate_reference_upload(
    upload: DirectUploadRecord,
) -> None:
    if upload.status == "purged" or upload.purged_at is not None:
        raise ViralReplicationError(
            "REFERENCE_VIDEO_PURGED",
            409,
            "Reference video has expired and been purged. Please upload a new video.",
        )
    if upload.status != "verified":
        raise ViralReplicationError(
            "UPLOAD_NOT_VERIFIED",
            422,
            "Reference video upload has not passed verification.",
        )
    if upload.purpose != "reference_video":
        raise ViralReplicationError(
            "UPLOAD_TYPE_UNSUPPORTED",
            422,
            "Upload must have purpose='reference_video'.",
        )
    if upload.duration_seconds is not None and (
        upload.duration_seconds > float(settings.reference_video_max_duration_seconds)
    ):
        raise ViralReplicationError(
            "REFERENCE_VIDEO_TOO_LONG",
            422,
            f"Reference video duration ({upload.duration_seconds:.1f}s) exceeds maximum "
            f"allowed ({settings.reference_video_max_duration_seconds}s).",
        )


class ViralReplicationService:
    """Commit-free orchestration service for viral replication jobs."""

    def __init__(self, session: AsyncSession, *, tenant_id: UUID) -> None:
        self._session = session
        self._tenant_id = tenant_id
        self._repo = ViralReplicationRepository(session, tenant_id=tenant_id)
        self._products = ProductRepository(session, tenant_id=tenant_id)

    async def _require_job(
        self, job_id: UUID, *, for_update: bool = False
    ) -> ViralReplicationJobRecord:
        job = await self._repo.get_job(job_id, for_update=for_update)
        if job is None:
            raise ViralReplicationError(
                "VIRAL_REPLICATION_NOT_FOUND",
                404,
                "Viral replication job was not found.",
            )
        return job

    async def _load_upload_for_tenant(self, upload_id: UUID) -> DirectUploadRecord | None:
        return await self._session.scalar(
            select(DirectUploadRecord).where(
                DirectUploadRecord.tenant_id == self._tenant_id,
                DirectUploadRecord.id == upload_id,
            )
        )

    async def create_job(
        self,
        *,
        reference_upload_id: UUID,
        target_duration_seconds: int,
        aspect_ratio: str,
        language: str = "zh-CN",
        product_id: UUID | None = None,
        rights_declaration_input: dict[str, Any] | None = None,
        created_by_user_id: str | None = None,
        idempotency_key: str,
    ) -> ViralReplicationJobRecord:
        _ensure_enabled()
        existing = await self._repo.get_job_by_idempotency(idempotency_key)
        if existing is not None:
            return existing

        try:
            uploads = await require_verified_uploads(
                self._session,
                tenant_id=self._tenant_id,
                upload_ids=[reference_upload_id],
                allowed_purposes=frozenset({"reference_video"}),
            )
        except DirectUploadError as exc:
            raw_upload = await self._load_upload_for_tenant(reference_upload_id)
            if raw_upload is not None and (
                raw_upload.status == "purged" or raw_upload.purged_at is not None
            ):
                raise ViralReplicationError(
                    "REFERENCE_VIDEO_PURGED",
                    409,
                    "Reference video has expired and been purged. Please upload a new video.",
                ) from exc
            if raw_upload is None:
                raise ViralReplicationError(
                    "UPLOAD_NOT_FOUND",
                    404,
                    "Reference video upload was not found.",
                ) from exc
            raise ViralReplicationError(exc.code, exc.status, exc.detail) from exc

        upload = uploads[0]
        _validate_reference_upload(upload)
        if not upload.sha256:
            raise ViralReplicationError(
                "REFERENCE_PROBE_FAILED",
                422,
                "Reference video checksum is missing.",
            )

        snapshot_id: UUID | None = None
        if product_id is not None:
            snapshot = await self._products.get_latest_snapshot(product_id)
            if snapshot is None:
                raise ViralReplicationError(
                    "NOT_FOUND",
                    404,
                    "Referenced product was not found.",
                )
            snapshot_id = snapshot.id

        now = datetime.now(UTC)
        rights_dict: dict[str, Any] | None = None
        if rights_declaration_input is not None:
            try:
                decl = validate_rights_declaration(
                    accepted=bool(rights_declaration_input.get("accepted")),
                    policy_version=str(rights_declaration_input.get("policy_version") or ""),
                    scope=str(rights_declaration_input.get("scope") or "analysis_only"),
                    reference_upload_id=upload.id,
                    reference_sha256=upload.sha256,
                    declared_by_user_id=created_by_user_id,
                    now=now,
                )
            except RightsDeclarationError as exc:
                raise ViralReplicationError(exc.code, 422, str(exc)) from exc
            rights_dict = decl.to_dict()

        job = ViralReplicationJobRecord(
            id=uuid4(),
            tenant_id=self._tenant_id,
            reference_upload_id=upload.id,
            reference_sha256=upload.sha256.lower(),
            reference_duration_seconds=upload.duration_seconds,
            product_id=product_id,
            snapshot_id=snapshot_id,
            status="draft",
            target_duration_seconds=target_duration_seconds,
            aspect_ratio=aspect_ratio,
            language=language,
            sell_price_card_version=settings.viral_replication_sell_price_card_version,
            rights_declaration=rights_dict,
            source_fingerprints={},
            idempotency_key=idempotency_key,
            created_by_user_id=created_by_user_id,
            created_at=now,
            updated_at=now,
        )
        return await self._repo.add_job(job)

    async def get_job(self, job_id: UUID) -> ViralReplicationJobRecord:
        return await self._require_job(job_id)

    async def list_jobs(
        self,
        *,
        limit: int = 20,
        cursor_updated_at: datetime | None = None,
        cursor_id: UUID | None = None,
    ) -> list[ViralReplicationJobRecord]:
        return await self._repo.list_jobs(
            limit=limit,
            cursor_updated_at=cursor_updated_at,
            cursor_id=cursor_id,
        )

    async def is_reference_purged(self, upload_id: UUID) -> bool:
        upload = await self._load_upload_for_tenant(upload_id)
        return upload is None or upload.status == "purged" or upload.purged_at is not None

    async def get_contract(self, job_id: UUID) -> ViralReplicationContractRecord | None:
        return await self._repo.get_contract(job_id)

    async def list_artifacts(self, job_id: UUID) -> list[Any]:
        return await self._repo.list_artifacts(job_id)

    async def request_decompose(
        self,
        *,
        job_id: UUID,
        rights_declaration_input: dict[str, Any] | None = None,
        actor_user_id: str | None = None,
    ) -> ViralReplicationStageDispatch:
        _ensure_enabled()
        job = await self._require_job(job_id, for_update=True)
        if job.status == "decomposing" and job.decompose_reservation_id is not None:
            reg = get_default_sell_price_card_registry()
            quote = reg.quote_viral_replication_decompose(version=job.sell_price_card_version)
            return ViralReplicationStageDispatch(
                job_id=job.id,
                status=job.status,
                stage="decompose",
                credits_reserved=quote.credits,
                sell_price_card_version=quote.version,
                provisional=quote.provisional,
            )
        if job.status != "draft":
            raise ViralReplicationError(
                "VIRAL_REPLICATION_STATE_INVALID",
                409,
                f"Cannot decompose job in status '{job.status}'.",
            )

        upload = await self._load_upload_for_tenant(job.reference_upload_id)
        if upload is None:
            raise ViralReplicationError(
                "UPLOAD_NOT_FOUND",
                404,
                "Reference video upload was not found.",
            )
        _validate_reference_upload(upload)

        now = datetime.now(UTC)
        if rights_declaration_input is not None:
            try:
                decl = validate_rights_declaration(
                    accepted=bool(rights_declaration_input.get("accepted")),
                    policy_version=str(rights_declaration_input.get("policy_version") or ""),
                    scope=str(rights_declaration_input.get("scope") or "analysis_only"),
                    reference_upload_id=upload.id,
                    reference_sha256=job.reference_sha256,
                    declared_by_user_id=actor_user_id,
                    now=now,
                )
            except RightsDeclarationError as exc:
                raise ViralReplicationError(exc.code, 422, str(exc)) from exc
            job.rights_declaration = decl.to_dict()
        elif parse_persisted_rights_declaration(job.rights_declaration) is None:
            raise ViralReplicationError(
                "REFERENCE_RIGHTS_REQUIRED",
                422,
                "Explicit rights declaration is required before starting decomposition.",
            )

        try:
            await ensure_paid_calls_enabled("text")
        except StepBlocked as exc:
            raise ViralReplicationError(exc.code, 503, str(exc)) from exc

        res_id = job.decompose_reservation_id or uuid4()
        idem_key = job.decompose_idempotency_key or f"vr:decompose:{job.id}"
        ledger = PointsLedgerService(self._session, tenant_id=self._tenant_id)
        entry, quote = await ledger.reserve_viral_replication_stage(
            reservation_id=res_id,
            idempotency_key=idem_key,
            stage="decompose",
            viral_job_id=job.id,
            provider="fake-viral-decompose",
            model="local-ffmpeg+fake-v1",
            estimated_cost_cny=Decimal(0),
            sell_price_card_version=job.sell_price_card_version,
        )
        # M-2: always persist the ledger entry's authoritative reservation_id on idempotent replay.
        job.decompose_reservation_id = entry.reservation_id
        job.decompose_idempotency_key = entry.idempotency_key
        job.decompose_credits = quote.credits
        job.status = "decomposing"
        job.error_code = None
        job.error_detail = None
        job.updated_at = now
        await self._session.flush()
        await self._repo.enqueue_outbox_event(
            job_id=job.id,
            event_type=VIRAL_REPLICATION_DECOMPOSE_EVENT,
            task_name=VIRAL_REPLICATION_DECOMPOSE_TASK,
            now=now,
        )
        return ViralReplicationStageDispatch(
            job_id=job.id,
            status=job.status,
            stage="decompose",
            credits_reserved=quote.credits,
            sell_price_card_version=quote.version,
            provisional=quote.provisional,
        )

    async def freeze_contract(
        self,
        *,
        job_id: UUID,
        product_id: UUID,
        selected_fact_ids: Sequence[UUID],
        excluded_fact_ids: Sequence[UUID] = (),
        primary_mechanism: str,
        selected_component: str,
        extra_stop_conditions: Sequence[str] = (),
        rights_declaration_input: dict[str, Any] | None = None,
        actor_user_id: str | None = None,
    ) -> ViralReplicationContractRecord:
        _ensure_enabled()
        job = await self._require_job(job_id, for_update=True)
        existing_contract = await self._repo.get_contract(job.id)
        if existing_contract is not None:
            raise ViralReplicationError(
                "REPLICATION_CONTRACT_ALREADY_FROZEN",
                409,
                "Replication contract is already frozen and cannot be modified.",
            )
        if job.status != "decomposed":
            raise ViralReplicationError(
                "VIRAL_REPLICATION_STATE_INVALID",
                409,
                f"Cannot freeze contract in status '{job.status}'. Job must be decomposed first.",
            )

        now = datetime.now(UTC)
        if rights_declaration_input is not None:
            try:
                decl = validate_rights_declaration(
                    accepted=bool(rights_declaration_input.get("accepted")),
                    policy_version=str(rights_declaration_input.get("policy_version") or ""),
                    scope=str(rights_declaration_input.get("scope") or "analysis_only"),
                    reference_upload_id=job.reference_upload_id,
                    reference_sha256=job.reference_sha256,
                    declared_by_user_id=actor_user_id,
                    now=now,
                )
            except RightsDeclarationError as exc:
                raise ViralReplicationError(exc.code, 422, str(exc)) from exc
            job.rights_declaration = decl.to_dict()
        elif parse_persisted_rights_declaration(job.rights_declaration) is None:
            raise ViralReplicationError(
                "REFERENCE_RIGHTS_REQUIRED",
                422,
                "Explicit rights declaration is required before freezing contract.",
            )

        snapshot = await self._products.get_latest_snapshot(product_id)
        if snapshot is None:
            raise ViralReplicationError("NOT_FOUND", 404, "Product was not found.")
        all_facts_list = await self._products.list_facts(snapshot.id)
        all_facts = {f.id: f for f in all_facts_list}
        try:
            validated_selected, validated_excluded = validate_selected_fact_ids_confirmed(
                selected_fact_ids=selected_fact_ids,
                excluded_fact_ids=excluded_fact_ids,
                snapshot_facts=all_facts,
                snapshot_id=snapshot.id,
            )
        except UnconfirmedFactBindingError as exc:
            raise ViralReplicationError("FACT_UNCONFIRMED", 422, str(exc)) from exc

        claim_candidates = list((job.source_fingerprints or {}).get("claim_candidates") or ())
        selected_fact_map = {fid: all_facts[fid] for fid in validated_selected}
        hmac_key = resolve_fingerprint_hmac_key(settings)
        mapping = map_reference_claims_to_facts(
            claim_candidates=claim_candidates,
            selected_facts=selected_fact_map,
            excluded_fact_ids=validated_excluded,
            hmac_key=hmac_key,
        )

        rb_rec = await self._repo.get_latest_artifact(job.id, "reference_bundle")
        dm_rec = await self._repo.get_latest_artifact(job.id, "decomposition_map")
        ph_rec = await self._repo.get_latest_artifact(job.id, "pattern_hypothesis")
        if rb_rec is None or dm_rec is None or ph_rec is None:
            raise ViralReplicationError(
                "VIRAL_REPLICATION_STATE_INVALID",
                409,
                "Decomposition artifacts are missing.",
            )

        snapshot_digest = canonical_digest(
            {
                "snapshot_id": str(snapshot.id),
                "product_id": str(snapshot.source_id),
                "title": snapshot.title,
            }
        )
        comp = selected_component or DEFAULT_COMPONENT_BY_MECHANISM.get(
            primary_mechanism, "proof_device"
        )
        try:
            plan_art, fact_map_art, contract_art = build_contract_artifacts(
                job_id=job.id,
                reference_bundle=rb_rec.payload,
                decomposition_map=dm_rec.payload,
                pattern_hypothesis=ph_rec.payload,
                snapshot_id=snapshot.id,
                snapshot_digest=snapshot_digest,
                primary_mechanism=primary_mechanism,
                selected_component=comp,
                target_duration_seconds=job.target_duration_seconds,
                language=job.language,
                mapping=mapping,
                extra_stop_conditions=extra_stop_conditions,
                now=now,
            )
        except ValueError as exc:
            raise ViralReplicationError("INVALID_REQUEST", 422, str(exc)) from exc

        await self._repo.add_artifact(
            job_id=job.id,
            artifact_type="replication_plan",
            schema_version=plan_art["schema_version"],
            content_digest=plan_art["content_digest"],
            payload=plan_art,
            now=now,
        )
        await self._repo.add_artifact(
            job_id=job.id,
            artifact_type="fact_map",
            schema_version=fact_map_art["schema_version"],
            content_digest=fact_map_art["content_digest"],
            payload=fact_map_art,
            now=now,
        )
        await self._repo.add_artifact(
            job_id=job.id,
            artifact_type="replication_contract",
            schema_version=contract_art["schema_version"],
            content_digest=contract_art["content_digest"],
            payload=contract_art,
            now=now,
        )

        contract_row = ViralReplicationContractRecord(
            id=uuid4(),
            job_id=job.id,
            primary_mechanism=primary_mechanism,
            selected_component=comp,
            frozen_components=list(contract_art["frozen_components"]),
            execution_budget=dict(contract_art["frozen_configuration"]["execution_budget"]),
            rights_declaration=dict(job.rights_declaration or {}),
            stop_conditions=list(contract_art["stop_conditions"]),
            selected_fact_ids=list(contract_art["selected_fact_ids"]),
            excluded_fact_ids=list(contract_art["excluded_fact_ids"]),
            unsupported_claims=list(mapping.unsupported_labels),
            content_digest=contract_art["content_digest"],
            artifact_payload=contract_art,
            frozen_by_user_id=actor_user_id,
            frozen_at=now,
        )
        await self._repo.add_contract(contract_row)
        job.product_id = product_id
        job.snapshot_id = snapshot.id
        job.primary_mechanism = primary_mechanism
        job.selected_component = comp
        job.status = "contract_frozen"
        job.updated_at = now
        await self._session.flush()
        return contract_row

    async def request_adapt(
        self,
        *,
        job_id: UUID,
    ) -> ViralReplicationStageDispatch:
        _ensure_enabled()
        job = await self._require_job(job_id, for_update=True)
        if job.status == "adapting" and job.adapt_reservation_id is not None:
            reg = get_default_sell_price_card_registry()
            quote = reg.quote_viral_replication_adapt(version=job.sell_price_card_version)
            return ViralReplicationStageDispatch(
                job_id=job.id,
                status=job.status,
                stage="adapt",
                credits_reserved=quote.credits,
                sell_price_card_version=quote.version,
                provisional=quote.provisional,
            )
        contract = await self._repo.get_contract(job.id)
        if contract is None or job.status != "contract_frozen":
            raise ViralReplicationError(
                "REPLICATION_CONTRACT_NOT_FROZEN",
                409,
                "Replication contract must be frozen before adaptation.",
            )
        try:
            await ensure_paid_calls_enabled("text")
        except StepBlocked as exc:
            raise ViralReplicationError(exc.code, 503, str(exc)) from exc

        now = datetime.now(UTC)
        res_id = job.adapt_reservation_id or uuid4()
        idem_key = job.adapt_idempotency_key or f"vr:adapt:{job.id}"
        ledger = PointsLedgerService(self._session, tenant_id=self._tenant_id)
        entry, quote = await ledger.reserve_viral_replication_stage(
            reservation_id=res_id,
            idempotency_key=idem_key,
            stage="adapt",
            viral_job_id=job.id,
            provider="fake-viral-adapt",
            model="deterministic-pattern-v1",
            estimated_cost_cny=Decimal(0),
            sell_price_card_version=job.sell_price_card_version,
        )
        # M-2: always persist the ledger entry's authoritative reservation_id on idempotent replay.
        job.adapt_reservation_id = entry.reservation_id
        job.adapt_idempotency_key = entry.idempotency_key
        job.adapt_credits = quote.credits
        job.status = "adapting"
        job.error_code = None
        job.error_detail = None
        job.updated_at = now
        await self._session.flush()
        await self._repo.enqueue_outbox_event(
            job_id=job.id,
            event_type=VIRAL_REPLICATION_ADAPT_EVENT,
            task_name=VIRAL_REPLICATION_ADAPT_TASK,
            now=now,
        )
        return ViralReplicationStageDispatch(
            job_id=job.id,
            status=job.status,
            stage="adapt",
            credits_reserved=quote.credits,
            sell_price_card_version=quote.version,
            provisional=quote.provisional,
        )

    async def create_project_from_replicated_storyboard(
        self,
        *,
        job_id: UUID,
        title: str | None = None,
        created_by_user_id: str | None = None,
    ) -> ViralReplicationCreateProjectResult:
        """Strictly require StoryboardReviewService.approval_state == 'approved'.

        Always passes skip_script_gate=False so the created project stops at the script gate (Q5=A).
        """
        _ensure_enabled()
        job = await self._require_job(job_id, for_update=True)
        if job.video_project_id is not None and job.storyboard_version_id is not None:
            return ViralReplicationCreateProjectResult(
                job_id=job.id,
                video_project_id=job.video_project_id,
                storyboard_version_id=job.storyboard_version_id,
                status="awaiting_approval",
                script_gate_required=True,
            )
        if job.storyboard_version_id is None:
            raise ViralReplicationError(
                "VIRAL_REPLICATION_STATE_INVALID",
                409,
                "Adapted storyboard draft is not ready yet.",
            )
        approval = await StoryboardReviewService(self._session).approval_state(
            job.storyboard_version_id
        )
        if approval.status != "approved":
            raise ViralReplicationError(
                "STORYBOARD_NOT_APPROVED",
                409,
                f"Storyboard must be approved before creating a video project (status='{approval.status}').",
            )
        storyboard = await self._session.get(StoryboardVersionRecord, job.storyboard_version_id)
        if storyboard is None:
            raise ViralReplicationError("STORYBOARD_NOT_FOUND", 404, "Storyboard was not found.")

        selling_points: list[str] = []
        product_brief_extra: dict[str, Any] = {}
        contract = await self._repo.get_contract(job.id)
        if contract is not None and job.snapshot_id is not None:
            from app.domain.video.subject_prompt import (
                build_product_subject_spec,
                resolve_locked_appearance_text,
            )

            snapshot = await self._products.get_snapshot(job.snapshot_id)
            all_facts = {f.id: f for f in await self._products.list_facts(job.snapshot_id)}
            selected_facts = []
            for raw_fid in contract.selected_fact_ids:
                fact = all_facts.get(UUID(raw_fid))
                if fact is not None and fact.claim.strip():
                    selling_points.append(fact.claim.strip())
                    selected_facts.append(fact)
            excluded_facts = {
                UUID(raw_fid): all_facts[UUID(raw_fid)]
                for raw_fid in contract.excluded_fact_ids
                if UUID(raw_fid) in all_facts
            }
            subject_spec = build_product_subject_spec(
                snapshot=snapshot,
                selected_facts=selected_facts,
                excluded_facts=excluded_facts,
                is_bound=True,
            )
            if subject_spec is not None:
                product_brief_extra["product_name"] = subject_spec.product_name
                if snapshot is not None and snapshot.images:
                    product_brief_extra["product_images"] = list(snapshot.images)
                product_brief_extra["product_appearance_lock"] = (
                    resolve_locked_appearance_text(subject_spec)
                )
        if not selling_points:
            raise ViralReplicationError(
                "VIRAL_REPLICATION_STATE_INVALID",
                409,
                "Frozen contract has no confirmed selling points for project brief.",
            )

        project, _shots = await VideoShotService(
            self._session, tenant_id=self._tenant_id
        ).create_project_from_storyboard(
            StoryboardProjectCreateCommand(
                storyboard_id=storyboard.id,
                scene=SceneKey.S1_PRODUCT_DIRECT,
                title=title or "爆款复刻结构视频项目",
                brief={
                    **product_brief_extra,
                    "selling_points": selling_points,
                    "usage_scene": "日常使用场景",
                    "tone": "factual",
                    "aspect_ratio": job.aspect_ratio,
                    "duration_seconds": job.target_duration_seconds,
                    "language": job.language,
                    "viral_replication_job_id": str(job.id),
                },
                target_duration_seconds=job.target_duration_seconds,
                skip_script_gate=False,  # Q5=A: NEVER skip script gate!
                created_by_user_id=created_by_user_id,
            )
        )
        job.video_project_id = project.id
        job.updated_at = datetime.now(UTC)
        await self._session.flush()
        return ViralReplicationCreateProjectResult(
            job_id=job.id,
            video_project_id=project.id,
            storyboard_version_id=storyboard.id,
            status="awaiting_approval",
            script_gate_required=True,
        )

    async def reconcile_reconciling_job(
        self,
        *,
        job_id: UUID,
        decision: Literal["confirm_charged", "confirm_not_charged"],
        operator: str,
        note: str,
    ) -> ViralReplicationReconcileResult:
        """Operator reconciliation for a viral replication job stuck in 'reconciling'."""
        cleaned_operator = operator.strip()
        cleaned_note = note.strip()[:300]
        if not cleaned_operator:
            raise ViralReplicationError("INVALID_REQUEST", 422, "operator must not be empty.")
        if not cleaned_note:
            raise ViralReplicationError("INVALID_REQUEST", 422, "note must not be empty.")

        job = await self._repo.get_job(job_id, for_update=True)
        if job is None:
            raise ViralReplicationError(
                "VIRAL_REPLICATION_NOT_FOUND",
                404,
                "Viral replication job not found.",
            )
        if job.status != "reconciling":
            raise ViralReplicationError(
                "VIRAL_REPLICATION_STATE_INVALID",
                409,
                f"Job status '{job.status}' is not reconciling.",
            )

        ledger = PointsLedgerService(self._session, tenant_id=self._tenant_id)
        target_res_id: UUID | None = None
        target_stage: str | None = None
        for stage_name, cand_res_id in (
            ("adapt", job.adapt_reservation_id),
            ("decompose", job.decompose_reservation_id),
        ):
            if cand_res_id is None:
                continue
            reserve_row = await ledger.repository.get_reserve_entry(cand_res_id)
            terminal_row = await ledger.repository.get_terminal_entry(cand_res_id)
            if reserve_row is not None and terminal_row is None:
                target_res_id = cand_res_id
                target_stage = stage_name
                break

        meta = {"operator": cleaned_operator, "note": cleaned_note}
        if decision == "confirm_charged":
            err_code = "VIRAL_REPLICATION_RECONCILED_CHARGED"
            if target_res_id is not None:
                await ledger.settle(
                    reservation_id=target_res_id,
                    actual_units={"stage": target_stage or "decompose"},
                    outcome="reconciled_charged",
                    reason_code=err_code,
                    metadata=meta,
                )
        else:
            err_code = "VIRAL_REPLICATION_RECONCILED_NOT_CHARGED"
            if target_res_id is not None:
                await ledger.release(
                    reservation_id=target_res_id,
                    outcome="released",
                    reason_code=err_code,
                    metadata=meta,
                )

        job.status = "failed"
        job.error_code = err_code
        job.error_detail = f"Reconciled ({decision}) by {cleaned_operator}."
        job.updated_at = datetime.now(UTC)
        await self._session.flush()
        return ViralReplicationReconcileResult(
            job_id=job.id,
            status=job.status,
            decision=decision,
            reservation_id=target_res_id,
            stage=target_stage,
            error_code=err_code,
        )
