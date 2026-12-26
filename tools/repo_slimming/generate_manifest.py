from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MANIFEST_SCHEMA = "sv-agent-media-archive-manifest-v1"
CHUNK_SIZE = 1024 * 1024


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest(), total


def _category_for(rel_path: str) -> str:
    parts = rel_path.split("/")
    if len(parts) >= 2 and parts[0] == "outputs":
        return parts[1]
    if len(parts) >= 2 and parts[0] == "sites":
        return "/".join(parts[:2])
    return parts[0]


def _normalize_prefix(cos_prefix: str) -> str:
    return cos_prefix.strip().strip("/")


def build_manifest(
    *,
    root: Path,
    targets: list[str],
    cos_prefix: str,
    base_commit: str | None = None,
) -> dict[str, Any]:
    root_resolved = root.resolve()
    prefix = _normalize_prefix(cos_prefix)
    seen: set[str] = set()
    entries: list[dict[str, Any]] = []

    for raw_target in targets:
        rel_target = raw_target.strip().replace("\\", "/").lstrip("/")
        if not rel_target or ".." in Path(rel_target).parts:
            raise ValueError(f"invalid target path: {raw_target!r}")
        target_path = root_resolved / rel_target
        if not target_path.exists():
            raise FileNotFoundError(f"target does not exist: {rel_target}")
        if target_path.is_symlink():
            raise ValueError(
                f"symlinks are forbidden in archive manifest: {rel_target}"
            )

        candidates: list[Path]
        if target_path.is_file():
            candidates = [target_path]
        else:
            candidates = sorted(target_path.rglob("*"))

        for candidate in candidates:
            if candidate.is_symlink():
                rel = candidate.relative_to(root_resolved).as_posix()
                raise ValueError(f"symlinks are forbidden in archive manifest: {rel}")
            if not candidate.is_file():
                continue
            resolved = candidate.resolve()
            try:
                rel_posix = resolved.relative_to(root_resolved).as_posix()
            except ValueError as exc:
                raise ValueError(f"path escapes root directory: {candidate}") from exc
            if rel_posix in seen:
                continue
            seen.add(rel_posix)
            sha256, size_bytes = _sha256_file(resolved)
            cos_key = f"{prefix}/{rel_posix}" if prefix else rel_posix
            entries.append(
                {
                    "rel_path": rel_posix,
                    "size_bytes": size_bytes,
                    "sha256": sha256,
                    "category": _category_for(rel_posix),
                    "cos_key": cos_key,
                }
            )

    entries.sort(key=lambda item: str(item["rel_path"]))
    total_bytes = sum(int(item["size_bytes"]) for item in entries)
    return {
        "schema": MANIFEST_SCHEMA,
        "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_commit": base_commit or "",
        "cos_prefix": prefix,
        "total_files": len(entries),
        "total_bytes": total_bytes,
        "entries": entries,
    }


def write_manifest_json(manifest: dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def write_manifest_csv(manifest: dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=("rel_path", "size_bytes", "sha256", "category", "cos_key"),
        )
        writer.writeheader()
        for entry in manifest["entries"]:
            writer.writerow(entry)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate deterministic SHA-256 archive manifest for tracked large directories."
    )
    parser.add_argument(
        "--root", type=Path, required=True, help="Repository root directory"
    )
    parser.add_argument(
        "--target",
        action="append",
        required=True,
        help="Relative file or directory path to include (repeatable)",
    )
    parser.add_argument(
        "--cos-prefix",
        required=True,
        help="Target versioned private object-storage prefix (no bucket name or secrets)",
    )
    parser.add_argument(
        "--base-commit", default="", help="Git commit SHA corresponding to archive"
    )
    parser.add_argument("--out-json", type=Path, required=True)
    parser.add_argument("--out-csv", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        manifest = build_manifest(
            root=args.root,
            targets=args.target,
            cos_prefix=args.cos_prefix,
            base_commit=args.base_commit or None,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    write_manifest_json(manifest, args.out_json)
    if args.out_csv is not None:
        write_manifest_csv(manifest, args.out_csv)

    print(
        json.dumps(
            {
                "ok": True,
                "schema": MANIFEST_SCHEMA,
                "total_files": manifest["total_files"],
                "total_bytes": manifest["total_bytes"],
                "out_json": str(args.out_json),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
