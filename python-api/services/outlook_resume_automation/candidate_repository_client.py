"""Integration interface for delivering parsed candidates to the main Recruiter Application.

Preserves existing V1/V2 candidate records:
- Never updates, overwrites, or deletes existing candidates.
- Supports insert-only creation and explicit SKIPPED_EXISTING responses.
- Supports retryable failure states when the main Candidate Repository is unavailable.
"""

import time
from dataclasses import dataclass
from typing import Any, Literal, Optional, Protocol

import httpx


@dataclass(frozen=True)
class CandidateDeliveryRequest:
    metaforge_recruiter_id: str
    recruiter_name: Optional[str]
    outlook_email: Optional[str]
    file_hash: str
    attachment_name: str
    mime_type: Optional[str]
    candidate_data: dict[str, Any]
    source: str = "OUTLOOK_AUTOMATION"
    insert_only: bool = True


@dataclass(frozen=True)
class CandidateDeliveryResult:
    status: Literal["CREATED", "SKIPPED_EXISTING", "RETRYABLE_FAILURE", "REJECTED"]
    status_code: int
    main_candidate_id: Optional[str] = None
    reason: Optional[str] = None
    execution_time_ms: int = 0


class CandidateRepositorySink(Protocol):
    """Abstract interface for delivering parsed candidates to the main Candidate Repository."""

    def deliver_candidate(self, request: CandidateDeliveryRequest) -> CandidateDeliveryResult: ...


class NoOpCandidateRepositorySink:
    """Default standalone sink when running against temporary MySQL only."""

    def deliver_candidate(self, request: CandidateDeliveryRequest) -> CandidateDeliveryResult:
        _ = request
        return CandidateDeliveryResult(
            status="CREATED",
            status_code=200,
            reason="Standalone temporary MySQL mode; main Candidate Repository sync disabled.",
        )


class HttpCandidateRepositorySink:
    """HTTP insert-only client for the main Recruiter Application Candidate Repository."""

    def __init__(
        self,
        base_url: str,
        *,
        deliver_path: str = "/api/v1/candidates/outlook-import",
        api_key: str = "",
        timeout_seconds: float = 30.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._deliver_path = "/" + deliver_path.lstrip("/")
        self._api_key = api_key.strip()
        self._timeout = timeout_seconds
        self._transport = transport

    def deliver_candidate(self, request: CandidateDeliveryRequest) -> CandidateDeliveryResult:
        started = time.perf_counter()
        url = f"{self._base_url}{self._deliver_path}"
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["X-Internal-Api-Key"] = self._api_key

        payload = {
            "metaforge_recruiter_id": request.metaforge_recruiter_id,
            "recruiter_name": request.recruiter_name,
            "outlook_email": request.outlook_email,
            "file_hash": request.file_hash,
            "attachment_name": request.attachment_name,
            "mime_type": request.mime_type,
            "candidate_data": request.candidate_data,
            "source": request.source,
            "insert_only": True,
        }

        try:
            with httpx.Client(
                timeout=self._timeout,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                resp = client.post(url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return CandidateDeliveryResult(
                status="RETRYABLE_FAILURE",
                status_code=503,
                reason=f"Main Candidate Repository unreachable: {exc}",
                execution_time_ms=elapsed_ms,
            )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        try:
            body = resp.json()
        except ValueError:
            body = {}

        if resp.status_code in (200, 201):
            data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
            res_status = str((data or {}).get("status") or "CREATED").upper()
            cand_id = (data or {}).get("candidate_id") or (data or {}).get("id")
            if res_status in ("SKIPPED_EXISTING", "ALREADY_EXISTS", "DUPLICATE"):
                return CandidateDeliveryResult(
                    status="SKIPPED_EXISTING",
                    status_code=resp.status_code,
                    main_candidate_id=str(cand_id) if cand_id is not None else None,
                    reason=(data or {}).get("reason") or "Candidate already exists in main Candidate Repository.",
                    execution_time_ms=elapsed_ms,
                )
            return CandidateDeliveryResult(
                status="CREATED",
                status_code=resp.status_code,
                main_candidate_id=str(cand_id) if cand_id is not None else None,
                reason=(data or {}).get("reason") or "Inserted new unique candidate into main Candidate Repository.",
                execution_time_ms=elapsed_ms,
            )

        if resp.status_code == 409:
            return CandidateDeliveryResult(
                status="SKIPPED_EXISTING",
                status_code=409,
                reason=(body.get("message") if isinstance(body, dict) else None)
                or "Candidate already exists in main Candidate Repository (409).",
                execution_time_ms=elapsed_ms,
            )

        if resp.status_code in (429, 500, 502, 503, 504):
            return CandidateDeliveryResult(
                status="RETRYABLE_FAILURE",
                status_code=resp.status_code,
                reason=(body.get("message") if isinstance(body, dict) else None)
                or f"Temporary Candidate Repository failure (HTTP {resp.status_code}).",
                execution_time_ms=elapsed_ms,
            )

        return CandidateDeliveryResult(
            status="REJECTED",
            status_code=resp.status_code,
            reason=(body.get("message") if isinstance(body, dict) else None)
            or f"Candidate Repository rejected payload (HTTP {resp.status_code}).",
            execution_time_ms=elapsed_ms,
        )
