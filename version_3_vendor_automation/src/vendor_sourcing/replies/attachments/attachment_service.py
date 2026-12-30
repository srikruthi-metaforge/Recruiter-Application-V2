"""Stage 3 helpers: Download, validate magic bytes/size, virus-scan, and store resumes privately."""

from __future__ import annotations

import base64
import hashlib
import io
import os
import re
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import requests

_SRC_EMAIL = Path(__file__).resolve().parents[3] / "email_extraction"
if str(_SRC_EMAIL) not in sys.path:
    sys.path.insert(0, str(_SRC_EMAIL))

from outlook_graph import GRAPH, acquire_token_from_env
from vendor_sourcing.dispatch.graph_mail import GraphMailError, _extract_graph_error

PROJECT_ROOT = Path(__file__).resolve().parents[4]
ALLOWED_RESUME_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".docx"})


def get_resumes_root() -> Path:
    raw = (
        os.environ.get("VENDOR_RESUME_STORAGE_DIR", "").strip()
        or os.environ.get("VENDOR_RESUMES_DIR", "").strip()
    )
    if raw:
        p = Path(raw)
        return p if p.is_absolute() else (PROJECT_ROOT / p)
    return PROJECT_ROOT / "data" / "resumes"


def get_max_attachment_bytes() -> int:
    try:
        mb = float(os.environ.get("VENDOR_ATTACHMENT_MAX_MB", "10"))
        return max(1, int(mb * 1024 * 1024))
    except ValueError:
        return 10 * 1024 * 1024


def is_virus_scan_enabled() -> bool:
    return os.environ.get("VIRUS_SCAN_ENABLED", "").strip().lower() in ("1", "true", "yes")


def sanitize_filename(name: str) -> str:
    base = Path(name or "resume.pdf").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return cleaned or "resume.bin"


def _decode_attachment_bytes(att: dict[str, Any]) -> bytes:
    content = att.get("contentBytes")
    if isinstance(content, (bytes, bytearray)):
        return bytes(content)
    if isinstance(content, str) and content:
        try:
            return base64.b64decode(content)
        except Exception:
            return b""
    return b""


def verify_magic_file_type(ext: str, raw_bytes: bytes) -> tuple[bool, str]:
    """Verify real file content matches .pdf or .docx."""
    if ext == ".pdf":
        if raw_bytes.lstrip()[:5] == b"%PDF-":
            return True, "ok"
        return False, "invalid_pdf_header"
    if ext == ".docx":
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                if "word/document.xml" in zf.namelist():
                    return True, "ok"
            return False, "invalid_docx_missing_document_xml"
        except Exception:
            return False, "invalid_docx_zip"
    return False, f"unsupported_extension:{ext or 'none'}"


def validate_attachment(att: dict[str, Any]) -> tuple[bool, str]:
    """Validate non-inline PDF/DOCX attachment before and after decoding."""
    if att.get("isInline"):
        return False, "inline_attachment"
    name = str(att.get("name") or "").strip()
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_RESUME_EXTENSIONS:
        return False, f"unsupported_extension:{ext or 'none'}"
    max_bytes = get_max_attachment_bytes()
    declared_size = att.get("size")
    if isinstance(declared_size, (int, float)) and declared_size > max_bytes:
        return False, "exceeds_max_size"
    raw_bytes = _decode_attachment_bytes(att)
    if not raw_bytes:
        return False, "empty_attachment"
    if len(raw_bytes) > max_bytes:
        return False, "exceeds_max_size"
    return verify_magic_file_type(ext, raw_bytes)


def fetch_graph_attachments(
    mailbox: str,
    message_id: str,
    *,
    token_provider: Callable[[], str] = acquire_token_from_env,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_retries: int = 3,
) -> list[dict[str, Any]]:
    """Fetch attachments for a Graph message with 429/503/timeout retries."""
    token = token_provider()
    mb_enc = quote(mailbox, safe="")
    msg_enc = quote(message_id, safe="")
    url = f"{GRAPH}/users/{mb_enc}/messages/{msg_enc}/attachments"
    for attempt in range(max_retries + 1):
        try:
            resp = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=25)
            if resp.ok:
                return list(resp.json().get("value") or [])
            if resp.status_code in (429, 503) and attempt < max_retries:
                try:
                    delay = max(0.0, float(resp.headers.get("Retry-After", "1")))
                except ValueError:
                    delay = 1.0
                sleep_fn(delay)
                continue
            code, msg = _extract_graph_error(resp)
            raise GraphMailError(f"Graph attachments fetch failed ({code}): {msg[:150]}", error_code=code, status_code=resp.status_code)
        except requests.Timeout:
            if attempt < max_retries:
                sleep_fn(1.0)
                continue
            raise
    return []


def scan_file_with_clamav(file_path: Path) -> tuple[str, str]:
    """
    Scan a file using ClamAV (`clamscan` or CLAMSCAN_PATH).
    Returns (scan_status, detail):
      - ('clean', 'ok')
      - ('infected', '<reason>')
      - ('scan_error', '<reason>')
    """
    clam_bin = os.environ.get("CLAMSCAN_PATH", "clamscan").strip() or "clamscan"
    try:
        proc = subprocess.run(
            [clam_bin, "--no-summary", str(file_path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode == 0:
            return "clean", "ok"
        if proc.returncode == 1:
            return "infected", (proc.stdout or "virus_detected").strip()[:180]
        return "scan_error", (proc.stderr or f"clamscan_exit_{proc.returncode}").strip()[:180]
    except Exception as exc:
        return "scan_error", str(exc)[:180]


def store_attachment_privately(
    att: dict[str, Any],
    *,
    requirement_id: str | None,
    vendor_id: int | None,
) -> dict[str, Any]:
    """Validate and persist a content-addressed resume (<root>/<sha256><ext>) outside ui/static/."""
    ok, reason = validate_attachment(att)
    if not ok:
        raise ValueError(reason)

    raw_bytes = _decode_attachment_bytes(att)
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    orig_name = sanitize_filename(str(att.get("name") or "resume.pdf"))
    ext = Path(orig_name).suffix.lower()

    root = get_resumes_root()
    root.mkdir(parents=True, exist_ok=True)
    target_path = root / f"{sha256}{ext}"
    if not target_path.is_file():
        target_path.write_bytes(raw_bytes)

    return {
        "original_filename": str(att.get("name") or orig_name),
        "stored_path": str(target_path),
        "content_type": str(att.get("contentType") or "application/octet-stream"),
        "file_size": len(raw_bytes),
        "sha256": sha256,
    }


def _is_file_shared_by_other_clean_row(
    conn: Any,
    file_path: Path,
    *,
    exclude_row_id: int | None = None,
) -> bool:
    if conn is None:
        return False
    query: dict[str, Any] = {
        "stored_path": str(file_path),
        "scan_status": {"$ne": "infected"},
        "processing_status": {"$ne": "skipped"},
    }
    if exclude_row_id is not None:
        query["id"] = {"$ne": exclude_row_id}
    return conn["vendor_resume_files"].count_documents(query) > 0


def quarantine_file(
    file_path: Path,
    *,
    conn: Any = None,
    exclude_row_id: int | None = None,
) -> Path:
    """Move an infected file into private quarantined/ subfolder unless another clean row still references it."""
    q_dir = get_resumes_root() / "quarantined"
    q_dir.mkdir(parents=True, exist_ok=True)
    dest = q_dir / file_path.name
    if file_path.is_file():
        if _is_file_shared_by_other_clean_row(conn, file_path, exclude_row_id=exclude_row_id):
            import shutil

            shutil.copy2(file_path, dest)
        else:
            file_path.replace(dest)
    return dest


def safe_remove_resume_file(conn: Any, rf_id: int) -> bool:
    """Delete stored_path on disk ONLY if no other vendor_resume_files row references it."""
    row = conn["vendor_resume_files"].find_one({"id": rf_id}, {"stored_path": 1})
    if not row or not row.get("stored_path"):
        return False
    fpath = Path(row["stored_path"])
    other = conn["vendor_resume_files"].count_documents(
        {"stored_path": str(fpath), "id": {"$ne": rf_id}}
    )
    if other > 0:
        return False
    if fpath.is_file():
        fpath.unlink()
        return True
    return False
