"""Shared pieces for job-source integrations.

Every source module turns its platform's data into `JobPosting` objects
(app.services.job_service). Only official/public APIs are used: no logins,
no scraping behind authentication, no CAPTCHA handling.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx

from app.config.settings import settings
from app.services.job_service import JobPosting

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_RETRY_AFTER_SECONDS = 30


class SourceError(Exception):
    """A source couldn't be fetched. Recorded on the source; other sources go on."""


class SourceNotFound(SourceError):
    """The board/company doesn't exist (HTTP 404): usually a wrong identifier."""


class SourceConfigError(SourceError):
    """Missing credentials or invalid configuration; retrying won't help."""


class HttpClient:
    """httpx wrapper: timeouts, a clear User-Agent, retries with backoff."""

    def __init__(self, transport: httpx.BaseTransport | None = None, *,
                 attempts: int = 3, backoff: float = 1.0,
                 sleep: Callable[[float], None] = time.sleep):
        self._client = httpx.Client(
            transport=transport, timeout=settings.HTTP_TIMEOUT_SECONDS,
            headers={"User-Agent": settings.HTTP_USER_AGENT},
            follow_redirects=True,
        )
        self.attempts, self.backoff, self._sleep = attempts, backoff, sleep

    def close(self) -> None:
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        last_error: str = ""
        for attempt in range(1, self.attempts + 1):
            try:
                resp = self._client.get(url, params=params)
            except httpx.TransportError as e:
                last_error = f"network error: {type(e).__name__}"
                wait = self.backoff * 2 ** (attempt - 1)
            else:
                if resp.status_code == 404:
                    raise SourceNotFound(f"Not found (404): {_safe_url(url)}")
                if resp.status_code not in RETRY_STATUSES:
                    if resp.is_error:
                        raise SourceError(f"HTTP {resp.status_code} from {_safe_url(url)}")
                    return resp
                last_error = f"HTTP {resp.status_code}"
                wait = _retry_after(resp) or self.backoff * 2 ** (attempt - 1)
            if attempt < self.attempts:
                log.warning("GET %s failed (%s), retry %d in %.1fs",
                            _safe_url(url), last_error, attempt, wait)
                self._sleep(wait)
        raise SourceError(f"{last_error} from {_safe_url(url)} after {self.attempts} attempts")

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        resp = self.get(url, params)
        try:
            return resp.json()
        except ValueError:
            raise SourceError(f"Invalid JSON from {_safe_url(url)}")


def _retry_after(resp: httpx.Response) -> float | None:
    value = resp.headers.get("Retry-After")
    if value and value.isdigit():
        return min(float(value), MAX_RETRY_AFTER_SECONDS)
    return None


def _safe_url(url: str) -> str:
    """URL without query string, so API keys never end up in logs or errors."""
    return url.split("?", 1)[0]


class SourceAdapter(Protocol):
    platform: str
    # True: one fetch returns the board's complete list, so postings missing
    # from it can be marked closed. False for search APIs (Adzuna).
    full_snapshot: bool

    def fetch(self, http: HttpClient, identifier: str, config: dict[str, Any],
              company_name: str | None) -> list[JobPosting]: ...
