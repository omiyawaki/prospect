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


def test_direct_source_is_matched_by_catalog_alias():
    report = coverage_report([
        SourceConfig(
            id="aist-official-links",
            type="html",
            parser="official_links",
            url="https://www.aist.go.jp/aist_e/humanres/",
            default_country="JP",
            default_location="Tsukuba, Ibaraki, Japan",
            default_institution_kind="jp-research",
            default_institution="National Institute of Advanced Industrial Science and Technology",
        )
    ])

    aist_short = next(
        entry for entry in report["entries"]
        if entry["name"] == "Advanced Industrial Science and Technology"
        and entry["category"] == "tokyo"
    )
    aist_formal = next(
        entry for entry in report["entries"]
        if entry["name"] == "National Institute of Advanced Industrial Science and Technology"
        and entry["category"] == "tokyo"
    )
    assert aist_short["status"] == "direct"
    assert aist_short["direct_sources"] == ["aist-official-links"]
    assert aist_formal["status"] == "direct"
    assert aist_formal["direct_sources"] == ["aist-official-links"]


def test_install_seed_has_aggregate_coverage_for_all_catalog_entries():
    sources = load_sources(Path("install/prospect-sources.yaml"))

    report = coverage_report(sources)

    assert report["summary"]["total"] == 347
    assert report["summary"]["direct"] == 218
    assert report["summary"]["aggregate_only"] == 129
    assert report["summary"]["missing"] == 0
    assert report["summary"]["by_category"]["r1"] == {
        "total": 187,
        "direct": 117,
        "aggregate_only": 70,
        "missing": 0,
    }
    assert report["summary"]["by_category"]["slac"] == {
        "total": 111,
        "direct": 52,
        "aggregate_only": 59,
        "missing": 0,
    }
    assert report["summary"]["by_category"]["tokyo"] == {
        "total": 49,
        "direct": 49,
        "aggregate_only": 0,
        "missing": 0,
    }
