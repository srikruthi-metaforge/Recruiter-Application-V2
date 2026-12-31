"""Resume Parser adapters for Outlook Resume Automation.

Supports:
1. InProcessResumeParserClient (default inside python-api) -> calls `parse_resume_buffer` directly
   to avoid self-HTTP deadlock on single-worker uvicorn.
2. ResumeParserClient (HTTP fallback) -> calls POST /api/resume/parse with optional X-API-Key.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Callable, Coroutine, Optional

import httpx


@dataclass(frozen=True)
class ParserCallResult:
    success: bool
    status_code: int
    payload: Optional[dict[str, Any]] = None
    error_message: Optional[str] = None
    execution_time_ms: int = 0


class InProcessResumeParserClient:
    """Calls python-api's existing `parse_resume_buffer` directly in-process."""

    def __init__(
        self,
        parse_fn: Callable[[bytes, str], Coroutine[Any, Any, dict[str, Any]]],
    ) -> None:
        self._parse_fn = parse_fn

    def health_check(self) -> bool:
        return True

    def parse_resume(
        self,
        *,
        filename: str,
        content: bytes,
        mime_type: Optional[str] = None,
    ) -> ParserCallResult:
        _ = mime_type
        started = time.perf_counter()
        try:
            try:
                asyncio.get_running_loop()
                has_running_loop = True
            except RuntimeError:
                has_running_loop = False

            if not has_running_loop:
                parsed = asyncio.run(self._parse_fn(content, filename))
            else:
                # Fallback if invoked inside an already-running event loop.
                loop = asyncio.new_event_loop()
                try:
                    parsed = loop.run_until_complete(self._parse_fn(content, filename))
                finally:
                    loop.close()
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return ParserCallResult(
                success=False,
                status_code=500,
                error_message=f"In-process Resume Parser error: {exc}",
                execution_time_ms=elapsed_ms,
            )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return ParserCallResult(
            success=True,
            status_code=200,
            payload={"success": True, "message": "Resume parsed successfully", "data": parsed},
            execution_time_ms=elapsed_ms,
        )


class ResumeParserClient:
    """Calls the Resume Parser REST API (`POST /api/resume/parse`) with optional X-API-Key."""

    def __init__(
        self,
        base_url: str,
        *,
        parse_path: str = "/api/resume/parse",
        health_path: str = "/api/resume/health",
        api_key: str = "",
        timeout_seconds: float = 90.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._parse_path = "/" + parse_path.lstrip("/")
        self._health_path = "/" + health_path.lstrip("/")
        self._api_key = api_key.strip()
        self._timeout = timeout_seconds
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": self._api_key} if self._api_key else {}

    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        )

    def health_check(self) -> bool:
        try:
            with self._client() as client:
                resp = client.get(
                    f"{self._base_url}{self._health_path}", headers=self._headers()
                )
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def parse_resume(
        self,
        *,
        filename: str,
        content: bytes,
        mime_type: Optional[str] = None,
    ) -> ParserCallResult:
        started = time.perf_counter()
        url = f"{self._base_url}{self._parse_path}"
        content_type = mime_type or "application/octet-stream"
        try:
            with self._client() as client:
                resp = client.post(
                    url,
                    headers=self._headers(),
                    files={"resume": (filename, content, content_type)},
                )
        except httpx.HTTPError as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return ParserCallResult(
                success=False,
                status_code=503,
                error_message=f"Resume Parser unreachable: {exc}",
                execution_time_ms=elapsed_ms,
            )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        try:
            body = resp.json()
        except ValueError:
            body = None

        if resp.status_code >= 400 or not isinstance(body, dict) or not body.get("success", True):
            err_msg = (
                body.get("message") if isinstance(body, dict) else None
            ) or f"Resume Parser returned HTTP {resp.status_code}."
            return ParserCallResult(
                success=False,
                status_code=resp.status_code,
                payload=body if isinstance(body, dict) else None,
                error_message=err_msg,
                execution_time_ms=elapsed_ms,
            )

        return ParserCallResult(
            success=True,
            status_code=resp.status_code,
            payload=body,
            execution_time_ms=elapsed_ms,
        )
