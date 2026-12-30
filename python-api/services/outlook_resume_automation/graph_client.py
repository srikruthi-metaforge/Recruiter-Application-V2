"""Read-only Microsoft Graph API client for Inbox and Junk Email synchronization.

Strictly read-only: NEVER deletes, moves, marks as read, or sends emails.
"""

import base64
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import quote

import httpx

from .models import FolderName

GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"

_FOLDER_PATH_MAP: dict[FolderName, str] = {
    FolderName.INBOX: "Inbox",
    FolderName.JUNKEMAIL: "JunkEmail",
}


class GraphClientError(Exception):
    """Raised when Microsoft Graph returns an error or transport failure."""

    def __init__(
        self,
        message: str,
        status_code: int = 502,
        *,
        retry_after_seconds: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds


def _parse_retry_after(resp: httpx.Response) -> Optional[int]:
    raw = (resp.headers.get("Retry-After") or "").strip()
    if raw.isdigit():
        return max(1, min(int(raw), 3600))
    return None


@dataclass(frozen=True)
class GraphDeltaResult:
    messages: list[dict[str, Any]]
    delta_link: Optional[str]
    next_link: Optional[str] = None
    has_more: bool = False


@dataclass(frozen=True)
class GraphUserProfile:
    user_id: str
    display_name: str
    mail: Optional[str]
    user_principal_name: Optional[str]
    account_enabled: bool


@dataclass(frozen=True)
class MailboxVerificationResult:
    verified: bool
    inbox_accessible: bool
    junk_accessible: bool
    status_code: int
    reason: str
    display_name: Optional[str] = None
    user_id: Optional[str] = None
    account_enabled: Optional[bool] = None


class MicrosoftGraphClient:
    """Thin, read-only HTTP client for Microsoft Graph v1.0."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 30.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self._timeout = timeout_seconds
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        )

    @staticmethod
    def _auth_headers(access_token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "Prefer": 'IdType="ImmutableId"',
        }

    @staticmethod
    def _user_prefix(mailbox_email: Optional[str]) -> str:
        if mailbox_email and mailbox_email.strip():
            return f"{GRAPH_BASE_URL}/users/{quote(mailbox_email.strip(), safe='')}"
        return f"{GRAPH_BASE_URL}/me"

    def list_folder_messages_since(
        self,
        access_token: str,
        folder: FolderName,
        *,
        since_iso: str,
        mailbox_email: Optional[str] = None,
        next_link: Optional[str] = None,
        page_size: int = 50,
    ) -> GraphDeltaResult:
        """Fetch a single page of messages with receivedDateTime >= since_iso (read-only).

        Returns `next_link` and `has_more=True` when more pages remain so callers can
        process huge mailboxes page-by-page without loading everything into memory.
        """
        graph_folder = _FOLDER_PATH_MAP[folder]
        user_prefix = self._user_prefix(mailbox_email)
        filter_expr = quote(f"receivedDateTime ge {since_iso}", safe="")
        url: str = next_link or (
            f"{user_prefix}/mailFolders/{graph_folder}/messages"
            f"?$filter={filter_expr}"
            "&$orderby=receivedDateTime%20asc"
            "&$select=id,subject,receivedDateTime,from,hasAttachments"
            f"&$top={max(1, min(int(page_size), 100))}"
        )

        with self._client() as client:
            try:
                resp = client.get(url, headers=self._auth_headers(access_token))
            except httpx.HTTPError as exc:
                raise GraphClientError(
                    f"Network error contacting Microsoft Graph: {exc}",
                    status_code=503,
                ) from exc

        if resp.status_code >= 400:
            retry_after = _parse_retry_after(resp)
            raise GraphClientError(
                f"Microsoft Graph messages query failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
                retry_after_seconds=retry_after,
            )

        data = resp.json() if resp.content else {}
        items = data.get("value") if isinstance(data, dict) else []
        messages = [m for m in (items or []) if isinstance(m, dict)]
        nxt = data.get("@odata.nextLink") if isinstance(data, dict) else None
        return GraphDeltaResult(
            messages=messages,
            delta_link=None,
            next_link=nxt,
            has_more=bool(nxt),
        )

    def list_folder_delta(
        self,
        access_token: str,
        folder: FolderName,
        *,
        mailbox_email: Optional[str] = None,
        delta_link: Optional[str] = None,
        max_pages: Optional[int] = None,
    ) -> GraphDeltaResult:
        """Read messages incrementally from Inbox or JunkEmail using Graph delta query.

        When `max_pages` is None, follows all `@odata.nextLink` pages until `@odata.deltaLink`
        is returned. When `max_pages` is reached with `@odata.nextLink` still remaining,
        returns `next_link` and `has_more=True` for resumable checkpointing.
        """
        graph_folder = _FOLDER_PATH_MAP[folder]
        user_prefix = self._user_prefix(mailbox_email)
        url: Optional[str] = delta_link or (
            f"{user_prefix}/mailFolders/{graph_folder}/messages/delta"
            "?$select=id,subject,receivedDateTime,from,hasAttachments"
        )
        messages: list[dict[str, Any]] = []
        latest_delta_link: Optional[str] = None
        next_link: Optional[str] = None
        pages_fetched = 0

        with self._client() as client:
            while url:
                if max_pages is not None and pages_fetched >= max_pages:
                    next_link = url
                    break
                try:
                    resp = client.get(url, headers=self._auth_headers(access_token))
                except httpx.HTTPError as exc:
                    raise GraphClientError(
                        f"Network error contacting Microsoft Graph: {exc}",
                        status_code=503,
                    ) from exc

                if resp.status_code == 410:
                    raise GraphClientError(
                        "Delta token expired (410 Gone); full resync required.",
                        status_code=410,
                    )
                if resp.status_code == 401:
                    raise GraphClientError(
                        "Microsoft Graph rejected access token (401).",
                        status_code=401,
                    )
                if resp.status_code == 403:
                    raise GraphClientError(
                        "Access denied by Exchange RBAC / Microsoft Graph policy (403).",
                        status_code=403,
                    )
                if resp.status_code == 429:
                    raise GraphClientError(
                        "Microsoft Graph rate limit exceeded (429).",
                        status_code=429,
                        retry_after_seconds=_parse_retry_after(resp) or 60,
                    )
                if resp.status_code == 503:
                    raise GraphClientError(
                        "Microsoft Graph service temporarily unavailable (503).",
                        status_code=503,
                        retry_after_seconds=_parse_retry_after(resp) or 30,
                    )
                if resp.status_code >= 400:
                    raise GraphClientError(
                        f"Microsoft Graph delta query failed with HTTP {resp.status_code}.",
                        status_code=502,
                    )

                pages_fetched += 1
                payload = resp.json()
                for item in payload.get("value", []):
                    if "@removed" not in item:
                        messages.append(item)

                if "@odata.nextLink" in payload:
                    url = payload["@odata.nextLink"]
                    continue
                latest_delta_link = payload.get("@odata.deltaLink") or delta_link
                url = None

        return GraphDeltaResult(
            messages=messages,
            delta_link=latest_delta_link,
            next_link=next_link,
            has_more=next_link is not None,
        )

    def list_message_attachments(
        self,
        access_token: str,
        message_id: str,
        *,
        mailbox_email: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """List attachment metadata for a single message (read-only)."""
        user_prefix = self._user_prefix(mailbox_email)
        url = (
            f"{user_prefix}/messages/{message_id}/attachments"
            "?$select=id,name,contentType,size"
        )
        with self._client() as client:
            try:
                resp = client.get(url, headers=self._auth_headers(access_token))
            except httpx.HTTPError as exc:
                raise GraphClientError(
                    f"Network error listing attachments: {exc}", status_code=503
                ) from exc

        if resp.status_code == 403:
            raise GraphClientError(
                "Access denied by Exchange RBAC / Microsoft Graph policy (403).",
                status_code=403,
            )
        if resp.status_code >= 400:
            raise GraphClientError(
                f"Failed to list attachments for message (HTTP {resp.status_code}).",
                status_code=502,
            )
        return list(resp.json().get("value", []))

    def download_attachment_bytes(
        self,
        access_token: str,
        message_id: str,
        attachment_meta: dict[str, Any],
        *,
        mailbox_email: Optional[str] = None,
    ) -> bytes:
        """Download raw bytes for a fileAttachment (supports inline contentBytes or $value)."""
        inline_b64 = attachment_meta.get("contentBytes")
        if isinstance(inline_b64, str) and inline_b64:
            return base64.b64decode(inline_b64)

        att_id = attachment_meta.get("id", "")
        user_prefix = self._user_prefix(mailbox_email)
        url = f"{user_prefix}/messages/{message_id}/attachments/{att_id}/$value"
        with self._client() as client:
            try:
                resp = client.get(
                    url,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
            except httpx.HTTPError as exc:
                raise GraphClientError(
                    f"Network error downloading attachment: {exc}", status_code=503
                ) from exc

        if resp.status_code >= 400:
            raise GraphClientError(
                f"Failed to download attachment (HTTP {resp.status_code}).",
                status_code=502,
            )
        return bytes(resp.content)

    def get_user_profile(
        self,
        access_token: str,
        mailbox_email: str,
    ) -> tuple[Optional[GraphUserProfile], int, str]:
        """Retrieve official Microsoft 365 user profile via GET /v1.0/users/{email}."""
        clean_email = (mailbox_email or "").strip().lower()
        user_prefix = self._user_prefix(clean_email)
        url = f"{user_prefix}?$select=id,displayName,mail,userPrincipalName,accountEnabled"

        with self._client() as client:
            try:
                resp = client.get(url, headers=self._auth_headers(access_token))
            except httpx.HTTPError as exc:
                return (
                    None,
                    503,
                    f"Temporary network error contacting Microsoft Graph for user profile: {exc}",
                )

        if resp.status_code == 404:
            return None, 404, "Microsoft 365 account does not exist in this organization (HTTP 404)."
        if resp.status_code == 403:
            return (
                None,
                403,
                "Access denied reading Microsoft 365 user profile; User.Read.All application permission is required (HTTP 403).",
            )
        if resp.status_code == 401:
            return None, 401, "Microsoft Graph rejected the application access token (HTTP 401)."
        if resp.status_code in (429, 500, 502, 503, 504):
            return (
                None,
                503,
                f"Temporary Microsoft Graph failure while retrieving user profile (HTTP {resp.status_code}); please retry.",
            )
        if resp.status_code >= 400:
            return (
                None,
                400,
                f"Microsoft Graph user profile lookup failed (HTTP {resp.status_code}).",
            )

        data = resp.json() if isinstance(resp.json(), dict) else {}
        if data.get("accountEnabled") is False:
            return None, 403, "Microsoft 365 account is disabled (accountEnabled=false)."

        mail_val = (data.get("mail") or "").strip().lower() or None
        upn_val = (data.get("userPrincipalName") or "").strip().lower() or None
        if (mail_val or upn_val) and clean_email not in {v for v in (mail_val, upn_val) if v}:
            return (
                None,
                403,
                "Supplied email does not match the authorized Microsoft 365 mailbox identity.",
            )

        display_name = (data.get("displayName") or "").strip()
        user_id = (data.get("id") or "").strip()
        if not display_name:
            return None, 400, "Microsoft 365 profile is missing official displayName."

        return (
            GraphUserProfile(
                user_id=user_id,
                display_name=display_name,
                mail=mail_val,
                user_principal_name=upn_val,
                account_enabled=bool(data.get("accountEnabled", True)),
            ),
            200,
            "OK",
        )

    def verify_mailbox_access(
        self,
        access_token: str,
        mailbox_email: str,
    ) -> MailboxVerificationResult:
        """Verify M365 user account, displayName, enabled state, and Inbox & JunkEmail access."""
        profile, prof_code, prof_reason = self.get_user_profile(access_token, mailbox_email)
        if profile is None:
            return MailboxVerificationResult(
                verified=False,
                inbox_accessible=False,
                junk_accessible=False,
                status_code=prof_code,
                reason=prof_reason,
            )

        user_prefix = self._user_prefix(mailbox_email)
        folder_ok: dict[str, bool] = {"Inbox": False, "JunkEmail": False}

        with self._client() as client:
            for folder_name in ("Inbox", "JunkEmail"):
                url = f"{user_prefix}/mailFolders/{folder_name}?$select=id,displayName"
                try:
                    resp = client.get(url, headers=self._auth_headers(access_token))
                except httpx.HTTPError as exc:
                    return MailboxVerificationResult(
                        verified=False,
                        inbox_accessible=folder_ok["Inbox"],
                        junk_accessible=folder_ok["JunkEmail"],
                        status_code=503,
                        reason=f"Temporary network error contacting Microsoft Graph while verifying {folder_name}: {exc}",
                    )

                if resp.status_code == 200:
                    folder_ok[folder_name] = True
                    continue

                if resp.status_code == 404:
                    return MailboxVerificationResult(
                        verified=False,
                        inbox_accessible=folder_ok["Inbox"],
                        junk_accessible=folder_ok["JunkEmail"],
                        status_code=404,
                        reason=(
                            f"Outlook mailbox does not exist or {folder_name} folder is not provisioned (HTTP 404)."
                        ),
                    )
                if resp.status_code == 403:
                    return MailboxVerificationResult(
                        verified=False,
                        inbox_accessible=folder_ok["Inbox"],
                        junk_accessible=folder_ok["JunkEmail"],
                        status_code=403,
                        reason=(
                            f"Access denied to mailbox {folder_name} by Microsoft Graph or Exchange RBAC policy (HTTP 403)."
                        ),
                    )
                if resp.status_code == 401:
                    return MailboxVerificationResult(
                        verified=False,
                        inbox_accessible=folder_ok["Inbox"],
                        junk_accessible=folder_ok["JunkEmail"],
                        status_code=401,
                        reason="Microsoft Graph rejected the application access token (HTTP 401).",
                    )
                if resp.status_code in (429, 500, 502, 503, 504):
                    return MailboxVerificationResult(
                        verified=False,
                        inbox_accessible=folder_ok["Inbox"],
                        junk_accessible=folder_ok["JunkEmail"],
                        status_code=503,
                        reason=(
                            f"Temporary Microsoft Graph failure while verifying {folder_name} (HTTP {resp.status_code}); please retry."
                        ),
                    )
                return MailboxVerificationResult(
                    verified=False,
                    inbox_accessible=folder_ok["Inbox"],
                    junk_accessible=folder_ok["JunkEmail"],
                    status_code=400,
                    reason=f"Microsoft Graph rejected mailbox {folder_name} verification (HTTP {resp.status_code}).",
                )

        return MailboxVerificationResult(
            verified=True,
            inbox_accessible=True,
            junk_accessible=True,
            status_code=200,
            reason="Verified Microsoft 365 account, displayName, and Inbox/JunkEmail access.",
            display_name=profile.display_name,
            user_id=profile.user_id,
            account_enabled=profile.account_enabled,
        )
