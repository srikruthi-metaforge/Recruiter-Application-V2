"""FastAPI router for Outlook Resume Automation mounted in python-api."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import get_outlook_settings
from .models import ConnectionStatus
from .mongo_storage import MongoOutlookUnitOfWork, RecordNotFoundError, get_mongo_database
from .sync_service import OutlookAuthError, OutlookResumeSyncService

logger = logging.getLogger(__name__)

_sync_service: Optional[OutlookResumeSyncService] = None
_job_lock = threading.Lock()
_job_state: dict[str, Any] = {
    "running": False,
    "mode": None,
    "startedAt": None,
    "finishedAt": None,
    "lastResult": None,
    "lastError": None,
}


def _start_background_sync(
    *,
    mode: str,
    from_date: Optional[str] = None,
    lookback_hours: Optional[int] = None,
) -> tuple[bool, dict[str, Any]]:
    """Run backfill/daily sync on a daemon thread so huge mailboxes never hit HTTP timeout."""
    if not _job_lock.acquire(blocking=False):
        return False, dict(_job_state)

    _job_state.update(
        {
            "running": True,
            "mode": mode,
            "startedAt": datetime.now(timezone.utc).isoformat(),
            "finishedAt": None,
            "lastError": None,
        }
    )

    def _runner() -> None:
        try:
            svc = _get_service()
            uow = _get_uow()
            result = svc.sync_all_org_recruiters(
                uow,
                mode=mode,
                from_date=from_date,
                lookback_hours=lookback_hours,
            )
            _job_state["lastResult"] = result
            _job_state["lastError"] = None
        except Exception as exc:
            logger.exception("Background Outlook %s failed", mode)
            _job_state["lastError"] = str(exc)
        finally:
            _job_state["running"] = False
            _job_state["finishedAt"] = datetime.now(timezone.utc).isoformat()
            _job_lock.release()

    threading.Thread(target=_runner, name=f"outlook-{mode}-sync", daemon=True).start()
    return True, dict(_job_state)


def configure_outlook_service(in_process_parse_fn: Any) -> OutlookResumeSyncService:
    """Initialize singleton OutlookResumeSyncService wired to python-api's resume parser."""
    global _sync_service
    settings = get_outlook_settings()
    _sync_service = OutlookResumeSyncService(
        settings, in_process_parse_fn=in_process_parse_fn
    )
    return _sync_service


def _get_service() -> OutlookResumeSyncService:
    global _sync_service
    if _sync_service is None:
        _sync_service = OutlookResumeSyncService(get_outlook_settings())
    return _sync_service


def _get_uow() -> MongoOutlookUnitOfWork:
    settings = get_outlook_settings()
    db = get_mongo_database(settings.mongodb_uri, settings.mongodb_db_name)
    return MongoOutlookUnitOfWork(db)


class MailboxRegisterBody(BaseModel):
    metaforge_recruiter_id: str = Field(..., min_length=1, max_length=128)
    outlook_email: str = Field(..., min_length=3, max_length=255)
    recruiter_name: Optional[str] = Field(default=None, max_length=255)


class MailboxEmailUpdateBody(BaseModel):
    outlook_email: str = Field(..., min_length=3, max_length=255)


class MailboxStatusBody(BaseModel):
    is_active: bool


class SingleSyncBody(BaseModel):
    metaforge_recruiter_id: str = Field(..., min_length=1, max_length=128)


router = APIRouter(prefix="/v1/outlook", tags=["Outlook Resume Automation"])


def _validate_org_domain(email: str) -> str:
    settings = get_outlook_settings()
    norm = email.strip().lower()
    suffix = f"@{settings.allowed_mailbox_domain}"
    if not norm.endswith(suffix):
        raise HTTPException(
            status_code=400,
            detail=f"Only organizational mailboxes ending with {suffix} are allowed.",
        )
    return norm


@router.get("/health")
def outlook_health():
    settings = get_outlook_settings()
    svc = _get_service()
    return {
        "status": "ok",
        "enabled": settings.outlook_sync_enabled,
        "microsoftConfigured": svc.is_microsoft_configured(),
        "allowedMailboxDomain": settings.allowed_mailbox_domain,
        "parserMode": settings.resume_parser_mode,
        "candidateRepositorySyncEnabled": settings.candidate_repository_sync_enabled,
        "database": settings.mongodb_db_name,
        "backfillFromDate": settings.backfill_from_date,
        "dailyLookbackHours": settings.daily_lookback_hours,
    }


@router.get("/status")
def outlook_sync_status():
    """Return live status of any running or completed background sync/backfill."""
    return {"ok": True, **dict(_job_state)}


@router.post("/mailboxes")
def register_mailbox(body: MailboxRegisterBody):
    settings = get_outlook_settings()
    email_norm = _validate_org_domain(body.outlook_email)
    uow = _get_uow()
    conn = uow.connections.register_mailbox(
        metaforge_recruiter_id=body.metaforge_recruiter_id,
        tenant_id=settings.microsoft_tenant_id or "pending-tenant",
        outlook_email=email_norm,
        recruiter_name=body.recruiter_name,
    )
    uow.approved_mailboxes.upsert(
        email_norm,
        metaforge_recruiter_id=body.metaforge_recruiter_id,
        recruiter_name=body.recruiter_name,
        is_active=True,
    )
    return {
        "success": True,
        "data": {
            "connection_id": conn.id,
            "metaforge_recruiter_id": conn.metaforge_recruiter_id,
            "recruiter_name": conn.recruiter_name,
            "outlook_email": conn.outlook_email,
            "connection_status": conn.connection_status.value,
        },
    }


@router.patch("/mailboxes/recruiter/{recruiter_id}/email")
def update_recruiter_mailbox_email(recruiter_id: str, body: MailboxEmailUpdateBody):
    settings = get_outlook_settings()
    email_norm = _validate_org_domain(body.outlook_email)
    uow = _get_uow()
    conn = uow.connections.register_mailbox(
        metaforge_recruiter_id=recruiter_id,
        tenant_id=settings.microsoft_tenant_id or "pending-tenant",
        outlook_email=email_norm,
    )
    uow.approved_mailboxes.upsert(
        email_norm,
        metaforge_recruiter_id=recruiter_id,
        recruiter_name=conn.recruiter_name,
        is_active=True,
    )
    return {
        "success": True,
        "data": {
            "connection_id": conn.id,
            "metaforge_recruiter_id": conn.metaforge_recruiter_id,
            "outlook_email": conn.outlook_email,
            "connection_status": conn.connection_status.value,
        },
    }


@router.patch("/mailboxes/{outlook_email}/status")
def set_mailbox_status(outlook_email: str, body: MailboxStatusBody):
    email_norm = outlook_email.strip().lower()
    uow = _get_uow()
    try:
        approved = uow.approved_mailboxes.set_active(email_norm, is_active=body.is_active)
    except RecordNotFoundError:
        approved = uow.approved_mailboxes.upsert(email_norm, is_active=body.is_active)

    if approved.metaforge_recruiter_id:
        conn = uow.connections.get_by_recruiter(approved.metaforge_recruiter_id)
        if conn:
            uow.connections.update_status(
                conn.id,
                metaforge_recruiter_id=conn.metaforge_recruiter_id,
                connection_status=(
                    ConnectionStatus.CONNECTED
                    if body.is_active
                    else ConnectionStatus.DISCONNECTED
                ),
            )
    return {
        "success": True,
        "data": {"outlook_email": email_norm, "is_active": body.is_active},
    }


@router.post("/sync")
def sync_single_recruiter(body: SingleSyncBody):
    svc = _get_service()
    uow = _get_uow()
    try:
        summary = svc.sync_recruiter_mailbox(uow, body.metaforge_recruiter_id)
    except OutlookAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {
        "ok": summary.errors == 0,
        "data": {
            "connection_id": summary.connection_id,
            "metaforge_recruiter_id": summary.metaforge_recruiter_id,
            "outlook_email": summary.outlook_email,
            "folders_synced": summary.folders_synced,
            "emails_detected": summary.emails_detected,
            "attachments_found": summary.attachments_found,
            "resumes_parsed": summary.resumes_parsed,
            "duplicates_skipped": summary.duplicates_skipped,
            "non_resumes_skipped": summary.non_resumes_skipped,
            "errors": summary.errors,
        },
    }


@router.post("/sync-all")
def sync_all_recruiters(
    mode: str = Query(default="daily", pattern="^(daily|backfill)$"),
    from_date: Optional[str] = Query(default=None, alias="from"),
    lookback_hours: Optional[int] = Query(default=None, ge=1, le=720),
):
    """Trigger background daily (past 24h+buffer) or backfill sync for all active org recruiters."""
    settings = get_outlook_settings()
    if not settings.outlook_sync_enabled:
        return {
            "ok": True,
            "skipped": True,
            "reason": "OUTLOOK_RESUME_SYNC_ENABLED is false.",
        }
    started, state = _start_background_sync(
        mode=mode,
        from_date=from_date,
        lookback_hours=lookback_hours,
    )
    if not started:
        return JSONResponse(
            status_code=202,
            content={
                "ok": True,
                "skipped": True,
                "reason": "An Outlook resume sync job is already running in the background.",
                "status": state,
            },
        )
    return JSONResponse(
        status_code=202,
        content={
            "ok": True,
            "accepted": True,
            "message": f"Outlook {mode} sync started in the background.",
            "status": state,
        },
    )


@router.post("/backfill")
def trigger_backfill(
    from_date: Optional[str] = Query(default=None, alias="from"),
):
    """Manually trigger a one-time historical backfill (defaults to OUTLOOK_BACKFILL_FROM=2026-01-01)."""
    settings = get_outlook_settings()
    if not settings.outlook_sync_enabled:
        return {
            "ok": True,
            "skipped": True,
            "reason": "OUTLOOK_RESUME_SYNC_ENABLED is false.",
        }
    started, state = _start_background_sync(
        mode="backfill",
        from_date=from_date or settings.backfill_from_date,
    )
    if not started:
        return JSONResponse(
            status_code=202,
            content={
                "ok": True,
                "skipped": True,
                "reason": "An Outlook resume sync job is already running in the background.",
                "status": state,
            },
        )
    return JSONResponse(
        status_code=202,
        content={
            "ok": True,
            "accepted": True,
            "message": f"Outlook backfill from {from_date or settings.backfill_from_date} started in the background.",
            "status": state,
        },
    )


@router.get("/audit-logs")
def get_audit_logs(
    recruiter_id: str = Query(..., min_length=1),
    limit: int = Query(default=100, ge=1, le=500),
):
    uow = _get_uow()
    rows = uow.audit_logs.list_by_recruiter(recruiter_id, limit=limit)
    return {
        "success": True,
        "data": [
            {
                "id": r.id,
                "processed_email_id": r.processed_email_id,
                "attachment_id": r.attachment_id,
                "operation": r.operation,
                "stage": r.stage,
                "status": r.status,
                "error_code": r.error_code,
                "error_message": r.error_message,
                "execution_time_ms": r.execution_time_ms,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }
