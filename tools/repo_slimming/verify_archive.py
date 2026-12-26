from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from tools.repo_slimming.upload_archive import (
    _build_cos_auth_header,
    _is_loopback_http,
    build_object_url,
)

RECEIPT_SCHEMA = "sv-agent-media-archive-verify-receipt-v1"


def verify_from_manifest(
    *,
    manifest_path: Path,
    endpoint: str,
    bucket: str,
    unsigned_local_test: bool = False,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    if unsigned_local_test and not _is_loopback_http(endpoint):
        raise ValueError(
            "--unsigned-local-test is only permitted for http://127.0.0.1 or http://localhost"
        )

    secret_id = os.environ.get("REM_ARCHIVE_COS_SECRET_ID", "").strip()
    secret_key = os.environ.get("REM_ARCHIVE_COS_SECRET_KEY", "").strip()
    if not unsigned_local_test and (not secret_id or not secret_key):
        raise ValueError(
            "REM_ARCHIVE_COS_SECRET_ID and REM_ARCHIVE_COS_SECRET_KEY are required"
        )

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest.get("entries", [])

    verified = 0
    mismatched = 0
    missing = 0
    failures: list[dict[str, Any]] = []

    with httpx.Client(timeout=120.0, trust_env=False, transport=transport) as client:
        for entry in entries:
            rel_path = str(entry["rel_path"])
            cos_key = str(entry["cos_key"])
            expected_sha = str(entry["sha256"])
            expected_size = int(entry["size_bytes"])

            url = build_object_url(endpoint, bucket, cos_key)
            parsed = urlparse(url)
            headers = {"Host": parsed.netloc}
            if not unsigned_local_test:
                headers["Authorization"] = _build_cos_auth_header(
                    secret_id=secret_id,
                    secret_key=secret_key,
                    method="GET",
                    url_path=parsed.path,
                    headers=headers,
                )

            try:
                digest = hashlib.sha256()
                actual_size = 0
                with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code != 200:
                        missing += 1
                        failures.append(
                            {
                                "rel_path": rel_path,
                                "reason": "missing_object",
                                "http_status": resp.status_code,
                            }
                        )
                        continue
                    for chunk in resp.iter_bytes():
                        digest.update(chunk)
                        actual_size += len(chunk)
            except httpx.HTTPError:
                missing += 1
                failures.append({"rel_path": rel_path, "reason": "transport_error"})
                continue

            actual_sha = digest.hexdigest()
            if actual_size != expected_size:
                mismatched += 1
                failures.append(
                    {
                        "rel_path": rel_path,
                        "reason": "size_mismatch",
                        "expected_size": expected_size,
                        "actual_size": actual_size,
                    }
                )
            elif actual_sha != expected_sha:
                mismatched += 1
                failures.append(
                    {
                        "rel_path": rel_path,
                        "reason": "sha256_mismatch",
                        "expected_sha256": expected_sha,
                        "actual_sha256": actual_sha,
                    }
                )
            else:
                verified += 1

    ok = len(failures) == 0 and verified == len(entries)
    return {
        "schema": RECEIPT_SCHEMA,
        "verified_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "manifest_base_commit": str(manifest.get("base_commit", "")),
        "cos_prefix": str(manifest.get("cos_prefix", "")),
        "ok": ok,
        "total_files": len(entries),
        "verified_files": verified,
        "mismatched_files": mismatched,
        "missing_files": missing,
        "failures": failures,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify remote archived objects match manifest SHA-256 and sizes (fail-closed)."
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--bucket", default="")
    parser.add_argument("--receipt-out", type=Path, default=None)
    parser.add_argument("--unsigned-local-test", action="store_true")
    args = parser.parse_args(argv)

    try:
        receipt = verify_from_manifest(
            manifest_path=args.manifest,
            endpoint=args.endpoint,
            bucket=args.bucket,
            unsigned_local_test=args.unsigned_local_test,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    text = json.dumps(receipt, ensure_ascii=False, indent=2) + "\n"
    if args.receipt_out is not None:
        args.receipt_out.parent.mkdir(parents=True, exist_ok=True)
        args.receipt_out.write_text(text, encoding="utf-8")

    print(
        json.dumps(
            {k: v for k, v in receipt.items() if k != "failures"}, ensure_ascii=False
        )
    )
    if receipt["failures"]:
        for item in receipt["failures"][:20]:
            print(
                f"VERIFY_FAIL: {json.dumps(item, ensure_ascii=False)}", file=sys.stderr
            )
    return 0 if receipt["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
