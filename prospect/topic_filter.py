"""LLM topic-fit classifier for job postings.

This intentionally mirrors paper_intake.relevance_filter, but the hard
eligibility rules live in prospect.filters. The LLM is only asked whether the
scientific/topic fit matches Osamu's strengths and interests.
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
- keep: Clear research fit for climate dynamics, atmospheric science, climate \
modeling, radiative feedbacks, large-scale circulation, hydrologic cycle, \
extremes, AI/weather-climate, or strongly adjacent areas where Osamu's profile \
would be credible.
- maybe: Plausible but broad, ambiguous, or department fit is good while the \
specific ad is underspecified.
- skip: Topic is clearly outside his strengths/interests even if the rank and \
location are eligible.

Output only JSON matching:
{{"decision": "keep"|"maybe"|"skip", "confidence": "high"|"medium"|"low", "reason": "..."}}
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


def classify_job(job: JobPosting, backend: str = "codex",
                 model: Optional[str] = None) -> TopicVerdict:
    prompt = build_prompt(job)
    if backend == "codex":
        return classify_with_codex(prompt, model=model)
    if backend == "claude":
        return classify_with_claude(prompt, model=model or "haiku")
    raise ValueError(f"unknown topic backend {backend!r}")


def verdict_dict(verdict: TopicVerdict) -> dict:
    return asdict(verdict)
