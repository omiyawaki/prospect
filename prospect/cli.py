"""CLI entry point for Prospect."""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Iterable, Optional

from prospect.filters import evaluate, screen_verdict
from prospect.index import Index
from prospect.keys import disambiguate, generate, is_valid as job_id_is_valid
from prospect.rate_limit import HttpRateLimit, RateLimitedError, set_limiter
from prospect.schema import STATUS_ENUM, JobPosting, ValidationError, validate
from prospect.store import Library, recently_added_first


DEFAULT_LIBRARY_ROOT = Path("~/Documents/prospect").expanduser()
DEFAULT_INDEX_PATH = Path("~/Library/Caches/prospect/index.sqlite").expanduser()


def _library() -> Library:
    root = Path(os.environ.get("PROSPECT_LIBRARY", str(DEFAULT_LIBRARY_ROOT))).expanduser()
    return Library(root)


def _index_path() -> Path:
    raw = os.environ.get("PROSPECT_INDEX")
    return Path(raw).expanduser() if raw else DEFAULT_INDEX_PATH


def _index(lib: Library) -> Index:
    return Index(lib, _index_path())


def _ensure_indexed(lib: Library) -> Index:
    idx = _index(lib)
    idx.refresh()
    return idx


def _err(message: str) -> None:
    print(message, file=sys.stderr)


def _parse_date(raw: str | None) -> Optional[date]:
    if not raw:
        return None
    return date.fromisoformat(raw)


def _split_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def _fts_query(raw: str) -> str:
    words = [w for w in raw.split() if w]
    return " ".join(f'"{w.replace(chr(34), chr(34) * 2)}"*' for w in words)


def _job_to_dict(job: JobPosting) -> dict:
    data = asdict(job)
    for key in ("posted_at", "deadline", "added_at", "modified_at", "source_fetched_at"):
        value = data.get(key)
        if value is not None:
            data[key] = value.isoformat()
    data["eligibility"] = screen_verdict(job).to_dict()
    return data


def _have(command: str) -> bool:
    return shutil.which(command) is not None


def _existing_ids(idx: Index) -> set[str]:
    return {row[0] for row in idx.connect().execute("SELECT job_id FROM records")}


def _duplicate_for(job: JobPosting, idx: Index) -> Optional[str]:
    conn = idx.connect()
    if job.url:
        row = conn.execute("SELECT job_id FROM records WHERE url = ?", (job.url,)).fetchone()
        if row:
            return row[0]
    if job.source and job.external_id:
        row = conn.execute(
            "SELECT job_id FROM records WHERE source = ? AND external_id = ?",
            (job.source, job.external_id),
        ).fetchone()
        if row:
            return row[0]
    title_key = _duplicate_text_key(job.title)
    family_key = _institution_family_key(
        job.institution,
        location=job.location,
        department=job.department,
        source=job.source,
    )
    if title_key and family_key:
        rows = conn.execute(
            "SELECT job_id, title, institution, location, department, source "
            "FROM records WHERE country = ?",
            (job.country,),
        ).fetchall()
        for job_id, title, institution, location, department, source in rows:
            if title_key != _duplicate_text_key(title):
                continue
            existing_family = _institution_family_key(
                institution,
                location=location,
                department=department,
                source=source,
            )
            if family_key == existing_family:
                return job_id
    return None


def _duplicate_text_key(raw: str | None) -> str:
    if not raw:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", raw.lower())).strip()


def _institution_family_key(
    institution: str | None,
    *,
    location: str | None = None,
    department: str | None = None,
    source: str | None = None,
) -> Optional[str]:
    text = _duplicate_text_key(
        " ".join(part for part in (institution, location, department, source) if part)
    )
    words = set(text.split())
    if "lamont" in words and ("doherty" in words or "columbia" in words):
        return "columbia-lamont"
    if "ornl" in words or "oak ridge national laboratory" in text:
        return "ornl"
    if "mit" in words or "massachusetts institute of technology" in text:
        return "mit"
    return None


# ---------- commands ----------


def cmd_init(args: argparse.Namespace) -> int:
    lib = _library()
    lib.ensure_dirs()
    idx = _index(lib)
    idx.connect()
    sources_path = lib.root / "sources.yaml"
    if not sources_path.exists():
        sources_path.write_text(
            "sources:\n"
            "  - id: example-rss\n"
            "    type: rss\n"
            "    url: https://example.org/jobs.xml\n"
            "    name: Example RSS Feed\n"
            "    default_country: US\n"
            "    default_institution_kind: unknown\n",
            encoding="utf-8",
        )
    print(f"library: {lib.root}")
    print(f"index:   {_index_path()}")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    lib = _library()
    idx = _index(lib)
    idx.connect()
    year = (
        _parse_date(args.posted_at).year if args.posted_at
        else _parse_date(args.deadline).year if args.deadline
        else date.today().year
    )
    base = args.job_id or generate(args.institution, year, args.title)
    if not job_id_is_valid(base):
        _err(f"invalid job_id: {base!r}")
        return 6
    job_id = disambiguate(base, _existing_ids(idx))
    job = JobPosting(
        job_id=job_id,
        title=args.title,
        institution=args.institution,
        country=args.country,
        location=args.location or "",
        department=args.department,
        rank=args.rank,
        appointment_type=args.appointment_type,
        institution_kind=args.institution_kind,
        url=args.url,
        source=args.source,
        external_id=args.external_id,
        posted_at=_parse_date(args.posted_at),
        deadline=_parse_date(args.deadline),
        description=args.description,
        topics=_split_list(args.topics),
        tags=_split_list(args.tags),
    )
    try:
        validate(job)
    except ValidationError as e:
        _err(f"validation error: {e}")
        return 6
    duplicate = _duplicate_for(job, idx)
    if duplicate:
        print(duplicate)
        return 4
    lib.save(job)
    idx._upsert(job)
    print(job.job_id)
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    lib = _library()
    if not lib.exists(args.job_id):
        _err(f"not found: {args.job_id}")
        return 1
    job = lib.load(args.job_id)
    deterministic_verdict = evaluate(job)
    verdict = screen_verdict(job)
    print(f"{job.job_id}  [{job.status}]")
    print(f"  {job.title}")
    print(f"  {job.institution}  ({job.country})")
    if job.location:
        print(f"  location: {job.location}")
    if job.deadline:
        print(f"  deadline: {job.deadline}")
    for key in ("department", "rank", "appointment_type", "institution_kind", "url", "source"):
        value = getattr(job, key)
        if value:
            print(f"  {key}: {value}")
    label = "screen" if job.screen_fit else "eligibility"
    print(f"  {label}: {verdict.decision} ({verdict.confidence})")
    for reason in verdict.reasons:
        print(f"    - {reason}")
    if job.screen_fit and deterministic_verdict.decision != verdict.decision:
        print(
            f"  deterministic eligibility: "
            f"{deterministic_verdict.decision} ({deterministic_verdict.confidence})"
        )
    if job.topic_fit:
        print(f"  topic fit: {job.topic_fit} ({job.topic_confidence})")
        if job.topic_reason:
            print(f"    {job.topic_reason}")
    if job.description:
        print("\n" + job.description)
    if job.notes:
        print(f"\nnotes:\n{job.notes}")
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    lib = _library()
    if not lib.exists(args.job_id):
        _err(f"not found: {args.job_id}")
        return 1
    job = lib.load(args.job_id)
    if not job.url:
        _err(f"{job.job_id}: no url")
        return 1
    subprocess.run(["open", job.url], check=False)
    return 0


def cmd_edit(args: argparse.Namespace) -> int:
    lib = _library()
    if not lib.exists(args.job_id):
        _err(f"not found: {args.job_id}")
        return 1
    path = lib.path_for(args.job_id)
    subprocess.run([os.environ.get("EDITOR", "vi"), str(path)], check=False)
    try:
        job = lib.load(args.job_id)
        lib.save(job)
    except Exception as e:
        _err(f"validation error after edit: {e}")
        return 6
    _ensure_indexed(lib)
    return 0


def cmd_rm(args: argparse.Namespace) -> int:
    lib = _library()
    if not lib.exists(args.job_id):
        _err(f"not found: {args.job_id}")
        return 1
    lib.delete(args.job_id)
    _ensure_indexed(lib)
    print(f"removed {args.job_id}")
    return 0


def cmd_rename(args: argparse.Namespace) -> int:
    lib = _library()
    if not job_id_is_valid(args.new):
        _err(f"invalid job_id: {args.new!r}")
        return 6
    if not lib.exists(args.old):
        _err(f"not found: {args.old}")
        return 1
    if lib.exists(args.new):
        _err(f"target already exists: {args.new}")
        return 4
    job = lib.load(args.old)
    job.job_id = args.new
    lib.save(job)
    lib.delete(args.old)
    _ensure_indexed(lib)
    print(f"renamed {args.old} -> {args.new}")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    lib = _library()
    idx = _ensure_indexed(lib)
    hits = idx.search(_fts_query(args.query), limit=args.limit)
    if not hits:
        return 1
    lines = [
        f"{job_id}\t{title}\t{institution}\t{country}\t{deadline or ''}\t{status}\t{fit or ''}"
        for job_id, title, institution, country, deadline, status, fit in hits
    ]
    blob = "\n".join(lines)
    if _have("fzf"):
        result = subprocess.run(
            ["fzf", "--filter", args.query],
            input=blob, capture_output=True, text=True, check=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            blob = result.stdout.rstrip("\n")
    for line in blob.splitlines():
        job_id, title, institution, country, deadline, status, fit = line.split("\t")
        print(f"{job_id:<42} {country:<2} {status:<8} {fit or '-':<6} {deadline:<10} {institution[:30]:<30} {title[:80]}")
    return 0


def cmd_ls(args: argparse.Namespace) -> int:
    lib = _library()
    _ensure_indexed(lib)
    count = 0
    for job in recently_added_first(lib.iter_jobs()):
        verdict = screen_verdict(job)
        if args.country and job.country != args.country:
            continue
        if args.status and job.status != args.status:
            continue
        if args.eligible and verdict.decision == "skip":
            continue
        if args.keep and verdict.decision != "keep":
            continue
        fit = job.topic_fit or "-"
        deadline = job.deadline.isoformat() if job.deadline else ""
        print(f"{job.job_id:<42} {job.country:<2} {job.status:<8} {verdict.decision:<6} {fit:<6} {deadline:<10} {job.institution[:30]:<30} {job.title[:80]}")
        count += 1
    return 0 if count else 1


def cmd_screen(args: argparse.Namespace) -> int:
    lib = _library()
    _ensure_indexed(lib)
    rows = []
    for job in lib.iter_jobs():
        verdict = evaluate(job)
        item = {"job_id": job.job_id, "title": job.title, "institution": job.institution,
                "eligibility": verdict.to_dict()}
        rows.append(item)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for item in rows:
            v = item["eligibility"]
            print(f"{item['job_id']:<42} {v['decision']:<6} {item['institution'][:30]:<30} {item['title'][:80]}")
            if args.verbose:
                for reason in v["reasons"]:
                    print(f"  - {reason}")
    return 0


def cmd_classify(args: argparse.Namespace) -> int:
    from prospect.topic_filter import classify_job, verdict_dict

    lib = _library()
    idx = _index(lib)
    idx.connect()
    if not lib.exists(args.job_id):
        _err(f"not found: {args.job_id}")
        return 1
    job = lib.load(args.job_id)
    verdict = classify_job(job, backend=args.backend, model=args.model)
    print(json.dumps(verdict_dict(verdict), ensure_ascii=False, indent=2))
    if not args.dry_run:
        job.topic_fit = verdict.decision
        job.topic_confidence = verdict.confidence
        job.topic_reason = verdict.reason
        lib.save(job)
        idx._upsert(job)
    return 0


def cmd_classify_screen(args: argparse.Namespace) -> int:
    from prospect.screen_filter import classify_screen, verdict_dict

    lib = _library()
    idx = _index(lib)
    idx.connect()
    if not lib.exists(args.job_id):
        _err(f"not found: {args.job_id}")
        return 1
    job = lib.load(args.job_id)
    verdict = classify_screen(job, backend=args.backend, model=args.model)
    print(json.dumps(verdict_dict(verdict), ensure_ascii=False, indent=2))
    if not args.dry_run:
        job.screen_fit = verdict.decision
        job.screen_confidence = verdict.confidence
        job.screen_reason = verdict.reason
        lib.save(job)
        idx._upsert(job)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    lib = _library()
    jobs: Iterable[JobPosting]
    if args.all:
        jobs = list(lib.iter_jobs())
    else:
        selected = []
        for job_id in args.job_ids:
            if not lib.exists(job_id):
                _err(f"not found: {job_id}")
                return 1
            selected.append(lib.load(job_id))
        jobs = selected
    print(json.dumps([_job_to_dict(j) for j in jobs], ensure_ascii=False, indent=2))
    return 0


def cmd_reindex(args: argparse.Namespace) -> int:
    lib = _library()
    idx = _index(lib)
    if args.force:
        idx.rebuild()
        n = idx.connect().execute("SELECT COUNT(*) FROM records").fetchone()[0]
        print(f"rebuilt: {n} records")
    else:
        added, updated, deleted = idx.refresh()
        print(f"refreshed: +{added} added, {updated} updated, -{deleted} deleted")
    return 0


_SETTABLE = {
    "title", "institution", "country", "location", "department", "rank",
    "appointment_type", "institution_kind", "url", "source", "external_id",
    "description", "topics", "tags", "status", "screen_fit",
    "screen_confidence", "screen_reason", "topic_fit", "topic_confidence",
    "topic_reason", "notes",
}


def cmd_set(args: argparse.Namespace) -> int:
    lib = _library()
    idx = _index(lib)
    idx.connect()
    if not lib.exists(args.job_id):
        _err(f"not found: {args.job_id}")
        return 1
    job = lib.load(args.job_id)
    for pair in args.set_ or []:
        if "=" not in pair:
            _err(f"--set expects key=value, got {pair!r}")
            return 6
        key, value = pair.split("=", 1)
        if key not in _SETTABLE:
            _err(f"field not settable: {key!r}")
            return 6
        if key in {"topics", "tags"}:
            setattr(job, key, _split_list(value))
        else:
            setattr(job, key, value)
    for key in args.clear or []:
        if key not in _SETTABLE:
            _err(f"field not settable: {key!r}")
            return 6
        setattr(job, key, [] if key in {"topics", "tags"} else None)
    try:
        validate(job)
    except ValidationError as e:
        _err(f"validation error: {e}")
        return 6
    lib.save(job)
    idx._upsert(job)
    return 0


def _poll_one_source(source, args, lib, idx, counters: dict) -> None:
    """Poll one source and import its jobs, updating counters in place."""
    from prospect.screen_filter import classify_screen
    from prospect.sources import poll_source
    from prospect.topic_filter import classify_job

    jobs = poll_source(source)
    if args.limit:
        jobs = itertools.islice(jobs, args.limit)
    for job in jobs:
        year = job.posted_at.year if job.posted_at else date.today().year
        job.job_id = disambiguate(
            generate(job.institution, year, job.title),
            _existing_ids(idx),
        )
        duplicate = _duplicate_for(job, idx)
        if duplicate:
            if args.verbose:
                print(f"duplicate {duplicate}: {job.title}")
            continue
        if args.screen_backend == "none":
            screen = evaluate(job)
            job.screen_fit = screen.decision
            job.screen_confidence = screen.confidence
            job.screen_reason = "; ".join(screen.reasons)
        else:
            try:
                screen_verdict_ = classify_screen(
                    job, backend=args.screen_backend, model=args.screen_model
                )
            except Exception as e:
                counters["filter_errors"] += 1
                _err(f"screen filter failed for {job.title!r}: {e}")
                job.screen_fit = "maybe"
                job.screen_confidence = "low"
                job.screen_reason = f"screen filter failed: {e}"
            else:
                job.screen_fit = screen_verdict_.decision
                job.screen_confidence = screen_verdict_.confidence
                job.screen_reason = screen_verdict_.reason
        verdict = screen_verdict(job)
        if verdict.decision != "skip" and args.topic_backend != "none":
            try:
                topic_verdict = classify_job(
                    job, backend=args.topic_backend, model=args.topic_model
                )
            except Exception as e:
                counters["filter_errors"] += 1
                _err(f"topic filter failed for {job.title!r}: {e}")
                job.topic_fit = "maybe"
                job.topic_confidence = "low"
                job.topic_reason = f"topic filter failed: {e}"
            else:
                job.topic_fit = topic_verdict.decision
                job.topic_confidence = topic_verdict.confidence
                job.topic_reason = topic_verdict.reason
        if args.dry_run:
            topic = job.topic_fit or "-"
            print(
                f"{verdict.decision:<6} {topic:<6} "
                f"{source.id:<30} {job.institution[:30]:<30} {job.title[:90]}"
            )
            continue
        lib.save(job)
        idx._upsert(job)
        counters["imported"] += 1
        print(job.job_id)


def _poll_state_path(lib: Library) -> Path:
    return lib.root / "poll-state.json"


def _load_poll_state(lib: Library) -> dict:
    path = _poll_state_path(lib)
    if not path.is_file():
        return {"skipped_sources": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"skipped_sources": []}
    if not isinstance(data, dict):
        return {"skipped_sources": []}
    skipped = data.get("skipped_sources") or []
    if not isinstance(skipped, list):
        skipped = []
    return {"skipped_sources": skipped}


def _save_poll_state(lib: Library, skipped: list[dict]) -> None:
    path = _poll_state_path(lib)
    if not skipped:
        path.unlink(missing_ok=True)
        return
    lib.root.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"skipped_sources": skipped}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _prioritize_skipped_sources(sources, skipped_ids: set[str]):
    head = [source for source in sources if source.id in skipped_ids]
    tail = [source for source in sources if source.id not in skipped_ids]
    return head + tail


def cmd_poll(args: argparse.Namespace) -> int:
    from prospect.sources import load_sources

    lib = _library()
    idx = _index(lib)
    idx.connect()
    source_path = Path(args.sources).expanduser() if args.sources else lib.root / "sources.yaml"
    sources = load_sources(source_path)
    if args.only:
        wanted = set(args.only)
        sources = [s for s in sources if s.id in wanted]
    state = _load_poll_state(lib)
    skipped_by_id = {
        item["id"]: item
        for item in state.get("skipped_sources") or []
        if isinstance(item, dict) and item.get("id")
    }
    sources = _prioritize_skipped_sources(sources, set(skipped_by_id))
    limiter = HttpRateLimit.from_env()
    set_limiter(limiter)
    polled = False
    source_errors = 0
    source_skips = 0
    counters = {"imported": 0, "filter_errors": 0}
    try:
        for source in sources:
            polled = True
            if limiter.should_skip_url(source.url):
                error = RateLimitedError(
                    "rate-limit circuit open",
                    reason="circuit_open",
                )
                limiter.record_skip(source.id, source.url, error)
                skipped_by_id[source.id] = limiter.skipped[-1]
                source_skips += 1
                _err(f"source {source.id} skipped: rate-limit circuit open")
                continue
            try:
                with limiter.source_scope(source.id):
                    _poll_one_source(source, args, lib, idx, counters)
            except RateLimitedError as e:
                # Honour Retry-After/budget by deferring this source to the next run
                # instead of sleeping through the rest of the nightly poll.
                limiter.record_skip(source.id, source.url, e)
                skipped_by_id[source.id] = limiter.skipped[-1]
                source_skips += 1
                _err(f"source {source.id} skipped: {e}")
                continue
            except Exception as e:
                # One unreachable or rejecting source (e.g. a Workday board
                # answering 422) must not abort the rest of the poll.
                source_errors += 1
                skipped_by_id.pop(source.id, None)
                _err(f"source {source.id} failed: {type(e).__name__}: {e}")
                continue
            skipped_by_id.pop(source.id, None)
    finally:
        _save_poll_state(lib, list(skipped_by_id.values()))
        set_limiter(None)
    imported = counters["imported"]
    filter_errors = counters["filter_errors"]
    if source_errors:
        _err(f"{source_errors} of {len(sources)} sources failed")
    if source_skips:
        _err(f"{source_skips} of {len(sources)} sources deferred to next run (rate limited)")
    if filter_errors:
        _err(f"{filter_errors} postings saved as maybe after filter failure")
    if sources and source_errors == len(sources):
        return 1
    return 0 if imported or args.dry_run or polled else 1


def cmd_source_coverage(args: argparse.Namespace) -> int:
    from prospect.source_coverage import coverage_report
    from prospect.sources import load_sources

    lib = _library()
    source_path = Path(args.sources).expanduser() if args.sources else lib.root / "sources.yaml"
    report = coverage_report(load_sources(source_path))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    summary = report["summary"]
    print(
        f"total={summary['total']} direct={summary['direct']} "
        f"aggregate_only={summary['aggregate_only']} missing={summary['missing']}"
    )
    for category, counts in summary["by_category"].items():
        print(
            f"{category:<5} total={counts['total']:<3} "
            f"direct={counts['direct']:<3} "
            f"aggregate_only={counts['aggregate_only']:<3} "
            f"missing={counts['missing']:<3}"
        )
    if args.missing:
        for entry in report["entries"]:
            if entry["status"] == "missing":
                print(f"missing {entry['category']:<5} {entry['name']}")
    return 0


def cmd_discover_workday(args: argparse.Namespace) -> int:
    from prospect.source_discovery import (
        discover_workday_sources,
        load_workday_candidates,
        source_configs_to_yaml,
    )
    from prospect.sources import load_sources

    candidates = load_workday_candidates(args.candidates)
    existing_sources = load_sources(args.existing_sources) if args.existing_sources else []
    sources = discover_workday_sources(
        candidates,
        existing_sources=existing_sources,
        timeout=args.timeout,
    )
    print(source_configs_to_yaml(sources), end="")
    return 0


def cmd_tui(args: argparse.Namespace) -> int:
    from prospect.tui.app import ProspectApp

    lib = _library()
    idx = _index(lib)
    idx.connect()
    ProspectApp(lib, idx).run()
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from prospect.web import serve

    serve(host=args.host, port=args.port)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="prospect", description="academic job tracker")
    sub = p.add_subparsers(dest="command", required=True)

    initp = sub.add_parser("init", help="create the library/index directories")
    initp.set_defaults(func=cmd_init)

    addp = sub.add_parser("add", help="add a job posting manually")
    addp.add_argument("--job-id")
    addp.add_argument("--title", required=True)
    addp.add_argument("--institution", required=True)
    addp.add_argument("--country", choices=("US", "JP"), required=True)
    addp.add_argument("--location", default="")
    addp.add_argument("--department")
    addp.add_argument("--rank")
    addp.add_argument("--appointment-type")
    addp.add_argument("--institution-kind")
    addp.add_argument("--url")
    addp.add_argument("--source")
    addp.add_argument("--external-id")
    addp.add_argument("--posted-at")
    addp.add_argument("--deadline")
    addp.add_argument("--description")
    addp.add_argument("--topics")
    addp.add_argument("--tags")
    addp.set_defaults(func=cmd_add)

    info = sub.add_parser("info", help="pretty-print a job record")
    info.add_argument("job_id")
    info.set_defaults(func=cmd_info)

    openp = sub.add_parser("open", help="open the job URL")
    openp.add_argument("job_id")
    openp.set_defaults(func=cmd_open)

    editp = sub.add_parser("edit", help="open YAML in $EDITOR")
    editp.add_argument("job_id")
    editp.set_defaults(func=cmd_edit)

    rmp = sub.add_parser("rm", help="delete a job")
    rmp.add_argument("job_id")
    rmp.set_defaults(func=cmd_rm)

    renp = sub.add_parser("rename", help="rename a job id")
    renp.add_argument("old")
    renp.add_argument("new")
    renp.set_defaults(func=cmd_rename)

    sp = sub.add_parser("search", help="full-text search")
    sp.add_argument("query")
    sp.add_argument("--limit", type=int, default=50)
    sp.set_defaults(func=cmd_search)

    lsp = sub.add_parser("ls", help="list jobs")
    lsp.add_argument("--country", choices=("US", "JP"))
    lsp.add_argument("--status", choices=sorted(STATUS_ENUM))
    lsp.add_argument("--eligible", action="store_true", help="hide screen skips")
    lsp.add_argument("--keep", action="store_true", help="show only screen keeps")
    lsp.set_defaults(func=cmd_ls)

    screen = sub.add_parser("screen", help="run deterministic eligibility screen")
    screen.add_argument("--json", action="store_true")
    screen.add_argument("--verbose", action="store_true")
    screen.set_defaults(func=cmd_screen)

    classify = sub.add_parser("classify", help="LLM topic-fit classification")
    classify.add_argument("job_id")
    classify.add_argument(
        "--backend",
        choices=("consensus", "grok", "codex", "claude", "gemini"),
        default="grok",
    )
    classify.add_argument("--model")
    classify.add_argument("--dry-run", action="store_true")
    classify.set_defaults(func=cmd_classify)

    classify_screen = sub.add_parser("classify-screen", help="LLM role/institution screen")
    classify_screen.add_argument("job_id")
    classify_screen.add_argument(
        "--backend",
        choices=("consensus", "grok", "codex", "claude", "gemini"),
        default="grok",
    )
    classify_screen.add_argument("--model")
    classify_screen.add_argument("--dry-run", action="store_true")
    classify_screen.set_defaults(func=cmd_classify_screen)

    setp = sub.add_parser("set", help="set or clear fields")
    setp.add_argument("job_id")
    setp.add_argument("--set", dest="set_", action="append", metavar="key=value")
    setp.add_argument("--clear", action="append", metavar="field")
    setp.set_defaults(func=cmd_set)

    exp = sub.add_parser("export", help="export jobs as JSON")
    exp.add_argument("--all", action="store_true")
    exp.add_argument("job_ids", nargs="*")
    exp.set_defaults(func=cmd_export)

    rix = sub.add_parser("reindex", help="refresh SQLite index")
    rix.add_argument("--force", action="store_true")
    rix.set_defaults(func=cmd_reindex)

    poll = sub.add_parser("poll", help="poll configured sources")
    poll.add_argument("--sources")
    poll.add_argument("--only", action="append", help="source id; repeatable")
    poll.add_argument("--limit", type=int)
    poll.add_argument("--dry-run", action="store_true")
    poll.add_argument("--verbose", action="store_true")
    poll.add_argument(
        "--screen-backend",
        choices=("consensus", "grok", "codex", "claude", "gemini", "none"),
        default=os.environ.get("PROSPECT_SCREEN_BACKEND", "grok"),
        help="LLM role/institution screen backend; use none for deterministic fallback",
    )
    poll.add_argument("--screen-model", default=os.environ.get("PROSPECT_SCREEN_MODEL"))
    poll.add_argument(
        "--topic-backend",
        choices=("consensus", "grok", "codex", "claude", "gemini", "none"),
        default=os.environ.get("PROSPECT_TOPIC_BACKEND", "grok"),
        help="LLM topic-fit backend for non-skipped jobs; use none for source-only polling",
    )
    poll.add_argument("--topic-model", default=os.environ.get("PROSPECT_TOPIC_MODEL"))
    poll.set_defaults(func=cmd_poll)

    coverage = sub.add_parser("source-coverage", help="audit source coverage for target institution catalogs")
    coverage.add_argument("--sources")
    coverage.add_argument("--json", action="store_true")
    coverage.add_argument("--missing", action="store_true", help="also list institutions with no aggregate/direct coverage")
    coverage.set_defaults(func=cmd_source_coverage)

    discover_workday = sub.add_parser("discover-workday", help="validate Workday source candidates")
    discover_workday.add_argument("--candidates", required=True)
    discover_workday.add_argument("--existing-sources")
    discover_workday.add_argument("--timeout", type=float, default=30.0)
    discover_workday.set_defaults(func=cmd_discover_workday)

    tuip = sub.add_parser("tui", help="launch the Textual TUI")
    tuip.set_defaults(func=cmd_tui)

    srvp = sub.add_parser("serve", help="run HTTP API for prospect-mac")
    srvp.add_argument("--host", default="127.0.0.1")
    srvp.add_argument("--port", type=int, default=8776)
    srvp.set_defaults(func=cmd_serve)

    return p


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
