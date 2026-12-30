"""Phase 1 Send-to-Vendor dispatch service (preview, create draft, log, send, retry)."""

from __future__ import annotations

import html as _html
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Callable

from pymongo.database import Database

from vendor_sourcing.db import next_id
from vendor_sourcing.dispatch.graph_mail import GraphMailError, create_draft, send_draft

ALLOWED_DISPATCH_ROLES: frozenset[str] = frozenset({"vendor_manager", "admin", "superadmin"})


class DispatchPermissionError(PermissionError):
    """Raised when role or sender mailbox is not authorized (HTTP 403)."""


class DispatchValidationError(ValueError):
    """Raised when vendor budget or vendor selection checks fail (HTTP 400)."""


def get_allowed_vendor_mailboxes() -> set[str]:
    raw = os.environ.get("GRAPH_VENDOR_MAILBOXES", "").strip()
    return {m.strip().lower() for m in raw.split(",") if m.strip()}


def validate_sender_and_role(user_email: str, user_role: str) -> tuple[str, str]:
    role = (user_role or "").strip().lower()
    if role not in ALLOWED_DISPATCH_ROLES:
        raise DispatchPermissionError(f"Role '{role or 'unknown'}' is not authorized to dispatch to vendors.")
    sender = (user_email or "").strip().lower()
    if not sender:
        raise DispatchPermissionError("Logged-in sender email is required.")
    allowed = get_allowed_vendor_mailboxes()
    if not allowed or sender not in allowed:
        raise DispatchPermissionError(f"Sender mailbox '{sender}' is not in GRAPH_VENDOR_MAILBOXES.")
    return sender, role


def _split_emails(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    return [x.strip() for x in str(raw or "").split(",") if x.strip()]


def build_vendor_email_payload(req: dict[str, Any]) -> dict[str, Any]:
    """
    Build sanitized subject, JD snapshot, and HTML body using ONLY allowed fields
    in MetaForge's standard vendor email format.
    Never includes client name, client POC emails, internal POC, client budget, or internal requirement ID.
    """
    payload_dict = req.get("payload") if isinstance(req.get("payload"), dict) else {}
    job_id = str(req.get("job_id") or "").strip()
    job_title = str(req.get("job_title") or "Requirement").strip()
    work_mode = str(req.get("work_mode") or "").strip()
    if work_mode in ("—", "None"):
        work_mode = ""
    employment_type = str(req.get("employment_type") or "").strip()
    if employment_type in ("—", "None"):
        employment_type = ""

    mode_parts = [p for p in (employment_type, work_mode) if p]
    mode_suffix = f" ({' | '.join(mode_parts)})" if mode_parts else ""

    subject_tag = f"[MRAP-{job_id}]" if job_id else ""
    # The tag lets vendor replies be matched to the requirement even when the thread breaks (stage1/2 matcher).
    subject = f"{job_title} - Metaforge{mode_suffix}" + (f" {subject_tag}" if subject_tag else "")

    currency = str(req.get("budget_currency") or "").strip()
    if currency in ("—", "None"):
        currency = ""
    vb_val = str(req.get("vendor_budget") or "").strip()
    budget_display = f"{currency} {vb_val}".strip() if currency else vb_val

    def _to_list(val: Any) -> list[str]:
        if isinstance(val, str):
            return [s.strip() for s in val.split(",") if s.strip()]
        return [str(s).strip() for s in (val or []) if str(s).strip()]

    _NOISE_SKILL_RX = re.compile(r"(?i)(?:customer\s*round|\(y\s*[/,]\s*n\)|^n\)\s*:\s*(?:yes|no)$|^erp\s+integrations$|^experience\s+with\b|^strong\s+(?:programming|debugging)\b|^expertise\s+in\b|^knowledge\s+of\b)")

    raw_mand = _to_list(req.get("mandatory_skills"))
    raw_soft = _to_list(req.get("soft_skills"))
    if not raw_soft:
        mand_low = {m.lower() for m in raw_mand}
        raw_soft = [s for s in _to_list(req.get("skills")) if s.lower() not in mand_low]
    if not raw_mand:
        raw_mand = _to_list(req.get("skills"))

    clean_mand = [s for s in raw_mand if not _NOISE_SKILL_RX.search(s) and len(s) <= 120]
    # Keep soft skills + any longer/descriptive items for JD Required Skills bullets
    jd_skill_items = [s for s in raw_soft if not re.search(r"(?i)(?:customer\s*round|\(y\s*[/,]\s*n\)|^n\)\s*:)", s)]
    if not jd_skill_items:
        jd_skill_items = [s for s in raw_mand if s not in clean_mand and not re.search(r"(?i)(?:customer\s*round|\(y\s*[/,]\s*n\)|^n\)\s*:)", s)]

    skills_list = clean_mand
    skills_str = ", ".join(clean_mand)

    _CITY_TOKENS = {
        "bangalore", "bengaluru", "hyderabad", "pune", "mumbai", "gurugram",
        "gurgaon", "ahmedabad", "chennai", "noida", "delhi", "kolkata", "flex",
    }
    _BUDGET_RX = re.compile(r"^(?:open|\d+(?:\.\d+)?\s*(?:k|l|lac|lakh|lakhs|lpa|inr|usd)|₹\s*\d+)$", re.I)

    raw_loc = str(req.get("location") or "").strip()
    raw_overall = str(req.get("overall_experience") or req.get("experience") or "").strip()

    # Repair swapped/corrupted location & experience fields at render time
    # A value the client did not give is LEFT OUT: never "Open", "Not specified", "—" or a default count.
    _EMPTY = ("", "—", "-", "none", "null", "n/a", "na", "not specified", "open")
    if _BUDGET_RX.match(raw_loc) or len(raw_loc) > 80 or raw_loc.lower() in _EMPTY:
        location = ""
    else:
        location = raw_loc

    if raw_overall.lower() in _CITY_TOKENS or raw_overall.lower().startswith("comments for suppliers"):
        overall_exp = ""
    elif len(raw_overall) > 60:
        m_exp_short = re.search(r"(?i)\b(\d+(?:\.\d+)?(?:\s*(?:-|to)\s*\d+(?:\.\d+)?)?\s*\+?\s*(?:years?|yrs))\b", raw_overall)
        overall_exp = m_exp_short.group(1).strip() if m_exp_short else ""
    elif raw_overall.lower() in _EMPTY or not re.search(r"\d", raw_overall):
        overall_exp = ""
    else:
        overall_exp = raw_overall

    raw_rel = str(req.get("relevant_experience") or payload_dict.get("relevant_experience") or "").strip()
    relevant_exp = "" if raw_rel.lower() in _EMPTY else raw_rel
    raw_np = str(req.get("notice_period") or "").strip()
    notice_period = "" if raw_np.lower() in _EMPTY else raw_np
    comments = str(payload_dict.get("comments_for_suppliers") or "").strip()
    qualification = str(payload_dict.get("qualification") or "").strip()
    domain = str(payload_dict.get("domain") or "").strip()
    customer_round = str(payload_dict.get("customer_round") or "").strip()

    # Build sanitized JD bullets (prefer explicit jd_bullets / long skill bullets / short skills; strip any client leaks)
    forbidden_tokens = [
        str(req.get("requirement_from") or "").strip(),
        str(payload_dict.get("client_name") or "").strip(),
        str(req.get("client_lead_poc") or "").strip(),
        str(req.get("client_poc") or "").strip(),
        str(req.get("internal_poc") or "").strip(),
        str(req.get("monthly_budget") or "").strip(),
        job_id,
    ]
    forbidden_lower = [t.lower() for t in forbidden_tokens if t and len(t) >= 3]

    def _is_safe_line(text: str) -> bool:
        low = text.lower()
        return not any(tok in low for tok in forbidden_lower)

    _DOWNSTREAM_REQ_HDR_RE = re.compile(
        r"^\s*(?:req(?:uest)?[\s\-]*id\s*:\s*\|?\s*)?(\d{5,8}-\d+)(?:\s*\|\s*\1)?\s*$",
        re.I,
    )
    _REQ_ID_LABEL_ONLY_RE = re.compile(r"^\s*req(?:uest)?[\s\-]*id\s*:\s*\|?\s*$", re.I)
    _MULTI_REQ_TABLE_RE = re.compile(r"(?i)request[\s\-]*id\s*\|\s*status\s*\|")

    def _clean_mojibake(text: str) -> str:
        t = text.replace("\xa0", " ")
        t = re.sub(r"(?:(?<=^)|(?<=\s))Â+(?=\s|$|[.,;:])", " ", t)
        t = re.sub(r"Â\s+", " ", t)
        return t

    def _extract_req_block(body_text: str, target_cjd: str) -> str:
        if not body_text or not target_cjd:
            return ""
        lines = _clean_mojibake(body_text).splitlines()
        starts: list[tuple[int, int, str]] = []
        idx_l = 0
        while idx_l < len(lines):
            raw_l = lines[idx_l].strip()
            if not raw_l or raw_l.count("|") >= 2:
                idx_l += 1
                continue
            if _REQ_ID_LABEL_ONLY_RE.match(raw_l):
                j = idx_l + 1
                while j < len(lines) and not lines[j].strip():
                    j += 1
                if j < len(lines):
                    m_id = re.match(r"^\s*\|?\s*(\d{5,8}-\d+)\s*$", lines[j].strip())
                    if m_id:
                        starts.append((idx_l, j + 1, m_id.group(1)))
                        idx_l = j + 1
                        continue
            m_hdr = _DOWNSTREAM_REQ_HDR_RE.match(raw_l)
            if m_hdr:
                starts.append((idx_l, idx_l + 1, m_hdr.group(1)))
            idx_l += 1
        match_i = -1
        for s_idx, (_, _, rid) in enumerate(starts):
            if rid == target_cjd:
                match_i = s_idx
        if match_i < 0:
            return ""
        _, body_start, _ = starts[match_i]
        end_i = starts[match_i + 1][0] if match_i + 1 < len(starts) else len(lines)
        return "\n".join(lines[body_start:end_i]).strip()

    def _is_multi_req_text(text: str) -> bool:
        if not text:
            return False
        if _MULTI_REQ_TABLE_RE.search(text):
            return True
        hdr_ids = {
            m.group(1)
            for l in text.splitlines()
            if (m := _DOWNSTREAM_REQ_HDR_RE.match(l))
        }
        return len(hdr_ids) >= 2

    def _split_accenture_inline(block: str) -> str:
        """Break Accenture's single-line/flattened JD text onto clean separate lines."""
        txt = _clean_mojibake(block)
        # Remove leading 'Job Description: |' and optional facility code ('8 BDC7A ', '10 HDC3B ')
        txt = re.sub(r"^\s*\|?\s*job\s+description\s*:\s*\|?\s*", "", txt, flags=re.I)
        txt = re.sub(r"^\s*\d{1,2}\s+[A-Z0-9]{4,6}\s+", "", txt)
        # Break inline bullet dots and glued '.- ' / '. - ' sentence bullets
        txt = re.sub(r"\s*[•·]\s*", "\n- ", txt)
        txt = re.sub(r"\.\s*-\s*(?=[A-Z])", ".\n- ", txt)
        inline_markers = (
            r"(Job\s+Summary:|Summary:|Roles\s*&\s*Responsibilities:|Key\s+Responsibilities:|"
            r"Professional\s*&\s*Technical\s+Skills:|Technical\s+Skills:|"
            r"Required\s+Skills:|Preferred\s+Qualifications:|Preferred\s+Skills:|"
            r"Preferred\s+Certifications:|Educational\s+Qualifications?:?|"
            r"Primary\s+Skills?:?|Primary\s+Skill:|Preferred\s+Domain:|Role\s+Type:|"
            r"Must[\s\-]+Have\s+Skills?:?|Must\s+To\s+Have\s+Skills?:?|Good[\s\-]+to[\s\-]+Have\s+Skills?:?|"
            r"Additional\s+Information:|"
            r"Job\s+Location\b|Location\s+Flexibility\b|Location\s+Flex\b|Hybrid\s+or\s+RTO\s+role\b|"
            r"Shift\s+Timings?\b|Experience\s*(?:-|–|:|\bLevel\b)|"
            r"Work\s+Model\b|Reporting\s+Location\b|Comments\s+for\s+Suppliers?:?)"
        )
        txt = re.sub(inline_markers, r"\n\1", txt, flags=re.I)
        # Break smashed colon joins like 'Job Summary:We' or 'of:Account' or 'Responsibilities:1.'
        txt = re.sub(r"(?<=[:])(?=[A-Z0-9])", "\n", txt)
        # Preserve URLs/times where colon shouldn't have broken (e.g. '9:\n30', 'http:\n')
        txt = re.sub(r"(\b\d{1,2}):\n(\d{2}\b)", r"\1:\2", txt)
        txt = re.sub(r"(?i)\b(https?):\n", r"\1:", txt)
        # Break smashed sentence joins like 'processes.Experience' or 'issues.Preferred'
        txt = re.sub(r"(?<=[a-z]{2})\.(?=[A-Z][a-z])", ".\n", txt)
        # Break inline numbered headings like '1. BlackLine ... 2. Financial ...'
        txt = re.sub(r"(?<=[.\n:])\s*(\d+\.\s+[A-Z])", r"\n\1", txt)
        # Also split Accenture's inline " -<Cap>" skill bullets inside Must-Have Skills
        txt = re.sub(r"(?<=[^\n])\s+-\s*([A-Z][A-Za-z0-9 &/()]+:)", r"\n- \1", txt)
        # Strip inline label-only 'Professional & Technical Skills:' / 'Must To Have Skills:' left before content
        txt = re.sub(r"(?im)^[-*•]?\s*(?:must[\s\-]+(?:to\s+)?have\s+skills?)\s*:\s*", "", txt)
        # Re-normalize trailing standalone colons left by colon-split on known section headers
        txt = re.sub(r"\n(?:\s*\n)+", "\n", txt)
        return "\n".join(l.strip() for l in txt.splitlines() if l.strip()).strip()

    cjd_id = str(payload_dict.get("client_jd_id") or req.get("client_jd_id") or "").strip()
    isolated_jd = str(payload_dict.get("job_description") or req.get("job_description") or "").strip()
    raw_body_text = str(payload_dict.get("bodyText") or "").strip()

    if cjd_id:
        # STRICT isolation for multi-requirement emails (e.g. Accenture):
        # never fall back to the full multi-requirement email if this Request-ID's block is missing!
        if _is_multi_req_text(isolated_jd) or _is_multi_req_text(raw_body_text):
            blk = _extract_req_block(isolated_jd, cjd_id) or _extract_req_block(raw_body_text, cjd_id)
            jd_source = _split_accenture_inline(blk) if blk else ""
        else:
            jd_source = _split_accenture_inline(isolated_jd) if isolated_jd else ""
    else:
        jd_source = isolated_jd or raw_body_text

    # Also treat client_jd_id / Request-ID as forbidden inside vendor email text
    if cjd_id and len(cjd_id) >= 3 and cjd_id.lower() not in forbidden_lower:
        forbidden_lower.append(cjd_id.lower())

    _SIG_STOP_RE = re.compile(
        r"^(?:best\s+regards|warm\s+regards|thanks(?:\s*(?:&|and)\s*regards)?|regards|sincerely)[,:]?\s*$",
        re.I,
    )
    _TEMPLATE_SKIP_RE = re.compile(
        r"^(?:dear\s+partner|kindly\s+share|pls\s+ensure|please\s+ensure|sr\.?\s*num|s/r\s*num|\(keep\s+all\s+the\s+people|on\s+priority|&\s*@|@\w)",
        re.I,
    )
    _META_PREFIX_RE = re.compile(
        r"^(?:[-*•]\s*)?(?:"
        r"position(?:\s*/\s*title|\s+name)?|job\s+title|open\s+positions?|no\.?\s*of\s+positions?|"
        r"(?:work\s+)?location|qualification(?:\s+criteria)?|(?:any\s+)?domain(?:\s+specification|\s+specific)?|"
        r"(?:over\s*all|overall|relevant)\s+experience|mandatory\s+skills?|good\s+to\s+have|"
        r"customer\s+(?:round|discussion)|bill\s*rate|rate\s*/\s*pm|notice\s+period|\bnp\b|"
        r"employment\s+type|work\s+mode|sr\.?\s*num|s/r\s*num|dear\s+partner|kindly\s+share|pls\s+ensure|please\s+ensure"
        r")\b",
        re.I,
    )
    _JD_SECTION_START_RE = re.compile(
        r"^(?:detailed\s+jd|jd|job\s+summary|summary|required\s+background|professional\s*(?:&|and)\s*technical\s*skills?|technical\s+skills?|key\s+responsibilities|roles?\s*(?:&|and)\s*responsibilities|required\s+skills?)\s*[:\-–—]?\s*(.*)$",
        re.I,
    )
    _SUBHEADER_RE = re.compile(
        r"^(?:preferred\s+skills?|preferred\s+qualifications?|good\s+to\s+have(?:\s+skills?)?|nice\s+to\s+have(?:\s+skills?)?|"
        r"preferred\s+certifications?|certifications?|educational\s+qualifications?|education|"
        r"professional\s*(?:&|and)\s*technical\s*skills?|technical\s+skills?|must[\s\-]+(?:to\s+)?have(?:\s+skills?)?|"
        r"key\s+responsibilities|roles?\s*(?:&|and)\s*responsibilities|required\s+skills?)\s*[:\-–—]?\s*$",
        re.I,
    )
    _COMMENTS_HDR_RE = re.compile(r"^(?:comments\s+for\s+suppliers?|additional\s+information)\s*:?", re.I)

    # Backfill missing metadata from jd_source (NEVER copy client bill rate / budget!)
    if jd_source:
        raw_lines_norm = [l.replace("\xa0", " ").strip() for l in jd_source.splitlines()]
        for i_ln, raw_ln in enumerate(raw_lines_norm):
            ln = re.sub(r"^[-*•·]\s*", "", raw_ln).strip()
            if _SIG_STOP_RE.match(ln):
                break
            if not ln:
                continue
            # Handle trailing colon with value on next line (e.g. "Notice Period :\nImmediate to 15 days")
            m_kv = re.match(r"^([^:–—\-]{2,40})\s*[:\-–—]\s*(.*)$", ln)
            if not m_kv:
                continue
            k_low = m_kv.group(1).strip().lower()
            v_str = m_kv.group(2).strip()
            if not v_str and i_ln + 1 < len(raw_lines_norm):
                nxt = re.sub(r"^[-*•·]\s*", "", raw_lines_norm[i_ln + 1]).strip()
                if nxt and not _SUBHEADER_RE.match(nxt) and not _META_PREFIX_RE.match(nxt):
                    v_str = nxt
            if not v_str or v_str.lower() in _EMPTY:
                continue
            if not qualification and re.match(r"^(?:education(?:al)?\s+)?qualifications?$", k_low) and _is_safe_line(v_str):
                qualification = v_str
            elif not domain and re.match(r"^(?:any\s+|preferred\s+)?domain", k_low) and _is_safe_line(v_str):
                domain = v_str
            elif not relevant_exp and re.match(r"^relevant\s+exp", k_low):
                relevant_exp = v_str
            elif not overall_exp and re.match(r"^(?:over\s*all|overall)?\s*experience$", k_low) and re.search(r"\d", v_str):
                m_ex = re.search(r"(?i)(\d+(?:\.\d+)?(?:\s*(?:-|to|–)\s*\d+(?:\.\d+)?)?\s*\+?\s*(?:years?|yrs)?)", v_str)
                overall_exp = m_ex.group(1).strip() if m_ex else v_str
            elif not customer_round and re.match(r"^customer\s+(?:round|discussion)", k_low):
                customer_round = v_str
            elif not notice_period and re.match(r"^(?:notice\s+period|np)$", k_low):
                notice_period = v_str
            elif not location and re.match(r"^(?:work\s+)?location$", k_low) and len(v_str) <= 80:
                location = v_str
            elif re.match(r"^(?:work\s+mode|work\s+model|hybrid\s+or\s+rto\s+role)$", k_low):
                if re.search(r"\b(?:rto|on[\s\-]?site|wfo)\b", v_str, re.I):
                    work_mode = v_str
                elif not work_mode:
                    work_mode = v_str
            elif not employment_type and re.match(r"^employment\s+type$", k_low):
                employment_type = v_str
            elif re.match(r"^mandatory\s+skills?$", k_low) and _is_safe_line(v_str):
                mand_parts = [p.strip() for p in re.split(r"[,;\n]+(?![^(]*\))", v_str) if p.strip()]
                if mand_parts and (not clean_mand or ("scrum" in v_str.lower() and "master" in {x.lower() for x in clean_mand})):
                    clean_mand = mand_parts
                    skills_list = clean_mand
                    skills_str = ", ".join(clean_mand)

        # Fallback: extract 'minimum X years' from isolated block if Experience line was missing
        if not overall_exp:
            m_min_y = re.search(r"(?i)\bminimum\s+(\d+(?:\.\d+)?(?:\s*(?:-|to|–)\s*\d+(?:\.\d+)?)?\s*\+?\s*(?:years?|yrs))\s+of\s+experience\b", jd_source)
            if m_min_y:
                overall_exp = m_min_y.group(1).strip()
        if not relevant_exp and comments:
            m_rel_c = re.search(r"(?i)\brelevant\s+exp(?:erience)?\s*[:\-–—]\s*(\d+(?:\.\d+)?(?:\s*(?:-|to|–)\s*\d+(?:\.\d+)?)?\s*\+?\s*(?:years?|yrs)?)", comments)
            if m_rel_c:
                relevant_exp = m_rel_c.group(1).strip()
        # Strip 'Additional Information' & 'Comments' cleanly before building bullets; already mined metadata above.
        if work_mode:
            mode_parts = [p for p in (employment_type, work_mode) if p]
            mode_suffix = f" ({' | '.join(mode_parts)})" if mode_parts else ""
            subject = f"{job_title} - Metaforge{mode_suffix}" + (f" {subject_tag}" if subject_tag else "")

    def _norm_key(text: str) -> str:
        s = text.replace("\xa0", " ").lower()
        s = re.sub(r"^(?:job\s+)?summary\s*:\s*", "", s)
        s = re.sub(r"^(?:key\s+responsibilities|roles?\s*(?:&|and)\s*responsibilities)\s*:\s*", "", s)
        s = re.sub(r"^(?:\d+[.)]\s*|[-*•·]+\s*)", "", s)
        s = re.sub(r"[^a-z0-9]+", "", s)
        return s

    def _is_covered_by(candidate_norm: str, existing_norms: list[str]) -> bool:
        if not candidate_norm:
            return True
        if candidate_norm in existing_norms:
            return True
        # Skip near-duplicates when a substantial line (e.g. a Summary or skill bullet)
        # is already wholly contained inside an existing bullet.
        if len(candidate_norm) >= 25:
            for ex in existing_norms:
                if candidate_norm in ex:
                    return True
                if len(ex) >= 25 and ex in candidate_norm:
                    return True
        return False

    def _dedup_append(target: list[str], item: str, *, target_norms: list[str] | None = None, check_cross: list[str] | None = None) -> None:
        t = item.replace("\xa0", " ").strip()
        if not t or not _is_safe_line(t):
            return
        if _COMMENTS_HDR_RE.match(t):
            return
        nk = _norm_key(t)
        if not nk:
            return
        existing = target_norms if target_norms is not None else [_norm_key(x) for x in target]
        if _is_covered_by(nk, existing):
            return
        if check_cross and _is_covered_by(nk, check_cross):
            return
        target.append(t)
        if target_norms is not None:
            target_norms.append(nk)

    jd_bullets: list[str] = []
    preferred_bullets: list[str] = []
    cert_bullets: list[str] = []
    edu_bullets: list[str] = []
    jd_norms: list[str] = []
    pref_norms: list[str] = []
    cert_norms: list[str] = []
    edu_norms: list[str] = []

    # Parse the full, cleanly split JD section from jd_source FIRST so structured lines win
    # over smashed required_skills_bullets blobs, avoiding duplicate JD blocks.
    if jd_source:
        src_lines = [l.replace("\xa0", " ").strip() for l in jd_source.splitlines()]
        start_idx = 0
        for idx, l in enumerate(src_lines):
            if _JD_SECTION_START_RE.match(l):
                start_idx = idx
                break
        active_bucket = "jd"
        skip_comments_section = False
        for idx, raw_line in enumerate(src_lines[start_idx:]):
            ln = raw_line.strip()
            low = ln.lower()
            if _SIG_STOP_RE.match(ln):
                break
            if not ln or (cjd_id and ln == cjd_id):
                continue
            # Stop consuming lines inside 'Comments for Suppliers:' (handled separately via `comments`)
            if re.match(r"^comments\s+for\s+suppliers?\s*:?", low):
                skip_comments_section = True
                continue
            if skip_comments_section:
                if _SUBHEADER_RE.match(ln) or _JD_SECTION_START_RE.match(ln):
                    skip_comments_section = False
                else:
                    continue
            if idx == 0 and _JD_SECTION_START_RE.match(ln):
                inline_rest = re.sub(r"^(?:\d+[.)]\s*|[-*•·]+\s*)", "", (_JD_SECTION_START_RE.match(ln).group(1) or "").strip()).strip()
                if inline_rest and not _META_PREFIX_RE.match(inline_rest) and not _SUBHEADER_RE.match(inline_rest):
                    _dedup_append(jd_bullets, inline_rest, target_norms=jd_norms)
                continue
            if _TEMPLATE_SKIP_RE.match(ln):
                continue
            if _SUBHEADER_RE.match(ln):
                if re.search(r"certif", low):
                    active_bucket = "cert"
                elif re.search(r"educat", low):
                    active_bucket = "edu"
                elif re.search(r"prefer|good\s+to\s+have|nice\s+to\s+have", low):
                    active_bucket = "pref"
                else:
                    active_bucket = "jd"
                continue
            # Also skip inline label-only metadata/role lines like 'Role:', 'Primary Skill:', 'Preferred Domain:', 'Role Type:'
            if re.match(r"^(?:job\s+summary|summary|roles?\s*&\s*responsibilities|key\s+responsibilities|role|role\s+type|primary\s+skills?|preferred\s+domain|experience)\s*:\s*", low):
                continue
            # Never leak client metadata/rate lines into bullets
            if _META_PREFIX_RE.match(ln):
                continue
            # Also catch split "J" / "ob Title-..." header
            if ln == "J" or re.match(r"^ob\s+title\b", low):
                continue
            if "|" in ln:
                if re.search(r"vendor\s+name|resumes?\s+sent|rate\s*/\s*pm|mobile\s+no", low):
                    continue
                for cell in ln.split("|"):
                    c_txt = cell.strip()
                    if len(c_txt) > 10 and not _META_PREFIX_RE.match(c_txt) and not _COMMENTS_HDR_RE.match(c_txt):
                        if active_bucket == "pref":
                            _dedup_append(preferred_bullets, c_txt, target_norms=pref_norms)
                        elif active_bucket == "cert":
                            _dedup_append(cert_bullets, c_txt, target_norms=cert_norms)
                        elif active_bucket == "edu":
                            _dedup_append(edu_bullets, c_txt, target_norms=edu_norms)
                        else:
                            _dedup_append(jd_bullets, c_txt, target_norms=jd_norms)
                continue
            cleaned_ln = re.sub(r"^(?:\d+[.)]\s*|[-*•·]+\s*)", "", ln).strip()
            if not cleaned_ln or _COMMENTS_HDR_RE.match(low):
                continue
            if re.search(r"\b(?:www\.|http://|https://|privacy\s+(?:notice|policy)|confidential\s+or\s+privileged)\b", low):
                break
            if active_bucket == "pref":
                _dedup_append(preferred_bullets, cleaned_ln, target_norms=pref_norms)
            elif active_bucket == "cert":
                _dedup_append(cert_bullets, cleaned_ln, target_norms=cert_norms)
            elif active_bucket == "edu":
                _dedup_append(edu_bullets, cleaned_ln, target_norms=edu_norms)
            else:
                _dedup_append(jd_bullets, cleaned_ln, target_norms=jd_norms)

    # Merge any structured required_skills_bullets that are NOT already covered by the parsed JD lines
    all_parsed_norms = jd_norms + pref_norms + cert_norms + edu_norms
    # Also build a joined string of all parsed JD text to catch giant summary/blob duplicates
    all_parsed_blob = "".join(all_parsed_norms)
    raw_bullets = payload_dict.get("required_skills_bullets") or []
    if isinstance(raw_bullets, str):
        raw_bullets = [b.strip(" -•·\t") for b in raw_bullets.splitlines() if b.strip()]
    for b in raw_bullets:
        b_str = str(b).strip()
        if not b_str or _COMMENTS_HDR_RE.match(b_str):
            continue
        b_norm = _norm_key(b_str)
        # Skip smashed blob bullets whose content is mostly already inside the parsed JD
        if b_norm and len(b_norm) >= 80 and all_parsed_blob:
            chunks = [b_norm[i : i + 45] for i in range(0, len(b_norm) - 44, 45)]
            if chunks and sum(1 for ch in chunks if ch in all_parsed_blob) / len(chunks) >= 0.6:
                continue
        _dedup_append(jd_bullets, b_str, target_norms=jd_norms, check_cross=all_parsed_norms)
        all_parsed_norms = jd_norms + pref_norms + cert_norms + edu_norms
        all_parsed_blob = "".join(all_parsed_norms)

    # Also merge any structured good_to_have / soft / certification items not already present
    raw_good = (
        req.get("good_to_have_skills")
        or payload_dict.get("good_to_have_skills")
        or payload_dict.get("secondary_skills")
        or payload_dict.get("nice_to_have_skills")
        or []
    )
    if isinstance(raw_good, str):
        good_to_have_list = [x.strip() for x in re.split(r"[,;\n]+(?![^(]*\))", raw_good) if x.strip()]
    elif isinstance(raw_good, list):
        good_to_have_list = [str(x).strip() for x in raw_good if str(x).strip()]
    else:
        good_to_have_list = []

    raw_certs = req.get("preferred_certifications") or payload_dict.get("preferred_certifications") or []
    if isinstance(raw_certs, str):
        raw_certs = [x.strip() for x in re.split(r"[,;\n]+", raw_certs) if x.strip()]
    for c_item in raw_certs:
        _dedup_append(cert_bullets, str(c_item), target_norms=cert_norms)

    for g_item in good_to_have_list:
        _dedup_append(preferred_bullets, g_item, target_norms=pref_norms, check_cross=jd_norms)

    if not jd_bullets and jd_skill_items:
        for b in jd_skill_items:
            _dedup_append(jd_bullets, b, target_norms=jd_norms)

    # Clean comments: strip label prefix; keep ONLY when it adds real extra info beyond title/skills
    additional_notes: list[str] = []
    if comments:
        comments = _clean_mojibake(re.sub(r"(?i)^comments\s+for\s+suppliers?\s*:?\s*\|?\s*", "", comments)).strip()
        if comments and _is_safe_line(comments):
            # Remove pure title/mandatory-skill repeats to decide if anything genuinely extra remains
            residual = comments.lower()
            for echo in [job_title] + clean_mand:
                e = echo.strip().lower()
                if e and len(e) >= 4:
                    residual = residual.replace(e, " ")
            residual_alnum = re.sub(r"[^a-z0-9]+", "", residual)
            if len(residual_alnum) >= 12:
                for cln in re.split(r"[\r\n]+|(?<=\.)\s+(?=[A-Z])", comments):
                    c_part = re.sub(r"^[-*•·|]+\s*", "", cln).strip()
                    if not c_part or not _is_safe_line(c_part):
                        continue
                    # Skip exact repeats of job title / mandatory skills / already-included lines
                    if c_part.lower() in {job_title.lower()} | {m.lower() for m in clean_mand}:
                        continue
                    if not _is_covered_by(_norm_key(c_part), jd_norms + pref_norms + cert_norms + edu_norms):
                        additional_notes.append(c_part)
        else:
            comments = ""

    jd_bullets = jd_bullets[:100]
    preferred_bullets = preferred_bullets[:60]
    cert_bullets = cert_bullets[:30]
    edu_bullets = edu_bullets[:20]

    n_pos = req.get("number_of_positions")
    try:
        n_pos = int(n_pos) if n_pos not in (None, "", "—") else None
    except (TypeError, ValueError):
        n_pos = None
    jd_snapshot = {
        "job_title": job_title,
        "number_of_positions": n_pos,
        "overall_experience": overall_exp or None,
        "relevant_experience": relevant_exp or None,
        "skills": skills_list,
        "location": location or None,
        "work_mode": work_mode or None,
        "employment_type": employment_type or None,
        "notice_period": notice_period or None,
        "comments_for_suppliers": comments or None,
        "vendor_budget": f"Bill Rate per month for TPC: {budget_display}",
    }
    if clean_mand:
        jd_snapshot["mandatory_skills"] = clean_mand
    if preferred_bullets:
        jd_snapshot["good_to_have_skills"] = preferred_bullets
    elif good_to_have_list:
        jd_snapshot["good_to_have_skills"] = good_to_have_list
    if cert_bullets:
        jd_snapshot["preferred_certifications"] = cert_bullets
    if qualification:
        jd_snapshot["qualification"] = qualification
    if domain:
        jd_snapshot["domain"] = domain
    if customer_round:
        jd_snapshot["customer_round"] = customer_round

    lines_html: list[str] = []
    if n_pos:
        lines_html.append(f"<div>Open Positions: {n_pos}</div>")
    if location:
        lines_html.append(f"<div>Location: {_html.escape(location)}</div>")
    if qualification:
        lines_html.append(f"<div>Qualification : {_html.escape(qualification)}</div>")
    if domain:
        lines_html.append(f"<div>Domain Specific: {_html.escape(domain)}</div>")
    if work_mode:
        lines_html.append(f"<div>Work Mode: {_html.escape(work_mode)}</div>")
    if employment_type:
        lines_html.append(f"<div>Employment Type: {_html.escape(employment_type)}</div>")
    if overall_exp:
        lines_html.append(f"<div>Over all Experience: {_html.escape(overall_exp)}</div>")
    if relevant_exp:
        lines_html.append(f"<div>Relevant Experience: {_html.escape(relevant_exp)}</div>")
    if skills_str:
        lines_html.append(f"<div>Mandatory Skills: {_html.escape(skills_str)}</div>")
    if customer_round:
        lines_html.append(f"<div>Customer round (Y/N): {_html.escape(customer_round)}</div>")
    lines_html.append(f"<div>Bill Rate per month for TPC: {_html.escape(budget_display)}</div>")
    if notice_period:
        lines_html.append(f"<div>Notice Period - {_html.escape(notice_period)}</div>")

    sections_html: list[str] = []
    if jd_bullets:
        bullets_html = "".join(f"<li>{_html.escape(b)}</li>" for b in jd_bullets)
        sections_html.append(
            "<div style='margin-top:14px;'>"
            "<div style='font-weight:700;margin-bottom:4px;'>JD / Required Skills</div>"
            f"<ul style='margin:0 0 12px 18px;padding:0;'>{bullets_html}</ul>"
            "</div>"
        )
    if preferred_bullets:
        pref_html = "".join(f"<li>{_html.escape(b)}</li>" for b in preferred_bullets)
        sections_html.append(
            "<div style='margin-top:10px;'>"
            "<div style='font-weight:700;margin-bottom:4px;'>Preferred / Good to Have Skills</div>"
            f"<ul style='margin:0 0 12px 18px;padding:0;'>{pref_html}</ul>"
            "</div>"
        )
    if cert_bullets:
        cert_html = "".join(f"<li>{_html.escape(b)}</li>" for b in cert_bullets)
        sections_html.append(
            "<div style='margin-top:10px;'>"
            "<div style='font-weight:700;margin-bottom:4px;'>Preferred Certifications</div>"
            f"<ul style='margin:0 0 12px 18px;padding:0;'>{cert_html}</ul>"
            "</div>"
        )
    if edu_bullets:
        edu_html = "".join(f"<li>{_html.escape(b)}</li>" for b in edu_bullets)
        sections_html.append(
            "<div style='margin-top:10px;'>"
            "<div style='font-weight:700;margin-bottom:4px;'>Educational Qualifications</div>"
            f"<ul style='margin:0 0 12px 18px;padding:0;'>{edu_html}</ul>"
            "</div>"
        )
    if additional_notes:
        notes_html = "".join(f"<li>{_html.escape(b)}</li>" for b in additional_notes)
        sections_html.append(
            "<div style='margin-top:10px;'>"
            "<div style='font-weight:700;margin-bottom:4px;'>Additional Notes</div>"
            f"<ul style='margin:0 0 12px 18px;padding:0;'>{notes_html}</ul>"
            "</div>"
        )
    jd_section = "".join(sections_html)

    body_html = (
        "<div style='font-family:Calibri,Arial,sans-serif;font-size:14px;color:#111827;line-height:1.5;'>"
        "<p style='margin:0 0 10px 0;'>Hi Team,</p>"
        f"<p style='margin:0 0 12px 0;'><span style='background-color:#808000;color:#ffffff;font-weight:700;padding:2px 6px;'>Position Name : {_html.escape(job_title)}</span></p>"
        f"<div style='margin:0 0 10px 0;'>{''.join(lines_html)}</div>"
        f"{jd_section}"
        "<p style='margin-top:12px;'>Please share suitable profiles at the earliest.</p>"
        "</div>"
    )
    return {
        "subject": subject,
        "subject_tag": subject_tag,
        "body_html": body_html,
        "budget_display": f"Monthly budget: {budget_display}",
        "jd_snapshot": jd_snapshot,
    }


def _extract_budget_numbers(raw: Any) -> set[float]:
    text = str(raw or "").replace(",", "").strip()
    if not text:
        return set()
    nums: set[float] = set()
    for m in re.finditer(r"\d+(?:\.\d+)?", text):
        try:
            val = float(m.group(0))
            if val >= 1000:
                nums.add(val)
        except ValueError:
            pass
    return nums


def _vendor_budget_matches_client(req: dict[str, Any], vendor_budget: str) -> bool:
    vb_clean = vendor_budget.strip().lower()
    client_raw = str(req.get("monthly_budget") or "").strip()
    if not client_raw:
        return False
    if vb_clean == client_raw.lower():
        return True
    vb_nums = _extract_budget_numbers(vendor_budget)
    client_nums = _extract_budget_numbers(client_raw)
    if vb_nums and client_nums and (vb_nums & client_nums):
        return True
    return False


def _validate_preconditions(
    req: dict[str, Any],
    vendors: list[dict[str, Any]],
    overrides: dict[str, dict[str, Any]] | None = None,
) -> None:
    vb = str(req.get("vendor_budget") or "").strip()
    if not vb:
        raise DispatchValidationError("Modify and save the vendor budget first before forwarding.")
    if _vendor_budget_matches_client(req, vb):
        raise DispatchValidationError("Vendor budget must be different from the original client budget before forwarding.")
    if not vendors:
        raise DispatchValidationError("Select at least one active vendor.")
    ov = overrides or {}
    for v in vendors:
        if not int(v.get("is_active", 1)):
            raise DispatchValidationError(f"Vendor '{v.get('company_name')}' is inactive.")
        v_ov = ov.get(str(v["id"])) or {}
        to_list = _split_emails(v_ov.get("to") if "to" in v_ov else v.get("primary_email"))
        if not to_list:
            raise DispatchValidationError(f"Vendor '{v.get('company_name')}' has no To email.")


def preview_dispatch(
    *,
    req: dict[str, Any],
    vendors: list[dict[str, Any]],
    user_email: str,
    user_role: str,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    sender, _ = validate_sender_and_role(user_email, user_role)
    _validate_preconditions(req, vendors, overrides=overrides)
    built = build_vendor_email_payload(req)
    ov = overrides or {}
    previews: list[dict[str, Any]] = []
    for v in vendors:
        v_ov = ov.get(str(v["id"])) or {}
        to_list = _split_emails(v_ov.get("to") if "to" in v_ov else v.get("primary_email"))
        cc_list = _split_emails(v_ov.get("cc") if "cc" in v_ov else v.get("cc_emails"))
        bcc_list = _split_emails(v_ov.get("bcc") if "bcc" in v_ov else v.get("bcc_emails"))
        previews.append({
            "vendor_id": v["id"],
            "company_name": v["company_name"],
            "from": sender,
            "to": to_list,
            "cc": cc_list,
            "bcc": bcc_list,
            "subject": built["subject"],
            "html": built["body_html"],
            "budget_display": built["budget_display"],
        })
    return previews


def send_dispatch(
    *,
    conn: Database,
    req: dict[str, Any],
    vendors: list[dict[str, Any]],
    user_email: str,
    user_role: str,
    overrides: dict[str, dict[str, Any]] | None = None,
    draft_creator: Callable[..., dict[str, str]] | None = None,
    draft_sender: Callable[..., None] | None = None,
) -> list[dict[str, Any]]:
    creator = draft_creator or create_draft
    sender_fn = draft_sender or send_draft
    sender, _ = validate_sender_and_role(user_email, user_role)
    _validate_preconditions(req, vendors, overrides=overrides)
    built = build_vendor_email_payload(req)
    ov = overrides or {}
    results: list[dict[str, Any]] = []

    for v in vendors:
        vid = int(v["id"])
        v_ov = ov.get(str(vid)) or {}
        to_list = _split_emails(v_ov.get("to") if "to" in v_ov else v.get("primary_email"))
        cc_list = _split_emails(v_ov.get("cc") if "cc" in v_ov else v.get("cc_emails"))
        bcc_list = _split_emails(v_ov.get("bcc") if "bcc" in v_ov else v.get("bcc_emails"))
        final_subject = str(v_ov.get("subject") or "").strip() or built["subject"]
        final_html = str(v_ov.get("html") or "").strip() or built["body_html"]
        now_iso = datetime.now(timezone.utc).isoformat()

        # 6a. Create draft first to obtain Graph IDs
        try:
            draft_kwargs: dict[str, Any] = {
                "to": to_list,
                "cc": cc_list,
                "subject": final_subject,
                "html": final_html,
                "reply_to": sender,
            }
            if bcc_list:
                draft_kwargs["bcc"] = bcc_list
            draft = creator(sender, **draft_kwargs)
        except Exception as exc:
            err_msg = str(exc)
            comm_id = next_id(conn, "communication_logs")
            conn["communication_logs"].insert_one({
                "id": comm_id,
                "requirement_id": req["job_id"],
                "vendor_id": vid,
                "from_email": sender,
                "to_emails_json": json.dumps(to_list),
                "cc_emails_json": json.dumps(cc_list),
                "bcc_emails_json": json.dumps(bcc_list),
                "subject": final_subject,
                "body_html": final_html,
                "status": "FAILED",
                "graph_draft_id": None,
                "conversation_id": None,
                "internet_message_id": None,
                "sent_by": sender,
                "sent_at": None,
                "error_reason": err_msg,
                "created_at": now_iso,
                "updated_at": now_iso,
            })
            vd_id = next_id(conn, "vendor_dispatches")
            conn["vendor_dispatches"].insert_one({
                "id": vd_id,
                "requirement_id": req["job_id"],
                "vendor_id": vid,
                "comm_log_id": comm_id,
                "vendor_budget_snapshot": built["budget_display"],
                "jd_snapshot_json": json.dumps(built["jd_snapshot"]),
                "conversation_id": None,
                "internet_message_id": None,
                "subject_tag": built["subject_tag"],
                "sent_by": sender,
                "sent_at": None,
                "created_at": now_iso,
            })
            results.append({
                "vendor_id": vid,
                "company_name": v["company_name"],
                "comm_log_id": comm_id,
                "status": "FAILED",
                "error_reason": err_msg,
            })
            continue

        # 6b. Save CommunicationLog (PENDING)
        comm_id = next_id(conn, "communication_logs")
        conn["communication_logs"].insert_one({
            "id": comm_id,
            "requirement_id": req["job_id"],
            "vendor_id": vid,
            "from_email": sender,
            "to_emails_json": json.dumps(to_list),
            "cc_emails_json": json.dumps(cc_list),
            "bcc_emails_json": json.dumps(bcc_list),
            "subject": final_subject,
            "body_html": final_html,
            "status": "PENDING",
            "graph_draft_id": draft["id"],
            "conversation_id": draft["conversationId"],
            "internet_message_id": draft["internetMessageId"],
            "sent_by": sender,
            "sent_at": None,
            "error_reason": None,
            "created_at": now_iso,
            "updated_at": now_iso,
        })

        # 6c. Save VendorDispatch snapshot before sending
        vd_id = next_id(conn, "vendor_dispatches")
        conn["vendor_dispatches"].insert_one({
            "id": vd_id,
            "requirement_id": req["job_id"],
            "vendor_id": vid,
            "comm_log_id": comm_id,
            "vendor_budget_snapshot": built["budget_display"],
            "jd_snapshot_json": json.dumps(built["jd_snapshot"]),
            "conversation_id": draft["conversationId"],
            "internet_message_id": draft["internetMessageId"],
            "subject_tag": built["subject_tag"],
            "sent_by": sender,
            "sent_at": None,
            "created_at": now_iso,
        })

        # 6d. Send draft
        try:
            sender_fn(sender, draft["id"])
            sent_iso = datetime.now(timezone.utc).isoformat()
            conn["communication_logs"].update_one(
                {"id": comm_id},
                {"$set": {"status": "SENT", "sent_at": sent_iso, "updated_at": sent_iso}},
            )
            conn["vendor_dispatches"].update_many(
                {"comm_log_id": comm_id},
                {"$set": {"sent_at": sent_iso}},
            )
            results.append({
                "vendor_id": vid,
                "company_name": v["company_name"],
                "comm_log_id": comm_id,
                "status": "SENT",
                "sent_at": sent_iso,
                "conversation_id": draft["conversationId"],
                "internet_message_id": draft["internetMessageId"],
            })
        except Exception as exc:
            err_iso = datetime.now(timezone.utc).isoformat()
            err_msg = str(exc)
            conn["communication_logs"].update_one(
                {"id": comm_id},
                {"$set": {"status": "FAILED", "error_reason": err_msg, "updated_at": err_iso}},
            )
            results.append({
                "vendor_id": vid,
                "company_name": v["company_name"],
                "comm_log_id": comm_id,
                "status": "FAILED",
                "error_reason": err_msg,
            })

    return results


def retry_dispatch(
    *,
    conn: Database,
    comm_log_id: int,
    user_email: str,
    user_role: str,
    draft_creator: Callable[..., dict[str, str]] | None = None,
    draft_sender: Callable[..., None] | None = None,
) -> dict[str, Any]:
    creator = draft_creator or create_draft
    sender_fn = draft_sender or send_draft
    sender, _ = validate_sender_and_role(user_email, user_role)
    row = conn["communication_logs"].find_one({"id": comm_log_id})
    if not row:
        raise DispatchValidationError("CommunicationLog not found.")
    log = dict(row)
    mailbox = log["from_email"] or sender
    draft_id = log.get("graph_draft_id") or ""
    now_iso = datetime.now(timezone.utc).isoformat()

    def _recreate_and_update() -> str:
        to_list = json.loads(log["to_emails_json"])
        cc_list = json.loads(log["cc_emails_json"])
        bcc_list = json.loads(log.get("bcc_emails_json") or "[]")
        draft_kwargs: dict[str, Any] = {
            "to": to_list,
            "cc": cc_list,
            "subject": log["subject"],
            "html": log["body_html"],
            "reply_to": mailbox,
        }
        if bcc_list:
            draft_kwargs["bcc"] = bcc_list
        new_draft = creator(mailbox, **draft_kwargs)
        conn["communication_logs"].update_one(
            {"id": comm_log_id},
            {
                "$set": {
                    "graph_draft_id": new_draft["id"],
                    "conversation_id": new_draft["conversationId"],
                    "internet_message_id": new_draft["internetMessageId"],
                    "updated_at": now_iso,
                }
            },
        )
        conn["vendor_dispatches"].update_many(
            {"comm_log_id": comm_log_id},
            {
                "$set": {
                    "conversation_id": new_draft["conversationId"],
                    "internet_message_id": new_draft["internetMessageId"],
                }
            },
        )
        return new_draft["id"]

    try:
        if not draft_id:
            draft_id = _recreate_and_update()
        try:
            sender_fn(mailbox, draft_id)
        except GraphMailError as g_exc:
            if g_exc.status_code == 404 or g_exc.error_code in {"ErrorItemNotFound", "HTTP_404"}:
                draft_id = _recreate_and_update()
                sender_fn(mailbox, draft_id)
            else:
                raise

        sent_iso = datetime.now(timezone.utc).isoformat()
        conn["communication_logs"].update_one(
            {"id": comm_log_id},
            {"$set": {"status": "SENT", "sent_at": sent_iso, "error_reason": None, "updated_at": sent_iso}},
        )
        conn["vendor_dispatches"].update_many(
            {"comm_log_id": comm_log_id},
            {"$set": {"sent_at": sent_iso}},
        )
        return {"comm_log_id": comm_log_id, "status": "SENT", "sent_at": sent_iso}
    except Exception as exc:
        err_iso = datetime.now(timezone.utc).isoformat()
        err_msg = str(exc)
        conn["communication_logs"].update_one(
            {"id": comm_log_id},
            {"$set": {"status": "FAILED", "error_reason": err_msg, "updated_at": err_iso}},
        )
        return {"comm_log_id": comm_log_id, "status": "FAILED", "error_reason": err_msg}
