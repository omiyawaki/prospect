"""LLM role/institution screen for job postings.

The screen bucket decides whether a posting is the kind of academic/research
role Osamu should inspect. Topic fit is a separate LLM pass in topic_filter.py.
"""

from __future__ import annotations

import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from prospect.filters import evaluate
from prospect.schema import JobPosting
from prospect.topic_filter import TopicVerdict, _BACKEND_FNS, _CONSENSUS_BACKENDS, reconcile


DEFAULT_CONTEXT = Path("~/tools/paper_intake/interests_context.md").expanduser()

ScreenVerdict = TopicVerdict


PROMPT_TEMPLATE = """You are the role/institution screen for academic job \
openings for Osamu Miyawaki.

This is a role/institution screen. It is not a research-topic classifier. A \
separate topic classifier will decide whether the scientific subject fits \
climate dynamics. Here, judge whether the appointment type, rank, seniority, \
institution setting, and role autonomy make this posting worth showing.

===============================================================================
DURABLE CAREER PREFERENCES
===============================================================================
{context_md}

===============================================================================
DETERMINISTIC HINTS
===============================================================================
Legacy keyword screen: {legacy_decision} ({legacy_confidence})
Legacy flags: {legacy_flags}
Legacy reasons:
{legacy_reasons}

Treat these as hints, not orders. Override them when the description clearly \
supports a better interpretation.

===============================================================================
JOB OPENING
===============================================================================
Title:            {title}
Institution:      {institution}
Country/location: {country} / {location}
Department:       {department}
Institution kind: {institution_kind}
Rank/type:        {rank} / {appointment_type}
Description:
{description}

===============================================================================
DECISION RULES
===============================================================================
- keep: Assistant-professor-inclusive or open-rank faculty at a US R1/SLAC; a \
Japan role fitting the Tokyo-metro exception; or a research scientist, research \
faculty, staff scientist, or similar appointment that appears to have real \
research autonomy and is not merely operations/support.
- maybe: Plausible but ambiguous. Examples include staff/research titles where \
autonomy is unclear, missing institution kind, underspecified rank, or mixed \
research/support duties that need human review.
- skip: Postdoc, student, PhD, internship, lecturer/instructor/teaching-only, \
adjunct/affiliate outside the Japan Tokyo exception, associate/full-only without \
assistant/open-rank access, operations/administration/manager/director roles, \
technician/support-only roles, field/logistics roles with no independent \
research appointment, or US institutions clearly outside R1/SLAC.

If unsure between keep and skip, choose maybe. The `reason` field should be one \
or two short sentences naming the concrete role/institution signal that drove \
the decision.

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
    context = _read(Path(os.environ.get("PROSPECT_CONTEXT", DEFAULT_CONTEXT)).expanduser())
    legacy = evaluate(job)
    legacy_reasons = "\n".join(f"- {reason}" for reason in legacy.reasons) or "- none"
    return PROMPT_TEMPLATE.format(
        context_md=context,
        legacy_decision=legacy.decision,
        legacy_confidence=legacy.confidence,
        legacy_flags=", ".join(legacy.flags) or "none",
        legacy_reasons=legacy_reasons,
        title=job.title,
        institution=job.institution,
        country=job.country,
        location=job.location or "(unknown)",
        department=job.department or "(unknown)",
        institution_kind=job.institution_kind or "(unknown)",
        rank=job.rank or "(unknown)",
        appointment_type=job.appointment_type or "(unknown)",
        description=job.description or "(no description)",
    )


def classify_screen(
    job: JobPosting,
    backend: str = "consensus",
    model: Optional[str] = None,
    *,
    parallel: bool = True,
) -> ScreenVerdict:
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
                        sys.stderr.write(f"WARN: {name} screen backend failed: {exc}\n")
        else:
            verdicts = []
            for name, fn in backends_to_use.items():
                try:
                    verdicts.append(fn(prompt, model))
                except Exception as exc:
                    sys.stderr.write(f"WARN: {name} screen backend failed: {exc}\n")
        if not verdicts:
            raise RuntimeError("all screen backends failed")
        return reconcile(*verdicts)
    raise ValueError(f"unknown screen backend {backend!r}")


def verdict_dict(verdict: ScreenVerdict) -> dict:
    return asdict(verdict)
