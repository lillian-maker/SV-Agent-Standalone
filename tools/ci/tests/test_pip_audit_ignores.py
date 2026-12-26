from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from typing import Any

from tools.ci.pip_audit_ignores import (
    DEFAULT_IGNORES_PATH,
    load_and_validate_ignores,
    main,
)


def _write_ignores(tmp_dir: str, payload: Any) -> Path:
    path = Path(tmp_dir) / "pip_audit_ignores.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class PipAuditIgnoresTests(unittest.TestCase):
    def test_repo_ignore_list_is_valid_and_empty(self) -> None:
        entries = load_and_validate_ignores(DEFAULT_IGNORES_PATH)
        self.assertEqual(entries, [])
        buf = StringIO()
        with redirect_stdout(buf):
            rc = main(["--path", str(DEFAULT_IGNORES_PATH), "--pip-audit-args"])
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(), "")
        check_buf = StringIO()
        with redirect_stdout(check_buf):
            rc = main(["--path", str(DEFAULT_IGNORES_PATH), "--check"])
        self.assertEqual(rc, 0)
        self.assertIn("entries=0", check_buf.getvalue())

    def test_valid_future_entry_emits_ignore_vuln_flag(self) -> None:
        future = (datetime.now(tz=UTC).date() + timedelta(days=30)).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_ignores(
                tmp,
                {
                    "schema_version": 1,
                    "ignores": [
                        {
                            "id": "PYSEC-2026-9999",
                            "reason": "Upstream patch pending release",
                            "reachability": "Code path not imported or called at runtime",
                            "expires_on": future,
                        }
                    ],
                },
            )
            entries = load_and_validate_ignores(path)
            self.assertEqual(len(entries), 1)
            buf = StringIO()
            with redirect_stdout(buf):
                rc = main(["--path", str(path), "--pip-audit-args"])
            self.assertEqual(rc, 0)
            self.assertEqual(buf.getvalue().strip(), "--ignore-vuln PYSEC-2026-9999")

    def test_rejects_expired_entry(self) -> None:
        yesterday = (datetime.now(tz=UTC).date() - timedelta(days=1)).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_ignores(
                tmp,
                {
                    "schema_version": 1,
                    "ignores": [
                        {
                            "id": "GHSA-aaaa-bbbb-cccc",
                            "reason": "Temporary exemption",
                            "reachability": "Not reachable",
                            "expires_on": yesterday,
                        }
                    ],
                },
            )
            with self.assertRaisesRegex(ValueError, "expired"):
                load_and_validate_ignores(path)

    def test_rejects_missing_required_fields_invalid_id_and_duplicates(self) -> None:
        future = (datetime.now(tz=UTC).date() + timedelta(days=10)).isoformat()
        base = {
            "id": "CVE-2026-12345",
            "reason": "Valid reason",
            "reachability": "Not reachable in runtime",
            "expires_on": future,
        }
        for missing_field in ("reason", "reachability", "expires_on"):
            with self.subTest(missing_field=missing_field):
                bad = dict(base)
                bad[missing_field] = "  "
                with tempfile.TemporaryDirectory() as tmp:
                    path = _write_ignores(tmp, {"schema_version": 1, "ignores": [bad]})
                    with self.assertRaisesRegex(ValueError, missing_field):
                        load_and_validate_ignores(path)

        with tempfile.TemporaryDirectory() as tmp:
            bad_id = dict(base, id="NOT-AN-ADVISORY")
            path = _write_ignores(tmp, {"schema_version": 1, "ignores": [bad_id]})
            with self.assertRaisesRegex(ValueError, "must match"):
                load_and_validate_ignores(path)

        with tempfile.TemporaryDirectory() as tmp:
            path = _write_ignores(tmp, {"schema_version": 1, "ignores": [base, base]})
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                load_and_validate_ignores(path)


if __name__ == "__main__":
    unittest.main()
