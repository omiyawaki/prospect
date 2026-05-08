"""Dataclasses and validation for Prospect job records."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional


COUNTRY_ENUM = frozenset({"US", "JP"})
STATUS_ENUM = frozenset({"new", "watch", "hidden", "applied", "archived"})
FIT_ENUM = frozenset({"keep", "maybe", "skip"})
CONFIDENCE_ENUM = frozenset({"high", "medium", "low"})
INSTITUTION_KIND_ENUM = frozenset({
    "r1", "slac", "r2", "rcu", "other", "unknown",
    "jp-university", "jp-research", "jp-other",
})


class ValidationError(ValueError):
    pass


@dataclass
class JobPosting:
    job_id: str
    title: str
    institution: str
    country: str
    location: str = ""
    department: Optional[str] = None
    rank: Optional[str] = None
    appointment_type: Optional[str] = None
    institution_kind: Optional[str] = None
    url: Optional[str] = None
    source: Optional[str] = None
    external_id: Optional[str] = None
    posted_at: Optional[date] = None
    deadline: Optional[date] = None
    description: Optional[str] = None
    topics: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    status: str = "new"
    screen_fit: Optional[str] = None
    screen_confidence: Optional[str] = None
    screen_reason: Optional[str] = None
    topic_fit: Optional[str] = None
    topic_confidence: Optional[str] = None
    topic_reason: Optional[str] = None
    added_at: Optional[date] = None
    modified_at: Optional[date] = None
    notes: Optional[str] = None
    source_fetched_at: Optional[date] = None


def validate(job: JobPosting) -> None:
    from prospect.keys import is_valid as job_id_is_valid

    if not job_id_is_valid(job.job_id):
        raise ValidationError(f"invalid job_id: {job.job_id!r}")
    if not job.title.strip():
        raise ValidationError("title is required")
    if not job.institution.strip():
        raise ValidationError("institution is required")
    if job.country not in COUNTRY_ENUM:
        raise ValidationError(f"country must be one of {sorted(COUNTRY_ENUM)}")
    if job.status not in STATUS_ENUM:
        raise ValidationError(f"status must be one of {sorted(STATUS_ENUM)}")
    if job.institution_kind and job.institution_kind not in INSTITUTION_KIND_ENUM:
        raise ValidationError(
            f"institution_kind must be one of {sorted(INSTITUTION_KIND_ENUM)}"
        )
    if job.screen_fit and job.screen_fit not in FIT_ENUM:
        raise ValidationError("screen_fit must be keep, maybe, or skip")
    if job.screen_confidence and job.screen_confidence not in CONFIDENCE_ENUM:
        raise ValidationError("screen_confidence must be high, medium, or low")
    if job.topic_fit and job.topic_fit not in FIT_ENUM:
        raise ValidationError("topic_fit must be keep, maybe, or skip")
    if job.topic_confidence and job.topic_confidence not in CONFIDENCE_ENUM:
        raise ValidationError("topic_confidence must be high, medium, or low")
