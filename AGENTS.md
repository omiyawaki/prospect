# prospect - agent notes

## What it is

`prospect` is a local academic-job tracker: YAML job records, a SQLite FTS
index, a terminal UI, source polling, and a small HTTP API used by the native
macOS frontend in `~/tools/prospect-mac`. In the Glean-style deployment, the
HTTP API runs on `home` and is reached at `http://home.tail5169ee.ts.net:8776`.

## Project rules

- Preserve the deterministic eligibility layer for US/Japan academic jobs.
- Keep the topic-fit layer separate from deterministic job eligibility.
- YAML job records are the source of truth; SQLite is a derived search index.
- The HTTP API is the interface for `prospect-mac`, so avoid breaking its routes
  without updating the Mac app in the same change.
- RSS/Atom polling should remain source-generic. Add site-specific scrapers
  behind the normalized job-posting model.

## Commands

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
pytest
prospect tui
prospect serve --host 0.0.0.0 --port 8776  # on home
```
