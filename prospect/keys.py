"""Stable filesystem-safe IDs for job records."""

from __future__ import annotations

import re
import unicodedata


_VALID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_WORD_RE = re.compile(r"[A-Za-z0-9]+")
_STOPWORDS = {
    "a", "an", "and", "at", "for", "in", "of", "on", "or", "the", "to",
    "with", "position", "faculty", "job", "opening",
}


def ascii_fold(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text)
    return folded.encode("ascii", "ignore").decode("ascii")


def is_valid(job_id: str) -> bool:
    return bool(job_id and _VALID_RE.match(job_id))


def _camel_words(text: str, *, limit: int = 4) -> str:
    words = []
    for word in _WORD_RE.findall(ascii_fold(text)):
        lower = word.lower()
        if lower in _STOPWORDS:
            continue
        words.append(word[:1].upper() + word[1:])
        if len(words) >= limit:
            break
    return "".join(words)


def generate(institution: str, year: int | None, title: str) -> str:
    org = _camel_words(institution, limit=2) or "Institution"
    topic = _camel_words(title, limit=4) or "Opening"
    year_part = str(year) if year else "Undated"
    candidate = f"{org}{year_part}{topic}"
    if candidate and candidate[0].isdigit():
        candidate = f"Job{candidate}"
    return candidate if is_valid(candidate) else "JobOpening"


def disambiguate(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    for suffix in "abcdefghijklmnopqrstuvwxyz":
        candidate = f"{base}{suffix}"
        if candidate not in taken:
            return candidate
    i = 2
    while True:
        candidate = f"{base}{i}"
        if candidate not in taken:
            return candidate
        i += 1
