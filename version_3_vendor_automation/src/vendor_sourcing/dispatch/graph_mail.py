"""Microsoft Graph draft-and-send helpers for Vendor Sourcing (Phase 1)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

_SRC_EMAIL = Path(__file__).resolve().parent.parent.parent / "email_extraction"
if str(_SRC_EMAIL) not in sys.path:
    sys.path.insert(0, str(_SRC_EMAIL))

from outlook_graph import GRAPH, acquire_token_from_env

_LOG = logging.getLogger(__name__)


class GraphMailError(RuntimeError):
    """Raised when Microsoft Graph returns an error; includes Graph error code without tokens."""

    def __init__(self, message: str, *, error_code: str = "UnknownGraphError", status_code: int | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.status_code = status_code


def _extract_graph_error(resp: requests.Response) -> tuple[str, str]:
    try:
        data = resp.json()
        err = data.get("error") or {}
        code = str(err.get("code") or f"HTTP_{resp.status_code}")
        msg = str(err.get("message") or resp.text or f"HTTP {resp.status_code}")
        return code, msg
    except Exception:
        return f"HTTP_{resp.status_code}", (resp.text or f"HTTP {resp.status_code}")[:300]


def _recipients_payload(emails: list[str] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for addr in emails or []:
        a = str(addr or "").strip()
        if a:
            out.append({"emailAddress": {"address": a}})
    return out


def create_draft(
    mailbox: str,
    *,
    to: list[str],
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    subject: str,
    html: str,
    reply_to: str | None = None,
    token: str | None = None,
) -> dict[str, str]:
    """
    Create a draft message in `mailbox` via Graph POST /users/{mailbox}/messages.
    Returns {"id", "conversationId", "internetMessageId"}.
    """
    access_token = token or acquire_token_from_env()
    url = f"{GRAPH}/users/{quote(mailbox, safe='')}/messages"
    payload: dict[str, Any] = {
        "subject": subject,
        "body": {"contentType": "HTML", "content": html},
        "toRecipients": _recipients_payload(to),
    }
    cc_list = _recipients_payload(cc)
    if cc_list:
        payload["ccRecipients"] = cc_list
    bcc_list = _recipients_payload(bcc)
    if bcc_list:
        payload["bccRecipients"] = bcc_list
    if reply_to:
        payload["replyTo"] = _recipients_payload([reply_to])

    resp = requests.post(
        url,
        json=payload,
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        timeout=30,
    )
    if resp.status_code >= 400:
        code, msg = _extract_graph_error(resp)
        _LOG.error("Graph createDraft failed mailbox=%s code=%s status=%s", mailbox, code, resp.status_code)
        raise GraphMailError(f"{code}: {msg}", error_code=code, status_code=resp.status_code)

    data = resp.json()
    return {
        "id": str(data.get("id") or ""),
        "conversationId": str(data.get("conversationId") or ""),
        "internetMessageId": str(data.get("internetMessageId") or ""),
    }


def send_draft(mailbox: str, draft_id: str, *, token: str | None = None) -> None:
    """Send an existing draft via Graph POST /users/{mailbox}/messages/{id}/send."""
    access_token = token or acquire_token_from_env()
    url = f"{GRAPH}/users/{quote(mailbox, safe='')}/messages/{quote(draft_id, safe='')}/send"
    resp = requests.post(
        url,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=30,
    )
    if resp.status_code >= 400:
        code, msg = _extract_graph_error(resp)
        _LOG.error("Graph sendDraft failed mailbox=%s draft_id=%s code=%s status=%s", mailbox, draft_id, code, resp.status_code)
        raise GraphMailError(f"{code}: {msg}", error_code=code, status_code=resp.status_code)
