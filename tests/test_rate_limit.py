from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import pytest

from prospect.rate_limit import (
    HttpRateLimit,
    RateLimitedError,
    host_group_for,
    retry_after_seconds,
)


def test_workday_urls_share_one_host_group():
    assert host_group_for("https://alpha.wd1.myworkdayjobs.com/External") == "workday"
    assert host_group_for("https://wd1.myworkdaysite.com/recruiting/upenn/careers") == "workday"
    assert host_group_for("https://example.test/jobs") == "example.test"


def test_retry_after_parses_delta_seconds_and_http_date():
    assert retry_after_seconds({"Retry-After": "12"}) == 12.0
    when = datetime.now(timezone.utc) + timedelta(seconds=30)
    delay = retry_after_seconds(
        {"Retry-After": format_datetime(when, usegmt=True)},
        now=datetime.now(timezone.utc).timestamp(),
    )
    assert delay is not None
    assert 20 <= delay <= 31


def test_source_budget_and_circuit_breaker():
    limiter = HttpRateLimit(
        max_retry_after_s=15.0,
        source_retry_budget_s=10.0,
        circuit_threshold=3,
        host_min_interval_s=0.0,
    )
    url = "https://alpha.wd1.myworkdayjobs.com/jobs"
    with limiter.source_scope("workday-a"):
        delay = limiter.delay_for_throttle(url, {"Retry-After": "120"}, 0)
        assert delay == 10.0
        with pytest.raises(RateLimitedError, match="retry budget exhausted"):
            limiter.delay_for_throttle(url, {"Retry-After": "5"}, 1)

    limiter = HttpRateLimit(
        max_retry_after_s=15.0,
        source_retry_budget_s=10_000.0,
        circuit_threshold=3,
        host_min_interval_s=0.0,
    )
    with limiter.source_scope("workday-a"):
        limiter.delay_for_throttle(url, {}, 0)
        limiter.delay_for_throttle(url, {}, 1)
        with pytest.raises(RateLimitedError, match="circuit open"):
            limiter.delay_for_throttle(url, {}, 2)
    assert limiter.should_skip_url("https://beta.wd5.myworkdayjobs.com/Careers")
