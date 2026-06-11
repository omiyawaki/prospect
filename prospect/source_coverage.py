"""Coverage reporting for institution source registries."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable

from prospect.institution_data import R1_INSTITUTIONS, SLAC_INSTITUTIONS, TOKYO_INSTITUTIONS
from prospect.institutions import categories_for_job, institution_name_variants, normalize_name
from prospect.schema import JobPosting
from prospect.sources import SourceConfig


TARGET_CATEGORIES = ("r1", "slac", "tokyo")
AGGREGATE_SOURCE_CATEGORIES = {
    "academicjobsonline": {"r1", "slac", "tokyo"},
    "agu-us": {"r1", "slac"},
    "egu": {"r1", "slac", "tokyo"},
    "rmets": {"r1", "slac", "tokyo"},
}


@dataclass(frozen=True)
class CatalogInstitution:
    name: str
    category: str
    kind: str


@dataclass(frozen=True)
class InstitutionCoverage:
    name: str
    category: str
    kind: str
    direct_sources: tuple[str, ...]
    aggregate_sources: tuple[str, ...]

    @property
    def status(self) -> str:
        if self.direct_sources:
            return "direct"
        if self.aggregate_sources:
            return "aggregate"
        return "missing"

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "category": self.category,
            "kind": self.kind,
            "status": self.status,
            "direct_sources": list(self.direct_sources),
            "aggregate_sources": list(self.aggregate_sources),
        }


def catalog_institutions() -> list[CatalogInstitution]:
    entries = [
        *(CatalogInstitution(name, "r1", "r1") for name in R1_INSTITUTIONS),
        *(CatalogInstitution(name, "slac", "slac") for name in SLAC_INSTITUTIONS),
    ]
    entries.extend(
        CatalogInstitution(item["name"], "tokyo", item["kind"])
        for item in TOKYO_INSTITUTIONS
    )
    return entries


def _source_direct_categories(source: SourceConfig) -> set[str]:
    if not source.default_institution:
        return set()
    probe = JobPosting(
        job_id="Candidate",
        title="Source coverage probe",
        institution=source.default_institution,
        country=source.default_country,
        location=source.default_location,
        department=source.default_department or None,
        institution_kind=source.default_institution_kind,
        source=source.id,
    )
    return set(categories_for_job(probe))


@lru_cache(maxsize=1)
def _catalog_direct_key_index() -> dict[tuple[str, str], tuple[tuple[str, str], ...]]:
    index: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for institution in catalog_institutions():
        catalog_key = (normalize_name(institution.name), institution.category)
        for variant in institution_name_variants(institution.name):
            normalized = normalize_name(variant)
            if normalized:
                index.setdefault((normalized, institution.category), set()).add(catalog_key)
    return {
        source_key: tuple(sorted(catalog_keys))
        for source_key, catalog_keys in index.items()
    }


def _direct_source_index(sources: Iterable[SourceConfig]) -> dict[tuple[str, str], list[str]]:
    index: dict[tuple[str, str], set[str]] = {}
    catalog_keys = _catalog_direct_key_index()
    for source in sources:
        normalized = normalize_name(source.default_institution)
        if not normalized:
            continue
        for category in _source_direct_categories(source):
            source_key = (normalized, category)
            direct_keys = catalog_keys.get(source_key, (source_key,))
            for direct_key in direct_keys:
                index.setdefault(direct_key, set()).add(source.id)
    return {
        direct_key: sorted(source_ids)
        for direct_key, source_ids in index.items()
    }


def _aggregate_source_index(sources: Iterable[SourceConfig]) -> dict[str, list[str]]:
    index: dict[str, list[str]] = {category: [] for category in TARGET_CATEGORIES}
    for source in sources:
        for category in AGGREGATE_SOURCE_CATEGORIES.get(source.id, set()):
            index.setdefault(category, []).append(source.id)
    return index


def coverage_report(sources: Iterable[SourceConfig]) -> dict:
    source_list = list(sources)
    direct_index = _direct_source_index(source_list)
    aggregate_index = _aggregate_source_index(source_list)
    entries: list[InstitutionCoverage] = []
    for institution in catalog_institutions():
        key = (normalize_name(institution.name), institution.category)
        entries.append(InstitutionCoverage(
            name=institution.name,
            category=institution.category,
            kind=institution.kind,
            direct_sources=tuple(sorted(direct_index.get(key, []))),
            aggregate_sources=tuple(sorted(aggregate_index.get(institution.category, []))),
        ))

    by_category = {}
    for category in TARGET_CATEGORIES:
        category_entries = [entry for entry in entries if entry.category == category]
        by_category[category] = {
            "total": len(category_entries),
            "direct": sum(1 for entry in category_entries if entry.status == "direct"),
            "aggregate_only": sum(1 for entry in category_entries if entry.status == "aggregate"),
            "missing": sum(1 for entry in category_entries if entry.status == "missing"),
        }
    return {
        "summary": {
            "total": len(entries),
            "direct": sum(1 for entry in entries if entry.status == "direct"),
            "aggregate_only": sum(1 for entry in entries if entry.status == "aggregate"),
            "missing": sum(1 for entry in entries if entry.status == "missing"),
            "by_category": by_category,
        },
        "entries": [entry.to_dict() for entry in entries],
    }
