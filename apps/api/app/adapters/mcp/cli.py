"""Operator & dev/test CLI for fake Store MCP keys, appeal auto-accept, and appeal resolution."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.settings import Settings, settings

from .reconciler import AppealResolutionService, reconcile_expired_mcp_appeals
from .store_registry import FakeStoreKeyRegistryService


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MCP operator and fake Store registry CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_issue = sub.add_parser("issue-key", help="Issue a dev/test Store MCP API key")
    p_issue.add_argument("--tenant-id", required=True)
    p_issue.add_argument("--created-by", required=True)
    p_issue.add_argument(
        "--purpose",
        default="external_ai_tool",
        choices=("external_ai_tool", "automation", "headless_executor", "internal_ops"),
    )
    p_issue.add_argument("--scope", action="append", dest="scopes", default=[])
    p_issue.add_argument("--monthly-credit-budget", type=int, default=500)
    p_issue.add_argument("--single-run-cap", type=int, default=500)
    p_issue.add_argument("--read-only", action="store_true")

    p_revoke = sub.add_parser("revoke-key", help="Revoke a Store MCP API key immediately")
    p_revoke.add_argument("--key-id", required=True)
    p_revoke.add_argument("--reason", default="operator_revoked")

    sub.add_parser("reconcile-expired-appeals", help="Auto-accept runs past appeal deadline")

    p_res = sub.add_parser("resolve-appeal", help="Manually resolve an open MCP appeal")
    p_res.add_argument("--appeal-id", required=True)
    p_res.add_argument("--decision", required=True, choices=("uphold", "reject"))
    p_res.add_argument("--operator", required=True)
    p_res.add_argument("--notes", required=True)
    return parser


async def run_cli(
    argv: Sequence[str],
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    cfg: Settings | None = None,
) -> int:
    args = _build_parser().parse_args(list(argv))
    target_cfg = cfg or settings

    owns_engine = session_factory is None
    engine = None
    factory = session_factory
    if factory is None:
        engine = create_async_engine(target_cfg.database_url, poolclass=NullPool)
        factory = async_sessionmaker(engine, expire_on_commit=False)

    try:
        if args.command == "issue-key":
            scopes = tuple(args.scopes) if args.scopes else ("store.mcp",)
            async with factory() as session, session.begin():
                issued = await FakeStoreKeyRegistryService(session, target_cfg).issue_key(
                    tenant_id=UUID(args.tenant_id),
                    created_by=args.created_by,
                    purpose=args.purpose,
                    scopes=scopes,
                    monthly_credit_budget=args.monthly_credit_budget,
                    single_run_cap=args.single_run_cap,
                    read_only_cap=bool(args.read_only),
                )
            print(
                json.dumps(
                    {
                        "key_id": issued.key_id,
                        "key_prefix": issued.key_prefix,
                        "raw_secret": issued.raw_secret,
                    }
                )
            )
            return 0

        if args.command == "revoke-key":
            async with factory() as session, session.begin():
                rec = await FakeStoreKeyRegistryService(session, target_cfg).revoke_key(
                    args.key_id,
                    reason=args.reason,
                )
            return 0 if rec is not None else 2

        if args.command == "reconcile-expired-appeals":
            count = await reconcile_expired_mcp_appeals(factory)
            print(json.dumps({"auto_accepted": count}))
            return 0

        if args.command == "resolve-appeal":
            async with factory() as session, session.begin():
                res = await AppealResolutionService(session, target_cfg).resolve_appeal(
                    appeal_id=args.appeal_id,
                    decision=args.decision,
                    operator=args.operator,
                    notes=args.notes,
                )
            print(
                json.dumps(
                    {
                        "appeal_id": res.appeal_id,
                        "run_id": res.run_id,
                        "status": res.status,
                        "run_status": res.run_status,
                        "reason_code": res.reason_code,
                        "idempotent_replay": res.idempotent_replay,
                    }
                )
            )
            return 0

        return 1
    finally:
        if owns_engine and engine is not None:
            await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(run_cli(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    raise SystemExit(main())
