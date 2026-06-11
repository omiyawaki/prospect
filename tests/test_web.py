from prospect.schema import JobPosting
from prospect.web import _job_detail, _job_summary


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
