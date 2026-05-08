from prospect.filters import evaluate
from prospect.schema import JobPosting
from prospect.store import Library


def test_keeps_us_r1_assistant(lib: Library):
    verdict = evaluate(lib.load("ExampleR12026AssistantClimateDynamics"))
    assert verdict.decision == "keep"


def test_skips_teaching_only(lib: Library):
    verdict = evaluate(lib.load("TeachingCollege2026Lecturer"))
    assert verdict.decision == "skip"
    assert "teaching-only" in verdict.flags


def test_skips_us_non_r1_slac(lib: Library):
    verdict = evaluate(lib.load("RegionalState2026AssistantClimate"))
    assert verdict.decision == "skip"
    assert "institution-kind" in verdict.flags


def test_unknown_us_institution_is_maybe(lib: Library):
    verdict = evaluate(lib.load("UnknownUS2026AssistantAtmosphere"))
    assert verdict.decision == "maybe"
    assert "needs-institution-kind" in verdict.flags


def test_allows_tokyo_adjunct_exception(lib: Library):
    verdict = evaluate(lib.load("TokyoInstitute2026Adjunct"))
    assert verdict.decision == "keep"
    assert "tokyo-affiliate-exception" in verdict.flags


def test_skips_non_tokyo_adjunct(lib: Library):
    verdict = evaluate(lib.load("KyotoInstitute2026Adjunct"))
    assert verdict.decision == "skip"
    assert "affiliate-exception-failed" in verdict.flags


def test_skips_student_and_internship_roles():
    jobs = [
        JobPosting(
            job_id="Candidate",
            title="PhD Position in Groundwater Hydrology and Machine Learning",
            institution="Example University",
            country="US",
            institution_kind="r1",
        ),
        JobPosting(
            job_id="Candidate",
            title="Remote Sensing/Spatial Ecology Intern",
            institution="Example Institute",
            country="US",
            institution_kind="r1",
        ),
    ]

    for job in jobs:
        verdict = evaluate(job)
        assert verdict.decision == "skip"
        assert "trainee-role" in verdict.flags
