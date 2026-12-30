import asyncio
import hmac
import os
from typing import List, Optional

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from src.ai.config import config, get_ai_model_label, parse_port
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

MAX_BULK_FILES = 5

app = FastAPI(
    title="MetaForge Resume Parser API",
    version="2.0.0",
    description="FastAPI microservice for single and bulk resume parsing with Gemini AI + deterministic fallback.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[config.corsOrigin] if config.corsOrigin != "*" else ["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def verify_api_key(x_api_key: Optional[str] = Header(default=None, alias="X-API-Key")) -> None:
    expected = (os.environ.get("RESUME_PARSER_API_KEY") or "").strip()
    if not expected:
        return
    provided = (x_api_key or "").strip()
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")


def _validate_filename(filename: str) -> Optional[str]:
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        return (
            f"File format {ext} is not supported. "
            "Supported: PDF, DOCX, DOC, TXT, and common image formats."
        )
    return None


@app.get("/health", tags=["Health"])
@app.get("/api/resume/health", tags=["Health"], include_in_schema=False)
async def health():
    ai_available = is_metaforge_parser_available()
    suspended_reason = get_ai_parsing_suspended_reason()
    mode = "hybrid-ai-with-fallback" if (ai_available and not suspended_reason) else "local-deterministic"
    return {
        "status": "ok",
        "service": "resume-parser-fastapi",
        "aiParserAvailable": ai_available,
        "aiSuspendedNotice": suspended_reason,
        "mode": mode,
    }


@app.post("/v1/resume/parse", tags=["Resume Parsing"], dependencies=[Depends(verify_api_key)])
@app.post("/parse", tags=["Resume Parsing"], include_in_schema=False, dependencies=[Depends(verify_api_key)])
@app.post("/api/resume/parse", tags=["Resume Parsing"], include_in_schema=False, dependencies=[Depends(verify_api_key)])
async def parse_single(resume: UploadFile = File(...)):
    filename = resume.filename or "resume.pdf"
    ext_err = _validate_filename(filename)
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
        return {
            "success": True,
            "message": "Resume parsed successfully",
            "data": parsed,
        }
    except Exception as err:
        return JSONResponse(
            status_code=500,
            content={"success": False, "message": str(err) or "Failed to parse resume"},
        )


@app.post("/v1/resume/parse/bulk", tags=["Resume Parsing"], dependencies=[Depends(verify_api_key)])
@app.post("/parse/bulk", tags=["Resume Parsing"], include_in_schema=False, dependencies=[Depends(verify_api_key)])
@app.post("/api/resume/parse/bulk", tags=["Resume Parsing"], include_in_schema=False, dependencies=[Depends(verify_api_key)])
async def parse_bulk(resumes: List[UploadFile] = File(...)):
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
        ext_err = _validate_filename(filename)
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


if __name__ == "__main__":
    import uvicorn

    port = parse_port(os.environ.get("PORT"), default=8002)
    ai_available = is_metaforge_parser_available()
    print("=======================================================")
    print(f"Resume Parser FastAPI running on http://127.0.0.1:{port}")
    print(f"AI Engine: {get_ai_model_label()} (Active)" if ai_available else "Local Deterministic Fallback")
    print(f"Health Check: http://127.0.0.1:{port}/health")
    print(f"Swagger Docs: http://127.0.0.1:{port}/docs")
    print("Endpoints:")
    print(f'  POST http://127.0.0.1:{port}/v1/resume/parse      (form-data field: "resume")')
    print(f'  POST http://127.0.0.1:{port}/v1/resume/parse/bulk (form-data field: "resumes")')
    print("=======================================================")
    uvicorn.run("src.server:app", host="127.0.0.1", port=port, workers=1)
