"""Phase 2 Step 1: Vendor reply inbox reader using Microsoft Graph delta queries."""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import requests
from pymongo.database import Database

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_SRC_EMAIL = _PROJECT_ROOT / "src" / "email_extraction"
for _p in (str(_PROJECT_ROOT), str(_PROJECT_ROOT / "src"), str(_SRC_EMAIL)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from outlook_graph import GRAPH, acquire_token_from_env
from vendor_sourcing.db import insert_or_ignore, next_id, strip_id
from vendor_sourcing.dispatch.dispatch_service import get_allowed_vendor_mailboxes
from vendor_sourcing.dispatch.graph_mail import GraphMailError, _extract_graph_error

_LOG = logging.getLogger(__name__)
FOLDER_ID = "inbox"
SYNC_FOLDER_IDS: tuple[str, ...] = ("inbox", "junkemail")
ALLOWED_MATCH_STATUSES: frozenset[str] = frozenset({"pending", "matched", "unmapped", "ignored"})


def _safe_error_message(exc: Exception) -> str:
    """Return a short safe error string without tokens, secrets, or email bodies."""
    if isinstance(exc, GraphMailError):
        return f"{exc.error_code} (HTTP {exc.status_code})" if exc.status_code else exc.error_code
    msg = str(exc).splitlines()[0][:180]
    return re.sub(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", "Bearer [REDACTED]", msg, flags=re.I)


def _graph_get_json(
    url: str,
    *,
    token: str,
    params: dict[str, Any] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_retries: int = 3,
) -> dict[str, Any]:
    """Perform a Graph GET with 429/503 Retry-After handling; raises GraphMailError on failure."""
    headers = {"Authorization": f"Bearer {token}"}
    for attempt in range(max_retries + 1):
        resp = requests.get(url, headers=headers, params=params, timeout=25)
        if resp.ok:
            return dict(resp.json() or {})

        if resp.status_code in (429, 503) and attempt < max_retries:
            retry_after_raw = resp.headers.get("Retry-After", "1")
            try:
                delay = max(0.0, float(retry_after_raw))
            except ValueError:
                delay = 1.0
            sleep_fn(delay)
            continue

        code, msg = _extract_graph_error(resp)
        raise GraphMailError(
            f"Graph GET failed ({code}, HTTP {resp.status_code}): {msg[:150]}",
            error_code=code,
            status_code=resp.status_code,
        )
    raise GraphMailError("Graph GET exhausted retries", error_code="RetryExhausted")


def _get_sync_checkpoint(conn: Database, mailbox: str, folder_id: str = FOLDER_ID) -> dict[str, Any] | None:
    row = conn["vendor_inbox_sync_state"].find_one({"mailbox": mailbox, "folder_id": folder_id})
    return strip_id(row) if row else None


def _save_sync_checkpoint(
    conn: Database,
    *,
    mailbox: str,
    folder_id: str = FOLDER_ID,
    delta_link: str | None = None,
    preserve_delta_link: bool = False,
    last_successful_sync_at: str | None = None,
    last_error: str | None = None,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    existing = _get_sync_checkpoint(conn, mailbox, folder_id)
    if existing:
        next_delta = existing.get("delta_link") if preserve_delta_link else delta_link
        next_success = last_successful_sync_at or existing.get("last_successful_sync_at")
        conn["vendor_inbox_sync_state"].update_one(
            {"mailbox": mailbox, "folder_id": folder_id},
            {
                "$set": {
                    "delta_link": next_delta,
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
            "delta_link": None if preserve_delta_link else delta_link,
            "last_successful_sync_at": last_successful_sync_at,
            "last_error": last_error,
            "created_at": now_iso,
            "updated_at": now_iso,
        })


def _first_run_start_iso(conn: Database) -> str:
    env_start = os.environ.get("VENDOR_SYNC_START_DATE", "").strip()
    if env_start:
        return env_start if "T" in env_start else f"{env_start}T00:00:00Z"
    dates = [
        str(r.get("sent_at") or r.get("created_at")).strip()
        for r in conn["vendor_dispatches"].find({}, {"sent_at": 1, "created_at": 1})
        if r.get("sent_at") or r.get("created_at")
    ]
    if dates:
        return min(dates)
    return datetime.now(timezone.utc).isoformat()


def _active_vendor_emails(conn: Database) -> set[str]:
    emails: set[str] = set()
    for r in conn["vendors"].find({"is_active": {"$in": [1, True]}}, {"primary_email": 1, "cc_emails": 1}):
        if r.get("primary_email"):
            emails.add(str(r["primary_email"]).strip().lower())
        for cc in str(r.get("cc_emails") or "").split(","):
            if cc.strip():
                emails.add(cc.strip().lower())
    return emails


def _known_dispatch_conversations(conn: Database) -> set[str]:
    convs = conn["vendor_dispatches"].distinct(
        "conversation_id",
        {"conversation_id": {"$nin": [None, ""]}},
    )
    return {str(c).strip() for c in convs if c and str(c).strip()}


def _internal_domains() -> set[str]:
    raw = os.environ.get("INTERNAL_EMAIL_DOMAINS", "metaforgeit.com").strip()
    return {d.strip().lower().lstrip("@") for d in raw.split(",") if d.strip()}


def _test_senders() -> set[str]:
    raw = os.environ.get("VENDOR_TEST_SENDERS", "").strip()
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def is_internal_sender(sender_email: str) -> bool:
    """Return True if the From email belongs to INTERNAL_EMAIL_DOMAINS and is not in VENDOR_TEST_SENDERS."""
    addr = (sender_email or "").strip().lower()
    if "@" not in addr:
        return False
    if addr in _test_senders():
        return False
    return addr.rsplit("@", 1)[-1] in _internal_domains()


def _classify_delta_candidate(
    msg: dict[str, Any],
    *,
    mailbox: str,
    dispatch_convs: set[str],
    active_vendor_emails: set[str],
) -> str:
    """Return 'skip' or 'keep'."""
    if "@removed" in msg:
        return "skip"
    sender = str(((msg.get("from") or {}).get("emailAddress") or {}).get("address") or "").strip().lower()
    if not sender or sender == mailbox.lower() or is_internal_sender(sender):
        return "skip"
    conv_id = str(msg.get("conversationId") or "").strip()
    subject = str(msg.get("subject") or "")
    if conv_id and conv_id in dispatch_convs:
        return "keep"
    if "[mrap-" in subject.lower():
        return "keep"
    if sender in active_vendor_emails or sender in _test_senders():
        return "keep"
    return "skip"


def _should_keep_message(
    msg: dict[str, Any],
    *,
    mailbox: str,
    dispatch_convs: set[str],
    active_vendor_emails: set[str],
) -> bool:
    return _classify_delta_candidate(
        msg,
        mailbox=mailbox,
        dispatch_convs=dispatch_convs,
        active_vendor_emails=active_vendor_emails,
    ) in ("keep", "need_reply_header")


def _extract_in_reply_to_and_refs(msg: dict[str, Any]) -> tuple[str | None, list[str]]:
    in_reply_to: str | None = None
    refs: list[str] = []
    for h in msg.get("internetMessageHeaders") or []:
        name = str(h.get("name") or "").lower()
        val = str(h.get("value") or "").strip()
        if name == "in-reply-to" and val and not in_reply_to:
            in_reply_to = val
        elif name == "references" and val:
            refs.extend([r.strip() for r in re.split(r"[\s,]+", val) if r.strip()])
    seen: set[str] = set()
    uniq_refs = [r for r in refs if not (r in seen or seen.add(r))]
    return in_reply_to, uniq_refs


def _default_delta_page_fetcher(
    mailbox: str,
    url: str,
    params: dict[str, Any] | None,
    *,
    token: str,
    sleep_fn: Callable[[float], None],
) -> dict[str, Any]:
    return _graph_get_json(url, token=token, params=params, sleep_fn=sleep_fn)


def _default_message_detail_fetcher(
    mailbox: str,
    message_id: str,
    *,
    token: str,
    sleep_fn: Callable[[float], None],
) -> dict[str, Any]:
    mb_enc = quote(mailbox, safe="")
    msg_enc = quote(message_id, safe="")
    url = f"{GRAPH}/users/{mb_enc}/messages/{msg_enc}"
    params = {
        "$select": "internetMessageId,conversationId,subject,from,receivedDateTime,body,hasAttachments,internetMessageHeaders",
    }
    return _graph_get_json(url, token=token, params=params, sleep_fn=sleep_fn)


def sync_mailbox_delta(
    conn: Database,
    mailbox: str,
    *,
    folder_id: str = FOLDER_ID,
    token_provider: Callable[[], str] = acquire_token_from_env,
    page_fetcher: Callable[..., dict[str, Any]] | None = None,
    detail_fetcher: Callable[..., dict[str, Any]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Read new vendor replies from one mailbox folder via Graph delta."""
    mb = mailbox.strip().lower()
    fetch_page = page_fetcher or _default_delta_page_fetcher
    fetch_detail = detail_fetcher or _default_message_detail_fetcher

    try:
        token = token_provider()
    except Exception as exc:
        err = _safe_error_message(exc)
        _save_sync_checkpoint(conn, mailbox=mb, folder_id=folder_id, preserve_delta_link=True, last_error=err)
        return {"mailbox": mb, "folder_id": folder_id, "ok": False, "saved": 0, "skipped": 0, "error": err}

    checkpoint = _get_sync_checkpoint(conn, mb, folder_id)
    saved_delta = (checkpoint or {}).get("delta_link") or None

    def _build_first_run_req() -> tuple[str, dict[str, Any]]:
        mb_enc = quote(mb, safe="")
        start_iso = _first_run_start_iso(conn)
        return (
            f"{GRAPH}/users/{mb_enc}/mailFolders/{folder_id}/messages/delta",
            {
                "$filter": f"receivedDateTime ge {start_iso}",
                "$select": "id,conversationId,subject,from,receivedDateTime",
            },
        )

    def _run_delta_cycle(initial_url: str, initial_params: dict[str, Any] | None) -> tuple[int, int, str | None]:
        dispatch_convs = _known_dispatch_conversations(conn)
        active_vendors = _active_vendor_emails(conn)
        next_url: str | None = initial_url
        next_params: dict[str, Any] | None = initial_params
        new_delta: str | None = None
        saved_count = 0
        skipped_count = 0

        while next_url:
            page = fetch_page(mb, next_url, next_params, token=token, sleep_fn=sleep_fn)
            for item in page.get("value") or []:
                g_id = str(item.get("id") or "").strip()
                if not g_id:
                    continue
                decision = _classify_delta_candidate(
                    item,
                    mailbox=mb,
                    dispatch_convs=dispatch_convs,
                    active_vendor_emails=active_vendors,
                )
                if decision == "skip":
                    skipped_count += 1
                    continue

                exists = conn["vendor_replies"].find_one(
                    {"mailbox": mb, "graph_message_id": g_id},
                    {"id": 1},
                )
                if exists:
                    skipped_count += 1
                    continue

                detail = fetch_detail(mb, g_id, token=token, sleep_fn=sleep_fn)
                in_reply_to, refs = _extract_in_reply_to_and_refs(detail)
                sender = str(((detail.get("from") or {}).get("emailAddress") or {}).get("address") or "").strip().lower()
                body_obj = detail.get("body")
                body_content = str(body_obj.get("content") if isinstance(body_obj, dict) else (body_obj or ""))
                now_iso = datetime.now(timezone.utc).isoformat()

                insert_or_ignore(
                    conn["vendor_replies"],
                    {
                        "id": next_id(conn, "vendor_replies"),
                        "mailbox": mb,
                        "graph_message_id": g_id,
                        "internet_message_id": detail.get("internetMessageId"),
                        "in_reply_to": in_reply_to,
                        "references_json": json.dumps(refs),
                        "conversation_id": detail.get("conversationId") or item.get("conversationId"),
                        "from_email": sender,
                        "subject": detail.get("subject") or item.get("subject"),
                        "body_preview": body_content[:240],
                        "body_text": body_content,
                        "received_at": detail.get("receivedDateTime") or item.get("receivedDateTime") or now_iso,
                        "dispatch_id": None,
                        "requirement_id": None,
                        "vendor_id": None,
                        "comm_log_id": None,
                        "match_status": "pending",
                        "match_method": "unmapped",
                        "match_reason": None,
                        "attachments_fetched": 0,
                        "status": "PENDING_MATCH",
                        "created_at": now_iso,
                    },
                )
                saved_count += 1

            if page.get("@odata.deltaLink"):
                new_delta = str(page["@odata.deltaLink"])
                next_url = None
            elif page.get("@odata.nextLink"):
                next_url = str(page["@odata.nextLink"])
                next_params = None
            else:
                next_url = None

        return saved_count, skipped_count, new_delta

    try:
        if saved_delta:
            try:
                saved_cnt, skipped_cnt, new_delta = _run_delta_cycle(saved_delta, None)
            except GraphMailError as g_exc:
                if g_exc.status_code == 410 or "syncstatenotfound" in g_exc.error_code.lower():
                    _LOG.info("Delta expired for %s/%s (%s); resetting to first-run fetch", mb, folder_id, g_exc.error_code)
                    _save_sync_checkpoint(conn, mailbox=mb, folder_id=folder_id, delta_link=None, preserve_delta_link=False, last_error=None)
                    first_url, first_params = _build_first_run_req()
                    saved_cnt, skipped_cnt, new_delta = _run_delta_cycle(first_url, first_params)
                else:
                    raise
        else:
            first_url, first_params = _build_first_run_req()
            saved_cnt, skipped_cnt, new_delta = _run_delta_cycle(first_url, first_params)

        done_iso = datetime.now(timezone.utc).isoformat()
        _save_sync_checkpoint(
            conn,
            mailbox=mb,
            folder_id=folder_id,
            delta_link=new_delta or saved_delta,
            preserve_delta_link=False,
            last_successful_sync_at=done_iso,
            last_error=None,
        )
        return {"mailbox": mb, "folder_id": folder_id, "ok": True, "saved": saved_cnt, "skipped": skipped_cnt, "error": None}
    except Exception as exc:
        err = _safe_error_message(exc)
        _LOG.warning("Vendor %s sync failed for %s: %s", folder_id, mb, err)
        _save_sync_checkpoint(conn, mailbox=mb, folder_id=folder_id, preserve_delta_link=True, last_error=err)
        return {"mailbox": mb, "folder_id": folder_id, "ok": False, "saved": 0, "skipped": 0, "error": err}


def sync_all_vendor_mailboxes(
    conn: Database,
    *,
    token_provider: Callable[[], str] = acquire_token_from_env,
    page_fetcher: Callable[..., dict[str, Any]] | None = None,
    detail_fetcher: Callable[..., dict[str, Any]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Sync all mailboxes configured in GRAPH_VENDOR_MAILBOXES (inbox + junkemail)."""
    mailboxes = sorted(get_allowed_vendor_mailboxes())
    results = []
    for mb in mailboxes:
        for folder_id in SYNC_FOLDER_IDS:
            res = sync_mailbox_delta(
                conn,
                mb,
                folder_id=folder_id,
                token_provider=token_provider,
                page_fetcher=page_fetcher,
                detail_fetcher=detail_fetcher,
                sleep_fn=sleep_fn,
            )
            results.append(res)
    return {
        "ok": all(r["ok"] for r in results),
        "mailboxes": results,
        "total_saved": sum(r["saved"] for r in results),
        "total_skipped": sum(r["skipped"] for r in results),
    }

