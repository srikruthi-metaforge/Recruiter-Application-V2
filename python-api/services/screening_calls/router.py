"""Bonvoice screening call recording downloader & Gemini transcription/extraction router."""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

_LOG = logging.getLogger("screening_calls")

router = APIRouter(prefix="/v1/screening", tags=["Screening Calls"])

_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_BASE_DIR = Path(__file__).resolve().parent.parent.parent


class ScreeningQuestionInput(BaseModel):
    id: str
    order: int = 1
    label: str = ""
    fieldKey: str = ""
    prompt: str = ""


class ProcessRecordingRequest(BaseModel):
    callId: str = Field(..., min_length=1)
    recordingUrl: str = Field(..., min_length=5)
    questions: List[ScreeningQuestionInput] = Field(default_factory=list)
    candidateName: str = ""
    roleTitle: str = ""


def _recordings_dir() -> Path:
    raw = (os.environ.get("SCREENING_RECORDINGS_DIR") or "").strip()
    if raw:
        p = Path(raw)
        target = p if p.is_absolute() else (_BASE_DIR / p)
    else:
        target = _BASE_DIR / "data" / "recordings"
    target.mkdir(parents=True, exist_ok=True)
    return target


def _guess_extension(url: str, content_type: str) -> str:
    ct = (content_type or "").split(";")[0].strip().lower()
    mapping = {
        "audio/mpeg": ".mp3",
        "audio/mp3": ".mp3",
        "audio/wav": ".wav",
        "audio/x-wav": ".wav",
        "audio/ogg": ".ogg",
        "audio/mp4": ".m4a",
        "audio/x-m4a": ".m4a",
        "audio/webm": ".webm",
    }
    if ct in mapping:
        return mapping[ct]
    path_ext = os.path.splitext(urlparse(url).path)[1].lower()
    if path_ext in (".mp3", ".wav", ".ogg", ".m4a", ".webm", ".aac"):
        return path_ext
    return ".mp3"


def _extract_json_block(text: str) -> Dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except Exception:
        m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if m:
            return json.loads(m.group(0))
        raise ValueError("Model response did not contain valid JSON.")


async def _download_recording(call_id: str, url: str) -> tuple[Path, bytes, str]:
    headers: Dict[str, str] = {}
    api_key = (os.environ.get("BONVOICE_API_KEY") or "").strip()
    if api_key and "bonvoice" in url.lower():
        headers["Authorization"] = f"Bearer {api_key}"

    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
        resp = await client.get(url, headers=headers)
        if resp.status_code >= 400:
            raise HTTPException(
                status_code=502,
                detail=f"Failed to download recording (HTTP {resp.status_code}).",
            )
        content = resp.content
        if not content:
            raise HTTPException(status_code=502, detail="Downloaded recording was empty.")
        content_type = resp.headers.get("content-type", "") or mimetypes.guess_type(url)[0] or "audio/mpeg"
        mime_clean = content_type.split(";")[0].strip().lower() or "audio/mpeg"
        ext = _guess_extension(url, mime_clean)
        safe_id = _SAFE_ID_RE.sub("_", call_id).strip("_")[:120] or "recording"
        target_path = _recordings_dir() / f"{safe_id}{ext}"
        target_path.write_bytes(content)
        return target_path, content, mime_clean


async def _transcribe_and_extract_gemini(
    audio_bytes: bytes,
    mime_type: str,
    questions: List[ScreeningQuestionInput],
    candidate_name: str,
    role_title: str,
) -> Dict[str, Any]:
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    model = (
        os.environ.get("SCREENING_GEMINI_MODEL")
        or os.environ.get("GEMINI_MODEL")
        or os.environ.get("GEMINI_RESUME_MODEL")
        or "gemini-3.1-flash-lite"
    ).strip()

    questions_block = "\n".join(
        f"{idx + 1}. id={q.id} | label={q.label} | fieldKey={q.fieldKey} | prompt={q.prompt}"
        for idx, q in enumerate(questions)
    )

    instruction = f"""You are a recruitment screening call analyst.
Listen to this automated outbound screening call recording for candidate "{candidate_name or 'Unknown'}" regarding role "{role_title or 'Open Role'}".

Return ONLY a valid JSON object with this exact shape (no markdown fences):
{{
  "transcript": "Full verbatim transcript of the call",
  "answers": [
    {{
      "questionId": "<exact id>",
      "order": 1,
      "label": "<label>",
      "fieldKey": "<fieldKey>",
      "prompt": "<prompt>",
      "answer": "<concise candidate answer or 'Not answered'>"
    }}
  ],
  "extracted": {{
    "available": "yes | no | callback | unknown",
    "callbackTime": null,
    "noticePeriodDays": null,
    "currentCtc": null,
    "expectedCtc": null,
    "preferredLocation": null,
    "workModeOk": null
  }},
  "summaryNotes": "2-3 short bullet/sentence summary for the recruiter"
}}

Map the candidate's spoken responses to these exact configured questions:
{questions_block}

Rules:
- Do NOT hallucinate numbers or CTC values not clearly stated.
- If a question was not answered or unclear, write "Not answered".
- Set noticePeriodDays to an integer (e.g. 0 for immediate, 30 for 1 month, 60 for 2 months) or null.
- Set workModeOk to true, false, or null.
"""

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": instruction},
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": base64.b64encode(audio_bytes).decode("ascii"),
                        }
                    },
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(url, params={"key": api_key}, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"Gemini HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()

    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini returned no candidates.")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    raw_text = "".join(str(p.get("text") or "") for p in parts)
    return _extract_json_block(raw_text)


@router.post("/process-recording")
async def process_recording(body: ProcessRecordingRequest):
    saved_path, audio_bytes, mime_type = await _download_recording(body.callId, body.recordingUrl)
    _LOG.info("Saved screening recording callId=%s path=%s bytes=%d", body.callId, saved_path, len(audio_bytes))

    try:
        parsed = await _transcribe_and_extract_gemini(
            audio_bytes=audio_bytes,
            mime_type=mime_type,
            questions=body.questions,
            candidate_name=body.candidateName,
            role_title=body.roleTitle,
        )
        return {
            "ok": True,
            "recordingPath": str(saved_path),
            "mimeType": mime_type,
            "transcript": parsed.get("transcript") or "",
            "answers": parsed.get("answers") or [],
            "extracted": parsed.get("extracted") or None,
            "summaryNotes": parsed.get("summaryNotes") or "",
            "warning": None,
        }
    except Exception as err:
        warn = f"Recording saved, but transcription skipped/failed: {err}"
        _LOG.warning(warn)
        return {
            "ok": True,
            "recordingPath": str(saved_path),
            "mimeType": mime_type,
            "transcript": "",
            "answers": [
                {
                    "questionId": q.id,
                    "order": q.order,
                    "label": q.label,
                    "fieldKey": q.fieldKey,
                    "prompt": q.prompt,
                    "answer": "",
                }
                for q in body.questions
            ],
            "extracted": None,
            "summaryNotes": "",
            "warning": warn,
        }
