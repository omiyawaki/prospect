"""HTTP retry budget, host pacing, and circuit breaker for source polling.

Workday career sites share myworkdayjobs/myworkdaysite bot protection, so a
run-wide host-group circuit breaker stops one 429ing tenant from burning the
whole nightly poll. Per-source retry sleep is capped so a single board cannot
stall the run. Callers persist skipped source ids so the next poll tries them
first.
"""

from __future__ import annotations

import os
import time
import urllib.parse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Iterator, Optional


DEFAULT_MAX_RETRY_AFTER_S = 15.0
DEFAULT_SOURCE_RETRY_BUDGET_S = 45.0
DEFAULT_CIRCUIT_THRESHOLD = 3
DEFAULT_HOST_MIN_INTERVAL_S = 0.5


class RateLimitedError(RuntimeError):
    """Raised when a source should be skipped for the rest of this poll run."""

    def __init__(
        self,
        message: str,
        *,
        host_group: str = "",
        source_id: str = "",
        reason: str = "rate_limited",
    ) -> None:
        super().__init__(message)
        self.host_group = host_group
        self.source_id = source_id
        self.reason = reason


def host_group_for(url: str) -> str:
    """Map a URL to a rate-limit group.

    Workday tenants share bot protection across myworkdayjobs/myworkdaysite
    hosts, so they share one group. Other hosts are paced independently.
    """
    netloc = urllib.parse.urlparse(url).netloc.lower()
    if "@" in netloc:
        netloc = netloc.rsplit("@", 1)[-1]
    if netloc.startswith("www."):
        netloc = netloc[4:]
    if ":" in netloc:
        netloc = netloc.split(":", 1)[0]
    if (
        netloc.endswith(".myworkdayjobs.com")
        or netloc.endswith(".myworkdaysite.com")
        or netloc in {"myworkdayjobs.com", "myworkdaysite.com"}
        or "workday" in netloc
    ):
        return "workday"
    return netloc or url


def retry_after_seconds(headers, *, now: Optional[float] = None) -> Optional[float]:
    """Parse a Retry-After header as seconds, supporting delta-seconds and HTTP-date."""
    if headers is None:
        return None
    raw = None
    getter = getattr(headers, "get", None)
    if callable(getter):
        raw = getter("Retry-After") or getter("retry-after")
    if raw is None:
        try:
            raw = headers["Retry-After"]
        except Exception:
            return None
    text = str(raw).strip()
    if not text:
        return None
    if text.isdigit():
        return float(text)
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    if now is None:
        reference = datetime.now(timezone.utc)
    else:
        reference = datetime.fromtimestamp(now, tz=timezone.utc)
    return max(0.0, (when - reference).total_seconds())


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass
class HttpRateLimit:
    max_retry_after_s: float = DEFAULT_MAX_RETRY_AFTER_S
    source_retry_budget_s: float = DEFAULT_SOURCE_RETRY_BUDGET_S
    circuit_threshold: int = DEFAULT_CIRCUIT_THRESHOLD
    host_min_interval_s: float = DEFAULT_HOST_MIN_INTERVAL_S

    def __post_init__(self) -> None:
        self._consecutive: dict[str, int] = {}
        self._circuit_open: set[str] = set()
        self._source_sleep_s: dict[str, float] = {}
        self._last_request_at: dict[str, float] = {}
        self._current_source_id = ""
        self.skipped: list[dict[str, str]] = []

    @classmethod
    def from_env(cls) -> "HttpRateLimit":
        return cls(
            max_retry_after_s=_env_float(
                "PROSPECT_HTTP_MAX_RETRY_AFTER_S", DEFAULT_MAX_RETRY_AFTER_S
            ),
            source_retry_budget_s=_env_float(
                "PROSPECT_HTTP_SOURCE_RETRY_BUDGET_S", DEFAULT_SOURCE_RETRY_BUDGET_S
            ),
            circuit_threshold=_env_int(
                "PROSPECT_HTTP_CIRCUIT_THRESHOLD", DEFAULT_CIRCUIT_THRESHOLD
            ),
            host_min_interval_s=_env_float(
                "PROSPECT_HTTP_HOST_MIN_INTERVAL_S", DEFAULT_HOST_MIN_INTERVAL_S
            ),
        )

    @contextmanager
    def source_scope(self, source_id: str) -> Iterator[None]:
        previous = self._current_source_id
        self._current_source_id = source_id
        self._source_sleep_s.setdefault(source_id, 0.0)
        try:
            yield
        finally:
            self._current_source_id = previous

    def is_circuit_open(self, url: str) -> bool:
        return host_group_for(url) in self._circuit_open

    def should_skip_url(self, url: str) -> bool:
        return self.is_circuit_open(url)

    def before_request(self, url: str) -> None:
        group = host_group_for(url)
        source_id = self._current_source_id
        if group in self._circuit_open:
            raise RateLimitedError(
                f"rate-limit circuit open for host group {group}",
                host_group=group,
                source_id=source_id,
                reason="circuit_open",
            )
        if source_id and self._source_sleep_s.get(source_id, 0.0) >= self.source_retry_budget_s:
            raise RateLimitedError(
                f"retry budget exhausted for source {source_id}",
                host_group=group,
                source_id=source_id,
                reason="source_budget",
            )
        last = self._last_request_at.get(group)
        if last is not None and self.host_min_interval_s > 0:
            wait = self.host_min_interval_s - (time.monotonic() - last)
            if wait > 0:
                time.sleep(wait)
        self._last_request_at[group] = time.monotonic()

    def record_success(self, url: str) -> None:
        self._consecutive[host_group_for(url)] = 0

    def note_throttle(self, url: str) -> None:
        """Count a 429/503. Opens the host-group circuit once the threshold is hit."""
        group = host_group_for(url)
        source_id = self._current_source_id
        self._consecutive[group] = self._consecutive.get(group, 0) + 1
        if self._consecutive[group] >= self.circuit_threshold:
            self._circuit_open.add(group)
            raise RateLimitedError(
                f"rate-limit circuit open for host group {group} "
                f"after {self._consecutive[group]} consecutive 429/503 responses",
                host_group=group,
                source_id=source_id,
                reason="circuit_open",
            )

    def delay_for_throttle(self, url: str, headers, attempt: int) -> float:
        """Record a 429/503, maybe open the circuit, and return seconds to sleep.

        Raises RateLimitedError when the source budget is gone or the circuit opens.
        """
        self.note_throttle(url)
        group = host_group_for(url)
        source_id = self._current_source_id
        retry_after = retry_after_seconds(headers)
        backoff = min(self.max_retry_after_s, 5.0 * (2 ** attempt))
        delay = backoff if retry_after is None else min(self.max_retry_after_s, retry_after)
        delay = max(0.0, delay)
        spent = self._source_sleep_s.get(source_id, 0.0) if source_id else 0.0
        remaining = self.source_retry_budget_s - spent
        if remaining <= 0:
            raise RateLimitedError(
                f"retry budget exhausted for source {source_id or group}",
                host_group=group,
                source_id=source_id,
                reason="source_budget",
            )
        delay = min(delay, remaining)
        if source_id:
            self._source_sleep_s[source_id] = spent + delay
        return delay

    def record_skip(self, source_id: str, url: str, error: BaseException) -> None:
        self.skipped.append({
            "id": source_id,
            "reason": str(error),
            "host_group": host_group_for(url),
            "skipped_at": datetime.now(timezone.utc).isoformat(),
        })


_LIMITER: Optional[HttpRateLimit] = None


def get_limiter() -> HttpRateLimit:
    global _LIMITER
    if _LIMITER is None:
        _LIMITER = HttpRateLimit.from_env()
    return _LIMITER


def set_limiter(limiter: Optional[HttpRateLimit]) -> None:
    global _LIMITER
    _LIMITER = limiter
