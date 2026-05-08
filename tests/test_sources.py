from pathlib import Path

from prospect.sources import SourceConfig, entry_to_job, load_sources, poll_entries


def test_load_sources_reads_parser_field(tmp_path: Path):
    path = tmp_path / "sources.yaml"
    path.write_text(
        """
sources:
  - id: agu-us
    type: rss
    parser: agu_madgex
    url: https://findajob.agu.org/jobsrss/?countrycode=US
    name: AGU Career Center - US jobs
""",
        encoding="utf-8",
    )

    [source] = load_sources(path)

    assert source.parser == "agu_madgex"


def test_agu_parser_splits_institution_from_title():
    source = SourceConfig(
        id="agu-us",
        type="rss",
        parser="agu_madgex",
        url="https://findajob.agu.org/jobsrss/?countrycode=US",
    )
    entry = {
        "title": "Massachusetts Institute of Technology: Research Scientist",
        "link": "https://findajob.agu.org/job/1",
        "id": "agu-1",
        "summary": "Climate dynamics research position.\nCambridge, Massachusetts",
    }

    job = entry_to_job(entry, source)

    assert job is not None
    assert job.institution == "Massachusetts Institute of Technology"
    assert job.title == "Research Scientist"
    assert job.location == "Cambridge, Massachusetts"
    assert job.country == "US"


def test_agu_parser_skips_entries_without_supported_location():
    source = SourceConfig(
        id="agu-us",
        type="rss",
        parser="agu_madgex",
        url="https://findajob.agu.org/jobsrss/?countrycode=US",
    )
    entry = {
        "title": "University of Alberta: Tenure-Track Cluster in Water Resources Engineering",
        "link": "https://findajob.agu.org/job/2",
        "id": "agu-2",
        "summary": "University of Alberta:\nTenure-track cluster position.\nE11 1RB",
    }

    assert entry_to_job(entry, source) is None


def test_agu_parser_does_not_treat_canada_country_code_as_california():
    source = SourceConfig(
        id="agu-us",
        type="rss",
        parser="agu_madgex",
        url="https://findajob.agu.org/jobsrss/?countrycode=US",
    )
    entry = {
        "title": "Wilfrid Laurier University: Canada Research Chair in Cold Regions Ecosystems Science",
        "link": "https://findajob.agu.org/job/3",
        "id": "agu-3",
        "summary": "Wilfrid Laurier University:\nCold regions ecosystems science.\nWaterloo (Region), Ontario (CA)",
    }

    assert entry_to_job(entry, source) is None


def test_egu_parser_skips_countries_outside_current_schema():
    source = SourceConfig(
        id="egu",
        type="rss",
        parser="egu",
        url="https://www.egu.eu/jobs/rss/",
    )
    entry = {
        "title": "Machine Learning Scientist for Weather Forecasting | Denmark | Contract",
        "link": "https://www.egu.eu/jobs/1",
        "id": "egu-1",
        "summary": "<b>Danish Meteorological Institute, Copenhagen, Denmark</b>",
    }

    assert entry_to_job(entry, source) is None


def test_egu_parser_extracts_supported_country_institution_and_location():
    source = SourceConfig(
        id="egu",
        type="rss",
        parser="egu",
        url="https://www.egu.eu/jobs/rss/",
    )
    entry = {
        "title": "Assistant Professor in Climate Dynamics | Japan | Full time",
        "link": "https://www.egu.eu/jobs/2",
        "id": "egu-2",
        "summary": "<b>Kyoto University, Kyoto, Japan</b>",
    }

    job = entry_to_job(entry, source)

    assert job is not None
    assert job.title == "Assistant Professor in Climate Dynamics"
    assert job.appointment_type == "Full time"
    assert job.institution == "Kyoto University"
    assert job.location == "Kyoto, Japan"
    assert job.country == "JP"


def test_rmets_parser_extracts_us_jobs_and_skips_uk_jobs():
    source = SourceConfig(
        id="rmets",
        type="rss",
        parser="rmets",
        url="https://jobs.rmets.org/jobs.rss",
    )
    us_entry = {
        "title": "Assistant Professor in Atmospheric Science at Example University (Boulder, CO, US)",
        "link": "https://jobs.rmets.org/job/1",
        "id": "rmets-1",
    }
    uk_entry = {
        "title": "Professor of Climate at University of East Anglia (Norwich, UK)",
        "link": "https://jobs.rmets.org/job/2",
        "id": "rmets-2",
    }

    job = entry_to_job(us_entry, source)

    assert job is not None
    assert job.title == "Assistant Professor in Atmospheric Science"
    assert job.institution == "Example University"
    assert job.location == "Boulder, CO, US"
    assert job.country == "US"
    assert entry_to_job(uk_entry, source) is None


def test_poll_entries_filters_parser_skips():
    source = SourceConfig(
        id="egu",
        type="rss",
        parser="egu",
        url="https://www.egu.eu/jobs/rss/",
    )
    entries = [
        {
            "title": "Machine Learning Scientist for Weather Forecasting | Denmark | Contract",
            "link": "https://www.egu.eu/jobs/1",
            "id": "egu-1",
        },
        {
            "title": "Assistant Professor in Climate Dynamics | United States | Tenure track",
            "link": "https://www.egu.eu/jobs/2",
            "id": "egu-2",
            "summary": "<b>Example University, Boulder, CO, United States</b>",
        },
    ]

    jobs = list(poll_entries(entries, source))

    assert len(jobs) == 1
    assert jobs[0].country == "US"
