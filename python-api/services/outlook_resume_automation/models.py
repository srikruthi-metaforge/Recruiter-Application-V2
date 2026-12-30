"""Pure Python enums and dataclasses for Outlook Resume Automation (MongoDB-backed)."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional


def utcnow() -> datetime:
    """Return timezone-naive UTC datetime for consistent MongoDB storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ConnectionStatus(str, enum.Enum):
    CONNECTED = "CONNECTED"
    DISCONNECTED = "DISCONNECTED"
    INTERACTION_REQUIRED = "INTERACTION_REQUIRED"
    REVOKED = "REVOKED"


class FolderName(str, enum.Enum):
    INBOX = "inbox"
    JUNKEMAIL = "junkemail"


class SyncStatus(str, enum.Enum):
    IDLE = "IDLE"
    SYNCING = "SYNCING"
    FAILED = "FAILED"
    EXPIRED_RESYNCING = "EXPIRED_RESYNCING"


class ClassificationStatus(str, enum.Enum):
    RESUME = "RESUME"
    NOT_RESUME = "NOT_RESUME"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class ProcessingStatus(str, enum.Enum):
    EMAIL_DETECTED = "EMAIL_DETECTED"
    ATTACHMENT_FOUND = "ATTACHMENT_FOUND"
    ATTACHMENT_DOWNLOADING = "ATTACHMENT_DOWNLOADING"
    ATTACHMENT_DOWNLOADED = "ATTACHMENT_DOWNLOADED"
    ATTACHMENT_VALIDATING = "ATTACHMENT_VALIDATING"
    ATTACHMENT_VALIDATED = "ATTACHMENT_VALIDATED"
    CLASSIFYING = "CLASSIFYING"
    RESUME_DETECTED = "RESUME_DETECTED"
    NOT_RESUME = "NOT_RESUME"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    PARSER_PENDING = "PARSER_PENDING"
    PARSING = "PARSING"
    PARSED = "PARSED"
    PARSER_FAILED = "PARSER_FAILED"
    PROCESSING_FAILED = "PROCESSING_FAILED"
    RETRY_PENDING = "RETRY_PENDING"


@dataclass
class OutlookConnection:
    id: int
    metaforge_recruiter_id: str
    tenant_id: str
    outlook_email: str
    encrypted_msal_cache: str = ""
    recruiter_name: Optional[str] = None
    microsoft_oid: Optional[str] = None
    graph_user_id: Optional[str] = None
    connection_status: ConnectionStatus = ConnectionStatus.CONNECTED
    connected_at: datetime = field(default_factory=utcnow)
    last_successful_sync_at: Optional[datetime] = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass
class OutlookSyncState:
    id: int
    connection_id: int
    folder_name: FolderName
    delta_link: Optional[str] = None
    sync_status: SyncStatus = SyncStatus.IDLE
    last_error: Optional[str] = None
    last_synced_at: Optional[datetime] = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass
class ProcessedEmail:
    id: int
    connection_id: int
    graph_message_id: str
    folder_name: FolderName
    received_datetime: datetime
    immutable_id: Optional[str] = None
    sender_email: Optional[str] = None
    sender_name: Optional[str] = None
    subject: Optional[str] = None
    has_attachments: bool = False
    processing_status: ProcessingStatus = ProcessingStatus.EMAIL_DETECTED
    processed_at: Optional[datetime] = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass
class EmailAttachment:
    id: int
    processed_email_id: int
    graph_attachment_id: str
    attachment_name: str
    attachment_type: str = "#microsoft.graph.fileAttachment"
    mime_type: Optional[str] = None
    declared_size: int = 0
    actual_size: Optional[int] = None
    file_hash: Optional[str] = None
    storage_path: Optional[str] = None
    validation_status: Optional[str] = None
    classification: Optional[ClassificationStatus] = None
    classification_reason: Optional[str] = None
    processing_status: ProcessingStatus = ProcessingStatus.ATTACHMENT_FOUND
    parser_response_json: Optional[dict[str, Any]] = None
    error_message: Optional[str] = None
    retry_count: int = 0
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass
class ProcessingAuditLog:
    id: int
    metaforge_recruiter_id: str
    operation: str
    stage: str
    status: str
    processed_email_id: Optional[int] = None
    attachment_id: Optional[int] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    execution_time_ms: Optional[int] = None
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class ApprovedMailbox:
    id: int
    outlook_email: str
    metaforge_recruiter_id: Optional[str] = None
    recruiter_name: Optional[str] = None
    is_active: bool = True
    created_by_admin: Optional[str] = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass
class ResumeDedupRegistry:
    id: int
    file_hash: str
    first_connection_id: int
    status: str = "RESERVED"
    canonical_attachment_id: Optional[int] = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)
