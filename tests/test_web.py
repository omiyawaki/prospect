from datetime import date
from pathlib import Path

from prospect.index import Index
from prospect.schema import JobPosting
from prospect.store import Library
from prospect.web import _job_detail, _job_summary, _list_jobs


def test_job_summary_uses_persisted_llm_screen_as_eligibility():
    job = JobPosting(
        job_id="ScreenedJob2026Manager",
        title="Assistant Professor in Atmospheric Science",
        institution="Example University",
        country="US",
        institution_kind="r1",
        screen_fit="skip",
        screen_confidence="high",
        screen_reason="The role is actually an operations-management appointment.",
        topic_fit="keep",
        topic_confidence="high",
    )

    summary = _job_summary(job)

    assert summary["screen_fit"] == "skip"
    assert summary["screen_confidence"] == "high"
    assert summary["eligibility"] == {
        "decision": "skip",
        "confidence": "high",
        "reasons": ["The role is actually an operations-management appointment."],
        "flags": ["llm-screen"],
    }


def test_job_detail_includes_screen_reason():
    job = JobPosting(
        job_id="ScreenedJob2026Maybe",
        title="Staff Associate II",
        institution="Lamont-Doherty Earth Observatory",
        country="US",
        institution_kind="r1",
        screen_fit="maybe",
        screen_confidence="medium",
        screen_reason="Staff-rank appointment may include research autonomy, but details are thin.",
    )

    detail = _job_detail(job)

    assert detail["screen_fit"] == "maybe"
    assert detail["screen_reason"].startswith("Staff-rank appointment")


def test_job_summary_includes_source_independent_categories():
    job = JobPosting(
        job_id="Williams2026Assistant",
        title="Assistant Professor in Environmental Studies",
        institution="Williams College",
        country="US",
        institution_kind="unknown",
    )

    summary = _job_summary(job)

    assert summary["institution_kind"] == "slac"
    assert summary["categories"] == ["slac"]


def test_list_jobs_orders_entries_by_recently_added(tmp_path: Path):
    lib = Library(tmp_path / "library")
    older = JobPosting(
        job_id="OlderJob2026Assistant",
        title="Assistant Professor",
        institution="Older University",
        country="US",
        deadline=date(2026, 12, 1),
    )
    newer = JobPosting(
        job_id="NewerJob2026Assistant",
        title="Assistant Professor",
        institution="Newer University",
        country="US",
        deadline=date(2026, 8, 1),
    )
    lib.save(older, today=date(2026, 5, 1))
    lib.save(newer, today=date(2026, 5, 3))
    idx = Index(lib, tmp_path / "index.sqlite")

    body = _list_jobs(lib, idx)

    assert [entry["job_id"] for entry in body["entries"]] == [
        "NewerJob2026Assistant",
        "OlderJob2026Assistant",
    ]
