from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def build_site(
    *,
    src_dir: Path,
    out_dir: Path,
    media_dir: Path | None = None,
    manifest_path: Path | None = None,
) -> dict[str, object]:
    """Assemble a static showcase dist/ from source HTML/JSON and optional archived media."""
    if not src_dir.is_dir():
        raise FileNotFoundError(f"source directory does not exist: {src_dir}")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    copied = 0
    for item in sorted(src_dir.rglob("*")):
        if not item.is_file() or item.is_symlink():
            continue
        rel = item.relative_to(src_dir)
        dest = out_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, dest)
        copied += 1

    if media_dir is not None and media_dir.is_dir():
        for item in sorted(media_dir.rglob("*")):
            if not item.is_file() or item.is_symlink():
                continue
            rel = item.relative_to(media_dir)
            dest = out_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dest)
            copied += 1

    if manifest_path is not None:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in manifest.get("entries", []):
            rel_path = str(entry["rel_path"])
            prefix = "sites/viral-replication-workbench/dist/"
            target_rel = rel_path.removeprefix(prefix)
            candidate = out_dir / target_rel
            if not candidate.is_file():
                raise ValueError(
                    f"missing built artifact required by manifest: {target_rel}"
                )
            if _sha256(candidate) != str(entry["sha256"]):
                raise ValueError(f"sha256 mismatch for built artifact: {target_rel}")

    return {"ok": True, "files_written": copied, "out_dir": str(out_dir)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Template assembler for restoring sites/viral-replication-workbench/dist/ in CI."
    )
    parser.add_argument("--src", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--media-dir", type=Path, default=None)
    parser.add_argument("--manifest", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        summary = build_site(
            src_dir=args.src,
            out_dir=args.out,
            media_dir=args.media_dir,
            manifest_path=args.manifest,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
