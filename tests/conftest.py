from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from prospect.index import Index
from prospect.store import Library


FIXTURE_LIBRARY = Path(__file__).parent.parent / "fixtures" / "library"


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
