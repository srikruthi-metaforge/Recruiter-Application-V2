"""Phase 2: Sync vendor replies from Outlook, match to dispatches, store resumes, and link candidates."""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import requests
from pymongo import DESCENDING
from pymongo.database import Database

_SRC_EMAIL = Path(__file__).resolve().parents[2] / "email_extraction"
if str(_SRC_EMAIL) not in sys.path:
    sys.path.insert(0, str(_SRC_EMAIL))

from outlook_graph import GRAPH, acquire_token_from_env
from vendor_sourcing.db import insert_or_ignore, next_id, strip_id
from vendor_sourcing.dispatch.dispatch_service import validate_sender_and_role
from vendor_sourcing.replies.inbox_reader import is_internal_sender
from vendor_sourcing.replies.attachments.attachment_service import (
    fetch_graph_attachments,
    store_attachment_privately,
    validate_attachment,
)
from vendor_sourcing.replies.resume_parsing.parser import parse_resume_file

PARSER_VERSION = "v1"


def fetch_graph_inbox_replies(mailbox: str, *, top: int = 25) -> list[dict[str, Any]]:
    """Read recent inbox messages from the Vendor Manager's mailbox."""
    token = acquire_token_from_env()
    mb_enc = quote(mailbox, safe="")
    url = f"{GRAPH}/users/{mb_enc}/mailFolders/inbox/messages"
    params = {
        "$top": top,
        "$orderby": "receivedDateTime desc",
        "$select": "id,internetMessageId,conversationId,subject,bodyPreview,receivedDateTime,from,hasAttachments,internetMessageHeaders",
    }
    resp = requests.get(url, headers={"Authorization": f"Bearer {token}"}, params=params, timeout=20)
    if not resp.ok:
        raise RuntimeError(f"Graph inbox read failed ({resp.status_code}): {resp.text[:200]}")
    return list(resp.json().get("value") or [])


def _extract_headers(msg: dict[str, Any]) -> tuple[str, list[str]]:
    in_reply_to = str(msg.get("inReplyTo") or "").strip()
    refs: list[str] = []
    for h in msg.get("internetMessageHeaders") or []:
        name = str(h.get("name") or "").lower()
        val = str(h.get("value") or "").strip()
        if name == "in-reply-to" and not in_reply_to:
            in_reply_to = val
        elif name == "references" and val:
            refs.extend([r.strip() for r in re.split(r"[\s,]+", val) if r.strip()])
    if isinstance(msg.get("references"), list):
        refs.extend([str(r).strip() for r in msg["references"] if str(r).strip()])
    # Deduplicate preserving order
    seen: set[str] = set()
    uniq_refs = [r for r in refs if not (r in seen or seen.add(r))]
    return in_reply_to, uniq_refs


def _vendor_emails(conn: Database, vendor_id: int) -> set[str]:
    row = conn["vendors"].find_one({"id": vendor_id}, {"primary_email": 1, "cc_emails": 1})
    if not row:
        return set()
    emails: set[str] = set()
    if row.get("primary_email"):
        emails.add(str(row["primary_email"]).strip().lower())
    for cc in str(row.get("cc_emails") or "").split(","):
        if cc.strip():
            emails.add(cc.strip().lower())
    return emails


def _find_vendor_by_sender(conn: Database, sender_email: str) -> int | None:
    s = (sender_email or "").strip().lower()
    if not s:
        return None
    for r in conn["vendors"].find({}, {"id": 1, "primary_email": 1, "cc_emails": 1}):
        emails = {str(r.get("primary_email") or "").strip().lower()}
        emails.update(c.strip().lower() for c in str(r.get("cc_emails") or "").split(",") if c.strip())
        if s in emails:
            return int(r["id"])
    return None


def match_reply_to_dispatch(conn: Database, msg: dict[str, Any], *, mailbox: str = "") -> dict[str, Any]:
    """
    Match an incoming vendor email to a Phase 1 VendorDispatch using:
    1) In-Reply-To -> vendor_dispatches.internet_message_id
    2) References -> vendor_dispatches.internet_message_id
    3) mailbox + conversationId (only if it uniquely identifies one dispatch)
    Validates sender_email against the matched dispatch's vendor; on mismatch or ambiguity,
    leaves dispatch_id and requirement_id empty and records match_reason.
    """
    in_reply_to, refs = _extract_headers(msg)
    conv_id = str(msg.get("conversationId") or "").strip()
    sender_email = str(((msg.get("from") or {}).get("emailAddress") or {}).get("address") or "").strip().lower()
    mb_lower = (mailbox or "").strip().lower()

    matched_row: dict[str, Any] | None = None
    method = "unmapped"
    reason = "no_matching_dispatch"

    if in_reply_to:
        row = conn["vendor_dispatches"].find_one(
            {"internet_message_id": in_reply_to},
            {"id": 1, "requirement_id": 1, "vendor_id": 1, "comm_log_id": 1},
            sort=[("id", DESCENDING)],
        )
        if row:
            matched_row = {
                "dispatch_id": row["id"],
                "requirement_id": row.get("requirement_id"),
                "vendor_id": row.get("vendor_id"),
                "comm_log_id": row.get("comm_log_id"),
            }
            method = "in_reply_to"

    if not matched_row and refs:
        for ref_id in reversed(refs):
            row = conn["vendor_dispatches"].find_one(
                {"internet_message_id": ref_id},
                {"id": 1, "requirement_id": 1, "vendor_id": 1, "comm_log_id": 1},
                sort=[("id", DESCENDING)],
            )
            if row:
                matched_row = {
                    "dispatch_id": row["id"],
                    "requirement_id": row.get("requirement_id"),
                    "vendor_id": row.get("vendor_id"),
                    "comm_log_id": row.get("comm_log_id"),
                }
                method = "references"
                break

    if not matched_row and conv_id:
        rows = [
            {
                "dispatch_id": r["id"],
                "requirement_id": r.get("requirement_id"),
                "vendor_id": r.get("vendor_id"),
                "comm_log_id": r.get("comm_log_id"),
                "sent_by": r.get("sent_by"),
            }
            for r in conn["vendor_dispatches"].find({"conversation_id": conv_id}).sort("id", DESCENDING)
            if not mb_lower or str(r.get("sent_by") or "").lower() == mb_lower
        ]
        if len(rows) == 1:
            matched_row = rows[0]
            method = "conversation"
        elif len(rows) > 1:
            reason = "ambiguous_conversation_id"

    known_vendor_id = _find_vendor_by_sender(conn, sender_email)

    if matched_row:
        disp_vendor_emails = _vendor_emails(conn, int(matched_row["vendor_id"]))
        if sender_email and sender_email in disp_vendor_emails:
            return {
                "dispatch_id": matched_row["dispatch_id"],
                "requirement_id": matched_row["requirement_id"],
                "vendor_id": matched_row["vendor_id"],
                "comm_log_id": matched_row["comm_log_id"],
                "match_status": "matched",
                "match_method": method,
                "match_reason": f"matched_by_{method}",
            }
        return {
            "dispatch_id": None,
            "requirement_id": None,
            "vendor_id": known_vendor_id,
            "comm_log_id": None,
            "match_status": "unmapped",
            "match_method": "unmapped",
            "match_reason": "sender_mismatch_with_dispatch",
        }

    return {
        "dispatch_id": None,
        "requirement_id": None,
        "vendor_id": known_vendor_id,
        "comm_log_id": None,
        "match_status": "unmapped",
        "match_method": "unmapped",
        "match_reason": reason,
    }


def _normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _normalize_phone_e164(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return ""
    if len(digits) == 10:
        return f"+91{digits}"
    return f"+{digits}"


def _parse_exp_years(exp_text: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)", exp_text or "")
    return float(m.group(1)) if m else None


def _upsert_candidate_and_link(
    conn: Database,
    *,
    requirement_id: str,
    attachment_id: int,
    dispatch_id: int | None,
    parsed: dict[str, Any],
    now_iso: str,
) -> tuple[int, int]:
    """Upsert candidate profile, link under requirement_candidates, and record resume source + JD match."""
    full_name = str(parsed.get("extracted_name") or "Candidate").strip()
    email = str(parsed.get("extracted_email") or "").strip()
    phone = str(parsed.get("extracted_phone") or "").strip()
    email_norm = _normalize_email(email)
    phone_e164 = _normalize_phone_e164(phone)
    skills = parsed.get("extracted_skills") or []
    exp_years = _parse_exp_years(str(parsed.get("extracted_experience") or ""))

    cand_row = None
    dup_status = "none"
    possible_dup_id: int | None = None

    if email_norm:
        cand_row = conn["candidates"].find_one({"email_normalized": email_norm})
    if not cand_row and phone_e164:
        cand_row = conn["candidates"].find_one({"phone_e164": phone_e164})

    if cand_row:
        cand_doc = strip_id(cand_row) or {}
        candidate_id = int(cand_doc["id"])
        skills_json = json.dumps(skills)
        new_skills = skills_json if skills_json != "[]" else cand_doc.get("skills")
        new_exp = exp_years if exp_years is not None else cand_doc.get("total_experience_years")
        conn["candidates"].update_one(
            {"id": candidate_id},
            {"$set": {"skills": new_skills, "total_experience_years": new_exp, "updated_at": now_iso}},
        )
    else:
        # Fuzzy name check only sets possible_duplicate
        if full_name and full_name.lower() != "candidate":
            target_low = full_name.lower()
            fuzzy = next(
                (
                    c
                    for c in conn["candidates"].find(
                        {"id": {"$exists": True, "$type": "number"}},
                        {"id": 1, "full_name": 1},
                    )
                    if str(c.get("full_name") or "").lower() == target_low
                ),
                None,
            )
            if fuzzy:
                dup_status = "possible_duplicate"
                possible_dup_id = int(fuzzy["id"])

        candidate_id = next_id(conn, "candidates")
        conn["candidates"].insert_one({
            "id": candidate_id,
            "full_name": full_name,
            "email": email or None,
            "phone": phone or None,
            "email_normalized": email_norm or None,
            "phone_e164": phone_e164 or None,
            "skills": json.dumps(skills),
            "total_experience_years": exp_years,
            "location": None,
            "current_company": None,
            "education": None,
            "created_at": now_iso,
            "updated_at": now_iso,
        })

    rc_row = conn["requirement_candidates"].find_one(
        {"requirement_id": requirement_id, "candidate_id": candidate_id},
        {"id": 1},
    )
    if rc_row:
        rc_id = int(rc_row["id"])
    else:
        rc_id = next_id(conn, "requirement_candidates")
        conn["requirement_candidates"].insert_one({
            "id": rc_id,
            "requirement_id": requirement_id,
            "candidate_id": candidate_id,
            "review_status": "pending_confirmation",
            "duplicate_status": dup_status,
            "possible_duplicate_of_candidate_id": possible_dup_id,
            "relevant_experience_years": exp_years,
            "current_ctc": None,
            "expected_ctc": None,
            "ctc_currency": "INR",
            "ctc_period": "monthly",
            "notice_period_days": None,
            "reviewed_by_user_id": None,
            "reviewed_at": None,
            "rejection_reason": None,
            "candidate_submission_id": None,
            "source_type": None,
            "source_label": None,
            "vendor_note": None,
            "submission_id": None,
            "created_by_user_id": None,
            "created_at": now_iso,
            "updated_at": now_iso,
        })

    # Score resume against saved JD snapshot from Phase 1 dispatch
    jd_skills: list[str] = []
    if dispatch_id is not None:
        d_row = conn["vendor_dispatches"].find_one({"id": dispatch_id}, {"jd_snapshot_json": 1})
        if d_row:
            try:
                jd_snap = json.loads(d_row.get("jd_snapshot_json") or "{}")
                jd_skills = [str(s).strip() for s in (jd_snap.get("skills") or []) if str(s).strip()]
            except Exception:
                jd_skills = []

    cand_skills_lower = {s.lower() for s in skills}
    matched_skills = [s for s in jd_skills if s.lower() in cand_skills_lower]
    score = round(len(matched_skills) / len(jd_skills), 2) if jd_skills else (1.0 if skills else 0.0)
    match_details = {"jd_skills": jd_skills, "matched_skills": matched_skills, "candidate_skills": skills}

    insert_or_ignore(
        conn["requirement_candidate_sources"],
        {
            "id": next_id(conn, "requirement_candidate_sources"),
            "requirement_candidate_id": rc_id,
            "attachment_id": attachment_id,
            "created_at": now_iso,
            "jd_match_score": score,
            "match_details_json": json.dumps(match_details),
            "source_note": None,
            "jd_snapshot_hash": None,
        },
    )
    return candidate_id, rc_id


def _upsert_sync_state(
    conn: Database,
    *,
    mailbox: str,
    folder_id: str = "inbox",
    last_successful_sync_at: str | None = None,
    last_error: str | None = None,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    existing = conn["vendor_inbox_sync_state"].find_one({"mailbox": mailbox, "folder_id": folder_id})
    if existing:
        next_success = (
            last_successful_sync_at
            if last_successful_sync_at is not None
            else existing.get("last_successful_sync_at")
        )
        conn["vendor_inbox_sync_state"].update_one(
            {"mailbox": mailbox, "folder_id": folder_id},
            {
                "$set": {
                    "last_successful_sync_at": next_success,
                    "last_error": last_error,
                    "updated_at": now_iso,
                }
            },
        )
    else:
        conn["vendor_inbox_sync_state"].insert_one({
            "id": next_id(conn, "vendor_inbox_sync_state"),
            "mailbox": mailbox,
            "folder_id": folder_id,
            "delta_link": None,
            "last_successful_sync_at": last_successful_sync_at,
            "last_error": last_error,
            "created_at": now_iso,
            "updated_at": now_iso,
        })


def ignore_existing_internal_pending_replies(conn: Database) -> int:
    """Mark any existing pending vendor_replies from @metaforgeit.com as ignored before matching."""
    count = 0
    for r in conn["vendor_replies"].find({"match_status": "pending"}, {"id": 1, "from_email": 1}):
        if str(r.get("from_email") or "").strip().lower().endswith("@metaforgeit.com"):
            conn["vendor_replies"].update_one(
                {"id": r["id"]},
                {
                    "$set": {
                        "match_status": "ignored",
                        "match_method": "unmapped",
                        "match_reason": "internal_sender",
                        "status": "IGNORED",
                        "dispatch_id": None,
                        "requirement_id": None,
                    }
                },
            )
            count += 1
    return count


def sync_vendor_replies(
    conn: Database,
    *,
    user_email: str,
    user_role: str,
    top: int = 25,
    message_fetcher: Callable[..., list[dict[str, Any]]] | None = None,
    attachment_fetcher: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Sync vendor replies for the authenticated Vendor Manager mailbox."""
    mailbox, _ = validate_sender_and_role(user_email, user_role)
    fetch_msgs = message_fetcher or fetch_graph_inbox_replies
    fetch_atts = attachment_fetcher or fetch_graph_attachments

    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        messages = fetch_msgs(mailbox, top=top)
    except Exception as exc:
        _upsert_sync_state(conn, mailbox=mailbox, last_error=str(exc))
        raise

    ignore_existing_internal_pending_replies(conn)
    imported = 0
    resumes_saved = 0
    skipped = 0

    for msg in messages:
        g_id = str(msg.get("id") or "").strip()
        if not g_id:
            continue
        from_addr = str(((msg.get("from") or {}).get("emailAddress") or {}).get("address") or "").strip()
        if is_internal_sender(from_addr):
            conn["vendor_replies"].update_many(
                {"mailbox": mailbox, "graph_message_id": g_id, "match_status": "pending"},
                {
                    "$set": {
                        "match_status": "ignored",
                        "match_method": "unmapped",
                        "match_reason": "internal_sender",
                        "status": "IGNORED",
                        "dispatch_id": None,
                        "requirement_id": None,
                    }
                },
            )
            skipped += 1
            continue
        exists = conn["vendor_replies"].find_one(
            {"mailbox": mailbox, "graph_message_id": g_id},
            {"id": 1},
        )
        if exists:
            skipped += 1
            continue

        in_reply_to, refs = _extract_headers(msg)
        match = match_reply_to_dispatch(conn, msg, mailbox=mailbox)
        if match["match_status"] != "matched" and match["vendor_id"] is None and match["match_reason"] == "no_matching_dispatch":
            continue

        status = "PARSED" if match["match_status"] == "matched" else "PENDING_MATCH"
        reply_id = next_id(conn, "vendor_replies")
        conn["vendor_replies"].insert_one({
            "id": reply_id,
            "mailbox": mailbox,
            "graph_message_id": g_id,
            "internet_message_id": str(msg.get("internetMessageId") or ""),
            "in_reply_to": in_reply_to,
            "references_json": json.dumps(refs),
            "conversation_id": str(msg.get("conversationId") or ""),
            "from_email": str(((msg.get("from") or {}).get("emailAddress") or {}).get("address") or ""),
            "subject": str(msg.get("subject") or ""),
            "body_preview": str(msg.get("bodyPreview") or ""),
            "body_text": str(((msg.get("body") or {}).get("content") if isinstance(msg.get("body"), dict) else msg.get("body")) or msg.get("bodyPreview") or ""),
            "received_at": str(msg.get("receivedDateTime") or now_iso),
            "dispatch_id": match["dispatch_id"],
            "requirement_id": match["requirement_id"],
            "vendor_id": match["vendor_id"],
            "comm_log_id": match["comm_log_id"],
            "match_status": match["match_status"],
            "match_method": match["match_method"],
            "match_reason": match["match_reason"],
            "attachments_fetched": 0,
            "status": status,
            "created_at": now_iso,
        })
        imported += 1

        if msg.get("hasAttachments"):
            atts = fetch_atts(mailbox, g_id)
            for idx_att, att in enumerate(atts):
                g_att_id = str(att.get("id") or f"att-{idx_att}")
                is_inline = 1 if att.get("isInline") else 0
                ok, reason = validate_attachment(att)
                if not ok:
                    insert_or_ignore(
                        conn["vendor_resume_files"],
                        {
                            "id": next_id(conn, "vendor_resume_files"),
                            "reply_id": reply_id,
                            "graph_attachment_id": g_att_id,
                            "requirement_id": match["requirement_id"],
                            "vendor_id": match["vendor_id"],
                            "original_filename": str(att.get("name") or "attachment"),
                            "stored_path": "",
                            "content_type": str(att.get("contentType") or "application/octet-stream"),
                            "file_size": 0,
                            "is_inline": is_inline,
                            "sha256": None,
                            "scan_status": "not_scanned",
                            "processing_status": "skipped",
                            "retry_count": 0,
                            "parse_status": "skipped",
                            "identity_status": None,
                            "error_reason": reason,
                            "created_at": now_iso,
                        },
                    )
                    continue

                stored = store_attachment_privately(
                    att,
                    requirement_id=match["requirement_id"],
                    vendor_id=match["vendor_id"],
                )
                attachment_id = next_id(conn, "vendor_resume_files")
                conn["vendor_resume_files"].insert_one({
                    "id": attachment_id,
                    "reply_id": reply_id,
                    "graph_attachment_id": g_att_id,
                    "requirement_id": match["requirement_id"],
                    "vendor_id": match["vendor_id"],
                    "original_filename": stored["original_filename"],
                    "stored_path": stored["stored_path"],
                    "content_type": stored["content_type"],
                    "file_size": stored["file_size"],
                    "is_inline": 0,
                    "sha256": stored["sha256"],
                    "scan_status": "clean",
                    "processing_status": "stored",
                    "retry_count": 0,
                    "parse_status": None,
                    "identity_status": None,
                    "error_reason": None,
                    "created_at": now_iso,
                })

                try:
                    parsed = parse_resume_file(
                        Path(stored["stored_path"]),
                        fallback_filename=stored["original_filename"],
                    )
                    conn["vendor_resume_files"].update_one(
                        {"id": attachment_id},
                        {
                            "$set": {
                                "processing_status": "parsed",
                                "parse_status": "parsed",
                                "extracted_fields_json": json.dumps(parsed),
                                "validation_flags_json": "[]",
                                "parser_version": PARSER_VERSION,
                                "parsed_at": now_iso,
                                "extracted_name": parsed["extracted_name"],
                                "extracted_email": parsed["extracted_email"],
                                "extracted_phone": parsed["extracted_phone"],
                                "extracted_skills_json": json.dumps(parsed["extracted_skills"]),
                                "extracted_experience": parsed["extracted_experience"],
                                "raw_text_preview": parsed["raw_text_preview"],
                            }
                        },
                    )
                    if match["requirement_id"]:
                        _upsert_candidate_and_link(
                            conn,
                            requirement_id=match["requirement_id"],
                            attachment_id=attachment_id,
                            dispatch_id=match["dispatch_id"],
                            parsed=parsed,
                            now_iso=now_iso,
                        )
                    resumes_saved += 1
                except Exception as p_exc:
                    conn["vendor_resume_files"].update_one(
                        {"id": attachment_id},
                        {
                            "$set": {
                                "processing_status": "failed",
                                "parse_status": "failed",
                                "error_reason": str(p_exc),
                            }
                        },
                    )

    _upsert_sync_state(conn, mailbox=mailbox, last_successful_sync_at=now_iso, last_error=None)
    return {"imported_replies": imported, "resumes_saved": resumes_saved, "skipped_existing": skipped}
