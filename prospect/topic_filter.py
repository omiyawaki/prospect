"""LLM topic-fit classifier for job postings.

This mirrors paper_intake.relevance_filter: independent LLM backends judge
research fit against Osamu's profile, then a consensus vote reconciles them.
Hard non-topic eligibility rules live in prospect.filters.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from prospect.schema import JobPosting


DEFAULT_INTERESTS = Path("~/tools/paper_intake/interests.md").expanduser()
DEFAULT_CONTEXT = Path("~/tools/paper_intake/interests_context.md").expanduser()

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["keep", "maybe", "skip"]},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "reason": {"type": "string", "maxLength": 700},
    },
    "required": ["decision", "confidence", "reason"],
    "additionalProperties": False,
}


@dataclass
class TopicVerdict:
    decision: str
    confidence: str
    reason: str
    backend: str = ""
    model: str = ""
    latency_s: float = 0.0


PROMPT_TEMPLATE = """You are a topic-fit filter for academic job openings for \
Osamu Miyawaki, a climate dynamics researcher.

The deterministic eligibility filter has already handled geography, rank, \
teaching-only exclusions, adjunct exceptions, and US R1/SLAC requirements. \
Your job is only to judge whether the research topic and department fit his \
strengths/interests.

===============================================================================
RESEARCH PROFILE
===============================================================================
{interests_md}

===============================================================================
DURABLE PREFERENCES
===============================================================================
{context_md}

===============================================================================
JOB OPENING
===============================================================================
Title:       {title}
Institution: {institution}
Department:  {department}
Location:    {location}
Rank/type:   {rank} / {appointment_type}
Description:
{description}

===============================================================================
DECISION RULES
===============================================================================
- keep: Clear research fit. Core climate dynamics, atmospheric science, climate \
modeling, radiative feedbacks, large-scale circulation, hydrologic cycle, \
extremes, AI/weather-climate, or a strong adjacent area with a credible theory \
hook into Osamu's profile.
- maybe: Plausible but ambiguous. Broad earth/environmental science, weak or \
unclear theory hook, department fit is good but the actual job description is \
underspecified, or the title could map to a relevant climate role but lacks \
enough evidence.
- skip: Clear poor fit even if the institution/rank is plausible. Examples: \
solid-earth geophysics, planetary magnetometry, mineralogy/geochemistry without \
climate relevance, operations/management-only roles, field instrumentation with \
no weather-climate connection, or any topic that falls into the profile's \
"things to skip" guidance.

The `reason` field should be one or two short sentences naming the concrete \
signal that drove the decision.

Output ONLY a JSON object matching:
{{"decision": "keep"|"maybe"|"skip", "confidence": "high"|"medium"|"low", "reason": "..."}}
No preamble. No commentary. No code fence.
"""


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return "(profile file not found)"


def build_prompt(job: JobPosting) -> str:
    interests = _read(Path(os.environ.get("PROSPECT_INTERESTS", DEFAULT_INTERESTS)).expanduser())
    context = _read(Path(os.environ.get("PROSPECT_CONTEXT", DEFAULT_CONTEXT)).expanduser())
    return PROMPT_TEMPLATE.format(
        interests_md=interests,
        context_md=context,
        title=job.title,
        institution=job.institution,
        department=job.department or "(unknown)",
        location=job.location or "(unknown)",
        rank=job.rank or "(unknown)",
        appointment_type=job.appointment_type or "(unknown)",
        description=job.description or "(no description)",
    )


def _parse_verdict_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError(f"no JSON object in output: {text[:200]!r}")
    return json.loads(match.group(0))


def classify_with_codex(prompt: str, model: Optional[str] = None,
                        timeout: int = 120) -> TopicVerdict:
    started = time.time()
    cmd = [
        "codex", "exec", "--skip-git-repo-check",
        "--sandbox", "read-only",
        "--dangerously-bypass-approvals-and-sandbox",
    ]
    if model:
        cmd += ["-m", model]
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(VERDICT_SCHEMA, f)
        schema_path = f.name
    out_path = schema_path.replace(".json", ".out")
    cmd += ["--output-schema", schema_path, "--output-last-message", out_path]
    try:
        result = subprocess.run(
            cmd, input=prompt, capture_output=True, text=True, timeout=timeout
        )
    finally:
        try:
            os.unlink(schema_path)
        except OSError:
            pass
    if result.returncode != 0:
        raise RuntimeError(f"codex failed: {result.stderr.strip()[:300]}")
    try:
        text = Path(out_path).read_text(encoding="utf-8")
        Path(out_path).unlink(missing_ok=True)
    except OSError:
        text = result.stdout
    data = _parse_verdict_json(text)
    return TopicVerdict(
        decision=data["decision"],
        confidence=data["confidence"],
        reason=data["reason"],
        backend="codex",
        model=model or "default",
        latency_s=round(time.time() - started, 2),
    )


def classify_with_claude(prompt: str, model: str = "haiku",
                         timeout: int = 90) -> TopicVerdict:
    started = time.time()
    schema_json = json.dumps(VERDICT_SCHEMA)
    result = subprocess.run(
        [
            "claude", "--print", "--model", model,
            "--output-format", "json", "--json-schema", schema_json,
            "--disallowedTools", "Write", "Edit", "MultiEdit", "Bash",
            "Read", "Glob", "Grep",
        ],
        input=prompt, capture_output=True, text=True, timeout=timeout,
    )
    if result.returncode != 0:
        raise RuntimeError(f"claude failed: {result.stderr.strip()[:300]}")
    try:
        wrapper = json.loads(result.stdout)
        data = wrapper.get("structured_output") if isinstance(wrapper, dict) else None
        if data is None:
            text = wrapper.get("result", result.stdout) if isinstance(wrapper, dict) else result.stdout
            data = _parse_verdict_json(text)
    except json.JSONDecodeError:
        data = _parse_verdict_json(result.stdout)
    return TopicVerdict(
        decision=data["decision"],
        confidence=data["confidence"],
        reason=data["reason"],
        backend="claude",
        model=model,
        latency_s=round(time.time() - started, 2),
    )


def classify_with_gemini(prompt: str, model: Optional[str] = None,
                         timeout: int = 240) -> TopicVerdict:
    started = time.time()
    cmd = [
        "gemini",
        "--prompt", prompt,
        "--output-format", "json",
        "--approval-mode", "plan",
    ]
    if model:
        cmd += ["-m", model]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        raise RuntimeError(f"gemini failed: {result.stderr.strip()[:300]}")
    text = result.stdout
    try:
        wrapper = json.loads(result.stdout)
        if isinstance(wrapper, dict):
            for key in ("response", "result", "text", "content", "output"):
                value = wrapper.get(key)
                if isinstance(value, str):
                    text = value
                    break
                if isinstance(value, dict):
                    text = json.dumps(value)
                    break
    except json.JSONDecodeError:
        pass
    data = _parse_verdict_json(text)
    return TopicVerdict(
        decision=data["decision"],
        confidence=data["confidence"],
        reason=data["reason"],
        backend="gemini",
        model=model or "default",
        latency_s=round(time.time() - started, 2),
    )


def classify_with_grok(prompt: str, model: Optional[str] = None,
                       timeout: int = 120) -> TopicVerdict:
    started = time.time()
    cmd = [
        "grok",
        "-p", prompt,
        "--output-format", "plain",
        "--verbatim",
        "--no-plan",
        "--no-subagents",
        "--no-memory",
        "--disable-web-search",
    ]
    if model:
        cmd += ["-m", model]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        raise RuntimeError(f"grok failed: {result.stderr.strip()[:300]}")
    data = _parse_verdict_json(result.stdout)
    return TopicVerdict(
        decision=data["decision"],
        confidence=data["confidence"],
        reason=data["reason"],
        backend="grok",
        model=model or "default",
        latency_s=round(time.time() - started, 2),
    )


_CONF_RANK = {"high": 3, "medium": 2, "low": 1}


def reconcile(*verdicts: TopicVerdict) -> TopicVerdict:
    if not verdicts:
        raise ValueError("reconcile requires at least one verdict")
    if len(verdicts) == 1:
        return verdicts[0]

    decisions = [v.decision for v in verdicts]
    backend_tag = "+".join(v.backend for v in verdicts)
    model_tag = "+".join(v.model for v in verdicts)
    max_latency = round(max(v.latency_s for v in verdicts), 2)

    counts: dict[str, int] = {}
    for decision in decisions:
        counts[decision] = counts.get(decision, 0) + 1
    top_count = max(counts.values())
    winners = [decision for decision, count in counts.items() if count == top_count]

    def detail(prefix: str) -> str:
        parts = [
            f"{v.backend}({v.decision},{v.confidence}): {v.reason}"
            for v in verdicts
        ]
        return f"{prefix} | " + " || ".join(parts)

    if top_count == len(verdicts):
        confidence = max((v.confidence for v in verdicts), key=lambda c: _CONF_RANK[c])
        return TopicVerdict(
            decisions[0], confidence, detail("UNANIMOUS"),
            backend=backend_tag, model=model_tag, latency_s=max_latency,
        )

    if len(winners) == 1:
        return TopicVerdict(
            winners[0], "medium", detail(f"MAJORITY ({top_count}/{len(verdicts)})"),
            backend=backend_tag, model=model_tag, latency_s=max_latency,
        )

    return TopicVerdict(
        "maybe", "low", detail(f"TIE/DISPUTED ({'-'.join(sorted(winners))})"),
        backend=backend_tag, model=model_tag, latency_s=max_latency,
    )


_BACKEND_FNS = {
    "claude": lambda prompt, model: classify_with_claude(prompt, model=model or "haiku"),
    "codex": lambda prompt, model: classify_with_codex(prompt, model=model),
    "gemini": lambda prompt, model: classify_with_gemini(prompt, model=model),
    "grok": lambda prompt, model: classify_with_grok(prompt, model=model),
}

_CONSENSUS_BACKENDS = ["grok"]


def classify_job(
    job: JobPosting,
    backend: str = "consensus",
    model: Optional[str] = None,
    *,
    parallel: bool = True,
) -> TopicVerdict:
    prompt = build_prompt(job)
    if backend in _BACKEND_FNS:
        return _BACKEND_FNS[backend](prompt, model)
    if backend == "consensus":
        backends_to_use = {name: _BACKEND_FNS[name] for name in _CONSENSUS_BACKENDS}
        if not backends_to_use:
            raise RuntimeError("no consensus backends configured")
        if parallel and len(backends_to_use) > 1:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=len(backends_to_use)) as executor:
                futures = {
                    name: executor.submit(fn, prompt, model)
                    for name, fn in backends_to_use.items()
                }
                verdicts = []
                for name, future in futures.items():
                    try:
                        verdicts.append(future.result())
                    except Exception as exc:
                        sys.stderr.write(f"WARN: {name} topic backend failed: {exc}\n")
        else:
            verdicts = []
            for name, fn in backends_to_use.items():
                try:
                    verdicts.append(fn(prompt, model))
                except Exception as exc:
                    sys.stderr.write(f"WARN: {name} topic backend failed: {exc}\n")
        if not verdicts:
            raise RuntimeError("all topic backends failed")
        return reconcile(*verdicts)
    raise ValueError(f"unknown topic backend {backend!r}")


def verdict_dict(verdict: TopicVerdict) -> dict:
    return asdict(verdict)
