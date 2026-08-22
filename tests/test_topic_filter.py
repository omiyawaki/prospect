import subprocess

import pytest

from prospect.schema import JobPosting
from prospect.topic_filter import (
    TopicVerdict,
    classify_job,
    classify_with_gemini,
    reconcile,
)


def _job() -> JobPosting:
    return JobPosting(
        job_id="Candidate",
        title="Research Scientist in Climate Dynamics",
        institution="Example University",
        country="US",
        description="Large-scale atmospheric circulation and climate feedbacks.",
    )


def test_reconcile_majority_wins_with_medium_confidence():
    verdict = reconcile(
        TopicVerdict("skip", "high", "solid-earth geophysics", backend="claude", model="haiku"),
        TopicVerdict("skip", "medium", "no climate-dynamics hook", backend="codex", model="default"),
        TopicVerdict("maybe", "low", "broad earth science", backend="gemini", model="default"),
    )

    assert verdict.decision == "skip"
    assert verdict.confidence == "medium"
    assert verdict.backend == "claude+codex+gemini"
    assert "MAJORITY (2/3)" in verdict.reason


def test_reconcile_save_skip_tie_demotes_to_maybe():
    verdict = reconcile(
        TopicVerdict("keep", "high", "climate model development", backend="claude", model="haiku"),
        TopicVerdict("skip", "high", "engineering support role", backend="codex", model="default"),
    )

    assert verdict.decision == "maybe"
    assert verdict.confidence == "low"
    assert "TIE/DISPUTED" in verdict.reason


def test_classify_job_consensus_reconciles_available_backends(monkeypatch):
    calls = []

    def fake_grok(prompt, model):
        calls.append(("grok", "Research Scientist in Climate Dynamics" in prompt))
        return TopicVerdict("keep", "high", "core climate topic", backend="grok", model=model or "default")

    monkeypatch.setattr("prospect.topic_filter._BACKEND_FNS", {
        "grok": fake_grok,
    })
    monkeypatch.setattr("prospect.topic_filter._CONSENSUS_BACKENDS", ["grok"])

    verdict = classify_job(_job(), backend="consensus", parallel=False)

    assert verdict.decision == "keep"
    assert [name for name, _ in calls] == ["grok"]
    assert all(saw_title for _, saw_title in calls)


def test_classify_job_consensus_raises_when_all_backends_fail(monkeypatch):
    def fail(prompt, model):
        raise RuntimeError("backend unavailable")

    monkeypatch.setattr("prospect.topic_filter._BACKEND_FNS", {
        "grok": fail,
    })
    monkeypatch.setattr("prospect.topic_filter._CONSENSUS_BACKENDS", ["grok"])

    with pytest.raises(RuntimeError, match="all topic backends failed"):
        classify_job(_job(), backend="consensus", parallel=False)


def test_classify_with_gemini_closes_stdin(monkeypatch):
    captured = {}

    def fake_run(cmd, capture_output, text, timeout, stdin=None):
        captured["stdin"] = stdin
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout='{"decision":"skip","confidence":"high","reason":"not a fit"}',
            stderr="",
        )

    monkeypatch.setattr("prospect.topic_filter.subprocess.run", fake_run)

    verdict = classify_with_gemini("prompt")

    assert verdict.decision == "skip"
    assert captured["stdin"] == subprocess.DEVNULL
