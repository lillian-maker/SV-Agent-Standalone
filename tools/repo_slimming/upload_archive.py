from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx

CHUNK_SIZE = 1024 * 1024


def _is_loopback_http(endpoint: str) -> bool:
    parsed = urlparse(endpoint)
    return parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}


def _encode_cos_key(key: str) -> str:
    return "/".join(quote(part, safe="-_.~") for part in key.lstrip("/").split("/"))


def build_object_url(endpoint: str, bucket: str, cos_key: str) -> str:
    base = endpoint.rstrip("/")
    parsed = urlparse(base)
    encoded_key = _encode_cos_key(cos_key)
    if (
        bucket
        and parsed.hostname not in {"127.0.0.1", "localhost"}
        and parsed.hostname is not None
        and not parsed.hostname.startswith(f"{bucket}.")
    ):
        return f"{base}/{bucket}/{encoded_key}"
    return f"{base}/{encoded_key}"


def _build_cos_auth_header(
    *,
    secret_id: str,
    secret_key: str,
    method: str,
    url_path: str,
    headers: dict[str, str],
    now_ts: int | None = None,
    ttl_seconds: int = 300,
) -> str:
    start = int(time.time()) if now_ts is None else now_ts
    key_time = f"{start};{start + ttl_seconds}"
    sign_key = hmac.new(
        secret_key.encode("utf-8"), key_time.encode("utf-8"), hashlib.sha1
    ).hexdigest()

    norm_headers = {
        k.lower(): quote(v.strip(), safe="-_.~")
        for k, v in headers.items()
        if k.lower() in {"host", "content-md5", "content-length", "x-cos-meta-sha256"}
    }
    header_keys = sorted(norm_headers)
    header_str = "&".join(f"{k}={norm_headers[k]}" for k in header_keys)
    header_list = ";".join(header_keys)

    http_string = f"{method.lower()}\n{url_path}\n\n{header_str}\n"
    sha1_http = hashlib.sha1(http_string.encode("utf-8")).hexdigest()
    string_to_sign = f"sha1\n{key_time}\n{sha1_http}\n"
    signature = hmac.new(
        sign_key.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1
    ).hexdigest()
    return (
        f"q-sign-algorithm=sha1&q-ak={secret_id}&q-sign-time={key_time}"
        f"&q-key-time={key_time}&q-header-list={header_list}&q-url-param-list="
        f"&q-signature={signature}"
    )


def _compute_digests(path: Path) -> tuple[str, str, int]:
    sha = hashlib.sha256()
    md5 = hashlib.md5(usedforsecurity=False)
    total = 0
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            sha.update(chunk)
            md5.update(chunk)
            total += len(chunk)
    return sha.hexdigest(), base64.b64encode(md5.digest()).decode("ascii"), total


def _load_checkpoint(path: Path | None) -> dict[str, str]:
    completed: dict[str, str] = {}
    if path is None or not path.is_file():
        return completed
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        rel = row.get("rel_path")
        sha = row.get("sha256")
        if isinstance(rel, str) and isinstance(sha, str):
            completed[rel] = sha
    return completed


def _append_checkpoint(
    path: Path | None, *, rel_path: str, cos_key: str, sha256: str, size_bytes: int
) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "rel_path": rel_path,
        "cos_key": cos_key,
        "sha256": sha256,
        "size_bytes": size_bytes,
        "uploaded_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()


def upload_from_manifest(
    *,
    manifest_path: Path,
    root: Path,
    endpoint: str,
    bucket: str,
    checkpoint_path: Path | None = None,
    execute: bool = False,
    unsigned_local_test: bool = False,
    retries: int = 3,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    if unsigned_local_test and not _is_loopback_http(endpoint):
        raise ValueError(
            "--unsigned-local-test is only permitted for http://127.0.0.1 or http://localhost"
        )

    secret_id = os.environ.get("REM_ARCHIVE_COS_SECRET_ID", "").strip()
    secret_key = os.environ.get("REM_ARCHIVE_COS_SECRET_KEY", "").strip()
    if execute and not unsigned_local_test and (not secret_id or not secret_key):
        raise ValueError(
            "REM_ARCHIVE_COS_SECRET_ID and REM_ARCHIVE_COS_SECRET_KEY are required with --execute"
        )

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest.get("entries", [])
    root_resolved = root.resolve()
    checkpoint = _load_checkpoint(checkpoint_path)

    uploaded = 0
    skipped_checkpoint = 0
    skipped_remote = 0
    dry_run_count = 0
    failures: list[dict[str, str]] = []

    with httpx.Client(timeout=120.0, trust_env=False, transport=transport) as client:
        for entry in entries:
            rel_path = str(entry["rel_path"])
            cos_key = str(entry["cos_key"])
            expected_sha = str(entry["sha256"])
            expected_size = int(entry["size_bytes"])

            if checkpoint.get(rel_path) == expected_sha:
                skipped_checkpoint += 1
                continue

            local_path = (root_resolved / rel_path).resolve()
            try:
                local_path.relative_to(root_resolved)
            except ValueError:
                failures.append({"rel_path": rel_path, "reason": "path_escape"})
                continue
            if not local_path.is_file():
                failures.append({"rel_path": rel_path, "reason": "local_file_missing"})
                continue

            actual_sha, content_md5, actual_size = _compute_digests(local_path)
            if actual_sha != expected_sha or actual_size != expected_size:
                failures.append(
                    {"rel_path": rel_path, "reason": "local_digest_mismatch"}
                )
                continue

            if not execute:
                dry_run_count += 1
                continue

            url = build_object_url(endpoint, bucket, cos_key)
            parsed = urlparse(url)
            host = parsed.netloc

            head_headers = {"Host": host}
            if not unsigned_local_test:
                head_headers["Authorization"] = _build_cos_auth_header(
                    secret_id=secret_id,
                    secret_key=secret_key,
                    method="HEAD",
                    url_path=parsed.path,
                    headers=head_headers,
                )
            try:
                head_resp = client.head(url, headers=head_headers)
                if head_resp.status_code == 200:
                    remote_sha = head_resp.headers.get("x-cos-meta-sha256", "")
                    remote_len = head_resp.headers.get("content-length", "")
                    if remote_sha == expected_sha and remote_len == str(expected_size):
                        skipped_remote += 1
                        _append_checkpoint(
                            checkpoint_path,
                            rel_path=rel_path,
                            cos_key=cos_key,
                            sha256=expected_sha,
                            size_bytes=expected_size,
                        )
                        continue
            except httpx.HTTPError:
                pass

            payload = local_path.read_bytes()
            put_headers = {
                "Host": host,
                "Content-MD5": content_md5,
                "Content-Length": str(actual_size),
                "x-cos-meta-sha256": expected_sha,
            }
            if not unsigned_local_test:
                put_headers["Authorization"] = _build_cos_auth_header(
                    secret_id=secret_id,
                    secret_key=secret_key,
                    method="PUT",
                    url_path=parsed.path,
                    headers=put_headers,
                )

            ok = False
            last_reason = "upload_failed"
            for attempt in range(max(1, retries)):
                try:
                    resp = client.put(url, content=payload, headers=put_headers)
                    if resp.status_code in {200, 201, 204}:
                        ok = True
                        break
                    last_reason = f"http_{resp.status_code}"
                except httpx.HTTPError:
                    last_reason = "transport_error"
                if attempt + 1 < retries:
                    time.sleep(0.05 * (attempt + 1))

            if ok:
                uploaded += 1
                _append_checkpoint(
                    checkpoint_path,
                    rel_path=rel_path,
                    cos_key=cos_key,
                    sha256=expected_sha,
                    size_bytes=expected_size,
                )
            else:
                failures.append({"rel_path": rel_path, "reason": last_reason})

    return {
        "ok": len(failures) == 0,
        "dry_run": not execute,
        "total_files": len(entries),
        "uploaded": uploaded,
        "dry_run_planned": dry_run_count,
        "skipped_checkpoint": skipped_checkpoint,
        "skipped_remote": skipped_remote,
        "failures": failures,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Upload archived files listed in a manifest to versioned private object storage."
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--endpoint", required=True, help="COS/S3 endpoint base URL")
    parser.add_argument("--bucket", default="", help="Bucket identifier (not logged)")
    parser.add_argument("--checkpoint", type=Path, default=None)
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Perform actual HTTP PUT uploads (defaults to dry-run when omitted)",
    )
    parser.add_argument(
        "--unsigned-local-test",
        action="store_true",
        help="Allow unsigned HTTP calls strictly to loopback stub servers for unit tests",
    )
    parser.add_argument("--retries", type=int, default=3)
    args = parser.parse_args(argv)

    try:
        summary = upload_from_manifest(
            manifest_path=args.manifest,
            root=args.root,
            endpoint=args.endpoint,
            bucket=args.bucket,
            checkpoint_path=args.checkpoint,
            execute=args.execute,
            unsigned_local_test=args.unsigned_local_test,
            retries=args.retries,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(summary, ensure_ascii=False))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
