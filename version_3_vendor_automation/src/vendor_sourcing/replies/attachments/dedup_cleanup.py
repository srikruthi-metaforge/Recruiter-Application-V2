"""One-time safe cleanup: migrate vendor_resume_files to content-addressed paths and remove extra copies."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from pymongo import ASCENDING
from pymongo.database import Database

from vendor_sourcing.replies.attachments.attachment_service import get_resumes_root


def cleanup_duplicate_resume_files(
    conn: Database,
    *,
    resumes_root: Path | None = None,
) -> dict[str, Any]:
    """
    Point all vendor_resume_files rows sharing a sha256 to flat <root>/<hash>.<ext>.
    Updates stored_path in MongoDB first, then moves/copies files, then removes empty subfolders.
    """
    root = (resumes_root or get_resumes_root()).resolve()
    root.mkdir(parents=True, exist_ok=True)
    rows = list(
        conn["vendor_resume_files"].find(
            {"sha256": {"$nin": [None, ""]}},
            {"id": 1, "original_filename": 1, "stored_path": 1, "sha256": 1},
        ).sort("id", ASCENDING)
    )

    rows_updated = 0
    moves: list[tuple[Path, Path]] = []
    old_dirs: set[Path] = set()
    missing_sources: list[str] = []

    for r in rows:
        rf_id = int(r["id"])
        sha = str(r["sha256"]).strip()
        old_str = str(r.get("stored_path") or "").strip()
        old_path = Path(old_str) if old_str else None
        ext = (Path(str(r.get("original_filename") or "")).suffix or (old_path.suffix if old_path else "") or ".pdf").lower()
        canon = (root / f"{sha}{ext}").resolve()

        if not canon.is_file() and (not old_path or not old_path.is_file()):
            missing_sources.append(f"id={rf_id}:{old_str}")
            continue

        if old_str != str(canon):
            conn["vendor_resume_files"].update_one({"id": rf_id}, {"$set": {"stored_path": str(canon)}})
            rows_updated += 1
            if old_path and old_path.resolve() != canon:
                moves.append((old_path.resolve(), canon))
                if old_path.resolve().parent != root:
                    old_dirs.add(old_path.resolve().parent)

    # 2. Move/copy files to flat canonical paths and remove old unreferenced copies
    referenced = {
        str(Path(r["stored_path"]).resolve())
        for r in conn["vendor_resume_files"].find(
            {"stored_path": {"$nin": ["", None]}},
            {"stored_path": 1},
        )
    }
    moved_files: list[str] = []
    removed_files: list[str] = []
    for old_p, canon in moves:
        if not canon.is_file() and old_p.is_file():
            shutil.copy2(old_p, canon)
            moved_files.append(f"{old_p} -> {canon}")
        if str(old_p) not in referenced and old_p.is_file():
            old_p.unlink()
            removed_files.append(str(old_p))

    # 3. Remove empty subfolders
    removed_dirs: list[str] = []
    for d in sorted(old_dirs):
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
            removed_dirs.append(str(d))

    return {
        "rows_updated": rows_updated,
        "moved_files": moved_files,
        "removed_files": removed_files,
        "removed_dirs": removed_dirs,
        "missing_sources": missing_sources,
    }
