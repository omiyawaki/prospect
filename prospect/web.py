"""HTTP API for the Prospect macOS frontend."""

from __future__ import annotations

import http.server
import json
import logging
import os
import socketserver
import threading
import time
from pathlib import Path
from urllib.parse import unquote

from prospect.filters import screen_verdict
from prospect.index import Index
from prospect.institutions import categories_for_job, infer_institution_kind
from prospect.store import Library, recently_added_first

logger = logging.getLogger(__name__)


REFRESH_INTERVAL_S = 60


def _default_library() -> Library:
    root = Path(os.environ.get("PROSPECT_LIBRARY", "~/Documents/prospect")).expanduser()
    return Library(root)


def _default_index(lib: Library) -> Index:
    raw = os.environ.get("PROSPECT_INDEX", "~/Library/Caches/prospect/index.sqlite")
    return Index(lib, Path(raw).expanduser())


def _job_summary(job) -> dict:
    verdict = screen_verdict(job)
    return {
        "job_id": job.job_id,
        "title": job.title,
        "institution": job.institution,
        "country": job.country,
        "location": job.location,
        "institution_kind": infer_institution_kind(job) or job.institution_kind,
        "categories": categories_for_job(job),
        "deadline": job.deadline.isoformat() if job.deadline else None,
        "status": job.status,
        "screen_fit": job.screen_fit,
        "screen_confidence": job.screen_confidence,
        "topic_fit": job.topic_fit,
        "topic_confidence": job.topic_confidence,
        "eligibility": verdict.to_dict(),
    }


def _job_detail(job) -> dict:
    body = _job_summary(job)
    body.update({
        "department": job.department,
        "rank": job.rank,
        "appointment_type": job.appointment_type,
        "url": job.url,
        "source": job.source,
        "external_id": job.external_id,
        "posted_at": job.posted_at.isoformat() if job.posted_at else None,
        "description": job.description,
        "topics": list(job.topics),
        "tags": list(job.tags),
        "screen_reason": job.screen_reason,
        "topic_reason": job.topic_reason,
        "added_at": job.added_at.isoformat() if job.added_at else None,
        "modified_at": job.modified_at.isoformat() if job.modified_at else None,
        "notes": job.notes or "",
        "source_fetched_at": job.source_fetched_at.isoformat() if job.source_fetched_at else None,
    })
    return body


def _list_jobs(lib: Library, idx: Index) -> dict:
    idx.refresh()
    jobs = recently_added_first(lib.iter_jobs())
    entries = [_job_summary(j) for j in jobs]
    return {"count": len(entries), "entries": entries}


def _start_refresh_thread(idx: Index) -> None:
    def loop() -> None:
        while True:
            try:
                idx.refresh()
            except Exception:
                pass
            time.sleep(REFRESH_INTERVAL_S)
    threading.Thread(target=loop, daemon=True, name="prospect-web-refresh").start()


def serve(host: str = "127.0.0.1", port: int = 8776) -> None:
    lib = _default_library()
    idx = _default_index(lib)
    lib.ensure_dirs()
    idx.refresh()
    _start_refresh_thread(idx)

    class Handler(http.server.BaseHTTPRequestHandler):
        def _json(self, status: int, body: dict | list) -> None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            try:
                if self.path == "/health":
                    return self._json(200, {"ok": True})
                if self.path == "/api/jobs":
                    return self._json(200, _list_jobs(lib, idx))
                if self.path.startswith("/api/jobs/"):
                    job_id = unquote(self.path[len("/api/jobs/"):])
                    if not lib.exists(job_id):
                        return self._json(404, {"error": "not found"})
                    return self._json(200, _job_detail(lib.load(job_id)))
                self.send_response(404)
                self.end_headers()
            except Exception as e:
                logger.exception("Error handling GET %s", self.path)
                try:
                    return self._json(500, {"error": "internal server error"})
                except Exception:
                    pass

        def log_message(self, fmt: str, *args) -> None:  # noqa: A003
            return

    class ThreadedServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
        allow_reuse_address = True
        daemon_threads = True

    with ThreadedServer((host, port), Handler) as server:
        print(f"prospect web listening on {host}:{port}", flush=True)
        server.serve_forever()
