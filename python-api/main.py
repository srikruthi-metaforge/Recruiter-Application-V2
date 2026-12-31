"""Unified MetaForge Python FastAPI Server (single folder, single .env, single port).

Combines:
1. Mail Extraction   -> POST /v1/mail/sync
2. Resume Parser     -> POST /v1/resume/parse , POST /v1/resume/parse/bulk
3. JD Parser         -> POST /api/analyze , POST /api/email/headers , POST /api/corrections , GET /api/feedback/stats
4. Outlook Resume Automation -> POST /v1/outlook/sync-all , POST /v1/outlook/sync , POST /v1/outlook/mailboxes
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator, List, Literal, Optional

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
ROOT_ENV_PATH = BASE_DIR.parent / ".env"
if ROOT_ENV_PATH.exists():
    load_dotenv(ROOT_ENV_PATH, override=False)
load_dotenv(BASE_DIR / ".env", override=False)

# Isolate internal service packages cleanly (resume uses `src/`, JD uses `app/`, vendor uses `vendor_sourcing/`).
RESUME_DIR = BASE_DIR / "services" / "resume_parser"
JD_DIR = BASE_DIR / "services" / "jd_parser"
VENDOR_DIR = BASE_DIR / "services" / "vendor_automation"
VENDOR_SRC_DIR = VENDOR_DIR / "src"
for p in (str(BASE_DIR), str(RESUME_DIR), str(JD_DIR), str(VENDOR_SRC_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

# --- Mail extraction service ---
from services.mail_extraction.config import resolve_mail_runtime, settings as mail_settings
from services.mail_extraction.mail_runner import MailSyncRequest, run_mail_sync

# --- Resume parser service (`src/`) ---
from src.ai.config import config as resume_config
from src.metaforgeParser import (
    get_ai_parsing_suspended_reason,
    is_metaforge_parser_available,
    parse_resume_buffer,
    parse_resume_buffers_bulk,
)
from src.routes.resumeParserRouter import (
    ALLOWED_EXTENSIONS,
    MAX_FILE_SIZE,
    TIMEOUT_BULK_SECONDS,
    TIMEOUT_PARSE_SECONDS,
)

# --- JD parser service (`app/`) ---
from app.api.v1.analyze import router as jd_analyze_router
from app.api.v1.corrections import router as jd_corrections_router
from app.api.v1.email import router as jd_email_router
from app.api.v1.feedback import router as jd_feedback_router
from app.config import settings as jd_settings
from app.db.session import async_engine

# --- Final-ATS engine ---
from services.final_ats.routes import final_ats_health, router as final_ats_router

# --- Outlook resume automation service ---
from services.outlook_resume_automation.config import get_outlook_settings
from services.outlook_resume_automation.router import (
    configure_outlook_service,
    router as outlook_router,
)

# --- Vendor sourcing automation service (mounted at /v1/vendor) ---
from services.vendor_automation.api_server import app as vendor_app

# --- Bonvoice screening call recording processor ---
from services.screening_calls.router import router as screening_router

configure_outlook_service(parse_resume_buffer)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
_LOG = logging.getLogger("python_api")

MAX_BULK_FILES = 5


def _is_production_env() -> bool:
    env_val = (
        os.environ.get("NODE_ENV")
        or os.environ.get("ENVIRONMENT")
        or os.environ.get("ENV")
        or ""
    ).strip().lower()
    return env_val in ("production", "prod")


def verify_api_key(x_api_key: Optional[str] = Header(default=None, alias="X-API-Key")) -> None:
    expected = (os.environ.get("PYTHON_API_KEY") or "").strip()
    if not expected:
        if _is_production_env():
            raise HTTPException(status_code=503, detail="PYTHON_API_KEY is required in production.")
        return
    provided = (x_api_key or "").strip()
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")


def _validate_resume_filename(filename: str) -> Optional[str]:
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        return (
            f"File format {ext} is not supported. "
            "Supported: PDF, DOCX, DOC, TXT, and common image formats."
        )
    return None


class MailSyncBody(BaseModel):
    mode: Literal["sync", "historical"] = "sync"
    limit: int = Field(default=25, ge=1, le=500)
    days: int = Field(default=2, ge=1, le=30)
    timezone: str = "Asia/Kolkata"
    force: bool = False


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    from services.final_ats.semantic import local_model
    if local_model() is None:
        _LOG.warning("Final-ATS ONNX model unavailable. Check semantic status on score results.")
    yield
    await async_engine.dispose()


app = FastAPI(
    title="MetaForge Unified Python API",
    description="Single FastAPI server for Mail Extraction, Resume Parsing, and JD Parsing.",
    version="2.0.0",
    docs_url="/docs" if jd_settings.ENABLE_DOCS else None,
    redoc_url="/redoc" if jd_settings.ENABLE_DOCS else None,
    openapi_url="/openapi.json" if jd_settings.ENABLE_DOCS else None,
    lifespan=lifespan,
)

cors_raw = (os.environ.get("CORS_ORIGINS") or "*").strip()
allow_origins = ["*"] if cors_raw == "*" else [o.strip() for o in cors_raw.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", tags=["Health"])
def root():
    return {
        "service": "metaforge-unified-python-api",
        "status": "ok",
        "docs": "/docs",
        "health": "/health",
        "endpoints": {
            "mail_sync": "POST /v1/mail/sync",
            "resume_parse": "POST /v1/resume/parse",
            "resume_parse_bulk": "POST /v1/resume/parse/bulk",
            "jd_analyze": "POST /api/analyze",
            "jd_email_headers": "POST /api/email/headers",
            "outlook_sync_all": "POST /v1/outlook/sync-all",
            "outlook_sync": "POST /v1/outlook/sync",
            "outlook_mailboxes": "POST /v1/outlook/mailboxes",
        },
    }


@app.get("/health", tags=["Health"])
@app.get("/api/resume/health", tags=["Health"], include_in_schema=False)
def health():
    mail_runtime = resolve_mail_runtime()
    ai_available = is_metaforge_parser_available()
    suspended = get_ai_parsing_suspended_reason()
    return {
        "status": "ok",
        "service": "metaforge-unified-python-api",
        "services": {
            "mail_extraction": {
                "pipeline": "ready" if mail_runtime else "missing",
                "mail_dir": str(mail_runtime[0]) if mail_runtime else None,
                "metaforge_api_url": mail_settings.metaforge_api_url,
            },
            "resume_parser": {
                "status": "ok",
                "aiParserAvailable": ai_available,
                "aiSuspendedNotice": suspended,
                "mode": "hybrid-ai-with-fallback" if (ai_available and not suspended) else "local-deterministic",
            },
            "jd_parser": {
                "status": "ok",
                "geminiConfigured": bool((jd_settings.GEMINI_API_KEY or "").strip()),
            },
            "final_ats": final_ats_health(),
            "outlook_resume_automation": {
                "status": "ok",
                "enabled": get_outlook_settings().outlook_sync_enabled,
                "parserMode": get_outlook_settings().resume_parser_mode,
                "database": get_outlook_settings().mongodb_db_name,
            },
            "vendor_automation": {
                "status": "ok",
                "prefix": "/v1/vendor",
            },
            "screening_calls": {
                "status": "ok",
                "prefix": "/v1/screening",
            },
        },
    }


# ---------------------------------------------------------------------------
# 1. Mail Extraction
# ---------------------------------------------------------------------------
@app.post("/v1/mail/sync", tags=["Mail Extraction"], dependencies=[Depends(verify_api_key)])
def mail_sync(body: MailSyncBody):
    _LOG.info(
        "mail/sync requested mode=%s limit=%s days=%s force=%s",
        body.mode,
        body.limit,
        body.days,
        body.force,
    )
    result = run_mail_sync(
        MailSyncRequest(
            mode=body.mode,
            limit=body.limit,
            days=body.days,
            timezone=body.timezone,
            force=body.force,
        )
    )
    return {
        "ok": result.ok,
        "exitCode": result.exit_code,
        "timedOut": result.timed_out,
        "result": result.result,
        "message": result.message,
        "args": result.args,
        "cwd": result.cwd,
        "stdoutTail": result.stdout_tail,
        "stderrTail": result.stderr_tail,
    }


# ---------------------------------------------------------------------------
# 2. Resume Parser
# ---------------------------------------------------------------------------
@app.post("/v1/resume/parse", tags=["Resume Parser"], dependencies=[Depends(verify_api_key)])
@app.post("/parse", tags=["Resume Parser"], include_in_schema=False, dependencies=[Depends(verify_api_key)])
@app.post("/api/resume/parse", tags=["Resume Parser"], include_in_schema=False, dependencies=[Depends(verify_api_key)])
async def parse_single_resume(resume: UploadFile = File(...)):
    filename = resume.filename or "resume.pdf"
    ext_err = _validate_resume_filename(filename)
    if ext_err:
        return JSONResponse(status_code=400, content={"success": False, "message": ext_err})

    file_bytes = await resume.read()
    if not file_bytes:
        return JSONResponse(
            status_code=400,
            content={"success": False, "message": 'Resume file is required under form field "resume"'},
        )
    if len(file_bytes) > MAX_FILE_SIZE:
        return JSONResponse(status_code=413, content={"success": False, "message": "File too large"})

    try:
        async with asyncio.timeout(TIMEOUT_PARSE_SECONDS):
            parsed = await parse_resume_buffer(file_bytes, filename)
        return {"success": True, "message": "Resume parsed successfully", "data": parsed}
    except Exception as err:
        return JSONResponse(
            status_code=500,
            content={"success": False, "message": str(err) or "Failed to parse resume"},
        )


@app.post("/v1/resume/parse/bulk", tags=["Resume Parser"], dependencies=[Depends(verify_api_key)])
@app.post("/parse/bulk", tags=["Resume Parser"], include_in_schema=False, dependencies=[Depends(verify_api_key)])
@app.post("/api/resume/parse/bulk", tags=["Resume Parser"], include_in_schema=False, dependencies=[Depends(verify_api_key)])
async def parse_bulk_resumes(resumes: List[UploadFile] = File(...)):
    if not resumes:
        return JSONResponse(
            status_code=400,
            content={"success": False, "message": 'At least one resume file is required under form field "resumes"'},
        )
    if len(resumes) > MAX_BULK_FILES:
        return JSONResponse(
            status_code=400,
            content={"success": False, "message": f"Maximum {MAX_BULK_FILES} resumes allowed per batch upload"},
        )

    inputs_to_parse = []
    file_metadata = []

    for file_item in resumes:
        filename = file_item.filename or "resume.pdf"
        ext_err = _validate_resume_filename(filename)
        if ext_err:
            file_metadata.append({
                "type": "error",
                "item": {"sourceFile": filename, "status": "error", "error": ext_err},
            })
            continue
        file_bytes = await file_item.read()
        if len(file_bytes) > MAX_FILE_SIZE:
            file_metadata.append({
                "type": "error",
                "item": {"sourceFile": filename, "status": "error", "error": "File too large"},
            })
            continue
        idx = len(inputs_to_parse)
        inputs_to_parse.append({"buffer": file_bytes, "filename": filename})
        file_metadata.append({"type": "parse", "index": idx})

    try:
        if inputs_to_parse:
            async with asyncio.timeout(TIMEOUT_BULK_SECONDS):
                parsed_results = await parse_resume_buffers_bulk(inputs_to_parse)
        else:
            parsed_results = []

        results = [
            meta["item"] if meta["type"] == "error" else parsed_results[meta["index"]]
            for meta in file_metadata
        ]
        used_legacy = any(
            r.get("status") == "done" and r.get("data", {}).get("parser") == "legacy"
            for r in results
        )
        ai_notice = get_ai_parsing_suspended_reason()
        parser_label = (
            "metaforge"
            if (is_metaforge_parser_available() and not used_legacy and not ai_notice)
            else "legacy"
        )
        return {
            "success": True,
            "message": "Bulk resume parse completed",
            "count": len(results),
            "parser": parser_label,
            "notice": ai_notice,
            "results": results,
        }
    except Exception as err:
        return JSONResponse(
            status_code=500,
            content={"success": False, "message": str(err) or "Bulk resume parse failed"},
        )


# ---------------------------------------------------------------------------
# 3. JD Parser
# ---------------------------------------------------------------------------
jd_deps = [Depends(verify_api_key)]
app.include_router(jd_analyze_router, tags=["JD Parser"], dependencies=jd_deps)
app.include_router(jd_email_router, tags=["JD Parser"], dependencies=jd_deps)
app.include_router(jd_corrections_router, tags=["JD Parser"], dependencies=jd_deps)
app.include_router(jd_feedback_router, tags=["JD Parser"], dependencies=jd_deps)

# ---------------------------------------------------------------------------
# 4. Outlook Resume Automation
# ---------------------------------------------------------------------------
app.include_router(outlook_router, dependencies=[Depends(verify_api_key)])

# Final ATS scoring engine
app.include_router(final_ats_router, tags=["Final ATS"], dependencies=jd_deps)

# 6. Bonvoice screening call recording processor
app.include_router(screening_router, dependencies=jd_deps)

# 5. Vendor sourcing automation (single port 8000, zero route collisions)
app.mount("/v1/vendor", vendor_app)


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PYTHON_API_PORT", os.environ.get("PORT", "8000")))
    host = os.environ.get("HOST", "127.0.0.1")
    uvicorn.run("main:app", host=host, port=port, workers=1)
