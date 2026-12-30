"""Phase 2 5-stage vendor reply pipeline orchestrator."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from pymongo.database import Database

from vendor_sourcing.replies.inbox_reader import sync_all_vendor_mailboxes
from vendor_sourcing.replies.pipeline_lock import acquire_pipeline_lock
from vendor_sourcing.replies.stage2_matcher import match_pending_replies
from vendor_sourcing.replies.stage3_attachments import process_matched_reply_attachments
from vendor_sourcing.replies.stage4_resume_parser import parse_stored_resumes
from vendor_sourcing.replies.stage5_candidate_linker import link_parsed_resumes


def run_phase2_pipeline(
    conn: Database,
    *,
    page_fetcher: Callable[..., dict[str, Any]] | None = None,
    detail_fetcher: Callable[..., dict[str, Any]] | None = None,
    attachment_fetcher: Callable[..., list[dict[str, Any]]] | None = None,
    virus_scanner: Callable[[Path], tuple[str, str]] | None = None,
    llm_extractor: Callable[..., dict[str, Any]] | None = None,
    token_provider: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """Run Stages 1 -> 5 sequentially under the shared cross-process lock."""
    with acquire_pipeline_lock() as acquired:
        if not acquired:
            return {"ok": False, "busy": True, "error": "Phase 2 pipeline is already running."}

        s1_kwargs: dict[str, Any] = {"page_fetcher": page_fetcher, "detail_fetcher": detail_fetcher}
        if token_provider is not None:
            s1_kwargs["token_provider"] = token_provider

        stage1 = sync_all_vendor_mailboxes(conn, **s1_kwargs)
        stage2 = match_pending_replies(conn)
        stage3 = process_matched_reply_attachments(
            conn,
            attachment_fetcher=attachment_fetcher,
            virus_scanner=virus_scanner,
        )
        stage4 = parse_stored_resumes(conn, llm_extractor=llm_extractor)
        stage5 = link_parsed_resumes(conn)

        return {
            "ok": bool(stage1.get("ok")),
            "stage1": stage1,
            "stage2": stage2,
            "stage3": stage3,
            "stage4": stage4,
            "stage5": stage5,
        }

