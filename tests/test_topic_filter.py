import json
import subprocess

import pytest

from prospect.schema import JobPosting
from prospect.topic_filter import (
    TopicVerdict,
    VERDICT_SCHEMA,
    _parse_verdict_json,
    classify_job,
    classify_with_gemini,
    classify_with_grok,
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


def test_parse_verdict_json_extracts_balanced_object_from_prose():
    text = (
        "The posting has no description, so I am checking whether the title fits.\n"
        '{"decision": "maybe", "confidence": "low", '
        '"reason": "Title is climate-adjacent but {underspecified}."}\n'
        "Let me know if you want a longer write-up."
    )

    data = _parse_verdict_json(text)

    assert data == {
        "decision": "maybe",
        "confidence": "low",
        "reason": "Title is climate-adjacent but {underspecified}.",
    }


def test_parse_verdict_json_rejects_invalid_decision():
    with pytest.raises(ValueError, match="invalid decision"):
        _parse_verdict_json('{"decision": "yes", "confidence": "high", "reason": "ok"}')


def test_parse_verdict_json_rejects_pure_prose():
    with pytest.raises(ValueError, match="no JSON object"):
        _parse_verdict_json("The posting has no description, so I am checking whether...")


def test_classify_with_grok_uses_json_schema_and_structured_output(monkeypatch):
    monkeypatch.setattr("prospect.topic_filter._GROK_JSON_SCHEMA_SUPPORTED", None)
    captured = {}

    def fake_run(cmd, capture_output=False, text=False, timeout=None, stdin=None):
        captured["cmd"] = cmd
        captured["stdin"] = stdin
        payload = {
            "text": "ignored prose",
            "structured_output": {
                "decision": "keep",
                "confidence": "high",
                "reason": "core climate dynamics",
            },
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr("prospect.topic_filter.subprocess.run", fake_run)

    verdict = classify_with_grok("prompt")

    assert verdict.decision == "keep"
    assert verdict.reason == "core climate dynamics"
    assert captured["stdin"] == subprocess.DEVNULL
    assert "--output-format" in captured["cmd"]
    assert captured["cmd"][captured["cmd"].index("--output-format") + 1] == "json"
    assert "--json-schema" in captured["cmd"]
    schema = json.loads(captured["cmd"][captured["cmd"].index("--json-schema") + 1])
    assert schema == VERDICT_SCHEMA


def test_classify_with_grok_falls_back_when_json_schema_flag_rejected(monkeypatch):
    monkeypatch.setattr("prospect.topic_filter._GROK_JSON_SCHEMA_SUPPORTED", None)
    calls = []

    def fake_run(cmd, capture_output=False, text=False, timeout=None, stdin=None):
        calls.append(cmd)
        if "--json-schema" in cmd:
            return subprocess.CompletedProcess(
                cmd, 2, stdout="", stderr="error: unexpected argument '--json-schema' found"
            )
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout='{"decision":"skip","confidence":"medium","reason":"operations role"}',
            stderr="",
        )

    monkeypatch.setattr("prospect.topic_filter.subprocess.run", fake_run)

    verdict = classify_with_grok("prompt")

    assert verdict.decision == "skip"
    assert len(calls) == 2
    assert "--json-schema" in calls[0]
    assert "--json-schema" not in calls[1]
    assert "--output-format" in calls[1]


def test_classify_with_grok_retries_on_prose_then_succeeds(monkeypatch):
    monkeypatch.setattr("prospect.topic_filter._GROK_JSON_SCHEMA_SUPPORTED", False)
    prompts = []

    def fake_run(cmd, capture_output=False, text=False, timeout=None, stdin=None):
        prompt = cmd[cmd.index("-p") + 1]
        prompts.append(prompt)
        if "JSON only" in prompt:
            payload = {"decision": "maybe", "confidence": "low", "reason": "underspecified"}
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout="The posting has no description, so I am checking whether the title fits.",
            stderr="",
        )

    monkeypatch.setattr("prospect.topic_filter.subprocess.run", fake_run)

    verdict = classify_with_grok("Classify this job.")

    assert verdict.decision == "maybe"
    assert len(prompts) == 2
    assert prompts[0] == "Classify this job."
    assert "JSON only" in prompts[1]


def test_classify_with_grok_timeout_retries_then_raises(monkeypatch):
    monkeypatch.setattr("prospect.topic_filter._GROK_JSON_SCHEMA_SUPPORTED", False)
    calls = {"n": 0}

    def fake_run(cmd, capture_output=False, text=False, timeout=None, stdin=None):
        calls["n"] += 1
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr("prospect.topic_filter.subprocess.run", fake_run)

    with pytest.raises(RuntimeError, match="grok timed out after 90s"):
        classify_with_grok("prompt", timeout=90)

    assert calls["n"] == 2
