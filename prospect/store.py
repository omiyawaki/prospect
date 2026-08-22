"""YAML read/write for Prospect records."""

from __future__ import annotations

import io
import time
from datetime import date
from pathlib import Path
from typing import Iterable, Iterator, Optional

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import LiteralScalarString

from prospect.schema import JobPosting, validate


CANONICAL_ORDER = [
    "job_id", "title", "institution", "country", "location", "department",
    "rank", "appointment_type", "institution_kind", "url", "source",
    "external_id", "posted_at", "deadline", "description", "topics", "tags",
    "status", "screen_fit", "screen_confidence", "screen_reason",
    "topic_fit", "topic_confidence", "topic_reason",
    "added_at", "modified_at", "notes", "source_fetched_at",
]


def _yaml() -> YAML:
    y = YAML()
    y.default_flow_style = False
    y.allow_unicode = True
    y.indent(mapping=2, sequence=4, offset=2)
    y.width = 4096
    y.representer.ignore_aliases = lambda *_: True
    return y


def _multiline(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    if "\n" in value:
        return LiteralScalarString(value)
    return value


def _date(value):
    if isinstance(value, str) and value:
        return date.fromisoformat(value)
    return value


def _job_to_map(job: JobPosting) -> CommentedMap:
    m = CommentedMap()
    for key in CANONICAL_ORDER:
        value = getattr(job, key)
        if key in {"description", "notes", "screen_reason", "topic_reason"}:
            value = _multiline(value)
        if key in {"topics", "tags"}:
            if value:
                seq = CommentedSeq(value)
                seq.fa.set_flow_style()
                m[key] = seq
            continue
        if value is None:
            continue
        if value == "" and key not in {"location"}:
            continue
        if key == "status" and value == "new":
            m[key] = value
            continue
        m[key] = value
    return m


def _job_from_dict(d: dict) -> JobPosting:
    return JobPosting(
        job_id=d["job_id"],
        title=d["title"],
        institution=d["institution"],
        country=d["country"],
        location=d.get("location") or "",
        department=d.get("department"),
        rank=d.get("rank"),
        appointment_type=d.get("appointment_type"),
        institution_kind=d.get("institution_kind"),
        url=d.get("url"),
        source=d.get("source"),
        external_id=d.get("external_id"),
        posted_at=_date(d.get("posted_at")),
        deadline=_date(d.get("deadline")),
        description=d.get("description"),
        topics=list(d.get("topics") or []),
        tags=list(d.get("tags") or []),
        status=d.get("status") or "new",
        screen_fit=d.get("screen_fit"),
        screen_confidence=d.get("screen_confidence"),
        screen_reason=d.get("screen_reason"),
        topic_fit=d.get("topic_fit"),
        topic_confidence=d.get("topic_confidence"),
        topic_reason=d.get("topic_reason"),
        added_at=_date(d.get("added_at")),
        modified_at=_date(d.get("modified_at")),
        notes=d.get("notes"),
        source_fetched_at=_date(d.get("source_fetched_at")),
    )


def dumps(job: JobPosting) -> str:
    validate(job)
    buf = io.StringIO()
    _yaml().dump(_job_to_map(job), buf)
    return buf.getvalue()


def loads(text: str) -> JobPosting:
    data = _yaml().load(text) or {}
    job = _job_from_dict(dict(data))
    validate(job)
    return job


def _date_desc_key(value: Optional[date]) -> int:
    return -(value.toordinal() if value else date.min.toordinal())


def recently_added_first(jobs: Iterable[JobPosting]) -> list[JobPosting]:
    return sorted(
        jobs,
        key=lambda job: (
            job.added_at is None,
            _date_desc_key(job.added_at),
            job.institution.casefold(),
            job.title.casefold(),
            job.job_id.casefold(),
        ),
    )


class Library:
    def __init__(self, root: Path | str):
        self.root = Path(root).expanduser()
        self.jobs_dir = self.root / "jobs"

    def ensure_dirs(self) -> None:
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

    def path_for(self, job_id: str) -> Path:
        return self.jobs_dir / f"{job_id}.yaml"

    def exists(self, job_id: str) -> bool:
        return self.path_for(job_id).is_file()

    def load(self, job_id: str) -> JobPosting:
        path = self.path_for(job_id)
        job = self._load_with_retry(path)
        if job is None:
            raise FileNotFoundError(f"Job file not found or unreadable: {path}")
        return job

    def save(self, job: JobPosting, *, today: Optional[date] = None) -> None:
        self.ensure_dirs()
        job.modified_at = today or date.today()
        if job.added_at is None:
            job.added_at = job.modified_at
        self.path_for(job.job_id).write_text(dumps(job), encoding="utf-8")

    def delete(self, job_id: str) -> None:
        self.path_for(job_id).unlink()

    def iter_jobs(self) -> Iterator[JobPosting]:
        if not self.jobs_dir.is_dir():
            return
        for path in sorted(self.jobs_dir.glob("*.yaml")):
            job = self._load_with_retry(path)
            if job is not None:
                yield job

    def _load_with_retry(self, path: Path, max_retries: int = 3, delay: float = 0.05) -> Optional[JobPosting]:
        """Load a job from a YAML file with retry logic for concurrent access.
        
        Returns None if the file cannot be read after retries (e.g., deleted during iteration).
        Logs warnings for skipped files to aid debugging.
        """
        import sys
        
        for attempt in range(max_retries):
            try:
                text = path.read_text(encoding="utf-8")
                return loads(text)
            except OSError as e:
                # errno 11 is EAGAIN/EWOULDBLOCK (common on macOS for file locks)
                # errno 35 is EDEADLK on some systems
                # errno 5 is EIO (I/O error, can occur during concurrent writes)
                if e.errno in (5, 11, 35) and attempt < max_retries - 1:
                    time.sleep(delay * (attempt + 1))
                    continue
                # File might have been deleted during iteration
                if e.errno == 2 and not path.exists():
                    return None
                # After all retries, skip the file and log a warning
                if e.errno in (5, 11, 35):
                    print(
                        f"Warning: Skipping {path.name} after {max_retries} retries "
                        f"(OSError {e.errno}: {e.strerror})",
                        file=sys.stderr,
                    )
                    return None
                # For other errors, re-raise
                raise
            except Exception:
                # Unexpected errors should still propagate
                raise
        return None
