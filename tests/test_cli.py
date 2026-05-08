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


def test_cli_poll_skips_import_when_llm_filter_fails(tmp_path: Path, monkeypatch, capsys):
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

    assert rc == 1
    assert "topic filter failed" in capsys.readouterr().err
    assert not (tmp_path / "library" / "jobs").exists()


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
        "--backend", "gemini",
    ])

    assert rc == 0
    loaded = lib.load("Example2026StaffAssociate")
    assert loaded.screen_fit == "maybe"
    assert loaded.screen_confidence == "medium"
    assert loaded.screen_reason.startswith("Staff appointment")
