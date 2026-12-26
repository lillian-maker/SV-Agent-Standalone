#!/usr/bin/env python3
"""PostgreSQL logical backup to private COS (or local directory for drills).

Provenance note (DEC-M3-04): 新写实现，非从生产服务器迁入。
Features:
- Dumps database in PostgreSQL custom format (`pg_dump -Fc`).
- Verifies archive readability immediately via `pg_restore --list` (fail loud).
- Writes SHA-256 manifest JSON alongside backup archive.
- Supports Tencent Cloud COS v5 signed upload (including `q-url-param-list` and
  optional `Content-MD5` header support) OR `--local-dir` for zero-cloud drills.
- Prunes backups older than `--retain-days` (default 30); list failures fail loud.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

_DATE_DIR_RE = re.compile(r"/(\d{8})/")


def _normalize_pg_url(database_url: str) -> str:
    url = database_url.strip()
    if url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + url[len("postgresql+asyncpg://") :]
    if url.startswith("postgresql+psycopg://"):
        return "postgresql://" + url[len("postgresql+psycopg://") :]
    return url


def compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sign_cos_request(
    *,
    method: str,
    host: str,
    uri_path: str,
    secret_id: str,
    secret_key: str,
    query_params: dict[str, str] | None = None,
    extra_headers: dict[str, str] | None = None,
    ttl_seconds: int = 300,
    now: int | None = None,
) -> dict[str, str]:
    """Generate COS v5 Authorization header covering query params and extra headers."""
    current = int(time.time()) if now is None else now
    key_time = f"{current - 60};{current + max(60, ttl_seconds)}"
    sign_key = hmac.new(
        secret_key.encode("utf-8"),
        key_time.encode("ascii"),
        hashlib.sha1,
    ).hexdigest()

    encoded_params: dict[str, str] = {}
    for k, v in (query_params or {}).items():
        encoded_params[k.lower()] = quote(str(v), safe="-_.~")
    param_keys = sorted(encoded_params)
    param_string = "&".join(f"{k}={encoded_params[k]}" for k in param_keys)
    param_list = ";".join(param_keys)

    headers_lower: dict[str, str] = {"host": host}
    for k, v in (extra_headers or {}).items():
        headers_lower[k.lower()] = v.strip()
    header_keys = sorted(headers_lower)
    header_string = "&".join(
        f"{k}={quote(headers_lower[k], safe='-_.~')}" for k in header_keys
    )
    header_list = ";".join(header_keys)

    http_string = f"{method.lower()}\n{uri_path}\n{param_string}\n{header_string}\n"
    http_sha1 = hashlib.sha1(http_string.encode("utf-8")).hexdigest()
    string_to_sign = f"sha1\n{key_time}\n{http_sha1}\n"
    signature = hmac.new(
        sign_key.encode("ascii"),
        string_to_sign.encode("ascii"),
        hashlib.sha1,
    ).hexdigest()

    auth = (
        "q-sign-algorithm=sha1"
        f"&q-ak={secret_id}"
        f"&q-sign-time={key_time}"
        f"&q-key-time={key_time}"
        f"&q-header-list={header_list}"
        f"&q-url-param-list={param_list}"
        f"&q-signature={signature}"
    )
    out = {"Host": host, "Authorization": auth}
    if extra_headers:
        out.update(extra_headers)
    return out


def cos_request(
    *,
    method: str,
    bucket: str,
    region: str,
    uri_path: str,
    secret_id: str,
    secret_key: str,
    query_params: dict[str, str] | None = None,
    body: bytes | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: float = 120.0,
) -> bytes:
    host = f"{bucket}.cos.{region}.myqcloud.com"
    merged_headers = dict(extra_headers or {})
    if body is not None and "Content-MD5" not in merged_headers:
        md5_b64 = base64.b64encode(hashlib.md5(body).digest()).decode("ascii")
        merged_headers["Content-MD5"] = md5_b64
    headers = sign_cos_request(
        method=method,
        host=host,
        uri_path=uri_path,
        secret_id=secret_id,
        secret_key=secret_key,
        query_params=query_params,
        extra_headers=merged_headers,
    )
    qs = f"?{urlencode(query_params)}" if query_params else ""
    url = f"https://{host}{uri_path}{qs}"
    req = urllib.request.Request(url, data=body, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return bytes(resp.read())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f"COS {method} {uri_path} failed with HTTP {exc.code}"
        ) from exc


def select_expired_keys(
    keys: list[str],
    *,
    retain_days: int,
    now: datetime | None = None,
) -> list[str]:
    """Return backup object keys whose YYYYMMDD directory is older than retain_days."""
    cutoff = (now or datetime.now(tz=timezone.utc)) - timedelta(days=retain_days)
    cutoff_day = cutoff.strftime("%Y%m%d")
    expired: list[str] = []
    for key in keys:
        match = _DATE_DIR_RE.search(f"/{key}")
        if match and match.group(1) < cutoff_day:
            expired.append(key)
    return sorted(expired)


def list_cos_keys(
    *,
    bucket: str,
    region: str,
    prefix: str,
    secret_id: str,
    secret_key: str,
) -> list[str]:
    xml_bytes = cos_request(
        method="GET",
        bucket=bucket,
        region=region,
        uri_path="/",
        secret_id=secret_id,
        secret_key=secret_key,
        query_params={"prefix": prefix, "max-keys": "1000"},
    )
    text = xml_bytes.decode("utf-8", errors="replace")
    return re.findall(r"<Key>([^<]+)</Key>", text)


def verify_dump_toc(dump_path: Path) -> int:
    res = subprocess.run(
        ["pg_restore", "--list", str(dump_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"pg_restore --list failed: {res.stderr.strip()}")
    toc_lines = [
        line for line in res.stdout.splitlines() if line.strip() and not line.startswith(";")
    ]
    if not toc_lines:
        raise RuntimeError("pg_restore --list returned zero TOC entries")
    return len(toc_lines)


def run_pg_dump(database_url: str, output_path: Path) -> None:
    pg_url = _normalize_pg_url(database_url)
    res = subprocess.run(
        ["pg_dump", "--format=custom", "--no-owner", "--no-acl", f"--file={output_path}", pg_url],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"pg_dump failed: {res.stderr.strip()}")


def prune_local_backups(base_dir: Path, *, retain_days: int, now: datetime | None = None) -> list[str]:
    cutoff_day = ((now or datetime.now(tz=timezone.utc)) - timedelta(days=retain_days)).strftime("%Y%m%d")
    removed: list[str] = []
    if not base_dir.is_dir():
        return removed
    for child in sorted(base_dir.iterdir()):
        if child.is_dir() and re.fullmatch(r"\d{8}", child.name) and child.name < cutoff_day:
            shutil.rmtree(child)
            removed.append(child.name)
    return removed


def perform_backup(
    *,
    database_url: str,
    db_label: str,
    local_dir: Path | None,
    cos_prefix: str,
    retain_days: int,
    skip_pg_dump_file: Path | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    now = datetime.now(tz=timezone.utc)
    date_tag = now.strftime("%Y%m%d")
    ts_tag = now.strftime("%Y%m%dT%H%M%SZ")
    dump_name = f"{db_label}-{ts_tag}.dump"
    manifest_name = f"{db_label}-{ts_tag}.manifest.json"

    with tempfile.TemporaryDirectory(prefix="sv-backup-") as tmp:
        tmp_path = Path(tmp) / dump_name
        if skip_pg_dump_file is not None:
            shutil.copy2(skip_pg_dump_file, tmp_path)
            toc_count = -1
        else:
            run_pg_dump(database_url, tmp_path)
            toc_count = verify_dump_toc(tmp_path)

        sha256 = compute_sha256(tmp_path)
        size_bytes = tmp_path.stat().st_size
        manifest: dict[str, Any] = {
            "db_label": db_label,
            "created_at": now.isoformat(),
            "dump_file": dump_name,
            "size_bytes": size_bytes,
            "sha256": sha256,
            "toc_entries": toc_count,
            "provenance": "new-in-repo (DEC-M3-04)",
        }
        manifest_bytes = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")

        pruned: list[str] = []
        if local_dir is not None:
            target_dir = local_dir / db_label / date_tag
            target_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(tmp_path, target_dir / dump_name)
            (target_dir / manifest_name).write_bytes(manifest_bytes)
            pruned = prune_local_backups(local_dir / db_label, retain_days=retain_days, now=now)
            destination = str(target_dir / dump_name)
        else:
            bucket = os.environ.get("REM_COS_BUCKET", "").strip()
            region = os.environ.get("REM_COS_REGION", "ap-singapore").strip()
            secret_id = os.environ.get("REM_COS_SECRET_ID", "").strip()
            secret_key = os.environ.get("REM_COS_SECRET_KEY", "").strip()
            if not (bucket and secret_id and secret_key):
                raise RuntimeError(
                    "REM_COS_BUCKET, REM_COS_SECRET_ID, and REM_COS_SECRET_KEY are required "
                    "unless --local-dir is specified."
                )
            norm_prefix = cos_prefix.strip().strip("/")
            dump_key = f"{norm_prefix}/{db_label}/{date_tag}/{dump_name}"
            manifest_key = f"{norm_prefix}/{db_label}/{date_tag}/{manifest_name}"
            cos_request(
                method="PUT",
                bucket=bucket,
                region=region,
                uri_path="/" + quote(dump_key, safe="/-_.~"),
                secret_id=secret_id,
                secret_key=secret_key,
                body=tmp_path.read_bytes(),
                extra_headers={"Content-Type": "application/octet-stream"},
            )
            cos_request(
                method="PUT",
                bucket=bucket,
                region=region,
                uri_path="/" + quote(manifest_key, safe="/-_.~"),
                secret_id=secret_id,
                secret_key=secret_key,
                body=manifest_bytes,
                extra_headers={"Content-Type": "application/json"},
            )
            existing_keys = list_cos_keys(
                bucket=bucket,
                region=region,
                prefix=f"{norm_prefix}/{db_label}/",
                secret_id=secret_id,
                secret_key=secret_key,
            )
            pruned = select_expired_keys(existing_keys, retain_days=retain_days, now=now)
            for key in pruned:
                cos_request(
                    method="DELETE",
                    bucket=bucket,
                    region=region,
                    uri_path="/" + quote(key, safe="/-_.~"),
                    secret_id=secret_id,
                    secret_key=secret_key,
                )
            destination = dump_key

    elapsed_s = round(time.monotonic() - started, 3)
    return {
        **manifest,
        "destination": destination,
        "pruned_count": len(pruned),
        "elapsed_seconds": elapsed_s,
        "status": "BACKUP_OK",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Logical PostgreSQL backup to COS or local directory (new implementation)."
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("REM_DATABASE_URL", ""),
        help="PostgreSQL URL (defaults to REM_DATABASE_URL).",
    )
    parser.add_argument("--db-label", default="sv-agent")
    parser.add_argument(
        "--local-dir",
        type=Path,
        default=None,
        help="Write backup to local directory instead of COS (for drills).",
    )
    parser.add_argument(
        "--cos-prefix",
        default="product-video-workbench/backups",
    )
    parser.add_argument("--retain-days", type=int, default=30)
    args = parser.parse_args(argv)

    if not args.database_url.strip():
        print("ERROR: --database-url or REM_DATABASE_URL is required", file=sys.stderr)
        return 2
    result = perform_backup(
        database_url=args.database_url,
        db_label=args.db_label,
        local_dir=args.local_dir,
        cos_prefix=args.cos_prefix,
        retain_days=args.retain_days,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
