from prospect.filters import evaluate
from prospect.institution_data import R1_INSTITUTIONS, SLAC_INSTITUTIONS
from prospect.institutions import categories_for_job, infer_institution_kind
from prospect.schema import JobPosting


def test_catalog_contains_full_current_r1_and_slac_cohorts():
    assert len(R1_INSTITUTIONS) == 187
    assert len(SLAC_INSTITUTIONS) == 111


def test_catalog_infers_r1_from_aggregate_source_name():
    job = JobPosting(
        job_id="MIT2026Assistant",
        title="Assistant Professor in Climate Dynamics",
        institution="MIT",
        country="US",
        institution_kind="unknown",
    )

    assert infer_institution_kind(job) == "r1"
    assert categories_for_job(job) == ["r1"]
    assert evaluate(job).decision == "keep"


def test_catalog_infers_slac_from_aggregate_source_name():
    job = JobPosting(
        job_id="Williams2026Assistant",
        title="Assistant Professor in Environmental Studies",
        institution="Williams College",
        country="US",
        institution_kind="unknown",
    )

    assert infer_institution_kind(job) == "slac"
    assert categories_for_job(job) == ["slac"]
    assert evaluate(job).decision == "keep"


def test_catalog_infers_tokyo_research_institution_alias():
    job = JobPosting(
        job_id="JAMSTEC2026ResearchScientist",
        title="Research Scientist in Ocean-Atmosphere Interaction",
        institution="JAMSTEC",
        country="JP",
        location="Yokohama, Kanagawa, Japan",
        institution_kind="unknown",
    )

    assert infer_institution_kind(job) == "jp-research"
    assert categories_for_job(job) == ["tokyo"]
    assert evaluate(job).decision == "keep"


def test_kyoto_japan_job_is_not_tokyo_sidebar_category():
    job = JobPosting(
        job_id="Kyoto2026Assistant",
        title="Assistant Professor in Climate Dynamics",
        institution="Kyoto University",
        country="JP",
        location="Kyoto, Japan",
        institution_kind="jp-university",
    )

    assert categories_for_job(job) == []
