"""Source-independent institution categorization."""

from __future__ import annotations

import re
from functools import lru_cache

from prospect.institution_data import (
    INSTITUTION_ALIASES,
    R1_INSTITUTIONS,
    SLAC_INSTITUTIONS,
    TOKYO_INSTITUTIONS,
)
from prospect.schema import JobPosting


US_CATEGORY_BY_KIND = {
    "r1": "r1",
    "slac": "slac",
}
JP_CATALOG_KINDS = {"jp-university", "jp-research", "jp-other"}
UNKNOWN_INSTITUTION_KINDS = {"", "unknown", None}
CATEGORY_ORDER = ("r1", "slac", "tokyo")

TOKYO_METRO_TERMS = {
    "tokyo", "tokyo-to", "bunkyo", "kashiwa", "mitaka", "tachikawa", "koganei",
    "kanagawa", "yokohama", "kawasaki", "yokosuka", "saitama", "chiba",
    "tsukuba", "ibaraki",
    "東京", "東京都", "文京", "三鷹", "立川", "小金井", "柏",
    "神奈川", "横浜", "川崎", "横須賀", "埼玉", "千葉", "つくば", "筑波", "茨城",
}


def normalize_name(value: str) -> str:
    text = value.casefold()
    text = text.replace("&", " and ")
    text = text.replace("–", "-").replace("—", "-")
    text = re.sub(r"\bthe\b", " ", text)
    text = re.sub(r"[^a-z0-9一-龯ぁ-んァ-ン]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def is_tokyo_metro(location: str) -> bool:
    loc = location.casefold()
    return any(term.casefold() in loc for term in TOKYO_METRO_TERMS)


def _add(index: dict[str, set[str]], alias: str, category: str) -> None:
    normalized = normalize_name(alias)
    if normalized:
        index.setdefault(normalized, set()).add(category)


def institution_name_variants(name: str) -> tuple[str, ...]:
    variants = [name]
    compact = name.replace(" - ", "-")
    if compact != name:
        variants.append(compact)
    if "-" in name and not name.startswith("University of California-"):
        prefix = name.split("-", 1)[0].strip()
        if len(prefix.split()) >= 3:
            variants.append(prefix)
    variants.extend(INSTITUTION_ALIASES.get(name, []))
    return tuple(dict.fromkeys(variants))


def _add_aliases(index: dict[str, set[str]], name: str, category: str) -> None:
    for alias in institution_name_variants(name):
        _add(index, alias, category)


@lru_cache(maxsize=1)
def _category_index() -> dict[str, set[str]]:
    index: dict[str, set[str]] = {}
    for name in R1_INSTITUTIONS:
        _add_aliases(index, name, "r1")
    for name in SLAC_INSTITUTIONS:
        _add_aliases(index, name, "slac")
    for item in TOKYO_INSTITUTIONS:
        _add_aliases(index, item["name"], "tokyo")
    return index


@lru_cache(maxsize=1)
def _tokyo_kind_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for item in TOKYO_INSTITUTIONS:
        for alias in institution_name_variants(item["name"]):
            normalized = normalize_name(alias)
            if normalized:
                index[normalized] = item["kind"]
    return index


def _match_categories(*values: str | None) -> set[str]:
    categories: set[str] = set()
    normalized_values = [normalize_name(value or "") for value in values]
    for normalized in normalized_values:
        if not normalized:
            continue
        if normalized in _category_index():
            categories.update(_category_index()[normalized])
            continue
        for alias, alias_categories in _category_index().items():
            if len(alias) < 8:
                continue
            if re.search(rf"(?:^| ){re.escape(alias)}(?: |$)", normalized):
                categories.update(alias_categories)
    return categories


def categories_for_job(job: JobPosting) -> list[str]:
    categories = _match_categories(job.institution, job.department, job.description)
    kind = (job.institution_kind or "").casefold()
    if kind in US_CATEGORY_BY_KIND:
        categories.add(US_CATEGORY_BY_KIND[kind])
    if job.country == "JP" and is_tokyo_metro(job.location) and kind in JP_CATALOG_KINDS:
        categories.add("tokyo")
    return [category for category in CATEGORY_ORDER if category in categories]


def infer_institution_kind(job: JobPosting) -> str | None:
    kind = (job.institution_kind or "").casefold()
    if kind and kind not in UNKNOWN_INSTITUTION_KINDS:
        return kind
    categories = _match_categories(job.institution, job.department, job.description)
    if "r1" in categories:
        return "r1"
    if "slac" in categories:
        return "slac"
    normalized = normalize_name(job.institution)
    if normalized in _tokyo_kind_index():
        return _tokyo_kind_index()[normalized]
    if job.country == "JP" and is_tokyo_metro(job.location):
        return "jp-other"
    return None


def enrich_job(job: JobPosting) -> JobPosting:
    inferred = infer_institution_kind(job)
    if inferred and (job.institution_kind in UNKNOWN_INSTITUTION_KINDS):
        job.institution_kind = inferred
    return job
