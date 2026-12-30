"""Configuration for the Outlook Resume Automation service inside python-api."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_PYTHON_API_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_STORAGE_DIR = _PYTHON_API_ROOT / "data" / "outlook_attachments"


def _env_bool(name: str, default: bool = False) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class OutlookSettings:
    # MongoDB (shared with metaforge_recruiter_v2)
    mongodb_uri: str
    mongodb_db_name: str

    # Microsoft Entra ID (Application Client Credentials)
    microsoft_auth_mode: str
    microsoft_tenant_id: str
    microsoft_client_id: str
    microsoft_client_secret: str
    microsoft_graph_scope: str
    allowed_mailbox_domain: str

    # Resume Parser (defaults to in-process inside python-api to avoid self-HTTP deadlock)
    resume_parser_mode: str
    resume_parser_base_url: str
    resume_parser_parse_path: str
    resume_parser_health_path: str
    resume_parser_api_key: str
    resume_parser_timeout_seconds: int

    # Main Recruiter Application Candidate Repository (NestJS insert-only endpoint)
    candidate_repository_sync_enabled: bool
    candidate_repository_base_url: str
    candidate_repository_deliver_path: str
    candidate_repository_api_key: str
    candidate_repository_timeout_seconds: int

    # Attachment storage & limits
    attachment_storage_dir: str
    max_attachment_size_bytes: int
    max_parser_retries: int
    max_delta_pages_per_chunk: int

    # Backfill & daily window settings
    backfill_from_date: str
    daily_lookback_hours: int

    # Token encryption (only needed for delegated fallback mode)
    oauth_token_encryption_key: str

    # Runtime toggles
    outlook_sync_enabled: bool


@lru_cache(maxsize=1)
def get_outlook_settings() -> OutlookSettings:
    return OutlookSettings(
        mongodb_uri=(
            os.environ.get("MONGODB_URI")
            or "mongodb://127.0.0.1:27017/metaforge_recruiter_v2"
        ).strip(),
        mongodb_db_name=(
            os.environ.get("MONGODB_DB_NAME") or "metaforge_recruiter_v2"
        ).strip(),
        microsoft_auth_mode=(
            os.environ.get("OUTLOOK_MICROSOFT_AUTH_MODE")
            or os.environ.get("MICROSOFT_AUTH_MODE")
            or "client_credentials"
        ).strip().lower(),
        microsoft_tenant_id=(
            os.environ.get("OUTLOOK_MICROSOFT_TENANT_ID")
            or os.environ.get("MICROSOFT_TENANT_ID")
            or ""
        ).strip(),
        microsoft_client_id=(
            os.environ.get("OUTLOOK_MICROSOFT_CLIENT_ID")
            or os.environ.get("MICROSOFT_CLIENT_ID")
            or ""
        ).strip(),
        microsoft_client_secret=(
            os.environ.get("OUTLOOK_MICROSOFT_CLIENT_SECRET")
            or os.environ.get("MICROSOFT_CLIENT_SECRET")
            or ""
        ).strip(),
        microsoft_graph_scope=(
            os.environ.get("OUTLOOK_MICROSOFT_GRAPH_SCOPE")
            or os.environ.get("MICROSOFT_GRAPH_SCOPE")
            or "https://graph.microsoft.com/.default"
        ).strip(),
        allowed_mailbox_domain=(
            os.environ.get("OUTLOOK_ALLOWED_MAILBOX_DOMAIN")
            or os.environ.get("ALLOWED_MAILBOX_DOMAIN")
            or "metaforgeit.com"
        ).strip().lower().lstrip("@"),
        resume_parser_mode=(
            os.environ.get("OUTLOOK_RESUME_PARSER_MODE") or "in_process"
        ).strip().lower(),
        resume_parser_base_url=(
            os.environ.get("RESUME_PARSER_BASE_URL") or "http://127.0.0.1:8000"
        ).strip(),
        resume_parser_parse_path=(
            os.environ.get("RESUME_PARSER_PARSE_PATH") or "/api/resume/parse"
        ).strip(),
        resume_parser_health_path=(
            os.environ.get("RESUME_PARSER_HEALTH_PATH") or "/api/resume/health"
        ).strip(),
        resume_parser_api_key=(os.environ.get("PYTHON_API_KEY") or "").strip(),
        resume_parser_timeout_seconds=_env_int("RESUME_PARSER_TIMEOUT_SECONDS", 90),
        candidate_repository_sync_enabled=_env_bool(
            "CANDIDATE_REPOSITORY_SYNC_ENABLED", True
        ),
        candidate_repository_base_url=(
            os.environ.get("CANDIDATE_REPOSITORY_BASE_URL")
            or os.environ.get("METAFORGE_API_URL")
            or "http://127.0.0.1:3001"
        ).strip(),
        candidate_repository_deliver_path=(
            os.environ.get("CANDIDATE_REPOSITORY_DELIVER_PATH")
            or "/api/v1/candidates/outlook-import"
        ).strip(),
        candidate_repository_api_key=(
            os.environ.get("INTERNAL_AUTOMATION_API_KEY")
            or os.environ.get("CANDIDATE_REPOSITORY_API_KEY")
            or ""
        ).strip(),
        candidate_repository_timeout_seconds=_env_int(
            "CANDIDATE_REPOSITORY_TIMEOUT_SECONDS", 30
        ),
        attachment_storage_dir=(
            os.environ.get("OUTLOOK_ATTACHMENT_STORAGE_DIR")
            or str(_DEFAULT_STORAGE_DIR)
        ).strip(),
        max_attachment_size_bytes=_env_int(
            "OUTLOOK_MAX_ATTACHMENT_SIZE_BYTES", 15 * 1024 * 1024
        ),
        max_parser_retries=_env_int("OUTLOOK_MAX_PARSER_RETRIES", 3),
        max_delta_pages_per_chunk=_env_int("OUTLOOK_MAX_DELTA_PAGES", 20),
        backfill_from_date=(
            os.environ.get("OUTLOOK_BACKFILL_FROM") or "2026-01-01"
        ).strip(),
        daily_lookback_hours=max(1, _env_int("OUTLOOK_RESUME_LOOKBACK_HOURS", 25)),
        oauth_token_encryption_key=(
            os.environ.get("OAUTH_TOKEN_ENCRYPTION_KEY") or ""
        ).strip(),
        outlook_sync_enabled=_env_bool("OUTLOOK_RESUME_SYNC_ENABLED", True),
    )
