from pathlib import Path

from prospect.institutions import categories_for_job
from prospect.sources import (
    SourceConfig,
    entry_to_job,
    load_sources,
    parse_academicjobsonline_jobs,
    parse_columbia_pageup_jobs,
    parse_jamstec_jobs,
    parse_official_link_jobs,
    parse_pageup_listing_jobs,
    poll_entries,
    poll_source,
)


def test_load_sources_reads_parser_field(tmp_path: Path):
    path = tmp_path / "sources.yaml"
    path.write_text(
        """
sources:
  - id: agu-us
    type: rss
    parser: agu_madgex
    url: https://findajob.agu.org/jobsrss/?countrycode=US
    name: AGU Career Center - US jobs
""",
        encoding="utf-8",
    )

    [source] = load_sources(path)

    assert source.parser == "agu_madgex"


def test_load_sources_reads_expanded_source_defaults(tmp_path: Path):
    path = tmp_path / "sources.yaml"
    path.write_text(
        """
sources:
  - id: usnh-workday
    type: workday
    parser: workday
    url: https://usnh.wd5.myworkdayjobs.com/en-US/Careers
    name: University System of New Hampshire
    default_country: US
    default_institution_kind: r1
    default_institution: University of New Hampshire
    default_location: Durham, NH
    default_department: Earth Sciences
    search_text: climate
    include_patterns:
      - faculty|postdoc
    exclude_patterns:
      - adjunct
""",
        encoding="utf-8",
    )

    [source] = load_sources(path)

    assert source.default_institution == "University of New Hampshire"
    assert source.default_location == "Durham, NH"
    assert source.default_department == "Earth Sciences"
    assert source.search_text == "climate"
    assert source.include_patterns == ["faculty|postdoc"]
    assert source.exclude_patterns == ["adjunct"]


def test_institution_atom_parser_uses_source_defaults():
    source = SourceConfig(
        id="dartmouth-peopleadmin",
        type="rss",
        parser="institution_atom",
        url="https://searchjobs.dartmouth.edu/postings/all_jobs",
        default_country="US",
        default_institution_kind="r1",
        default_institution="Dartmouth College",
        default_location="Hanover, NH",
    )
    entry = {
        "title": "Research Scientist",
        "link": "https://searchjobs.dartmouth.edu/postings/12345",
        "id": "https://searchjobs.dartmouth.edu/postings/12345",
        "summary": "Research in climate dynamics.",
    }

    [job] = list(poll_entries([entry], source))

    assert job.institution == "Dartmouth College"
    assert job.country == "US"
    assert job.location == "Hanover, NH"
    assert job.institution_kind == "r1"
    assert categories_for_job(job) == ["r1"]


def test_institution_atom_parser_applies_source_patterns():
    source = SourceConfig(
        id="dartmouth-peopleadmin",
        type="rss",
        parser="institution_atom",
        url="https://searchjobs.dartmouth.edu/postings/all_jobs",
        default_country="US",
        default_institution_kind="r1",
        default_institution="Dartmouth College",
        include_patterns=["climate"],
        exclude_patterns=["parking"],
    )
    entries = [
        {
            "title": "Research Scientist",
            "link": "https://searchjobs.dartmouth.edu/postings/12345",
            "id": "https://searchjobs.dartmouth.edu/postings/12345",
            "summary": "Research in climate dynamics.",
        },
        {
            "title": "Parking Coordinator",
            "link": "https://searchjobs.dartmouth.edu/postings/67890",
            "id": "https://searchjobs.dartmouth.edu/postings/67890",
            "summary": "Coordinate parking during all campus weather.",
        },
        {
            "title": "Senior Director, Learning & Institutional Impact",
            "link": "https://searchjobs.dartmouth.edu/postings/99999",
            "id": "https://searchjobs.dartmouth.edu/postings/99999",
            "summary": "Assess campus climate and institutional programs.",
        },
    ]

    [job] = list(poll_entries(entries, source))

    assert job.title == "Research Scientist"


def test_agu_parser_splits_institution_from_title():
    source = SourceConfig(
        id="agu-us",
        type="rss",
        parser="agu_madgex",
        url="https://findajob.agu.org/jobsrss/?countrycode=US",
    )
    entry = {
        "title": "Massachusetts Institute of Technology: Research Scientist",
        "link": "https://findajob.agu.org/job/1",
        "id": "agu-1",
        "summary": "Climate dynamics research position.\nCambridge, Massachusetts",
    }

    job = entry_to_job(entry, source)

    assert job is not None
    assert job.institution == "Massachusetts Institute of Technology"
    assert job.title == "Research Scientist"
    assert job.location == "Cambridge, Massachusetts"
    assert job.country == "US"


def test_agu_parser_skips_entries_without_supported_location():
    source = SourceConfig(
        id="agu-us",
        type="rss",
        parser="agu_madgex",
        url="https://findajob.agu.org/jobsrss/?countrycode=US",
    )
    entry = {
        "title": "University of Alberta: Tenure-Track Cluster in Water Resources Engineering",
        "link": "https://findajob.agu.org/job/2",
        "id": "agu-2",
        "summary": "University of Alberta:\nTenure-track cluster position.\nE11 1RB",
    }

    assert entry_to_job(entry, source) is None


def test_agu_parser_does_not_treat_canada_country_code_as_california():
    source = SourceConfig(
        id="agu-us",
        type="rss",
        parser="agu_madgex",
        url="https://findajob.agu.org/jobsrss/?countrycode=US",
    )
    entry = {
        "title": "Wilfrid Laurier University: Canada Research Chair in Cold Regions Ecosystems Science",
        "link": "https://findajob.agu.org/job/3",
        "id": "agu-3",
        "summary": "Wilfrid Laurier University:\nCold regions ecosystems science.\nWaterloo (Region), Ontario (CA)",
    }

    assert entry_to_job(entry, source) is None


def test_egu_parser_skips_countries_outside_current_schema():
    source = SourceConfig(
        id="egu",
        type="rss",
        parser="egu",
        url="https://www.egu.eu/jobs/rss/",
    )
    entry = {
        "title": "Machine Learning Scientist for Weather Forecasting | Denmark | Contract",
        "link": "https://www.egu.eu/jobs/1",
        "id": "egu-1",
        "summary": "<b>Danish Meteorological Institute, Copenhagen, Denmark</b>",
    }

    assert entry_to_job(entry, source) is None


def test_egu_parser_extracts_supported_country_institution_and_location():
    source = SourceConfig(
        id="egu",
        type="rss",
        parser="egu",
        url="https://www.egu.eu/jobs/rss/",
    )
    entry = {
        "title": "Assistant Professor in Climate Dynamics | Japan | Full time",
        "link": "https://www.egu.eu/jobs/2",
        "id": "egu-2",
        "summary": "<b>Kyoto University, Kyoto, Japan</b>",
    }

    job = entry_to_job(entry, source)

    assert job is not None
    assert job.title == "Assistant Professor in Climate Dynamics"
    assert job.appointment_type == "Full time"
    assert job.institution == "Kyoto University"
    assert job.location == "Kyoto, Japan"
    assert job.country == "JP"


def test_rmets_parser_extracts_us_jobs_and_skips_uk_jobs():
    source = SourceConfig(
        id="rmets",
        type="rss",
        parser="rmets",
        url="https://jobs.rmets.org/jobs.rss",
    )
    us_entry = {
        "title": "Assistant Professor in Atmospheric Science at Example University (Boulder, CO, US)",
        "link": "https://jobs.rmets.org/job/1",
        "id": "rmets-1",
    }
    uk_entry = {
        "title": "Professor of Climate at University of East Anglia (Norwich, UK)",
        "link": "https://jobs.rmets.org/job/2",
        "id": "rmets-2",
    }

    job = entry_to_job(us_entry, source)

    assert job is not None
    assert job.title == "Assistant Professor in Atmospheric Science"
    assert job.institution == "Example University"
    assert job.location == "Boulder, CO, US"
    assert job.country == "US"
    assert entry_to_job(uk_entry, source) is None


def test_poll_entries_filters_parser_skips():
    source = SourceConfig(
        id="egu",
        type="rss",
        parser="egu",
        url="https://www.egu.eu/jobs/rss/",
    )
    entries = [
        {
            "title": "Machine Learning Scientist for Weather Forecasting | Denmark | Contract",
            "link": "https://www.egu.eu/jobs/1",
            "id": "egu-1",
        },
        {
            "title": "Assistant Professor in Climate Dynamics | United States | Tenure track",
            "link": "https://www.egu.eu/jobs/2",
            "id": "egu-2",
            "summary": "<b>Example University, Boulder, CO, United States</b>",
        },
    ]

    jobs = list(poll_entries(entries, source))

    assert len(jobs) == 1
    assert jobs[0].country == "US"


def test_columbia_pageup_parser_extracts_lamont_staff_rows():
    source = SourceConfig(
        id="columbia-lamont-staff",
        type="html",
        parser="columbia_pageup",
        url="https://opportunities.columbia.edu/jobs/search",
        default_institution_kind="r1",
    )
    html = """
<table>
  <tbody>
    <tr>
      <td class="job-search-results-title">
        <a aria-label="Title: Assistant Manager-Facilities"
           href="https://opportunities.columbia.edu/jobs/assistant-manager-facilities-lamont-doherty-earth-observatory-palisades-ny-united-states">
           Assistant Manager-Facilities
        </a>
      </td>
      <td class="job-search-results-category"><ul><li>Facilities/Maint/Trades/RealEs</li></ul></td>
      <td class="job-search-results-department"><ul><li>Lamont-Doherty Earth Observatory</li></ul></td>
      <td class="job-search-results-employment-type"><ul><li>Full Time</li></ul></td>
      <td class="job-search-results-location"><ul><li>Lamont-Doherty Earth Observatory (Palisades, NY)</li></ul></td>
      <td class="job-search-results-dropdown_field_1">Grade 11</td>
    </tr>
  </tbody>
</table>
"""

    [job] = list(parse_columbia_pageup_jobs(html, source))

    assert job.title == "Assistant Manager-Facilities"
    assert job.institution == "Lamont-Doherty Earth Observatory at Columbia University"
    assert job.department == "Lamont-Doherty Earth Observatory"
    assert job.appointment_type == "Full Time"
    assert job.location == "Lamont-Doherty Earth Observatory (Palisades, NY)"
    assert job.institution_kind == "r1"
    assert job.country == "US"
    assert job.url == (
        "https://opportunities.columbia.edu/jobs/"
        "assistant-manager-facilities-lamont-doherty-earth-observatory-palisades-ny-united-states"
    )
    assert job.external_id == "assistant-manager-facilities-lamont-doherty-earth-observatory-palisades-ny-united-states"
    assert job.tags == ["Facilities/Maint/Trades/RealEs", "Grade 11"]


def test_columbia_pageup_parser_uses_detail_json_ld_when_available():
    source = SourceConfig(
        id="columbia-lamont-staff",
        type="html",
        parser="columbia_pageup",
        url="https://opportunities.columbia.edu/jobs/search",
    )
    html = """
<table><tbody><tr>
  <td class="job-search-results-title">
    <a href="https://opportunities.columbia.edu/jobs/engineer-interm-linux-system-lamont-doherty-earth-observatory-new-york-united-states">
      Engineer-Interm Linux System
    </a>
  </td>
  <td class="job-search-results-category"><ul><li>Information Technology</li></ul></td>
  <td class="job-search-results-department"><ul><li>Lamont-Doherty Earth Observatory</li></ul></td>
  <td class="job-search-results-employment-type"><ul><li>Full Time</li></ul></td>
  <td class="job-search-results-location"><ul><li>Lamont-Doherty Earth Observatory (Palisades, NY)</li></ul></td>
  <td class="job-search-results-dropdown_field_1">Grade 12</td>
</tr></tbody></table>
"""
    detail = """
<script type="application/ld+json">
{
  "@context": "http://schema.org/",
  "@type": "JobPosting",
  "description": "<p>Position Summary</p><p>Maintain Linux systems for field science.</p>",
  "datePosted": "2026-05-07T15:29:11Z",
  "identifier": {"@type": "PropertyValue", "value": "557094"}
}
</script>
"""

    [job] = list(parse_columbia_pageup_jobs(
        html,
        source,
        detail_html_by_url={
            "https://opportunities.columbia.edu/jobs/engineer-interm-linux-system-lamont-doherty-earth-observatory-new-york-united-states": detail,
        },
    ))

    assert job.description == "Position Summary Maintain Linux systems for field science."
    assert job.posted_at.isoformat() == "2026-05-07"
    assert job.external_id == "557094"


def test_poll_source_dispatches_columbia_pageup(monkeypatch):
    source = SourceConfig(
        id="columbia-lamont-staff",
        type="html",
        parser="columbia_pageup",
        url="https://opportunities.columbia.edu/jobs/search",
    )
    html = """
<table><tbody><tr>
  <td class="job-search-results-title">
    <a href="https://opportunities.columbia.edu/jobs/procurement-analyst-lamont-doherty-earth-observatory-palisades-ny-united-states">
      Procurement Analyst
    </a>
  </td>
  <td class="job-search-results-category"><ul><li>Finance/Accounting</li></ul></td>
  <td class="job-search-results-department"><ul><li>EIS Climate School Admin</li></ul></td>
  <td class="job-search-results-employment-type"><ul><li>Full Time</li></ul></td>
  <td class="job-search-results-location"><ul><li>Lamont-Doherty Earth Observatory (Palisades, NY)</li></ul></td>
  <td class="job-search-results-dropdown_field_1">Grade 11</td>
</tr></tbody></table>
"""
    monkeypatch.setattr("prospect.sources._fetch_text", lambda url, timeout=30.0: html)

    [job] = list(poll_source(source))

    assert job.title == "Procurement Analyst"
    assert job.department == "EIS Climate School Admin"


def test_columbia_pageup_detail_fetch_uses_source_host(monkeypatch):
    source = SourceConfig(
        id="columbia-lamont-staff",
        type="html",
        parser="columbia_pageup",
        url="https://8yhdemmdqh.be5869cde785f498140e5287ea244b7c.careersite.pageuppeople.com/jobs/search",
    )
    public_url = (
        "https://opportunities.columbia.edu/jobs/"
        "assistant-manager-facilities-lamont-doherty-earth-observatory-palisades-ny-united-states"
    )
    source_detail_url = (
        "https://8yhdemmdqh.be5869cde785f498140e5287ea244b7c.careersite.pageuppeople.com/jobs/"
        "assistant-manager-facilities-lamont-doherty-earth-observatory-palisades-ny-united-states"
    )
    search_html = f"""
<table><tbody><tr>
  <td class="job-search-results-title"><a href="{public_url}">Assistant Manager-Facilities</a></td>
  <td class="job-search-results-location"><ul><li>Lamont-Doherty Earth Observatory (Palisades, NY)</li></ul></td>
</tr></tbody></table>
"""
    detail_html = """
<script type="application/ld+json">
{"@type":"JobPosting","description":"<p>Facilities role.</p>","datePosted":"2026-05-07T15:29:11Z"}
</script>
"""
    fetched = []

    def fetch(url, timeout=30.0):
        fetched.append(url)
        if url == source.url:
            return search_html
        if url == source_detail_url:
            return detail_html
        raise AssertionError(f"unexpected fetch URL: {url}")

    monkeypatch.setattr("prospect.sources._fetch_text", fetch)

    [job] = list(poll_source(source))

    assert fetched == [source.url, source_detail_url]
    assert job.url == public_url
    assert job.description == "Facilities role."


def test_columbia_pageup_sitemap_polls_lamont_detail_pages(monkeypatch):
    source = SourceConfig(
        id="columbia-lamont-staff",
        type="html",
        parser="columbia_pageup_sitemap",
        url="https://8yhdemmdqh.be5869cde785f498140e5287ea244b7c.careersite.pageuppeople.com/sitemap.xml",
        default_institution_kind="r1",
    )
    public_url = (
        "https://opportunities.columbia.edu/jobs/"
        "engineer-interm-linux-system-lamont-doherty-earth-observatory-new-york-united-states"
    )
    source_detail_url = (
        "https://8yhdemmdqh.be5869cde785f498140e5287ea244b7c.careersite.pageuppeople.com/jobs/"
        "engineer-interm-linux-system-lamont-doherty-earth-observatory-new-york-united-states"
    )
    sitemap = f"""
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>{public_url}</loc><lastmod>2026-05-07</lastmod></url>
  <url><loc>https://opportunities.columbia.edu/jobs/example-morningside-new-york-united-states</loc></url>
</urlset>
"""
    detail_html = """
<script type="application/ld+json">
{
  "@type": "JobPosting",
  "title": "Engineer-Interm Linux System",
  "description": "<p>Support scientific Linux systems.</p>",
  "datePosted": "2026-05-07T15:29:11Z",
  "validThrough": "2026-08-06T17:29:52Z",
  "employmentType": "FULL_TIME",
  "identifier": {"@type": "PropertyValue", "value": "558233"},
  "jobLocation": [{
    "@type": "Place",
    "address": {
      "@type": "PostalAddress",
      "addressLocality": "Lamont-Doherty Earth Observatory (Palisades, NY)",
      "addressCountry": "US"
    }
  }]
}
</script>
"""

    def fetch(url, timeout=30.0):
        if url == source.url:
            return sitemap
        if url == source_detail_url:
            return detail_html
        raise AssertionError(f"unexpected fetch URL: {url}")

    monkeypatch.setattr("prospect.sources._fetch_text", fetch)

    [job] = list(poll_source(source))

    assert job.title == "Engineer-Interm Linux System"
    assert job.institution == "Lamont-Doherty Earth Observatory at Columbia University"
    assert job.department == "Lamont-Doherty Earth Observatory"
    assert job.location == "Lamont-Doherty Earth Observatory (Palisades, NY)"
    assert job.appointment_type == "Full Time"
    assert job.country == "US"
    assert job.posted_at.isoformat() == "2026-05-07"
    assert job.deadline.isoformat() == "2026-08-06"
    assert job.external_id == "558233"
    assert job.url == public_url


def test_columbia_pageup_sitemap_uses_readable_slug_title_without_detail(monkeypatch):
    source = SourceConfig(
        id="columbia-lamont-staff",
        type="html",
        parser="columbia_pageup_sitemap",
        url="https://8yhdemmdqh.be5869cde785f498140e5287ea244b7c.careersite.pageuppeople.com/sitemap.xml",
    )
    public_url = (
        "https://opportunities.columbia.edu/jobs/"
        "assistant-manager-facilities-lamont-doherty-earth-observatory-palisades-ny-united-states"
    )
    sitemap = f"""
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>{public_url}</loc></url>
</urlset>
"""

    def fetch(url, timeout=30.0):
        if url == source.url:
            return sitemap
        return ""

    monkeypatch.setattr("prospect.sources._fetch_text", fetch)
    monkeypatch.setattr("prospect.sources.time.sleep", lambda seconds: None)

    [job] = list(poll_source(source))

    assert job.title == "Assistant Manager Facilities"


def test_parse_pageup_listing_uses_source_defaults_and_filters():
    source = SourceConfig(
        id="kenyon-pageup",
        type="html",
        parser="pageup_listing",
        url="https://careers.pageuppeople.com/695/cw/en-us/listing/",
        default_country="US",
        default_institution_kind="slac",
        default_institution="Kenyon College",
        default_location="Gambier, OH",
        include_patterns=["climate"],
        exclude_patterns=["parking"],
    )
    html = """
<tbody id="search-results-content">
  <tr>
    <td>
      <a class="job-link" href="/695/cw/en-us/job/493331/assistant-professor-of-climate-dynamics">
        Assistant Professor of Climate Dynamics
      </a>
    </td>
    <td><span class="location">Gambier, OH</span></td>
    <td class="closing-date">Jul 10 2026</td>
  </tr>
  <tr class="summary">
    <td colspan="3">Research and teaching in climate dynamics.</td>
  </tr>
  <tr>
    <td>
      <a class="job-link" href="/695/cw/en-us/job/493332/parking-coordinator">
        Parking Coordinator
      </a>
    </td>
    <td><span class="location">Gambier, OH</span></td>
    <td class="closing-date">Aug 1 2026</td>
  </tr>
  <tr class="summary">
    <td colspan="3">Coordinate campus climate survey logistics.</td>
  </tr>
</tbody>
"""

    [job] = list(parse_pageup_listing_jobs(html, source))

    assert job.title == "Assistant Professor of Climate Dynamics"
    assert job.institution == "Kenyon College"
    assert job.country == "US"
    assert job.location == "Gambier, OH"
    assert job.institution_kind == "slac"
    assert job.url == (
        "https://careers.pageuppeople.com/695/cw/en-us/job/493331/"
        "assistant-professor-of-climate-dynamics"
    )
    assert job.external_id == "assistant-professor-of-climate-dynamics"
    assert job.deadline.isoformat() == "2026-07-10"
    assert job.description == "Research and teaching in climate dynamics."


def test_parse_pageup_listing_supports_list_template():
    source = SourceConfig(
        id="kansas-state-pageup",
        type="html",
        parser="pageup_listing",
        url="https://careers.pageuppeople.com/742/fb/en-us/listing/",
        default_country="US",
        default_institution_kind="r1",
        default_institution="Kansas State University",
        default_location="Manhattan, KS",
        include_patterns=["climate"],
        exclude_patterns=["custodial"],
    )
    html = """
<ul id="search-results-content">
  <li>
    <a class="job-link" href="/742/fb/en-us/job/520057/custodial-specialist-senior">
      Custodial Specialist Senior
    </a>
    <p>Maintain the campus climate for students and staff.</p>
  </li>
  <li>
    <a class="job-link" href="/742/fb/en-us/job/513904/fellow-post-doc">
      Fellow (Post Doc)
    </a>
    <p>The Department of Entomology seeks a Fellow Post Doc for climate-related crop research.</p>
  </li>
</ul>
"""

    [job] = list(parse_pageup_listing_jobs(html, source))

    assert job.title == "Fellow (Post Doc)"
    assert job.institution == "Kansas State University"
    assert job.location == "Manhattan, KS"
    assert job.url == "https://careers.pageuppeople.com/742/fb/en-us/job/513904/fellow-post-doc"
    assert job.description == (
        "The Department of Entomology seeks a Fellow Post Doc for climate-related crop research."
    )


def test_poll_source_dispatches_pageup_listing_and_paginates(monkeypatch):
    source = SourceConfig(
        id="udel-pageup",
        type="html",
        parser="pageup_listing",
        url="https://careers.udel.edu/en-us/listing/",
        default_country="US",
        default_institution_kind="r1",
        default_institution="University of Delaware",
        include_patterns=["climate|ocean"],
    )
    page1 = """
<tbody id="search-results-content">
  <tr>
    <td><a class="job-link" href="/en-us/job/503285/research-scientist">Research Scientist</a></td>
    <td><span class="location">Newark, DE</span></td>
    <td class="closing-date"></td>
  </tr>
  <tr class="summary"><td colspan="3">Ocean and climate observations.</td></tr>
</tbody>
<a href="/en-us/listing/?page=2&page-items=20" class="more-link button">More Jobs</a>
"""
    page2 = """
<tbody id="search-results-content">
  <tr>
    <td><a class="job-link" href="/en-us/job/503286/project-scientist">Project Scientist</a></td>
    <td><span class="location">Lewes, DE</span></td>
    <td class="closing-date">Jul 31 2026</td>
  </tr>
  <tr class="summary"><td colspan="3">Coastal climate impacts.</td></tr>
</tbody>
"""
    seen = []

    def fetch_text(url, timeout=30.0):
        seen.append(url)
        if url == source.url:
            return page1
        if url == "https://careers.udel.edu/en-us/listing/?page=2&page-items=20":
            return page2
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr("prospect.sources._fetch_text", fetch_text)

    jobs = list(poll_source(source))

    assert seen == [
        "https://careers.udel.edu/en-us/listing/",
        "https://careers.udel.edu/en-us/listing/?page=2&page-items=20",
    ]
    assert [job.title for job in jobs] == ["Research Scientist", "Project Scientist"]
    assert jobs[1].deadline.isoformat() == "2026-07-31"


def test_poll_source_dispatches_workday_and_fetches_detail(monkeypatch):
    source = SourceConfig(
        id="usnh-workday",
        type="workday",
        parser="workday",
        url="https://usnh.wd5.myworkdayjobs.com/en-US/Careers",
        name="University System of New Hampshire",
        default_institution="University of New Hampshire",
        default_institution_kind="r1",
    )
    seen = []

    def fetch_json(url, timeout=30.0, payload=None):
        seen.append((url, payload))
        if url == "https://usnh.wd5.myworkdayjobs.com/wday/cxs/usnh/Careers/jobs":
            return {
                "total": 1,
                "jobPostings": [{
                    "title": "Assistant Professor of Climate Dynamics",
                    "externalPath": "/job/University-of-New-Hampshire--Main-Campus/Assistant-Professor_JR1234",
                    "timeType": "Full time",
                    "locationsText": "University of New Hampshire - Main Campus",
                    "bulletFields": ["JR1234"],
                }],
            }
        if url == (
            "https://usnh.wd5.myworkdayjobs.com/wday/cxs/usnh/Careers/"
            "job/University-of-New-Hampshire--Main-Campus/Assistant-Professor_JR1234"
        ):
            return {
                "jobPostingInfo": {
                    "title": "Assistant Professor of Climate Dynamics",
                    "jobDescription": "<p>Research and teaching in climate dynamics.</p>",
                    "location": "University of New Hampshire - Main Campus",
                    "startDate": "2026-06-01",
                    "timeType": "Full time",
                    "jobReqId": "JR1234",
                    "externalUrl": (
                        "https://usnh.wd5.myworkdayjobs.com/en-US/Careers/"
                        "job/University-of-New-Hampshire--Main-Campus/Assistant-Professor_JR1234"
                    ),
                    "country": {"descriptor": "United States of America", "alpha2Code": "US"},
                },
            }
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr("prospect.sources._fetch_json", fetch_json)

    [job] = list(poll_source(source))

    assert seen[0][1] == {
        "appliedFacets": {},
        "limit": 20,
        "offset": 0,
        "searchText": "",
    }
    assert job.title == "Assistant Professor of Climate Dynamics"
    assert job.institution == "University of New Hampshire"
    assert job.location == "University of New Hampshire - Main Campus"
    assert job.appointment_type == "Full time"
    assert job.institution_kind == "r1"
    assert job.country == "US"
    assert job.external_id == "JR1234"
    assert job.posted_at.isoformat() == "2026-06-01"
    assert job.description == "Research and teaching in climate dynamics."


def test_poll_source_dispatches_myworkdaysite_recruiting_url(monkeypatch):
    source = SourceConfig(
        id="upenn-workday",
        type="workday",
        parser="workday",
        url="https://wd1.myworkdaysite.com/en-US/recruiting/upenn/careers-at-penn",
        name="University of Pennsylvania",
        default_institution="University of Pennsylvania",
        default_institution_kind="r1",
    )
    seen = []

    def fetch_json(url, timeout=30.0, payload=None):
        seen.append((url, payload))
        if url == "https://wd1.myworkdaysite.com/wday/cxs/upenn/careers-at-penn/jobs":
            return {
                "total": 1,
                "jobPostings": [{
                    "title": "Research Specialist",
                    "externalPath": "/job/Philadelphia/Research-Specialist_JR001",
                    "locationsText": "Philadelphia, PA",
                }],
            }
        if url == (
            "https://wd1.myworkdaysite.com/wday/cxs/upenn/careers-at-penn/"
            "job/Philadelphia/Research-Specialist_JR001"
        ):
            return {
                "jobPostingInfo": {
                    "title": "Research Specialist",
                    "jobDescription": "<p>Support climate research.</p>",
                    "location": "Philadelphia, PA",
                    "jobReqId": "JR001",
                },
            }
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr("prospect.sources._fetch_json", fetch_json)

    [job] = list(poll_source(source))

    assert seen[0][0] == "https://wd1.myworkdaysite.com/wday/cxs/upenn/careers-at-penn/jobs"
    assert job.title == "Research Specialist"
    assert job.url == (
        "https://wd1.myworkdaysite.com/en-US/recruiting/upenn/careers-at-penn/"
        "job/Philadelphia/Research-Specialist_JR001"
    )


def test_poll_source_dispatches_oracle_cloud_and_fetches_detail(monkeypatch):
    source = SourceConfig(
        id="baylor-oracle",
        type="oracle_cloud",
        parser="oracle_cloud",
        url="https://ejof.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/BaylorCareers/jobs",
        default_country="US",
        default_institution_kind="r1",
        default_institution="Baylor University",
        default_location="Waco, TX",
        include_patterns=["climate"],
        exclude_patterns=["parking"],
    )
    html = """
<html>
  <head>
    <base href="/hcmUI/CandidateExperience/en/sites/BaylorCareers"
      data-apibaseurl="https://ejof.fa.us2.oraclecloud.com:443"
      data-sitenumber="CX">
  </head>
</html>
"""
    seen_json = []

    def fetch_text(url, timeout=30.0):
        assert url == source.url
        return html

    def fetch_json(url, timeout=30.0, payload=None):
        seen_json.append(url)
        if url.startswith(
            "https://ejof.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/"
            "recruitingCEJobRequisitions?"
        ):
            return {
                "items": [{
                    "TotalJobsCount": 2,
                    "requisitionList": [
                        {
                            "Id": "20566",
                            "Title": "Assistant Professor of Climate Dynamics",
                            "PrimaryLocation": "Waco, TX, United States",
                            "PrimaryLocationCountry": "US",
                            "ShortDescriptionStr": "Teach climate dynamics.",
                            "PostedDate": "2026-06-09",
                            "PostingEndDate": "2026-08-01",
                        },
                        {
                            "Id": "20567",
                            "Title": "Parking Coordinator",
                            "PrimaryLocation": "Waco, TX, United States",
                            "PrimaryLocationCountry": "US",
                            "ShortDescriptionStr": "Coordinate parking.",
                        },
                    ],
                }],
                "count": 1,
            }
        if url.startswith(
            "https://ejof.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/"
            "recruitingCEJobRequisitionDetails?"
        ) and "Id%3D20566" in url:
            return {
                "items": [{
                    "Id": "20566",
                    "Title": "Assistant Professor of Climate Dynamics",
                    "PrimaryLocation": "Waco, TX, United States",
                    "PrimaryLocationCountry": "US",
                    "JobSchedule": "Full time",
                    "Department": "Earth Sciences",
                    "ExternalPostedStartDate": "2026-06-09T14:35:18+00:00",
                    "ExternalPostedEndDate": "2026-08-01T00:00:00+00:00",
                    "ExternalDescriptionStr": "<p>Research and teaching in climate dynamics.</p>",
                }],
            }
        if url.startswith(
            "https://ejof.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/"
            "recruitingCEJobRequisitionDetails?"
        ) and "Id%3D20567" in url:
            return {
                "items": [{
                    "Id": "20567",
                    "Title": "Parking Coordinator",
                    "PrimaryLocation": "Waco, TX, United States",
                    "PrimaryLocationCountry": "US",
                    "ExternalDescriptionStr": "<p>Coordinate campus climate surveys.</p>",
                }],
            }
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr("prospect.sources._fetch_text", fetch_text)
    monkeypatch.setattr("prospect.sources._fetch_json", fetch_json)

    [job] = list(poll_source(source))

    assert "finder=findReqs" in seen_json[0]
    assert "siteNumber%3DCX" in seen_json[0]
    assert "expand=requisitionList" in seen_json[0]
    assert job.title == "Assistant Professor of Climate Dynamics"
    assert job.institution == "Baylor University"
    assert job.department == "Earth Sciences"
    assert job.appointment_type == "Full time"
    assert job.country == "US"
    assert job.location == "Waco, TX, United States"
    assert job.url == (
        "https://ejof.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/"
        "BaylorCareers/job/20566"
    )
    assert job.external_id == "20566"
    assert job.posted_at.isoformat() == "2026-06-09"
    assert job.deadline.isoformat() == "2026-08-01"
    assert job.description == "Research and teaching in climate dynamics."


def test_workday_filters_after_detail_fetch(monkeypatch):
    source = SourceConfig(
        id="usnh-workday",
        type="workday",
        parser="workday",
        url="https://usnh.wd5.myworkdayjobs.com/Careers",
        default_institution="University of New Hampshire",
        include_patterns=["climate"],
    )
    seen = []

    def fetch_json(url, timeout=30.0, payload=None):
        seen.append(url)
        if url == "https://usnh.wd5.myworkdayjobs.com/wday/cxs/usnh/Careers/jobs":
            return {
                "total": 3,
                "jobPostings": [
                    {
                        "title": "Assistant Professor",
                        "externalPath": "/job/Durham/Assistant-Professor_JR1",
                        "locationsText": "Durham, NH",
                    },
                    {
                        "title": "Parking Coordinator",
                        "externalPath": "/job/Durham/Parking-Coordinator_JR2",
                        "locationsText": "Durham, NH",
                    },
                    {
                        "title": "Medical Assistant",
                        "externalPath": "/job/Durham/Medical-Assistant_JR3",
                        "locationsText": "Durham, NH",
                    },
                ],
            }
        if url.endswith("/job/Durham/Assistant-Professor_JR1"):
            return {
                "jobPostingInfo": {
                    "title": "Assistant Professor",
                    "jobDescription": "<p>Research and teaching in climate dynamics.</p>",
                    "location": "Durham, NH",
                    "jobReqId": "JR1",
                },
            }
        if url.endswith("/job/Durham/Parking-Coordinator_JR2"):
            return {
                "jobPostingInfo": {
                    "title": "Parking Coordinator",
                    "jobDescription": "<p>Manage campus parking logistics.</p>",
                    "location": "Durham, NH",
                    "jobReqId": "JR2",
                },
            }
        if url.endswith("/job/Durham/Medical-Assistant_JR3"):
            return {
                "jobPostingInfo": {
                    "title": "Medical Assistant",
                    "jobDescription": "<p>Support clinic operations in an inclusive climate.</p>",
                    "location": "Durham, NH",
                    "jobReqId": "JR3",
                },
            }
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr("prospect.sources._fetch_json", fetch_json)

    jobs = list(poll_source(source))

    [job] = jobs
    assert job.title == "Assistant Professor"
    assert job.external_id == "JR1"
    assert seen == [
        "https://usnh.wd5.myworkdayjobs.com/wday/cxs/usnh/Careers/jobs",
        "https://usnh.wd5.myworkdayjobs.com/wday/cxs/usnh/Careers/job/Durham/Assistant-Professor_JR1",
        "https://usnh.wd5.myworkdayjobs.com/wday/cxs/usnh/Careers/job/Durham/Parking-Coordinator_JR2",
        "https://usnh.wd5.myworkdayjobs.com/wday/cxs/usnh/Careers/job/Durham/Medical-Assistant_JR3",
    ]


def test_poll_source_dispatches_jobposting_sitemap(monkeypatch):
    source = SourceConfig(
        id="example-sitemap",
        type="sitemap",
        parser="jobposting_jsonld",
        url="https://example.edu/sitemap.xml",
        default_country="US",
        default_institution_kind="slac",
        default_institution="Example College",
        include_patterns=["jobs"],
    )
    public_url = "https://example.edu/jobs/assistant-professor-climate"
    sitemap = f"""
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>{public_url}</loc></url>
  <url><loc>https://example.edu/news/story</loc></url>
</urlset>
"""
    detail = """
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@graph": [
    {"@type": "Organization", "name": "Example College"},
    {
      "@type": ["JobPosting"],
      "title": "Assistant Professor of Climate Science",
      "description": "<p>Teach climate science and advise students.</p>",
      "datePosted": "2026-05-20",
      "validThrough": "2026-10-01",
      "employmentType": "FULL_TIME",
      "identifier": {"value": "FAC-9"},
      "hiringOrganization": {"name": "Example College"},
      "jobLocation": {
        "@type": "Place",
        "address": {
          "@type": "PostalAddress",
          "addressLocality": "Exampletown",
          "addressRegion": "MA",
          "addressCountry": "US"
        }
      }
    }
  ]
}
</script>
"""

    def fetch_text(url, timeout=30.0):
        if url == source.url:
            return sitemap
        if url == public_url:
            return detail
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr("prospect.sources._fetch_text", fetch_text)

    [job] = list(poll_source(source))

    assert job.title == "Assistant Professor of Climate Science"
    assert job.institution == "Example College"
    assert job.location == "Exampletown, MA, US"
    assert job.appointment_type == "Full Time"
    assert job.institution_kind == "slac"
    assert job.country == "US"
    assert job.external_id == "FAC-9"
    assert job.posted_at.isoformat() == "2026-05-20"
    assert job.deadline.isoformat() == "2026-10-01"
    assert job.description == "Teach climate science and advise students."


def test_official_html_links_parser_imports_matching_recruitment_links():
    source = SourceConfig(
        id="aist-recruitment",
        type="html",
        parser="official_links",
        url="https://example.jp/recruit/",
        default_country="JP",
        default_institution_kind="jp-research",
        default_institution="National Institute of Advanced Industrial Science and Technology",
        default_location="Kashiwa, Chiba, Japan",
        include_patterns=["Research Scientist|JREC-IN"],
        exclude_patterns=["administrative"],
    )
    html = """
<main>
  <a href="/jobs/admin.html">Administrative staff</a>
  <a href="/jobs/energy.html">Outstanding Research Scientist (Energy and Environment)</a>
  <a href="https://jrecin.jst.go.jp/seek/SeekJorDetail?id=D126040156">JREC-IN Portal</a>
  <a href="/recruit/"></a>
</main>
"""

    jobs = list(parse_official_link_jobs(html, source))

    assert [job.title for job in jobs] == [
        "Outstanding Research Scientist (Energy and Environment)",
        "JREC-IN Portal",
    ]
    assert [job.country for job in jobs] == ["JP", "JP"]
    assert jobs[0].institution_kind == "jp-research"
    assert jobs[0].location == "Kashiwa, Chiba, Japan"
    assert jobs[0].url == "https://example.jp/jobs/energy.html"
    assert jobs[1].url == "https://jrecin.jst.go.jp/seek/SeekJorDetail?id=D126040156"

    source.include_patterns = ["recruit"]
    [job] = list(parse_official_link_jobs(html, source))
    assert job.title == "Recruit"
    assert job.url == "https://example.jp/recruit/"


def test_jamstec_json_parser_imports_open_research_positions_only():
    source = SourceConfig(
        id="jamstec-json",
        type="json",
        parser="jamstec_jobs",
        url="https://www.jamstec.go.jp/assets/json/job-list.json",
        default_country="JP",
        default_institution_kind="jp-research",
        default_institution="Japan Agency for Marine-Earth Science and Technology",
        default_location="Yokohama, Kanagawa, Japan",
    )
    data = {
        "jobList": {
            "en": [
                {
                    "sectionName": "List of positions",
                    "list": [
                        {
                            "occupationName": "Researcher",
                            "jobs": [
                                {
                                    "occupation": "Researcher or Researcher (II) (OCEAN99)",
                                    "department": "Research Institute for Global Change",
                                    "deadline": "2099/07/12",
                                    "link": "/recruit/e/details/ocean20990712/",
                                },
                                {
                                    "occupation": "Postdoctoral Researcher (OLD)",
                                    "department": "Expired group",
                                    "deadline": "2000/01/01",
                                    "link": "/recruit/e/details/old/",
                                },
                            ],
                        },
                        {
                            "occupationName": "Early-Career Researchers",
                            "description": "Tenure-track researcher recruitment",
                            "jobs": [],
                            "href": "/recruit/e/details/early20991231/",
                        },
                    ],
                }
            ]
        }
    }

    jobs = list(parse_jamstec_jobs(data, source))

    assert [job.title for job in jobs] == [
        "Researcher or Researcher (II) (OCEAN99)",
        "Early-Career Researchers",
    ]
    assert jobs[0].department == "Research Institute for Global Change"
    assert jobs[0].deadline.isoformat() == "2099-07-12"
    assert jobs[0].url == "https://www.jamstec.go.jp/recruit/e/details/ocean20990712/"
    assert jobs[1].description == "Tenure-track researcher recruitment"


def test_poll_source_dispatches_official_links(monkeypatch):
    source = SourceConfig(
        id="official-links",
        type="html",
        parser="official_links",
        url="https://example.jp/recruit/",
        default_country="JP",
        default_institution_kind="jp-research",
        default_institution="National Institute for Environmental Studies",
        default_location="Tsukuba, Ibaraki, Japan",
        include_patterns=["Researcher"],
    )
    html = '<a href="/jobs/researcher.html">Researcher Recruitment</a>'
    monkeypatch.setattr("prospect.sources._fetch_text", lambda url, timeout=30.0: html)

    [job] = list(poll_source(source))

    assert job.title == "Researcher Recruitment"
    assert job.institution_kind == "jp-research"
    assert job.url == "https://example.jp/jobs/researcher.html"


def test_poll_source_dispatches_princeton_acadhire(monkeypatch):
    source = SourceConfig(
        id="princeton-acadhire",
        type="html",
        parser="princeton_acadhire",
        url="https://puwebp.princeton.edu/AcadHire/apply/",
        default_country="US",
        default_institution_kind="r1",
        default_institution="Princeton University",
        default_location="Princeton, NJ",
        include_patterns=["climate|earth|geoscience"],
        exclude_patterns=["administrator"],
    )
    html = """
<table>
  <tr><td>
    <div>
      <span class="jobTitle">Postdoctoral Research Associate</span>
      <a href="/AcadHire/apply/application.xhtml?listingId=39502" class="btn btn-primary">Apply</a>
    </div>
    <div>D-26-GEO-00001 | Geosciences | Research | Listing Published 08/01/2025 | Last Updated 05/14/2026 | Posting Expires 08/01/2099 11:59 PM, EDT</div>
    <pre class="listing-description">Work on climate and earth system science.</pre>
  </td></tr>
  <tr><td>
    <div>
      <span class="jobTitle">Department Administrator</span>
      <a href="/AcadHire/apply/application.xhtml?listingId=39503" class="btn btn-primary">Apply</a>
    </div>
    <div>D-26-ADM-00001 | Administration | Staff | Posting Expires 09/01/2099 11:59 PM, EDT</div>
    <pre class="listing-description">Coordinate earth science office operations.</pre>
  </td></tr>
</table>
"""
    monkeypatch.setattr("prospect.sources._fetch_text", lambda url, timeout=30.0: html)

    [job] = list(poll_source(source))

    assert job.title == "Postdoctoral Research Associate"
    assert job.institution == "Princeton University"
    assert job.department == "Geosciences"
    assert job.institution_kind == "r1"
    assert job.url == "https://puwebp.princeton.edu/AcadHire/apply/application.xhtml?listingId=39502"
    assert job.posted_at.isoformat() == "2025-08-01"
    assert job.deadline.isoformat() == "2099-08-01"
    assert job.description == "Work on climate and earth system science."


def test_poll_source_dispatches_icims_jobs_and_paginates(monkeypatch):
    source = SourceConfig(
        id="emory-icims",
        type="html",
        parser="icims_jobs",
        url="https://faculty-emory.icims.com/jobs/search?in_iframe=1",
        default_country="US",
        default_institution_kind="r1",
        default_institution="Emory University",
        default_location="Atlanta, GA",
        include_patterns=["climate"],
        exclude_patterns=["administrator"],
    )
    page1 = """
<link rel="next" href="https://faculty-emory.icims.com/jobs/search?pr=1&amp;in_iframe=1" />
<li class="iCIMS_JobCardItem">
  <a href="https://faculty-emory.icims.com/jobs/167536/assistant-clinical-professor/job?in_iframe=1">
    <h3>Assistant Clinical Professor</h3>
  </a>
  <div class="description">Teach clinical medicine.</div>
  <dt class="iCIMS_JobHeaderField">Job Number</dt><dd class="iCIMS_JobHeaderData"><span>167536</span></dd>
  <dt class="iCIMS_JobHeaderField">Department</dt><dd class="iCIMS_JobHeaderData"><span>SOM: Medicine</span></dd>
  <dt class="iCIMS_JobHeaderField">Campus Location (For Posting) : Location</dt><dd class="iCIMS_JobHeaderData"><span>US-GA-Atlanta</span></dd>
</li>
"""
    page2 = """
<li class="iCIMS_JobCardItem">
  <a href="https://faculty-emory.icims.com/jobs/167777/research-scientist/job?in_iframe=1">
    <h3>Research Scientist</h3>
  </a>
  <div class="description">Analyze climate and health impacts.</div>
  <dt class="iCIMS_JobHeaderField">Job Number</dt><dd class="iCIMS_JobHeaderData"><span>167777</span></dd>
  <dt class="iCIMS_JobHeaderField">Department</dt><dd class="iCIMS_JobHeaderData"><span>Environmental Health</span></dd>
  <dt class="iCIMS_JobHeaderField">Campus Location (For Posting) : Location</dt><dd class="iCIMS_JobHeaderData"><span>US-GA-Atlanta</span></dd>
</li>
"""
    seen = []

    def fetch_text(url, timeout=30.0):
        seen.append(url)
        if url == source.url:
            return page1
        if url == "https://faculty-emory.icims.com/jobs/search?pr=1&in_iframe=1":
            return page2
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr("prospect.sources._fetch_text", fetch_text)

    [job] = list(poll_source(source))

    assert seen == [
        "https://faculty-emory.icims.com/jobs/search?in_iframe=1",
        "https://faculty-emory.icims.com/jobs/search?pr=1&in_iframe=1",
    ]
    assert job.title == "Research Scientist"
    assert job.department == "Environmental Health"
    assert job.location == "US-GA-Atlanta"
    assert job.external_id == "167777"
    assert job.url == "https://faculty-emory.icims.com/jobs/167777/research-scientist/job?in_iframe=1"
    assert job.description == "Analyze climate and health impacts."


def test_poll_source_dispatches_jhu_faculty_api(monkeypatch):
    source = SourceConfig(
        id="johns-hopkins-faculty-api",
        type="json",
        parser="jhu_faculty_api",
        url="https://facultyjobs.jhu.edu/api/positions",
        default_country="US",
        default_institution_kind="r1",
        default_institution="Johns Hopkins University",
        default_location="Baltimore, MD",
        include_patterns=["climate"],
        exclude_patterns=["administrator"],
    )
    seen = []

    def fetch_json(url, timeout=30.0, payload=None):
        seen.append(url)
        if url == "https://facultyjobs.jhu.edu/api/positions?page=1&pageSize=50":
            return {
                "result": {
                    "page": 1,
                    "totalPages": 2,
                    "positions": [{
                        "name": "Department Administrator",
                        "postingId": "A-1-26",
                        "school": "Whiting School of Engineering",
                        "department": "Earth and Planetary Sciences",
                        "location": {"city": "Baltimore", "state": "MD", "country": "USA"},
                        "description": "<p>Coordinate climate seminars.</p>",
                        "openDate": "2026-04-25T00:00:00",
                        "closeDate": "2099-08-01T00:00:00",
                    }],
                }
            }
        if url == "https://facultyjobs.jhu.edu/api/positions?page=2&pageSize=50":
            return {
                "result": {
                    "page": 2,
                    "totalPages": 2,
                    "positions": [{
                        "name": "Postdoctoral Fellow",
                        "postingId": "A-2-26",
                        "school": "Whiting School of Engineering",
                        "department": "Earth and Planetary Sciences",
                        "location": {"city": "Baltimore", "state": "MD", "country": "USA"},
                        "description": "<p>Study climate dynamics.</p>",
                        "qualifications": "<p>Ph.D. in atmospheric science.</p>",
                        "positionTypeName": "Postdoctoral Fellowship",
                        "openDate": "2026-04-26T00:00:00",
                    }],
                }
            }
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr("prospect.sources._fetch_json", fetch_json)

    [job] = list(poll_source(source))

    assert seen == [
        "https://facultyjobs.jhu.edu/api/positions?page=1&pageSize=50",
        "https://facultyjobs.jhu.edu/api/positions?page=2&pageSize=50",
    ]
    assert job.title == "Postdoctoral Fellow"
    assert job.institution == "Johns Hopkins University"
    assert job.department == "Earth and Planetary Sciences"
    assert job.location == "Baltimore, MD"
    assert job.appointment_type == "Postdoctoral Fellowship"
    assert job.url == "https://facultyjobs.jhu.edu/Positions/Details?postingId=A-2-26"
    assert job.external_id == "A-2-26"
    assert job.posted_at.isoformat() == "2026-04-26"
    assert job.description == "Study climate dynamics. Ph.D. in atmospheric science."


def test_poll_source_dispatches_jamstec_json(monkeypatch):
    source = SourceConfig(
        id="jamstec-json",
        type="json",
        parser="jamstec_jobs",
        url="https://www.jamstec.go.jp/assets/json/job-list.json",
        default_country="JP",
        default_institution_kind="jp-research",
        default_institution="Japan Agency for Marine-Earth Science and Technology",
        default_location="Yokohama, Kanagawa, Japan",
    )
    data = {
        "jobList": {
            "en": [{
                "sectionName": "List of positions",
                "list": [{
                    "occupationName": "Researcher",
                    "jobs": [{
                        "occupation": "Researcher (OCEAN99)",
                        "department": "Ocean group",
                        "deadline": "2099/07/12",
                        "link": "/recruit/e/details/ocean20990712/",
                    }],
                }],
            }]
        }
    }
    monkeypatch.setattr("prospect.sources._fetch_json", lambda url, timeout=30.0, payload=None: data)

    [job] = list(poll_source(source))

    assert job.title == "Researcher (OCEAN99)"
    assert job.external_id == "ocean20990712"


def test_academicjobsonline_parser_imports_catalog_institutions_only():
    source = SourceConfig(
        id="academicjobsonline",
        type="html",
        parser="academicjobsonline",
        url="https://academicjobsonline.org/ajo/jobs",
    )
    html = """
<div class="clr"><h3 class="x1"><a href="/ajo/MIT">MIT</a>, <a>Department of Earth, Atmospheric and Planetary Sciences</a></h3>
<ol class="sp5 ldt">
<li>[<a href="/ajo/jobs/1" id="k1">CLIMATE</a>] <span id="j1">Assistant Professor in Climate Dynamics</span></li>
</ol></div>
<div class="clr"><h3 class="x1"><a href="/ajo/Williams">Williams College</a>, <a>Environmental Studies</a></h3>
<ol class="sp5 ldt">
<li>[<a href="/ajo/jobs/2" id="k2">ENV</a>] <span id="j2">Assistant Professor of Environmental Studies</span></li>
</ol></div>
<div class="clr"><h3 class="x1"><a href="/ajo/JAMSTEC">JAMSTEC</a>, <a>Research Institute</a></h3>
<ol class="sp5 ldt">
<li>[<a href="/ajo/jobs/3" id="k3">OCEAN</a>] <span id="j3">Research Scientist in Ocean Modeling</span></li>
</ol></div>
<div class="clr"><h3 class="x1"><a href="/ajo/Example">Example Overseas University</a>, <a>Physics</a></h3>
<ol class="sp5 ldt">
<li>[<a href="/ajo/jobs/4" id="k4">PHYS</a>] <span id="j4">Assistant Professor</span></li>
</ol></div>
"""

    jobs = list(parse_academicjobsonline_jobs(html, source))

    assert [job.institution for job in jobs] == ["MIT", "Williams College", "JAMSTEC"]
    assert [job.institution_kind for job in jobs] == ["r1", "slac", "jp-research"]
    assert [job.country for job in jobs] == ["US", "US", "JP"]
    assert jobs[0].department == "Department of Earth, Atmospheric and Planetary Sciences"
    assert jobs[0].url == "https://academicjobsonline.org/ajo/jobs/1"


def test_poll_source_dispatches_academicjobsonline(monkeypatch):
    source = SourceConfig(
        id="academicjobsonline",
        type="html",
        parser="academicjobsonline",
        url="https://academicjobsonline.org/ajo/jobs",
    )
    html = """
<div class="clr"><h3 class="x1"><a href="/ajo/Caltech">Caltech</a>, <a>Geological and Planetary Sciences</a></h3>
<ol class="sp5 ldt">
<li>[<a href="/ajo/jobs/10" id="k10">GPS</a>] <span id="j10">Assistant Professor of Climate Science</span></li>
</ol></div>
"""
    monkeypatch.setattr("prospect.sources._fetch_text", lambda url, timeout=30.0: html)

    [job] = list(poll_source(source))

    assert job.institution == "Caltech"
    assert job.institution_kind == "r1"
    assert job.external_id == "10"


def _http_error(url, code):
    import io
    import urllib.error
    return urllib.error.HTTPError(url, code, "err", {}, io.BytesIO(b""))


def test_fetch_json_honors_capped_retry_after(monkeypatch):
    import io
    import urllib.error
    import prospect.sources as sources
    from prospect.rate_limit import HttpRateLimit, set_limiter

    sleeps = []
    calls = {"n": 0}

    def fake_urlopen(req, timeout=30.0):
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.HTTPError(
                req.full_url, 429, "err", {"Retry-After": "120"}, io.BytesIO(b"")
            )

        class Resp(io.BytesIO):
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
        resp = Resp(b'{"ok": true}')
        resp.headers = type("H", (), {"get_content_charset": lambda self: "utf-8"})()
        return resp

    set_limiter(HttpRateLimit(
        max_retry_after_s=15.0,
        source_retry_budget_s=10_000.0,
        circuit_threshold=10_000,
        host_min_interval_s=0.0,
    ))
    monkeypatch.setattr(sources.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sources.time, "sleep", lambda s: sleeps.append(s))
    assert sources._fetch_json("https://example.wd1.myworkdayjobs.com/jobs", payload={}) == {"ok": True}
    assert sleeps == [15.0]


def test_fetch_json_source_budget_stops_retries(monkeypatch):
    import pytest
    import prospect.sources as sources
    from prospect.rate_limit import HttpRateLimit, RateLimitedError, set_limiter

    calls = {"n": 0}

    def fake_urlopen(req, timeout=30.0):
        calls["n"] += 1
        raise _http_error(req.full_url, 429)

    limiter = HttpRateLimit(
        max_retry_after_s=15.0,
        source_retry_budget_s=5.0,
        circuit_threshold=10_000,
        host_min_interval_s=0.0,
    )
    set_limiter(limiter)
    monkeypatch.setattr(sources.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    with limiter.source_scope("example-workday"):
        with pytest.raises(RateLimitedError, match="retry budget exhausted"):
            sources._fetch_json("https://example.wd1.myworkdayjobs.com/jobs", payload={})
    assert calls["n"] == 1


def test_fetch_json_opens_workday_circuit_after_consecutive_429s(monkeypatch):
    import pytest
    import prospect.sources as sources
    from prospect.rate_limit import HttpRateLimit, RateLimitedError, set_limiter

    calls = {"n": 0}

    def fake_urlopen(req, timeout=30.0):
        calls["n"] += 1
        raise _http_error(req.full_url, 429)

    limiter = HttpRateLimit(
        max_retry_after_s=1.0,
        source_retry_budget_s=10_000.0,
        circuit_threshold=3,
        host_min_interval_s=0.0,
    )
    set_limiter(limiter)
    monkeypatch.setattr(sources.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    with pytest.raises(RateLimitedError, match="circuit open"):
        sources._fetch_json("https://alpha.wd1.myworkdayjobs.com/jobs", payload={})
    assert limiter.is_circuit_open("https://beta.wd5.myworkdayjobs.com/jobs")
    with pytest.raises(RateLimitedError, match="circuit open"):
        sources._fetch_json("https://beta.wd5.myworkdayjobs.com/jobs", payload={})
    assert calls["n"] == 3


def test_fetch_json_retries_429_then_succeeds(monkeypatch):
    import io
    import prospect.sources as sources

    calls = {"n": 0}

    class Resp(io.BytesIO):
        headers = {"Content-Type": "application/json"}
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def get_content_charset(self):
            return None
    Resp.headers = type("H", (), {"get_content_charset": lambda self: "utf-8"})()

    def fake_urlopen(req, timeout=30.0):
        calls["n"] += 1
        if calls["n"] < 3:
            raise _http_error(req.full_url, 429)
        return Resp(b'{"ok": true}')

    monkeypatch.setattr(sources.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    assert sources._fetch_json("https://example.test/jobs", payload={}) == {"ok": True}
    assert calls["n"] == 3


def test_fetch_json_gives_up_after_retries(monkeypatch):
    import pytest
    import prospect.sources as sources
    from prospect.rate_limit import HttpRateLimit, RateLimitedError, set_limiter

    calls = {"n": 0}

    def fake_urlopen(req, timeout=30.0):
        calls["n"] += 1
        raise _http_error(req.full_url, 429)

    set_limiter(HttpRateLimit(
        max_retry_after_s=15.0,
        source_retry_budget_s=10_000.0,
        circuit_threshold=10_000,
        host_min_interval_s=0.0,
    ))
    monkeypatch.setattr(sources.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    with pytest.raises(RateLimitedError, match="after 3 attempts"):
        sources._fetch_json("https://example.test/jobs", payload={}, retries=2)
    assert calls["n"] == 3


def test_fetch_json_does_not_retry_422(monkeypatch):
    import urllib.error
    import pytest
    import prospect.sources as sources

    calls = {"n": 0}

    def fake_urlopen(req, timeout=30.0):
        calls["n"] += 1
        raise _http_error(req.full_url, 422)

    monkeypatch.setattr(sources.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    with pytest.raises(urllib.error.HTTPError):
        sources._fetch_json("https://example.test/jobs", payload={})
    assert calls["n"] == 1


def test_poll_workday_paginates_when_later_pages_report_zero_total(monkeypatch):
    from prospect.sources import SourceConfig, poll_workday

    pages = {
        0: {"total": 45, "jobPostings": [{"title": f"Job {i}", "externalPath": ""} for i in range(20)]},
        20: {"total": 0, "jobPostings": [{"title": f"Job {i}", "externalPath": ""} for i in range(20, 40)]},
        40: {"total": 0, "jobPostings": [{"title": f"Job {i}", "externalPath": ""} for i in range(40, 45)]},
    }

    def fetch_json(url, timeout=30.0, payload=None):
        return pages[payload["offset"]]

    monkeypatch.setattr("prospect.sources._fetch_json", fetch_json)
    source = SourceConfig(
        id="example-workday",
        type="workday",
        parser="workday",
        url="https://example.wd1.myworkdayjobs.com/External",
    )
    jobs = list(poll_workday(source))
    assert len(jobs) == 45
