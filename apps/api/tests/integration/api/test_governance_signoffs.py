from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.identity_models import IdentityUserRecord
from app.adapters.db.session import get_db_session
from app.adapters.db.sv_agent_repository import SvAgentRepository
from app.adapters.db.tenant_models import TenantRecord
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.domain.sv_agent.entities import (
    GoalTrack,
    PerformanceWindow,
    RightsState,
    TargetPlatform,
    Task,
    TaskBrief,
)
from app.domain.sv_agent.runtime_records import ActorKind, ActorStamp
from app.main import create_app
from app.settings import settings
from tests.contracts.loader import build_validator, load_schema
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.api.conftest import (
    TEST_IDENTITY_HASH_KEY,
    TEST_RESOURCE_TICKET_SECRET,
    seed_bearer_identity,
)
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


def _official_review_validator():
    schema = load_schema("docs/contracts/schemas/sage-governance-signoff-v1.schema.json")
    return build_validator(
        {
            "$schema": schema["$schema"],
            "$defs": schema["$defs"],
            "$ref": "#/$defs/OfficialReviewRecord",
        }
    )


def _valid_gates() -> dict[str, bool]:
    return {
        "schema_valid": True,
        "security_checked": True,
        "tenant_isolated": True,
        "regression_green": True,
        "audit_trail_ready": True,
    }


async def _make_app_and_issuer(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    issuer = LocalTestOidcIssuer()
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    monkeypatch.setattr(settings, "sage_governance_write_transition_enabled", False)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings,
        "resource_ticket_secret",
        SecretStr(TEST_RESOURCE_TICKET_SECRET),
    )

    session_factory = async_sessionmaker(
        bind=db_session.bind,  # type: ignore[arg-type]
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    app = create_app()
    app.state.jwks_client = issuer.build_jwks_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_session
    return app, issuer, session_factory


async def _ensure_tenant(db_session: AsyncSession, tenant_id: UUID, label: str) -> UUID:
    existing = await db_session.get(TenantRecord, tenant_id)
    if existing is None:
        billing_id = uuid4()
        db_session.add(
            TenantRecord(
                id=tenant_id,
                name=f"M26 {label}",
                kind="personal",
                status="active",
                billing_account_id=billing_id,
            )
        )
        await db_session.flush()
        return billing_id
    if existing.billing_account_id is None:
        existing.billing_account_id = uuid4()
        await db_session.flush()
    return existing.billing_account_id


async def test_governance_signoff_anti_forgery_sod_immutability_and_cross_tenant_404(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, issuer, session_factory = await _make_app_and_issuer(db_session, monkeypatch)
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")

    tenant_a = SYNTHETIC_TEST_TENANT_ID
    billing_a = await _ensure_tenant(db_session, tenant_a, "tenant-a")
    tenant_b = uuid4()
    billing_b = await _ensure_tenant(db_session, tenant_b, "tenant-b")

    suffix = uuid4().hex[:6]
    producer_id = f"usr-m26-prod-{suffix}"
    verifier_id = f"usr-m26-ver-{suffix}"
    inactive_id = f"usr-m26-inact-{suffix}"
    decider_id = f"usr-m26-dec-{suffix}"
    other_tenant_user_id = f"usr-m26-b-{suffix}"

    decider_sub = f"sub-dec-{suffix}"
    other_sub = f"sub-b-{suffix}"

    async with session_factory() as seed:
        await seed_bearer_identity(
            seed,
            tenant_id=tenant_a,
            billing_account_id=billing_a,
            user_id=producer_id,
            issuer=issuer.issuer,
            subject=f"sub-prod-{suffix}",
            email=f"prod-{suffix}@example.test",
            role="member",
            hash_key=hash_key,
        )
        await seed_bearer_identity(
            seed,
            tenant_id=tenant_a,
            billing_account_id=billing_a,
            user_id=verifier_id,
            issuer=issuer.issuer,
            subject=f"sub-ver-{suffix}",
            email=f"ver-{suffix}@example.test",
            role="member",
            hash_key=hash_key,
        )
        await seed_bearer_identity(
            seed,
            tenant_id=tenant_a,
            billing_account_id=billing_a,
            user_id=inactive_id,
            issuer=issuer.issuer,
            subject=f"sub-inact-{suffix}",
            email=f"inact-{suffix}@example.test",
            role="member",
            hash_key=hash_key,
        )
        inactive_user = await seed.get(IdentityUserRecord, inactive_id)
        assert inactive_user is not None
        inactive_user.is_active = False
        await seed_bearer_identity(
            seed,
            tenant_id=tenant_a,
            billing_account_id=billing_a,
            user_id=decider_id,
            issuer=issuer.issuer,
            subject=decider_sub,
            email=f"dec-{suffix}@example.test",
            role="owner",
            hash_key=hash_key,
        )
        await seed_bearer_identity(
            seed,
            tenant_id=tenant_b,
            billing_account_id=billing_b,
            user_id=other_tenant_user_id,
            issuer=issuer.issuer,
            subject=other_sub,
            email=f"other-{suffix}@example.test",
            role="owner",
            hash_key=hash_key,
        )
        task = Task.new(
            TaskBrief.create(
                goal_track=GoalTrack.PRODUCT_REPLICATION,
                decision_question="Which concept yields compliant replay?",
                subject="Synthetic replay task",
                platform=TargetPlatform.TIKTOK_SHOP,
                market="US",
                language="en-US",
                performance_window=PerformanceWindow(
                    start=date(2026, 10, 1),
                    end=date(2026, 10, 7),
                    timezone="America/Los_Angeles",
                ),
                stop_condition="Stop before publish.",
                initial_rights_state=RightsState.ANALYSIS_ONLY,
            ),
            id=uuid4(),
            created_at=datetime.now(UTC),
        )
        await SvAgentRepository(seed, tenant_id=tenant_a).create_task(
            task,
            idempotency_key=f"m26-task-{suffix}",
            initiated_by=ActorStamp(kind=ActorKind.HUMAN, ref=producer_id),
            executed_by=ActorStamp(kind=ActorKind.AGENT, ref="sv-agent"),
        )
        await seed.commit()

    headers_a = {
        "Authorization": f"Bearer {issuer.sign(sub=decider_sub)}",
        "X-Billing-Account": str(billing_a),
    }
    headers_b = {
        "Authorization": f"Bearer {issuer.sign(sub=other_sub)}",
        "X-Billing-Account": str(billing_b),
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        base_payload = {
            "review_number": f"ORV-20261226-{suffix.upper()}",
            "candidate_slug": "scope-replay-sod",
            "asset_kind": "workflow",
            "engine_interface_version": "v1.4.0",
            "submitted_by": producer_id,
            "verified_by": verifier_id,
            "gates": _valid_gates(),
            "verdict": "publish",
        }

        # 1. Forged / non-existent user -> 422 SIGNOFF_ACTOR_INVALID
        forged = await client.post(
            "/api/v1/governance/signoffs",
            headers=headers_a,
            json={**base_payload, "submitted_by": "usr-does-not-exist"},
        )
        assert forged.status_code == 422, forged.text
        assert forged.json()["code"] == "SIGNOFF_ACTOR_INVALID"

        # 2. Cross-tenant user -> 422 SIGNOFF_ACTOR_INVALID
        cross = await client.post(
            "/api/v1/governance/signoffs",
            headers=headers_a,
            json={**base_payload, "verified_by": other_tenant_user_id},
        )
        assert cross.status_code == 422
        assert cross.json()["code"] == "SIGNOFF_ACTOR_INVALID"

        # 2b. Inactive tenant member -> 422 SIGNOFF_ACTOR_INVALID
        inactive = await client.post(
            "/api/v1/governance/signoffs",
            headers=headers_a,
            json={**base_payload, "verified_by": inactive_id},
        )
        assert inactive.status_code == 422
        assert inactive.json()["code"] == "SIGNOFF_ACTOR_INVALID"

        # 3. Duplicate actor (producer == verifier or verifier == decider) -> 409
        dup1 = await client.post(
            "/api/v1/governance/signoffs",
            headers=headers_a,
            json={**base_payload, "verified_by": producer_id},
        )
        assert dup1.status_code == 409
        assert dup1.json()["code"] == "SEPARATION_OF_DUTIES_VIOLATION"

        dup2 = await client.post(
            "/api/v1/governance/signoffs",
            headers=headers_a,
            json={**base_payload, "submitted_by": decider_id},
        )
        assert dup2.status_code == 409
        assert dup2.json()["code"] == "SEPARATION_OF_DUTIES_VIOLATION"

        # 4. Valid 3 distinct active members -> 201 matching OfficialReviewRecord
        created = await client.post(
            "/api/v1/governance/signoffs",
            headers=headers_a,
            json=base_payload,
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["submitted_by"] == producer_id
        assert body["verified_by"] == verifier_id
        assert body["decided_by"] == decider_id
        assert body["canonical_version"] == "strict_v2"
        official_doc = {
            "kind": "official_review_record",
            "review_number": body["review_number"],
            "candidate_slug": body["candidate_slug"],
            "asset_kind": body["asset_kind"],
            "engine_interface_version": body["engine_interface_version"],
            "submitted_by": body["submitted_by"],
            "verified_by": body["verified_by"],
            "decided_by": body["decided_by"],
            "gates": body["gates"],
            "verdict": body["verdict"],
        }
        assert list(_official_review_validator().iter_errors(official_doc)) == []
        signoff_id = body["id"]

        # 5. DB trigger enforces immutability (UPDATE & DELETE rejected)
        async with session_factory() as db:
            with pytest.raises(DBAPIError):
                async with db.begin_nested():
                    await db.execute(
                        text(
                            "UPDATE governance_signoff_records SET verdict = 'reject' "
                            "WHERE id = :id"
                        ),
                        {"id": UUID(signoff_id)},
                    )
            with pytest.raises(DBAPIError):
                async with db.begin_nested():
                    await db.execute(
                        text("DELETE FROM governance_signoff_records WHERE id = :id"),
                        {"id": UUID(signoff_id)},
                    )

        # 6. Cross-tenant GET returns identical 404 as non-existent UUID
        random_id = uuid4()
        missing_signoff = await client.get(
            f"/api/v1/governance/signoffs/{random_id}",
            headers=headers_b,
        )
        cross_signoff = await client.get(
            f"/api/v1/governance/signoffs/{signoff_id}",
            headers=headers_b,
        )
        assert missing_signoff.status_code == 404
        assert cross_signoff.status_code == 404
        assert cross_signoff.json()["code"] == missing_signoff.json()["code"]

        missing_replay = await client.get(
            f"/api/v1/tasks/{random_id}/matter-replay",
            headers=headers_b,
        )
        cross_replay = await client.get(
            f"/api/v1/tasks/{task.id}/matter-replay",
            headers=headers_b,
        )
        assert missing_replay.status_code == 404
        assert cross_replay.status_code == 404
        assert cross_replay.json()["code"] == missing_replay.json()["code"]

        # 7. Authorized Tenant A desktop alias + matter-replay returns valid contiguous stream
        desktop_get = await client.get(
            f"/api/desktop/v1/governance/signoffs/{signoff_id}",
            headers=headers_a,
        )
        assert desktop_get.status_code == 200, desktop_get.text
        assert desktop_get.json()["id"] == signoff_id

        replay = await client.get(
            f"/api/v1/tasks/{task.id}/matter-replay",
            headers=headers_a,
        )
        assert replay.status_code == 200, replay.text
        replay_body = replay.json()
        assert replay_body["replay_validation"]["status"] == "passed"
        assert replay_body["replay_validation"]["digest_verified"] is True
        versions = [e["stream_version"] for e in replay_body["stream"]]
        assert versions == list(range(1, len(versions) + 1))
