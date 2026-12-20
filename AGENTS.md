# prospect - agent notes

## What it is

`prospect` is a local academic-job tracker: YAML job records, a SQLite FTS
index, a terminal UI, source polling, and a small HTTP API used by the native
macOS frontend in `~/tools/prospect-mac`. In the Glean-style deployment, the
HTTP API runs on `fractus` and is reached at `http://fractus.tail5169ee.ts.net:8776`.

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
~/tools/bringup/bin/setup-python-env.sh
pixi run -m ~/tools/bringup/python-env -e tools pytest ~/tools/prospect/tests
pixi run -m ~/tools/bringup/python-env -e tools prospect tui
~/tools/prospect/install/install.sh  # installs the fractus service
```
