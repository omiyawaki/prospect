import pytest

from prospect.schema import JobPosting
from prospect.screen_filter import build_prompt, classify_screen
from prospect.topic_filter import TopicVerdict


def _job() -> JobPosting:
    return JobPosting(
        job_id="Candidate",
        title="Staff Associate II",
        institution="Lamont-Doherty Earth Observatory",
        country="US",
        institution_kind="r1",
        description="Supports climate analysis projects with unclear appointment autonomy.",
    )


def test_build_prompt_separates_role_screen_from_topic_fit():
    prompt = build_prompt(_job())

    assert "role/institution screen" in prompt
    assert "not a research-topic classifier" in prompt
    assert "Staff Associate II" in prompt
    assert "Lamont-Doherty Earth Observatory" in prompt


def test_classify_screen_consensus_reconciles_available_backends(monkeypatch):
    calls = []

    def fake_grok(prompt, model):
        calls.append(("grok", "Staff Associate II" in prompt))
        return TopicVerdict("maybe", "medium", "staff rank is ambiguous", backend="grok", model=model or "default")

    monkeypatch.setattr("prospect.screen_filter._BACKEND_FNS", {
        "grok": fake_grok,
    })
    monkeypatch.setattr("prospect.screen_filter._CONSENSUS_BACKENDS", ["grok"])

    verdict = classify_screen(_job(), backend="consensus", parallel=False)

    assert verdict.decision == "maybe"
    assert [name for name, _ in calls] == ["grok"]
    assert all(saw_title for _, saw_title in calls)


def test_classify_screen_consensus_raises_when_all_backends_fail(monkeypatch):
    def fail(prompt, model):
        raise RuntimeError("backend unavailable")

    monkeypatch.setattr("prospect.screen_filter._BACKEND_FNS", {
        "grok": fail,
    })
    monkeypatch.setattr("prospect.screen_filter._CONSENSUS_BACKENDS", ["grok"])

    with pytest.raises(RuntimeError, match="all screen backends failed"):
        classify_screen(_job(), backend="consensus", parallel=False)
