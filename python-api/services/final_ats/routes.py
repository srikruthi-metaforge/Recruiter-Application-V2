"""FastAPI routes exposing the Final-ATS engine."""

from __future__ import annotations

from typing import Any, Optional

from anyio import CapacityLimiter, to_thread
from functools import partial

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from .standalone.pipeline import standalone_scores
from .selection import configured_engine, portal_score
from .review import fingerprint, REVIEW_REVISION
from .weight_profile import active_weights, weight_revision
from .v4 import REVISION as V4_REVISION
from services.final_ats.service import (
    extract_text_from_bytes,
    get_capabilities,
    run_final_ats,
)

router = APIRouter(prefix="/v1/final-ats")
_scoring_limit = CapacityLimiter(2)


@router.get("/health")
def final_ats_health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "final-ats-engine",
        "capabilities": get_capabilities(),
        "configured_engine": configured_engine(),
        "scoring_revision": V4_REVISION if configured_engine() == "v4" else weight_revision(active_weights()),
    }


@router.post("/extract-text")
async def extract_text(file: UploadFile = File(...)) -> dict[str, Any]:
    filename = file.filename or "document.txt"
    data = await file.read()
    try:
        text = extract_text_from_bytes(data, filename)
        return {"success": True, "filename": filename, "text": text, "chars": len(text)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to read {filename}: {exc}") from exc


@router.post("/score")
async def score_resume(
    resume: Optional[UploadFile] = File(default=None),
    jdFile: Optional[UploadFile] = File(default=None),
    resumeText: Optional[str] = Form(default=None),
    jdText: Optional[str] = Form(default=None),
    jobTitleKeywords: Optional[str] = Form(default=None),
    useLlm: Optional[str] = Form(default="false"),
) -> dict[str, Any]:
    try:
        resolved_resume = (resumeText or "").strip()
        if resume is not None:
            r_bytes = await resume.read()
            if r_bytes:
                resolved_resume = extract_text_from_bytes(r_bytes, resume.filename or "resume.pdf")
        if not resolved_resume:
            raise HTTPException(status_code=400, detail="Provide a resume file (PDF/DOCX/DOC/TXT) or resume text.")

        resolved_jd = (jdText or "").strip()
        if jdFile is not None:
            j_bytes = await jdFile.read()
            if j_bytes:
                resolved_jd = extract_text_from_bytes(j_bytes, jdFile.filename or "jd.pdf")
        if not resolved_jd:
            raise HTTPException(status_code=400, detail="Provide a JD file (PDF/DOCX/DOC/TXT) or manual JD text.")

        title_kw = [k.strip() for k in (jobTitleKeywords or "").split(",") if k.strip()]
        want_llm = str(useLlm or "").lower() in ("1", "true", "yes")
        score = partial(
            run_final_ats,
            resume_text=resolved_resume,
            jd_text=resolved_jd,
            job_title_keywords=title_kw,
            use_llm=want_llm,
        )
        result = await to_thread.run_sync(score, limiter=_scoring_limit)
        # Keep legacy diagnostics separate from the uncapped standalone score.
        result["standalone"] = await to_thread.run_sync(
            standalone_scores, resolved_resume, resolved_jd, title_kw, limiter=_scoring_limit
        )
        result["portal"] = await to_thread.run_sync(
            portal_score, resolved_resume, resolved_jd, result["standalone"], limiter=_scoring_limit
        )
        if result["portal"]["engine"] in ("v3.1", "v4"):
            result["review"] = {
                "resume_hash": fingerprint(resolved_resume),
                "jd_hash": fingerprint(resolved_jd),
                "components": result["portal"]["components"],
                "revision": result["portal"].get("scoring_revision", REVIEW_REVISION),
            }
        return {"success": True, "data": result}
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ATS scoring failed: {exc}") from exc
