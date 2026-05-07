from datetime import date

from prospect.schema import JobPosting
from prospect.store import Library, dumps, loads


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
