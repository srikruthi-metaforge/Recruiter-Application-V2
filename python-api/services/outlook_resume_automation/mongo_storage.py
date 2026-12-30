"""MongoDB storage implementation for Outlook Resume Automation.

Stores all Outlook sync state, deduplication, emails, attachments, and audit logs
inside the existing `metaforge_recruiter_v2` MongoDB database.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any, Optional, Sequence

from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument
from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from .models import (
    ApprovedMailbox,
    ClassificationStatus,
    ConnectionStatus,
    EmailAttachment,
    FolderName,
    OutlookConnection,
    OutlookSyncState,
    ProcessedEmail,
    ProcessingAuditLog,
    ProcessingStatus,
    SyncStatus,
    utcnow,
)

logger = logging.getLogger(__name__)


class RecordNotFoundError(Exception):
    """Raised when an Outlook automation record does not exist."""


class DuplicateRecordError(Exception):
    """Raised when a unique constraint is violated."""


_client_lock = threading.Lock()
_clients: dict[str, MongoClient] = {}
_indexed_dbs: set[str] = set()


def get_mongo_database(uri: str, db_name: str) -> Database:
    """Return a shared, thread-safe PyMongo Database handle with indexes ensured."""
    with _client_lock:
        client = _clients.get(uri)
        if client is None:
            client = MongoClient(uri, serverSelectionTimeoutMS=5000)
            _clients[uri] = client
        db = client[db_name]
        cache_key = f"{uri}::{db_name}"
        if cache_key not in _indexed_dbs:
            try:
                _ensure_indexes(db)
                _indexed_dbs.add(cache_key)
            except Exception as exc:
                logger.warning("Could not ensure Outlook MongoDB indexes yet: %s", exc)
        return db


def _ensure_indexes(db: Database) -> None:
    db["outlook_connections"].create_index(
        [("metaforge_recruiter_id", ASCENDING)], unique=True, name="uq_outlook_conn_recruiter"
    )
    db["outlook_connections"].create_index(
        [("tenant_id", ASCENDING), ("outlook_email", ASCENDING)],
        name="idx_outlook_conn_tenant_email",
    )
    db["outlook_sync_states"].create_index(
        [("connection_id", ASCENDING), ("folder_name", ASCENDING)],
        unique=True,
        name="uq_outlook_sync_conn_folder",
    )
    db["outlook_processed_emails"].create_index(
        [("connection_id", ASCENDING), ("graph_message_id", ASCENDING)],
        unique=True,
        name="uq_outlook_email_conn_msg",
    )
    db["outlook_processed_emails"].create_index(
        [("connection_id", ASCENDING), ("received_datetime", DESCENDING)],
        name="idx_outlook_email_received",
    )
    db["outlook_email_attachments"].create_index(
        [("processed_email_id", ASCENDING), ("graph_attachment_id", ASCENDING)],
        unique=True,
        name="uq_outlook_att_email_graph",
    )
    db["outlook_email_attachments"].create_index(
        [("file_hash", ASCENDING)], name="idx_outlook_att_hash"
    )
    db["outlook_email_attachments"].create_index(
        [("processing_status", ASCENDING), ("retry_count", ASCENDING)],
        name="idx_outlook_att_retry",
    )
    db["outlook_processing_audit_logs"].create_index(
        [("metaforge_recruiter_id", ASCENDING), ("created_at", DESCENDING)],
        name="idx_outlook_audit_recruiter_ts",
    )
    db["outlook_approved_mailboxes"].create_index(
        [("outlook_email", ASCENDING)], unique=True, name="uq_outlook_approved_email"
    )
    db["outlook_resume_dedup_registry"].create_index(
        [("file_hash", ASCENDING)], unique=True, name="uq_outlook_dedup_hash"
    )


def _next_seq(db: Database, name: str) -> int:
    doc = db["counters"].find_one_and_update(
        {"_id": f"outlook_seq:{name}"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return int(doc["seq"])


def _to_connection(doc: dict[str, Any]) -> OutlookConnection:
    return OutlookConnection(
        id=int(doc["id"]),
        metaforge_recruiter_id=doc["metaforge_recruiter_id"],
        recruiter_name=doc.get("recruiter_name"),
        tenant_id=doc["tenant_id"],
        microsoft_oid=doc.get("microsoft_oid"),
        graph_user_id=doc.get("graph_user_id"),
        outlook_email=doc["outlook_email"],
        encrypted_msal_cache=doc.get("encrypted_msal_cache") or "",
        connection_status=ConnectionStatus(doc.get("connection_status", "CONNECTED")),
        connected_at=doc.get("connected_at") or utcnow(),
        last_successful_sync_at=doc.get("last_successful_sync_at"),
        created_at=doc.get("created_at") or utcnow(),
        updated_at=doc.get("updated_at") or utcnow(),
    )


def _to_sync_state(doc: dict[str, Any]) -> OutlookSyncState:
    return OutlookSyncState(
        id=int(doc["id"]),
        connection_id=int(doc["connection_id"]),
        folder_name=FolderName(doc["folder_name"]),
        delta_link=doc.get("delta_link"),
        sync_status=SyncStatus(doc.get("sync_status", "IDLE")),
        last_error=doc.get("last_error"),
        last_synced_at=doc.get("last_synced_at"),
        created_at=doc.get("created_at") or utcnow(),
        updated_at=doc.get("updated_at") or utcnow(),
    )


def _to_email(doc: dict[str, Any]) -> ProcessedEmail:
    return ProcessedEmail(
        id=int(doc["id"]),
        connection_id=int(doc["connection_id"]),
        graph_message_id=doc["graph_message_id"],
        immutable_id=doc.get("immutable_id"),
        folder_name=FolderName(doc["folder_name"]),
        sender_email=doc.get("sender_email"),
        sender_name=doc.get("sender_name"),
        subject=doc.get("subject"),
        received_datetime=doc.get("received_datetime") or utcnow(),
        has_attachments=bool(doc.get("has_attachments", False)),
        processing_status=ProcessingStatus(doc.get("processing_status", "EMAIL_DETECTED")),
        processed_at=doc.get("processed_at"),
        created_at=doc.get("created_at") or utcnow(),
        updated_at=doc.get("updated_at") or utcnow(),
    )


def _to_attachment(doc: dict[str, Any]) -> EmailAttachment:
    cls_raw = doc.get("classification")
    return EmailAttachment(
        id=int(doc["id"]),
        processed_email_id=int(doc["processed_email_id"]),
        graph_attachment_id=doc["graph_attachment_id"],
        attachment_name=doc["attachment_name"],
        attachment_type=doc.get("attachment_type") or "#microsoft.graph.fileAttachment",
        mime_type=doc.get("mime_type"),
        declared_size=int(doc.get("declared_size", 0)),
        actual_size=doc.get("actual_size"),
        file_hash=doc.get("file_hash"),
        storage_path=doc.get("storage_path"),
        validation_status=doc.get("validation_status"),
        classification=ClassificationStatus(cls_raw) if cls_raw else None,
        classification_reason=doc.get("classification_reason"),
        processing_status=ProcessingStatus(doc.get("processing_status", "ATTACHMENT_FOUND")),
        parser_response_json=doc.get("parser_response_json"),
        error_message=doc.get("error_message"),
        retry_count=int(doc.get("retry_count", 0)),
        created_at=doc.get("created_at") or utcnow(),
        updated_at=doc.get("updated_at") or utcnow(),
    )


def _to_audit(doc: dict[str, Any]) -> ProcessingAuditLog:
    return ProcessingAuditLog(
        id=int(doc["id"]),
        metaforge_recruiter_id=doc["metaforge_recruiter_id"],
        processed_email_id=doc.get("processed_email_id"),
        attachment_id=doc.get("attachment_id"),
        operation=doc["operation"],
        stage=doc["stage"],
        status=doc["status"],
        error_code=doc.get("error_code"),
        error_message=doc.get("error_message"),
        execution_time_ms=doc.get("execution_time_ms"),
        created_at=doc.get("created_at") or utcnow(),
    )


def _to_approved(doc: dict[str, Any]) -> ApprovedMailbox:
    return ApprovedMailbox(
        id=int(doc["id"]),
        outlook_email=doc["outlook_email"],
        metaforge_recruiter_id=doc.get("metaforge_recruiter_id"),
        recruiter_name=doc.get("recruiter_name"),
        is_active=bool(doc.get("is_active", True)),
        created_by_admin=doc.get("created_by_admin"),
        created_at=doc.get("created_at") or utcnow(),
        updated_at=doc.get("updated_at") or utcnow(),
    )


class MongoConnectionStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._col: Collection = db["outlook_connections"]

    def create(
        self,
        *,
        metaforge_recruiter_id: str,
        tenant_id: str,
        microsoft_oid: Optional[str],
        graph_user_id: Optional[str],
        outlook_email: str,
        encrypted_msal_cache: str = "",
        recruiter_name: Optional[str] = None,
        connection_status: ConnectionStatus = ConnectionStatus.CONNECTED,
    ) -> OutlookConnection:
        now = utcnow()
        doc = {
            "id": _next_seq(self._db, "connections"),
            "metaforge_recruiter_id": metaforge_recruiter_id.strip(),
            "recruiter_name": (recruiter_name or "").strip() or None,
            "tenant_id": tenant_id.strip(),
            "microsoft_oid": microsoft_oid,
            "graph_user_id": graph_user_id,
            "outlook_email": outlook_email.strip().lower(),
            "encrypted_msal_cache": encrypted_msal_cache,
            "connection_status": connection_status.value,
            "connected_at": now,
            "last_successful_sync_at": None,
            "created_at": now,
            "updated_at": now,
        }
        try:
            self._col.insert_one(doc)
        except DuplicateKeyError as exc:
            raise DuplicateRecordError(str(exc)) from exc
        return _to_connection(doc)

    def get_by_id(
        self, connection_id: int, *, metaforge_recruiter_id: Optional[str] = None
    ) -> Optional[OutlookConnection]:
        q: dict[str, Any] = {"id": int(connection_id)}
        if metaforge_recruiter_id is not None:
            q["metaforge_recruiter_id"] = metaforge_recruiter_id
        doc = self._col.find_one(q)
        return _to_connection(doc) if doc else None

    def get_by_recruiter(self, metaforge_recruiter_id: str) -> Optional[OutlookConnection]:
        doc = self._col.find_one({"metaforge_recruiter_id": metaforge_recruiter_id.strip()})
        return _to_connection(doc) if doc else None

    def get_by_tenant_and_email(
        self, tenant_id: str, outlook_email: str
    ) -> Optional[OutlookConnection]:
        doc = self._col.find_one(
            {
                "tenant_id": tenant_id.strip(),
                "outlook_email": outlook_email.strip().lower(),
            }
        )
        return _to_connection(doc) if doc else None

    def register_mailbox(
        self,
        *,
        metaforge_recruiter_id: str,
        tenant_id: str,
        outlook_email: str,
        recruiter_name: Optional[str] = None,
    ) -> OutlookConnection:
        rec_id = metaforge_recruiter_id.strip()
        email_norm = outlook_email.strip().lower()
        existing = self._col.find_one({"metaforge_recruiter_id": rec_id})
        now = utcnow()
        if existing:
            email_changed = (existing.get("outlook_email") or "").lower() != email_norm
            self._col.update_one(
                {"id": existing["id"]},
                {
                    "$set": {
                        "tenant_id": tenant_id.strip(),
                        "outlook_email": email_norm,
                        "recruiter_name": (recruiter_name or "").strip() or existing.get("recruiter_name"),
                        "connection_status": ConnectionStatus.CONNECTED.value,
                        "updated_at": now,
                    }
                },
            )
            if email_changed:
                self._db["outlook_sync_states"].update_many(
                    {"connection_id": existing["id"]},
                    {"$set": {"delta_link": None, "sync_status": SyncStatus.IDLE.value, "updated_at": now}},
                )
            refreshed = self._col.find_one({"id": existing["id"]})
            return _to_connection(refreshed)  # type: ignore[arg-type]

        return self.create(
            metaforge_recruiter_id=rec_id,
            tenant_id=tenant_id,
            microsoft_oid=None,
            graph_user_id=None,
            outlook_email=email_norm,
            recruiter_name=recruiter_name,
            connection_status=ConnectionStatus.CONNECTED,
        )

    def list_active_connections(
        self,
        *,
        tenant_id: Optional[str] = None,
        approved_mailboxes: Optional[set[str]] = None,
    ) -> Sequence[OutlookConnection]:
        q: dict[str, Any] = {"connection_status": ConnectionStatus.CONNECTED.value}
        if tenant_id:
            q["tenant_id"] = tenant_id.strip()
        rows = [_to_connection(d) for d in self._col.find(q)]
        if approved_mailboxes is not None:
            allowed = {e.strip().lower() for e in approved_mailboxes}
            rows = [r for r in rows if r.outlook_email.lower() in allowed]
        return rows

    def update_status(
        self,
        connection_id: int,
        *,
        metaforge_recruiter_id: str,
        connection_status: ConnectionStatus,
        last_successful_sync_at: Optional[datetime] = None,
    ) -> OutlookConnection:
        updates: dict[str, Any] = {
            "connection_status": connection_status.value,
            "updated_at": utcnow(),
        }
        if last_successful_sync_at is not None:
            updates["last_successful_sync_at"] = last_successful_sync_at
        doc = self._col.find_one_and_update(
            {"id": int(connection_id), "metaforge_recruiter_id": metaforge_recruiter_id},
            {"$set": updates},
            return_document=ReturnDocument.AFTER,
        )
        if not doc:
            raise RecordNotFoundError(f"Connection {connection_id} not found.")
        return _to_connection(doc)


class MongoSyncStateStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._col: Collection = db["outlook_sync_states"]

    def get_by_connection_and_folder(
        self, connection_id: int, folder_name: FolderName
    ) -> Optional[OutlookSyncState]:
        doc = self._col.find_one(
            {"connection_id": int(connection_id), "folder_name": folder_name.value}
        )
        return _to_sync_state(doc) if doc else None

    def get_or_create(self, connection_id: int, folder_name: FolderName) -> OutlookSyncState:
        existing = self.get_by_connection_and_folder(connection_id, folder_name)
        if existing:
            return existing
        now = utcnow()
        doc = {
            "id": _next_seq(self._db, "sync_states"),
            "connection_id": int(connection_id),
            "folder_name": folder_name.value,
            "delta_link": None,
            "sync_status": SyncStatus.IDLE.value,
            "last_error": None,
            "last_synced_at": None,
            "created_at": now,
            "updated_at": now,
        }
        try:
            self._col.insert_one(doc)
            return _to_sync_state(doc)
        except DuplicateKeyError:
            found = self.get_by_connection_and_folder(connection_id, folder_name)
            return found  # type: ignore[return-value]

    def update_sync_state(
        self,
        sync_state_id: int,
        *,
        connection_id: int,
        sync_status: SyncStatus,
        delta_link: Optional[str] = None,
        last_error: Optional[str] = None,
    ) -> OutlookSyncState:
        now = utcnow()
        updates: dict[str, Any] = {
            "sync_status": sync_status.value,
            "last_error": last_error,
            "updated_at": now,
        }
        if delta_link is not None:
            updates["delta_link"] = delta_link
        if sync_status == SyncStatus.IDLE:
            updates["last_synced_at"] = now
        doc = self._col.find_one_and_update(
            {"id": int(sync_state_id), "connection_id": int(connection_id)},
            {"$set": updates},
            return_document=ReturnDocument.AFTER,
        )
        if not doc:
            raise RecordNotFoundError(f"SyncState {sync_state_id} not found.")
        return _to_sync_state(doc)


class MongoProcessedEmailStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._col: Collection = db["outlook_processed_emails"]

    def create(
        self,
        *,
        connection_id: int,
        graph_message_id: str,
        folder_name: FolderName,
        received_datetime: datetime,
        immutable_id: Optional[str] = None,
        sender_email: Optional[str] = None,
        sender_name: Optional[str] = None,
        subject: Optional[str] = None,
        has_attachments: bool = False,
        processing_status: ProcessingStatus = ProcessingStatus.EMAIL_DETECTED,
    ) -> ProcessedEmail:
        now = utcnow()
        doc = {
            "id": _next_seq(self._db, "processed_emails"),
            "connection_id": int(connection_id),
            "graph_message_id": graph_message_id,
            "immutable_id": immutable_id,
            "folder_name": folder_name.value,
            "sender_email": sender_email,
            "sender_name": sender_name,
            "subject": subject,
            "received_datetime": received_datetime,
            "has_attachments": bool(has_attachments),
            "processing_status": processing_status.value,
            "processed_at": None,
            "created_at": now,
            "updated_at": now,
        }
        try:
            self._col.insert_one(doc)
        except DuplicateKeyError as exc:
            raise DuplicateRecordError(str(exc)) from exc
        return _to_email(doc)

    def get_by_graph_message_id(
        self, connection_id: int, graph_message_id: str
    ) -> Optional[ProcessedEmail]:
        doc = self._col.find_one(
            {"connection_id": int(connection_id), "graph_message_id": graph_message_id}
        )
        return _to_email(doc) if doc else None

    def list_by_connection(
        self, connection_id: int, *, limit: int = 50, offset: int = 0
    ) -> Sequence[ProcessedEmail]:
        cursor = (
            self._col.find({"connection_id": int(connection_id)})
            .sort("received_datetime", DESCENDING)
            .skip(int(offset))
            .limit(int(limit))
        )
        return [_to_email(d) for d in cursor]

    def update_status(
        self,
        email_id: int,
        *,
        connection_id: int,
        processing_status: ProcessingStatus,
        processed_at: Optional[datetime] = None,
    ) -> ProcessedEmail:
        updates: dict[str, Any] = {
            "processing_status": processing_status.value,
            "updated_at": utcnow(),
        }
        if processed_at is not None:
            updates["processed_at"] = processed_at
        doc = self._col.find_one_and_update(
            {"id": int(email_id), "connection_id": int(connection_id)},
            {"$set": updates},
            return_document=ReturnDocument.AFTER,
        )
        if not doc:
            raise RecordNotFoundError(f"ProcessedEmail {email_id} not found.")
        return _to_email(doc)


class MongoEmailAttachmentStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._col: Collection = db["outlook_email_attachments"]

    def create(
        self,
        *,
        processed_email_id: int,
        graph_attachment_id: str,
        attachment_name: str,
        attachment_type: str,
        mime_type: Optional[str] = None,
        declared_size: int = 0,
        actual_size: Optional[int] = None,
        file_hash: Optional[str] = None,
        storage_path: Optional[str] = None,
        processing_status: ProcessingStatus = ProcessingStatus.ATTACHMENT_FOUND,
    ) -> EmailAttachment:
        now = utcnow()
        doc = {
            "id": _next_seq(self._db, "email_attachments"),
            "processed_email_id": int(processed_email_id),
            "graph_attachment_id": graph_attachment_id,
            "attachment_name": attachment_name,
            "attachment_type": attachment_type,
            "mime_type": mime_type,
            "declared_size": int(declared_size),
            "actual_size": actual_size,
            "file_hash": file_hash,
            "storage_path": storage_path,
            "validation_status": None,
            "classification": None,
            "classification_reason": None,
            "processing_status": processing_status.value,
            "parser_response_json": None,
            "error_message": None,
            "retry_count": 0,
            "created_at": now,
            "updated_at": now,
        }
        try:
            self._col.insert_one(doc)
        except DuplicateKeyError as exc:
            raise DuplicateRecordError(str(exc)) from exc
        return _to_attachment(doc)

    def get_by_email_and_graph_id(
        self, processed_email_id: int, graph_attachment_id: str
    ) -> Optional[EmailAttachment]:
        doc = self._col.find_one(
            {
                "processed_email_id": int(processed_email_id),
                "graph_attachment_id": graph_attachment_id,
            }
        )
        return _to_attachment(doc) if doc else None

    def list_retryable_failed(
        self, connection_id: int, *, max_retries: int = 3, limit: int = 50
    ) -> Sequence[EmailAttachment]:
        email_ids = [
            int(e["id"])
            for e in self._db["outlook_processed_emails"].find(
                {"connection_id": int(connection_id)}, {"id": 1}
            )
        ]
        if not email_ids:
            return []
        cursor = (
            self._col.find(
                {
                    "processed_email_id": {"$in": email_ids},
                    "processing_status": {
                        "$in": [
                            ProcessingStatus.PARSER_FAILED.value,
                            ProcessingStatus.RETRY_PENDING.value,
                        ]
                    },
                    "retry_count": {"$lt": int(max_retries)},
                }
            )
            .sort("created_at", ASCENDING)
            .limit(int(limit))
        )
        return [_to_attachment(d) for d in cursor]

    def update_processing_result(
        self,
        attachment_id: int,
        *,
        processing_status: ProcessingStatus,
        validation_status: Optional[str] = None,
        actual_size: Optional[int] = None,
        file_hash: Optional[str] = None,
        storage_path: Optional[str] = None,
        classification: Optional[ClassificationStatus] = None,
        classification_reason: Optional[str] = None,
        parser_response_json: Optional[dict[str, Any]] = None,
        error_message: Optional[str] = None,
        increment_retry: bool = False,
    ) -> EmailAttachment:
        set_doc: dict[str, Any] = {
            "processing_status": processing_status.value,
            "updated_at": utcnow(),
        }
        if validation_status is not None:
            set_doc["validation_status"] = validation_status
        if actual_size is not None:
            set_doc["actual_size"] = actual_size
        if file_hash is not None:
            set_doc["file_hash"] = file_hash
        if storage_path is not None:
            set_doc["storage_path"] = storage_path
        if classification is not None:
            set_doc["classification"] = classification.value
        if classification_reason is not None:
            set_doc["classification_reason"] = classification_reason
        if parser_response_json is not None:
            set_doc["parser_response_json"] = parser_response_json
        if error_message is not None:
            set_doc["error_message"] = error_message

        update: dict[str, Any] = {"$set": set_doc}
        if increment_retry:
            update["$inc"] = {"retry_count": 1}

        doc = self._col.find_one_and_update(
            {"id": int(attachment_id)},
            update,
            return_document=ReturnDocument.AFTER,
        )
        if not doc:
            raise RecordNotFoundError(f"EmailAttachment {attachment_id} not found.")
        return _to_attachment(doc)


class MongoAuditLogStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._col: Collection = db["outlook_processing_audit_logs"]

    def append(
        self,
        *,
        metaforge_recruiter_id: str,
        operation: str,
        stage: str,
        status: str,
        processed_email_id: Optional[int] = None,
        attachment_id: Optional[int] = None,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
        execution_time_ms: Optional[int] = None,
    ) -> ProcessingAuditLog:
        doc = {
            "id": _next_seq(self._db, "audit_logs"),
            "metaforge_recruiter_id": metaforge_recruiter_id,
            "processed_email_id": processed_email_id,
            "attachment_id": attachment_id,
            "operation": operation,
            "stage": stage,
            "status": status,
            "error_code": error_code,
            "error_message": (error_message or "")[:2000] if error_message else None,
            "execution_time_ms": execution_time_ms,
            "created_at": utcnow(),
        }
        self._col.insert_one(doc)
        return _to_audit(doc)

    def list_by_recruiter(
        self, metaforge_recruiter_id: str, *, limit: int = 100
    ) -> Sequence[ProcessingAuditLog]:
        cursor = (
            self._col.find({"metaforge_recruiter_id": metaforge_recruiter_id})
            .sort("created_at", DESCENDING)
            .limit(int(limit))
        )
        return [_to_audit(d) for d in cursor]


class MongoApprovedMailboxStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._col: Collection = db["outlook_approved_mailboxes"]

    def get_by_email(self, outlook_email: str) -> Optional[ApprovedMailbox]:
        doc = self._col.find_one({"outlook_email": outlook_email.strip().lower()})
        return _to_approved(doc) if doc else None

    def list_all(self) -> Sequence[ApprovedMailbox]:
        return [_to_approved(d) for d in self._col.find().sort("outlook_email", ASCENDING)]

    def upsert(
        self,
        outlook_email: str,
        *,
        metaforge_recruiter_id: Optional[str] = None,
        recruiter_name: Optional[str] = None,
        is_active: bool = True,
        created_by_admin: Optional[str] = None,
    ) -> ApprovedMailbox:
        email_norm = outlook_email.strip().lower()
        now = utcnow()
        existing = self._col.find_one({"outlook_email": email_norm})
        if existing:
            self._col.update_one(
                {"outlook_email": email_norm},
                {
                    "$set": {
                        "metaforge_recruiter_id": metaforge_recruiter_id or existing.get("metaforge_recruiter_id"),
                        "recruiter_name": recruiter_name or existing.get("recruiter_name"),
                        "is_active": bool(is_active),
                        "updated_at": now,
                    }
                },
            )
            return _to_approved(self._col.find_one({"outlook_email": email_norm}))  # type: ignore[arg-type]

        doc = {
            "id": _next_seq(self._db, "approved_mailboxes"),
            "outlook_email": email_norm,
            "metaforge_recruiter_id": metaforge_recruiter_id,
            "recruiter_name": recruiter_name,
            "is_active": bool(is_active),
            "created_by_admin": created_by_admin,
            "created_at": now,
            "updated_at": now,
        }
        self._col.insert_one(doc)
        return _to_approved(doc)

    def set_active(self, outlook_email: str, *, is_active: bool) -> ApprovedMailbox:
        email_norm = outlook_email.strip().lower()
        doc = self._col.find_one_and_update(
            {"outlook_email": email_norm},
            {"$set": {"is_active": bool(is_active), "updated_at": utcnow()}},
            return_document=ReturnDocument.AFTER,
        )
        if not doc:
            raise RecordNotFoundError(f"Approved mailbox {email_norm} not found.")
        return _to_approved(doc)


class MongoResumeDedupStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._col: Collection = db["outlook_resume_dedup_registry"]

    def try_reserve_hash(self, file_hash: str, *, connection_id: int) -> bool:
        now = utcnow()
        try:
            self._col.insert_one(
                {
                    "id": _next_seq(self._db, "dedup_registry"),
                    "file_hash": file_hash,
                    "first_connection_id": int(connection_id),
                    "status": "RESERVED",
                    "canonical_attachment_id": None,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            return True
        except DuplicateKeyError:
            # Allow retry if previous attempt failed.
            updated = self._col.find_one_and_update(
                {"file_hash": file_hash, "status": "FAILED"},
                {"$set": {"status": "RESERVED", "updated_at": now}},
            )
            return updated is not None

    def mark_parsed(self, file_hash: str, *, attachment_id: int) -> None:
        self._col.update_one(
            {"file_hash": file_hash},
            {
                "$set": {
                    "status": "PARSED",
                    "canonical_attachment_id": int(attachment_id),
                    "updated_at": utcnow(),
                }
            },
        )

    def mark_failed(self, file_hash: str) -> None:
        self._col.update_one(
            {"file_hash": file_hash},
            {"$set": {"status": "FAILED", "updated_at": utcnow()}},
        )

    def release_reservation(self, file_hash: str) -> None:
        self._col.delete_one({"file_hash": file_hash, "status": "RESERVED"})


class MongoOutlookUnitOfWork:
    """MongoDB Unit of Work mirroring the handover's OutlookStorageUnitOfWork contract."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.connections = MongoConnectionStore(db)
        self.sync_states = MongoSyncStateStore(db)
        self.emails = MongoProcessedEmailStore(db)
        self.attachments = MongoEmailAttachmentStore(db)
        self.audit_logs = MongoAuditLogStore(db)
        self.approved_mailboxes = MongoApprovedMailboxStore(db)
        self.dedup = MongoResumeDedupStore(db)

    def commit(self) -> None:
        # PyMongo writes are immediately atomic per document.
        return None

    def rollback(self) -> None:
        return None

    def is_backfill_completed(self, connection_id: int) -> bool:
        doc = self.db["outlook_connections"].find_one(
            {"id": int(connection_id)}, {"backfill_completed_at": 1}
        )
        return bool(doc and doc.get("backfill_completed_at"))

    def mark_backfill_completed(self, connection_id: int, *, from_iso: str) -> None:
        now = utcnow()
        self.db["outlook_connections"].update_one(
            {"id": int(connection_id)},
            {
                "$set": {
                    "backfill_from_iso": from_iso,
                    "backfill_completed_at": now,
                    "updated_at": now,
                }
            },
        )

    def get_last_successful_sync_at(self, connection_id: int) -> Optional[datetime]:
        doc = self.db["outlook_connections"].find_one(
            {"id": int(connection_id)}, {"last_successful_sync_at": 1}
        )
        val = doc.get("last_successful_sync_at") if doc else None
        return val if isinstance(val, datetime) else None

    def list_active_org_recruiters(self, allowed_domain: str) -> list[dict[str, str]]:
        """Read active organizational recruiters directly from the main V2 `users` collection."""
        domain_suffix = f"@{allowed_domain.strip().lower().lstrip('@')}"
        cursor = self.db["users"].find(
            {
                "role": {"$in": ["recruiter", "lead"]},
                "active": True,
                "deletedAt": None,
            },
            {"userId": 1, "name": 1, "email": 1},
        )
        results: list[dict[str, str]] = []
        for u in cursor:
            email = str(u.get("email") or "").strip().lower()
            if not email or not email.endswith(domain_suffix):
                continue
            rec_id = str(u.get("userId") or u.get("_id") or "").strip()
            if not rec_id:
                continue
            results.append(
                {
                    "metaforge_recruiter_id": rec_id,
                    "recruiter_name": str(u.get("name") or "").strip(),
                    "outlook_email": email,
                }
            )
        return results
