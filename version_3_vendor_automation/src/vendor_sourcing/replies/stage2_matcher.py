"""Phase 2 Stage 2: Match pending vendor replies to SENT Phase 1 dispatches."""

from __future__ import annotations

import json
import re
from typing import Any

from pymongo import ASCENDING
from pymongo.database import Database

from vendor_sourcing.db import strip_id
from vendor_sourcing.replies.inbox_reader import is_internal_sender

_FREE_EMAIL_DOMAINS: frozenset[str] = frozenset({
    "gmail.com", "yahoo.com", "yahoo.co.in", "outlook.com", "hotmail.com", "live.com", "icloud.com",
})
_AUTO_REPLY_SUBJ_RX = re.compile(r"(?i)^(?:automatic\s+reply|auto[\s\-]?reply|out\s+of\s+office|ooo)\b")


def _is_auto_reply(reply: dict[str, Any]) -> bool:
    subj = str(reply.get("subject") or "").strip()
    if _AUTO_REPLY_SUBJ_RX.search(subj):
        return True
    body = str(reply.get("body_preview") or "").lower()
    if "out of office" in body or "automatic reply" in body:
        return True
    return False


def _dispatch_allowed_emails_and_domains(conn: Database, dispatch_row: dict[str, Any]) -> tuple[set[str], set[str]]:
    emails: set[str] = set()
    comm_id = dispatch_row.get("comm_log_id")
    if comm_id:
        crow = conn["communication_logs"].find_one({"id": comm_id}, {"to_emails_json": 1, "cc_emails_json": 1})
        if crow:
            for col in ("to_emails_json", "cc_emails_json"):
                try:
                    for e in json.loads(crow.get(col) or "[]"):
                        if str(e).strip():
                            emails.add(str(e).strip().lower())
                except Exception:
                    pass
    vrow = conn["vendors"].find_one({"id": dispatch_row["vendor_id"]}, {"primary_email": 1, "cc_emails": 1})
    if vrow:
        if vrow.get("primary_email"):
            emails.add(str(vrow["primary_email"]).strip().lower())
        for cc in str(vrow.get("cc_emails") or "").split(","):
            if cc.strip():
                emails.add(cc.strip().lower())

    domains = {
        e.rsplit("@", 1)[-1]
        for e in emails
        if "@" in e and e.rsplit("@", 1)[-1] not in _FREE_EMAIL_DOMAINS
    }
    return emails, domains


def _sender_matches_dispatch(conn: Database, sender_email: str, dispatch_row: dict[str, Any]) -> bool:
    sender = (sender_email or "").strip().lower()
    if not sender or "@" not in sender:
        return False
    allowed_emails, allowed_domains = _dispatch_allowed_emails_and_domains(conn, dispatch_row)
    if sender in allowed_emails:
        return True
    sender_domain = sender.rsplit("@", 1)[-1]
    return sender_domain in allowed_domains


def _filter_sent_dispatches(conn: Database, dispatches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    comm_ids = [d.get("comm_log_id") for d in dispatches if d.get("comm_log_id") is not None]
    if not comm_ids:
        return []
    sent_ids = {
        r["id"]
        for r in conn["communication_logs"].find(
            {"id": {"$in": comm_ids}, "status": "SENT"},
            {"id": 1},
        )
    }
    return [strip_id(d) for d in dispatches if d.get("comm_log_id") in sent_ids]


def _find_sent_dispatches_by_inet_id(conn: Database, inet_id: str) -> list[dict[str, Any]]:
    rows = list(conn["vendor_dispatches"].find({"internet_message_id": inet_id}))
    return _filter_sent_dispatches(conn, rows)


def _find_sent_dispatches_by_conv(conn: Database, mailbox: str, conv_id: str) -> list[dict[str, Any]]:
    mb_low = mailbox.lower()
    rows = [
        d
        for d in conn["vendor_dispatches"].find({"conversation_id": conv_id})
        if str(d.get("sent_by") or "").lower() == mb_low
    ]
    return _filter_sent_dispatches(conn, rows)


_MRAP_TAG_RX = re.compile(r"\[MRAP-([^\]]{3,40})\]")


def _find_sent_dispatches_by_requirement(conn: Database, requirement_id: str) -> list[dict[str, Any]]:
    rows = list(conn["vendor_dispatches"].find({"requirement_id": requirement_id}))
    return _filter_sent_dispatches(conn, rows)


def match_pending_replies(conn: Database) -> dict[str, int]:
    """Match all vendor_replies with match_status='pending' to SENT Phase 1 dispatches."""
    pending = list(conn["vendor_replies"].find({"match_status": "pending"}).sort("id", ASCENDING))
    counts = {"matched": 0, "ignored": 0, "unmapped": 0}

    for row in pending:
        rep = dict(row)
        rid = int(rep["id"])
        sender = str(rep.get("from_email") or "").strip().lower()

        if is_internal_sender(sender):
            conn["vendor_replies"].update_one(
                {"id": rid},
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
            counts["ignored"] += 1
            continue

        if _is_auto_reply(rep):
            conn["vendor_replies"].update_one(
                {"id": rid},
                {
                    "$set": {
                        "match_status": "ignored",
                        "match_method": "unmapped",
                        "match_reason": "auto_reply",
                        "status": "IGNORED",
                        "dispatch_id": None,
                        "requirement_id": None,
                    }
                },
            )
            counts["ignored"] += 1
            continue

        candidates_found: list[tuple[str, dict[str, Any]]] = []
        in_reply_to = str(rep.get("in_reply_to") or "").strip()
        if in_reply_to:
            for d in _find_sent_dispatches_by_inet_id(conn, in_reply_to):
                candidates_found.append(("in_reply_to", d))

        if not candidates_found:
            try:
                refs = json.loads(rep.get("references_json") or "[]")
            except Exception:
                refs = []
            for ref_id in reversed(refs):
                for d in _find_sent_dispatches_by_inet_id(conn, str(ref_id).strip()):
                    candidates_found.append(("references", d))
                if candidates_found:
                    break

        if not candidates_found and rep.get("conversation_id"):
            conv_matches = _find_sent_dispatches_by_conv(
                conn, str(rep.get("mailbox") or ""), str(rep["conversation_id"])
            )
            if len(conv_matches) == 1:
                candidates_found.append(("conversation", conv_matches[0]))
            elif len(conv_matches) > 1:
                conn["vendor_replies"].update_one(
                    {"id": rid},
                    {
                        "$set": {
                            "match_status": "unmapped",
                            "match_method": "unmapped",
                            "match_reason": "ambiguous_conversation_id",
                            "status": "PENDING_MATCH",
                            "dispatch_id": None,
                            "requirement_id": None,
                        }
                    },
                )
                counts["unmapped"] += 1
                continue

        if not candidates_found:
            # [MRAP-<requirement id>] subject tag: survives a broken thread (new conversation, forwarded reply)
            tag = _MRAP_TAG_RX.search(str(rep.get("subject") or ""))
            if tag:
                by_tag = [d for d in _find_sent_dispatches_by_requirement(conn, tag.group(1).strip())
                          if _sender_matches_dispatch(conn, sender, d)]
                # The same vendor can hold several SENT dispatches for one requirement (a resend):
                # that is still one vendor, so the newest dispatch is the match. Different vendors stay ambiguous.
                if len({d.get("vendor_id") for d in by_tag}) == 1 and by_tag:
                    newest = max(by_tag, key=lambda d: (str(d.get("created_at") or ""), int(d.get("id") or 0)))
                    candidates_found.append(("subject_tag", newest))

        if not candidates_found:
            conn["vendor_replies"].update_one(
                {"id": rid},
                {
                    "$set": {
                        "match_status": "unmapped",
                        "match_method": "unmapped",
                        "match_reason": "no_matching_dispatch",
                        "status": "PENDING_MATCH",
                        "dispatch_id": None,
                        "requirement_id": None,
                    }
                },
            )
            counts["unmapped"] += 1
            continue

        req_ids = {d["requirement_id"] for _, d in candidates_found}
        if len(candidates_found) > 1 or len(req_ids) > 1:
            conn["vendor_replies"].update_one(
                {"id": rid},
                {
                    "$set": {
                        "match_status": "unmapped",
                        "match_method": "unmapped",
                        "match_reason": "ambiguous_dispatch_match",
                        "status": "PENDING_MATCH",
                        "dispatch_id": None,
                        "requirement_id": None,
                    }
                },
            )
            counts["unmapped"] += 1
            continue

        method, dispatch = candidates_found[0]
        if not _sender_matches_dispatch(conn, sender, dispatch):
            conn["vendor_replies"].update_one(
                {"id": rid},
                {
                    "$set": {
                        "match_status": "unmapped",
                        "match_method": "unmapped",
                        "match_reason": "sender_mismatch_with_dispatch",
                        "status": "PENDING_MATCH",
                        "dispatch_id": None,
                        "requirement_id": None,
                    }
                },
            )
            counts["unmapped"] += 1
            continue

        conn["vendor_replies"].update_one(
            {"id": rid},
            {
                "$set": {
                    "match_status": "matched",
                    "match_method": method,
                    "match_reason": f"matched_by_{method}",
                    "dispatch_id": dispatch["id"],
                    "requirement_id": dispatch["requirement_id"],
                    "vendor_id": dispatch["vendor_id"],
                    "comm_log_id": dispatch["comm_log_id"],
                    "status": "MATCHED",
                }
            },
        )
        counts["matched"] += 1

    return counts
