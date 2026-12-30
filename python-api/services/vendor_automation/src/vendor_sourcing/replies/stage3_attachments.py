"""Phase 2 Stage 3: Download, validate, virus-scan, and store attachments for matched replies."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from pymongo import ASCENDING
from pymongo.database import Database

from vendor_sourcing.db import insert_or_ignore, next_id
from vendor_sourcing.replies.attachments.attachment_service import (
    fetch_graph_attachments,
    is_virus_scan_enabled,
    quarantine_file,
    scan_file_with_clamav,
    store_attachment_privately,
    validate_attachment,
)

MAX_SCAN_RETRIES = 3


def process_matched_reply_attachments(
    conn: Database,
    *,
    attachment_fetcher: Callable[..., list[dict[str, Any]]] | None = None,
    virus_scanner: Callable[[Path], tuple[str, str]] | None = None,
) -> dict[str, int]:
    """Download and store valid PDF/DOCX attachments for matched replies, plus retry pending scans."""
    fetch_atts = attachment_fetcher or fetch_graph_attachments
    scanner = virus_scanner or scan_file_with_clamav
    scan_enabled = is_virus_scan_enabled()
    now_iso = datetime.now(timezone.utc).isoformat()
    counts = {"stored": 0, "skipped": 0, "quarantined": 0, "scan_retry": 0, "errors": 0}

    # 1. Fetch attachments for newly matched replies
    matched_replies = list(
        conn["vendor_replies"].find(
            {"match_status": "matched", "attachments_fetched": {"$in": [0, False, None]}},
            {"id": 1, "mailbox": 1, "graph_message_id": 1, "requirement_id": 1, "vendor_id": 1},
        ).sort("id", ASCENDING)
    )

    for rep in matched_replies:
        rid = int(rep["id"])
        mailbox = str(rep.get("mailbox") or "")
        g_msg_id = str(rep.get("graph_message_id") or "")
        try:
            atts = fetch_atts(mailbox, g_msg_id)
        except Exception:
            counts["errors"] += 1
            continue

        for idx_att, att in enumerate(atts):
            g_att_id = str(att.get("id") or f"att-{idx_att}")
            is_inline = 1 if att.get("isInline") else 0
            ok, reason = validate_attachment(att)
            if not ok:
                insert_or_ignore(
                    conn["vendor_resume_files"],
                    {
                        "id": next_id(conn, "vendor_resume_files"),
                        "reply_id": rid,
                        "graph_attachment_id": g_att_id,
                        "requirement_id": rep.get("requirement_id"),
                        "vendor_id": rep.get("vendor_id"),
                        "original_filename": str(att.get("name") or "attachment"),
                        "stored_path": "",
                        "content_type": str(att.get("contentType") or "application/octet-stream"),
                        "file_size": int(att.get("size") or 0),
                        "is_inline": is_inline,
                        "sha256": None,
                        "scan_status": "not_scanned",
                        "processing_status": "skipped",
                        "retry_count": 0,
                        "parse_status": None,
                        "identity_status": None,
                        "error_reason": reason,
                        "created_at": now_iso,
                    },
                )
                counts["skipped"] += 1
                continue

            stored = store_attachment_privately(
                att,
                requirement_id=rep.get("requirement_id"),
                vendor_id=rep.get("vendor_id"),
            )
            inserted = insert_or_ignore(
                conn["vendor_resume_files"],
                {
                    "id": next_id(conn, "vendor_resume_files"),
                    "reply_id": rid,
                    "graph_attachment_id": g_att_id,
                    "requirement_id": rep.get("requirement_id"),
                    "vendor_id": rep.get("vendor_id"),
                    "original_filename": stored["original_filename"],
                    "stored_path": stored["stored_path"],
                    "content_type": stored["content_type"],
                    "file_size": stored["file_size"],
                    "is_inline": 0,
                    "sha256": stored["sha256"],
                    "scan_status": "pending" if scan_enabled else "not_scanned",
                    "processing_status": "pending" if scan_enabled else "stored",
                    "retry_count": 0,
                    "parse_status": None,
                    "identity_status": None,
                    "error_reason": None,
                    "created_at": now_iso,
                },
            )
            if inserted and not scan_enabled:
                counts["stored"] += 1

        conn["vendor_replies"].update_one({"id": rid}, {"$set": {"attachments_fetched": 1}})

    # 2. Run ClamAV scan on staged files when VIRUS_SCAN_ENABLED=true
    if scan_enabled:
        staged = list(
            conn["vendor_resume_files"].find(
                {
                    "processing_status": "pending",
                    "is_inline": {"$in": [0, False]},
                    "stored_path": {"$nin": ["", None]},
                },
                {"id": 1, "stored_path": 1, "retry_count": 1},
            ).sort("id", ASCENDING)
        )
        for rf in staged:
            rf_id = int(rf["id"])
            fpath = Path(rf["stored_path"])
            s_status, detail = scanner(fpath)
            if s_status == "clean":
                conn["vendor_resume_files"].update_one(
                    {"id": rf_id},
                    {"$set": {"scan_status": "clean", "processing_status": "stored", "error_reason": None}},
                )
                counts["stored"] += 1
            elif s_status == "infected":
                q_path = quarantine_file(fpath, conn=conn, exclude_row_id=rf_id)
                conn["vendor_resume_files"].update_one(
                    {"id": rf_id},
                    {
                        "$set": {
                            "scan_status": "infected",
                            "processing_status": "skipped",
                            "quarantined_path": str(q_path),
                            "stored_path": "",
                            "error_reason": detail,
                        }
                    },
                )
                counts["quarantined"] += 1
            else:
                retries = int(rf.get("retry_count") or 0) + 1
                next_proc = "failed" if retries >= MAX_SCAN_RETRIES else "pending"
                conn["vendor_resume_files"].update_one(
                    {"id": rf_id},
                    {
                        "$set": {
                            "scan_status": "scan_error",
                            "processing_status": next_proc,
                            "retry_count": retries,
                            "error_reason": detail,
                        }
                    },
                )
                counts["scan_retry"] += 1

    return counts
