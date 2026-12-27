"""Source registry and job-board ingestion."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable, Iterator, Optional

from ruamel.yaml import YAML

from prospect.institutions import categories_for_job, enrich_job
from prospect.rate_limit import RateLimitedError, get_limiter, host_group_for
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
    default_institution: str = ""
    default_location: str = ""
    default_department: str = ""
    include_patterns: list[str] = field(default_factory=list)
    exclude_patterns: list[str] = field(default_factory=list)
    search_text: str = ""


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
            default_institution=raw.get("default_institution") or "",
            default_location=raw.get("default_location") or "",
            default_department=raw.get("default_department") or "",
            include_patterns=list(raw.get("include_patterns") or []),
            exclude_patterns=list(raw.get("exclude_patterns") or []),
            search_text=raw.get("search_text") or "",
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


def _clean_text(raw: str) -> str:
    return re.sub(r"\s+", " ", unescape(raw)).strip()


def _iso_date(raw: str | None) -> Optional[date]:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
        except ValueError:
            return None


def _slash_date(raw: str | None) -> Optional[date]:
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), "%Y/%m/%d").date()
    except ValueError:
        return None


def _month_day_year_date(raw: str | None) -> Optional[date]:
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), "%m/%d/%Y").date()
    except ValueError:
        return None


def _pageup_date(raw: str | None) -> Optional[date]:
    if not raw:
        return None
    text = _clean_text(raw).replace(",", "")
    for fmt in ("%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return _iso_date(text)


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


def _institution_atom_entry_to_job(entry, source: SourceConfig) -> Optional[JobPosting]:
    job = _job_from_entry(
        entry,
        source,
        institution=source.default_institution or None,
        country=source.default_country,
        location=source.default_location,
    )
    summary_values = (
        job.title,
        job.institution,
        job.location,
        job.department,
        job.url,
    )
    if not source.include_patterns:
        return job if _source_allows(source, *summary_values, job.description) else None
    if _source_allows(source, *summary_values):
        return job
    if not _WORKDAY_DETAIL_MATCH_TITLE_RE.search(job.title):
        return None
    return job if _source_allows(source, *summary_values, job.description) else None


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
    if source.parser == "institution_atom":
        return _institution_atom_entry_to_job(entry, source)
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
            yield enrich_job(job)


def _fetch_text(url: str, *, timeout: float = 30.0) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 prospect/0.1 academic job tracker"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        body = response.read()
        charset = response.headers.get_content_charset() or "utf-8"
    return body.decode(charset, errors="replace")


def _source_allows(source: SourceConfig, *values: object) -> bool:
    haystack = "\n".join(str(value or "") for value in values)
    if source.include_patterns and not any(
        re.search(pattern, haystack, flags=re.IGNORECASE)
        for pattern in source.include_patterns
    ):
        return False
    return not any(
        re.search(pattern, haystack, flags=re.IGNORECASE)
        for pattern in source.exclude_patterns
    )


_WORKDAY_DETAIL_MATCH_TITLE_RE = re.compile(
    r"\b(?:"
    r"professor|faculty|lecturer|instructor|postdoc(?:toral)?|fellow|"
    r"scientist|scholar|research\s+"
    r"(?:scientist|associate|assistant|engineer|fellow|specialist|professor|scholar)"
    r")\b",
    flags=re.IGNORECASE,
)


def _workday_source_allows(source: SourceConfig, job: JobPosting) -> bool:
    summary_values = (
        job.title,
        job.institution,
        job.location,
        job.department,
        job.url,
    )
    if not source.include_patterns:
        return _source_allows(source, *summary_values, job.description)
    if _source_allows(source, *summary_values):
        return True
    if not _WORKDAY_DETAIL_MATCH_TITLE_RE.search(job.title):
        return False
    return _source_allows(source, *summary_values, job.description)


def _country_from_jobposting_detail(detail: dict, source: SourceConfig) -> str:
    address = _address_from_jobposting(detail)
    country = address.get("addressCountry") if isinstance(address.get("addressCountry"), str) else ""
    if country in {"US", "JP"}:
        return country
    if country.upper() in {"US", "JP"}:
        return country.upper()
    descriptor = detail.get("country")
    if isinstance(descriptor, dict):
        alpha2 = descriptor.get("alpha2Code")
        if isinstance(alpha2, str) and alpha2.upper() in {"US", "JP"}:
            return alpha2.upper()
        raw = descriptor.get("descriptor")
        if isinstance(raw, str):
            guessed = _country_code_from_text(raw)
            if guessed:
                return guessed
    return source.default_country


def _hiring_organization(detail: dict, source: SourceConfig) -> str:
    hiring = detail.get("hiringOrganization")
    if isinstance(hiring, dict):
        name = hiring.get("name")
        if isinstance(name, str) and name.strip():
            return _clean_text(name)
    if isinstance(hiring, str) and hiring.strip():
        return _clean_text(hiring)
    return source.default_institution or source.name or source.id


def _jobposting_location(detail: dict, source: SourceConfig) -> str:
    address = _address_from_jobposting(detail)
    parts = [
        address.get("addressLocality"),
        address.get("addressRegion"),
        address.get("addressCountry"),
    ]
    location = ", ".join(str(part) for part in parts if isinstance(part, str) and part.strip())
    return location or source.default_location


def _job_from_jobposting_json_ld(
    public_url: str,
    source: SourceConfig,
    detail: dict,
) -> JobPosting:
    title = detail.get("title") if isinstance(detail.get("title"), str) else ""
    description = detail.get("description") if isinstance(detail.get("description"), str) else ""
    identifier = detail.get("identifier")
    external_id = None
    if isinstance(identifier, dict) and identifier.get("value"):
        external_id = str(identifier["value"])
    elif isinstance(identifier, str) and identifier.strip():
        external_id = identifier.strip()

    return JobPosting(
        job_id="Candidate",
        title=_clean_text(title) or _pageup_title_from_url(public_url),
        institution=_hiring_organization(detail, source),
        country=_country_from_jobposting_detail(detail, source),
        location=_jobposting_location(detail, source),
        department=source.default_department or None,
        appointment_type=_employment_type_label(detail.get("employmentType")),
        institution_kind=source.default_institution_kind,
        url=public_url,
        source=source.id,
        external_id=external_id or _pageup_external_id(public_url),
        posted_at=_iso_date(detail.get("datePosted") if isinstance(detail.get("datePosted"), str) else None),
        deadline=_iso_date(detail.get("validThrough") if isinstance(detail.get("validThrough"), str) else None),
        description=_strip_html(description) if description else None,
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
    yield from poll_entries(parsed.entries, source)


_PAGEUP_FIELD_CLASSES = {
    "job-search-results-title": "title",
    "job-search-results-category": "category",
    "job-search-results-department": "department",
    "job-search-results-employment-type": "employment_type",
    "job-search-results-location": "location",
    "job-search-results-dropdown_field_1": "grade",
}


class _PageUpSearchParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.rows: list[dict] = []
        self._row: Optional[dict] = None
        self._field: Optional[str] = None
        self._field_parts: list[str] = []
        self._li_parts: Optional[list[str]] = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        attrs_dict = {key: value or "" for key, value in attrs}
        if tag == "tr":
            self._row = {}
            return
        if self._row is None:
            return
        if tag == "td":
            classes = set(attrs_dict.get("class", "").split())
            for class_name, field in _PAGEUP_FIELD_CLASSES.items():
                if class_name in classes:
                    self._field = field
                    self._field_parts = []
                    break
            return
        if self._field == "title" and tag == "a":
            href = attrs_dict.get("href")
            if href:
                self._row["url"] = urllib.parse.urljoin(self.base_url, href)
        if self._field and tag == "li":
            self._li_parts = []

    def handle_data(self, data: str) -> None:
        if not self._field:
            return
        if self._li_parts is not None:
            self._li_parts.append(data)
        else:
            self._field_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._row is None:
            return
        if tag == "li" and self._field and self._li_parts is not None:
            self._add_field_value(self._field, _clean_text(" ".join(self._li_parts)))
            self._li_parts = None
            return
        if tag == "td" and self._field:
            values = self._row.get(self._field)
            if not values:
                self._add_field_value(self._field, _clean_text(" ".join(self._field_parts)))
            self._field = None
            self._field_parts = []
            self._li_parts = None
            return
        if tag == "tr":
            if self._row.get("title") and self._row.get("url"):
                self.rows.append(self._row)
            self._row = None
            self._field = None
            self._field_parts = []
            self._li_parts = None

    def _add_field_value(self, field: str, value: str) -> None:
        if not value:
            return
        self._row.setdefault(field, []).append(value)


class _PageUpListingParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.rows: list[dict[str, str]] = []
        self.next_url = ""
        self._in_results = False
        self._results_tag = ""
        self._row: Optional[dict[str, str]] = None
        self._last_row: Optional[dict[str, str]] = None
        self._in_link = False
        self._link_parts: list[str] = []
        self._in_location = False
        self._location_parts: list[str] = []
        self._in_closing = False
        self._closing_parts: list[str] = []
        self._in_summary = False
        self._summary_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        attrs_dict = {key: value or "" for key, value in attrs}
        classes = set(attrs_dict.get("class", "").split())
        if tag in {"tbody", "ul"} and attrs_dict.get("id") == "search-results-content":
            self._in_results = True
            self._results_tag = tag
            return
        if tag == "a" and "more-link" in classes and attrs_dict.get("href"):
            self.next_url = urllib.parse.urljoin(self.base_url, attrs_dict["href"])
            return
        if not self._in_results:
            return
        if self._results_tag == "ul" and tag == "li":
            self._row = {}
            return
        if tag == "tr" and "summary" in classes:
            self._in_summary = True
            self._summary_parts = []
            return
        if tag == "a" and "job-link" in classes and attrs_dict.get("href"):
            self._row = {"url": urllib.parse.urljoin(self.base_url, attrs_dict["href"])}
            self._in_link = True
            self._link_parts = []
            return
        if self._row is None:
            return
        if tag == "span" and "location" in classes:
            self._in_location = True
            self._location_parts = []
            return
        if tag == "td" and "closing-date" in classes:
            self._in_closing = True
            self._closing_parts = []
        if self._results_tag == "ul" and tag == "p":
            self._in_summary = True
            self._summary_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_link:
            self._link_parts.append(data)
        if self._in_location:
            self._location_parts.append(data)
        if self._in_closing:
            self._closing_parts.append(data)
        if self._in_summary:
            self._summary_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == self._results_tag and self._in_results:
            self._in_results = False
            self._results_tag = ""
            return
        if tag == "a" and self._in_link and self._row is not None:
            self._row["title"] = _clean_text(" ".join(self._link_parts))
            self._in_link = False
            self._link_parts = []
            return
        if tag == "span" and self._in_location and self._row is not None:
            self._row["location"] = _clean_text(" ".join(self._location_parts))
            self._in_location = False
            self._location_parts = []
            return
        if tag == "td" and self._in_closing and self._row is not None:
            self._row["closing_date"] = _clean_text(" ".join(self._closing_parts))
            self._in_closing = False
            self._closing_parts = []
            return
        if tag == "tr" and self._in_summary:
            summary = _clean_text(" ".join(self._summary_parts))
            if summary and self._last_row is not None:
                self._last_row["summary"] = summary
            self._in_summary = False
            self._summary_parts = []
            return
        if tag == "p" and self._results_tag == "ul" and self._in_summary and self._row is not None:
            summary = _clean_text(" ".join(self._summary_parts))
            if summary:
                self._row["summary"] = summary
            self._in_summary = False
            self._summary_parts = []
            return
        if tag == "li" and self._results_tag == "ul" and self._row is not None:
            if self._row.get("title") and self._row.get("url"):
                self.rows.append(self._row)
                self._last_row = self._row
            self._row = None
            self._in_link = False
            self._in_location = False
            self._in_closing = False
            self._in_summary = False
            self._link_parts = []
            self._location_parts = []
            self._closing_parts = []
            self._summary_parts = []
            return
        if tag == "tr" and self._row is not None:
            if self._row.get("title") and self._row.get("url"):
                self.rows.append(self._row)
                self._last_row = self._row
            self._row = None
            self._in_link = False
            self._in_location = False
            self._in_closing = False
            self._link_parts = []
            self._location_parts = []
            self._closing_parts = []


class _JSONLDParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.scripts: list[str] = []
        self._collecting = False
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if tag != "script":
            return
        attrs_dict = {key.lower(): (value or "") for key, value in attrs}
        if attrs_dict.get("type", "").lower() == "application/ld+json":
            self._collecting = True
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._collecting:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._collecting:
            self.scripts.append("".join(self._parts).strip())
            self._collecting = False
            self._parts = []


class _AcademicJobsOnlineParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.rows: list[dict[str, str]] = []
        self._institution = ""
        self._department = ""
        self._in_h3 = False
        self._h3_parts: list[str] = []
        self._in_li = False
        self._li_url = ""
        self._li_parts: list[str] = []
        self._in_title_span = False
        self._title_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        attrs_dict = {key: value or "" for key, value in attrs}
        classes = set(attrs_dict.get("class", "").split())
        if tag == "h3" and "x1" in classes:
            self._in_h3 = True
            self._h3_parts = []
            return
        if tag == "li" and self._institution:
            self._in_li = True
            self._li_url = ""
            self._li_parts = []
            self._title_parts = []
            self._in_title_span = False
            return
        if not self._in_li:
            return
        if tag == "a":
            href = attrs_dict.get("href", "")
            if re.search(r"/ajo/jobs/\d+$", href):
                self._li_url = urllib.parse.urljoin(self.base_url, href)
        if tag == "span" and re.fullmatch(r"j\d+", attrs_dict.get("id", "")):
            self._in_title_span = True

    def handle_data(self, data: str) -> None:
        if self._in_h3:
            self._h3_parts.append(data)
        if self._in_li:
            self._li_parts.append(data)
            if self._in_title_span:
                self._title_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "h3" and self._in_h3:
            header = _clean_text(" ".join(self._h3_parts))
            parts = [part.strip() for part in header.split(",", 1)]
            self._institution = parts[0] if parts else ""
            self._department = parts[1] if len(parts) > 1 else ""
            self._in_h3 = False
            self._h3_parts = []
            return
        if tag == "span" and self._in_title_span:
            self._in_title_span = False
            return
        if tag == "li" and self._in_li:
            title = _clean_text(" ".join(self._title_parts))
            if not title:
                title = re.sub(r"^\[[^\]]+\]\s*", "", _clean_text(" ".join(self._li_parts)))
                title = re.sub(r"\s+Apply\s*$", "", title).strip()
            if self._li_url and title:
                self.rows.append({
                    "institution": self._institution,
                    "department": self._department,
                    "title": title,
                    "url": self._li_url,
                })
            self._in_li = False
            self._li_url = ""
            self._li_parts = []
            self._title_parts = []
            self._in_title_span = False


class _OfficialLinksParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.links: list[tuple[str, str]] = []
        self._href = ""
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if tag != "a":
            return
        attrs_dict = {key: value or "" for key, value in attrs}
        href = attrs_dict.get("href", "").strip()
        if not href:
            return
        parsed = urllib.parse.urlparse(href)
        if parsed.scheme in {"mailto", "tel", "javascript"}:
            return
        if href.startswith("#"):
            return
        self._href = urllib.parse.urljoin(self.base_url, href)
        self._parts = []

    def handle_data(self, data: str) -> None:
        if self._href:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag != "a" or not self._href:
            return
        title = _clean_text(" ".join(self._parts))
        if not title:
            title = _pageup_title_from_url(self._href)
        if title:
            self.links.append((self._href, title))
        self._href = ""
        self._parts = []


class _PrincetonAcadHireParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.rows: list[dict[str, str]] = []
        self._row: Optional[dict[str, str]] = None
        self._in_title = False
        self._title_parts: list[str] = []
        self._in_description = False
        self._description_parts: list[str] = []
        self._div_depth = 0
        self._div_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        attrs_dict = {key: value or "" for key, value in attrs}
        classes = set(attrs_dict.get("class", "").split())
        if tag == "tr":
            self._row = {}
            return
        if self._row is None:
            return
        if tag == "span" and "jobTitle" in classes:
            self._in_title = True
            self._title_parts = []
            return
        if tag == "a" and attrs_dict.get("href") and "btn-primary" in classes:
            self._row["url"] = urllib.parse.urljoin(self.base_url, attrs_dict["href"])
            return
        if tag == "pre" and "listing-description" in classes:
            self._in_description = True
            self._description_parts = []
            return
        if tag == "div":
            self._div_depth += 1
            self._div_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
        if self._in_description:
            self._description_parts.append(data)
        if self._row is not None and self._div_depth:
            self._div_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._row is None:
            return
        if tag == "span" and self._in_title:
            self._row["title"] = _clean_text(" ".join(self._title_parts))
            self._in_title = False
            self._title_parts = []
            return
        if tag == "pre" and self._in_description:
            self._row["description"] = _clean_text(" ".join(self._description_parts))
            self._in_description = False
            self._description_parts = []
            return
        if tag == "div" and self._div_depth:
            text = _clean_text(" ".join(self._div_parts))
            if "|" in text and ("Listing Published" in text or "Posting Expires" in text):
                self._row["metadata"] = text
            self._div_depth -= 1
            self._div_parts = []
            return
        if tag == "tr":
            if self._row.get("title") and self._row.get("url"):
                self.rows.append(self._row)
            self._row = None
            self._in_title = False
            self._title_parts = []
            self._in_description = False
            self._description_parts = []
            self._div_depth = 0
            self._div_parts = []


class _ICIMSJobsParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.rows: list[dict[str, str]] = []
        self.next_url = ""
        self._row: Optional[dict[str, str]] = None
        self._field = ""
        self._field_parts: list[str] = []
        self._pending_label = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        attrs_dict = {key: value or "" for key, value in attrs}
        classes = set(attrs_dict.get("class", "").split())
        if tag == "link" and attrs_dict.get("rel") == "next" and attrs_dict.get("href"):
            self.next_url = urllib.parse.urljoin(self.base_url, attrs_dict["href"])
            return
        if tag == "li" and "iCIMS_JobCardItem" in classes:
            self._row = {}
            return
        if self._row is None:
            return
        if tag == "a" and attrs_dict.get("href") and not self._row.get("url"):
            self._row["url"] = urllib.parse.urljoin(self.base_url, attrs_dict["href"])
            return
        if tag == "h3":
            self._field = "title"
            self._field_parts = []
            return
        if tag == "div" and "description" in classes:
            self._field = "description"
            self._field_parts = []
            return
        if tag == "dt" and "iCIMS_JobHeaderField" in classes:
            self._field = "field_label"
            self._field_parts = []
            return
        if tag == "dd" and "iCIMS_JobHeaderData" in classes:
            self._field = "field_value"
            self._field_parts = []

    def handle_data(self, data: str) -> None:
        if self._field:
            self._field_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._row is None:
            return
        if tag == "h3" and self._field == "title":
            self._row["title"] = _clean_text(" ".join(self._field_parts))
            self._field = ""
            self._field_parts = []
            return
        if tag == "div" and self._field == "description":
            self._row["description"] = _clean_text(" ".join(self._field_parts))
            self._field = ""
            self._field_parts = []
            return
        if tag == "dt" and self._field == "field_label":
            self._pending_label = _clean_text(" ".join(self._field_parts))
            self._field = ""
            self._field_parts = []
            return
        if tag == "dd" and self._field == "field_value":
            value = _clean_text(" ".join(self._field_parts))
            label = self._pending_label.casefold()
            if label == "job number":
                self._row["external_id"] = value
            elif label == "department":
                self._row["department"] = value
            elif "location" in label:
                self._row["location"] = value
            elif label == "job type":
                self._row["appointment_type"] = value
            self._pending_label = ""
            self._field = ""
            self._field_parts = []
            return
        if tag == "li":
            if self._row.get("title") and self._row.get("url"):
                self.rows.append(self._row)
            self._row = None
            self._field = ""
            self._field_parts = []
            self._pending_label = ""


def _first(values: object) -> str:
    if isinstance(values, list) and values:
        return values[0]
    if isinstance(values, str):
        return values
    return ""


def _all(values: object) -> list[str]:
    return values if isinstance(values, list) else ([values] if isinstance(values, str) else [])


def _pageup_external_id(url: str) -> str:
    path = urllib.parse.urlparse(url).path.rstrip("/")
    return path.rsplit("/", 1)[-1] if path else url


def _pageup_title_from_url(url: str) -> str:
    slug = _pageup_external_id(url)
    slug = re.sub(r"-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", "", slug)
    marker = "-lamont-doherty-earth-observatory"
    if marker in slug:
        slug = slug.split(marker, 1)[0]
    return _clean_text(slug.replace("-", " ").title())


def _iter_json_ld_items(payload: object) -> Iterator[dict]:
    if isinstance(payload, dict):
        graph = payload.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                yield from _iter_json_ld_items(item)
        yield payload
    elif isinstance(payload, list):
        for item in payload:
            yield from _iter_json_ld_items(item)


def _is_jobposting_json_ld(item: dict) -> bool:
    raw_type = item.get("@type")
    if isinstance(raw_type, str):
        return raw_type == "JobPosting"
    if isinstance(raw_type, list):
        return "JobPosting" in raw_type
    return False


def _jobposting_json_ld(detail_html: str) -> Optional[dict]:
    parser = _JSONLDParser()
    parser.feed(detail_html)
    for script in parser.scripts:
        try:
            payload = json.loads(script)
        except json.JSONDecodeError:
            continue
        for item in _iter_json_ld_items(payload):
            if _is_jobposting_json_ld(item):
                return item
    return None


def _apply_columbia_pageup_detail(job: JobPosting, detail_html: str) -> JobPosting:
    detail = _jobposting_json_ld(detail_html)
    if not detail:
        return job
    description = detail.get("description")
    if isinstance(description, str):
        job.description = _strip_html(description)
    posted_at = _iso_date(detail.get("datePosted") if isinstance(detail.get("datePosted"), str) else None)
    if posted_at:
        job.posted_at = posted_at
    deadline = _iso_date(detail.get("validThrough") if isinstance(detail.get("validThrough"), str) else None)
    if deadline:
        job.deadline = deadline
    identifier = detail.get("identifier")
    if isinstance(identifier, dict) and identifier.get("value"):
        job.external_id = str(identifier["value"])
    return job


def _employment_type_label(raw: object) -> Optional[str]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    return raw.replace("_", " ").title()


def _address_from_jobposting(detail: dict) -> dict:
    locations = detail.get("jobLocation")
    location = None
    if isinstance(locations, list) and locations:
        location = locations[0]
    elif isinstance(locations, dict):
        location = locations
    if not isinstance(location, dict):
        return {}
    address = location.get("address")
    return address if isinstance(address, dict) else {}


def _columbia_pageup_job_from_detail(
    public_url: str,
    source: SourceConfig,
    detail_html: str,
) -> JobPosting:
    detail = _jobposting_json_ld(detail_html) or {}
    address = _address_from_jobposting(detail)
    country = address.get("addressCountry") if isinstance(address.get("addressCountry"), str) else ""
    country = country if country in {"US", "JP"} else source.default_country
    title = detail.get("title") if isinstance(detail.get("title"), str) else ""
    job = JobPosting(
        job_id="Candidate",
        title=title or _pageup_title_from_url(public_url),
        institution="Lamont-Doherty Earth Observatory at Columbia University",
        country=country,
        location=address.get("addressLocality") if isinstance(address.get("addressLocality"), str) else "",
        department="Lamont-Doherty Earth Observatory",
        appointment_type=_employment_type_label(detail.get("employmentType")),
        institution_kind=source.default_institution_kind,
        url=public_url,
        source=source.id,
        external_id=_pageup_external_id(public_url),
        source_fetched_at=date.today(),
    )
    return _apply_columbia_pageup_detail(job, detail_html)


def _fetch_url_for_source_host(source_url: str, public_url: str) -> str:
    source = urllib.parse.urlparse(source_url)
    public = urllib.parse.urlparse(public_url)
    if not source.scheme or not source.netloc or not public.scheme or not public.netloc:
        return public_url
    if public.netloc == source.netloc:
        return public_url
    return urllib.parse.urlunparse((
        source.scheme,
        source.netloc,
        public.path,
        public.params,
        public.query,
        public.fragment,
    ))


def parse_columbia_pageup_jobs(
    html: str,
    source: SourceConfig,
    *,
    detail_html_by_url: Optional[dict[str, str]] = None,
) -> Iterator[JobPosting]:
    parser = _PageUpSearchParser(source.url)
    parser.feed(html)
    for row in parser.rows:
        url = _first(row.get("url"))
        categories = _all(row.get("category"))
        grade = _first(row.get("grade"))
        tags = [*categories]
        if grade:
            tags.append(grade)
        job = JobPosting(
            job_id="Candidate",
            title=_first(row.get("title")) or "(untitled job)",
            institution="Lamont-Doherty Earth Observatory at Columbia University",
            country=source.default_country,
            location="; ".join(_all(row.get("location"))),
            department="; ".join(_all(row.get("department"))) or None,
            appointment_type="; ".join(_all(row.get("employment_type"))) or None,
            institution_kind=source.default_institution_kind,
            url=url,
            source=source.id,
            external_id=_pageup_external_id(url) if url else None,
            tags=tags,
            source_fetched_at=date.today(),
        )
        if detail_html_by_url and url in detail_html_by_url:
            _apply_columbia_pageup_detail(job, detail_html_by_url[url])
        yield enrich_job(job)


def _pageup_listing_job_from_row(row: dict[str, str], source: SourceConfig) -> JobPosting:
    return enrich_job(JobPosting(
        job_id="Candidate",
        title=row["title"],
        institution=source.default_institution or source.name or source.id,
        country=source.default_country,
        location=row.get("location") or source.default_location,
        department=source.default_department or None,
        institution_kind=source.default_institution_kind,
        url=row.get("url") or source.url,
        source=source.id,
        external_id=_pageup_external_id(row.get("url") or source.url),
        deadline=_pageup_date(row.get("closing_date")),
        description=row.get("summary") or None,
        source_fetched_at=date.today(),
    ))


def parse_pageup_listing_jobs(html: str, source: SourceConfig) -> Iterator[JobPosting]:
    parser = _PageUpListingParser(source.url)
    parser.feed(html)
    for row in parser.rows:
        job = _pageup_listing_job_from_row(row, source)
        if not _source_allows(source, job.title, job.description, job.location, job.department, job.url):
            continue
        yield job


def poll_pageup_listing(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    url = source.url
    seen: set[str] = set()
    for _ in range(50):
        if not url or url in seen:
            return
        seen.add(url)
        html = _fetch_text(url, timeout=timeout)
        if _is_blocked_or_empty_pageup_response(html):
            raise RuntimeError(f"PageUp returned a browser challenge or empty response: {source.id}")
        parser = _PageUpListingParser(url)
        parser.feed(html)
        for row in parser.rows:
            job = _pageup_listing_job_from_row(row, source)
            if _source_allows(source, job.title, job.description, job.location, job.department, job.url):
                yield job
        url = parser.next_url


def poll_columbia_pageup(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    html = _fetch_text(source.url, timeout=timeout)
    if "AwsWafIntegration" in html or "awsWafCookieDomainList" in html:
        raise RuntimeError(f"Columbia PageUp returned a browser challenge: {source.id}")
    if not html.strip():
        raise RuntimeError(f"Columbia PageUp returned an empty response: {source.id}")
    for job in parse_columbia_pageup_jobs(html, source):
        if job.url:
            try:
                detail_html = _fetch_text(
                    _fetch_url_for_source_host(source.url, job.url),
                    timeout=timeout,
                )
            except Exception:
                detail_html = ""
            if detail_html and "AwsWafIntegration" not in detail_html:
                _apply_columbia_pageup_detail(job, detail_html)
        yield enrich_job(job)


def _sitemap_locs(xml_text: str) -> list[str]:
    root = ET.fromstring(xml_text)
    return [
        element.text.strip()
        for element in root.findall(".//{*}loc")
        if element.text and element.text.strip()
    ]


def _is_blocked_or_empty_pageup_response(html: str) -> bool:
    return (
        not html.strip()
        or "AwsWafIntegration" in html
        or "awsWafCookieDomainList" in html
    )


def _fetch_pageup_detail(url: str, *, timeout: float = 30.0) -> str:
    for attempt in range(2):
        html = _fetch_text(url, timeout=timeout)
        if not _is_blocked_or_empty_pageup_response(html):
            return html
        if attempt == 0:
            time.sleep(5.0)
    return ""


def poll_columbia_pageup_sitemap(
    source: SourceConfig,
    *,
    timeout: float = 30.0,
) -> Iterator[JobPosting]:
    sitemap = _fetch_text(source.url, timeout=timeout)
    if "AwsWafIntegration" in sitemap or "awsWafCookieDomainList" in sitemap:
        raise RuntimeError(f"Columbia PageUp returned a browser challenge: {source.id}")
    for public_url in _sitemap_locs(sitemap):
        if "lamont-doherty-earth-observatory" not in public_url.lower():
            continue
        detail_html = _fetch_pageup_detail(
            _fetch_url_for_source_host(source.url, public_url),
            timeout=timeout,
        )
        yield enrich_job(_columbia_pageup_job_from_detail(public_url, source, detail_html))


def parse_academicjobsonline_jobs(html: str, source: SourceConfig) -> Iterator[JobPosting]:
    parser = _AcademicJobsOnlineParser(source.url)
    parser.feed(html)
    for row in parser.rows:
        job = JobPosting(
            job_id="Candidate",
            title=row["title"],
            institution=row["institution"],
            country=source.default_country,
            location=source.default_location,
            department=row["department"] or source.default_department or None,
            institution_kind=source.default_institution_kind,
            url=row["url"],
            source=source.id,
            external_id=_pageup_external_id(row["url"]),
            source_fetched_at=date.today(),
        )
        job = enrich_job(job)
        categories = categories_for_job(job)
        if not categories:
            continue
        if categories == ["tokyo"]:
            job.country = "JP"
        if not _source_allows(source, job.title, job.institution, job.department, job.url):
            continue
        yield job


def poll_academicjobsonline(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    html = _fetch_text(source.url, timeout=timeout)
    yield from parse_academicjobsonline_jobs(html, source)


def parse_official_link_jobs(html: str, source: SourceConfig) -> Iterator[JobPosting]:
    parser = _OfficialLinksParser(source.url)
    parser.feed(html)
    seen: set[str] = set()
    for url, title in parser.links:
        if url in seen:
            continue
        seen.add(url)
        if not _source_allows(source, title, url):
            continue
        yield enrich_job(JobPosting(
            job_id="Candidate",
            title=title,
            institution=source.default_institution or source.name or source.id,
            country=source.default_country,
            location=source.default_location,
            department=source.default_department or None,
            institution_kind=source.default_institution_kind,
            url=url,
            source=source.id,
            external_id=_pageup_external_id(url),
            source_fetched_at=date.today(),
        ))


def poll_official_links(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    html = _fetch_text(source.url, timeout=timeout)
    yield from parse_official_link_jobs(html, source)


def _princeton_metadata_value(metadata: str, label: str) -> Optional[date]:
    match = re.search(rf"\b{re.escape(label)}\s+(\d{{2}}/\d{{2}}/\d{{4}})", metadata)
    return _month_day_year_date(match.group(1)) if match else None


def _princeton_department(metadata: str, source: SourceConfig) -> Optional[str]:
    parts = [part.strip() for part in metadata.split("|") if part.strip()]
    return parts[1] if len(parts) > 1 else source.default_department or None


def parse_princeton_acadhire_jobs(html: str, source: SourceConfig) -> Iterator[JobPosting]:
    parser = _PrincetonAcadHireParser(source.url)
    parser.feed(html)
    for row in parser.rows:
        title = row["title"]
        url = row["url"]
        metadata = row.get("metadata", "")
        description = row.get("description", "")
        if not _source_allows(source, title, metadata, description, url):
            continue
        yield enrich_job(JobPosting(
            job_id="Candidate",
            title=title,
            institution=source.default_institution or source.name or source.id,
            country=source.default_country,
            location=source.default_location,
            department=_princeton_department(metadata, source),
            institution_kind=source.default_institution_kind,
            url=url,
            source=source.id,
            external_id=_pageup_external_id(url),
            posted_at=_princeton_metadata_value(metadata, "Listing Published"),
            deadline=_princeton_metadata_value(metadata, "Posting Expires"),
            description=description or None,
            source_fetched_at=date.today(),
        ))


def poll_princeton_acadhire(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    html = _fetch_text(source.url, timeout=timeout)
    yield from parse_princeton_acadhire_jobs(html, source)


def _icims_external_id(row: dict[str, str]) -> str:
    if row.get("external_id"):
        return row["external_id"]
    url = row.get("url", "")
    match = re.search(r"/jobs/(\d+)/", url)
    return match.group(1) if match else _pageup_external_id(url)


def _icims_job_from_row(row: dict[str, str], source: SourceConfig) -> JobPosting:
    return enrich_job(JobPosting(
        job_id="Candidate",
        title=row["title"],
        institution=source.default_institution or source.name or source.id,
        country=source.default_country,
        location=row.get("location") or source.default_location,
        department=row.get("department") or source.default_department or None,
        appointment_type=row.get("appointment_type") or None,
        institution_kind=source.default_institution_kind,
        url=row.get("url") or source.url,
        source=source.id,
        external_id=_icims_external_id(row),
        description=row.get("description") or None,
        source_fetched_at=date.today(),
    ))


def parse_icims_jobs(html: str, source: SourceConfig) -> tuple[list[JobPosting], str]:
    parser = _ICIMSJobsParser(source.url)
    parser.feed(html)
    jobs = []
    for row in parser.rows:
        job = _icims_job_from_row(row, source)
        if _source_allows(source, job.title, job.description, job.location, job.department, job.url):
            jobs.append(job)
    return jobs, parser.next_url


def poll_icims_jobs(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    url = source.url
    seen: set[str] = set()
    for _ in range(50):
        if not url or url in seen:
            return
        seen.add(url)
        page_source = SourceConfig(**{**source.__dict__, "url": url})
        html = _fetch_text(url, timeout=timeout)
        jobs, next_url = parse_icims_jobs(html, page_source)
        yield from jobs
        url = next_url


def _jhu_faculty_api_url(source: SourceConfig, page: int, page_size: int) -> str:
    parsed = urllib.parse.urlparse(source.url)
    query = dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True))
    query["page"] = str(page)
    query["pageSize"] = str(page_size)
    if source.search_text and "keywords" not in query:
        query["keywords"] = source.search_text
    return urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(query)))


def _jhu_faculty_location(position: dict, source: SourceConfig) -> str:
    location = position.get("location")
    if not isinstance(location, dict):
        return source.default_location
    city = _clean_text(str(location.get("city") or ""))
    state = _clean_text(str(location.get("state") or ""))
    country = _clean_text(str(location.get("country") or ""))
    if city and state:
        return f"{city}, {state}"
    if city:
        return city
    if state:
        return state
    return country or source.default_location


def _jhu_faculty_country(position: dict, source: SourceConfig) -> str:
    location = position.get("location")
    if isinstance(location, dict):
        country = str(location.get("country") or "").strip().casefold()
        if country in {"usa", "us", "united states", "united states of america"}:
            return "US"
        if country:
            return _clean_text(str(location.get("country") or ""))
    return source.default_country


def _jhu_faculty_description(position: dict) -> str:
    parts = []
    for key in ("description", "qualifications"):
        value = position.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(_strip_html(value))
    return " ".join(part for part in parts if part)


def _jhu_faculty_job_from_position(position: dict, source: SourceConfig) -> JobPosting:
    posting_id = _clean_text(str(position.get("postingId") or position.get("id") or ""))
    url = source.url
    if posting_id:
        url = f"https://facultyjobs.jhu.edu/Positions/Details?postingId={urllib.parse.quote(posting_id)}"
    return enrich_job(JobPosting(
        job_id="Candidate",
        title=_clean_text(str(position.get("name") or "")),
        institution=source.default_institution or source.name or source.id,
        country=_jhu_faculty_country(position, source),
        location=_jhu_faculty_location(position, source),
        department=_clean_text(str(position.get("department") or position.get("unitName") or "")) or source.default_department or None,
        appointment_type=_clean_text(str(position.get("positionTypeName") or "")) or None,
        institution_kind=source.default_institution_kind,
        url=url,
        source=source.id,
        external_id=posting_id or _pageup_external_id(url),
        posted_at=_iso_date(position.get("openDate") if isinstance(position.get("openDate"), str) else None),
        deadline=_iso_date(position.get("closeDate") if isinstance(position.get("closeDate"), str) else None),
        description=_jhu_faculty_description(position) or None,
        source_fetched_at=date.today(),
    ))


def poll_jhu_faculty_api(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    page_size = 50
    page = 1
    for _ in range(100):
        url = _jhu_faculty_api_url(source, page, page_size)
        data = _fetch_json(url, timeout=timeout)
        result = data.get("result") if isinstance(data, dict) else None
        if not isinstance(result, dict):
            return
        positions = result.get("positions")
        if not isinstance(positions, list):
            return
        for position in positions:
            if not isinstance(position, dict):
                continue
            job = _jhu_faculty_job_from_position(position, source)
            if not job.title:
                continue
            if _source_allows(source, job.title, job.description, job.location, job.department, job.appointment_type, job.url):
                yield job
        total_pages = result.get("totalPages")
        if not isinstance(total_pages, int) or page >= total_pages:
            return
        page += 1


def parse_jamstec_jobs(data: dict, source: SourceConfig) -> Iterator[JobPosting]:
    job_list = data.get("jobList") if isinstance(data, dict) else None
    if not isinstance(job_list, dict):
        return
    sections = job_list.get("en")
    if not isinstance(sections, list):
        return
    for section in sections:
        if not isinstance(section, dict):
            continue
        cards = section.get("list")
        if not isinstance(cards, list):
            continue
        for card in cards:
            if not isinstance(card, dict):
                continue
            rows = card.get("jobs")
            rows = rows if isinstance(rows, list) else []
            if rows:
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    title = _clean_text(str(row.get("occupation") or ""))
                    if not title:
                        continue
                    deadline = _slash_date(row.get("deadline") if isinstance(row.get("deadline"), str) else None)
                    if deadline and deadline < date.today():
                        continue
                    department = _clean_text(str(row.get("department") or ""))
                    link = row.get("link") if isinstance(row.get("link"), str) else source.url
                    url = urllib.parse.urljoin(source.url, link)
                    if not _source_allows(source, title, department, url):
                        continue
                    yield enrich_job(JobPosting(
                        job_id="Candidate",
                        title=title,
                        institution=source.default_institution or source.name or source.id,
                        country=source.default_country,
                        location=source.default_location,
                        department=department or source.default_department or None,
                        institution_kind=source.default_institution_kind,
                        url=url,
                        source=source.id,
                        external_id=_pageup_external_id(url),
                        deadline=deadline,
                        source_fetched_at=date.today(),
                    ))
                continue
            href = card.get("href") if isinstance(card.get("href"), str) else ""
            title = _clean_text(str(card.get("occupationName") or ""))
            if not href or not title:
                continue
            url = urllib.parse.urljoin(source.url, href)
            description = _clean_text(str(card.get("description") or ""))
            if not _source_allows(source, title, url, description):
                continue
            yield enrich_job(JobPosting(
                job_id="Candidate",
                title=title,
                institution=source.default_institution or source.name or source.id,
                country=source.default_country,
                location=source.default_location,
                department=source.default_department or None,
                institution_kind=source.default_institution_kind,
                url=url,
                source=source.id,
                external_id=_pageup_external_id(url),
                description=description or None,
                source_fetched_at=date.today(),
            ))


def poll_jamstec_jobs(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    data = _fetch_json(source.url, timeout=timeout)
    yield from parse_jamstec_jobs(data, source)


def _oracle_site_metadata(source: SourceConfig, *, timeout: float = 30.0) -> tuple[str, str]:
    html = _fetch_text(source.url, timeout=timeout)
    api_match = re.search(r'data-apibaseurl="([^"]+)"', html)
    site_match = re.search(r'data-sitenumber="([^"]+)"', html)
    parsed = urllib.parse.urlparse(api_match.group(1) if api_match else source.url)
    netloc = parsed.netloc
    if netloc.endswith(":443"):
        netloc = netloc[:-4]
    api_base = urllib.parse.urlunparse((parsed.scheme or "https", netloc, "", "", "", ""))
    site_number = site_match.group(1) if site_match else ""
    if not site_number:
        site_path = urllib.parse.urlparse(source.url).path
        match = re.search(r"/sites/([^/]+)", site_path)
        site_number = match.group(1) if match else ""
    if not site_number:
        raise ValueError(f"Oracle Cloud source is missing site number: {source.id}")
    return api_base.rstrip("/"), site_number


def _oracle_public_base(source: SourceConfig) -> str:
    url = source.url.rstrip("/")
    if url.endswith("/jobs"):
        return url[:-5]
    return url


def _oracle_resource_url(api_base: str, resource: str, params: dict[str, str]) -> str:
    return (
        f"{api_base}/hcmRestApi/resources/latest/{resource}?"
        f"{urllib.parse.urlencode(params)}"
    )


def _oracle_detail(api_base: str, site_number: str, job_id: str, *, timeout: float = 30.0) -> dict:
    url = _oracle_resource_url(api_base, "recruitingCEJobRequisitionDetails", {
        "finder": f"ById;siteNumber={site_number},Id={job_id}",
        "onlyData": "true",
    })
    data = _fetch_json(url, timeout=timeout)
    items = data.get("items")
    if isinstance(items, list) and items and isinstance(items[0], dict):
        return items[0]
    return {}


def _oracle_job_from_detail(
    source: SourceConfig,
    listing: dict,
    detail: dict,
    public_base: str,
) -> JobPosting:
    job_id = str(detail.get("Id") or listing.get("Id") or "").strip()
    description = detail.get("ExternalDescriptionStr") or listing.get("ShortDescriptionStr")
    return JobPosting(
        job_id="Candidate",
        title=_clean_text(str(detail.get("Title") or listing.get("Title") or "(untitled job)")),
        institution=source.default_institution or source.name or source.id,
        country=str(
            detail.get("PrimaryLocationCountry")
            or listing.get("PrimaryLocationCountry")
            or source.default_country
        ),
        location=_clean_text(str(
            detail.get("PrimaryLocation")
            or listing.get("PrimaryLocation")
            or source.default_location
        )),
        department=(
            _clean_text(str(detail.get("Department")))
            if detail.get("Department")
            else source.default_department or None
        ),
        appointment_type=detail.get("JobSchedule") if isinstance(detail.get("JobSchedule"), str) else None,
        institution_kind=source.default_institution_kind,
        url=f"{public_base}/job/{job_id}" if job_id else public_base,
        source=source.id,
        external_id=job_id or None,
        posted_at=_iso_date(
            detail.get("ExternalPostedStartDate")
            if isinstance(detail.get("ExternalPostedStartDate"), str)
            else listing.get("PostedDate") if isinstance(listing.get("PostedDate"), str) else None
        ),
        deadline=_iso_date(
            detail.get("ExternalPostedEndDate")
            if isinstance(detail.get("ExternalPostedEndDate"), str)
            else listing.get("PostingEndDate") if isinstance(listing.get("PostingEndDate"), str) else None
        ),
        description=_strip_html(description) if isinstance(description, str) and description.strip() else None,
        source_fetched_at=date.today(),
    )


def _oracle_source_allows(source: SourceConfig, job: JobPosting) -> bool:
    summary_values = (
        job.title,
        job.institution,
        job.location,
        job.department,
        job.url,
    )
    if not source.include_patterns:
        return _source_allows(source, *summary_values, job.description)
    if _source_allows(source, *summary_values):
        return True
    if not _WORKDAY_DETAIL_MATCH_TITLE_RE.search(job.title):
        return False
    return _source_allows(source, *summary_values, job.description)


def poll_oracle_cloud(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    api_base, site_number = _oracle_site_metadata(source, timeout=timeout)
    public_base = _oracle_public_base(source)
    offset = 0
    page_size = 25
    total: Optional[int] = None
    while total is None or offset < total:
        url = _oracle_resource_url(api_base, "recruitingCEJobRequisitions", {
            "finder": f"findReqs;siteNumber={site_number},limit={page_size},offset={offset}",
            "onlyData": "true",
            "expand": "requisitionList",
        })
        data = _fetch_json(url, timeout=timeout)
        items = data.get("items")
        if not isinstance(items, list) or not items or not isinstance(items[0], dict):
            return
        page = items[0]
        total_raw = page.get("TotalJobsCount")
        total = total_raw if isinstance(total_raw, int) else offset + page_size
        listings = page.get("requisitionList")
        if not isinstance(listings, list) or not listings:
            return
        for listing in listings:
            if not isinstance(listing, dict):
                continue
            job_id = str(listing.get("Id") or "").strip()
            detail = _oracle_detail(api_base, site_number, job_id, timeout=timeout) if job_id else {}
            job = _oracle_job_from_detail(source, listing, detail, public_base)
            if _oracle_source_allows(source, job):
                yield enrich_job(job)
        offset += len(listings)


def _fetch_json(
    url: str,
    *,
    timeout: float = 30.0,
    payload: Optional[dict] = None,
    retries: int = 3,
) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    method = "POST" if payload is not None else "GET"
    limiter = get_limiter()
    body = b""
    charset = "utf-8"
    for attempt in range(retries + 1):
        limiter.before_request(url)
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 prospect/0.1 academic job tracker",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                body = response.read()
                charset = response.headers.get_content_charset() or "utf-8"
            limiter.record_success(url)
            break
        except urllib.error.HTTPError as e:
            # Workday bot protection answers 429/503; honour Retry-After (capped),
            # spend a per-source sleep budget, and open a host-group circuit
            # rather than stalling the rest of the nightly poll.
            if e.code not in (429, 503):
                raise
            if attempt == retries:
                limiter.note_throttle(url)
                raise RateLimitedError(
                    f"HTTP {e.code} after {retries + 1} attempts for {url}",
                    host_group=host_group_for(url),
                    reason="retries_exhausted",
                ) from e
            delay = limiter.delay_for_throttle(url, e.headers, attempt)
            time.sleep(delay)
    parsed = json.loads(body.decode(charset, errors="replace"))
    return parsed if isinstance(parsed, dict) else {}


def _workday_parts(source_url: str) -> tuple[str, str, str, str]:
    parsed = urllib.parse.urlparse(source_url)
    if not parsed.scheme or not parsed.netloc:
        raise ValueError(f"invalid Workday URL: {source_url!r}")
    segments = [segment for segment in parsed.path.split("/") if segment]
    if segments and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", segments[0]):
        segments = segments[1:]
    if parsed.netloc.endswith(".myworkdaysite.com"):
        if len(segments) >= 3 and segments[0] == "recruiting":
            return parsed.scheme, parsed.netloc, segments[1], segments[2]
        raise ValueError(f"Workday recruiting URL must include tenant and site path: {source_url!r}")
    tenant = parsed.netloc.split(".", 1)[0]
    if not segments:
        raise ValueError(f"Workday URL must include a career site path: {source_url!r}")
    site = segments[0]
    return parsed.scheme, parsed.netloc, tenant, site


def _workday_public_base(source_url: str) -> str:
    parsed = urllib.parse.urlparse(source_url)
    segments = [segment for segment in parsed.path.split("/") if segment]
    locale_offset = 1 if segments and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", segments[0]) else 0
    if (
        parsed.netloc.endswith(".myworkdaysite.com")
        and len(segments) >= locale_offset + 3
        and segments[locale_offset] == "recruiting"
    ):
        base_segments = segments[:locale_offset + 3]
    elif locale_offset:
        base_segments = segments[:2]
    else:
        base_segments = segments[:1]
    path = "/" + "/".join(base_segments)
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, path.rstrip("/") + "/", "", "", ""))


def _workday_api_base(source: SourceConfig) -> str:
    scheme, netloc, tenant, site = _workday_parts(source.url)
    return urllib.parse.urlunparse((scheme, netloc, f"/wday/cxs/{tenant}/{site}", "", "", ""))


def _workday_public_url(source: SourceConfig, external_path: str) -> str:
    return urllib.parse.urljoin(_workday_public_base(source.url), external_path.lstrip("/"))


def _workday_detail_url(source: SourceConfig, external_path: str) -> str:
    return urllib.parse.urljoin(_workday_api_base(source) + "/", external_path.lstrip("/"))


def _workday_country(info: dict, source: SourceConfig) -> str:
    country = info.get("country")
    if isinstance(country, dict):
        alpha2 = country.get("alpha2Code")
        if isinstance(alpha2, str) and alpha2.upper() in {"US", "JP"}:
            return alpha2.upper()
        descriptor = country.get("descriptor")
        if isinstance(descriptor, str):
            guessed = _country_code_from_text(descriptor)
            if guessed:
                return guessed
    requisition_location = info.get("jobRequisitionLocation")
    if isinstance(requisition_location, dict):
        country = requisition_location.get("country")
        if isinstance(country, dict):
            alpha2 = country.get("alpha2Code")
            if isinstance(alpha2, str) and alpha2.upper() in {"US", "JP"}:
                return alpha2.upper()
            descriptor = country.get("descriptor")
            if isinstance(descriptor, str):
                guessed = _country_code_from_text(descriptor)
                if guessed:
                    return guessed
    return source.default_country


def _workday_external_id(info: dict, listing: dict, public_url: str) -> str:
    for key in ("jobReqId", "jobPostingId", "id"):
        value = info.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    bullet_fields = listing.get("bulletFields")
    if isinstance(bullet_fields, list):
        for value in bullet_fields:
            if isinstance(value, str) and value.strip():
                return value.strip()
    external_path = listing.get("externalPath")
    if isinstance(external_path, str) and external_path.strip():
        return external_path.strip()
    return _pageup_external_id(public_url)


def _workday_job_from_detail(
    source: SourceConfig,
    listing: dict,
    detail: dict,
) -> JobPosting:
    info = detail.get("jobPostingInfo")
    info = info if isinstance(info, dict) else {}
    external_path = listing.get("externalPath") if isinstance(listing.get("externalPath"), str) else ""
    public_url = (
        info.get("externalUrl")
        if isinstance(info.get("externalUrl"), str) and info.get("externalUrl")
        else _workday_public_url(source, external_path)
    )
    description = info.get("jobDescription")
    title = info.get("title") if isinstance(info.get("title"), str) else listing.get("title")
    location = (
        info.get("location")
        if isinstance(info.get("location"), str) and info.get("location").strip()
        else listing.get("locationsText")
    )
    return JobPosting(
        job_id="Candidate",
        title=_clean_text(title) if isinstance(title, str) and title.strip() else "(untitled job)",
        institution=source.default_institution or source.name or source.id,
        country=_workday_country(info, source),
        location=_clean_text(location) if isinstance(location, str) and location.strip() else source.default_location,
        department=source.default_department or None,
        appointment_type=info.get("timeType") if isinstance(info.get("timeType"), str) else None,
        institution_kind=source.default_institution_kind,
        url=public_url,
        source=source.id,
        external_id=_workday_external_id(info, listing, public_url),
        posted_at=_iso_date(info.get("startDate") if isinstance(info.get("startDate"), str) else None),
        description=_strip_html(description) if isinstance(description, str) and description.strip() else None,
        source_fetched_at=date.today(),
    )


def poll_workday(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    api_base = _workday_api_base(source)
    offset = 0
    page_size = 20
    total: Optional[int] = None
    while total is None or offset < total:
        payload = {
            "appliedFacets": {},
            "limit": page_size,
            "offset": offset,
            "searchText": source.search_text,
        }
        page = _fetch_json(f"{api_base}/jobs", timeout=timeout, payload=payload)
        postings = page.get("jobPostings") or []
        if not isinstance(postings, list) or not postings:
            return
        total_raw = page.get("total")
        # Workday reports "total" only on the first page; later pages send 0,
        # which must not be read as "no more results".
        if isinstance(total_raw, int) and total_raw > 0:
            total = total_raw
        elif total is None:
            total = offset + len(postings)
        for listing in postings:
            if not isinstance(listing, dict):
                continue
            external_path = listing.get("externalPath")
            detail = {}
            if isinstance(external_path, str) and external_path.strip():
                try:
                    detail = _fetch_json(_workday_detail_url(source, external_path), timeout=timeout)
                except RateLimitedError:
                    raise
                except Exception:
                    detail = {}
            job = _workday_job_from_detail(source, listing, detail)
            if _workday_source_allows(source, job):
                yield enrich_job(job)
        offset += len(postings)
        if len(postings) < page_size:
            return


def _sitemap_locs_recursive(
    url: str,
    *,
    timeout: float = 30.0,
    depth: int = 0,
    max_depth: int = 1,
) -> list[str]:
    text = _fetch_text(url, timeout=timeout)
    root = ET.fromstring(text)
    root_name = root.tag.rsplit("}", 1)[-1]
    locs = _sitemap_locs(text)
    if root_name != "sitemapindex" or depth >= max_depth:
        return locs
    nested: list[str] = []
    for loc in locs:
        nested.extend(_sitemap_locs_recursive(
            loc,
            timeout=timeout,
            depth=depth + 1,
            max_depth=max_depth,
        ))
    return nested


def poll_jobposting_sitemap(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    for public_url in _sitemap_locs_recursive(source.url, timeout=timeout):
        if not _source_allows(source, public_url):
            continue
        try:
            detail_html = _fetch_text(public_url, timeout=timeout)
        except Exception:
            continue
        detail = _jobposting_json_ld(detail_html)
        if not detail:
            continue
        job = _job_from_jobposting_json_ld(public_url, source, detail)
        if _source_allows(source, job.title, job.institution, job.location, job.url, job.description):
            yield enrich_job(job)


def poll_source(source: SourceConfig, *, timeout: float = 30.0) -> Iterator[JobPosting]:
    if source.type == "rss":
        if timeout == 30.0:
            yield from poll_rss(source)
        else:
            yield from poll_rss(source, timeout=timeout)
        return
    if source.type == "html" and source.parser == "columbia_pageup":
        yield from poll_columbia_pageup(source, timeout=timeout)
        return
    if source.type == "html" and source.parser == "columbia_pageup_sitemap":
        yield from poll_columbia_pageup_sitemap(source, timeout=timeout)
        return
    if source.type == "html" and source.parser == "pageup_listing":
        yield from poll_pageup_listing(source, timeout=timeout)
        return
    if source.type == "html" and source.parser == "academicjobsonline":
        yield from poll_academicjobsonline(source, timeout=timeout)
        return
    if source.type == "html" and source.parser == "official_links":
        yield from poll_official_links(source, timeout=timeout)
        return
    if source.type == "html" and source.parser == "princeton_acadhire":
        yield from poll_princeton_acadhire(source, timeout=timeout)
        return
    if source.type == "html" and source.parser == "icims_jobs":
        yield from poll_icims_jobs(source, timeout=timeout)
        return
    if source.type == "json" and source.parser == "jamstec_jobs":
        yield from poll_jamstec_jobs(source, timeout=timeout)
        return
    if source.type == "json" and source.parser == "jhu_faculty_api":
        yield from poll_jhu_faculty_api(source, timeout=timeout)
        return
    if source.type == "workday" and source.parser == "workday":
        yield from poll_workday(source, timeout=timeout)
        return
    if source.type == "oracle_cloud" and source.parser == "oracle_cloud":
        yield from poll_oracle_cloud(source, timeout=timeout)
        return
    if source.type == "sitemap" and source.parser == "jobposting_jsonld":
        yield from poll_jobposting_sitemap(source, timeout=timeout)
        return
    raise ValueError(f"unsupported source type/parser {source.type!r}/{source.parser!r}: {source.id}")
