from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.ci.ffmpeg_media_manifest import (
    DEFAULT_MANIFEST,
    REPO_ROOT,
    load_manifest,
    validate_manifest,
)


class FfmpegMediaManifestTests(unittest.TestCase):
    def test_repo_manifest_is_valid_and_matches_source_files(self) -> None:
        errors = validate_manifest(DEFAULT_MANIFEST, REPO_ROOT)
        self.assertEqual(errors, [])
        files, required = load_manifest(DEFAULT_MANIFEST)
        self.assertEqual(len(files), 8)
        self.assertEqual(len(required), 22)

    def test_detects_missing_test_name_and_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            test_file = root / "test_sample.py"
            test_file.write_text(
                "def test_present():\n    assert True\n", encoding="utf-8"
            )
            manifest = root / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "files": ["test_sample.py", "missing.py"],
                        "required_tests": ["test_present", "test_absent"],
                    }
                ),
                encoding="utf-8",
            )
            errors = validate_manifest(manifest, root)
            self.assertTrue(any("missing.py" in e for e in errors))
            self.assertTrue(any("test_absent" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
