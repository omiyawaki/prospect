from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from prospect.index import Index
from prospect.schema import JobPosting
from prospect.store import Library
from prospect.tui.app import NotesModal, ProspectApp


@pytest.fixture
def app(lib: Library, tmp_path: Path):
    idx = Index(lib, tmp_path / "index.sqlite")
    idx.rebuild()
    return ProspectApp(lib, idx)


async def test_app_mounts(app):
    async with app.run_test() as pilot:
        await pilot.pause()
        from textual.widgets import DataTable
        table = app.query_one("#results", DataTable)
        assert table.row_count > 0


async def test_recent_list_orders_newest_added_job_first(tmp_path: Path):
    lib = Library(tmp_path / "library")
    older = JobPosting(
        job_id="OlderJob2026Assistant",
        title="Assistant Professor",
        institution="Older University",
        country="US",
        deadline=date(2026, 12, 1),
    )
    newer = JobPosting(
        job_id="NewerJob2026Assistant",
        title="Assistant Professor",
        institution="Newer University",
        country="US",
        deadline=date(2026, 8, 1),
    )
    lib.save(older, today=date(2026, 5, 1))
    lib.save(newer, today=date(2026, 5, 3))
    idx = Index(lib, tmp_path / "index.sqlite")
    idx.rebuild()
    app = ProspectApp(lib, idx)

    async with app.run_test() as pilot:
        await pilot.pause()

    assert [row[0] for row in app._rows] == [
        "NewerJob2026Assistant",
        "OlderJob2026Assistant",
    ]


async def test_search_filters(app):
    async with app.run_test() as pilot:
        await pilot.pause()
        from textual.widgets import DataTable
        table = app.query_one("#results", DataTable)
        all_count = table.row_count
        await pilot.press("slash")
        await pilot.press(*list("tokyo"))
        await pilot.pause(0.5)
        assert 0 < table.row_count <= all_count


async def test_notes_modal_binding(app):
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("n")
        await pilot.pause()
        assert isinstance(app.screen, NotesModal)
