from pathlib import Path

from prospect.source_coverage import coverage_report
from prospect.sources import SourceConfig, load_sources


def test_empty_source_registry_reports_all_catalog_entries_missing():
    report = coverage_report([])

    assert report["summary"]["total"] == 347
    assert report["summary"]["direct"] == 0
    assert report["summary"]["aggregate_only"] == 0
    assert report["summary"]["missing"] == 347
    assert report["summary"]["by_category"]["r1"]["total"] == 187
    assert report["summary"]["by_category"]["slac"]["total"] == 111
    assert report["summary"]["by_category"]["tokyo"]["total"] == 49


def test_direct_source_is_matched_by_default_institution():
    report = coverage_report([
        SourceConfig(
            id="columbia-lamont-staff",
            type="html",
            parser="columbia_pageup_sitemap",
            url="https://example.edu/sitemap.xml",
            default_country="US",
            default_institution_kind="r1",
            default_institution="Columbia University in the City of New York",
        )
    ])

    columbia = next(
        entry for entry in report["entries"]
        if entry["name"] == "Columbia University in the City of New York"
        and entry["category"] == "r1"
    )
    assert columbia["status"] == "direct"
    assert columbia["direct_sources"] == ["columbia-lamont-staff"]
    assert report["summary"]["direct"] == 1


def test_install_seed_has_aggregate_coverage_for_all_catalog_entries():
    sources = load_sources(Path("install/prospect-sources.yaml"))

    report = coverage_report(sources)

    assert report["summary"]["total"] == 347
    assert report["summary"]["direct"] == 107
    assert report["summary"]["aggregate_only"] == 240
    assert report["summary"]["missing"] == 0
    assert report["summary"]["by_category"]["r1"] == {
        "total": 187,
        "direct": 73,
        "aggregate_only": 114,
        "missing": 0,
    }
    assert report["summary"]["by_category"]["slac"] == {
        "total": 111,
        "direct": 24,
        "aggregate_only": 87,
        "missing": 0,
    }
    assert report["summary"]["by_category"]["tokyo"] == {
        "total": 49,
        "direct": 10,
        "aggregate_only": 39,
        "missing": 0,
    }
