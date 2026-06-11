"""Helpers for validating and emitting source registry candidates."""

from __future__ import annotations

import re
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Iterable

from ruamel.yaml import YAML

from prospect.sources import SourceConfig, _fetch_json, _workday_api_base


WORKDAY_INCLUDE_PATTERN = (
    "climate|atmospher|earth|ocean|geoscience|geology|hydrology|"
    "environmental science|environmental studies|meteorology|planetary"
)
WORKDAY_EXCLUDE_PATTERN = (
    "environmental services|environmental health|hazardous waste|EVS|custodial|"
    "housekeeping|facilities|operations|coordinator|assistant director|"
    "director of|field specialist"
)


@dataclass(frozen=True)
class WorkdayCandidate:
    institution: str
    kind: str
    url: str
    id: str = ""
    name: str = ""
    country: str = "US"


def _yaml() -> YAML:
    y = YAML()
    y.default_flow_style = False
    y.indent(mapping=2, sequence=4, offset=2)
    y.width = 4096
    return y


def _source_id(institution: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", institution.lower()).strip("-")
    return f"{slug}-workday"


def load_workday_candidates(path: Path | str) -> list[WorkdayCandidate]:
    data = _yaml().load(Path(path).expanduser().read_text(encoding="utf-8")) or {}
    candidates = []
    for raw in data.get("candidates") or []:
        candidates.append(WorkdayCandidate(
            institution=raw["institution"],
            kind=raw.get("kind") or raw.get("category") or "unknown",
            url=raw["url"],
            id=raw.get("id") or "",
            name=raw.get("name") or "",
            country=raw.get("country") or "US",
        ))
    return candidates


def _candidate_source(candidate: WorkdayCandidate) -> SourceConfig:
    return SourceConfig(
        id=candidate.id or _source_id(candidate.institution),
        type="workday",
        parser="workday",
        url=candidate.url,
        name=candidate.name or f"{candidate.institution} jobs",
        default_country=candidate.country,
        default_institution_kind=candidate.kind,
        default_institution=candidate.institution,
        include_patterns=[WORKDAY_INCLUDE_PATTERN],
        exclude_patterns=[WORKDAY_EXCLUDE_PATTERN],
    )


def _valid_workday_source(source: SourceConfig, *, timeout: float = 30.0) -> bool:
    payload = {
        "appliedFacets": {},
        "limit": 1,
        "offset": 0,
        "searchText": source.search_text,
    }
    try:
        page = _fetch_json(f"{_workday_api_base(source)}/jobs", timeout=timeout, payload=payload)
    except Exception:
        return False
    return isinstance(page.get("jobPostings"), list) or isinstance(page.get("total"), int)


def discover_workday_sources(
    candidates: Iterable[WorkdayCandidate],
    *,
    existing_sources: Iterable[SourceConfig] = (),
    timeout: float = 30.0,
) -> list[SourceConfig]:
    existing_urls = {source.url.rstrip("/") for source in existing_sources}
    existing_ids = {source.id for source in existing_sources}
    discovered = []
    for candidate in candidates:
        source = _candidate_source(candidate)
        if source.id in existing_ids or source.url.rstrip("/") in existing_urls:
            continue
        if _valid_workday_source(source, timeout=timeout):
            discovered.append(source)
    return discovered


def source_configs_to_yaml(sources: Iterable[SourceConfig]) -> str:
    data = {"sources": []}
    for source in sources:
        raw = {
            "id": source.id,
            "type": source.type,
            "parser": source.parser,
            "url": source.url,
            "name": source.name,
            "default_country": source.default_country,
            "default_institution_kind": source.default_institution_kind,
            "default_institution": source.default_institution,
        }
        if source.default_location:
            raw["default_location"] = source.default_location
        if source.default_department:
            raw["default_department"] = source.default_department
        if source.include_patterns:
            raw["include_patterns"] = source.include_patterns
        if source.exclude_patterns:
            raw["exclude_patterns"] = source.exclude_patterns
        if source.search_text:
            raw["search_text"] = source.search_text
        data["sources"].append(raw)
    output = StringIO()
    _yaml().dump(data, output)
    return output.getvalue()
