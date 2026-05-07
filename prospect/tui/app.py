"""Textual TUI for Prospect."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from typing import Optional

from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal
from textual.screen import ModalScreen
from textual.widgets import DataTable, Footer, Input, Label, Static, TextArea

from prospect.filters import evaluate
from prospect.index import Index
from prospect.schema import JobPosting
from prospect.store import Library


MIN_QUERY_LEN = 2
SEARCH_DEBOUNCE = 0.15
LIST_LIMIT = 500


def _fzf_filter(query: str, lines: list[str]) -> list[str]:
    if not lines or not shutil.which("fzf"):
        return lines
    result = subprocess.run(
        ["fzf", "--filter", query],
        input="\n".join(lines), capture_output=True, text=True, check=False,
    )
    if result.returncode == 0 and result.stdout.strip():
        return [line for line in result.stdout.splitlines() if line.strip()]
    return lines


def _fmt_date(value) -> str:
    return value.isoformat() if value else ""


def _format_preview(job: JobPosting) -> str:
    verdict = evaluate(job)
    lines = [
        f"[b]{job.title}[/b]",
        f"{job.institution}  ({job.country})",
    ]
    if job.location:
        lines.append(job.location)
    facts = []
    if job.deadline:
        facts.append(f"deadline={job.deadline}")
    if job.rank:
        facts.append(f"rank={job.rank}")
    if job.appointment_type:
        facts.append(f"type={job.appointment_type}")
    if job.institution_kind:
        facts.append(f"institution={job.institution_kind}")
    if facts:
        lines.append("  ".join(facts))
    lines.append("")
    lines.append(f"[b]Eligibility[/b]: {verdict.decision} ({verdict.confidence})")
    for reason in verdict.reasons:
        lines.append(f"  - {reason}")
    if verdict.flags:
        lines.append(f"[dim]flags: {', '.join(verdict.flags)}[/dim]")
    if job.topic_fit:
        lines.append("")
        lines.append(f"[b]Topic fit[/b]: {job.topic_fit} ({job.topic_confidence or 'unknown'})")
        if job.topic_reason:
            lines.append(job.topic_reason)
    if job.url:
        lines.append("")
        lines.append(job.url)
    if job.topics or job.tags:
        lines.append("")
        if job.topics:
            lines.append(f"[dim]topics:[/dim] {', '.join(job.topics)}")
        if job.tags:
            lines.append(f"[dim]tags:[/dim] {', '.join(job.tags)}")
    if job.description:
        lines.append("")
        lines.append("[b]Description[/b]")
        lines.append(job.description)
    if job.notes:
        lines.append("")
        lines.append("[b]Notes[/b]")
        lines.append(job.notes)
    lines.append("")
    lines.append(f"[dim]status: {job.status}  added: {job.added_at}  modified: {job.modified_at}[/dim]")
    return "\n".join(lines)


class PromptModal(ModalScreen[Optional[str]]):
    DEFAULT_CSS = """
    PromptModal {
        align: center middle;
    }
    PromptModal > Container {
        width: 60%;
        max-width: 80;
        height: auto;
        padding: 1 2;
        background: $surface;
        border: thick $accent;
    }
    PromptModal Label { margin-bottom: 1; }
    """

    BINDINGS = [Binding("escape", "dismiss_none", "cancel", show=False)]

    def __init__(self, prompt: str, initial: str = "") -> None:
        super().__init__()
        self._prompt = prompt
        self._initial = initial

    def compose(self) -> ComposeResult:
        with Container():
            yield Label(self._prompt)
            yield Input(value=self._initial, id="prompt-input")

    def on_mount(self) -> None:
        self.query_one("#prompt-input", Input).focus()

    @on(Input.Submitted, "#prompt-input")
    def _on_submit(self, event: Input.Submitted) -> None:
        self.dismiss(event.value)

    def action_dismiss_none(self) -> None:
        self.dismiss(None)


class NotesModal(ModalScreen[None]):
    DEFAULT_CSS = """
    NotesModal {
        align: center middle;
    }
    NotesModal > Container {
        width: 80%;
        height: 80%;
        padding: 1 2;
        background: $surface;
        border: thick $accent;
    }
    NotesModal TextArea { height: 1fr; }
    """

    BINDINGS = [Binding("escape", "dismiss(None)", "close", show=False)]

    def __init__(self, lib: Library, job_id: str, initial: str) -> None:
        super().__init__()
        self.lib = lib
        self.job_id = job_id
        self.initial = initial

    def compose(self) -> ComposeResult:
        with Container():
            yield Label(f"Notes  ·  {self.job_id}  ·  auto-save on edit, Esc to close")
            yield TextArea(self.initial, id="notes-area")

    def on_mount(self) -> None:
        self.query_one("#notes-area", TextArea).focus()

    @on(TextArea.Changed, "#notes-area")
    def _on_changed(self, event: TextArea.Changed) -> None:
        try:
            job = self.lib.load(self.job_id)
        except FileNotFoundError:
            return
        text = event.text_area.text
        job.notes = text if text.strip() else None
        self.lib.save(job)


class ProspectApp(App):
    CSS = """
    #search { dock: top; height: 3; }
    Footer { dock: bottom; }
    #results { width: 44%; }
    #preview { width: 1fr; padding: 0 1; overflow-y: auto; }
    """

    BINDINGS = [
        Binding("enter", "open_url", "open"),
        Binding("w", "set_status('watch')", "watch"),
        Binding("h", "set_status('hidden')", "hide"),
        Binding("a", "set_status('applied')", "applied"),
        Binding("u", "set_status('new')", "new"),
        Binding("n", "edit_notes", "notes"),
        Binding("e", "edit_yaml", "yaml"),
        Binding("slash", "focus_search", "search"),
        Binding("q", "quit_app", "quit"),
        Binding("j", "cursor_down", show=False),
        Binding("k", "cursor_up", show=False),
        Binding("g", "chord_g", show=False),
        Binding("G", "cursor_bottom", show=False),
        Binding("ctrl+n", "cursor_down", show=False),
        Binding("ctrl+p", "cursor_up", show=False),
    ]

    _chord_g_time: float = 0.0

    def __init__(self, lib: Library, index: Index):
        super().__init__()
        self.lib = lib
        self.index = index
        self._rows: list[tuple[str, str, str, str, str, str, str]] = []
        self._debounce_timer = None
        self._last_query = ""

    def compose(self) -> ComposeResult:
        yield Input(placeholder="search jobs...", id="search")
        with Horizontal():
            yield DataTable(id="results", cursor_type="row")
            yield Static("", id="preview", markup=True)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#results", DataTable)
        table.add_columns("id", "cty", "status", "elig", "fit", "deadline", "title")
        self.index.refresh()
        self._load_recent()
        table.focus()

    def _load_recent(self) -> None:
        rows = []
        for job in sorted(
            self.lib.iter_jobs(),
            key=lambda j: (j.deadline is None, j.deadline or "9999-99-99", j.institution),
        )[:LIST_LIMIT]:
            verdict = evaluate(job)
            rows.append((
                job.job_id, job.title, job.institution, job.country,
                _fmt_date(job.deadline), job.status, job.topic_fit or "",
                verdict.decision,
            ))
        self._populate_table(rows)

    def _populate_table(self, rows) -> None:
        table = self.query_one("#results", DataTable)
        table.clear()
        self._rows = list(rows)
        for job_id, title, institution, country, deadline, status, fit, elig in self._rows:
            table.add_row(job_id, country, status, elig, fit or "-", deadline, title)
        if self._rows:
            table.move_cursor(row=0)
            self._load_preview_for(self._rows[0][0])
        else:
            self._set_preview("[dim](no jobs)[/dim]")

    @on(Input.Changed, "#search")
    def _on_search_changed(self, event: Input.Changed) -> None:
        if self._debounce_timer is not None:
            self._debounce_timer.stop()
        query = event.value.strip()
        if len(query) < MIN_QUERY_LEN:
            self._load_recent()
            return
        self._debounce_timer = self.set_timer(
            SEARCH_DEBOUNCE, lambda: self._fire_search(query)
        )

    def _fire_search(self, query: str) -> None:
        self._last_query = query
        self._run_search_worker(query)

    @staticmethod
    def _fts_query(raw: str) -> str:
        words = [w for w in raw.split() if w]
        return " ".join(f'"{w.replace(chr(34), chr(34) * 2)}"*' for w in words)

    @work(thread=True, exclusive=True)
    def _run_search_worker(self, query: str) -> None:
        conn = self.index.connect()
        try:
            raw = conn.execute(
                "SELECT f.job_id, f.title, f.institution, r.country, r.deadline, "
                "r.status, r.topic_fit FROM fts f JOIN records r ON r.job_id = f.job_id "
                "WHERE fts MATCH ? ORDER BY f.rank LIMIT ?",
                (self._fts_query(query), LIST_LIMIT),
            ).fetchall()
        except Exception:
            raw = []
        lines = ["\t".join(str(x or "") for x in row) for row in raw]
        ranked_lines = _fzf_filter(query, lines)
        rows = []
        for line in ranked_lines:
            parts = line.split("\t")
            if len(parts) != 7:
                continue
            job_id, title, institution, country, deadline, status, fit = parts
            try:
                verdict = evaluate(self.lib.load(job_id)).decision
            except FileNotFoundError:
                verdict = "?"
            rows.append((job_id, title, institution, country, deadline, status, fit, verdict))
        if query == self._last_query:
            self.call_from_thread(self._populate_table, rows)

    def _load_preview_for(self, job_id: str) -> None:
        try:
            job = self.lib.load(job_id)
        except FileNotFoundError:
            self._set_preview("[dim](job missing on disk)[/dim]")
            return
        self._set_preview(_format_preview(job))

    def _set_preview(self, text: str) -> None:
        self.query_one("#preview", Static).update(text)

    @on(DataTable.RowHighlighted, "#results")
    def _on_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        row = event.cursor_row
        if 0 <= row < len(self._rows):
            self._load_preview_for(self._rows[row][0])

    def _current_id(self) -> Optional[str]:
        table = self.query_one("#results", DataTable)
        row = table.cursor_row
        if 0 <= row < len(self._rows):
            return self._rows[row][0]
        return None

    def _current_job(self) -> Optional[JobPosting]:
        job_id = self._current_id()
        if not job_id:
            return None
        try:
            return self.lib.load(job_id)
        except FileNotFoundError:
            return None

    def action_cursor_down(self) -> None:
        self.query_one("#results", DataTable).action_cursor_down()

    def action_cursor_up(self) -> None:
        self.query_one("#results", DataTable).action_cursor_up()

    def action_cursor_bottom(self) -> None:
        table = self.query_one("#results", DataTable)
        if table.row_count:
            table.move_cursor(row=table.row_count - 1)

    def action_chord_g(self) -> None:
        now = time.time()
        if now - self._chord_g_time < 0.75:
            table = self.query_one("#results", DataTable)
            if table.row_count:
                table.move_cursor(row=0)
            self._chord_g_time = 0.0
        else:
            self._chord_g_time = now

    def action_focus_search(self) -> None:
        self.query_one("#search", Input).focus()

    def action_open_url(self) -> None:
        job = self._current_job()
        if not job or not job.url:
            self.bell()
            return
        subprocess.run(["open", job.url], check=False)

    def action_set_status(self, status: str) -> None:
        job = self._current_job()
        if not job:
            return
        job.status = status
        self.lib.save(job)
        self.index._upsert(job)
        self._load_preview_for(job.job_id)
        self._load_recent()

    @work
    async def action_edit_notes(self) -> None:
        job = self._current_job()
        if not job:
            return
        await self.push_screen_wait(NotesModal(self.lib, job.job_id, job.notes or ""))
        try:
            updated = self.lib.load(job.job_id)
        except FileNotFoundError:
            return
        self.index._upsert(updated)
        self._set_preview(_format_preview(updated))

    def action_edit_yaml(self) -> None:
        job_id = self._current_id()
        if not job_id:
            return
        path = self.lib.path_for(job_id)
        with self.suspend():
            subprocess.run([os.environ.get("EDITOR", "vi"), str(path)], check=False)
        try:
            job = self.lib.load(job_id)
        except Exception:
            self.bell()
            return
        self.lib.save(job)
        self.index._upsert(job)
        self._set_preview(_format_preview(job))

    def action_quit_app(self) -> None:
        self.exit()
