"""Deterministic eligibility screening for academic job postings."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from prospect.schema import JobPosting


@dataclass
class EligibilityVerdict:
    decision: str  # keep | maybe | skip
    confidence: str  # high | medium | low
    reasons: list[str]
    flags: list[str]

    def to_dict(self) -> dict:
        return asdict(self)


US_ALLOWED_INSTITUTION_KINDS = {"r1", "slac"}
UNKNOWN_INSTITUTION_KINDS = {"", "unknown", None}

TOKYO_METRO_TERMS = {
    "tokyo", "tokyo-to", "bunkyo", "kashiwa", "mitaka",
    "kanagawa", "yokohama", "kawasaki", "saitama", "chiba",
    "東京", "東京都", "文京", "三鷹", "柏",
    "神奈川", "横浜", "川崎", "埼玉", "千葉",
}

TEACHING_ONLY_TERMS = {
    "lecturer", "instructor", "teaching professor", "teaching assistant professor",
    "teaching faculty", "teaching-track", "teaching track", "professor of practice",
    "clinical professor", "常勤講師", "非常勤講師", "講師",
}

AFFILIATE_TERMS = {
    "adjunct", "affiliate", "affiliated", "joint appointment",
    "joint-appointment", "cross appointment", "cross-appointment", "visiting",
    "客員", "非常勤", "兼任",
}

POSTDOC_TERMS = {"postdoc", "postdoctoral", "post-doctoral", "post doctoral"}
TRAINEE_TERMS = {
    "graduate research assistantship", "graduate assistantship",
    "graduate student", "phd position", "ph.d. position", "phd student",
    "ph.d. student", "phd studentship", "ph.d. studentship", "studentship",
    "intern", "internship",
}


def _blob(*parts: str | None) -> str:
    return " ".join(p for p in parts if p).casefold()


def _has_any(text: str, terms: set[str]) -> bool:
    return any(term.casefold() in text for term in terms)


def _has_assistant_signal(text: str) -> bool:
    return (
        "assistant professor" in text
        or "assistant/associate" in text
        or "assistant, associate" in text
        or "assistant or associate" in text
        or "助教" in text
    )


def _has_open_rank_signal(text: str) -> bool:
    return (
        "open rank" in text
        or "open-rank" in text
        or "all ranks" in text
        or "assistant/associate/full" in text
        or "assistant, associate, or full" in text
        or "assistant, associate or full" in text
    )


def _has_research_signal(text: str) -> bool:
    return (
        "research scientist" in text
        or "staff scientist" in text
        or "project scientist" in text
        or "research faculty" in text
        or "research professor" in text
        or "researcher" in text
        or "研究員" in text
        or "主任研究員" in text
    )


def _associate_or_full_only(text: str) -> bool:
    if _has_assistant_signal(text) or _has_open_rank_signal(text):
        return False
    if "准教授" in text and "助教" not in text:
        return True
    full_terms = {
        "associate professor", "full professor", "associate/full",
        "associate or full", "professor level", "教授",
    }
    return _has_any(text, full_terms)


def is_tokyo_metro(location: str) -> bool:
    loc = location.casefold()
    return any(term.casefold() in loc for term in TOKYO_METRO_TERMS)


def evaluate(job: JobPosting) -> EligibilityVerdict:
    reasons: list[str] = []
    flags: list[str] = []
    position_text = _blob(job.title, job.rank, job.appointment_type)
    full_text = _blob(
        job.title, job.rank, job.appointment_type, job.department,
        job.location, job.description,
    )

    if job.country not in {"US", "JP"}:
        return EligibilityVerdict(
            "skip", "high", [f"country {job.country!r} is outside US/Japan"], ["country"]
        )
    reasons.append(f"{job.country} position")

    if _has_any(position_text, TEACHING_ONLY_TERMS):
        return EligibilityVerdict(
            "skip", "high", ["teaching-only title or appointment type"], ["teaching-only"]
        )

    if _has_any(full_text, POSTDOC_TERMS):
        return EligibilityVerdict(
            "skip", "high", ["postdoctoral role rather than faculty/research staff"], ["postdoc"]
        )

    if _has_any(position_text, TRAINEE_TERMS):
        return EligibilityVerdict(
            "skip", "high", ["student or internship role"], ["trainee-role"]
        )

    affiliate_like = _has_any(position_text, AFFILIATE_TERMS)
    if affiliate_like:
        if job.country == "JP" and is_tokyo_metro(job.location):
            reasons.append("affiliate/joint-style role allowed for Tokyo-metro Japan")
            flags.append("tokyo-affiliate-exception")
        else:
            return EligibilityVerdict(
                "skip",
                "high",
                ["affiliate/adjunct/joint-style role outside the Japan Tokyo-metro exception"],
                ["affiliate-exception-failed"],
            )

    if _associate_or_full_only(position_text):
        return EligibilityVerdict(
            "skip", "high", ["associate/full-only rank signal"], ["rank"]
        )

    rank_ok = (
        _has_assistant_signal(position_text)
        or _has_open_rank_signal(position_text)
        or _has_research_signal(position_text)
    )
    if not rank_ok:
        return EligibilityVerdict(
            "maybe",
            "medium",
            ["rank/research status is unclear from title metadata"],
            ["needs-rank-check"],
        )
    reasons.append("assistant/open-rank/research signal")

    if job.country == "US":
        kind = (job.institution_kind or "unknown").casefold()
        if kind in US_ALLOWED_INSTITUTION_KINDS:
            reasons.append(f"US institution classified as {kind.upper()}")
        elif kind in UNKNOWN_INSTITUTION_KINDS:
            return EligibilityVerdict(
                "maybe",
                "medium",
                reasons + ["US institution kind unknown; needs R1/SLAC check"],
                ["needs-institution-kind"],
            )
        else:
            return EligibilityVerdict(
                "skip",
                "high",
                [f"US institution kind {kind!r} is not R1/SLAC"],
                ["institution-kind"],
            )
    else:
        reasons.append("Japan institution gate passes without R1/SLAC filtering")

    return EligibilityVerdict("keep", "high", reasons, flags)


def screen_verdict(job: JobPosting) -> EligibilityVerdict:
    """Return the stored LLM screen verdict, falling back to deterministic rules."""
    if job.screen_fit:
        return EligibilityVerdict(
            job.screen_fit,
            job.screen_confidence or "medium",
            [job.screen_reason] if job.screen_reason else [],
            ["llm-screen"],
        )
    return evaluate(job)
