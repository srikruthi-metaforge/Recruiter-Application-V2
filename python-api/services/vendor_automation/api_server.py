"""FastAPI internal sidecar wrapping version_3_vendor_automation for Recruiter-Application-V2."""

from __future__ import annotations

import hmac
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

_REPO_ENV = ROOT.parents[2] / ".env" if len(ROOT.parents) >= 3 else ROOT.parent / ".env"
if _REPO_ENV.exists():
    load_dotenv(_REPO_ENV, override=False)
load_dotenv(ROOT / ".env", override=False)

from pymongo.database import Database  # noqa: E402

from vendor_sourcing.db import connect_mongo, ensure_indexes  # noqa: E402
from vendor_sourcing.dispatch.dispatch_service import (  # noqa: E402
    DispatchPermissionError,
    DispatchValidationError,
    preview_dispatch,
    retry_dispatch,
    send_dispatch,
)
from vendor_sourcing.replies.attachments.attachment_service import get_resumes_root  # noqa: E402
from vendor_sourcing.replies.pipeline import run_phase2_pipeline  # noqa: E402
from vendor_sourcing.replies.review_service import (  # noqa: E402
    confirm_requirement_candidate,
    edit_requirement_candidate,
    list_requirement_review_candidates,
    manual_entry_for_failed_resume,
    mark_vendor_candidate_submitted,
    reject_requirement_candidate,
    resolve_duplicate_decision,
    validate_vendor_candidate_for_submission,
)

_DB: Database | None = None


def _get_db() -> Database:
    global _DB
    if _DB is None:
        _DB = connect_mongo(ensure_idx=True)
    return _DB


def _verify_api_key(x_internal_api_key: str | None = Header(default=None)) -> None:
    expected = str(os.environ.get("INTERNAL_AUTOMATION_API_KEY") or "").strip()
    if not expected:
        env_val = str(
            os.environ.get("NODE_ENV")
            or os.environ.get("ENVIRONMENT")
            or os.environ.get("ENV")
            or ""
        ).strip().lower()
        if env_val in ("production", "prod"):
            raise HTTPException(
                status_code=503,
                detail="INTERNAL_AUTOMATION_API_KEY is required in production.",
            )
        return
    provided = (x_internal_api_key or "").strip()
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid internal API key")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _DB
    _DB = connect_mongo(ensure_idx=True)
    ensure_indexes(_DB)
    try:
        yield
    finally:
        if _DB is not None:
            _DB.client.close()
            _DB = None


app = FastAPI(title="MetaForge Vendor Automation API", version="1.0.0", lifespan=lifespan)


class DispatchRequest(BaseModel):
    req: dict[str, Any]
    vendors: list[dict[str, Any]]
    user_email: str
    user_role: str
    overrides: dict[str, dict[str, Any]] | None = None


class RetryRequest(BaseModel):
    comm_log_id: int
    user_email: str
    user_role: str


class ActorRequest(BaseModel):
    actor_email: str
    actor_role: str


class EditCandidateRequest(ActorRequest):
    updates: dict[str, Any]


class RejectCandidateRequest(ActorRequest):
    reason: str


class DuplicateDecisionRequest(ActorRequest):
    decision: str


class ManualEntryRequest(ActorRequest):
    fields: dict[str, Any]


class ValidateSubmissionRequest(BaseModel):
    job_id: str
    rc_id: int | None = None
    candidate_name: str | None = None
    email: str | None = None
    phone: str | None = None


class MarkSubmittedRequest(ActorRequest):
    submission_id: str | None = None


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "vendor-automation-api"}


@app.post("/dispatch/preview", dependencies=[Depends(_verify_api_key)])
def api_preview_dispatch(body: DispatchRequest) -> dict[str, Any]:
    try:
        previews = preview_dispatch(
            req=body.req,
            vendors=body.vendors,
            user_email=body.user_email,
            user_role=body.user_role,
            overrides=body.overrides,
        )
        return {"previews": previews}
    except DispatchPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DispatchValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/dispatch/send", dependencies=[Depends(_verify_api_key)])
def api_send_dispatch(body: DispatchRequest) -> dict[str, Any]:
    try:
        results = send_dispatch(
            conn=_get_db(),
            req=body.req,
            vendors=body.vendors,
            user_email=body.user_email,
            user_role=body.user_role,
            overrides=body.overrides,
        )
        return {"results": results}
    except DispatchPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DispatchValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/dispatch/retry", dependencies=[Depends(_verify_api_key)])
def api_retry_dispatch(body: RetryRequest) -> dict[str, Any]:
    try:
        return retry_dispatch(
            conn=_get_db(),
            comm_log_id=body.comm_log_id,
            user_email=body.user_email,
            user_role=body.user_role,
        )
    except DispatchPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DispatchValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/replies/sync", dependencies=[Depends(_verify_api_key)])
def api_sync_replies() -> dict[str, Any]:
    return run_phase2_pipeline(_get_db())


@app.get("/requirements/{job_id:path}/candidates", dependencies=[Depends(_verify_api_key)])
def api_list_candidates(job_id: str) -> dict[str, Any]:
    return list_requirement_review_candidates(_get_db(), job_id)


@app.patch("/candidates/{rc_id}", dependencies=[Depends(_verify_api_key)])
def api_edit_candidate(rc_id: int, body: EditCandidateRequest) -> dict[str, Any]:
    try:
        return edit_requirement_candidate(
            _get_db(),
            rc_id,
            body.updates,
            actor_email=body.actor_email,
            actor_role=body.actor_role,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/candidates/{rc_id}/confirm", dependencies=[Depends(_verify_api_key)])
def api_confirm_candidate(rc_id: int, body: ActorRequest) -> dict[str, Any]:
    try:
        return confirm_requirement_candidate(
            _get_db(),
            rc_id,
            actor_email=body.actor_email,
            actor_role=body.actor_role,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/candidates/{rc_id}/reject", dependencies=[Depends(_verify_api_key)])
def api_reject_candidate(rc_id: int, body: RejectCandidateRequest) -> dict[str, Any]:
    try:
        return reject_requirement_candidate(
            _get_db(),
            rc_id,
            reason=body.reason,
            actor_email=body.actor_email,
            actor_role=body.actor_role,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/candidates/{rc_id}/duplicate", dependencies=[Depends(_verify_api_key)])
def api_resolve_duplicate(rc_id: int, body: DuplicateDecisionRequest) -> dict[str, Any]:
    try:
        return resolve_duplicate_decision(
            _get_db(),
            rc_id,
            decision=body.decision,
            actor_email=body.actor_email,
            actor_role=body.actor_role,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/resumes/{resume_id}/manual-entry", dependencies=[Depends(_verify_api_key)])
def api_manual_entry(resume_id: int, body: ManualEntryRequest) -> dict[str, Any]:
    try:
        return manual_entry_for_failed_resume(
            _get_db(),
            resume_id,
            body.fields,
            actor_email=body.actor_email,
            actor_role=body.actor_role,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/candidates/validate-submission", dependencies=[Depends(_verify_api_key)])
def api_validate_submission(body: ValidateSubmissionRequest) -> dict[str, Any]:
    try:
        result = validate_vendor_candidate_for_submission(
            _get_db(),
            body.job_id,
            rc_id=body.rc_id,
            candidate_name=body.candidate_name,
            email=body.email,
            phone=body.phone,
        )
        return {"ok": True, "candidate": result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/candidates/{rc_id}/mark-submitted", dependencies=[Depends(_verify_api_key)])
def api_mark_submitted(rc_id: int, body: MarkSubmittedRequest) -> dict[str, Any]:
    mark_vendor_candidate_submitted(
        _get_db(),
        rc_id,
        submission_id=body.submission_id,
        actor_email=body.actor_email,
        actor_role=body.actor_role,
    )
    return {"ok": True}


@app.get("/resumes/{attachment_id}/download", dependencies=[Depends(_verify_api_key)])
def api_download_resume(attachment_id: int):
    db = _get_db()
    row = db["vendor_resume_files"].find_one({"id": attachment_id}, {"stored_path": 1, "original_filename": 1, "content_type": 1})
    if not row or not row.get("stored_path"):
        raise HTTPException(status_code=404, detail="Resume file not found")
    fpath = Path(str(row["stored_path"])).resolve()
    root = get_resumes_root().resolve()
    if root not in fpath.parents and fpath != root:
        raise HTTPException(status_code=403, detail="Invalid resume storage path")
    if not fpath.is_file():
        raise HTTPException(status_code=404, detail="Stored resume file missing on disk")
    return FileResponse(
        path=str(fpath),
        filename=str(row.get("original_filename") or fpath.name),
        media_type=str(row.get("content_type") or "application/octet-stream"),
    )
