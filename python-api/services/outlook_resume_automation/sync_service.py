"""Outlook Inbox/Junk Resume Automation sync orchestrator (MongoDB + in-process Resume Parser).

Reuses the handover's business logic:
- Read-only Microsoft Graph Client Credentials delta sync (Inbox + JunkEmail)
- Resumable pagination (checkpoints @odata.nextLink and @odata.deltaLink)
- Attachment validation & hybrid RESUME classification
- Global atomic SHA-256 deduplication (`outlook_resume_dedup_registry`)
- Resume parsing (in-process via python-api's `parse_resume_buffer`, or HTTP fallback)
- Insert-only delivery to NestJS Candidate Repository (`POST /api/v1/candidates/outlook-import`)
- Failed attachment/delivery retry loop
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Coroutine, Optional

import msal

from .attachment_validator import (
    classify_attachment,
    validate_attachment,
    validate_parsed_candidate,
)
from .candidate_repository_client import (
    CandidateDeliveryRequest,
    CandidateDeliveryResult,
    CandidateRepositorySink,
    HttpCandidateRepositorySink,
    NoOpCandidateRepositorySink,
)
from .config import OutlookSettings
from .graph_client import GraphClientError, MicrosoftGraphClient
from .models import (
    ClassificationStatus,
    ConnectionStatus,
    FolderName,
    OutlookConnection,
    ProcessingStatus,
    SyncStatus,
)
from .mongo_storage import MongoOutlookUnitOfWork
from .parser_client import InProcessResumeParserClient, ResumeParserClient

logger = logging.getLogger(__name__)


class OutlookAuthError(Exception):
    """Raised when Entra ID client credentials are missing or token acquisition fails."""

    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(message)
        self.status_code = status_code


def _parse_graph_datetime(raw: Optional[str]) -> datetime:
    if not raw:
        return datetime.now(timezone.utc).replace(tzinfo=None)
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass(frozen=True)
class SyncRunSummary:
    connection_id: int
    metaforge_recruiter_id: str
    outlook_email: str
    folders_synced: list[str]
    emails_detected: int
    attachments_found: int
    resumes_parsed: int
    duplicates_skipped: int
    non_resumes_skipped: int
    errors: int
    retry_after_seconds: Optional[int] = None
    partial_failure: bool = False


class OutlookResumeSyncService:
    """Coordinates Microsoft Graph sync -> validate -> dedup -> parse -> insert-only deliver."""

    def __init__(
        self,
        settings: OutlookSettings,
        *,
        in_process_parse_fn: Optional[Callable[[bytes, str], Coroutine[Any, Any, dict[str, Any]]]] = None,
        graph_client: Optional[MicrosoftGraphClient] = None,
        candidate_sink: Optional[CandidateRepositorySink] = None,
    ) -> None:
        self.settings = settings
        self.graph_client = graph_client or MicrosoftGraphClient()
        self._app_client_lock = threading.Lock()
        self._msal_app: Optional[msal.ConfidentialClientApplication] = None

        if settings.resume_parser_mode == "in_process" and in_process_parse_fn is not None:
            self.parser_client: Any = InProcessResumeParserClient(in_process_parse_fn)
        else:
            self.parser_client = ResumeParserClient(
                settings.resume_parser_base_url,
                parse_path=settings.resume_parser_parse_path,
                health_path=settings.resume_parser_health_path,
                api_key=settings.resume_parser_api_key,
                timeout_seconds=float(settings.resume_parser_timeout_seconds),
            )

        if candidate_sink is not None:
            self.candidate_sink = candidate_sink
        elif settings.candidate_repository_sync_enabled and settings.candidate_repository_base_url.strip():
            self.candidate_sink = HttpCandidateRepositorySink(
                settings.candidate_repository_base_url,
                deliver_path=settings.candidate_repository_deliver_path,
                api_key=settings.candidate_repository_api_key,
                timeout_seconds=float(settings.candidate_repository_timeout_seconds),
            )
        else:
            self.candidate_sink = NoOpCandidateRepositorySink()

    def is_microsoft_configured(self) -> bool:
        return bool(
            self.settings.microsoft_tenant_id
            and self.settings.microsoft_client_id
            and self.settings.microsoft_client_secret
        )

    def acquire_app_access_token(self) -> str:
        if not self.is_microsoft_configured():
            raise OutlookAuthError(
                "Microsoft Entra ID credentials are not configured "
                "(OUTLOOK_MICROSOFT_TENANT_ID, OUTLOOK_MICROSOFT_CLIENT_ID, OUTLOOK_MICROSOFT_CLIENT_SECRET).",
                status_code=503,
            )
        with self._app_client_lock:
            if self._msal_app is None:
                authority = f"https://login.microsoftonline.com/{self.settings.microsoft_tenant_id}"
                self._msal_app = msal.ConfidentialClientApplication(
                    client_id=self.settings.microsoft_client_id,
                    client_credential=self.settings.microsoft_client_secret,
                    authority=authority,
                )
            result = self._msal_app.acquire_token_for_client(
                scopes=[self.settings.microsoft_graph_scope]
            )
        access_token = result.get("access_token") if isinstance(result, dict) else None
        if not access_token:
            err = (result or {}).get("error_description") or (result or {}).get("error") or "Unknown MSAL error"
            raise OutlookAuthError(f"Failed to acquire Microsoft Graph token: {err}", status_code=401)
        return str(access_token)

    _IMAGE_EXTENSIONS = frozenset({
        ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".ico", ".tiff", ".tif",
    })

    def _safe_storage_path(
        self,
        recruiter_id: str,
        connection_id: int,
        email_id: int,
        safe_filename: str,
        file_hash: str = "",
    ) -> Path:
        base_dir = Path(self.settings.attachment_storage_dir).resolve()
        safe_rec = "".join(c if c.isalnum() or c in "-_" else "_" for c in recruiter_id)
        target_dir = (base_dir / safe_rec / str(connection_id)).resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        # Name by SHA-256 prefix when available so the same bytes are never written twice.
        prefix = file_hash[:16] if file_hash else str(email_id)
        target_path = (target_dir / f"{prefix}_{safe_filename}").resolve()
        if not str(target_path).startswith(str(base_dir)):
            raise ValueError("Resolved attachment path escaped storage root.")
        return target_path

    def _write_deduplicated_attachment(
        self,
        *,
        recruiter_id: str,
        connection_id: int,
        email_id: int,
        safe_filename: str,
        file_hash: str,
        content: bytes,
        existing_storage_path: Optional[str] = None,
    ) -> Path:
        # Reuse existing file across recruiters/mailboxes when exact SHA-256 already exists on disk.
        if existing_storage_path:
            existing_p = Path(existing_storage_path)
            if existing_p.exists() and existing_p.is_file():
                return existing_p
        target_path = self._safe_storage_path(
            recruiter_id,
            connection_id,
            email_id,
            safe_filename,
            file_hash=file_hash,
        )
        if not target_path.exists():
            target_path.write_bytes(content)
        return target_path

    def _normalize_since_iso(self, raw: str) -> str:
        s = (raw or "").strip()
        if not s:
            s = self.settings.backfill_from_date or "2026-01-01"
        if len(s) == 10 and s[4] == "-" and s[7] == "-":
            return f"{s}T00:00:00Z"
        if s.endswith("+00:00"):
            return s[:-6] + "Z"
        if not s.endswith("Z"):
            return s + "Z"
        return s

    def sync_all_org_recruiters(
        self,
        uow: MongoOutlookUnitOfWork,
        *,
        mode: str = "daily",
        from_date: Optional[str] = None,
        lookback_hours: Optional[int] = None,
    ) -> dict[str, Any]:
        """Auto-discover active org recruiters from MongoDB `users` and sync each mailbox.

        - mode='backfill': Pulls all Inbox/Junk emails from `from_date` (default 2026-01-01) -> now.
        - mode='daily': For recruiters not yet backfilled, runs one-time backfill from 2026-01-01;
          otherwise pulls past `lookback_hours` (default 25h = 24h + 1h safety buffer), catching up
          automatically if `last_successful_sync_at` is older.
        """
        org_recruiters = uow.list_active_org_recruiters(self.settings.allowed_mailbox_domain)
        synced: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        totals = {
            "recruitersChecked": len(org_recruiters),
            "emailsDetected": 0,
            "attachmentsFound": 0,
            "resumesParsed": 0,
            "duplicatesSkipped": 0,
            "nonResumesSkipped": 0,
            "errors": 0,
        }

        if not self.is_microsoft_configured():
            return {
                "ok": False,
                "configured": False,
                "mode": mode,
                "message": "Microsoft Entra ID credentials are not configured yet.",
                "totals": totals,
                "recruiters": synced,
                "failed": failed,
            }

        tenant_id = self.settings.microsoft_tenant_id
        backfill_iso = self._normalize_since_iso(from_date or self.settings.backfill_from_date)
        hours = max(1, int(lookback_hours or self.settings.daily_lookback_hours))
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

        for rec in org_recruiters:
            rec_id = rec["metaforge_recruiter_id"]
            email = rec["outlook_email"]
            name = rec["recruiter_name"]

            # Respect explicit admin deactivation in outlook_approved_mailboxes.
            approved = uow.approved_mailboxes.get_by_email(email)
            if approved is not None and not approved.is_active:
                continue
            if approved is None:
                uow.approved_mailboxes.upsert(
                    email,
                    metaforge_recruiter_id=rec_id,
                    recruiter_name=name,
                    is_active=True,
                )

            conn = uow.connections.register_mailbox(
                metaforge_recruiter_id=rec_id,
                tenant_id=tenant_id,
                outlook_email=email,
                recruiter_name=name,
            )

            try:
                needs_backfill = (mode == "backfill") or (not uow.is_backfill_completed(conn.id))
                if needs_backfill:
                    since_iso = backfill_iso
                    run_kind = "backfill"
                else:
                    window_start = now_utc - timedelta(hours=hours)
                    last_ok = uow.get_last_successful_sync_at(conn.id)
                    if last_ok is not None:
                        catchup_start = last_ok - timedelta(hours=1)
                        if catchup_start < window_start:
                            window_start = catchup_start
                    since_iso = window_start.strftime("%Y-%m-%dT%H:%M:%SZ")
                    run_kind = "daily"

                summary = self.sync_recruiter_by_date(
                    uow,
                    rec_id,
                    since_iso=since_iso,
                    is_backfill=needs_backfill,
                )
                retry_stats = self.retry_failed_attachments(
                    uow, rec_id, max_retries=self.settings.max_parser_retries
                )
                totals["emailsDetected"] += summary.emails_detected
                totals["attachmentsFound"] += summary.attachments_found
                totals["resumesParsed"] += summary.resumes_parsed + retry_stats["parsed"]
                totals["duplicatesSkipped"] += summary.duplicates_skipped
                totals["nonResumesSkipped"] += summary.non_resumes_skipped
                totals["errors"] += summary.errors
                synced.append(
                    {
                        "recruiterId": rec_id,
                        "email": email,
                        "runKind": run_kind,
                        "sinceIso": since_iso,
                        "foldersSynced": summary.folders_synced,
                        "emailsDetected": summary.emails_detected,
                        "attachmentsFound": summary.attachments_found,
                        "resumesParsed": summary.resumes_parsed,
                        "duplicatesSkipped": summary.duplicates_skipped,
                        "errors": summary.errors,
                        "retries": retry_stats,
                    }
                )
            except Exception as exc:
                logger.exception("Outlook sync failed for recruiter %s (%s)", rec_id, email)
                totals["errors"] += 1
                failed.append({"recruiterId": rec_id, "email": email, "error": str(exc)})

        return {
            "ok": len(failed) == 0,
            "configured": True,
            "mode": mode,
            "totals": totals,
            "recruiters": synced,
            "failed": failed,
        }

    def sync_recruiter_by_date(
        self,
        uow: MongoOutlookUnitOfWork,
        recruiter_id: str,
        *,
        since_iso: str,
        is_backfill: bool = False,
        page_size: int = 50,
    ) -> SyncRunSummary:
        """Date-filtered, page-by-page read-only Inbox + JunkEmail sync.

        Safe for huge mailboxes: processes 50 messages per page, respects HTTP 429 Retry-After,
        and persists every message/attachment to MongoDB immediately.
        """
        conn: Optional[OutlookConnection] = uow.connections.get_by_recruiter(recruiter_id)
        if conn is None:
            raise OutlookAuthError(
                f"No Outlook connection found for recruiter {recruiter_id}.",
                status_code=404,
            )
        if conn.connection_status != ConnectionStatus.CONNECTED or not conn.outlook_email:
            raise OutlookAuthError(
                "Recruiter mailbox is not active for synchronization.", status_code=401
            )

        access_token = self.acquire_app_access_token()
        mailbox_email = conn.outlook_email

        folders_synced: list[str] = []
        emails_detected = 0
        attachments_found = 0
        resumes_parsed = 0
        duplicates_skipped = 0
        non_resumes_skipped = 0
        errors = 0
        max_retry_after: Optional[int] = None
        folder_errors = 0

        for folder in (FolderName.INBOX, FolderName.JUNKEMAIL):
            sync_state = uow.sync_states.get_or_create(conn.id, folder)
            uow.sync_states.update_sync_state(
                sync_state.id, connection_id=conn.id, sync_status=SyncStatus.SYNCING
            )
            try:
                next_link: Optional[str] = None
                while True:
                    try:
                        page = self.graph_client.list_folder_messages_since(
                            access_token,
                            folder,
                            since_iso=since_iso,
                            mailbox_email=mailbox_email,
                            next_link=next_link,
                            page_size=page_size,
                        )
                    except GraphClientError as exc:
                        if exc.status_code == 429:
                            wait_s = min(60, max(2, int(exc.retry_after_seconds or 10)))
                            logger.warning(
                                "Graph 429 throttled for %s (%s); sleeping %ss before retry.",
                                mailbox_email,
                                folder.value,
                                wait_s,
                            )
                            time.sleep(wait_s)
                            page = self.graph_client.list_folder_messages_since(
                                access_token,
                                folder,
                                since_iso=since_iso,
                                mailbox_email=mailbox_email,
                                next_link=next_link,
                                page_size=page_size,
                            )
                        else:
                            raise

                    for msg in page.messages:
                        msg_id = (msg.get("id") or "").strip()
                        if not msg_id:
                            continue
                        if uow.emails.get_by_graph_message_id(conn.id, msg_id) is not None:
                            continue

                        from_info = (msg.get("from") or {}).get("emailAddress") or {}
                        has_att = bool(msg.get("hasAttachments", False))
                        email_rec = uow.emails.create(
                            connection_id=conn.id,
                            graph_message_id=msg_id,
                            immutable_id=msg.get("immutableId") or msg_id,
                            folder_name=folder,
                            sender_email=from_info.get("address"),
                            sender_name=from_info.get("name"),
                            subject=msg.get("subject"),
                            received_datetime=_parse_graph_datetime(msg.get("receivedDateTime")),
                            has_attachments=has_att,
                            processing_status=ProcessingStatus.EMAIL_DETECTED,
                        )
                        emails_detected += 1

                        if has_att:
                            counts = self._process_email_attachments(
                                uow,
                                access_token=access_token,
                                conn=conn,
                                email_rec_id=email_rec.id,
                                graph_message_id=msg_id,
                                subject=email_rec.subject,
                                mailbox_email=mailbox_email,
                            )
                            attachments_found += counts["attachments_found"]
                            resumes_parsed += counts["resumes_parsed"]
                            duplicates_skipped += counts["duplicates_skipped"]
                            non_resumes_skipped += counts["non_resumes_skipped"]
                            errors += counts["errors"]
                            uow.emails.update_status(
                                email_rec.id,
                                connection_id=conn.id,
                                processing_status=(
                                    ProcessingStatus.PARSED
                                    if counts["resumes_parsed"] > 0
                                    else (
                                        ProcessingStatus.PROCESSING_FAILED
                                        if counts["errors"] > 0
                                        else ProcessingStatus.NOT_RESUME
                                    )
                                ),
                                processed_at=datetime.now(timezone.utc).replace(tzinfo=None),
                            )

                    if page.has_more and page.next_link:
                        next_link = page.next_link
                        continue

                    uow.sync_states.update_sync_state(
                        sync_state.id,
                        connection_id=conn.id,
                        sync_status=SyncStatus.IDLE,
                        last_error=None,
                    )
                    break
                folders_synced.append(folder.value)

            except GraphClientError as exc:
                errors += 1
                folder_errors += 1
                if exc.retry_after_seconds is not None:
                    max_retry_after = max(max_retry_after or 0, exc.retry_after_seconds)
                uow.sync_states.update_sync_state(
                    sync_state.id,
                    connection_id=conn.id,
                    sync_status=SyncStatus.FAILED,
                    last_error=str(exc)[:500],
                )
                uow.audit_logs.append(
                    metaforge_recruiter_id=recruiter_id,
                    operation="GRAPH_DATE_SYNC",
                    stage="SYNC",
                    status="FAILED",
                    error_code=f"GRAPH_{exc.status_code}",
                    error_message=str(exc),
                )

        if folder_errors == 0:
            uow.connections.update_status(
                conn.id,
                metaforge_recruiter_id=recruiter_id,
                connection_status=conn.connection_status,
                last_successful_sync_at=datetime.now(timezone.utc).replace(tzinfo=None),
            )
            if is_backfill:
                uow.mark_backfill_completed(conn.id, from_iso=since_iso)

        uow.audit_logs.append(
            metaforge_recruiter_id=recruiter_id,
            operation="MAILBOX_BACKFILL_COMPLETED" if is_backfill else "MAILBOX_DAILY_SYNC_COMPLETED",
            stage="SYNC",
            status="SUCCESS" if folder_errors == 0 else "PARTIAL",
        )

        return SyncRunSummary(
            connection_id=conn.id,
            metaforge_recruiter_id=recruiter_id,
            outlook_email=mailbox_email,
            folders_synced=folders_synced,
            emails_detected=emails_detected,
            attachments_found=attachments_found,
            resumes_parsed=resumes_parsed,
            duplicates_skipped=duplicates_skipped,
            non_resumes_skipped=non_resumes_skipped,
            errors=errors,
            retry_after_seconds=max_retry_after,
            partial_failure=folder_errors > 0,
        )

    def sync_recruiter_mailbox(
        self, uow: MongoOutlookUnitOfWork, recruiter_id: str
    ) -> SyncRunSummary:
        conn: Optional[OutlookConnection] = uow.connections.get_by_recruiter(recruiter_id)
        if conn is None:
            raise OutlookAuthError(
                f"No Outlook connection found for recruiter {recruiter_id}.",
                status_code=404,
            )
        if conn.connection_status != ConnectionStatus.CONNECTED or not conn.outlook_email:
            raise OutlookAuthError(
                "Recruiter mailbox is not active for synchronization.", status_code=401
            )

        access_token = self.acquire_app_access_token()
        mailbox_email = conn.outlook_email

        folders_synced: list[str] = []
        emails_detected = 0
        attachments_found = 0
        resumes_parsed = 0
        duplicates_skipped = 0
        non_resumes_skipped = 0
        errors = 0
        max_retry_after: Optional[int] = None
        folder_errors = 0

        for folder in (FolderName.INBOX, FolderName.JUNKEMAIL):
            sync_state = uow.sync_states.get_or_create(conn.id, folder)
            uow.sync_states.update_sync_state(
                sync_state.id, connection_id=conn.id, sync_status=SyncStatus.SYNCING
            )

            try:
                current_cursor = sync_state.delta_link
                while True:
                    try:
                        delta = self.graph_client.list_folder_delta(
                            access_token,
                            folder,
                            mailbox_email=mailbox_email,
                            delta_link=current_cursor,
                            max_pages=self.settings.max_delta_pages_per_chunk,
                        )
                    except GraphClientError as exc:
                        if exc.status_code == 410:
                            uow.sync_states.update_sync_state(
                                sync_state.id,
                                connection_id=conn.id,
                                sync_status=SyncStatus.EXPIRED_RESYNCING,
                                last_error="Delta link expired; performing full resync.",
                            )
                            current_cursor = None
                            delta = self.graph_client.list_folder_delta(
                                access_token,
                                folder,
                                mailbox_email=mailbox_email,
                                delta_link=None,
                                max_pages=self.settings.max_delta_pages_per_chunk,
                            )
                        else:
                            raise

                    for msg in delta.messages:
                        msg_id = (msg.get("id") or "").strip()
                        if not msg_id:
                            continue
                        if uow.emails.get_by_graph_message_id(conn.id, msg_id) is not None:
                            continue

                        from_info = (msg.get("from") or {}).get("emailAddress") or {}
                        has_att = bool(msg.get("hasAttachments", False))
                        email_rec = uow.emails.create(
                            connection_id=conn.id,
                            graph_message_id=msg_id,
                            immutable_id=msg.get("immutableId") or msg_id,
                            folder_name=folder,
                            sender_email=from_info.get("address"),
                            sender_name=from_info.get("name"),
                            subject=msg.get("subject"),
                            received_datetime=_parse_graph_datetime(msg.get("receivedDateTime")),
                            has_attachments=has_att,
                            processing_status=ProcessingStatus.EMAIL_DETECTED,
                        )
                        emails_detected += 1

                        if has_att:
                            counts = self._process_email_attachments(
                                uow,
                                access_token=access_token,
                                conn=conn,
                                email_rec_id=email_rec.id,
                                graph_message_id=msg_id,
                                subject=email_rec.subject,
                                mailbox_email=mailbox_email,
                            )
                            attachments_found += counts["attachments_found"]
                            resumes_parsed += counts["resumes_parsed"]
                            duplicates_skipped += counts["duplicates_skipped"]
                            non_resumes_skipped += counts["non_resumes_skipped"]
                            errors += counts["errors"]
                            uow.emails.update_status(
                                email_rec.id,
                                connection_id=conn.id,
                                processing_status=(
                                    ProcessingStatus.PARSED
                                    if counts["resumes_parsed"] > 0
                                    else (
                                        ProcessingStatus.PROCESSING_FAILED
                                        if counts["errors"] > 0
                                        else ProcessingStatus.NOT_RESUME
                                    )
                                ),
                                processed_at=datetime.now(timezone.utc).replace(tzinfo=None),
                            )

                    if delta.has_more and delta.next_link:
                        current_cursor = delta.next_link
                        uow.sync_states.update_sync_state(
                            sync_state.id,
                            connection_id=conn.id,
                            sync_status=SyncStatus.SYNCING,
                            delta_link=delta.next_link,
                            last_error=None,
                        )
                        continue

                    uow.sync_states.update_sync_state(
                        sync_state.id,
                        connection_id=conn.id,
                        sync_status=SyncStatus.IDLE,
                        delta_link=delta.delta_link,
                        last_error=None,
                    )
                    break
                folders_synced.append(folder.value)

            except GraphClientError as exc:
                errors += 1
                folder_errors += 1
                if exc.retry_after_seconds is not None:
                    max_retry_after = max(max_retry_after or 0, exc.retry_after_seconds)
                uow.sync_states.update_sync_state(
                    sync_state.id,
                    connection_id=conn.id,
                    sync_status=SyncStatus.FAILED,
                    last_error=str(exc)[:500],
                )
                uow.audit_logs.append(
                    metaforge_recruiter_id=recruiter_id,
                    operation="GRAPH_FOLDER_SYNC",
                    stage="SYNC",
                    status="FAILED",
                    error_code=f"GRAPH_{exc.status_code}",
                    error_message=str(exc),
                )

        uow.connections.update_status(
            conn.id,
            metaforge_recruiter_id=recruiter_id,
            connection_status=conn.connection_status,
            last_successful_sync_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        uow.audit_logs.append(
            metaforge_recruiter_id=recruiter_id,
            operation="MAILBOX_SYNC_COMPLETED",
            stage="SYNC",
            status="SUCCESS" if errors == 0 else "PARTIAL",
        )

        return SyncRunSummary(
            connection_id=conn.id,
            metaforge_recruiter_id=recruiter_id,
            outlook_email=mailbox_email,
            folders_synced=folders_synced,
            emails_detected=emails_detected,
            attachments_found=attachments_found,
            resumes_parsed=resumes_parsed,
            duplicates_skipped=duplicates_skipped,
            non_resumes_skipped=non_resumes_skipped,
            errors=errors,
            retry_after_seconds=max_retry_after,
            partial_failure=folder_errors > 0,
        )

    def _deliver_to_candidate_repository(
        self,
        uow: MongoOutlookUnitOfWork,
        *,
        conn: OutlookConnection,
        att_id: int,
        email_rec_id: int,
        attachment_name: str,
        mime_type: Optional[str],
        file_hash: str,
        parser_payload: dict[str, Any],
        default_validation_status: str,
    ) -> tuple[ProcessingStatus, str, Optional[str]]:
        res: CandidateDeliveryResult = self.candidate_sink.deliver_candidate(
            CandidateDeliveryRequest(
                metaforge_recruiter_id=conn.metaforge_recruiter_id,
                recruiter_name=conn.recruiter_name,
                outlook_email=conn.outlook_email,
                file_hash=file_hash,
                attachment_name=attachment_name,
                mime_type=mime_type,
                candidate_data=parser_payload,
            )
        )
        if res.status == "CREATED":
            uow.audit_logs.append(
                metaforge_recruiter_id=conn.metaforge_recruiter_id,
                processed_email_id=email_rec_id,
                attachment_id=att_id,
                operation="CANDIDATE_DELIVERY",
                stage="DELIVERY",
                status="SUCCESS",
                error_message=res.reason,
                execution_time_ms=res.execution_time_ms,
            )
            return ProcessingStatus.PARSED, default_validation_status, None

        if res.status == "SKIPPED_EXISTING":
            uow.audit_logs.append(
                metaforge_recruiter_id=conn.metaforge_recruiter_id,
                processed_email_id=email_rec_id,
                attachment_id=att_id,
                operation="CANDIDATE_DELIVERY",
                stage="DELIVERY",
                status="SKIPPED_EXISTING",
                error_code="EXISTING_IN_MAIN_REPO",
                error_message=res.reason,
                execution_time_ms=res.execution_time_ms,
            )
            return ProcessingStatus.PARSED, "EXISTING_IN_MAIN_REPO", res.reason

        if res.status == "RETRYABLE_FAILURE":
            uow.audit_logs.append(
                metaforge_recruiter_id=conn.metaforge_recruiter_id,
                processed_email_id=email_rec_id,
                attachment_id=att_id,
                operation="CANDIDATE_DELIVERY",
                stage="DELIVERY",
                status="RETRY_PENDING",
                error_code=f"CANDIDATE_REPO_{res.status_code}",
                error_message=res.reason,
                execution_time_ms=res.execution_time_ms,
            )
            return ProcessingStatus.RETRY_PENDING, "CANDIDATE_REPO_UNAVAILABLE", res.reason

        uow.audit_logs.append(
            metaforge_recruiter_id=conn.metaforge_recruiter_id,
            processed_email_id=email_rec_id,
            attachment_id=att_id,
            operation="CANDIDATE_DELIVERY",
            stage="DELIVERY",
            status="FAILED",
            error_code=f"CANDIDATE_REPO_{res.status_code}",
            error_message=res.reason,
            execution_time_ms=res.execution_time_ms,
        )
        return ProcessingStatus.REVIEW_REQUIRED, "CANDIDATE_REPO_REJECTED", res.reason

    def retry_failed_attachments(
        self,
        uow: MongoOutlookUnitOfWork,
        recruiter_id: str,
        *,
        max_retries: int = 3,
    ) -> dict[str, int]:
        stats = {"retried": 0, "parsed": 0, "failed": 0, "exhausted": 0}
        conn = uow.connections.get_by_recruiter(recruiter_id)
        if conn is None or conn.connection_status != ConnectionStatus.CONNECTED:
            return stats

        for att in uow.attachments.list_retryable_failed(conn.id, max_retries=max_retries):
            if (
                att.validation_status == "CANDIDATE_REPO_UNAVAILABLE"
                and isinstance(att.parser_response_json, dict)
            ):
                stats["retried"] += 1
                next_st, next_val, next_err = self._deliver_to_candidate_repository(
                    uow,
                    conn=conn,
                    att_id=att.id,
                    email_rec_id=att.processed_email_id,
                    attachment_name=att.attachment_name,
                    mime_type=att.mime_type,
                    file_hash=att.file_hash or "",
                    parser_payload=att.parser_response_json,
                    default_validation_status="VALID",
                )
                if next_st == ProcessingStatus.PARSED:
                    stats["parsed"] += 1
                    uow.attachments.update_processing_result(
                        att.id,
                        processing_status=ProcessingStatus.PARSED,
                        validation_status=next_val,
                        error_message=next_err,
                    )
                    if att.file_hash:
                        uow.dedup.mark_parsed(att.file_hash, attachment_id=att.id)
                elif next_st == ProcessingStatus.RETRY_PENDING:
                    exhausted = (att.retry_count + 1) >= max_retries
                    stats["exhausted" if exhausted else "failed"] += 1
                    uow.attachments.update_processing_result(
                        att.id,
                        processing_status=(
                            ProcessingStatus.PROCESSING_FAILED
                            if exhausted
                            else ProcessingStatus.RETRY_PENDING
                        ),
                        validation_status=next_val,
                        error_message=next_err,
                        increment_retry=True,
                    )
                else:
                    stats["failed"] += 1
                    uow.attachments.update_processing_result(
                        att.id,
                        processing_status=next_st,
                        validation_status=next_val,
                        classification=ClassificationStatus.REVIEW_REQUIRED,
                        error_message=next_err,
                    )
                continue

            if not att.storage_path:
                continue
            file_path = Path(att.storage_path)
            if not file_path.is_file():
                continue

            stats["retried"] += 1
            parser_res = self.parser_client.parse_resume(
                filename=att.attachment_name,
                content=file_path.read_bytes(),
                mime_type=att.mime_type,
            )
            if parser_res.success and parser_res.payload is not None:
                is_cand_valid, cand_err = validate_parsed_candidate(
                    parser_res.payload, attachment_filename=att.attachment_name
                )
                if is_cand_valid:
                    next_st, next_val, next_err = self._deliver_to_candidate_repository(
                        uow,
                        conn=conn,
                        att_id=att.id,
                        email_rec_id=att.processed_email_id,
                        attachment_name=att.attachment_name,
                        mime_type=att.mime_type,
                        file_hash=att.file_hash or "",
                        parser_payload=parser_res.payload,
                        default_validation_status=att.validation_status or "VALID",
                    )
                    if next_st == ProcessingStatus.PARSED:
                        stats["parsed"] += 1
                        if att.file_hash:
                            uow.dedup.mark_parsed(att.file_hash, attachment_id=att.id)
                    elif next_st == ProcessingStatus.RETRY_PENDING:
                        stats["failed"] += 1
                    uow.attachments.update_processing_result(
                        att.id,
                        processing_status=next_st,
                        validation_status=next_val,
                        parser_response_json=parser_res.payload,
                        error_message=next_err,
                        increment_retry=(next_st == ProcessingStatus.RETRY_PENDING),
                    )
                else:
                    if att.file_hash:
                        uow.dedup.release_reservation(att.file_hash)
                    uow.attachments.update_processing_result(
                        att.id,
                        processing_status=ProcessingStatus.REVIEW_REQUIRED,
                        validation_status="INVALID_PARSER_OUTPUT",
                        classification=ClassificationStatus.REVIEW_REQUIRED,
                        classification_reason=cand_err,
                        parser_response_json=parser_res.payload,
                        error_message=cand_err,
                    )
            else:
                exhausted = (att.retry_count + 1) >= max_retries
                stats["exhausted" if exhausted else "failed"] += 1
                uow.attachments.update_processing_result(
                    att.id,
                    processing_status=(
                        ProcessingStatus.PROCESSING_FAILED
                        if exhausted
                        else ProcessingStatus.PARSER_FAILED
                    ),
                    parser_response_json=parser_res.payload,
                    error_message=parser_res.error_message,
                    increment_retry=True,
                )
        return stats

    def _process_email_attachments(
        self,
        uow: MongoOutlookUnitOfWork,
        *,
        access_token: str,
        conn: OutlookConnection,
        email_rec_id: int,
        graph_message_id: str,
        subject: Optional[str],
        mailbox_email: Optional[str] = None,
    ) -> dict[str, int]:
        counts = {
            "attachments_found": 0,
            "resumes_parsed": 0,
            "duplicates_skipped": 0,
            "non_resumes_skipped": 0,
            "errors": 0,
        }
        attachments = self.graph_client.list_message_attachments(
            access_token, graph_message_id, mailbox_email=mailbox_email
        )
        for att_meta in attachments:
            att_id = (att_meta.get("id") or "").strip()
            if not att_id:
                continue
            odata_type = att_meta.get("@odata.type", "#microsoft.graph.fileAttachment")
            if "fileAttachment" not in str(odata_type):
                continue
            if uow.attachments.get_by_email_and_graph_id(email_rec_id, att_id) is not None:
                continue

            att_name = att_meta.get("name") or "attachment"
            mime_type = att_meta.get("contentType")
            raw_declared_size = att_meta.get("size")
            declared_size = int(raw_declared_size) if raw_declared_size is not None else 0

            att_rec = uow.attachments.create(
                processed_email_id=email_rec_id,
                graph_attachment_id=att_id,
                attachment_name=att_name[:255],
                attachment_type=str(odata_type)[:64],
                mime_type=mime_type[:128] if mime_type else None,
                declared_size=declared_size,
                processing_status=ProcessingStatus.ATTACHMENT_FOUND,
            )
            counts["attachments_found"] += 1

            if raw_declared_size is not None and declared_size > self.settings.max_attachment_size_bytes:
                reason = (
                    f"Declared attachment size {declared_size} bytes exceeds limit "
                    f"{self.settings.max_attachment_size_bytes} bytes."
                )
                counts["non_resumes_skipped"] += 1
                uow.attachments.update_processing_result(
                    att_rec.id,
                    processing_status=ProcessingStatus.NOT_RESUME,
                    validation_status="FILE_TOO_LARGE",
                    actual_size=declared_size,
                    classification=ClassificationStatus.NOT_RESUME,
                    classification_reason=reason,
                    error_message=reason,
                )
                continue

            try:
                content = self.graph_client.download_attachment_bytes(
                    access_token, graph_message_id, att_meta, mailbox_email=mailbox_email
                )
            except GraphClientError as exc:
                counts["errors"] += 1
                uow.attachments.update_processing_result(
                    att_rec.id,
                    processing_status=ProcessingStatus.PROCESSING_FAILED,
                    validation_status="DOWNLOAD_FAILED",
                    error_message=str(exc),
                    increment_retry=True,
                )
                continue

            validation = validate_attachment(
                att_name,
                content,
                max_size_bytes=self.settings.max_attachment_size_bytes,
                mime_type=mime_type,
            )
            if not validation.is_valid:
                counts["non_resumes_skipped"] += 1
                uow.attachments.update_processing_result(
                    att_rec.id,
                    processing_status=(
                        ProcessingStatus.REVIEW_REQUIRED
                        if validation.needs_review
                        else ProcessingStatus.NOT_RESUME
                    ),
                    validation_status=validation.status_code,
                    actual_size=validation.size_bytes,
                    file_hash=validation.sha256_hash or None,
                    classification=(
                        ClassificationStatus.REVIEW_REQUIRED
                        if validation.needs_review
                        else ClassificationStatus.NOT_RESUME
                    ),
                    classification_reason=validation.reason,
                    error_message=validation.reason,
                )
                continue

            if not uow.dedup.try_reserve_hash(validation.sha256_hash, connection_id=conn.id):
                counts["duplicates_skipped"] += 1
                dup_reason = "Duplicate resume detected globally via SHA-256 hash."
                uow.attachments.update_processing_result(
                    att_rec.id,
                    processing_status=ProcessingStatus.NOT_RESUME,
                    validation_status="DUPLICATE_HASH",
                    actual_size=validation.size_bytes,
                    file_hash=validation.sha256_hash,
                    classification=ClassificationStatus.NOT_RESUME,
                    classification_reason=dup_reason,
                )
                continue

            classification, cls_reason = classify_attachment(
                validation.safe_filename,
                subject=subject,
                extension=validation.extension,
                extracted_text=validation.extracted_text,
                is_scanned_or_image=validation.is_scanned_or_image,
            )
            if classification != ClassificationStatus.RESUME:
                uow.dedup.release_reservation(validation.sha256_hash)
                counts["non_resumes_skipped"] += 1
                stored_path: Optional[str] = None
                ext_lower = str(validation.extension or Path(validation.safe_filename).suffix).lower()
                if (
                    classification == ClassificationStatus.REVIEW_REQUIRED
                    and not validation.is_scanned_or_image
                    and ext_lower not in self._IMAGE_EXTENSIONS
                ):
                    existing_att = uow.db["outlook_email_attachments"].find_one(
                        {"file_hash": validation.sha256_hash, "storage_path": {"$ne": None}},
                        {"storage_path": 1},
                    )
                    review_path = self._write_deduplicated_attachment(
                        recruiter_id=conn.metaforge_recruiter_id,
                        connection_id=conn.id,
                        email_id=email_rec_id,
                        safe_filename=validation.safe_filename,
                        file_hash=validation.sha256_hash,
                        content=content,
                        existing_storage_path=(existing_att or {}).get("storage_path"),
                    )
                    stored_path = str(review_path)
                uow.attachments.update_processing_result(
                    att_rec.id,
                    processing_status=(
                        ProcessingStatus.REVIEW_REQUIRED
                        if classification == ClassificationStatus.REVIEW_REQUIRED
                        else ProcessingStatus.NOT_RESUME
                    ),
                    validation_status=validation.status_code,
                    actual_size=validation.size_bytes,
                    file_hash=validation.sha256_hash,
                    storage_path=stored_path,
                    classification=classification,
                    classification_reason=cls_reason,
                    error_message=cls_reason,
                )
                continue

            existing_att = uow.db["outlook_email_attachments"].find_one(
                {"file_hash": validation.sha256_hash, "storage_path": {"$ne": None}},
                {"storage_path": 1},
            )
            storage_path = self._write_deduplicated_attachment(
                recruiter_id=conn.metaforge_recruiter_id,
                connection_id=conn.id,
                email_id=email_rec_id,
                safe_filename=validation.safe_filename,
                file_hash=validation.sha256_hash,
                content=content,
                existing_storage_path=(existing_att or {}).get("storage_path"),
            )
            # Persist storage_path & file_hash BEFORE calling backend /outlook-import
            # so NestJS can find the file and link candidates.resumeFileId immediately!
            uow.attachments.update_processing_result(
                att_rec.id,
                processing_status=ProcessingStatus.PARSER_PENDING,
                validation_status=validation.status_code,
                actual_size=validation.size_bytes,
                file_hash=validation.sha256_hash,
                storage_path=str(storage_path),
                classification=ClassificationStatus.RESUME,
                classification_reason=cls_reason,
            )

            parser_res = self.parser_client.parse_resume(
                filename=validation.safe_filename,
                content=content,
                mime_type=mime_type,
            )
            if parser_res.success and parser_res.payload is not None:
                is_cand_valid, cand_err = validate_parsed_candidate(
                    parser_res.payload, attachment_filename=validation.safe_filename
                )
                if is_cand_valid:
                    next_st, next_val, next_err = self._deliver_to_candidate_repository(
                        uow,
                        conn=conn,
                        att_id=att_rec.id,
                        email_rec_id=email_rec_id,
                        attachment_name=validation.safe_filename,
                        mime_type=mime_type,
                        file_hash=validation.sha256_hash,
                        parser_payload=parser_res.payload,
                        default_validation_status=validation.status_code,
                    )
                    if next_st == ProcessingStatus.PARSED:
                        counts["resumes_parsed"] += 1
                        uow.dedup.mark_parsed(validation.sha256_hash, attachment_id=att_rec.id)
                    elif next_st == ProcessingStatus.RETRY_PENDING:
                        counts["errors"] += 1
                    else:
                        uow.dedup.release_reservation(validation.sha256_hash)
                        counts["non_resumes_skipped"] += 1

                    uow.attachments.update_processing_result(
                        att_rec.id,
                        processing_status=next_st,
                        validation_status=next_val,
                        actual_size=validation.size_bytes,
                        file_hash=validation.sha256_hash,
                        storage_path=str(storage_path),
                        classification=(
                            ClassificationStatus.REVIEW_REQUIRED
                            if next_st == ProcessingStatus.REVIEW_REQUIRED
                            else ClassificationStatus.RESUME
                        ),
                        classification_reason=cls_reason,
                        parser_response_json=parser_res.payload,
                        error_message=next_err,
                        increment_retry=(next_st == ProcessingStatus.RETRY_PENDING),
                    )
                else:
                    uow.dedup.release_reservation(validation.sha256_hash)
                    counts["non_resumes_skipped"] += 1
                    uow.attachments.update_processing_result(
                        att_rec.id,
                        processing_status=ProcessingStatus.REVIEW_REQUIRED,
                        validation_status="INVALID_PARSER_OUTPUT",
                        actual_size=validation.size_bytes,
                        file_hash=validation.sha256_hash,
                        storage_path=str(storage_path),
                        classification=ClassificationStatus.REVIEW_REQUIRED,
                        classification_reason=cand_err,
                        parser_response_json=parser_res.payload,
                        error_message=cand_err,
                    )
            else:
                uow.dedup.mark_failed(validation.sha256_hash)
                counts["errors"] += 1
                uow.attachments.update_processing_result(
                    att_rec.id,
                    processing_status=ProcessingStatus.PARSER_FAILED,
                    validation_status=validation.status_code,
                    actual_size=validation.size_bytes,
                    file_hash=validation.sha256_hash,
                    storage_path=str(storage_path),
                    classification=ClassificationStatus.RESUME,
                    classification_reason=cls_reason,
                    parser_response_json=parser_res.payload,
                    error_message=parser_res.error_message,
                    increment_retry=True,
                )

        return counts
