# prospect

A local tracker for academic job openings. It polls job boards and feeds,
filters postings against hard eligibility rules and a topic-fit classifier,
and stores each opening as a YAML record with a searchable SQLite index, a
terminal UI and a small HTTP API.

## Why

I built it because the relevant postings are scattered across a dozen boards
and mailing lists, most of them are not a fit, and the ones that are can
disappear quickly. The tool does the watching and the first-pass screening so
that only plausible openings reach a person.

## How it works

```
sources.yaml (RSS/Atom boards) -> poll -> normalize -> role/institution screen
                                                      -> topic-fit classifier
                                                      -> YAML record + FTS index
                                                      -> TUI / HTTP API
```

- **Records.** One YAML file per posting is the source of truth
  (`store.py`); the SQLite FTS5 index is derived and can be rebuilt
  (`index.py`).
- **Sources.** A human-editable registry (`install/prospect-sources.yaml`)
  of RSS/Atom feeds with named parsers for boards that use non-standard
  shapes (`sources.py`). Coverage and discovery helpers are in
  `source_coverage.py` and `source_discovery.py`.
- **Deterministic screen.** Hard constraints on role type, country and
  institution class are encoded in `filters.py` and `institutions.py`, so
  obvious non-fits are rejected without an LLM call.
- **LLM layers.** `screen_filter.py` and `topic_filter.py` run a role screen
  and a topic-fit classification for postings that survive the hard rules.
  Backends are pluggable and can be combined for consensus voting; "none"
  disables LLM calls for debugging.
- **Frontends.** A Textual terminal UI and an HTTP API (`web.py`) used by a
  native macOS client.

## Quick start

Requires Python 3.11 or newer.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
cp -r fixtures/library /tmp/prospect-library        # sample records
export PROSPECT_LIBRARY=/tmp/prospect-library PROSPECT_INDEX=/tmp/prospect-index.sqlite
prospect init
prospect ls --eligible
prospect tui
pytest
```

Polling uses a sources file:

```bash
cp install/prospect-sources.yaml "$PROSPECT_LIBRARY/sources.yaml"
prospect poll --dry-run --verbose --screen-backend none --topic-backend none
```

`install/` has launchd and systemd units for running the poller and web
service on a schedule.

## License

Suggested: MIT (`pyproject.toml` already declares it). Add a `LICENSE` file
when this is made public.
