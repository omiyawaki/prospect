# prospect

`prospect` is a local academic-job tracker: YAML job records, a SQLite FTS index,
a terminal UI, and a small HTTP API for the native macOS frontend
(`prospect-mac`). In the Glean-style deployment, the API runs on `home` and is
reached by the Mac app at `http://home.tail5169ee.ts.net:8776`.

The first filter layer is deterministic and job-specific. It only handles hard
constraints and obvious non-openings:

- US or Japan only.
- Assistant-professor-inclusive or open-rank faculty openings only.
- Research scientist/research faculty positions are allowed.
- Teaching-only roles such as lecturer, instructor, or teaching professor are
  skipped.
- Student and trainee roles such as PhD positions, graduate assistantships, and
  internships are skipped.
- US roles must be at an R1 university or SLAC. Unknown US institutions are
  held as `maybe` until classified.
- Adjunct, affiliate, visiting, or joint-appointment roles are allowed only for
  Japan positions in the Tokyo metro area.

The second filter layer is a topic-fit classifier that reuses the existing
paper-interest profile by default. Incoming jobs that pass the hard constraints
are sent through the same style of three-LLM consensus used by
`paper_intake`/Glean RSS filtering:

- `~/tools/paper_intake/interests.md`
- `~/tools/paper_intake/interests_context.md`

Claude, Codex, and Gemini vote independently when `--topic-backend consensus`
is used. Majority wins; direct ties or save/skip disagreements become `maybe`
for human review. The LLM decision is stored as `topic_fit` with confidence and
reasoning, and the macOS app hides `topic_fit: skip` items from the default
view.

## Quick Start

```bash
cd ~/tools/prospect
~/tools/bringup/bin/setup-python-env.sh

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

For the `home` backend service used by `prospect-mac`, run
`install/install.sh` (macOS) or `install/install-linux.sh` (Linux). The macOS
installer uses LaunchAgents and ToolsPythonRunner.app; the Linux installer uses
systemd user services. See `install/LINUX.md` for Linux-specific installation
and configuration. The web service binds `0.0.0.0:8776` so the API is reachable
over Tailscale.

By default records live in `~/Documents/prospect/jobs` and the index lives at
`~/Library/Caches/prospect/index.sqlite`. Override with `PROSPECT_LIBRARY` and
`PROSPECT_INDEX`.

## Sources

`prospect poll` reads a human-editable source registry:

```yaml
sources:
  - id: agu-us
    type: rss
    parser: agu_madgex
    url: https://findajob.agu.org/jobsrss/?countrycode=US
    name: AGU Career Center - US jobs
    default_country: US
```

The first climate/geoscience source set lives at `install/prospect-sources.yaml`.
Install it to the default library with:

```bash
mkdir -p ~/Documents/prospect
cp install/prospect-sources.yaml ~/Documents/prospect/sources.yaml
prospect poll --dry-run --verbose
prospect poll --verbose
```

`prospect poll` runs the LLM role/institution screen first, then the LLM topic
filter for jobs that survive that screen. Use `--screen-backend none` for the
deterministic fallback, `--topic-backend none` for source-shape debugging without
topic LLM calls, or choose a single backend with `--screen-backend
claude|codex|gemini` and `--topic-backend claude|codex|gemini`. The `home`
LaunchAgent currently pins Gemini Flash through `PROSPECT_SCREEN_BACKEND=gemini`,
`PROSPECT_SCREEN_MODEL=gemini-2.5-flash`, `PROSPECT_TOPIC_BACKEND=gemini`, and
`PROSPECT_TOPIC_MODEL=gemini-2.5-flash`; the consensus backend remains available
for manual runs once all three CLIs are healthy in the noninteractive service
environment.

RSS/Atom sources can use the generic parser or a named parser when a reputable
board has a stable-but-nonstandard feed shape:

- `generic`: map feed title/link/summary with source defaults.
- `agu_madgex`: parse AGU/Madgex titles such as `Institution: Job title`.
- `egu`: parse EGU `Title | Country | Type` items and import only US/Japan
  records supported by the current schema.
- `rmets`: parse Royal Meteorological Society titles of the form
  `Title at Institution (Location)` and import only US/Japan records.

University career pages are intentionally not in this first registry. They vary
enough that each one should get curated handling rather than a generic scraper.
