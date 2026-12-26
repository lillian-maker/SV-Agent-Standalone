#!/usr/bin/env python3
"""Reconcile local media directory against remote storage directory or COS prefix.

Provenance note (DEC-M3-04): 新写实现，非从生产服务器迁入。
- Defaults to `--dry-run`; pass `--apply` to copy/upload missing or mismatched files.
- Outputs structured JSON with status `RECONCILE_CLEAN` or `RECONCILE_DRIFT`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

from backup_databases_to_cos import cos_request, list_cos_keys


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _scan_dir(root: Path) -> dict[str, tuple[str, int]]:
    out: dict[str, tuple[str, int]] = {}
    if not root.is_dir():
        return out
    for item in sorted(root.rglob("*")):
        if not item.is_file() or item.name.startswith("."):
            continue
        rel = item.relative_to(root).as_posix()
        out[rel] = (_sha256_file(item), item.stat().st_size)
    return out


def reconcile_local_dirs(
    local_dir: Path,
    remote_dir: Path,
    *,
    apply: bool = False,
) -> dict[str, Any]:
    """Reconcile two local directories (used for tests and local backup drills)."""
    local_files = _scan_dir(local_dir)
    remote_files = _scan_dir(remote_dir)

    missing_remote: list[str] = []
    hash_mismatch: list[str] = []
    repaired: list[str] = []

    for rel, (local_hash, _local_size) in local_files.items():
        remote_meta = remote_files.get(rel)
        if remote_meta is None:
            missing_remote.append(rel)
            if apply:
                dest = remote_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(local_dir / rel, dest)
                repaired.append(rel)
        elif remote_meta[0] != local_hash:
            hash_mismatch.append(rel)
            if apply:
                dest = remote_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(local_dir / rel, dest)
                repaired.append(rel)

    clean = (not missing_remote and not hash_mismatch) or (
        apply and len(repaired) == len(missing_remote) + len(hash_mismatch)
    )
    return {
        "status": "RECONCILE_CLEAN" if clean else "RECONCILE_DRIFT",
        "mode": "apply" if apply else "dry-run",
        "local_count": len(local_files),
        "remote_count": len(remote_files),
        "missing_remote": missing_remote,
        "hash_mismatch": hash_mismatch,
        "repaired": repaired,
        "provenance": "new-in-repo (DEC-M3-04)",
    }


def reconcile_local_to_cos(
    local_dir: Path,
    *,
    cos_prefix: str,
    apply: bool = False,
) -> dict[str, Any]:
    bucket = os.environ.get("REM_COS_BUCKET", "").strip()
    region = os.environ.get("REM_COS_REGION", "ap-singapore").strip()
    secret_id = os.environ.get("REM_COS_SECRET_ID", "").strip()
    secret_key = os.environ.get("REM_COS_SECRET_KEY", "").strip()
    if not (bucket and secret_id and secret_key):
        raise RuntimeError(
            "REM_COS_BUCKET, REM_COS_SECRET_ID, and REM_COS_SECRET_KEY are required for COS mode."
        )
    norm_prefix = cos_prefix.strip().strip("/")
    local_files = _scan_dir(local_dir)
    remote_keys = set(
        list_cos_keys(
            bucket=bucket,
            region=region,
            prefix=f"{norm_prefix}/",
            secret_id=secret_id,
            secret_key=secret_key,
        )
    )

    missing_remote: list[str] = []
    repaired: list[str] = []
    for rel in local_files:
        key = f"{norm_prefix}/{rel}"
        if key not in remote_keys:
            missing_remote.append(rel)
            if apply:
                cos_request(
                    method="PUT",
                    bucket=bucket,
                    region=region,
                    uri_path="/" + quote(key, safe="/-_.~"),
                    secret_id=secret_id,
                    secret_key=secret_key,
                    body=(local_dir / rel).read_bytes(),
                )
                repaired.append(rel)

    clean = not missing_remote or (apply and len(repaired) == len(missing_remote))
    return {
        "status": "RECONCILE_CLEAN" if clean else "RECONCILE_DRIFT",
        "mode": "apply" if apply else "dry-run",
        "local_count": len(local_files),
        "remote_count": len(remote_keys),
        "missing_remote": missing_remote,
        "repaired": repaired,
        "provenance": "new-in-repo (DEC-M3-04)",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reconcile local media directory against remote mirror or COS."
    )
    parser.add_argument("--local-dir", type=Path, required=True)
    parser.add_argument("--remote-dir", type=Path, default=None)
    parser.add_argument("--cos-prefix", default="product-video-workbench/media")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    if args.remote_dir is not None:
        report = reconcile_local_dirs(args.local_dir, args.remote_dir, apply=args.apply)
    else:
        report = reconcile_local_to_cos(
            args.local_dir,
            cos_prefix=args.cos_prefix,
            apply=args.apply,
        )
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "RECONCILE_CLEAN" else 1


if __name__ == "__main__":
    raise SystemExit(main())
