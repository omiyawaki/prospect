import json
from datetime import date
from pathlib import Path

from prospect import cli
from prospect.schema import JobPosting
from prospect.topic_filter import TopicVerdict


def test_cli_add_and_info(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))

    rc = cli.main([
        "add",
        "--title", "Assistant Professor in Atmospheric Science",
        "--institution", "Example University",
        "--country", "US",
        "--institution-kind", "r1",
        "--url", "https://example.edu/jobs/1",
    ])
    assert rc == 0
    job_id = capsys.readouterr().out.strip()

    rc = cli.main(["info", job_id])
    assert rc == 0
    out = capsys.readouterr().out
    assert "eligibility: keep" in out


def test_cli_duplicate_url_returns_4(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    args = [
        "add",
        "--title", "Assistant Professor in Atmospheric Science",
        "--institution", "Example University",
        "--country", "US",
        "--institution-kind", "r1",
        "--url", "https://example.edu/jobs/1",
    ]
    assert cli.main(args) == 0
    capsys.readouterr()
    assert cli.main(args) == 4


def test_cli_ls_orders_newest_added_job_first(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    lib = cli._library()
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

    assert cli.main(["ls"]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[0] for line in lines] == [
        "NewerJob2026Assistant",
        "OlderJob2026Assistant",
    ]


def test_duplicate_for_matches_lamont_cross_source_postings(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    lib = cli._library()
    idx = cli._index(lib)
    idx.connect()
    existing = JobPosting(
        job_id="LamontDoherty2026StaffAssociateII",
        title="Staff Associate II",
        institution="Lamont-Doherty Earth Observatory at Columbia University",
        country="US",
        institution_kind="r1",
        url="https://findajob.agu.org/job/8026276/staff-associate-ii/",
        source="agu-us",
        external_id="8026276",
    )
    lib.save(existing)
    idx._upsert(existing)
    incoming = JobPosting(
        job_id="Candidate",
        title="Staff Associate II",
        institution="Columbia University",
        country="US",
        institution_kind="r1",
        location="Lamont-Doherty Earth Observatory (Palisades, NY)",
        department="Lamont-Doherty Earth Observatory",
        url="https://opportunities.columbia.edu/jobs/staff-associate-ii-lamont-doherty-earth-observatory-palisades-ny-united-states",
        source="columbia-lamont-staff",
        external_id="557094",
    )

    assert cli._duplicate_for(incoming, idx) == "LamontDoherty2026StaffAssociateII"


def test_duplicate_for_matches_ornl_cross_source_postings(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    lib = cli._library()
    idx = cli._index(lib)
    idx.connect()
    existing = JobPosting(
        job_id="ORNL2026PostdoctoralResearchAssociateExperimental",
        title="Postdoctoral Research Associate - Experimental Geochemistry",
        institution="ORNL",
        country="US",
        url="https://findajob.agu.org/job/8026293/postdoctoral-research-associate-experimental-geochemistry/",
        source="agu-us",
        external_id="8026293",
    )
    lib.save(existing)
    idx._upsert(existing)
    incoming = JobPosting(
        job_id="Candidate",
        title="Postdoctoral Research Associate - Experimental Geochemistry",
        institution="Oak Ridge National Laboratory",
        country="US",
        location="Oak Ridge, TN",
        url="https://jobs.ornl.gov/job/Oak-Ridge-Postdoctoral-Research-Associate-Experimental-Geochemistry-TN-37830/1387730800/",
        source="ornl",
        external_id="16381",
    )

    assert cli._duplicate_for(incoming, idx) == "ORNL2026PostdoctoralResearchAssociateExperimental"


def test_duplicate_for_matches_mit_cross_source_postings(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    lib = cli._library()
    idx = cli._index(lib)
    idx.connect()
    title = "Research Scientist, Magnetometry Investigation Scientist for the NASA Psyche Mission"
    existing = JobPosting(
        job_id="MIT2026ResearchScientistMagnetometryInvestigation",
        title=title,
        institution="MIT",
        country="US",
        url="https://findajob.agu.org/job/8026295/research-scientist-magnetometry-investigation-scientist-for-the-nasa-psyche-mission/",
        source="agu-us",
        external_id="8026295",
    )
    lib.save(existing)
    idx._upsert(existing)
    incoming = JobPosting(
        job_id="Candidate",
        title=title,
        institution="Massachusetts Institute of Technology",
        country="US",
        location="Cambridge, MA",
        url="https://careers.peopleclick.com/careerscp/client_mit/external/en-us/gateway/viewFromLink.html?jobPostId=33941",
        source="mit",
        external_id="25649",
    )

    assert cli._duplicate_for(incoming, idx) == "MIT2026ResearchScientistMagnetometryInvestigation"


def test_cli_poll_empty_feed_is_success(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    sources = tmp_path / "sources.yaml"
    sources.write_text(
        """
sources:
  - id: empty
    type: rss
    url: https://example.edu/feed.xml
""",
        encoding="utf-8",
    )
    monkeypatch.setattr("prospect.sources.poll_rss", lambda source: iter([]))

    assert cli.main(["poll", "--sources", str(sources)]) == 0


def test_cli_source_coverage_reports_catalog_counts(tmp_path: Path, capsys):
    sources = tmp_path / "sources.yaml"
    sources.write_text(
        """
sources:
  - id: academicjobsonline
    type: html
    parser: academicjobsonline
    url: https://academicjobsonline.org/ajo/jobs
""",
        encoding="utf-8",
    )

    assert cli.main(["source-coverage", "--sources", str(sources)]) == 0

    out = capsys.readouterr().out
    assert "total=347" in out
    assert "r1    total=187" in out
    assert "slac  total=111" in out
    assert "tokyo total=49" in out


def test_cli_discover_workday_prints_new_sources(tmp_path: Path, monkeypatch, capsys):
    candidates = tmp_path / "candidates.yaml"
    candidates.write_text(
        """
candidates:
  - institution: Boston University
    kind: r1
    url: https://bu.wd1.myworkdayjobs.com/External
""",
        encoding="utf-8",
    )
    existing = tmp_path / "sources.yaml"
    existing.write_text("sources: []\n", encoding="utf-8")

    monkeypatch.setattr(
        "prospect.source_discovery._fetch_json",
        lambda url, timeout=30.0, payload=None: {"total": 0, "jobPostings": []},
    )

    rc = cli.main([
        "discover-workday",
        "--candidates", str(candidates),
        "--existing-sources", str(existing),
    ])

    assert rc == 0
    out = capsys.readouterr().out
    assert "id: boston-university-workday" in out
    assert "url: https://bu.wd1.myworkdayjobs.com/External" in out
    assert "default_institution: Boston University" in out


def test_cli_poll_imports_supported_html_sources(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    sources = tmp_path / "sources.yaml"
    sources.write_text(
        """
sources:
  - id: columbia-lamont-staff
    type: html
    parser: columbia_pageup
    url: https://opportunities.columbia.edu/jobs/search
""",
        encoding="utf-8",
    )
    incoming = JobPosting(
        job_id="Candidate",
        title="Assistant Manager-Facilities",
        institution="Lamont-Doherty Earth Observatory at Columbia University",
        country="US",
        institution_kind="r1",
        url="https://opportunities.columbia.edu/jobs/assistant-manager-facilities-lamont-doherty-earth-observatory-palisades-ny-united-states",
        source="columbia-lamont-staff",
        external_id="assistant-manager-facilities-lamont-doherty-earth-observatory-palisades-ny-united-states",
    )
    monkeypatch.setattr("prospect.sources.poll_source", lambda source: iter([incoming]))

    rc = cli.main([
        "poll",
        "--sources", str(sources),
        "--screen-backend", "none",
        "--topic-backend", "none",
    ])

    assert rc == 0
    [saved] = list((tmp_path / "library" / "jobs").glob("*.yaml"))
    assert "Assistant Manager-Facilities" in saved.read_text(encoding="utf-8")


def test_cli_poll_limit_does_not_advance_source_past_limit(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    sources = tmp_path / "sources.yaml"
    sources.write_text(
        """
sources:
  - id: fake
    type: rss
    url: https://example.edu/feed.xml
""",
        encoding="utf-8",
    )
    incoming = JobPosting(
        job_id="Candidate",
        title="Assistant Professor of Climate Science",
        institution="Example University",
        country="US",
        url="https://example.edu/jobs/1",
        source="fake",
        external_id="1",
    )

    def poll_source(source):
        yield incoming
        raise AssertionError("source was advanced past --limit")

    monkeypatch.setattr("prospect.sources.poll_source", poll_source)

    rc = cli.main([
        "poll",
        "--sources", str(sources),
        "--limit", "1",
        "--dry-run",
        "--screen-backend", "none",
        "--topic-backend", "none",
    ])

    assert rc == 0


def test_cli_poll_stores_llm_topic_verdict(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    sources = tmp_path / "sources.yaml"
    sources.write_text(
        """
sources:
  - id: fake
    type: rss
    url: https://example.edu/feed.xml
""",
        encoding="utf-8",
    )
    incoming = JobPosting(
        job_id="Candidate",
        title="Research Scientist, Magnetometry Investigation Scientist",
        institution="MIT",
        country="US",
        institution_kind="unknown",
        url="https://example.edu/jobs/magnetometry",
        source="fake",
        external_id="fake-1",
        description="Measures remanent magnetic fields at a metal-rich asteroid.",
    )
    monkeypatch.setattr("prospect.sources.poll_rss", lambda source: iter([incoming]))
    monkeypatch.setattr(
        "prospect.topic_filter.classify_job",
        lambda job, backend, model=None: TopicVerdict(
            "skip", "high", "Planetary magnetometry is outside the climate-dynamics profile.",
            backend=backend, model=model or "default",
        ),
    )

    rc = cli.main([
        "poll",
        "--sources", str(sources),
        "--screen-backend", "none",
        "--topic-backend", "consensus",
    ])

    assert rc == 0
    [saved] = list((tmp_path / "library" / "jobs").glob("*.yaml"))
    text = saved.read_text(encoding="utf-8")
    assert "topic_fit: skip" in text
    assert "topic_confidence: high" in text
    assert "Planetary magnetometry" in text


def test_cli_poll_saves_maybe_when_llm_filter_fails(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    sources = tmp_path / "sources.yaml"
    sources.write_text(
        """
sources:
  - id: fake
    type: rss
    url: https://example.edu/feed.xml
""",
        encoding="utf-8",
    )
    incoming = JobPosting(
        job_id="Candidate",
        title="Assistant Professor in Atmospheric Science",
        institution="Example University",
        country="US",
        institution_kind="r1",
        url="https://example.edu/jobs/assistant",
        source="fake",
        external_id="fake-1",
    )
    monkeypatch.setattr("prospect.sources.poll_rss", lambda source: iter([incoming]))

    def fail(job, backend, model=None):
        raise RuntimeError("all topic backends failed")

    monkeypatch.setattr("prospect.topic_filter.classify_job", fail)

    rc = cli.main([
        "poll",
        "--sources", str(sources),
        "--screen-backend", "none",
        "--topic-backend", "consensus",
    ])

    assert rc == 0
    err = capsys.readouterr().err
    assert "topic filter failed" in err
    [saved] = list((tmp_path / "library" / "jobs").glob("*.yaml"))
    text = saved.read_text(encoding="utf-8")
    assert "topic_fit: maybe" in text
    assert "topic_confidence: low" in text
    assert "topic filter failed" in text


def test_cli_poll_saves_maybe_when_screen_filter_fails(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    sources = tmp_path / "sources.yaml"
    sources.write_text(
        """
sources:
  - id: fake
    type: rss
    url: https://example.edu/feed.xml
""",
        encoding="utf-8",
    )
    incoming = JobPosting(
        job_id="Candidate",
        title="Assistant Professor in Atmospheric Science",
        institution="Example University",
        country="US",
        institution_kind="r1",
        url="https://example.edu/jobs/assistant",
        source="fake",
        external_id="fake-1",
    )
    monkeypatch.setattr("prospect.sources.poll_rss", lambda source: iter([incoming]))

    def fail_screen(job, backend, model=None):
        raise RuntimeError("grok returned invalid JSON")

    def fail_topic(*args, **kwargs):
        raise RuntimeError("topic should still run after screen maybe")

    monkeypatch.setattr("prospect.screen_filter.classify_screen", fail_screen)
    monkeypatch.setattr("prospect.topic_filter.classify_job", fail_topic)

    rc = cli.main([
        "poll",
        "--sources", str(sources),
        "--screen-backend", "grok",
        "--topic-backend", "grok",
    ])

    assert rc == 0
    [saved] = list((tmp_path / "library" / "jobs").glob("*.yaml"))
    text = saved.read_text(encoding="utf-8")
    assert "screen_fit: maybe" in text
    assert "screen filter failed" in text
    assert "topic_fit: maybe" in text
    assert "topic filter failed" in text


def test_cli_poll_retries_prose_then_saves_maybe(tmp_path: Path, monkeypatch, capsys):
    import subprocess

    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    monkeypatch.setattr("prospect.topic_filter._GROK_JSON_SCHEMA_SUPPORTED", False)
    sources = tmp_path / "sources.yaml"
    sources.write_text(
        """
sources:
  - id: fake
    type: rss
    url: https://example.edu/feed.xml
""",
        encoding="utf-8",
    )
    incoming = JobPosting(
        job_id="Candidate",
        title="Assistant Professor in Atmospheric Science",
        institution="Example University",
        country="US",
        institution_kind="r1",
        url="https://example.edu/jobs/assistant",
        source="fake",
        external_id="fake-1",
        description="",
    )
    monkeypatch.setattr("prospect.sources.poll_rss", lambda source: iter([incoming]))
    calls = {"n": 0}

    def fake_run(cmd, capture_output=False, text=False, timeout=None, stdin=None):
        calls["n"] += 1
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout="The posting has no description, so I am checking whether the title fits.",
            stderr="",
        )

    monkeypatch.setattr("prospect.topic_filter.subprocess.run", fake_run)

    rc = cli.main([
        "poll",
        "--sources", str(sources),
        "--screen-backend", "none",
        "--topic-backend", "grok",
    ])

    assert rc == 0
    assert calls["n"] == 2
    [saved] = list((tmp_path / "library" / "jobs").glob("*.yaml"))
    text = saved.read_text(encoding="utf-8")
    assert "topic_fit: maybe" in text
    assert "topic filter failed" in text


def test_cli_poll_stores_llm_screen_verdict_and_skips_topic_when_screen_skip(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    sources = tmp_path / "sources.yaml"
    sources.write_text(
        """
sources:
  - id: fake
    type: rss
    url: https://example.edu/feed.xml
""",
        encoding="utf-8",
    )
    incoming = JobPosting(
        job_id="Candidate",
        title="Assistant Professor in Atmospheric Science",
        institution="Example University",
        country="US",
        institution_kind="r1",
        url="https://example.edu/jobs/assistant",
        source="fake",
        external_id="fake-1",
    )
    monkeypatch.setattr("prospect.sources.poll_rss", lambda source: iter([incoming]))
    monkeypatch.setattr(
        "prospect.screen_filter.classify_screen",
        lambda job, backend, model=None: TopicVerdict(
            "skip",
            "high",
            "The description is for operations management, not an academic research role.",
            backend=backend,
            model=model or "default",
        ),
    )

    def fail_topic(*args, **kwargs):
        raise AssertionError("topic classifier should not run after screen skip")

    monkeypatch.setattr("prospect.topic_filter.classify_job", fail_topic)

    rc = cli.main([
        "poll",
        "--sources", str(sources),
        "--screen-backend", "consensus",
        "--topic-backend", "consensus",
    ])

    assert rc == 0
    [saved] = list((tmp_path / "library" / "jobs").glob("*.yaml"))
    text = saved.read_text(encoding="utf-8")
    assert "screen_fit: skip" in text
    assert "screen_confidence: high" in text
    assert "operations management" in text
    assert "topic_fit:" not in text


def test_cli_classify_screen_stores_llm_screen_verdict(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PROSPECT_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    job = JobPosting(
        job_id="Example2026StaffAssociate",
        title="Staff Associate II",
        institution="Lamont-Doherty Earth Observatory",
        country="US",
        institution_kind="r1",
    )
    lib = cli._library()
    lib.save(job)
    monkeypatch.setattr(
        "prospect.screen_filter.classify_screen",
        lambda job, backend, model=None: TopicVerdict(
            "maybe",
            "medium",
            "Staff appointment may include research autonomy but needs review.",
            backend=backend,
            model=model or "default",
        ),
    )

    rc = cli.main([
        "classify-screen",
        "Example2026StaffAssociate",
        "--backend", "grok",
    ])

    assert rc == 0
    loaded = lib.load("Example2026StaffAssociate")
    assert loaded.screen_fit == "maybe"
    assert loaded.screen_confidence == "medium"
    assert loaded.screen_reason.startswith("Staff appointment")


def test_cli_poll_continues_after_one_source_fails(tmp_path: Path, monkeypatch, capsys):
    import urllib.error

    library = tmp_path / "library"
    library.mkdir()
    sources = library / "sources.yaml"
    sources.write_text(
        "sources:\n"
        "  - id: broken-workday\n"
        "    type: workday\n"
        "    parser: workday\n"
        "    url: https://example.wd1.myworkdayjobs.com/External\n"
        "  - id: good-rss\n"
        "    type: rss\n"
        "    parser: rss\n"
        "    url: https://example.test/feed\n"
    )
    incoming = JobPosting(
        job_id="Candidate",
        title="Assistant Professor of Climate Science",
        institution="Example University",
        country="US",
        url="https://example.test/job",
        source="good-rss",
    )

    def poll_source(source):
        if source.id == "broken-workday":
            raise urllib.error.HTTPError(source.url, 422, "Unprocessable Entity", {}, None)
        yield incoming

    monkeypatch.setenv("PROSPECT_LIBRARY", str(library))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    monkeypatch.setattr("prospect.sources.poll_source", poll_source)
    rc = cli.main(["poll", "--sources", str(sources), "--screen-backend", "none", "--topic-backend", "none"])
    assert rc == 0
    err = capsys.readouterr().err
    assert "source broken-workday failed" in err
    assert list((library / "jobs").glob("*.yaml"))


def test_cli_poll_fails_when_every_source_fails(tmp_path: Path, monkeypatch):
    import urllib.error

    library = tmp_path / "library"
    library.mkdir()
    sources = library / "sources.yaml"
    sources.write_text(
        "sources:\n"
        "  - id: broken-workday\n"
        "    type: workday\n"
        "    parser: workday\n"
        "    url: https://example.wd1.myworkdayjobs.com/External\n"
    )

    def poll_source(source):
        raise urllib.error.HTTPError(source.url, 429, "Too Many Requests", {}, None)
        yield

    monkeypatch.setenv("PROSPECT_LIBRARY", str(library))
    monkeypatch.setattr("prospect.sources.poll_source", poll_source)
    assert cli.main(["poll", "--sources", str(sources)]) == 1


def test_prioritize_skipped_sources_moves_deferred_ids_first():
    class Src:
        def __init__(self, id):
            self.id = id

    sources = [Src("rss"), Src("workday-a"), Src("workday-b")]
    ordered = cli._prioritize_skipped_sources(sources, {"workday-b", "workday-a"})
    assert [source.id for source in ordered] == ["workday-a", "workday-b", "rss"]


def _workday_sources_yaml() -> str:
    return (
        "sources:\n"
        "  - id: good-rss\n"
        "    type: rss\n"
        "    parser: rss\n"
        "    url: https://example.test/feed\n"
        "  - id: workday-a\n"
        "    type: workday\n"
        "    parser: workday\n"
        "    url: https://alpha.wd1.myworkdayjobs.com/External\n"
        "  - id: workday-b\n"
        "    type: workday\n"
        "    parser: workday\n"
        "    url: https://beta.wd5.myworkdayjobs.com/Careers\n"
    )


def test_cli_poll_workday_circuit_defers_remaining_and_retries_first_next_run(
    tmp_path: Path, monkeypatch, capsys
):
    import io
    import urllib.error

    library = tmp_path / "library"
    library.mkdir()
    sources = library / "sources.yaml"
    sources.write_text(_workday_sources_yaml())
    incoming = JobPosting(
        job_id="Candidate",
        title="Assistant Professor of Climate Science",
        institution="Example University",
        country="US",
        url="https://example.test/job",
        source="good-rss",
    )
    fetched = []

    def fake_urlopen(req, timeout=30.0):
        fetched.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 429, "err", {}, io.BytesIO(b""))

    monkeypatch.setenv("PROSPECT_LIBRARY", str(library))
    monkeypatch.setenv("PROSPECT_INDEX", str(tmp_path / "index.sqlite"))
    monkeypatch.setenv("PROSPECT_HTTP_HOST_MIN_INTERVAL_S", "0")
    monkeypatch.setenv("PROSPECT_HTTP_CIRCUIT_THRESHOLD", "3")
    monkeypatch.setenv("PROSPECT_HTTP_MAX_RETRY_AFTER_S", "0")
    monkeypatch.setattr("prospect.sources.poll_rss", lambda source: iter([incoming]))
    monkeypatch.setattr("prospect.sources.urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("prospect.sources.time.sleep", lambda s: None)
    monkeypatch.setattr("prospect.rate_limit.time.sleep", lambda s: None)

    rc = cli.main([
        "poll",
        "--sources", str(sources),
        "--screen-backend", "none",
        "--topic-backend", "none",
    ])

    assert rc == 0
    err = capsys.readouterr().err
    assert "source workday-a skipped" in err
    assert "source workday-b skipped" in err
    assert "deferred to next run" in err
    assert list((library / "jobs").glob("*.yaml"))
    state = json.loads((library / "poll-state.json").read_text(encoding="utf-8"))
    assert {item["id"] for item in state["skipped_sources"]} == {"workday-a", "workday-b"}
    assert fetched
    assert all("myworkdayjobs.com" in url for url in fetched)
    assert any("alpha.wd1.myworkdayjobs.com" in url for url in fetched)
    assert not any("beta.wd5.myworkdayjobs.com" in url for url in fetched)

    fetched.clear()
    rc = cli.main([
        "poll",
        "--sources", str(sources),
        "--screen-backend", "none",
        "--topic-backend", "none",
    ])
    err2 = capsys.readouterr().err
    assert rc == 0
    assert "source workday-a skipped" in err2
    assert "source workday-b skipped" in err2
    assert fetched
    assert any("alpha.wd1.myworkdayjobs.com" in url for url in fetched)
