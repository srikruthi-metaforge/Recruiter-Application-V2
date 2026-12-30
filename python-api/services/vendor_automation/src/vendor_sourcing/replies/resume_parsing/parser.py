"""Stage 4 text extraction: PyMuPDF (+ Tesseract OCR per-page fallback) for PDF, python-docx for DOCX."""

from __future__ import annotations

import io
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

MIN_PAGE_TEXT_CHARS = 40


def _ocr_image_bytes(img_bytes: bytes) -> str:
    try:
        from PIL import Image  # type: ignore
        import pytesseract  # type: ignore

        tess_cmd = os.environ.get("TESSERACT_CMD", "").strip()
        if tess_cmd:
            pytesseract.pytesseract.tesseract_cmd = tess_cmd
        img = Image.open(io.BytesIO(img_bytes))
        return pytesseract.image_to_string(img) or ""
    except Exception:
        return ""


def extract_text_from_resume_file(path: Path) -> str:
    """Extract text from PDF (PyMuPDF + Tesseract OCR fallback) or DOCX (python-docx + XML fallback)."""
    ext = path.suffix.lower()
    raw = path.read_bytes()

    if ext == ".docx":
        try:
            import docx  # type: ignore

            doc = docx.Document(io.BytesIO(raw))
            parts = [p.text for p in doc.paragraphs if p.text.strip()]
            for tbl in doc.tables:
                for row in tbl.rows:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if cells:
                        parts.append(" | ".join(cells))
            return "\n".join(parts)
        except Exception:
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    xml_bytes = zf.read("word/document.xml")
                root = ET.fromstring(xml_bytes)
                return "\n".join(el.text for el in root.iter() if el.tag.endswith("}t") and el.text)
            except Exception:
                return ""

    if ext == ".pdf":
        # Prefer PyMuPDF (fitz)
        try:
            import fitz  # type: ignore

            doc = fitz.open(stream=raw, filetype="pdf")
            page_texts: list[str] = []
            for page in doc:
                txt = (page.get_text("text") or "").strip()
                if len(txt) < MIN_PAGE_TEXT_CHARS:
                    pix = page.get_pixmap(dpi=200)
                    ocr_txt = _ocr_image_bytes(pix.tobytes("png")).strip()
                    txt = ocr_txt or txt
                if txt:
                    page_texts.append(txt)
            return "\n\n".join(page_texts).strip()
        except Exception:
            pass

        # Fallback to pypdf if fitz is unavailable
        try:
            import pypdf  # type: ignore

            reader = pypdf.PdfReader(io.BytesIO(raw))
            return "\n".join((p.extract_text() or "") for p in reader.pages).strip()
        except Exception:
            return ""

    return raw.decode("utf-8", errors="ignore")


_SKILL_HEADING_RX = re.compile(
    r"(?i)^\s*(?:technical\s+skills?|key\s+skills?|core\s+skills?|skills?\s*(?:set|summary)?|core\s+competenc(?:y|ies)|"
    r"technical\s+competenc(?:y|ies)|technologies|tools\s*(?:&|and)\s*technologies|areas\s+of\s+expertise)\s*[:\-–]?\s*(.*)$"
)
# A line that starts another resume section ends the skills section.
_SECTION_HEADING_RX = re.compile(
    r"(?i)^\s*(?:professional\s+|work\s+|project\s+)?(?:experience|work\s+history|employment(?:\s+history)?|education|"
    r"qualifications?|projects?|certifications?|achievements?|awards?|summary|profile|objective|"
    r"personal\s+(?:details|information)|languages?|declaration|hobbies|interests|responsibilities)\b\s*[:\-–]?\s*$"
)
_NOT_A_NAME_RX = re.compile(r"(?i)^(?:resume|curriculum\s+vitae|cv|bio\s*-?\s*data|profile)\b")
_EXPERIENCE_RX = re.compile(
    r"(?i)(?:(?:total|overall|relevant)?\s*experience\s*[:\-–]?\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs))"
    r"|(?:(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs)(?:\s*(?:and\s*)?\d{1,2}\s*months?)?\s+(?:of\s+)?"
    r"(?:(?:total|overall|professional|it|combined|industry|relevant|hands[- ]on|work)\s+)?experience)"
)


_DATE_OR_YEAR_RX = re.compile(r"\b(?:19|20)\d{2}\b|\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b")


def _split_skill_items(text: str) -> list[str]:
    out: list[str] = []
    # Bullet glyphs from symbol fonts arrive as private-use characters (U+E000-U+F8FF).
    text = re.sub(r"[-]", ",", text)
    # Split on delimiters outside parentheses so 'ITSM (Incident, Problem, Change)' stays intact
    for item in re.split(r"[,;|•·▪●\n]+(?![^(]*\))", text):
        item = re.sub(r"^\s*(?:[-*o]\s+|\d+[.)]\s*)", "", item).strip(" \t:.-–")
        # Dates, bare parenthetical notes, and unbalanced parenthesis fragments are not skills.
        if _DATE_OR_YEAR_RX.search(item) or re.fullmatch(r"\(.*\)", item) or item.count("(") != item.count(")"):
            continue
        if 1 < len(item) <= 80:
            out.append(item)
    return out


def extract_skills_section(text: str) -> list[str]:
    """Skills listed under the resume's own skills heading. Empty if there is no such heading.

    Nothing is guessed from a word list: a resume with no skills section gets no skills.
    """
    lines = text.splitlines()
    found: list[str] = []
    i = 0
    while i < len(lines):
        m = _SKILL_HEADING_RX.match(lines[i])
        if not m:
            i += 1
            continue
        rest = m.group(1).strip()
        # "SKILLS / EXPERTISE" or "Skills & Tools" is still the heading, not a skill.
        if re.fullmatch(r"[/&]\s*[A-Za-z ]{2,30}", rest):
            rest = ""
        if rest:
            found.extend(_split_skill_items(rest))
        i += 1
        while i < len(lines):
            ln = lines[i]
            if _SECTION_HEADING_RX.match(ln) or _SKILL_HEADING_RX.match(ln):
                break
            # A line with a date range ("01-08-2024 to 19-08-2026") starts a job entry: the list has ended.
            if _DATE_OR_YEAR_RX.search(ln) and re.search(r"(?i)\bto\b|\bpresent\b|[-–]\s*(?:19|20)\d{2}", ln):
                break
            if ln.strip():
                # Strip leading bullet symbols (e.g. '❖ ') and category labels ('CAD & 3D Modeling: ...', 'Modules | ...')
                ln = re.sub(r"^\s*[❖◆▪●•·\-*]+\s*", "", ln)
                ln = re.sub(r"^\s*[A-Za-z0-9 /&]{2,35}(?::|\|)\s*", "", ln)
                found.extend(_split_skill_items(ln))
            i += 1
    # Also extract 2-column skill table rows ('Category | Skill1, Skill2, ...') outside education/personal sections
    _NON_SKILL_LEFT_RX = re.compile(
        r"(?i)^(?:duration|company|organization|employer|designation|role|client|project|education|academic|"
        r"qualification|degree|diploma|b\.?\s*tech|b\.?\s*e|m\.?\s*tech|m\.?\s*e|mba|mca|bca|b\.?\s*sc|m\.?\s*sc|"
        r"b\.?\s*com|m\.?\s*com|ph\.?\s*d|university|college|institute|school|name|email|phone|mobile|location|"
        r"address|domain|experience|date|period|city|state|country|languages?|certifications?|awards?)\b"
    )
    _INSTITUTION_RX = re.compile(
        r"(?i)\b(?:college|university|institute\s+of|school\s+of|polytechnic|vidyalaya|academy|autonomous)\b"
    )
    _NON_SKILL_SECTION_RX = re.compile(
        r"(?i)^\s*(?:education|academic(?:\s+details|\s+qualifications?|\s+background)?|qualifications?|"
        r"personal\s+(?:details|information)|contact(?:\s+details)?|declaration|references?)\s*[:\-–]?\s*$"
    )
    in_non_skill_section = False
    for raw_ln in lines:
        if _NON_SKILL_SECTION_RX.match(raw_ln):
            in_non_skill_section = True
            continue
        if _SKILL_HEADING_RX.match(raw_ln):
            in_non_skill_section = False
            continue
        if in_non_skill_section or "|" not in raw_ln:
            continue
        parts = [p.strip() for p in raw_ln.split("|", 1)]
        if len(parts) != 2:
            continue
        left, right = parts
        if not left or not right or len(left) > 35:
            continue
        if _DATE_OR_YEAR_RX.search(raw_ln) or "@" in raw_ln or "http" in raw_ln.lower():
            continue
        if _NON_SKILL_LEFT_RX.match(left) or _INSTITUTION_RX.search(right):
            continue
        # Must look like a list of skills (at least 2 comma/semicolon-separated items, not a full prose sentence)
        if ("," in right or ";" in right) and not right.rstrip().endswith("."):
            found.extend(_split_skill_items(right))
    seen: set[str] = set()
    out: list[str] = []
    for x in found:
        if x.lower() not in seen:
            seen.add(x.lower())
            out.append(x)
    return out


def parse_resume_file(path: Path, *, fallback_filename: str = "") -> dict[str, Any]:
    """Regex parser used when a resume is saved. Every value comes from the resume text; nothing is guessed."""
    text = extract_text_from_resume_file(path)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    email_m = re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text)
    phone_m = re.search(r"(?:\+?\d{1,3}[\s.-]?)?\d{10}", text)
    exp_m = _EXPERIENCE_RX.search(text)
    experience = ""
    if exp_m:
        experience = f"{exp_m.group(1) or exp_m.group(2)} years"
    name = ""
    for ln in lines[:5]:
        if "@" in ln or re.search(r"\d{6,}", ln) or _NOT_A_NAME_RX.match(ln):
            continue
        if re.fullmatch(r"[A-Za-z][A-Za-z .'-]{1,60}", ln):
            name = ln
        break
    return {
        "extracted_name": name,
        "extracted_email": email_m.group(0) if email_m else "",
        "extracted_phone": phone_m.group(0).strip() if phone_m else "",
        "extracted_skills": extract_skills_section(text),
        "extracted_experience": experience,
        "raw_text_preview": text[:1000],
    }
