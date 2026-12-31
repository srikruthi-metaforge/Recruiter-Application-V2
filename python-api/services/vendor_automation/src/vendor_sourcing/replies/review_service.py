"""Part 5 & 6: Recruiter review actions, audit logging, manual entry, and submission lifecycle gate."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database

from vendor_sourcing.db import insert_or_ignore, next_id, strip_id
from vendor_sourcing.replies.jd_matcher import compute_jd_snapshot_hash, score_resume_against_jd
from vendor_sourcing.replies.stage4_resume_parser import normalize_indian_phone

ALLOWED_REVIEW_ROLES: frozenset[str] = frozenset({
    "recruiter",
    "lead",
    "vendor_manager",
    "admin",
    "superadmin",
})


def _format_outlook_dt(iso_str: str | None) -> str:
    if not iso_str:
        return "—"
    try:
        s = str(iso_str).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%b %d, %Y, %I:%M %p").replace(" 0", " ")
    except Exception:
        return str(iso_str)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _log_audit(
    conn: Database,
    *,
    requirement_id: str,
    action: str,
    actor_email: str,
    actor_role: str,
    rc_id: int | None = None,
    candidate_id: int | None = None,
    attachment_id: int | None = None,
    changes: dict[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    conn["candidate_audit_logs"].insert_one({
        "id": next_id(conn, "candidate_audit_logs"),
        "requirement_id": requirement_id,
        "requirement_candidate_id": rc_id,
        "candidate_id": candidate_id,
        "attachment_id": attachment_id,
        "action": action,
        "actor_email": actor_email or actor_role or "user",
        "actor_role": actor_role,
        "changes_json": json.dumps(changes or {}),
        "reason": reason,
        "created_at": _now_iso(),
    })


def _coalesce_vendor_name(vendor_doc: dict[str, Any] | None, reply_doc: dict[str, Any]) -> str:
    return next(
        (
            x
            for x in (
                vendor_doc.get("company_name") if vendor_doc else None,
                reply_doc.get("from_email"),
                "Vendor",
            )
            if x is not None
        ),
        "Vendor",
    )


def list_requirement_review_candidates(conn: Database, job_id: str) -> dict[str, Any]:
    """Return unified internal + vendor candidates and unparsed (failed/not_resume) resumes for a requirement."""
    rc_docs = list(
        conn["requirement_candidates"].find({"requirement_id": job_id}).sort(
            [("created_at", DESCENDING), ("id", DESCENDING)]
        )
    )
    rc_rows: list[dict[str, Any]] = []
    for rc in rc_docs:
        cand = conn["candidates"].find_one(
            {"id": rc.get("candidate_id")},
            {
                "full_name": 1,
                "email": 1,
                "phone": 1,
                "phone_e164": 1,
                "skills": 1,
                "total_experience_years": 1,
                "location": 1,
                "current_company": 1,
                "education": 1,
            },
        )
        if not cand:
            continue
        merged = strip_id(rc) or {}
        for k in (
            "full_name",
            "email",
            "phone",
            "phone_e164",
            "skills",
            "total_experience_years",
            "location",
            "current_company",
            "education",
        ):
            merged[k] = cand.get(k)
        rc_rows.append(merged)

    items: list[dict[str, Any]] = []
    seen_sub_ids: set[str] = set()
    for r in rc_rows:
        item = dict(r)
        if item.get("submission_id"):
            seen_sub_ids.add(str(item["submission_id"]))
        try:
            item["skills_list"] = json.loads(item.get("skills") or "[]")
        except Exception:
            item["skills_list"] = [s.strip() for s in str(item.get("skills") or "").split(",") if s.strip()]

        src_docs = list(
            conn["requirement_candidate_sources"].find(
                {"requirement_candidate_id": item["id"]}
            ).sort("id", ASCENDING)
        )
        src_rows: list[dict[str, Any]] = []
        for rcs in src_docs:
            rf = conn["vendor_resume_files"].find_one({"id": rcs.get("attachment_id")})
            if not rf:
                continue
            vr = conn["vendor_replies"].find_one({"id": rf.get("reply_id")})
            if not vr:
                continue
            eff_vid = rf.get("vendor_id") if rf.get("vendor_id") is not None else vr.get("vendor_id")
            v = conn["vendors"].find_one({"id": eff_vid}, {"company_name": 1}) if eff_vid is not None else None
            sd = strip_id(rcs) or {}
            sd.update({
                "original_filename": rf.get("original_filename"),
                "validation_flags_json": rf.get("validation_flags_json"),
                "missing_fields_json": rf.get("missing_fields_json"),
                "completeness_score": rf.get("completeness_score"),
                "email_body_values_json": rf.get("email_body_values_json"),
                "extracted_fields_json": rf.get("extracted_fields_json"),
                "raw_text_preview": rf.get("raw_text_preview"),
                "identity_status": rf.get("identity_status"),
                "reply_received_at": vr.get("received_at"),
                "vendor_name": _coalesce_vendor_name(v, vr),
            })
            src_rows.append(sd)

        sources = []
        best_score = None
        match_details: dict[str, Any] = {}
        flags: list[str] = []
        missing_fields: list[str] = []
        completeness_score = None
        email_body_values: dict[str, Any] = {}
        extracted_fields: dict[str, Any] = {}
        raw_preview: str = ""
        reply_received_at: str | None = None
        for sr in src_rows:
            sd = dict(sr)
            if not raw_preview and sd.get("raw_text_preview"):
                raw_preview = str(sd["raw_text_preview"])
            if not reply_received_at and sd.get("reply_received_at"):
                reply_received_at = str(sd["reply_received_at"])
            if sd.get("jd_match_score") is not None and (best_score is None or float(sd["jd_match_score"]) > best_score):
                best_score = float(sd["jd_match_score"])
                try:
                    match_details = json.loads(sd.get("match_details_json") or "{}")
                except Exception:
                    match_details = {}
            try:
                flags.extend(json.loads(sd.get("validation_flags_json") or "[]"))
            except Exception:
                pass
            try:
                if not missing_fields:
                    missing_fields = json.loads(sd.get("missing_fields_json") or "[]")
            except Exception:
                pass
            if completeness_score is None and sd.get("completeness_score") is not None:
                completeness_score = sd.get("completeness_score")
            if not email_body_values:
                try:
                    email_body_values = json.loads(sd.get("email_body_values_json") or "{}")
                except Exception:
                    pass
            if not extracted_fields:
                try:
                    extracted_fields = json.loads(sd.get("extracted_fields_json") or "{}")
                except Exception:
                    pass
            sources.append({
                "attachment_id": sd["attachment_id"],
                "original_filename": sd["original_filename"],
                "vendor_name": sd["vendor_name"],
                "jd_match_score": sd["jd_match_score"],
                "source_note": sd.get("source_note"),
                "download_url": f"/vendor-resumes/{sd['attachment_id']}/download",
            })

        if item.get("duplicate_status") == "possible_duplicate" and item.get("possible_duplicate_of_candidate_id"):
            flags.append("possible_duplicate")
            dup_row = conn["candidates"].find_one(
                {"id": item["possible_duplicate_of_candidate_id"]},
                {
                    "id": 1,
                    "full_name": 1,
                    "email": 1,
                    "phone": 1,
                    "total_experience_years": 1,
                    "location": 1,
                    "current_company": 1,
                },
            )
            item["possible_duplicate_candidate"] = strip_id(dup_row) if dup_row else None
        else:
            item["possible_duplicate_candidate"] = None

        audits = [
            strip_id(a)
            for a in conn["candidate_audit_logs"].find(
                {"requirement_candidate_id": item["id"]}
            ).sort("id", DESCENDING).limit(20)
        ]

        item["sources"] = sources
        item["received_at"] = reply_received_at
        item["received_display"] = _format_outlook_dt(reply_received_at)
        item["jd_match_score"] = best_score
        item["match_details"] = match_details
        item["flags"] = list(dict.fromkeys(flags))
        item["missing_fields"] = missing_fields
        item["completeness_score"] = completeness_score
        item["email_body_values"] = email_body_values
        item["resume_values"] = {
            "resume_current_ctc_raw": extracted_fields.get("resume_current_ctc_raw"),
            "resume_expected_ctc_raw": extracted_fields.get("resume_expected_ctc_raw"),
            "resume_notice_period_days": extracted_fields.get("resume_notice_period_days"),
        }
        item["current_designation"] = extracted_fields.get("current_designation") or "Not provided"
        item["primary_skill"] = item["skills_list"][0] if item["skills_list"] else "Not provided"
        item["profile_date"] = str(item.get("created_at") or "")[:10] or "—"
        item["notes"] = extracted_fields.get("summary") or raw_preview or "No candidate notes extracted."
        item["audits"] = audits
        items.append(item)

    # Also include internal submissions from metaforge_requirements.payload_json['submissions']
    req_row = conn["metaforge_requirements"].find_one({"job_id": job_id}, {"payload_json": 1})
    if req_row and req_row.get("payload_json"):
        try:
            subs = json.loads(req_row["payload_json"]).get("submissions") or []
        except Exception:
            subs = []
        for s in subs:
            if not isinstance(s, dict):
                continue
            sid = str(s.get("id") or "")
            if sid and sid in seen_sub_ids:
                continue
            items.append({
                "id": None,
                "requirement_id": job_id,
                "candidate_id": None,
                "full_name": s.get("candidate_name") or "Candidate",
                "source_type": "internal",
                "source_label": f"Internal ({s.get('submitted_by') or 'Recruiter'})",
                "review_status": "submitted",
                "submission_id": sid,
                "jd_match_score": None,
                "match_details": {},
                "flags": [],
                "sources": [],
                "audits": [],
            })

    # Failed / not_resume / identity_incomplete files stay visible with download link, reason, and manual entry option
    unparsed_candidates = list(
        conn["vendor_resume_files"].find(
            {
                "$or": [
                    {"parse_status": {"$in": ["failed", "not_resume"]}},
                    {"identity_status": "identity_incomplete"},
                ],
                "identity_status": {"$ne": "resolved"},
            },
            {
                "id": 1,
                "reply_id": 1,
                "requirement_id": 1,
                "vendor_id": 1,
                "original_filename": 1,
                "parse_status": 1,
                "error_reason": 1,
                "parsed_at": 1,
            },
        ).sort("id", DESCENDING)
    )
    unparsed: list[dict[str, Any]] = []
    for rf in unparsed_candidates:
        vr = conn["vendor_replies"].find_one({"id": rf.get("reply_id")})
        if not vr:
            continue
        eff_req = rf.get("requirement_id") if rf.get("requirement_id") is not None else vr.get("requirement_id")
        if eff_req != job_id:
            continue
        eff_vid = rf.get("vendor_id") if rf.get("vendor_id") is not None else vr.get("vendor_id")
        v = conn["vendors"].find_one({"id": eff_vid}, {"company_name": 1}) if eff_vid is not None else None
        unparsed.append({
            "id": rf["id"],
            "original_filename": rf.get("original_filename"),
            "parse_status": rf.get("parse_status"),
            "error_reason": rf.get("error_reason"),
            "parsed_at": rf.get("parsed_at"),
            "vendor_name": _coalesce_vendor_name(v, vr),
            "download_url": f"/vendor-resumes/{rf['id']}/download",
        })
    return {"candidates": items, "unparsed_resumes": unparsed}


def edit_requirement_candidate(
    conn: Database,
    rc_id: int,
    updates: dict[str, Any],
    *,
    actor_email: str,
    actor_role: str,
) -> dict[str, Any]:
    rc_row = conn["requirement_candidates"].find_one({"id": rc_id})
    if not rc_row:
        raise LookupError("Requirement candidate not found")
    cand_row = conn["candidates"].find_one(
        {"id": rc_row.get("candidate_id")},
        {
            "full_name": 1,
            "email": 1,
            "phone": 1,
            "skills": 1,
            "total_experience_years": 1,
            "location": 1,
            "current_company": 1,
            "education": 1,
        },
    )
    if not cand_row:
        raise LookupError("Requirement candidate not found")
    cur = strip_id(rc_row) or {}
    for k in (
        "full_name",
        "email",
        "phone",
        "skills",
        "total_experience_years",
        "location",
        "current_company",
        "education",
    ):
        cur[k] = cand_row.get(k)
    changes: dict[str, dict[str, Any]] = {}

    cand_fields = ("full_name", "email", "phone", "location", "current_company", "education")
    cand_updates: dict[str, Any] = {}
    for f in cand_fields:
        if f in updates:
            new_val = str(updates[f] or "").strip() or None
            old_val = cur.get(f)
            if new_val != old_val:
                changes[f] = {"old": old_val, "new": new_val}
                cand_updates[f] = new_val
    if "email" in cand_updates:
        cand_updates["email_normalized"] = cand_updates["email"].lower() if cand_updates["email"] else None
    if "phone" in cand_updates:
        p_e164, _ = normalize_indian_phone(cand_updates["phone"])
        cand_updates["phone_e164"] = p_e164
    if "skills" in updates:
        raw_skills = updates["skills"]
        new_skills = (
            [s.strip() for s in raw_skills if str(s).strip()]
            if isinstance(raw_skills, list)
            else [s.strip() for s in str(raw_skills or "").split(",") if s.strip()]
        )
        new_json = json.dumps(new_skills)
        if new_json != (cur.get("skills") or "[]"):
            changes["skills"] = {"old": cur.get("skills"), "new": new_json}
            cand_updates["skills"] = new_json
    if "total_experience_years" in updates:
        new_exp = float(updates["total_experience_years"]) if updates["total_experience_years"] not in (None, "") else None
        if new_exp != cur.get("total_experience_years"):
            changes["total_experience_years"] = {"old": cur.get("total_experience_years"), "new": new_exp}
            cand_updates["total_experience_years"] = new_exp

    rc_updates: dict[str, Any] = {}
    for f in ("current_ctc", "expected_ctc"):
        if f in updates:
            nv = str(updates[f] or "").strip() or None
            if nv != cur.get(f):
                changes[f] = {"old": cur.get(f), "new": nv}
                rc_updates[f] = nv
    if "notice_period_days" in updates:
        nv = int(updates["notice_period_days"]) if updates["notice_period_days"] not in (None, "") else None
        if nv != cur.get("notice_period_days"):
            changes["notice_period_days"] = {"old": cur.get("notice_period_days"), "new": nv}
            rc_updates["notice_period_days"] = nv
    if "relevant_experience_years" in updates:
        nv = float(updates["relevant_experience_years"]) if updates["relevant_experience_years"] not in (None, "") else None
        if nv != cur.get("relevant_experience_years"):
            changes["relevant_experience_years"] = {"old": cur.get("relevant_experience_years"), "new": nv}
            rc_updates["relevant_experience_years"] = nv

    now_iso = _now_iso()
    if cand_updates:
        cand_updates["updated_at"] = now_iso
        conn["candidates"].update_one({"id": cur["candidate_id"]}, {"$set": cand_updates})
    if rc_updates:
        rc_updates["updated_at"] = now_iso
        conn["requirement_candidates"].update_one({"id": rc_id}, {"$set": rc_updates})

    _log_audit(
        conn,
        requirement_id=cur["requirement_id"],
        rc_id=rc_id,
        candidate_id=int(cur["candidate_id"]),
        action="edit",
        actor_email=actor_email,
        actor_role=actor_role,
        changes=changes,
    )
    return {"ok": True, "changes": changes}


def confirm_requirement_candidate(
    conn: Database,
    rc_id: int,
    *,
    actor_email: str,
    actor_role: str,
) -> dict[str, Any]:
    row = conn["requirement_candidates"].find_one({"id": rc_id})
    if not row:
        raise LookupError("Requirement candidate not found")
    cur = strip_id(row) or {}
    if cur.get("review_status") == "merged" or cur.get("duplicate_status") == "merged":
        raise ValueError("Merged candidate record cannot be confirmed.")
    now_iso = _now_iso()
    conn["requirement_candidates"].update_one(
        {"id": rc_id},
        {
            "$set": {
                "review_status": "confirmed",
                "reviewed_by_user_id": actor_email or actor_role,
                "reviewed_at": now_iso,
                "updated_at": now_iso,
            }
        },
    )
    _log_audit(
        conn,
        requirement_id=cur["requirement_id"],
        rc_id=rc_id,
        candidate_id=int(cur["candidate_id"]),
        action="confirm",
        actor_email=actor_email,
        actor_role=actor_role,
        changes={"review_status": {"old": cur["review_status"], "new": "confirmed"}},
    )
    return {"ok": True, "review_status": "confirmed", "reviewed_by_user_id": actor_email or actor_role, "reviewed_at": now_iso}


def reject_requirement_candidate(
    conn: Database,
    rc_id: int,
    *,
    reason: str,
    actor_email: str,
    actor_role: str,
) -> dict[str, Any]:
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValueError("Rejection reason is required")
    row = conn["requirement_candidates"].find_one({"id": rc_id})
    if not row:
        raise LookupError("Requirement candidate not found")
    cur = strip_id(row) or {}
    if cur.get("review_status") == "merged" or cur.get("duplicate_status") == "merged":
        raise ValueError("Merged candidate record cannot be confirmed.")
    now_iso = _now_iso()
    conn["requirement_candidates"].update_one(
        {"id": rc_id},
        {
            "$set": {
                "review_status": "rejected",
                "rejection_reason": clean_reason,
                "reviewed_by_user_id": actor_email or actor_role,
                "reviewed_at": now_iso,
                "updated_at": now_iso,
            }
        },
    )
    _log_audit(
        conn,
        requirement_id=cur["requirement_id"],
        rc_id=rc_id,
        candidate_id=int(cur["candidate_id"]),
        action="reject",
        actor_email=actor_email,
        actor_role=actor_role,
        changes={"review_status": {"old": cur["review_status"], "new": "rejected"}},
        reason=clean_reason,
    )
    return {"ok": True, "review_status": "rejected", "rejection_reason": clean_reason, "reviewed_by_user_id": actor_email or actor_role, "reviewed_at": now_iso}


def resolve_duplicate_decision(
    conn: Database,
    rc_id: int,
    *,
    decision: str,
    actor_email: str,
    actor_role: str,
) -> dict[str, Any]:
    row = conn["requirement_candidates"].find_one({"id": rc_id})
    if not row:
        raise LookupError("Requirement candidate not found")
    cur = strip_id(row) or {}
    if cur.get("review_status") == "merged" or cur.get("duplicate_status") == "merged":
        raise ValueError("Merged candidate record cannot be confirmed.")
    now_iso = _now_iso()
    if decision == "different":
        conn["requirement_candidates"].update_one(
            {"id": rc_id},
            {
                "$set": {
                    "duplicate_status": "not_duplicate",
                    "possible_duplicate_of_candidate_id": None,
                    "updated_at": now_iso,
                }
            },
        )
        _log_audit(
            conn,
            requirement_id=cur["requirement_id"],
            rc_id=rc_id,
            candidate_id=int(cur["candidate_id"]),
            action="duplicate_different",
            actor_email=actor_email,
            actor_role=actor_role,
        )
        return {"ok": True, "duplicate_status": "not_duplicate"}

    if decision == "merge":
        target_cid = cur.get("possible_duplicate_of_candidate_id")
        if not target_cid:
            raise ValueError("No possible duplicate candidate linked")
        existing_target_rc = conn["requirement_candidates"].find_one(
            {"requirement_id": cur["requirement_id"], "candidate_id": target_cid},
            {"id": 1},
        )
        if existing_target_rc:
            target_rc_id = int(existing_target_rc["id"])
            for src in conn["requirement_candidate_sources"].find({"requirement_candidate_id": rc_id}):
                insert_or_ignore(
                    conn["requirement_candidate_sources"],
                    {
                        "id": next_id(conn, "requirement_candidate_sources"),
                        "requirement_candidate_id": target_rc_id,
                        "attachment_id": src.get("attachment_id"),
                        "created_at": src.get("created_at"),
                        "jd_match_score": src.get("jd_match_score"),
                        "match_details_json": src.get("match_details_json"),
                        "source_note": src.get("source_note"),
                        "jd_snapshot_hash": src.get("jd_snapshot_hash"),
                    },
                )
            conn["requirement_candidates"].update_one(
                {"id": rc_id},
                {"$set": {"review_status": "merged", "duplicate_status": "merged", "updated_at": now_iso}},
            )
        else:
            # No row for the existing candidate on this requirement yet: this row becomes that row. It stays a
            # live record (status 'none'); marking it 'merged' would block it from review and submission forever.
            conn["requirement_candidates"].update_one(
                {"id": rc_id},
                {
                    "$set": {
                        "candidate_id": target_cid,
                        "duplicate_status": "none",
                        "possible_duplicate_of_candidate_id": None,
                        "updated_at": now_iso,
                    }
                },
            )
        _log_audit(
            conn,
            requirement_id=cur["requirement_id"],
            rc_id=rc_id,
            candidate_id=int(target_cid),
            action="duplicate_merge",
            actor_email=actor_email,
            actor_role=actor_role,
            changes={"merged_from_candidate_id": cur["candidate_id"], "into_candidate_id": target_cid},
        )
        return {"ok": True, "duplicate_status": "merged" if existing_target_rc else "none", "candidate_id": target_cid}

    raise ValueError("decision must be 'merge' or 'different'")


def manual_entry_for_failed_resume(
    conn: Database,
    resume_id: int,
    fields: dict[str, Any],
    *,
    actor_email: str,
    actor_role: str,
) -> dict[str, Any]:
    raw_rf = conn["vendor_resume_files"].find_one({"id": resume_id})
    if not raw_rf:
        raise LookupError("Resume file not found")
    vr = conn["vendor_replies"].find_one({"id": raw_rf.get("reply_id")})
    if not vr:
        raise LookupError("Resume file not found")
    vd = (
        conn["vendor_dispatches"].find_one(
            {"id": vr.get("dispatch_id")},
            {"jd_snapshot_json": 1, "vendor_budget_snapshot": 1},
        )
        if vr.get("dispatch_id") is not None
        else None
    )
    eff_vid = raw_rf.get("vendor_id") if raw_rf.get("vendor_id") is not None else vr.get("vendor_id")
    v = conn["vendors"].find_one({"id": eff_vid}, {"company_name": 1}) if eff_vid is not None else None
    rf = strip_id(raw_rf) or {}
    rf["reply_req_id"] = vr.get("requirement_id")
    rf["jd_snapshot_json"] = vd.get("jd_snapshot_json") if vd else None
    rf["vendor_budget_snapshot"] = vd.get("vendor_budget_snapshot") if vd else None
    rf["vendor_name"] = _coalesce_vendor_name(v, vr)
    req_id = rf.get("requirement_id") or rf.get("reply_req_id")
    if not req_id:
        raise ValueError("Resume is not linked to a requirement")

    full_name = str(fields.get("full_name") or "").strip()
    if not full_name:
        raise ValueError("Full name is required")
    email = str(fields.get("email") or "").strip() or None
    email_norm = email.lower() if email else None
    phone_raw = str(fields.get("phone") or "").strip() or None
    phone_e164, _ = normalize_indian_phone(phone_raw)
    skills = [s.strip() for s in str(fields.get("skills") or "").split(",") if s.strip()]
    exp_years = float(fields["total_experience_years"]) if fields.get("total_experience_years") not in (None, "") else None
    location = str(fields.get("location") or "").strip() or None
    current_company = str(fields.get("current_company") or "").strip() or None
    education = str(fields.get("education") or "").strip() or None
    curr_ctc = str(fields.get("current_ctc") or "").strip() or None
    exp_ctc = str(fields.get("expected_ctc") or "").strip() or None
    notice_days = int(fields["notice_period_days"]) if fields.get("notice_period_days") not in (None, "") else None

    now_iso = _now_iso()
    cand_row = None
    if email_norm:
        cand_row = conn["candidates"].find_one({"email_normalized": email_norm}, {"id": 1})
    if not cand_row and phone_e164:
        cand_row = conn["candidates"].find_one({"phone_e164": phone_e164}, {"id": 1})

    if cand_row:
        cand_id = int(cand_row["id"])
    else:
        cand_id = next_id(conn, "candidates")
        conn["candidates"].insert_one({
            "id": cand_id,
            "full_name": full_name,
            "email": email,
            "phone": phone_raw,
            "email_normalized": email_norm,
            "phone_e164": phone_e164,
            "skills": json.dumps(skills),
            "total_experience_years": exp_years,
            "location": location,
            "current_company": current_company,
            "education": education,
            "created_at": now_iso,
            "updated_at": now_iso,
        })

    rc_row = conn["requirement_candidates"].find_one(
        {"requirement_id": req_id, "candidate_id": cand_id},
        {"id": 1},
    )
    if rc_row:
        rc_id = int(rc_row["id"])
    else:
        rc_id = next_id(conn, "requirement_candidates")
        conn["requirement_candidates"].insert_one({
            "id": rc_id,
            "requirement_id": req_id,
            "candidate_id": cand_id,
            "review_status": "pending_confirmation",
            "duplicate_status": "none",
            "possible_duplicate_of_candidate_id": None,
            "relevant_experience_years": exp_years,
            "current_ctc": curr_ctc,
            "expected_ctc": exp_ctc,
            "ctc_currency": None,
            "ctc_period": None,
            "notice_period_days": notice_days,
            "reviewed_by_user_id": None,
            "reviewed_at": None,
            "rejection_reason": None,
            "candidate_submission_id": None,
            "source_type": "vendor",
            "source_label": rf["vendor_name"],
            "vendor_note": None,
            "submission_id": None,
            "created_by_user_id": actor_email or actor_role,
            "created_at": now_iso,
            "updated_at": now_iso,
        })

    match_res = score_resume_against_jd(
        resume_fields={"skills": skills, "total_experience_years": exp_years, "location": location, "notice_period_days": notice_days},
        jd_snapshot=rf.get("jd_snapshot_json"),
        vendor_budget_snapshot=rf.get("vendor_budget_snapshot"),
    )
    insert_or_ignore(
        conn["requirement_candidate_sources"],
        {
            "id": next_id(conn, "requirement_candidate_sources"),
            "requirement_candidate_id": rc_id,
            "attachment_id": resume_id,
            "created_at": now_iso,
            "jd_match_score": match_res["jd_match_score"],
            "match_details_json": json.dumps(match_res),
            "source_note": None,
            "jd_snapshot_hash": compute_jd_snapshot_hash(rf.get("jd_snapshot_json")),
        },
    )
    conn["vendor_resume_files"].update_one(
        {"id": resume_id},
        {"$set": {"identity_status": "resolved", "extracted_name": full_name}},
    )
    _log_audit(
        conn,
        requirement_id=req_id,
        rc_id=rc_id,
        candidate_id=cand_id,
        attachment_id=resume_id,
        action="manual_entry",
        actor_email=actor_email,
        actor_role=actor_role,
        changes={"full_name": full_name},
    )
    return {"ok": True, "requirement_candidate_id": rc_id, "candidate_id": cand_id}


def validate_vendor_candidate_for_submission(
    conn: Database,
    job_id: str,
    *,
    rc_id: int | None = None,
    candidate_name: str | None = None,
    email: str | None = None,
    phone: str | None = None,
) -> dict[str, Any] | None:
    """
    Part 6 server-side rule:
    A vendor-sourced candidate can enter submission ONLY if review_status == 'confirmed'
    and there are no unresolved duplicate/identity conflicts.
    Checks rc_id, email, phone, and candidate_name so manual entry cannot bypass the gate.
    Returns the requirement_candidates row dict if vendor-sourced, else None (internal candidate).
    """
    row = None
    if rc_id is not None:
        row = conn["requirement_candidates"].find_one({"id": rc_id, "requirement_id": job_id})
        if not row:
            raise ValueError("Vendor candidate record not found for this requirement.")
    if not row and email and email.strip():
        target_email = email.strip().lower()
        cand_ids = [
            c["id"]
            for c in conn["candidates"].find({"email_normalized": target_email}, {"id": 1})
        ]
        if cand_ids:
            row = conn["requirement_candidates"].find_one(
                {"requirement_id": job_id, "candidate_id": {"$in": cand_ids}, "source_type": "vendor"}
            )
    if not row and phone and phone.strip():
        phone_e164, _ = normalize_indian_phone(phone)
        if phone_e164:
            cand_ids = [
                c["id"]
                for c in conn["candidates"].find({"phone_e164": phone_e164}, {"id": 1})
            ]
            if cand_ids:
                row = conn["requirement_candidates"].find_one(
                    {"requirement_id": job_id, "candidate_id": {"$in": cand_ids}, "source_type": "vendor"}
                )
    if not row and candidate_name:
        target_name = candidate_name.strip().lower()
        name_matches = [
            c
            for c in conn["candidates"].find(
                {"id": {"$exists": True, "$type": "number"}},
                {"id": 1, "full_name": 1},
            )
            if str(c.get("full_name") or "").strip().lower() == target_name
        ]
        for nm in name_matches:
            rc_nm = conn["requirement_candidates"].find_one(
                {
                    "requirement_id": job_id,
                    "candidate_id": nm["id"],
                    "source_type": "vendor",
                    "review_status": {"$nin": ["confirmed", "submitted"]},
                }
            )
            if rc_nm:
                return {
                    "_name_only_warning": (
                        f"Possible duplicate name match with vendor candidate "
                        f"'{nm['full_name']}' (status: {rc_nm['review_status']})."
                    )
                }

    if not row:
        return None

    rc = strip_id(row) or {}
    if rc.get("review_status") == "merged" or rc.get("duplicate_status") == "merged":
        raise ValueError("Merged candidate record cannot be submitted.")
    if rc.get("source_type") != "vendor":
        return rc
    if rc.get("review_status") == "rejected":
        raise ValueError("Rejected vendor candidate cannot be submitted.")
    if rc.get("review_status") != "confirmed":
        raise ValueError("Vendor candidate must be confirmed before submission.")
    if rc.get("duplicate_status") == "possible_duplicate":
        raise ValueError("Resolve possible duplicate before submitting this vendor candidate.")
    return rc


def mark_vendor_candidate_submitted(
    conn: Database,
    rc_id: int,
    *,
    submission_id: str | None,
    actor_email: str,
    actor_role: str,
) -> None:
    now_iso = _now_iso()
    row = conn["requirement_candidates"].find_one(
        {"id": rc_id},
        {"requirement_id": 1, "candidate_id": 1, "review_status": 1, "submission_id": 1},
    )
    if not row:
        return
    eff_sub_id = submission_id if submission_id is not None else row.get("submission_id")
    conn["requirement_candidates"].update_one(
        {"id": rc_id},
        {"$set": {"review_status": "submitted", "submission_id": eff_sub_id, "updated_at": now_iso}},
    )
    _log_audit(
        conn,
        requirement_id=row["requirement_id"],
        rc_id=rc_id,
        candidate_id=int(row["candidate_id"]),
        action="submit",
        actor_email=actor_email,
        actor_role=actor_role,
        changes={"review_status": {"old": row["review_status"], "new": "submitted"}, "submission_id": submission_id},
    )
