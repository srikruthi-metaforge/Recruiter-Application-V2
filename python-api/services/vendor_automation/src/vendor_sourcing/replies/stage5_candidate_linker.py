"""Phase 2 Stage 5: Candidate identity resolution, requirement linking, and source recording."""

from __future__ import annotations

import difflib
import json
import re
from datetime import datetime, timezone
from typing import Any

from pymongo import ASCENDING
from pymongo.database import Database
from rapidfuzz import fuzz

from vendor_sourcing.db import next_id, run_in_transaction, strip_id
from vendor_sourcing.replies.final_ats_adapter import (
    compute_jd_snapshot_hash,
    score_with_final_ats,
)


def _coalesce_nonempty(existing: Any, fallback: Any) -> Any:
    """Equivalent to SQL COALESCE(NULLIF(existing, ''), fallback)."""
    if existing is None or existing == "":
        return fallback
    return existing


def _find_matching_internal_submission(
    conn: Database,
    req_id: str,
    *,
    full_name: str,
    email_norm: str,
    phone_e164: str,
    session: Any = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """
    Check metaforge_requirements.payload_json['submissions'] for an internally sourced candidate.
    Returns (submission_dict, match_kind) where match_kind is 'exact' (email/phone) or 'name_only'.
    Name-only matches NEVER decide identity.
    """
    row = conn["metaforge_requirements"].find_one(
        {"job_id": req_id},
        {"payload_json": 1},
        session=session,
    )
    if not row or not row.get("payload_json"):
        return None, None
    try:
        payload = json.loads(row["payload_json"])
    except Exception:
        return None, None
    subs = payload.get("submissions")
    if not isinstance(subs, list):
        return None, None

    target_name = (full_name or "").strip().lower()
    phone_10 = re.sub(r"\D", "", phone_e164 or "")[-10:]
    name_candidate: dict[str, Any] | None = None
    for s in subs:
        if not isinstance(s, dict):
            continue
        s_email = str(s.get("email") or "").strip().lower()
        s_phone = re.sub(r"\D", "", str(s.get("phone") or ""))[-10:]
        s_name = str(s.get("candidate_name") or "").strip().lower()
        if email_norm and s_email and s_email == email_norm:
            return s, "exact"
        if phone_10 and len(phone_10) == 10 and s_phone == phone_10:
            return s, "exact"
        if not name_candidate and target_name and s_name and (s_name == target_name or fuzz.token_sort_ratio(target_name, s_name) >= 92):
            name_candidate = s
    if name_candidate is not None:
        return name_candidate, "name_only"
    return None, None


def _close_name_match(conn: Database, full_name: str, *, exclude_id: int | None = None, session: Any = None) -> int | None:
    target = (full_name or "").strip().lower()
    if len(target) < 4:
        return None
    for r in conn["candidates"].find(
        {"id": {"$exists": True, "$type": "number"}},
        {"id": 1, "full_name": 1},
        session=session,
    ):
        cid = int(r["id"])
        if exclude_id is not None and cid == exclude_id:
            continue
        cand_name = str(r.get("full_name") or "").strip().lower()
        if not cand_name:
            continue
        if cand_name == target or difflib.SequenceMatcher(None, target, cand_name).ratio() >= 0.88:
            return cid
    return None


def link_parsed_resumes(conn: Database) -> dict[str, int]:
    """
    Resolve candidate identity and link parsed resumes to requirements in one transaction per resume.
    Rechecks identity_conflict and identity_incomplete rows on every run.
    """
    rf_rows = list(
        conn["vendor_resume_files"].find(
            {
                "parse_status": "parsed",
                "identity_status": {"$in": [None, "identity_conflict", "identity_incomplete"]},
            }
        ).sort("id", ASCENDING)
    )
    rows: list[dict[str, Any]] = []
    for raw_rf in rf_rows:
        vr = conn["vendor_replies"].find_one({"id": raw_rf.get("reply_id")})
        if not vr:
            continue
        vd = (
            conn["vendor_dispatches"].find_one(
                {"id": vr.get("dispatch_id")},
                {"jd_snapshot_json": 1, "vendor_budget_snapshot": 1},
            )
            if vr.get("dispatch_id") is not None
            else None
        )
        eff_vendor_id = raw_rf.get("vendor_id") if raw_rf.get("vendor_id") is not None else vr.get("vendor_id")
        v = (
            conn["vendors"].find_one({"id": eff_vendor_id}, {"company_name": 1})
            if eff_vendor_id is not None
            else None
        )
        vendor_name = next(
            (x for x in (v.get("company_name") if v else None, vr.get("from_email"), "Vendor") if x is not None),
            "Vendor",
        )
        merged = strip_id(raw_rf) or {}
        merged["reply_req_id"] = vr.get("requirement_id")
        merged["jd_snapshot_json"] = vd.get("jd_snapshot_json") if vd else None
        merged["vendor_budget_snapshot"] = vd.get("vendor_budget_snapshot") if vd else None
        merged["vendor_name"] = vendor_name
        rows.append(merged)

    counts = {"linked": 0, "reused": 0, "created": 0, "identity_conflict": 0, "identity_incomplete": 0}
    now_iso = datetime.now(timezone.utc).isoformat()

    for r in rows:
        rf = dict(r)
        rf_id = int(rf["id"])
        req_id = rf.get("requirement_id") or rf.get("reply_req_id")
        if not req_id:
            continue

        try:
            fields = json.loads(rf.get("extracted_fields_json") or "{}")
        except Exception:
            fields = {}

        full_name = str(fields.get("full_name") or rf.get("extracted_name") or "").strip()
        email = str(fields.get("email") or rf.get("extracted_email") or "").strip()
        email_norm = email.lower() if email else ""
        phone_e164 = str(fields.get("phone_e164") or rf.get("extracted_phone") or "").strip()
        skills = fields.get("skills") or []
        exp_years = fields.get("total_experience_years")
        location = str(fields.get("location") or "").strip() or None
        current_company = str(fields.get("current_company") or "").strip() or None
        education = str(fields.get("education") or "").strip() or None
        curr_ctc = str(fields.get("current_ctc_lpa") or fields.get("current_ctc_raw") or "").strip() or None
        exp_ctc = str(fields.get("expected_ctc_lpa") or fields.get("expected_ctc_raw") or "").strip() or None
        ctc_curr = str(fields.get("ctc_currency") or "INR").strip() or "INR"
        ctc_per = str(fields.get("ctc_period") or "").strip().lower() or None
        _ctc_text = " ".join(str(fields.get(k) or "") for k in ("current_ctc_raw", "expected_ctc_raw")).lower()
        if fields.get("current_ctc_lpa") or fields.get("expected_ctc_lpa") or re.search(
            r"lpa|lakh|lac|per\s*annum|p\.?\s*a\b|annual|yearly", _ctc_text
        ):
            ctc_per = "annual"  # LPA / lakhs / per annum are yearly figures
        elif not ctc_per:
            ctc_per = "monthly"  # unchanged old default when the vendor gave no unit at all
        notice_days = fields.get("notice_period_days")

        if not full_name or (not email_norm and not phone_e164):
            conn["vendor_resume_files"].update_one(
                {"id": rf_id},
                {"$set": {"identity_status": "identity_incomplete"}},
            )
            counts["identity_incomplete"] += 1
            continue

        by_email = (
            conn["candidates"].find_one({"email_normalized": email_norm})
            if email_norm
            else None
        )
        by_phone = (
            conn["candidates"].find_one({"phone_e164": phone_e164})
            if phone_e164
            else None
        )

        # Conflict checks
        conflict = False
        if by_email and by_phone and int(by_email["id"]) != int(by_phone["id"]):
            conflict = True
        elif by_email and phone_e164 and by_email.get("phone_e164") and str(by_email["phone_e164"]) != phone_e164:
            conflict = True
        elif by_phone and email_norm and by_phone.get("email_normalized") and str(by_phone["email_normalized"]) != email_norm:
            conflict = True

        if conflict:
            conn["vendor_resume_files"].update_one(
                {"id": rf_id},
                {"$set": {"identity_status": "identity_conflict"}},
            )
            counts["identity_conflict"] += 1
            continue

        existing_cand = strip_id(by_email or by_phone) if (by_email or by_phone) else None

        def _link_one(session: Any) -> str:
            dup_status = "none"
            possible_dup_id: int | None = None
            outcome = "created"

            if existing_cand:
                cand_id = int(existing_cand["id"])
                # Never overwrite existing non-empty candidate details; fill only empty fields
                conn["candidates"].update_one(
                    {"id": cand_id},
                    {
                        "$set": {
                            "email": _coalesce_nonempty(existing_cand.get("email"), email or None),
                            "email_normalized": _coalesce_nonempty(existing_cand.get("email_normalized"), email_norm or None),
                            "phone": _coalesce_nonempty(existing_cand.get("phone"), phone_e164 or None),
                            "phone_e164": _coalesce_nonempty(existing_cand.get("phone_e164"), phone_e164 or None),
                            "skills": _coalesce_nonempty(existing_cand.get("skills"), json.dumps(skills) if skills else None),
                            "total_experience_years": (
                                existing_cand.get("total_experience_years")
                                if existing_cand.get("total_experience_years") is not None
                                else exp_years
                            ),
                            "location": _coalesce_nonempty(existing_cand.get("location"), location),
                            "current_company": _coalesce_nonempty(existing_cand.get("current_company"), current_company),
                            "education": _coalesce_nonempty(existing_cand.get("education"), education),
                            "updated_at": now_iso,
                        }
                    },
                    session=session,
                )
                outcome = "reused"
            else:
                fuzzy_id = _close_name_match(conn, full_name, session=session)
                if fuzzy_id is not None:
                    dup_status = "possible_duplicate"
                    possible_dup_id = fuzzy_id
                cand_id = next_id(conn, "candidates", session=session)
                conn["candidates"].insert_one(
                    {
                        "id": cand_id,
                        "full_name": full_name,
                        "email": email or None,
                        "phone": phone_e164 or None,
                        "email_normalized": email_norm or None,
                        "phone_e164": phone_e164 or None,
                        "skills": json.dumps(skills),
                        "total_experience_years": exp_years,
                        "location": location,
                        "current_company": current_company,
                        "education": education,
                        "created_at": now_iso,
                        "updated_at": now_iso,
                    },
                    session=session,
                )

            vendor_name = str(rf.get("vendor_name") or "Vendor").strip()
            rc_row = conn["requirement_candidates"].find_one(
                {"requirement_id": req_id, "candidate_id": cand_id},
                {"id": 1, "review_status": 1, "vendor_note": 1},
                session=session,
            )
            source_note: str | None = None
            if rc_row:
                rc_id = int(rc_row["id"])
                note_text = f"Also sent by {vendor_name}"
                existing_note = str(rc_row.get("vendor_note") or "").strip()
                if note_text not in existing_note:
                    new_note = f"{existing_note}; {note_text}".strip("; ")
                    conn["requirement_candidates"].update_one(
                        {"id": rc_id},
                        {"$set": {"vendor_note": new_note, "updated_at": now_iso}},
                        session=session,
                    )
                source_note = note_text
            else:
                internal_sub, internal_match_kind = _find_matching_internal_submission(
                    conn,
                    req_id,
                    full_name=full_name,
                    email_norm=email_norm,
                    phone_e164=phone_e164,
                    session=session,
                )
                rc_id = next_id(conn, "requirement_candidates", session=session)
                if internal_sub and internal_match_kind == "exact":
                    sub_by = str(internal_sub.get("submitted_by") or "Recruiter").strip()
                    note_text = f"Also sent by {vendor_name}"
                    conn["requirement_candidates"].insert_one(
                        {
                            "id": rc_id,
                            "requirement_id": req_id,
                            "candidate_id": cand_id,
                            "review_status": "submitted",
                            "duplicate_status": dup_status,
                            "possible_duplicate_of_candidate_id": possible_dup_id,
                            "relevant_experience_years": fields.get("relevant_experience_years") or exp_years,
                            "current_ctc": curr_ctc,
                            "expected_ctc": exp_ctc,
                            "ctc_currency": ctc_curr,
                            "ctc_period": ctc_per,
                            "notice_period_days": notice_days,
                            "reviewed_by_user_id": None,
                            "reviewed_at": None,
                            "rejection_reason": None,
                            "candidate_submission_id": None,
                            "source_type": "internal",
                            "source_label": f"Internal ({sub_by})",
                            "vendor_note": note_text,
                            "submission_id": str(internal_sub.get("id") or ""),
                            "created_by_user_id": None,
                            "created_at": now_iso,
                            "updated_at": now_iso,
                        },
                        session=session,
                    )
                    source_note = note_text
                else:
                    eff_dup_status = dup_status
                    eff_vendor_note: str | None = None
                    if internal_sub and internal_match_kind == "name_only":
                        eff_dup_status = "possible_duplicate"
                        sub_id_ref = str(internal_sub.get("id") or "").strip()
                        sub_name_ref = str(internal_sub.get("candidate_name") or "").strip()
                        eff_vendor_note = f"Possible duplicate of internal submission {sub_id_ref} ({sub_name_ref})"
                    conn["requirement_candidates"].insert_one(
                        {
                            "id": rc_id,
                            "requirement_id": req_id,
                            "candidate_id": cand_id,
                            "review_status": "pending_confirmation",
                            "duplicate_status": eff_dup_status,
                            "possible_duplicate_of_candidate_id": possible_dup_id,
                            "relevant_experience_years": fields.get("relevant_experience_years") or exp_years,
                            "current_ctc": curr_ctc,
                            "expected_ctc": exp_ctc,
                            "ctc_currency": ctc_curr,
                            "ctc_period": ctc_per,
                            "notice_period_days": notice_days,
                            "reviewed_by_user_id": None,
                            "reviewed_at": None,
                            "rejection_reason": None,
                            "candidate_submission_id": None,
                            "source_type": "vendor",
                            "source_label": vendor_name,
                            "vendor_note": eff_vendor_note,
                            "submission_id": None,
                            "created_by_user_id": None,
                            "created_at": now_iso,
                            "updated_at": now_iso,
                        },
                        session=session,
                    )

            jd_hash = compute_jd_snapshot_hash(rf.get("jd_snapshot_json"))
            existing_src = conn["requirement_candidate_sources"].find_one(
                {"requirement_candidate_id": rc_id, "attachment_id": rf_id},
                {"id": 1, "jd_snapshot_hash": 1, "jd_match_score": 1},
                session=session,
            )
            if existing_src and existing_src.get("jd_snapshot_hash") == jd_hash and existing_src.get("jd_match_score") is not None:
                pass
            else:
                match_res = score_with_final_ats(
                    conn=conn,
                    requirement_id=req_id,
                    jd_snapshot=rf.get("jd_snapshot_json"),
                    resume_file_doc=rf,
                )
                if existing_src:
                    update_fields: dict[str, Any] = {
                        "jd_match_score": match_res["jd_match_score"],
                        "match_details_json": json.dumps(match_res),
                        "jd_snapshot_hash": jd_hash,
                    }
                    if source_note is not None:
                        update_fields["source_note"] = source_note
                    conn["requirement_candidate_sources"].update_one(
                        {"id": existing_src["id"]},
                        {"$set": update_fields},
                        session=session,
                    )
                else:
                    conn["requirement_candidate_sources"].insert_one(
                        {
                            "id": next_id(conn, "requirement_candidate_sources", session=session),
                            "requirement_candidate_id": rc_id,
                            "attachment_id": rf_id,
                            "created_at": now_iso,
                            "jd_match_score": match_res["jd_match_score"],
                            "match_details_json": json.dumps(match_res),
                            "source_note": source_note,
                            "jd_snapshot_hash": jd_hash,
                        },
                        session=session,
                    )
            conn["vendor_resume_files"].update_one(
                {"id": rf_id},
                {"$set": {"identity_status": "resolved"}},
                session=session,
            )
            return outcome

        outcome = run_in_transaction(conn, _link_one)
        counts[outcome] += 1
        counts["linked"] += 1

    return counts
