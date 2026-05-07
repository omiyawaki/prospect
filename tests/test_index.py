from prospect.index import Index
from prospect.store import Library


def test_rebuild_populates_records(index: Index):
    index.rebuild()
    conn = index.connect()
    assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 6


def test_search_finds_climate(index: Index):
    index.rebuild()
    hits = index.search('"climate"*')
    ids = {row[0] for row in hits}
    assert "ExampleR12026AssistantClimateDynamics" in ids
    assert "TokyoInstitute2026Adjunct" in ids


def test_refresh_detects_delete(index: Index, lib: Library):
    index.rebuild()
    lib.delete("TeachingCollege2026Lecturer")
    assert index.refresh() == (0, 0, 1)
