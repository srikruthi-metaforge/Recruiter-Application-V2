"""MongoDB connection, sequence IDs, indexes, and transaction helpers for vendor automation."""

from __future__ import annotations

import os
from typing import Any, Callable, TypeVar

from pymongo import ASCENDING, MongoClient, ReturnDocument
from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, OperationFailure

DEFAULT_MONGODB_URI = "mongodb://localhost:27017"
DEFAULT_MONGODB_DB_NAME = "metaforge_recruiter_v2"

_T = TypeVar("_T")

_INT_ID_COLLECTIONS: tuple[str, ...] = (
    "vendors",
    "vendor_dispatches",
    "communication_logs",
    "vendor_replies",
    "vendor_resume_files",
    "vendor_inbox_sync_state",
    "candidates",
    "requirement_candidates",
    "requirement_candidate_sources",
    "candidate_audit_logs",
)


def connect_mongo(
    uri: str | None = None,
    db_name: str | None = None,
    *,
    ensure_idx: bool = True,
) -> Database:
    """Create a MongoClient from env vars (or args) and return the target Database."""
    mongo_uri = (uri or os.environ.get("MONGODB_URI") or DEFAULT_MONGODB_URI).strip()
    target_db = (db_name or os.environ.get("MONGODB_DB_NAME") or DEFAULT_MONGODB_DB_NAME).strip()
    client: MongoClient = MongoClient(mongo_uri)
    db = client[target_db]
    if ensure_idx:
        ensure_indexes(db)
    return db


def next_id(db: Database, collection_name: str, *, session: Any = None) -> int:
    """Atomically allocate the next integer id for a collection (matches SQLite lastrowid)."""
    doc = db["counters"].find_one_and_update(
        {"_id": collection_name},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
        session=session,
    )
    return int(doc["seq"])


def strip_id(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return a shallow copy of a MongoDB document without its internal _id field."""
    if doc is None:
        return None
    out = dict(doc)
    out.pop("_id", None)
    return out


def insert_or_ignore(collection: Collection, doc: dict[str, Any], *, session: Any = None) -> bool:
    """Insert a document, returning False instead of raising if a unique index rejects it."""
    try:
        collection.insert_one(dict(doc), session=session)
        return True
    except DuplicateKeyError:
        return False


def ensure_indexes(db: Database) -> None:
    """Create unique and lookup indexes mirroring the original SQLite schema constraints."""
    for name in _INT_ID_COLLECTIONS:
        if name == "candidates":
            # Shared with NestJS Recruiter Portal (uses _id/candidateId instead of integer id).
            existing = db[name].index_information().get(f"uq_{name}_id")
            if existing and not existing.get("partialFilterExpression"):
                db[name].drop_index(f"uq_{name}_id")
            db[name].create_index(
                [("id", ASCENDING)],
                unique=True,
                name=f"uq_{name}_id",
                partialFilterExpression={"id": {"$exists": True, "$type": "number"}},
            )
        else:
            db[name].create_index([("id", ASCENDING)], unique=True, name=f"uq_{name}_id")

    # Composite unique constraints (replaces SQLite INSERT OR IGNORE / ON CONFLICT)
    db["vendor_inbox_sync_state"].create_index(
        [("mailbox", ASCENDING), ("folder_id", ASCENDING)],
        unique=True,
        name="uq_sync_state_mailbox_folder",
    )
    db["vendor_replies"].create_index(
        [("mailbox", ASCENDING), ("graph_message_id", ASCENDING)],
        unique=True,
        name="uq_vendor_replies_mailbox_msg",
    )
    db["vendor_resume_files"].create_index(
        [("reply_id", ASCENDING), ("graph_attachment_id", ASCENDING)],
        unique=True,
        name="uq_vendor_resume_files_reply_att",
    )
    db["requirement_candidates"].create_index(
        [("requirement_id", ASCENDING), ("candidate_id", ASCENDING)],
        unique=True,
        name="uq_req_candidates_req_cand",
    )
    db["requirement_candidate_sources"].create_index(
        [("requirement_candidate_id", ASCENDING), ("attachment_id", ASCENDING)],
        unique=True,
        name="uq_req_cand_sources_rc_att",
    )

    # Lookup indexes
    db["vendor_dispatches"].create_index([("internet_message_id", ASCENDING)], name="idx_vd_inet_msg_id")
    db["vendor_dispatches"].create_index([("conversation_id", ASCENDING)], name="idx_vd_conv_id")
    db["vendor_dispatches"].create_index([("requirement_id", ASCENDING)], name="idx_vd_req_id")
    db["vendor_dispatches"].create_index([("comm_log_id", ASCENDING)], name="idx_vd_comm_log_id")

    db["vendor_replies"].create_index([("match_status", ASCENDING)], name="idx_vr_match_status")
    db["vendor_replies"].create_index([("requirement_id", ASCENDING)], name="idx_vr_req_id")

    db["vendor_resume_files"].create_index([("sha256", ASCENDING)], name="idx_vrf_sha256")
    db["vendor_resume_files"].create_index([("stored_path", ASCENDING)], name="idx_vrf_stored_path")
    db["vendor_resume_files"].create_index([("reply_id", ASCENDING)], name="idx_vrf_reply_id")
    db["vendor_resume_files"].create_index([("parse_status", ASCENDING)], name="idx_vrf_parse_status")
    db["vendor_resume_files"].create_index([("processing_status", ASCENDING)], name="idx_vrf_proc_status")
    db["vendor_resume_files"].create_index([("identity_status", ASCENDING)], name="idx_vrf_identity_status")

    db["candidates"].create_index([("email_normalized", ASCENDING)], name="idx_cand_email_norm")
    db["candidates"].create_index([("phone_e164", ASCENDING)], name="idx_cand_phone_e164")

    db["candidate_audit_logs"].create_index(
        [("requirement_candidate_id", ASCENDING)],
        name="idx_audit_rc_id",
    )
    db["metaforge_requirements"].create_index([("job_id", ASCENDING)], name="idx_req_job_id")


def _is_unsupported_transaction_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    msg = str(exc).lower()
    return (
        code == 20
        or "transaction numbers are only allowed" in msg
        or "transactions are not supported" in msg
        or "sessions are not supported" in msg
        or "retryable writes are not supported" in msg
    )


def run_in_transaction(db: Database, fn: Callable[[Any], _T]) -> _T:
    """Run fn(session) inside a MongoDB transaction when supported, else directly with session=None."""
    client = getattr(db, "client", None)
    if client is None or not hasattr(client, "start_session"):
        return fn(None)
    try:
        with client.start_session() as session:
            try:
                with session.start_transaction():
                    return fn(session)
            except OperationFailure as exc:
                if _is_unsupported_transaction_error(exc):
                    return fn(None)
                raise
            except NotImplementedError:
                return fn(None)
    except (NotImplementedError, AttributeError):
        return fn(None)
