from datetime import date

from prospect.schema import JobPosting
from prospect.store import Library, dumps, loads, recently_added_first


def test_load_job(lib: Library):
    job = lib.load("ExampleR12026AssistantClimateDynamics")
    assert job.title == "Assistant Professor in Climate Dynamics"
    assert job.country == "US"
    assert job.institution_kind == "r1"
    assert job.deadline == date(2026, 10, 15)
    assert job.topics == ["climate dynamics", "atmospheric science"]


def test_round_trip_idempotent(lib: Library):
    job = lib.load("ExampleR12026AssistantClimateDynamics")
    assert dumps(loads(dumps(job))) == dumps(job)


def test_save_sets_dates(lib: Library):
    job = JobPosting(
        job_id="NewJob2026Assistant",
        title="Assistant Professor",
        institution="New University",
        country="US",
        institution_kind="r1",
    )
    lib.save(job, today=date(2026, 5, 6))
    loaded = lib.load("NewJob2026Assistant")
    assert loaded.added_at == date(2026, 5, 6)
    assert loaded.modified_at == date(2026, 5, 6)


def test_round_trip_preserves_llm_screen_fields():
    job = JobPosting(
        job_id="ScreenedJob2026ResearchScientist",
        title="Research Scientist",
        institution="Example University",
        country="US",
        institution_kind="r1",
        screen_fit="maybe",
        screen_confidence="medium",
        screen_reason="Role autonomy is plausible but the appointment track is underspecified.",
    )

    text = dumps(job)
    loaded = loads(text)

    assert "screen_fit: maybe" in text
    assert loaded.screen_fit == "maybe"
    assert loaded.screen_confidence == "medium"
    assert loaded.screen_reason == (
        "Role autonomy is plausible but the appointment track is underspecified."
    )


def test_recently_added_first_orders_newest_added_at_first():
    older = JobPosting(
        job_id="OlderJob2026Assistant",
        title="Assistant Professor",
        institution="Older University",
        country="US",
        added_at=date(2026, 5, 1),
    )
    newest = JobPosting(
        job_id="NewestJob2026Assistant",
        title="Assistant Professor",
        institution="Newest University",
        country="US",
        added_at=date(2026, 5, 3),
    )
    undated = JobPosting(
        job_id="UndatedJob2026Assistant",
        title="Assistant Professor",
        institution="Undated University",
        country="US",
    )

    ordered = recently_added_first([older, undated, newest])

    assert [job.job_id for job in ordered] == [
        "NewestJob2026Assistant",
        "OlderJob2026Assistant",
        "UndatedJob2026Assistant",
    ]


def test_recently_added_first_uses_stable_title_tiebreaker():
    zed = JobPosting(
        job_id="ZedJob2026Assistant",
        title="Zed Role",
        institution="Example University",
        country="US",
        added_at=date(2026, 5, 1),
    )
    alpha = JobPosting(
        job_id="AlphaJob2026Assistant",
        title="Alpha Role",
        institution="Example University",
        country="US",
        added_at=date(2026, 5, 1),
    )

    ordered = recently_added_first([zed, alpha])

    assert [job.job_id for job in ordered] == [
        "AlphaJob2026Assistant",
        "ZedJob2026Assistant",
    ]
