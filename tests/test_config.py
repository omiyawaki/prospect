"""Tests for environment-based configuration."""

import os
from pathlib import Path

import pytest

from prospect import cli
from prospect.topic_filter import DEFAULT_CONTEXT, DEFAULT_INTERESTS


def test_library_respects_prospect_library_env(tmp_path: Path, monkeypatch):
    """PROSPECT_LIBRARY overrides the default library path."""
    custom_path = tmp_path / "custom_library"
    monkeypatch.setenv("PROSPECT_LIBRARY", str(custom_path))

    lib = cli._library()

    assert lib.root == custom_path


def test_library_defaults_to_documents_prospect(monkeypatch):
    """Without PROSPECT_LIBRARY, use ~/Documents/prospect."""
    monkeypatch.delenv("PROSPECT_LIBRARY", raising=False)

    lib = cli._library()

    assert lib.root == Path.home() / "Documents" / "prospect"


def test_index_respects_prospect_index_env(tmp_path: Path, monkeypatch):
    """PROSPECT_INDEX overrides the default index path."""
    custom_index = tmp_path / "custom.sqlite"
    monkeypatch.setenv("PROSPECT_INDEX", str(custom_index))

    index_path = cli._index_path()

    assert index_path == custom_index


def test_index_defaults_to_library_caches(monkeypatch):
    """Without PROSPECT_INDEX, use ~/Library/Caches/prospect/index.sqlite."""
    monkeypatch.delenv("PROSPECT_INDEX", raising=False)

    index_path = cli._index_path()

    assert index_path == Path.home() / "Library" / "Caches" / "prospect" / "index.sqlite"


def test_interests_path_from_env(monkeypatch, tmp_path):
    """PROSPECT_INTERESTS overrides default interests path."""
    custom_interests = tmp_path / "my_interests.md"
    custom_interests.write_text("# My research interests\nClimate dynamics", encoding="utf-8")
    monkeypatch.setenv("PROSPECT_INTERESTS", str(custom_interests))

    from prospect.topic_filter import build_prompt
    from prospect.schema import JobPosting

    job = JobPosting(
        job_id="test2026job",
        title="Test Job",
        institution="Test U",
        country="US",
    )
    prompt = build_prompt(job)

    assert "My research interests" in prompt
    assert "Climate dynamics" in prompt


def test_context_path_from_env(monkeypatch, tmp_path):
    """PROSPECT_CONTEXT overrides default context path."""
    custom_context = tmp_path / "my_context.md"
    custom_context.write_text("# My career preferences\nResearch-focused roles", encoding="utf-8")
    monkeypatch.setenv("PROSPECT_CONTEXT", str(custom_context))

    from prospect.screen_filter import build_prompt
    from prospect.schema import JobPosting

    job = JobPosting(
        job_id="test2026job",
        title="Test Job",
        institution="Test U",
        country="US",
    )
    prompt = build_prompt(job)

    assert "My career preferences" in prompt
    assert "Research-focused roles" in prompt


def test_interests_defaults_to_tools_paper_intake(monkeypatch):
    """Without PROSPECT_INTERESTS, default to ~/tools/paper_intake/interests.md."""
    monkeypatch.delenv("PROSPECT_INTERESTS", raising=False)

    assert DEFAULT_INTERESTS == Path.home() / "tools" / "paper_intake" / "interests.md"


def test_context_defaults_to_tools_paper_intake(monkeypatch):
    """Without PROSPECT_CONTEXT, default to ~/tools/paper_intake/interests_context.md."""
    monkeypatch.delenv("PROSPECT_CONTEXT", raising=False)

    assert DEFAULT_CONTEXT == Path.home() / "tools" / "paper_intake" / "interests_context.md"


def test_poll_backend_env_defaults(monkeypatch):
    """Poll command respects PROSPECT_SCREEN_BACKEND and PROSPECT_TOPIC_BACKEND."""
    monkeypatch.delenv("PROSPECT_SCREEN_BACKEND", raising=False)
    monkeypatch.delenv("PROSPECT_TOPIC_BACKEND", raising=False)

    parser = cli._build_parser()
    args = parser.parse_args(["poll"])

    assert args.screen_backend == "consensus"
    assert args.topic_backend == "consensus"


def test_poll_backend_env_override(monkeypatch):
    """Poll command uses env vars for backend selection."""
    monkeypatch.setenv("PROSPECT_SCREEN_BACKEND", "grok")
    monkeypatch.setenv("PROSPECT_TOPIC_BACKEND", "grok")
    monkeypatch.setenv("PROSPECT_SCREEN_MODEL", "grok-2")
    monkeypatch.setenv("PROSPECT_TOPIC_MODEL", "grok-2")

    parser = cli._build_parser()
    args = parser.parse_args(["poll"])

    assert args.screen_backend == "grok"
    assert args.topic_backend == "grok"
    assert args.screen_model == "grok-2"
    assert args.topic_model == "grok-2"


def test_web_library_respects_env(tmp_path, monkeypatch):
    """Web service respects PROSPECT_LIBRARY environment variable."""
    from prospect.web import _default_library

    custom_path = tmp_path / "web_library"
    monkeypatch.setenv("PROSPECT_LIBRARY", str(custom_path))

    lib = _default_library()

    assert lib.root == custom_path


def test_web_index_respects_env(tmp_path, monkeypatch):
    """Web service respects PROSPECT_INDEX environment variable."""
    from prospect.web import _default_index, Library

    custom_index = tmp_path / "web.sqlite"
    lib = Library(tmp_path / "lib")
    monkeypatch.setenv("PROSPECT_INDEX", str(custom_index))

    idx = _default_index(lib)

    assert idx.db_path == custom_index
