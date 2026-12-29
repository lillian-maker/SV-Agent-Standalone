from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from typing import Any
from uuid import UUID

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import ORMExecuteState, Session

from app.adapters.db import avatar_dubbing_models as _avatar_dubbing_models  # noqa: F401
from app.adapters.db import batch_quota_models as _batch_quota_models  # noqa: F401
from app.adapters.db import delivery_envelope_models as _delivery_envelope_models  # noqa: F401
from app.adapters.db import governance_models as _governance_models  # noqa: F401
from app.adapters.db import identity_models as _identity_models  # noqa: F401
from app.adapters.db import mcp_idempotency_models as _mcp_idempotency_models  # noqa: F401
from app.adapters.db import media_asset_models as _media_asset_models  # noqa: F401
from app.adapters.db import motion_reference_models as _motion_reference_models  # noqa: F401
from app.adapters.db import platform_credential_models as _platform_credential_models  # noqa: F401
from app.adapters.db import points_ledger_models as _points_ledger_models  # noqa: F401
from app.adapters.db import studio_models as _studio_models  # noqa: F401
from app.adapters.db import tenant_models as _tenant_models  # noqa: F401
from app.adapters.db import video_shot_models as _video_shot_models  # noqa: F401
from app.adapters.db import viral_replication_models as _viral_replication_models  # noqa: F401
from app.adapters.db import web_session_models as _web_session_models  # noqa: F401
from app.adapters.mcp import models as _mcp_models  # noqa: F401
from app.domain.tenancy.errors import (
    TenantContextMismatchError,
    TenantContextRequiredError,
)

TENANT_SESSION_INFO_KEY = "tenant_id"
SYSTEM_QUERY_EXECUTION_OPTION = "allow_cross_tenant_system_query"

DIRECT_TENANT_BUSINESS_TABLES: frozenset[str] = frozenset(
    {
        "product_sources",
        "jobs",
        "outbox_events",
        "provider_credentials",
        "video_projects",
        "video_project_outbox_events",
        "worker_dead_letters",
        "video_generations",
        "sv_tasks",
        "sv_command_receipts",
        "motion_reference_presets",
        "governance_signoff_records",
        "mcp_idempotency_records",
        "media_assets",
        "tenant_points_accounts",
        "points_ledger_entries",
        "credit_waiver_entries",
        "direct_uploads",
        "tenant_rate_limit_windows",
        "tenant_sse_connections",
        "studio_idempotency_records",
        "video_delivery_envelopes",
        "mcp_api_keys",
        "mcp_key_monthly_usage",
        "mcp_uploads",
        "mcp_quotes",
        "mcp_runs",
        "mcp_appeals",
        "video_batches",
        "batch_shared_artifacts",
        "tenant_quota_policies",
        "tenant_quota_audit_events",
        "viral_replication_jobs",
        "viral_replication_outbox_events",
        "tenant_licensed_talent_assets",
    }
)

DIRECT_TENANT_TABLE_NAMES: frozenset[str] = DIRECT_TENANT_BUSINESS_TABLES | frozenset(
    {
        "org_units",
        "tenant_memberships",
    }
)

# Never falls back to any default/legacy tenant UUID.
_ACTIVE_TENANT_ID: ContextVar[UUID | None] = ContextVar("rem_active_tenant_id", default=None)
_GUARD_INSTALLED = False


def get_active_tenant_id() -> UUID | None:
    return _ACTIVE_TENANT_ID.get()


@contextmanager
def tenant_scope(tenant_id: UUID | None) -> Iterator[UUID | None]:
    """Bind or explicitly clear the ambient tenant ContextVar for the current scope."""
    token = _ACTIVE_TENANT_ID.set(tenant_id)
    try:
        yield tenant_id
    finally:
        _ACTIVE_TENANT_ID.reset(token)


def bind_session_tenant(session: AsyncSession, tenant_id: UUID) -> None:
    """Bind one immutable tenant_id to an AsyncSession."""
    install_tenant_orm_guards()
    existing = session.info.get(TENANT_SESSION_INFO_KEY)
    if existing is not None and existing != tenant_id:
        raise TenantContextMismatchError(
            f"session is already bound to tenant {existing}, cannot rebind to {tenant_id}"
        )
    session.info[TENANT_SESSION_INFO_KEY] = tenant_id


def resolve_session_tenant(
    session: AsyncSession,
    explicit_tenant_id: UUID | None = None,
) -> UUID:
    """Resolve the active tenant UUID for a repository without any default fallback."""
    install_tenant_orm_guards()
    bound: UUID | None = session.info.get(TENANT_SESSION_INFO_KEY)
    if explicit_tenant_id is not None:
        if bound is not None and bound != explicit_tenant_id:
            raise TenantContextMismatchError(
                f"explicit tenant {explicit_tenant_id} conflicts with session tenant {bound}"
            )
        return explicit_tenant_id
    if bound is not None:
        return bound
    ambient = _ACTIVE_TENANT_ID.get()
    if ambient is not None:
        session.info[TENANT_SESSION_INFO_KEY] = ambient
        return ambient
    raise TenantContextRequiredError(
        "A valid tenant context is required before accessing tenant-scoped data."
    )


def _statement_touches_direct_tenant_table(statement: Any) -> bool:
    if statement is None:
        return False
    # Check column descriptions / tables referenced in Core/ORM DML and SELECT.
    tables: set[str] = set()
    # Skip get_final_froms() on DISTINCT ON statements to avoid SQLAlchemy
    # SADeprecationWarning; get_children() traversal below inspects all table nodes.
    distinct_on = getattr(statement, "_distinct_on", None)
    if not distinct_on:
        get_final_froms = getattr(statement, "get_final_froms", None)
        if callable(get_final_froms):
            with suppress(AttributeError, TypeError):
                for item in get_final_froms():
                    name = getattr(item, "name", None)
                    if isinstance(name, str):
                        tables.add(name)
    table = getattr(statement, "table", None)
    if table is not None:
        name = getattr(table, "name", None)
        if isinstance(name, str):
            tables.add(name)
    for attr in ("get_children",):
        fn = getattr(statement, attr, None)
        if callable(fn):
            with suppress(AttributeError, TypeError):
                stack = [statement]
                seen: set[int] = set()
                while stack:
                    node = stack.pop()
                    node_id = id(node)
                    if node_id in seen:
                        continue
                    seen.add(node_id)
                    name = getattr(node, "name", None)
                    if (
                        isinstance(name, str)
                        and name in DIRECT_TENANT_TABLE_NAMES
                        and hasattr(node, "c")
                    ):
                        # Confirm node is table-like (has columns) to avoid matching column names.
                        tables.add(name)
                    child_fn = getattr(node, "get_children", None)
                    if callable(child_fn):
                        stack.extend(child_fn())
    return bool(tables & DIRECT_TENANT_BUSINESS_TABLES)


def _before_flush_guard(session: Session, flush_context: Any, instances: Any) -> None:
    del flush_context, instances
    expected: UUID | None = session.info.get(TENANT_SESSION_INFO_KEY)
    if expected is None:
        expected = _ACTIVE_TENANT_ID.get()
    for obj in (*session.new, *session.dirty):
        table = getattr(obj, "__table__", None)
        table_name = getattr(table, "name", None)
        if table_name not in DIRECT_TENANT_TABLE_NAMES:
            continue
        obj_tenant_id = getattr(obj, "tenant_id", None)
        if obj_tenant_id is None:
            raise TenantContextRequiredError(
                f"Cannot flush {table_name} row without an explicit tenant_id."
            )
        if (
            table_name in DIRECT_TENANT_BUSINESS_TABLES
            and expected is not None
            and obj_tenant_id != expected
        ):
            raise TenantContextMismatchError(
                f"Cannot flush {table_name} row for tenant {obj_tenant_id} "
                f"inside tenant {expected} session."
            )


def _do_orm_execute_guard(orm_execute_state: ORMExecuteState) -> None:
    if orm_execute_state.execution_options.get(SYSTEM_QUERY_EXECUTION_OPTION, False):
        return
    if not (
        orm_execute_state.is_select
        or orm_execute_state.is_update
        or orm_execute_state.is_delete
    ):
        return
    if not _statement_touches_direct_tenant_table(orm_execute_state.statement):
        return
    session = orm_execute_state.session
    expected: UUID | None = session.info.get(TENANT_SESSION_INFO_KEY)
    if expected is None:
        expected = _ACTIVE_TENANT_ID.get()
    if expected is None:
        raise TenantContextRequiredError(
            "Tenant context is required for queries against tenant-scoped tables."
        )


def install_tenant_orm_guards() -> None:
    """Idempotently attach global SQLAlchemy Session flush/execute tenant guards."""
    global _GUARD_INSTALLED
    if _GUARD_INSTALLED:
        return
    event.listen(Session, "before_flush", _before_flush_guard)
    event.listen(Session, "do_orm_execute", _do_orm_execute_guard)
    _GUARD_INSTALLED = True


install_tenant_orm_guards()
