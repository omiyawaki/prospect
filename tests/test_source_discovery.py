from pathlib import Path

from prospect.source_discovery import (
    WorkdayCandidate,
    discover_workday_sources,
    load_workday_candidates,
    source_configs_to_yaml,
)
from prospect.sources import SourceConfig


def test_load_workday_candidates_from_yaml(tmp_path: Path):
    path = tmp_path / "candidates.yaml"
    path.write_text(
        """
candidates:
  - institution: Boston University
    kind: r1
    url: https://bu.wd1.myworkdayjobs.com/External
    id: bu-workday
""",
        encoding="utf-8",
    )

    [candidate] = load_workday_candidates(path)

    assert candidate == WorkdayCandidate(
        institution="Boston University",
        kind="r1",
        url="https://bu.wd1.myworkdayjobs.com/External",
        id="bu-workday",
    )


def test_discover_workday_sources_validates_api_and_builds_config(monkeypatch):
    seen = []

    def fetch_json(url, timeout=30.0, payload=None):
        seen.append((url, payload))
        return {"total": 0, "jobPostings": []}

    monkeypatch.setattr("prospect.source_discovery._fetch_json", fetch_json)

    [source] = discover_workday_sources([
        WorkdayCandidate(
            institution="Boston University",
            kind="r1",
            url="https://bu.wd1.myworkdayjobs.com/External",
        )
    ])

    assert seen == [(
        "https://bu.wd1.myworkdayjobs.com/wday/cxs/bu/External/jobs",
        {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""},
    )]
    assert source.id == "boston-university-workday"
    assert source.type == "workday"
    assert source.parser == "workday"
    assert source.name == "Boston University jobs"
    assert source.default_country == "US"
    assert source.default_institution_kind == "r1"
    assert source.default_institution == "Boston University"
    assert source.include_patterns == [
        "climate|atmospher|earth|ocean|geoscience|geology|hydrology|environmental science|environmental studies|meteorology|planetary"
    ]
    assert source.exclude_patterns == [
        "environmental services|environmental health|hazardous waste|EVS|custodial|housekeeping|facilities|operations|coordinator|assistant director|director of|field specialist"
    ]


def test_discover_workday_sources_skips_existing_urls(monkeypatch):
    monkeypatch.setattr(
        "prospect.source_discovery._fetch_json",
        lambda url, timeout=30.0, payload=None: {"total": 1, "jobPostings": [{}]},
    )

    sources = discover_workday_sources(
        [
            WorkdayCandidate(
                institution="Boston University",
                kind="r1",
                url="https://bu.wd1.myworkdayjobs.com/External",
            )
        ],
        existing_sources=[
            SourceConfig(
                id="bu-workday",
                type="workday",
                parser="workday",
                url="https://bu.wd1.myworkdayjobs.com/External",
            )
        ],
    )

    assert sources == []


def test_source_configs_to_yaml_emits_append_ready_sources():
    yaml_text = source_configs_to_yaml([
        SourceConfig(
            id="bu-workday",
            type="workday",
            parser="workday",
            url="https://bu.wd1.myworkdayjobs.com/External",
            name="Boston University jobs",
            default_country="US",
            default_institution_kind="r1",
            default_institution="Boston University",
            include_patterns=["climate"],
            exclude_patterns=["facilities"],
        )
    ])

    assert yaml_text.startswith("sources:\n")
    assert "  - id: bu-workday\n" in yaml_text
    assert "    parser: workday\n" in yaml_text
    assert "    default_institution: Boston University\n" in yaml_text
    assert "    include_patterns:\n      - climate\n" in yaml_text
