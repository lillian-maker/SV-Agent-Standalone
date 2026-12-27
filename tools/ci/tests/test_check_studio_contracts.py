from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

REPO_ROOT = Path(__file__).resolve().parents[3]


def _soul_root() -> Path:
    raw = os.environ.get("SOUL_CONTRACTS_ROOT", "").strip()
    if not raw:
        raise RuntimeError(
            "SOUL_CONTRACTS_ROOT must be set to Sage-Native-soul checkout (fail-closed)."
        )
    return Path(raw).resolve()


def _write_minimal_valid_repo(root: Path) -> None:
    """Build a minimal synthetic repo tree satisfying check_studio_contracts."""
    adr_dir = root / "docs" / "adr"
    adr_dir.mkdir(parents=True, exist_ok=True)
    adr_names = [
        "0018-web-session-auth-and-csrf.md",
        "0019-dual-surface-routing-and-mcp-origin-isolation.md",
        "0020-unified-storyboard-shots-and-multiclip-assembly.md",
        "0021-studio-api-sse-events-cancel-and-direct-upload.md",
        "0022-mcp-durable-runs-and-d72-auth.md",
        "0023-sell-price-card-ledger-port-and-managed-credentials.md",
        "0024-artifact-envelope-projection-and-sagepack-delivery.md",
        "0025-studio-frontend-app-and-design-system.md",
    ]
    for idx, name in enumerate(adr_names, start=1):
        (adr_dir / name).write_text(
            f"# ADR {17 + idx:04d}: Sample AD-{idx}\n\n"
            "- 状态：`Proposed`\n\n"
            "## 背景\n背景说明。\n\n"
            "## 决定\n决定内容。\n\n"
            "## 比较过的方案\n备选方案对比。\n\n"
            "## 后果\n后果说明。\n\n"
            "## 回滚方式\n回滚方式说明。\n",
            encoding="utf-8",
        )

    studio_dir = root / "docs" / "product" / "studio"
    (studio_dir / "mocks" / "endpoints").mkdir(parents=True, exist_ok=True)
    (studio_dir / "mocks" / "events").mkdir(parents=True, exist_ok=True)

    groups = [
        "auth_session",
        "intent_start",
        "products_facts",
        "video_projects",
        "shots",
        "gates_assembly_delivery",
        "event_stream",
        "media_assets",
        "direct_uploads",
        "credits",
        "studio_metadata",
    ]
    paths: dict[str, Any] = {}
    endpoint_samples: list[dict[str, Any]] = []
    for group in groups:
        path = f"/api/v1/studio/{group.replace('_', '-')}"
        paths[path] = {
            "get": {
                "operationId": f"list_{group}",
                "tags": [group],
                "summary": f"List {group}",
                "x-sv-status": "new",
                "x-sv-owner-session": "B3",
                "x-sv-auth": "web_session",
                "x-sv-idempotency": "safe_read",
                "parameters": [
                    {
                        "name": "cursor",
                        "in": "query",
                        "required": False,
                        "description": "Opaque pagination cursor",
                        "schema": {"type": "string"},
                    },
                    {
                        "name": "limit",
                        "in": "query",
                        "required": False,
                        "description": "Page size",
                        "schema": {"type": "integer", "minimum": 1, "maximum": 100},
                    },
                ],
                "responses": {
                    "200": {
                        "description": "OK",
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/ItemPage"}
                            }
                        },
                    },
                    "401": {
                        "description": "Unauthorized",
                        "content": {
                            "application/problem+json": {
                                "schema": {
                                    "$ref": "#/components/schemas/ProblemDetails"
                                }
                            }
                        },
                    },
                },
            }
        }
        endpoint_samples.append(
            {
                "id": f"{group}-ok",
                "method": "GET",
                "path": path,
                "status": 200,
                "content_type": "application/json",
                "response": {"items": [], "next_cursor": None, "has_more": False},
            }
        )
        endpoint_samples.append(
            {
                "id": f"{group}-err",
                "method": "GET",
                "path": path,
                "status": 401,
                "content_type": "application/problem+json",
                "response": {
                    "type": "/problems/web-session-required",
                    "title": "Authentication required",
                    "status": 401,
                    "detail": "Sign in to continue.",
                    "code": "WEB_SESSION_REQUIRED",
                    "request_id": "req-demo-0001",
                },
            }
        )

    spec: dict[str, Any] = {
        "openapi": "3.1.0",
        "info": {
            "title": "Product Video Workbench Studio API",
            "version": "0.1.0-draft",
            "description": "Draft contract. Credit unit: 1 credit = ¥0.1.",
        },
        "paths": paths,
        "components": {
            "schemas": {
                "ItemPage": {
                    "type": "object",
                    "required": ["items", "next_cursor", "has_more"],
                    "additionalProperties": False,
                    "properties": {
                        "items": {
                            "type": "array",
                            "description": "Page items",
                            "items": {"type": "string"},
                        },
                        "next_cursor": {
                            "type": ["string", "null"],
                            "description": "Cursor for next page",
                        },
                        "has_more": {
                            "type": "boolean",
                            "description": "Whether more items remain",
                        },
                    },
                },
                "ProblemDetails": {
                    "type": "object",
                    "required": [
                        "type",
                        "title",
                        "status",
                        "detail",
                        "code",
                        "request_id",
                    ],
                    "additionalProperties": False,
                    "properties": {
                        "type": {"type": "string", "description": "Problem URI"},
                        "title": {"type": "string", "description": "Short title"},
                        "status": {"type": "integer", "description": "HTTP status"},
                        "detail": {"type": "string", "description": "Human detail"},
                        "code": {"type": "string", "description": "Stable error code"},
                        "request_id": {"type": "string", "description": "Request id"},
                    },
                },
            }
        },
    }
    (studio_dir / "api-contract.openapi.yaml").write_text(
        yaml.safe_dump(spec, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    (studio_dir / "mocks" / "endpoints" / "all.json").write_text(
        json.dumps({"samples": endpoint_samples}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    events = [
        {
            "sequence": 1,
            "event_type": "project.created",
            "project_id": "11111111-1111-4111-8111-111111111101",
            "occurred_at": "2026-12-27T08:00:00Z",
            "payload": {"title": "Northwind Demo"},
        },
        {
            "sequence": 2,
            "event_type": "shot.generation_started",
            "project_id": "11111111-1111-4111-8111-111111111101",
            "occurred_at": "2026-12-27T08:00:10Z",
            "payload": {"shot_id": "shot-1", "version": 1},
        },
        {
            "sequence": 3,
            "event_type": "shot.failed",
            "project_id": "11111111-1111-4111-8111-111111111101",
            "occurred_at": "2026-12-27T08:00:20Z",
            "payload": {"shot_id": "shot-1", "version": 1, "credits_released": 90},
        },
        {
            "sequence": 4,
            "event_type": "shot.regenerating",
            "project_id": "11111111-1111-4111-8111-111111111101",
            "occurred_at": "2026-12-27T08:00:30Z",
            "payload": {"shot_id": "shot-1", "version": 2},
        },
        {
            "sequence": 5,
            "event_type": "shot.succeeded",
            "project_id": "11111111-1111-4111-8111-111111111101",
            "occurred_at": "2026-12-27T08:00:40Z",
            "payload": {"shot_id": "shot-1", "version": 2},
        },
        {
            "sequence": 6,
            "event_type": "assembly.succeeded",
            "project_id": "11111111-1111-4111-8111-111111111101",
            "occurred_at": "2026-12-27T08:00:50Z",
            "payload": {"duration_seconds": 15},
        },
        {
            "sequence": 7,
            "event_type": "review.completed",
            "project_id": "11111111-1111-4111-8111-111111111101",
            "occurred_at": "2026-12-27T08:01:00Z",
            "payload": {"verdict": "pass"},
        },
        {
            "sequence": 8,
            "event_type": "project.completed",
            "project_id": "11111111-1111-4111-8111-111111111101",
            "occurred_at": "2026-12-27T08:01:10Z",
            "payload": {"status": "completed"},
        },
    ]
    (studio_dir / "mocks" / "events" / "project-lifecycle-events.json").write_text(
        json.dumps(
            {"project_id": "11111111-1111-4111-8111-111111111101", "events": events},
            indent=2,
        ),
        encoding="utf-8",
    )
    (studio_dir / "mocks" / "manifest.json").write_text(
        json.dumps(
            {
                "endpoint_files": ["endpoints/all.json"],
                "event_sequence_file": "events/project-lifecycle-events.json",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (studio_dir / "product-spec.md").write_text(
        "# Product Spec\nAD-9 AD-10 AD-11 AD-12 0026 0027 0028 0029\n",
        encoding="utf-8",
    )
    (studio_dir / "event-stream-contract.md").write_text(
        "# Event Stream\nPostgreSQL Last-Event-ID\n",
        encoding="utf-8",
    )
    (studio_dir / "delivery-envelope-comparison.md").write_text(
        "# Delivery Comparison\n"
        "sage-artifact-bundle-v1.schema.json\n"
        "sage-prd-native-operating-system-master-stable.md:129\n"
        "sage-prd-modules-and-nodes-spec-stable.md:67\n"
        "sage-decisions-native-agenticos-stable.md:3051\n"
        "sage-commercial-catalog-purchase-2026-12.v1.json\n"
        "1 点 = ¥0.1\n1 点 = ¥1\n",
        encoding="utf-8",
    )
    (studio_dir / "mcp-tools-comparison.md").write_text(
        "# MCP Comparison\n"
        "sage-mcp-tools-v1.json\n"
        "D-72\n"
        "sage-decisions-native-agenticos-stable.md:2149\n"
        "sage_search\nsage_describe\nsage_upload\nsage_quote\nsage_run\n"
        "sage_provide_input\nsage_get_run\nsage_accept\nsage_appeal\n"
        "sage_balance\nsage_ad_diagnosis\n",
        encoding="utf-8",
    )


class CheckStudioContractsTests(unittest.TestCase):
    def test_adrs_0018_to_0025_exist_and_have_required_sections(self) -> None:
        from tools.ci.check_studio_contracts import validate_adrs

        findings = validate_adrs(REPO_ROOT)
        self.assertEqual(findings, [], "\n".join(f.format() for f in findings))
        for num in ("0026", "0027", "0028", "0029"):
            self.assertEqual(
                list((REPO_ROOT / "docs" / "adr").glob(f"{num}-*.md")),
                [],
                f"ADR {num} must remain reserved (not created in W0-2).",
            )

    def test_studio_openapi_contract_is_valid_and_covers_all_11_groups(self) -> None:
        from tools.ci.check_studio_contracts import validate_openapi_contract

        spec, findings = validate_openapi_contract(REPO_ROOT, soul_root=_soul_root())
        self.assertIsNotNone(spec)
        self.assertEqual(findings, [], "\n".join(f.format() for f in findings))

    def test_existing_reusable_operations_match_live_fastapi_openapi(self) -> None:
        from tools.ci.check_studio_contracts import validate_app_parity

        findings = validate_app_parity(REPO_ROOT)
        self.assertEqual(findings, [], "\n".join(f.format() for f in findings))

    def test_all_mocks_and_full_lifecycle_event_stream_validate_against_contract(
        self,
    ) -> None:
        from tools.ci.check_studio_contracts import (
            validate_event_sequence,
            validate_mocks,
            validate_openapi_contract,
        )

        spec, spec_findings = validate_openapi_contract(
            REPO_ROOT, soul_root=_soul_root()
        )
        self.assertIsNotNone(spec)
        self.assertEqual(
            spec_findings, [], "\n".join(f.format() for f in spec_findings)
        )
        assert spec is not None
        mock_findings = validate_mocks(REPO_ROOT, spec, soul_root=_soul_root())
        self.assertEqual(
            mock_findings, [], "\n".join(f.format() for f in mock_findings)
        )
        event_findings = validate_event_sequence(REPO_ROOT, soul_root=_soul_root())
        self.assertEqual(
            event_findings, [], "\n".join(f.format() for f in event_findings)
        )

    def test_comparison_tables_and_product_spec_have_exact_soul_citations(self) -> None:
        from tools.ci.check_studio_contracts import validate_companion_docs

        findings = validate_companion_docs(REPO_ROOT)
        self.assertEqual(findings, [], "\n".join(f.format() for f in findings))

    def test_ci_workflow_runs_check_studio_contracts_in_pr_quick(self) -> None:
        workflow = yaml.safe_load(
            (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8")
        )
        pr_quick_runs = "\n".join(
            step.get("run", "")
            for step in workflow["jobs"]["pr-quick"]["steps"]
            if isinstance(step.get("run"), str)
        )
        self.assertIn("tools.ci.check_studio_contracts", pr_quick_runs)

    def test_rejects_provider_cost_or_real_brand_leak_in_contract_or_mocks(
        self,
    ) -> None:
        from tools.ci.check_studio_contracts import run_all_checks

        for token in (
            "pixverse",
            "TokenHub",
            "Momcozy",
            "estimated_cost_cny",
            "B08N5WRWNW",
            "AGT-030",
        ):
            with self.subTest(token=token), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _write_minimal_valid_repo(root)
                sample_path = (
                    root
                    / "docs"
                    / "product"
                    / "studio"
                    / "mocks"
                    / "endpoints"
                    / "all.json"
                )
                data = json.loads(sample_path.read_text(encoding="utf-8"))
                data["samples"][0]["response"]["items"] = [token]
                sample_path.write_text(
                    json.dumps(data, ensure_ascii=False), encoding="utf-8"
                )
                findings = run_all_checks(
                    root, soul_root=_soul_root(), check_app_parity=False
                )
                self.assertTrue(
                    any(
                        token.lower() in f.message.lower()
                        or "forbidden" in f.message.lower()
                        or "sanitization" in f.check
                        for f in findings
                    ),
                    f"Expected sanitizer to reject {token!r}, got: {findings}",
                )

    def test_rejects_offset_pagination_or_missing_mock_pair(self) -> None:
        from tools.ci.check_studio_contracts import run_all_checks

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_valid_repo(root)
            spec_path = (
                root / "docs" / "product" / "studio" / "api-contract.openapi.yaml"
            )
            spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
            spec["paths"]["/api/v1/studio/auth-session"]["get"]["parameters"].append(
                {
                    "name": "offset",
                    "in": "query",
                    "description": "Offset pagination forbidden",
                    "schema": {"type": "integer"},
                }
            )
            spec_path.write_text(
                yaml.safe_dump(spec, sort_keys=False), encoding="utf-8"
            )
            findings = run_all_checks(
                root, soul_root=_soul_root(), check_app_parity=False
            )
            self.assertTrue(
                any(
                    "cursor" in f.check or "pagination" in f.message.lower()
                    for f in findings
                )
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_valid_repo(root)
            sample_path = (
                root
                / "docs"
                / "product"
                / "studio"
                / "mocks"
                / "endpoints"
                / "all.json"
            )
            data = json.loads(sample_path.read_text(encoding="utf-8"))
            data["samples"] = [
                s for s in data["samples"] if s["id"] != "auth_session-err"
            ]
            sample_path.write_text(
                json.dumps(data, ensure_ascii=False), encoding="utf-8"
            )
            findings = run_all_checks(
                root, soul_root=_soul_root(), check_app_parity=False
            )
            self.assertTrue(any("error mock" in f.message.lower() for f in findings))

    def test_rejects_non_monotonic_or_incomplete_event_sequence(self) -> None:
        from tools.ci.check_studio_contracts import run_all_checks

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_valid_repo(root)
            ev_path = (
                root
                / "docs"
                / "product"
                / "studio"
                / "mocks"
                / "events"
                / "project-lifecycle-events.json"
            )
            payload = json.loads(ev_path.read_text(encoding="utf-8"))
            payload["events"][2]["sequence"] = 9
            ev_path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            findings = run_all_checks(
                root, soul_root=_soul_root(), check_app_parity=False
            )
            self.assertTrue(any("sequence" in f.message.lower() for f in findings))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_valid_repo(root)
            ev_path = (
                root
                / "docs"
                / "product"
                / "studio"
                / "mocks"
                / "events"
                / "project-lifecycle-events.json"
            )
            payload = copy.deepcopy(json.loads(ev_path.read_text(encoding="utf-8")))
            payload["events"] = [
                e for e in payload["events"] if e["event_type"] != "shot.regenerating"
            ]
            for i, e in enumerate(payload["events"], start=1):
                e["sequence"] = i
            ev_path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            findings = run_all_checks(
                root, soul_root=_soul_root(), check_app_parity=False
            )
            self.assertTrue(
                any("missing required lifecycle" in f.message.lower() for f in findings)
            )


if __name__ == "__main__":
    unittest.main()
