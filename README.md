# prospect

`prospect` is a local academic-job tracker: YAML job records, a SQLite FTS index,
a terminal UI, and a small HTTP API for the native macOS frontend
(`prospect-mac`). In the Glean-style deployment, the API runs on `mm` and is
reached by the Mac app at `http://mm.tail5169ee.ts.net:8776`.

The first filter layer is deterministic and job-specific:

- US or Japan only.
- Assistant-professor-inclusive or open-rank faculty openings only.
- Research scientist/research faculty positions are allowed.
- Teaching-only roles such as lecturer, instructor, or teaching professor are
  skipped.
- US roles must be at an R1 university or SLAC. Unknown US institutions are
  held as `maybe` until classified.
- Adjunct, affiliate, visiting, or joint-appointment roles are allowed only for
  Japan positions in the Tokyo metro area.

The second filter layer is a topic-fit classifier that reuses the existing
paper-interest profile by default:

- `~/tools/paper_intake/interests.md`
- `~/tools/paper_intake/interests_context.md`

## Quick Start

```bash
cd ~/tools/prospect
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'

prospect init
prospect add \
  --title "Assistant Professor in Climate Dynamics" \
  --institution "Example University" \
  --country US \
  --institution-kind r1 \
  --location "Example, CA" \
  --url "https://example.edu/jobs/123"

prospect ls --eligible
prospect tui
prospect serve --port 8776
```

For the `mm` backend service used by `prospect-mac`, install
`install/com.miyawaki.prospect-web.plist` into `~/Library/LaunchAgents`. That
LaunchAgent binds `0.0.0.0:8776` so the API is reachable over Tailscale.

By default records live in `~/Documents/prospect/jobs` and the index lives at
`~/Library/Caches/prospect/index.sqlite`. Override with `PROSPECT_LIBRARY` and
`PROSPECT_INDEX`.

## Sources

`prospect poll` reads a human-editable source registry:

```yaml
sources:
  - id: academicjobs-online-atmospheric
    type: rss
    url: https://example.org/feed.xml
    name: AcademicJobsOnline Atmospheric Science
    default_country: US
```

RSS/Atom support is intentionally generic. Source-specific scrapers can be added
behind the same normalized `JobPosting` model.
