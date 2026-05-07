"""SQLite FTS5 index derived from YAML job records."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from prospect.schema import JobPosting
from prospect.store import Library


SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    job_id             TEXT PRIMARY KEY,
    yaml_path          TEXT NOT NULL UNIQUE,
    yaml_modified      TEXT NOT NULL,
    title              TEXT NOT NULL,
    institution        TEXT NOT NULL,
    country            TEXT NOT NULL,
    location           TEXT,
    department         TEXT,
    rank               TEXT,
    appointment_type   TEXT,
    institution_kind   TEXT,
    url                TEXT,
    source             TEXT,
    external_id        TEXT,
    posted_at          TEXT,
    deadline           TEXT,
    status             TEXT NOT NULL,
    topic_fit          TEXT,
    topic_confidence   TEXT,
    added_at           TEXT
);
CREATE INDEX IF NOT EXISTS idx_records_country ON records(country);
CREATE INDEX IF NOT EXISTS idx_records_status ON records(status);
CREATE INDEX IF NOT EXISTS idx_records_deadline ON records(deadline);
CREATE INDEX IF NOT EXISTS idx_records_url ON records(url) WHERE url IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_records_external
    ON records(source, external_id) WHERE external_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS topics (
    job_id TEXT NOT NULL,
    topic  TEXT NOT NULL,
    PRIMARY KEY (job_id, topic),
    FOREIGN KEY (job_id) REFERENCES records(job_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tags (
    job_id TEXT NOT NULL,
    tag    TEXT NOT NULL,
    PRIMARY KEY (job_id, tag),
    FOREIGN KEY (job_id) REFERENCES records(job_id) ON DELETE CASCADE
);

CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
    job_id UNINDEXED,
    title,
    institution,
    location,
    department,
    description,
    topics,
    tags,
    tokenize='porter unicode61'
);
"""


class Index:
    def __init__(self, library: Library, db_path: Path | str):
        self.library = library
        self.db_path = Path(db_path).expanduser()
        self._conn: Optional[sqlite3.Connection] = None

    def connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.executescript(SCHEMA)
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def rebuild(self) -> None:
        conn = self.connect()
        with conn:
            for table in ("records", "topics", "tags", "fts"):
                conn.execute(f"DELETE FROM {table}")
        for job in self.library.iter_jobs():
            self._upsert(job)

    def refresh(self) -> tuple[int, int, int]:
        conn = self.connect()
        known = {
            row[0]: row[1]
            for row in conn.execute("SELECT job_id, yaml_modified FROM records")
        }
        seen: set[str] = set()
        added = updated = 0
        for job in self.library.iter_jobs():
            seen.add(job.job_id)
            mod = job.modified_at.isoformat() if job.modified_at else ""
            if job.job_id not in known:
                self._upsert(job)
                added += 1
            elif known[job.job_id] != mod:
                self._upsert(job)
                updated += 1
        deleted = 0
        for job_id in known.keys() - seen:
            self._delete(job_id)
            deleted += 1
        return added, updated, deleted

    def _delete(self, job_id: str) -> None:
        conn = self.connect()
        with conn:
            conn.execute("DELETE FROM records WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM fts WHERE job_id = ?", (job_id,))

    def _upsert(self, job: JobPosting) -> None:
        conn = self.connect()
        with conn:
            conn.execute("DELETE FROM records WHERE job_id = ?", (job.job_id,))
            conn.execute("DELETE FROM fts WHERE job_id = ?", (job.job_id,))
            conn.execute(
                "INSERT INTO records(job_id, yaml_path, yaml_modified, title, "
                "institution, country, location, department, rank, appointment_type, "
                "institution_kind, url, source, external_id, posted_at, deadline, "
                "status, topic_fit, topic_confidence, added_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    job.job_id,
                    str(self.library.path_for(job.job_id)),
                    job.modified_at.isoformat() if job.modified_at else "",
                    job.title,
                    job.institution,
                    job.country,
                    job.location,
                    job.department,
                    job.rank,
                    job.appointment_type,
                    job.institution_kind,
                    job.url,
                    job.source,
                    job.external_id,
                    job.posted_at.isoformat() if job.posted_at else None,
                    job.deadline.isoformat() if job.deadline else None,
                    job.status,
                    job.topic_fit,
                    job.topic_confidence,
                    job.added_at.isoformat() if job.added_at else None,
                ),
            )
            conn.executemany(
                "INSERT INTO topics(job_id, topic) VALUES (?, ?)",
                [(job.job_id, topic) for topic in job.topics],
            )
            conn.executemany(
                "INSERT INTO tags(job_id, tag) VALUES (?, ?)",
                [(job.job_id, tag) for tag in job.tags],
            )
            conn.execute(
                "INSERT INTO fts(job_id, title, institution, location, department, "
                "description, topics, tags) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    job.job_id,
                    job.title,
                    job.institution,
                    job.location,
                    job.department or "",
                    job.description or "",
                    " ".join(job.topics),
                    " ".join(job.tags),
                ),
            )

    def search(self, query: str, limit: int = 50) -> list[tuple]:
        conn = self.connect()
        return list(conn.execute(
            "SELECT f.job_id, f.title, f.institution, r.country, r.deadline, "
            "r.status, r.topic_fit "
            "FROM fts f JOIN records r ON r.job_id = f.job_id "
            "WHERE fts MATCH ? ORDER BY f.rank LIMIT ?",
            (query, limit),
        ))
