"""Source registry and RSS ingestion."""

from __future__ import annotations

import re
import time
import urllib.request
from dataclasses import dataclass
from datetime import date
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
from typing import Iterable, Iterator, Optional

from ruamel.yaml import YAML

from prospect.schema import JobPosting


US_STATE_NAMES = frozenset({
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
    "connecticut", "delaware", "florida", "georgia", "hawaii", "idaho",
    "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana",
    "maine", "maryland", "massachusetts", "michigan", "minnesota",
    "mississippi", "missouri", "montana", "nebraska", "nevada",
    "new hampshire", "new jersey", "new mexico", "new york",
    "north carolina", "north dakota", "ohio", "oklahoma", "oregon",
    "pennsylvania", "rhode island", "south carolina", "south dakota",
    "tennessee", "texas", "utah", "vermont", "virginia", "washington",
    "west virginia", "wisconsin", "wyoming", "district of columbia",
})
US_STATE_ABBREVIATIONS = frozenset({
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI",
    "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI",
    "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC",
    "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT",
    "VT", "VA", "WA", "WV", "WI", "WY", "DC",
})
CANADIAN_PROVINCE_NAMES = frozenset({
    "alberta", "british columbia", "manitoba", "new brunswick",
    "newfoundland and labrador", "nova scotia", "ontario",
    "prince edward island", "quebec", "saskatchewan",
})
CANADIAN_PROVINCE_ABBREVIATIONS = frozenset({
    "AB", "BC", "MB", "NB", "NL", "NS", "ON", "PE", "QC", "SK",
})


@dataclass
class SourceConfig:
    id: str
    type: str
    url: str
    parser: str = "generic"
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
            parser=raw.get("parser") or "generic",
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


def _entry_summary(entry) -> str:
    return entry.get("summary") or entry.get("description") or ""


def _strip_html(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _first_bold_text(raw: str) -> str:
    match = re.search(r"<b[^>]*>(.*?)</b>", raw, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    return _strip_html(match.group(1))


def _plain_text_lines(raw: str) -> list[str]:
    text = re.sub(r"<[^>]+>", "\n", raw)
    return [
        re.sub(r"\s+", " ", unescape(line)).strip()
        for line in text.splitlines()
        if line.strip()
    ]


def _has_us_state(raw: str) -> bool:
    chunks = [chunk.strip() for chunk in re.split(r"[,()]", raw) if chunk.strip()]
    if _has_canadian_marker(raw, chunks):
        return False
    for chunk in chunks:
        if chunk.lower() in US_STATE_NAMES:
            return True
        if chunk.upper() in US_STATE_ABBREVIATIONS:
            return True
    return False


def _has_canadian_marker(raw: str, chunks: Optional[list[str]] = None) -> bool:
    chunks = chunks or [chunk.strip() for chunk in re.split(r"[,()]", raw) if chunk.strip()]
    has_province = any(
        chunk.lower() in CANADIAN_PROVINCE_NAMES
        or chunk.upper() in CANADIAN_PROVINCE_ABBREVIATIONS
        for chunk in chunks
    )
    has_full_us_state = any(chunk.lower() in US_STATE_NAMES for chunk in chunks)
    return bool(
        re.search(r"\bcanada\b", raw, flags=re.IGNORECASE)
        or re.search(r"\(CA\)", raw)
        or (has_province and not has_full_us_state)
    )


def _country_code_from_text(raw: str) -> Optional[str]:
    for chunk in reversed([p.strip() for p in re.split(r"[,|;/]", raw) if p.strip()]):
        normalized = re.sub(r"[^a-z]", "", chunk.lower())
        if normalized in {"unitedstates", "usa", "us"}:
            return "US"
        if normalized in {"japan", "jp"}:
            return "JP"
    if _has_us_state(raw):
        return "US"
    if re.search(r"\b(united states|u\.s\.a\.|u\.s\.|usa|us)\b", raw, flags=re.IGNORECASE):
        return "US"
    if re.search(r"\b(japan|jp)\b", raw, flags=re.IGNORECASE):
        return "JP"
    return None


def _job_from_entry(
    entry,
    source: SourceConfig,
    *,
    title: Optional[str] = None,
    institution: Optional[str] = None,
    country: Optional[str] = None,
    location: str = "",
    appointment_type: Optional[str] = None,
) -> JobPosting:
    summary = _entry_summary(entry)
    return JobPosting(
        job_id="Candidate",
        title=title or entry.get("title") or "(untitled job)",
        institution=institution or _guess_institution(entry),
        country=country or source.default_country,
        location=location,
        appointment_type=appointment_type,
        institution_kind=source.default_institution_kind,
        url=entry.get("link"),
        source=source.id,
        external_id=entry.get("id") or entry.get("guid") or entry.get("link"),
        posted_at=_entry_date(entry, "published") or _entry_date(entry, "updated"),
        description=summary,
        source_fetched_at=date.today(),
    )


def _generic_entry_to_job(entry, source: SourceConfig) -> JobPosting:
    return _job_from_entry(entry, source)


def _agu_madgex_entry_to_job(entry, source: SourceConfig) -> Optional[JobPosting]:
    raw_title = entry.get("title") or "(untitled job)"
    institution = None
    title = raw_title
    if ":" in raw_title:
        maybe_institution, maybe_title = raw_title.split(":", 1)
        if maybe_institution.strip() and maybe_title.strip():
            institution = maybe_institution.strip()
            title = maybe_title.strip()

    lines = _plain_text_lines(_entry_summary(entry))
    location = lines[-1] if lines else ""
    country = (
        _country_code_from_text(location)
        or _country_code_from_text(raw_title)
        or _country_code_from_text(_entry_summary(entry))
    )
    if not country:
        return None

    return _job_from_entry(
        entry,
        source,
        title=title,
        institution=institution,
        country=country,
        location=location,
    )


def _egu_entry_to_job(entry, source: SourceConfig) -> Optional[JobPosting]:
    raw_title = entry.get("title") or "(untitled job)"
    parts = [part.strip() for part in raw_title.split("|")]
    title = parts[0] or raw_title
    appointment_type = parts[2] if len(parts) > 2 and parts[2] else None
    summary = _entry_summary(entry)
    bold_text = _first_bold_text(summary)
    country = _country_code_from_text(parts[1] if len(parts) > 1 else "")
    if not country:
        country = _country_code_from_text(bold_text)
    if not country:
        return None

    institution = None
    location = ""
    if bold_text:
        location_parts = [part.strip() for part in bold_text.split(",") if part.strip()]
        if location_parts:
            institution = location_parts[0]
            location = ", ".join(location_parts[1:])

    return _job_from_entry(
        entry,
        source,
        title=title,
        institution=institution,
        country=country,
        location=location,
        appointment_type=appointment_type,
    )


def _rmets_entry_to_job(entry, source: SourceConfig) -> Optional[JobPosting]:
    raw_title = entry.get("title") or "(untitled job)"
    location = ""
    title_base = raw_title
    location_match = re.search(r"\(([^()]*)\)\s*$", raw_title)
    if location_match:
        location = location_match.group(1).strip()
        title_base = raw_title[:location_match.start()].strip()

    country = _country_code_from_text(location)
    if not country:
        return None

    title = title_base
    institution = None
    if " at " in title_base:
        title, institution = [part.strip() for part in title_base.rsplit(" at ", 1)]

    return _job_from_entry(
        entry,
        source,
        title=title,
        institution=institution,
        country=country,
        location=location,
    )


def entry_to_job(entry, source: SourceConfig) -> Optional[JobPosting]:
    if source.parser == "generic":
        return _generic_entry_to_job(entry, source)
    if source.parser == "agu_madgex":
        return _agu_madgex_entry_to_job(entry, source)
    if source.parser == "egu":
        return _egu_entry_to_job(entry, source)
    if source.parser == "rmets":
        return _rmets_entry_to_job(entry, source)
    raise ValueError(f"unknown source parser {source.parser!r}: {source.id}")


def poll_entries(entries: Iterable, source: SourceConfig) -> Iterator[JobPosting]:
    for entry in entries:
        job = entry_to_job(entry, source)
        if job is not None:
            yield job


def poll_rss(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    import feedparser

    req = urllib.request.Request(
        source.url,
        headers={"User-Agent": "prospect/0.1 academic job tracker"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        body = response.read()
    parsed = feedparser.parse(body)
    yield from poll_entries(parsed.entries, source)
