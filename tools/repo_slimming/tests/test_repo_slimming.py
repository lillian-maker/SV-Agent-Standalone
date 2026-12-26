from __future__ import annotations

import hashlib
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Self

from tools.repo_slimming import (
    build_workbench_site,
    generate_manifest,
    upload_archive,
    verify_archive,
)


class _StubObjectServer:
    """In-memory loopback HTTP object store stub supporting PUT/HEAD/GET."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, dict[str, str]]] = {}
        self.put_paths: list[str] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_PUT(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                meta = {"x-cos-meta-sha256": self.headers.get("x-cos-meta-sha256", "")}
                parent.objects[self.path] = (body, meta)
                parent.put_paths.append(self.path)
                self.send_response(200)
                self.end_headers()

            def do_HEAD(self) -> None:
                item = parent.objects.get(self.path)
                if item is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                body, meta = item
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                if meta.get("x-cos-meta-sha256"):
                    self.send_header("x-cos-meta-sha256", meta["x-cos-meta-sha256"])
                self.end_headers()

            def do_GET(self) -> None:
                item = parent.objects.get(self.path)
                if item is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                body, meta = item
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                if meta.get("x-cos-meta-sha256"):
                    self.send_header("x-cos-meta-sha256", meta["x-cos-meta-sha256"])
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = self._httpd.server_address[1]
        self.endpoint = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def _create_synthetic_tree(root: Path) -> None:
    d1 = root / "outputs" / "sample-assets"
    d1.mkdir(parents=True)
    (d1 / "a.bin").write_bytes(b"synthetic-alpha-payload-123")
    (d1 / "b.json").write_text('{"synthetic": true}\n', encoding="utf-8")
    d2 = root / "sites" / "viral-replication-workbench" / "dist"
    d2.mkdir(parents=True)
    (d2 / "index.html").write_text(
        "<html><body>synthetic</body></html>\n", encoding="utf-8"
    )


class RepoSlimmingTests(unittest.TestCase):
    def test_manifest_is_deterministic_and_excludes_absolute_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            _create_synthetic_tree(root)
            out_json = Path(tmp) / "manifest.json"
            out_csv = Path(tmp) / "manifest.csv"

            rc = generate_manifest.main(
                [
                    "--root",
                    str(root),
                    "--target",
                    "outputs/sample-assets",
                    "--target",
                    "sites/viral-replication-workbench/dist",
                    "--cos-prefix",
                    "archive/synthetic",
                    "--base-commit",
                    "deadbeef1234",
                    "--out-json",
                    str(out_json),
                    "--out-csv",
                    str(out_csv),
                ]
            )
            self.assertEqual(rc, 0)
            raw = out_json.read_text(encoding="utf-8")
            self.assertNotIn(str(root), raw)
            manifest = json.loads(raw)
            self.assertEqual(manifest["total_files"], 3)
            self.assertEqual(
                [e["rel_path"] for e in manifest["entries"]],
                [
                    "outputs/sample-assets/a.bin",
                    "outputs/sample-assets/b.json",
                    "sites/viral-replication-workbench/dist/index.html",
                ],
            )
            expected_sha = hashlib.sha256(b"synthetic-alpha-payload-123").hexdigest()
            self.assertEqual(manifest["entries"][0]["sha256"], expected_sha)
            self.assertTrue(out_csv.is_file())

    def test_manifest_rejects_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "outputs" / "sample"
            target.mkdir(parents=True)
            real = root / "secret.txt"
            real.write_text("nope", encoding="utf-8")
            (target / "link.txt").symlink_to(real)

            with self.assertRaises(ValueError):
                generate_manifest.build_manifest(
                    root=root,
                    targets=["outputs/sample"],
                    cos_prefix="archive",
                )

    def test_upload_dry_run_resume_and_verify_positive_and_negative(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _StubObjectServer() as stub:
            root = Path(tmp) / "repo"
            root.mkdir()
            _create_synthetic_tree(root)
            manifest_path = Path(tmp) / "manifest.json"
            checkpoint_path = Path(tmp) / "checkpoint.jsonl"
            receipt_path = Path(tmp) / "verify-receipt.json"

            generate_manifest.main(
                [
                    "--root",
                    str(root),
                    "--target",
                    "outputs/sample-assets",
                    "--target",
                    "sites/viral-replication-workbench/dist",
                    "--cos-prefix",
                    "archive/v1",
                    "--out-json",
                    str(manifest_path),
                ]
            )
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

            # 1) Default dry-run must issue ZERO PUT requests.
            dry_summary = upload_archive.upload_from_manifest(
                manifest_path=manifest_path,
                root=root,
                endpoint=stub.endpoint,
                bucket="synthetic",
                checkpoint_path=checkpoint_path,
                execute=False,
                unsigned_local_test=True,
            )
            self.assertTrue(dry_summary["ok"])
            self.assertTrue(dry_summary["dry_run"])
            self.assertEqual(dry_summary["dry_run_planned"], 3)
            self.assertEqual(stub.put_paths, [])

            # 2) Pre-seed checkpoint for first entry to prove breakpoint resume.
            first = manifest["entries"][0]
            upload_archive._append_checkpoint(
                checkpoint_path,
                rel_path=first["rel_path"],
                cos_key=first["cos_key"],
                sha256=first["sha256"],
                size_bytes=first["size_bytes"],
            )
            resume_summary = upload_archive.upload_from_manifest(
                manifest_path=manifest_path,
                root=root,
                endpoint=stub.endpoint,
                bucket="synthetic",
                checkpoint_path=checkpoint_path,
                execute=True,
                unsigned_local_test=True,
            )
            self.assertTrue(resume_summary["ok"])
            self.assertEqual(resume_summary["skipped_checkpoint"], 1)
            self.assertEqual(resume_summary["uploaded"], 2)

            # Upload first entry directly with fresh checkpoint to verify HEAD skip + full verify.
            full_summary = upload_archive.upload_from_manifest(
                manifest_path=manifest_path,
                root=root,
                endpoint=stub.endpoint,
                bucket="synthetic",
                checkpoint_path=None,
                execute=True,
                unsigned_local_test=True,
            )
            self.assertTrue(full_summary["ok"])
            self.assertEqual(full_summary["skipped_remote"], 2)
            self.assertEqual(full_summary["uploaded"], 1)

            # 3) Positive verify succeeds.
            rc_ok = verify_archive.main(
                [
                    "--manifest",
                    str(manifest_path),
                    "--endpoint",
                    stub.endpoint,
                    "--bucket",
                    "synthetic",
                    "--receipt-out",
                    str(receipt_path),
                    "--unsigned-local-test",
                ]
            )
            self.assertEqual(rc_ok, 0)
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            self.assertTrue(receipt["ok"])
            self.assertEqual(receipt["verified_files"], 3)

            # 4) Negative case: tamper remote digest (same byte length, 1 byte flipped).
            tampered_key = "/" + first["cos_key"]
            orig_body, orig_meta = stub.objects[tampered_key]
            tampered = b"X" + orig_body[1:]
            self.assertEqual(len(tampered), len(orig_body))
            stub.objects[tampered_key] = (tampered, orig_meta)
            rc_tampered = verify_archive.main(
                [
                    "--manifest",
                    str(manifest_path),
                    "--endpoint",
                    stub.endpoint,
                    "--bucket",
                    "synthetic",
                    "--receipt-out",
                    str(receipt_path),
                    "--unsigned-local-test",
                ]
            )
            self.assertEqual(rc_tampered, 1)
            bad_receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            self.assertFalse(bad_receipt["ok"])
            self.assertEqual(bad_receipt["mismatched_files"], 1)
            self.assertEqual(bad_receipt["failures"][0]["reason"], "sha256_mismatch")

            # 5) Negative case: missing remote object fails closed.
            del stub.objects[tampered_key]
            rc_missing = verify_archive.main(
                [
                    "--manifest",
                    str(manifest_path),
                    "--endpoint",
                    stub.endpoint,
                    "--bucket",
                    "synthetic",
                    "--receipt-out",
                    str(receipt_path),
                    "--unsigned-local-test",
                ]
            )
            self.assertEqual(rc_missing, 1)
            miss_receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            self.assertFalse(miss_receipt["ok"])
            self.assertEqual(miss_receipt["missing_files"], 1)
            self.assertEqual(miss_receipt["failures"][0]["reason"], "missing_object")

    def test_unsigned_local_test_rejects_remote_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = Path(tmp) / "m.json"
            manifest_path.write_text('{"entries":[]}', encoding="utf-8")
            with self.assertRaises(ValueError):
                verify_archive.verify_from_manifest(
                    manifest_path=manifest_path,
                    endpoint="https://cos.example.invalid",
                    bucket="b",
                    unsigned_local_test=True,
                )

    def test_build_workbench_site_template(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            media = Path(tmp) / "media"
            out = Path(tmp) / "dist"
            src.mkdir()
            media.mkdir()
            (src / "index.html").write_text("<html>ok</html>", encoding="utf-8")
            (media / "demo.mp4").write_bytes(b"mp4-stub")
            res = build_workbench_site.build_site(
                src_dir=src, out_dir=out, media_dir=media
            )
            self.assertTrue(res["ok"])
            self.assertEqual(
                (out / "index.html").read_text(encoding="utf-8"), "<html>ok</html>"
            )
            self.assertEqual((out / "demo.mp4").read_bytes(), b"mp4-stub")


if __name__ == "__main__":
    unittest.main()
