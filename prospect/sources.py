"""Source registry and generic RSS ingestion."""

from __future__ import annotations

import time
import urllib.request
from dataclasses import dataclass
from datetime import date
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Iterator, Optional

from ruamel.yaml import YAML

from prospect.schema import JobPosting


@dataclass
class SourceConfig:
    id: str
    type: str
    url: str
    name: str = ""
    default_country: str = "US"
    default_institution_kind: str = "unknown"


def _yaml() -> YAML:
    y = YAML()
    y.default_flow_style = False
    return y


def load_sources(path: Path | str) -> list[SourceConfig]:
    data = _yaml().load(Path(path).expanduser().read_text(encoding="utf-8")) or {}
    sources = []
    for raw in data.get("sources") or []:
        sources.append(SourceConfig(
            id=raw["id"],
            type=raw.get("type", "rss"),
            url=raw["url"],
            name=raw.get("name") or raw["id"],
            default_country=raw.get("default_country") or "US",
            default_institution_kind=raw.get("default_institution_kind") or "unknown",
        ))
    return sources


def _entry_date(entry, key: str) -> Optional[date]:
    parsed = entry.get(f"{key}_parsed")
    if parsed:
        return date.fromtimestamp(time.mktime(parsed))
    raw = entry.get(key)
    if raw:
        try:
            return parsedate_to_datetime(raw).date()
        except (TypeError, ValueError):
            return None
    return None


def _guess_institution(entry) -> str:
    for key in ("author", "publisher"):
        if entry.get(key):
            return entry[key]
    tags = entry.get("tags") or []
    if tags:
        term = tags[0].get("term") if isinstance(tags[0], dict) else None
        if term:
            return term
    return "Unknown Institution"


def entry_to_job(entry, source: SourceConfig) -> JobPosting:
    summary = entry.get("summary") or entry.get("description") or ""
    return JobPosting(
        job_id="Candidate",
        title=entry.get("title") or "(untitled job)",
        institution=_guess_institution(entry),
        country=source.default_country,
        location="",
        institution_kind=source.default_institution_kind,
        url=entry.get("link"),
        source=source.id,
        external_id=entry.get("id") or entry.get("guid") or entry.get("link"),
        posted_at=_entry_date(entry, "published") or _entry_date(entry, "updated"),
        description=summary,
        source_fetched_at=date.today(),
    )


def poll_rss(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    import feedparser

    req = urllib.request.Request(
        source.url,
        headers={"User-Agent": "prospect/0.1 academic job tracker"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        body = response.read()
    parsed = feedparser.parse(body)
    for entry in parsed.entries:
        yield entry_to_job(entry, source)
