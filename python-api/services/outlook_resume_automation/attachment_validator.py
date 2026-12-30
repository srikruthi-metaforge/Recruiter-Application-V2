"""Stateless attachment validation, integrity/encoding inspection, SHA-256 hashing,
hybrid resume classification, and post-parsing candidate validation."""

import hashlib
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from charset_normalizer import from_bytes as detect_charset
from .models import ClassificationStatus

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    fitz = None  # type: ignore[assignment]

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]

# Safe limits to guard against zip bombs, image bombs, and slow PDFs
MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_PDF_INSPECT_PAGES = 10
MAX_IMAGE_PIXELS = 40_000_000
MAX_INSPECT_TEXT_CHARS = 30_000

ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pdf",
        ".doc",
        ".docx",
        ".txt",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".bmp",
        ".tif",
        ".tiff",
    }
)

_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
)

_DANGEROUS_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".exe",
        ".dll",
        ".bat",
        ".cmd",
        ".ps1",
        ".vbs",
        ".js",
        ".jse",
        ".msi",
        ".scr",
        ".jar",
        ".hta",
        ".sh",
        ".svg",
        ".docm",
        ".xlsm",
        ".pptm",
    }
)

_ALLOWED_MIME_BY_EXT: dict[str, frozenset[str]] = {
    ".pdf": frozenset({"application/pdf", "application/x-pdf", "application/octet-stream"}),
    ".doc": frozenset({"application/msword", "application/vnd.ms-word", "application/octet-stream"}),
    ".docx": frozenset(
        {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/zip",
            "application/octet-stream",
        }
    ),
    ".txt": frozenset({"text/plain", "application/octet-stream"}),
    ".png": frozenset({"image/png", "application/octet-stream"}),
    ".jpg": frozenset({"image/jpeg", "image/jpg", "application/octet-stream"}),
    ".jpeg": frozenset({"image/jpeg", "image/jpg", "application/octet-stream"}),
    ".webp": frozenset({"image/webp", "application/octet-stream"}),
    ".bmp": frozenset({"image/bmp", "image/x-ms-bmp", "application/octet-stream"}),
    ".tif": frozenset({"image/tiff", "application/octet-stream"}),
    ".tiff": frozenset({"image/tiff", "application/octet-stream"}),
}

_DISGUISED_EXECUTABLE_PREFIXES: tuple[bytes, ...] = (
    b"MZ",                  # PE / Windows EXE / DLL
    b"\x7fELF",             # Linux ELF
    b"#!",                  # Shell / script shebang
    b"\xfe\xed\xfa\xce",    # Mach-O 32-bit
    b"\xfe\xed\xfa\xcf",    # Mach-O 64-bit
    b"\xcf\xfa\xed\xfe",    # Mach-O 64-bit little-endian
    b"\xca\xfe\xba\xbe",    # Mach-O universal / Java class
)

_OLE2_HEADER = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

_RESUME_FILENAME_HINTS: tuple[str, ...] = (
    "resume",
    "cv",
    "curriculum",
    "vitae",
    "biodata",
    "bio_data",
    "profile",
)

_NON_RESUME_FILENAME_HINTS: tuple[str, ...] = (
    "invoice",
    "bill",
    "receipt",
    "purchase_order",
    "po_",
    "statement",
    "payslip",
    "salary_slip",
    "salaryslip",
    "offer_letter",
    "relieving_letter",
    "experience_letter",
    "experience_certificate",
    "aadhaar",
    "aadhar",
    "pan_card",
    "passport",
    "nda",
    "agreement",
    "contract",
    "brochure",
    "logo",
    "banner",
    "signature",
    "calendar",
    "invite",
    "job_description",
    "jd_",
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-().]{7,16}\d)")
_PROFILE_URL_RE = re.compile(r"(?:linkedin\.com/in/|github\.com/)", re.IGNORECASE)

_RESUME_SECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:technical\s+)?skills\b", re.IGNORECASE),
    re.compile(r"\b(?:education|academic\s+(?:background|qualification)|b\.?tech|b\.?e\.?|m\.?c\.?a|m\.?b\.?a|b\.?sc|bachelor|master)\b", re.IGNORECASE),
    re.compile(r"\b(?:work\s+experience|employment\s+history|professional\s+experience|experience)\b", re.IGNORECASE),
    re.compile(r"\b(?:projects|academic\s+projects|key\s+projects|internship)\b", re.IGNORECASE),
    re.compile(r"\b(?:career\s+objective|professional\s+summary|profile\s+summary|summary)\b", re.IGNORECASE),
    re.compile(r"\b(?:certifications|achievements|declaration)\b", re.IGNORECASE),
    re.compile(r"\b(?:software\s+engineer|developer|analyst|architect|consultant|qa\s+engineer|tester|manager|intern|fresher)\b", re.IGNORECASE),
)

_NON_RESUME_DOC_RULES: tuple[tuple[str, tuple[str, ...], int], ...] = (
    (
        "Document matches invoice or billing statement.",
        ("tax invoice", "invoice number", "invoice no", "bill to", "amount due", "total payable", "subtotal", "gstin", "invoice date"),
        2,
    ),
    (
        "Document matches purchase order.",
        ("purchase order", "p.o. number", "po number", "ship to", "vendor code", "delivery address"),
        2,
    ),
    (
        "Document matches salary slip or payslip.",
        ("payslip", "salary slip", "basic pay", "provident fund", "net pay", "gross salary", "hra", "deductions", "earnings"),
        2,
    ),
    (
        "Document matches bank statement.",
        ("bank statement", "account number", "ifsc code", "opening balance", "closing balance", "available balance"),
        2,
    ),
    (
        "Document matches offer letter.",
        ("offer of employment", "pleased to offer you", "date of joining", "accept this offer", "joining bonus", "annual compensation"),
        2,
    ),
    (
        "Document matches experience or educational certificate.",
        ("this is to certify that", "relieving letter", "experience certificate", "bonafide certificate", "provisional certificate", "marks memo", "grade card", "degree certificate"),
        1,
    ),
    (
        "Document matches identity document.",
        ("unique identification authority", "aadhaar", "permanent account number", "income tax department", "republic of india", "driving licence", "passport no"),
        1,
    ),
    (
        "Document matches agreement or contract.",
        ("non-disclosure agreement", "confidentiality agreement", "hereinafter referred to as", "witnesseth", "terms and conditions", "governing law", "service agreement"),
        2,
    ),
    (
        "Document matches company brochure or marketing material.",
        ("about our company", "our services", "product catalog", "why choose us", "company brochure", "contact sales"),
        2,
    ),
)

_JD_INDICATORS: tuple[str, ...] = (
    "job description",
    "roles and responsibilities",
    "key responsibilities",
    "required qualifications",
    "preferred qualifications",
    "we are hiring",
    "we are looking for",
    "about the role",
    "job summary",
    "what you will do",
    "who you are",
    "equal opportunity employer",
    "must have skills",
    "good to have",
)

_PLACEHOLDER_NAMES: frozenset[str] = frozenset(
    {
        "unknown",
        "n/a",
        "na",
        "none",
        "null",
        "nil",
        "candidate",
        "resume",
        "cv",
        "curriculum vitae",
        "test",
        "sample",
        "untitled",
        "document",
        "attachment",
        "not found",
        "not specified",
    }
)


@dataclass(frozen=True)
class AttachmentValidationResult:
    is_valid: bool
    status_code: str
    safe_filename: str
    extension: str
    sha256_hash: str
    size_bytes: int
    reason: Optional[str] = None
    needs_review: bool = False
    extracted_text: Optional[str] = None
    is_scanned_or_image: bool = False


def sanitize_filename(raw_name: str) -> str:
    """Strip directory traversal and unsafe characters from an email attachment name."""
    base = Path(raw_name or "attachment").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    if not cleaned:
        return "attachment"
    return cleaned[:180]


def compute_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _check_mime_type(extension: str, mime_type: Optional[str]) -> Optional[str]:
    if not mime_type:
        return None
    normalized = mime_type.split(";", 1)[0].strip().lower()
    if not normalized:
        return None
    allowed = _ALLOWED_MIME_BY_EXT.get(extension)
    if allowed and normalized not in allowed:
        return f"MIME type '{normalized}' does not match extension '{extension}'."
    return None


def _check_magic_bytes(extension: str, content: bytes) -> Optional[str]:
    for prefix in _DISGUISED_EXECUTABLE_PREFIXES:
        if content.startswith(prefix):
            return "Executable or script payload disguised as document."

    if extension == ".pdf" and not content.lstrip()[:16].startswith(b"%PDF-"):
        return "File does not have a valid %PDF- header."
    if extension == ".docx":
        if content.startswith(_OLE2_HEADER):
            return "DOCX file appears to be an encrypted or legacy OLE2 container."
        if not content.startswith(b"PK\x03\x04"):
            return "DOCX file does not have a valid ZIP/OOXML header."
    if extension == ".doc":
        if not (content.startswith(_OLE2_HEADER) or content.lstrip()[:16].startswith(b"{\\rtf")):
            return "DOC file does not have a valid OLE2 or RTF header."
    if extension == ".png" and not content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG file does not have a valid PNG header."
    if extension in {".jpg", ".jpeg"} and not content.startswith(b"\xff\xd8\xff"):
        return "JPEG file does not have a valid JPEG header."
    if extension == ".bmp" and not content.startswith(b"BM"):
        return "BMP file does not have a valid BMP header."
    if extension == ".webp" and not (len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP"):
        return "WEBP file does not have a valid RIFF/WEBP header."
    if extension in {".tif", ".tiff"} and not (content.startswith(b"II*\x00") or content.startswith(b"MM\x00*")):
        return "TIFF file does not have a valid TIFF header."
    return None


def _inspect_pdf(content: bytes) -> tuple[Optional[str], Optional[str], bool, bool]:
    """Return (extracted_text, error_status_code, needs_review, is_scanned)."""
    if fitz is None:  # pragma: no cover
        return None, None, False, False
    try:
        doc = fitz.open(stream=content, filetype="pdf")
    except Exception:
        return None, "CORRUPTED_FILE", False, False

    try:
        if doc.needs_pass or doc.is_encrypted:
            return None, "PASSWORD_PROTECTED", True, False
        if len(doc) == 0:
            return "", "BLANK_DOCUMENT", False, False

        chunks: list[str] = []
        has_visuals = False
        pages_to_scan = min(len(doc), MAX_PDF_INSPECT_PAGES)
        for idx in range(pages_to_scan):
            page = doc[idx]
            txt = (page.get_text("text") or "").strip()
            if txt:
                chunks.append(txt)
            if page.get_images(full=False) or page.get_drawings():
                has_visuals = True
            if sum(len(c) for c in chunks) >= MAX_INSPECT_TEXT_CHARS:
                break

        combined = "\n".join(chunks).strip()[:MAX_INSPECT_TEXT_CHARS]
        if len(combined) < 40:
            if has_visuals:
                # Scanned/image-based PDF: allow through to ResumeParser OCR
                return combined, None, False, True
            if not combined:
                return "", "BLANK_DOCUMENT", False, False
        return combined, None, False, False
    finally:
        doc.close()


def _inspect_docx(content: bytes) -> tuple[Optional[str], Optional[str], bool]:
    """Return (extracted_text, error_status_code, needs_review)."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            names = set(zf.namelist())
            if "word/document.xml" not in names:
                return None, "CORRUPTED_FILE", False
            if any(n.lower().endswith("vbaproject.bin") for n in names):
                return None, "ACTIVE_CONTENT_REJECTED", False

            total_uncompressed = sum(info.file_size for info in zf.infolist())
            if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                return None, "CORRUPTED_FILE", False

            xml_targets = ["word/document.xml"] + sorted(
                n for n in names if n.startswith("word/header") or n.startswith("word/footer")
            )
            texts: list[str] = []
            for target in xml_targets:
                raw_xml = zf.read(target)
                root = ET.fromstring(raw_xml)
                for elem in root.iter():
                    if elem.tag.endswith("}t") and elem.text:
                        texts.append(elem.text)
                    if sum(len(t) for t in texts) >= MAX_INSPECT_TEXT_CHARS:
                        break
            combined = " ".join(texts).strip()[:MAX_INSPECT_TEXT_CHARS]
            if not combined:
                return "", "BLANK_DOCUMENT", False
            return combined, None, False
    except (zipfile.BadZipFile, ET.ParseError, KeyError, RuntimeError, ValueError):
        return None, "CORRUPTED_FILE", False


def _inspect_txt(content: bytes) -> tuple[Optional[str], Optional[str], bool]:
    """Decode text safely and detect binary/encoding corruption or blank text."""
    if b"\x00" in content and not (content.startswith(b"\xff\xfe") or content.startswith(b"\xfe\xff")):
        return None, "CORRUPTED_FILE", False

    decoded: Optional[str] = None
    for enc in ("utf-8-sig", "utf-16", "utf-8"):
        try:
            decoded = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue

    if decoded is None:
        best = detect_charset(content).best()
        if best is not None:
            decoded = str(best)
        else:
            return None, "ENCODING_ERROR", True

    if "\ufffd" in decoded and decoded.count("\ufffd") > max(3, len(decoded) // 20):
        return None, "ENCODING_ERROR", True

    control_chars = sum(1 for ch in decoded if ord(ch) < 32 and ch not in "\r\n\t")
    if decoded and control_chars > max(5, len(decoded) // 25):
        return None, "ENCODING_ERROR", True

    cleaned = decoded.strip()[:MAX_INSPECT_TEXT_CHARS]
    if not cleaned:
        return "", "BLANK_DOCUMENT", False
    return cleaned, None, False


def _inspect_doc(content: bytes) -> tuple[Optional[str], Optional[str], bool]:
    """Best-effort printable text extraction from legacy .doc/.rtf bytes."""
    if content.lstrip()[:16].startswith(b"{\\rtf"):
        raw_txt = content.decode("latin-1", errors="ignore")
        stripped = re.sub(r"\\[a-zA-Z]+\d*\s?|[{}]", " ", raw_txt)
        cleaned = re.sub(r"\s+", " ", stripped).strip()[:MAX_INSPECT_TEXT_CHARS]
        if not cleaned:
            return "", "BLANK_DOCUMENT", False
        return cleaned, None, False

    # Extract UTF-16LE and ASCII printable runs for classification hints
    ascii_runs = re.findall(rb"[ -~]{4,}", content)
    utf16_runs = re.findall(rb"(?:[ -~]\x00){4,}", content)
    parts = [r.decode("ascii", errors="ignore") for r in ascii_runs[:200]]
    parts.extend(r.decode("utf-16-le", errors="ignore") for r in utf16_runs[:200])
    combined = " ".join(parts).strip()[:MAX_INSPECT_TEXT_CHARS]
    return combined or None, None, False


def _inspect_image(content: bytes) -> tuple[Optional[str], bool]:
    """Verify image integrity safely via Pillow."""
    if Image is None:  # pragma: no cover
        return None, False
    prev_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(io.BytesIO(content)) as img:
            img.verify()
        return None, True
    except Exception:
        return "CORRUPTED_FILE", False
    finally:
        Image.MAX_IMAGE_PIXELS = prev_max


def validate_attachment(
    filename: str,
    content: bytes,
    *,
    max_size_bytes: int = 15 * 1024 * 1024,
    mime_type: Optional[str] = None,
) -> AttachmentValidationResult:
    """Validate size, extension, MIME type, magic header, container integrity, and encoding."""
    safe_name = sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()
    size_bytes = len(content)
    sha256_hash = compute_sha256(content) if size_bytes > 0 else ""

    if size_bytes == 0:
        return AttachmentValidationResult(
            is_valid=False,
            status_code="EMPTY_FILE",
            safe_filename=safe_name,
            extension=ext,
            sha256_hash=sha256_hash,
            size_bytes=size_bytes,
            reason="Attachment is empty (0 bytes).",
        )

    if size_bytes > max_size_bytes:
        return AttachmentValidationResult(
            is_valid=False,
            status_code="FILE_TOO_LARGE",
            safe_filename=safe_name,
            extension=ext,
            sha256_hash=sha256_hash,
            size_bytes=size_bytes,
            reason=f"Attachment size {size_bytes} bytes exceeds limit {max_size_bytes} bytes.",
        )

    if ext in _DANGEROUS_EXTENSIONS or ext not in ALLOWED_EXTENSIONS:
        return AttachmentValidationResult(
            is_valid=False,
            status_code="UNSUPPORTED_EXTENSION",
            safe_filename=safe_name,
            extension=ext,
            sha256_hash=sha256_hash,
            size_bytes=size_bytes,
            reason=f"Extension '{ext or '(none)'}' is not in the supported resume allowlist.",
        )

    mime_err = _check_mime_type(ext, mime_type)
    if mime_err:
        return AttachmentValidationResult(
            is_valid=False,
            status_code="INVALID_MIME_TYPE",
            safe_filename=safe_name,
            extension=ext,
            sha256_hash=sha256_hash,
            size_bytes=size_bytes,
            reason=mime_err,
        )

    magic_err = _check_magic_bytes(ext, content)
    if magic_err:
        status_code = (
            "PASSWORD_PROTECTED"
            if "encrypted" in magic_err.lower()
            else "INVALID_MAGIC_BYTES"
        )
        needs_review = status_code == "PASSWORD_PROTECTED"
        return AttachmentValidationResult(
            is_valid=False,
            status_code=status_code,
            safe_filename=safe_name,
            extension=ext,
            sha256_hash=sha256_hash,
            size_bytes=size_bytes,
            reason=magic_err,
            needs_review=needs_review,
        )

    extracted_text: Optional[str] = None
    is_scanned_or_image = ext in _IMAGE_EXTENSIONS
    err_code: Optional[str] = None
    needs_review = False

    if ext == ".pdf":
        extracted_text, err_code, needs_review, is_scanned_or_image = _inspect_pdf(content)
    elif ext == ".docx":
        extracted_text, err_code, needs_review = _inspect_docx(content)
    elif ext == ".txt":
        extracted_text, err_code, needs_review = _inspect_txt(content)
    elif ext == ".doc":
        extracted_text, err_code, needs_review = _inspect_doc(content)
    elif ext in _IMAGE_EXTENSIONS:
        err_code, is_valid_img = _inspect_image(content)
        is_scanned_or_image = is_valid_img

    if err_code is not None:
        reason_map = {
            "CORRUPTED_FILE": f"Corrupted or unreadable {ext} document structure.",
            "PASSWORD_PROTECTED": "Password-protected document cannot be parsed automatically.",
            "BLANK_DOCUMENT": "Document contains no extractable text or visual content.",
            "ACTIVE_CONTENT_REJECTED": "Document contains embedded macros or active content.",
            "ENCODING_ERROR": "Document text encoding could not be decoded cleanly.",
        }
        return AttachmentValidationResult(
            is_valid=False,
            status_code=err_code,
            safe_filename=safe_name,
            extension=ext,
            sha256_hash=sha256_hash,
            size_bytes=size_bytes,
            reason=reason_map.get(err_code, err_code),
            needs_review=needs_review,
        )

    return AttachmentValidationResult(
        is_valid=True,
        status_code="VALID",
        safe_filename=safe_name,
        extension=ext,
        sha256_hash=sha256_hash,
        size_bytes=size_bytes,
        extracted_text=extracted_text,
        is_scanned_or_image=is_scanned_or_image,
    )


def _count_resume_signals(text: str) -> tuple[int, int]:
    """Return (contact_signal_count, section_signal_count)."""
    contact_hits = 0
    if _EMAIL_RE.search(text):
        contact_hits += 1
    if _PHONE_RE.search(text):
        contact_hits += 1
    if _PROFILE_URL_RE.search(text):
        contact_hits += 1

    section_hits = sum(1 for pat in _RESUME_SECTION_PATTERNS if pat.search(text))
    return contact_hits, section_hits


def classify_attachment(
    filename: str,
    *,
    subject: Optional[str] = None,
    extension: Optional[str] = None,
    extracted_text: Optional[str] = None,
    is_scanned_or_image: bool = False,
) -> tuple[ClassificationStatus, str]:
    """Hybrid content- and context-aware classifier returning (ClassificationStatus, reason)."""
    name_lower = (filename or "").lower()
    subj_lower = (subject or "").lower()
    ext = (extension or Path(name_lower).suffix).lower()
    text = (extracted_text or "").strip()
    text_lower = text.lower()

    # 1. If we have extracted document text, prioritize content & structure over filename/subject
    if len(text) >= 40:
        contact_hits, section_hits = _count_resume_signals(text)

        # Check explicit non-resume document types
        for reason, markers, min_hits in _NON_RESUME_DOC_RULES:
            hits = sum(1 for m in markers if m in text_lower)
            if hits >= min_hits and section_hits < 3:
                return ClassificationStatus.NOT_RESUME, reason

        # Distinguish Job Descriptions from Resumes
        jd_hits = sum(1 for m in _JD_INDICATORS if m in text_lower)
        if jd_hits >= 2 and (contact_hits == 0 or section_hits < 3):
            return (
                ClassificationStatus.NOT_RESUME,
                "Document matches job description / hiring requirements rather than candidate resume.",
            )

        # Cover letter without actual resume sections
        is_cover_letter = any(
            m in text_lower for m in ("dear hiring manager", "i am writing to apply", "to whom it may concern")
        )
        if is_cover_letter and section_hits < 2:
            return (
                ClassificationStatus.NOT_RESUME,
                "Cover letter detected without supporting resume sections.",
            )

        # Positive resume decision (supports both experienced and fresher resumes)
        if (contact_hits >= 1 and section_hits >= 2) or section_hits >= 3:
            return (
                ClassificationStatus.RESUME,
                "Document content contains candidate contact and resume section indicators.",
            )

        # Fallback to strong filename/subject hints when text is short/unstructured
        if any(kw in name_lower for kw in _RESUME_FILENAME_HINTS) and (contact_hits >= 1 or section_hits >= 1):
            return (
                ClassificationStatus.RESUME,
                "Filename and partial content indicate candidate resume.",
            )

        if any(kw in name_lower for kw in _NON_RESUME_FILENAME_HINTS):
            return (
                ClassificationStatus.NOT_RESUME,
                "Filename and content lack resume indicators and match non-resume document.",
            )

        return (
            ClassificationStatus.REVIEW_REQUIRED,
            "Document lacks sufficient resume structure; manual review required.",
        )

    # 2. Scanned PDF or image-based document (text < 40 chars)
    if is_scanned_or_image:
        if any(kw in name_lower for kw in _NON_RESUME_FILENAME_HINTS):
            return (
                ClassificationStatus.NOT_RESUME,
                "Image/scanned filename matches non-resume document.",
            )
        if ext == ".pdf":
            return (
                ClassificationStatus.RESUME,
                "Scanned PDF eligible for OCR resume parsing.",
            )
        if any(kw in f"{name_lower} {subj_lower}" for kw in _RESUME_FILENAME_HINTS):
            return (
                ClassificationStatus.RESUME,
                "Image attachment with resume context eligible for OCR parsing.",
            )
        return (
            ClassificationStatus.REVIEW_REQUIRED,
            f"Image attachment ({ext}) without clear resume context; requires manual review.",
        )

    # 3. Minimal or no extracted text (e.g. legacy .doc where text extraction is partial)
    if any(kw in name_lower for kw in _NON_RESUME_FILENAME_HINTS):
        return ClassificationStatus.NOT_RESUME, "Filename matches non-resume keyword."

    if any(kw in f"{name_lower} {subj_lower}" for kw in _RESUME_FILENAME_HINTS):
        return ClassificationStatus.RESUME, "Filename or subject matches resume keyword."

    if ext in {".pdf", ".doc", ".docx"}:
        if any(kw in subj_lower for kw in _NON_RESUME_FILENAME_HINTS):
            return (
                ClassificationStatus.NOT_RESUME,
                "Email subject matches non-resume keyword.",
            )
        return (
            ClassificationStatus.RESUME,
            f"Document attachment ({ext}) eligible for resume parsing.",
        )

    return (
        ClassificationStatus.REVIEW_REQUIRED,
        f"Ambiguous attachment ({ext}); requires manual review.",
    )


def validate_parsed_candidate(
    payload: dict[str, Any],
    *,
    attachment_filename: str = "",
) -> tuple[bool, Optional[str]]:
    """Validate Resume Parser output before making a candidate visible in the repository."""
    if not isinstance(payload, dict):
        return False, "Parser response is not a JSON object."

    cand = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(cand, dict):
        return False, "Parser candidate data object is missing."

    raw_name = str(cand.get("candidateName") or cand.get("name") or "").strip()
    name_lower = raw_name.lower()

    if not raw_name or len(raw_name) < 2 or name_lower in _PLACEHOLDER_NAMES:
        return False, "Extracted candidate name is missing or a generic placeholder."

    file_stem = Path(attachment_filename or "").stem.lower()
    stem_looks_generic = bool(
        file_stem
        and (
            "_" in file_stem
            or any(ch.isdigit() for ch in file_stem)
            or any(
                tok in file_stem
                for tok in ("resume", "cv", "doc", "scan", "file", "copy", "naukri", "profile")
            )
        )
    )
    if file_stem and (
        name_lower == attachment_filename.lower()
        or re.search(r"\.(pdf|docx?|txt|png|jpe?g)$", name_lower)
        or (name_lower == file_stem and stem_looks_generic)
    ):
        return False, "Extracted candidate name appears to be a filename."

    email = str(cand.get("email") or "").strip()
    if email and not _EMAIL_RE.fullmatch(email):
        return False, "Extracted email address has invalid format."

    phone = str(cand.get("contactNumber") or cand.get("phone") or "").strip()
    if phone:
        segments = [seg.strip() for seg in re.split(r"[/,;]+", phone) if seg.strip()]
        valid_segments = [
            re.sub(r"\D", "", seg)
            for seg in segments
            if 7 <= len(re.sub(r"\D", "", seg)) <= 15
        ]
        if not valid_segments:
            return False, "Extracted contact number has invalid digit count."

    meaningful_fields = (
        email,
        phone,
        cand.get("skillsRaw"),
        cand.get("skills"),
        cand.get("technologiesRaw"),
        cand.get("technologies"),
        cand.get("totalExperience"),
        cand.get("highestQualification"),
        cand.get("currentEmployer"),
        cand.get("location"),
        cand.get("linkedinUrl"),
    )
    has_meaningful_data = any(
        bool(v) if not isinstance(v, str) else bool(v.strip())
        for v in meaningful_fields
    )
    if not has_meaningful_data:
        return False, "Parser returned candidate name without supporting contact, skills, or experience details."

    return True, None
