from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from prospect.index import Index
from prospect.rate_limit import HttpRateLimit, set_limiter
from prospect.store import Library


FIXTURE_LIBRARY = Path(__file__).parent.parent / "fixtures" / "library"


@pytest.fixture(autouse=True)
def _reset_http_rate_limiter():
    """Keep HTTP pacing off in unit tests unless a test installs its own limiter."""
    set_limiter(HttpRateLimit(
        max_retry_after_s=15.0,
        source_retry_budget_s=10_000.0,
        circuit_threshold=10_000,
        host_min_interval_s=0.0,
    ))
    yield
    set_limiter(None)


@pytest.fixture
def lib(tmp_path: Path) -> Library:
    dst = tmp_path / "library"
    shutil.copytree(FIXTURE_LIBRARY, dst)
    return Library(dst)


@pytest.fixture
def index(lib: Library, tmp_path: Path) -> Index:
    idx = Index(lib, tmp_path / "index.sqlite")
    idx.connect()
    return idx
