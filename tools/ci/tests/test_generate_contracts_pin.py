from __future__ import annotations

import hashlib
import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tools.ci.generate_contracts_pin import (
    DEFAULT_SOUL_REPO,
    PinGenerationError,
    build_consumer_pin,
    main,
    render_pin_json,
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _init_fake_soul_repo(root: Path) -> str:
    schema_rel = "docs/contracts/sample.schema.json"
    fixture_rel = "docs/contracts/sample.fixture.json"
    schema_bytes = b'{"$schema":"https://json-schema.org/draft/2020-12/schema"}\n'
    fixture_bytes = b'{"ok":true}\n'

    (root / schema_rel).parent.mkdir(parents=True, exist_ok=True)
    (root / schema_rel).write_bytes(schema_bytes)
    (root / fixture_rel).write_bytes(fixture_bytes)

    soul_pin = {
        "pin_format": "sage-contracts-pin-v1.1",
        "contract_epoch": "1.4",
        "compatibility_matrix_ref": schema_rel,
        "generated_at": "2026-12-26",
        "contracts": [
            {
                "file": schema_rel,
                "kind": "schema",
                "contract_version": "1.4",
                "sha256": _sha256(schema_bytes),
            },
            {
                "file": fixture_rel,
                "kind": "fixture",
                "contract_version": "1.4",
                "sha256": _sha256(fixture_bytes),
                "schema_ref": schema_rel,
            },
        ],
    }
    pin_path = root / "docs/contracts/contracts-pin.json"
    pin_path.write_text(json.dumps(soul_pin, indent=2) + "\n", encoding="utf-8")

    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(
        ["git", "-C", str(root), "config", "user.email", "test@example.com"],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(root), "config", "user.name", "Test User"],
        check=True,
    )
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(root), "commit", "-q", "-m", "init"],
        check=True,
    )
    head = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    )
    return head.stdout.strip()


class GenerateContractsPinTests(unittest.TestCase):
    def test_generates_deterministic_pinned_manifest_and_check_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            soul_root = Path(tmp) / "soul"
            soul_root.mkdir()
            commit = _init_fake_soul_repo(soul_root)
            out_path = Path(tmp) / "contracts-pin.json"

            pin_a = build_consumer_pin(soul_root)
            pin_b = build_consumer_pin(soul_root)
            self.assertEqual(render_pin_json(pin_a), render_pin_json(pin_b))
            self.assertEqual(pin_a["pin_state"], "pinned")
            self.assertNotIn("soul_base_commit", pin_a)
            self.assertEqual(pin_a["soul_repo"], DEFAULT_SOUL_REPO)
            self.assertEqual(pin_a["soul_commit"], commit)
            self.assertEqual(len(pin_a["contracts"]), 2)
            self.assertEqual(
                pin_a["contracts"][1]["schema_ref"],
                "docs/contracts/sample.schema.json",
            )

            out = io.StringIO()
            err = io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = main(["--soul-root", str(soul_root), "--out", str(out_path)])
            self.assertEqual(rc, 0, err.getvalue())

            out_check = io.StringIO()
            err_check = io.StringIO()
            with redirect_stdout(out_check), redirect_stderr(err_check):
                rc_check = main(
                    ["--soul-root", str(soul_root), "--out", str(out_path), "--check"]
                )
            self.assertEqual(rc_check, 0, err_check.getvalue())

            out_path.write_text('{"tampered":true}\n', encoding="utf-8")
            out_fail = io.StringIO()
            err_fail = io.StringIO()
            with redirect_stdout(out_fail), redirect_stderr(err_fail):
                rc_fail = main(
                    ["--soul-root", str(soul_root), "--out", str(out_path), "--check"]
                )
            self.assertEqual(rc_fail, 1)

    def test_rejects_modified_contract_file_on_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            soul_root = Path(tmp) / "soul"
            soul_root.mkdir()
            _init_fake_soul_repo(soul_root)
            target = soul_root / "docs/contracts/sample.fixture.json"
            target.write_bytes(b'{"ok":false}\n')

            with self.assertRaisesRegex(PinGenerationError, "DISK_HASH_MISMATCH"):
                build_consumer_pin(soul_root)

    def test_rejects_dirty_soul_pin_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            soul_root = Path(tmp) / "soul"
            soul_root.mkdir()
            _init_fake_soul_repo(soul_root)
            pin_path = soul_root / "docs/contracts/contracts-pin.json"
            pin_path.write_text(
                pin_path.read_text(encoding="utf-8") + "\n", encoding="utf-8"
            )

            with self.assertRaisesRegex(PinGenerationError, "SOUL_PIN_DIRTY"):
                build_consumer_pin(soul_root)


if __name__ == "__main__":
    unittest.main()
