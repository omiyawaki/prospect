from __future__ import annotations

from pathlib import Path

import pytest

from prospect.index import Index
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
