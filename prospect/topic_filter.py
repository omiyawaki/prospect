"""LLM topic-fit classifier for job postings.

This mirrors paper_intake.relevance_filter: independent LLM backends judge
research fit against Osamu's profile, then a consensus vote reconciles them.
Hard non-topic eligibility rules live in prospect.filters.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from prospect.schema import CONFIDENCE_ENUM, FIT_ENUM, JobPosting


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


_JSON_ONLY_REMINDER = (
    "JSON only. Output ONLY a JSON object matching "
    '{"decision": "keep"|"maybe"|"skip", "confidence": "high"|"medium"|"low", '
    '"reason": "..."}. No preamble. No commentary. No code fence.'
)

_GROK_JSON_SCHEMA_SUPPORTED: Optional[bool] = None


def _strip_code_fence(text: str) -> str:
    text = text.strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _extract_balanced_json_object(text: str) -> str:
    """Return the first balanced {...} object, ignoring braces inside strings."""
    start = text.find("{")
    if start < 0:
        raise ValueError(f"no JSON object in output: {text[:200]!r}")
    depth = 0
    in_string = False
    escape = False
    for index, char in enumerate(text[start:], start):
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    raise ValueError(f"unbalanced JSON object in output: {text[:200]!r}")


def _coerce_verdict(data: object) -> dict:
    if not isinstance(data, dict):
        raise ValueError(f"verdict is not an object: {type(data).__name__}")
    decision = str(data.get("decision") or "").strip().casefold()
    confidence = str(data.get("confidence") or "").strip().casefold()
    if decision not in FIT_ENUM:
        raise ValueError(f"invalid decision {decision!r}")
    if confidence not in CONFIDENCE_ENUM:
        raise ValueError(f"invalid confidence {confidence!r}")
    reason = data.get("reason", "")
    if not isinstance(reason, str):
        reason = str(reason)
    return {
        "decision": decision,
        "confidence": confidence,
        "reason": reason[:700],
    }


def _parse_verdict_json(text: str) -> dict:
    text = _strip_code_fence(text)
    blob = _extract_balanced_json_object(text)
    try:
        data = json.loads(blob)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON object in output: {blob[:200]!r}") from exc
    return _coerce_verdict(data)


def _verdict_from_cli_output(text: str) -> dict:
    """Parse a backend CLI payload: structured wrapper, raw verdict, or prose+JSON."""
    stripped = _strip_code_fence(text)
    try:
        wrapper = json.loads(stripped)
    except json.JSONDecodeError:
        return _parse_verdict_json(stripped)
    if isinstance(wrapper, dict):
        for key in ("structured_output", "structuredOutput"):
            value = wrapper.get(key)
            if isinstance(value, dict):
                return _coerce_verdict(value)
            if isinstance(value, str) and value.strip():
                return _parse_verdict_json(value)
        if "decision" in wrapper:
            return _coerce_verdict(wrapper)
        for key in ("text", "result", "response", "content", "output"):
            value = wrapper.get(key)
            if isinstance(value, dict) and "decision" in value:
                return _coerce_verdict(value)
            if isinstance(value, str) and value.strip():
                return _parse_verdict_json(value)
    return _parse_verdict_json(stripped)


def _is_unknown_cli_flag_error(stderr: str, flag: str) -> bool:
    text = stderr.lower()
    needles = (
        "unexpected argument",
        "unknown option",
        "unrecognized",
        "invalid option",
        "no such option",
        "unknown flag",
    )
    if not any(needle in text for needle in needles):
        return False
    token = flag.lower()
    return token in text or token.lstrip("-") in text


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


def _grok_command(prompt: str, model: Optional[str], *, use_schema: bool) -> list[str]:
    cmd = [
        "grok",
        "-p", prompt,
        "--output-format", "json",
        "--verbatim",
        "--no-plan",
        "--no-subagents",
        "--no-memory",
        "--disable-web-search",
    ]
    if use_schema:
        cmd += ["--json-schema", json.dumps(VERDICT_SCHEMA)]
    if model:
        cmd += ["-m", model]
    return cmd


def _invoke_grok(prompt: str, model: Optional[str], timeout: int) -> dict:
    global _GROK_JSON_SCHEMA_SUPPORTED
    use_schema = _GROK_JSON_SCHEMA_SUPPORTED is not False
    cmd = _grok_command(prompt, model, use_schema=use_schema)
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    if (
        result.returncode != 0
        and use_schema
        and _is_unknown_cli_flag_error(result.stderr, "--json-schema")
    ):
        _GROK_JSON_SCHEMA_SUPPORTED = False
        cmd = _grok_command(prompt, model, use_schema=False)
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    elif result.returncode == 0 and use_schema:
        _GROK_JSON_SCHEMA_SUPPORTED = True
    if result.returncode != 0:
        raise RuntimeError(f"grok failed: {result.stderr.strip()[:300]}")
    return _verdict_from_cli_output(result.stdout)


def classify_with_grok(prompt: str, model: Optional[str] = None,
                       timeout: int = 120) -> TopicVerdict:
    started = time.time()
    last_error: Optional[BaseException] = None
    prompt_to_use = prompt
    for attempt in range(2):
        try:
            data = _invoke_grok(prompt_to_use, model=model, timeout=timeout)
            return TopicVerdict(
                decision=data["decision"],
                confidence=data["confidence"],
                reason=data["reason"],
                backend="grok",
                model=model or "default",
                latency_s=round(time.time() - started, 2),
            )
        except subprocess.TimeoutExpired as exc:
            last_error = exc
            sys.stderr.write(f"WARN: grok timed out (attempt {attempt + 1})\n")
        except ValueError as exc:
            last_error = exc
            sys.stderr.write(
                f"WARN: grok returned invalid JSON (attempt {attempt + 1}): {exc}\n"
            )
        if attempt == 0:
            prompt_to_use = f"{prompt.rstrip()}\n\n{_JSON_ONLY_REMINDER}"
    if isinstance(last_error, subprocess.TimeoutExpired):
        raise RuntimeError(f"grok timed out after {timeout}s") from last_error
    raise RuntimeError(f"grok returned invalid JSON: {last_error}") from last_error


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
