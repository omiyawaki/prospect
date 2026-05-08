from pathlib import Path

from prospect import cli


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
