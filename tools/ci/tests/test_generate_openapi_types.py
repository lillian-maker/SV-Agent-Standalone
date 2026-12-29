from __future__ import annotations

import copy
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[3]
API_DIR = REPO_ROOT / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from cryptography.fernet import Fernet
from pydantic import SecretStr

from tools.ci.generate_openapi_types import (
    DEFAULT_OUT,
    DEFAULT_OUTS,
    STUDIO_OUT,
    check_or_write,
    check_or_write_many,
    export_openapi_schema,
    render_openapi_typescript,
)


class GenerateOpenApiTypesTests(unittest.TestCase):
    def test_renders_strict_typescript_for_openapi_31_constructs_without_any(
        self,
    ) -> None:
        sample = {
            "openapi": "3.1.0",
            "info": {"title": "Sample", "version": "1.0.0"},
            "components": {
                "schemas": {
                    "ItemKind": {"type": "string", "enum": ["a", "b"]},
                    "Item": {
                        "type": "object",
                        "required": ["id", "kind"],
                        "properties": {
                            "id": {"type": "string", "format": "uuid"},
                            "kind": {"$ref": "#/components/schemas/ItemKind"},
                            "label": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                            "tags": {"type": "array", "items": {"type": "string"}},
                            "meta": {"type": "object", "additionalProperties": True},
                            "counts": {
                                "type": "object",
                                "additionalProperties": {"type": "integer"},
                            },
                            "tuple_val": {
                                "type": "array",
                                "prefixItems": [{"type": "string"}, {"type": "number"}],
                            },
                            "raw": {},
                            "version": {"const": "v1"},
                        },
                    },
                }
            },
            "paths": {
                "/api/v1/items/{id}": {
                    "get": {
                        "parameters": [
                            {
                                "name": "id",
                                "in": "path",
                                "required": True,
                                "schema": {"type": "string"},
                            },
                            {
                                "name": "limit",
                                "in": "query",
                                "required": False,
                                "schema": {"type": "integer"},
                            },
                        ],
                        "responses": {
                            "200": {
                                "content": {
                                    "application/json": {
                                        "schema": {"$ref": "#/components/schemas/Item"}
                                    }
                                }
                            }
                        },
                    }
                }
            },
        }
        rendered = render_openapi_typescript(sample)
        rendered_again = render_openapi_typescript(sample)
        self.assertEqual(rendered, rendered_again)
        self.assertIn('export type Item = components["schemas"]["Item"];', rendered)
        self.assertIn('kind: components["schemas"]["ItemKind"];', rendered)
        self.assertIn("label?: string | null;", rendered)
        self.assertIn("tags?: Array<string>;", rendered)
        self.assertIn("meta?: Record<string, unknown>;", rendered)
        self.assertIn("counts?: Record<string, number>;", rendered)
        self.assertIn("tuple_val?: [string, number];", rendered)
        self.assertIn("raw?: unknown;", rendered)
        self.assertIn('version?: "v1";', rendered)
        self.assertNotRegex(rendered, r":\s*any\b|<any>|any\[\]|\bas\s+")

    def test_offline_export_succeeds_in_production_mode_when_docs_are_disabled(
        self,
    ) -> None:
        from app.main import create_app
        from app.settings import settings

        nonprod_schema = export_openapi_schema()
        prod_fernet = Fernet.generate_key().decode()
        with (
            patch.object(settings, "environment", "production"),
            patch.object(settings, "break_glass_access_enabled", False),
            patch.object(
                settings,
                "sage_desktop_oidc_issuer",
                "https://identity.example.test",
            ),
            patch.object(
                settings,
                "sage_desktop_oidc_jwks_uri",
                "https://identity.example.test/.well-known/jwks.json",
            ),
            patch.object(
                settings,
                "sage_desktop_oidc_audience",
                "sage-desktop-api",
            ),
            patch.object(
                settings,
                "identity_hash_key",
                SecretStr("prod-test-identity-hash-key-minimum-32-chars"),
            ),
            patch.object(
                settings,
                "resource_ticket_secret",
                SecretStr("prod-test-resource-ticket-secret-32-chars"),
            ),
            patch.object(
                settings,
                "credential_encryption_key",
                SecretStr(prod_fernet),
            ),
            patch.object(
                settings,
                "database_url",
                "postgresql+asyncpg://user:pass@db.example.test:5432/app",
            ),
            patch.object(
                settings,
                "metrics_scrape_token",
                SecretStr("prod-test-metrics-scrape-token-32-chars"),
            ),
            patch.object(
                settings,
                "redis_url",
                "redis://:prod-test-redis-pass@redis.example.test:6379/0",
            ),
        ):
            prod_app = create_app()
            self.assertIsNone(prod_app.openapi_url)
            prod_schema = export_openapi_schema(prod_app)

        self.assertEqual(
            render_openapi_typescript(prod_schema),
            render_openapi_typescript(nonprod_schema),
        )

    def test_check_detects_backend_response_schema_drift(self) -> None:
        schema = export_openapi_schema()
        drifted = copy.deepcopy(schema)
        drifted["components"]["schemas"]["JobOutput"]["properties"][
            "unexpected_field"
        ] = {"type": "string"}
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "openapi.ts"
            self.assertEqual(
                check_or_write(out_path=out_file, check=False, schema=schema), 0
            )
            self.assertEqual(
                check_or_write(out_path=out_file, check=True, schema=schema), 0
            )
            self.assertEqual(
                check_or_write(out_path=out_file, check=True, schema=drifted), 1
            )

    def test_committed_generated_file_has_zero_any_or_assertions(self) -> None:
        self.assertEqual(DEFAULT_OUTS, (DEFAULT_OUT, STUDIO_OUT))
        for target in DEFAULT_OUTS:
            with self.subTest(target=str(target)):
                if not target.exists():
                    self.fail(f"Expected generated OpenAPI types at {target}")
                text = target.read_text(encoding="utf-8")
                # Ignore comment header when checking for TypeScript keywords.
                body = "\n".join(
                    line
                    for line in text.splitlines()
                    if not line.lstrip().startswith(("*", "/*"))
                )
                self.assertIsNone(re.search(r":\s*any\b|<any>|any\[\]|\bas\s+", body))
                self.assertEqual(check_or_write(out_path=target, check=True), 0)

    def test_check_or_write_many_covers_both_targets_and_detects_studio_drift(
        self,
    ) -> None:
        schema = export_openapi_schema()
        with tempfile.TemporaryDirectory() as tmp:
            web_out = Path(tmp) / "web" / "openapi.ts"
            studio_out = Path(tmp) / "studio" / "openapi.ts"
            self.assertEqual(
                check_or_write_many(
                    out_paths=(web_out, studio_out), check=False, schema=schema
                ),
                0,
            )
            self.assertEqual(
                check_or_write_many(
                    out_paths=(web_out, studio_out), check=True, schema=schema
                ),
                0,
            )
            studio_out.write_text(
                studio_out.read_text(encoding="utf-8") + "// tampered\n",
                encoding="utf-8",
            )
            self.assertEqual(
                check_or_write_many(
                    out_paths=(web_out, studio_out), check=True, schema=schema
                ),
                1,
            )


if __name__ == "__main__":
    unittest.main()
