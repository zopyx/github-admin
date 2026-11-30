"""Textual UI for browsing, filtering and (guarded) deleting GitHub repos."""

from __future__ import annotations

import shlex
import subprocess
import webbrowser
from dataclasses import replace
from typing import Any

from rich.markup import escape
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Header, Input, Static

from .api import DEFAULT_TTL, GitHubClient, GitHubError, Traffic
from .model import (
    Query,
    Repo,
    default_reverse,
    filter_repos,
    human_age,
    human_size,
    parse_query,
    sort_repos,
    utcnow,
)

COLUMNS: tuple[tuple[str, str, int], ...] = (
    ("", "mark", 3),
    ("Repository", "name", 31),
    ("Vis", "vis", 4),
    ("Lang", "lang", 11),
    ("★", "stars", 5),
    ("Last commit", "committed", 12),
    ("Last push", "pushed", 12),
    ("Issues", "issues", 7),
    ("Size", "size", 8),
    ("Flags", "flags", 9),
    ("Description", "description", 60),
)

VIS_COLORS = {"priv": "$warning", "pub": "$success"}


def short_date(value) -> str:
    return value.strftime("%Y-%m-%d") if value else "—"


def flags(repo: Repo) -> str:
    parts = []
    if repo.archived:
        parts.append("arch")
    if repo.fork:
        parts.append("fork")
    if repo.disabled:
        parts.append("off")
    return "+".join(parts) or "—"


def cells(repo: Repo, marked: bool = False) -> list[str | Text]:
    return [
        Text("●" if marked else "", style="bold"),
        Text(repo.name, style="bold"),
        Text(
            "priv" if repo.private else "pub",
            style=VIS_COLORS["priv" if repo.private else "pub"] + " dim",
        ),
        repo.language or "—",
        str(repo.stars) if repo.stars else "",
        short_date(repo.last_commit or repo.pushed_at),
        short_date(repo.pushed_at),
        str(repo.issues) if repo.issues else "",
        human_size(repo.size_kb),
        flags(repo),
        (repo.description or "").replace("\n", " "),
    ]


# --------------------------------------------------------------------------- #
# dialogs
# --------------------------------------------------------------------------- #


class HelpScreen(ModalScreen[None]):
    BINDINGS = [("escape", "close", "Close"), ("question_mark", "close", "Close")]

    TEXT = """\
[bold]github-admin — keys[/bold]

[bold]/[/bold]          filter bar         [bold]r[/bold]     refresh from GitHub
[bold]enter[/bold]      back to list       [bold]i[/bold]     load 14-day traffic for repo
[bold]esc[/bold]        clear filter       [bold]o[/bold]     open repo in browser
[bold]space[/bold]      mark / unmark      [bold]y[/bold]     copy clone URL
[bold]*[/bold]          mark all visible   [bold]c[/bold]     clear marks
[bold]s[/bold] / [bold]S[/bold]    sort / reverse     [bold]d[/bold]     delete marked (or cursor)
[bold]a[/bold]          archived any→yes→no  [bold]A[/bold]     archive / unarchive marked
[bold]f[/bold]          forks any→yes→no     [bold]q[/bold]     quit
[bold]v[/bold]          visibility all→public→private
[bold]l[/bold]          next language      click a column header to sort

[dim]Marks survive filtering and sorting; d and A act on marked rows, or on the
cursor row when nothing is marked.[/dim]

[bold]Filter language[/bold]  (space separated, quotes allowed)

  [cyan]web[/cyan]                 name / description / topic / language contains "web"
  [cyan]-plone[/cyan]             exclude matches
  [cyan]lang:python[/cyan]        language contains "python" (lang:py works too)
  [cyan]vis:private[/cyan]        all | public | private
  [cyan]archived:yes[/cyan]       yes | no | any          [cyan]fork:no[/cyan]
  [cyan]stars:>10[/cyan]          any comparator, bare number = >=
  [cyan]age:>6mo[/cyan]           age of last activity: 30d, 6w, 2mo, 2y
  [cyan]size:<10mb[/cyan]         repository size
  [cyan]issues:>0[/cyan]          open issues/PRs

[dim]Traffic is GitHub's 14-day window — it does not go further back.[/dim]
"""

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog", classes="help"):
            yield Static(self.TEXT)
            yield Button("Close", id="close")

    def action_close(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#close")
    def _close(self) -> None:
        self.dismiss(None)


class DeleteConfirm(ModalScreen[bool]):
    """Single confirmation for deleting one or more repositories."""

    BINDINGS = [("escape", "cancel", "Cancel")]
    MAX_ROWS = 12

    def __init__(self, repos: list[Repo]) -> None:
        super().__init__()
        self.repos = repos

    def compose(self) -> ComposeResult:
        repos = self.repos
        count = len(repos)
        if count == 1:
            repo = repos[0]
            title = f"Permanently delete {escape(repo.full_name)}?"
            summary = (
                f"{'private' if repo.private else 'public'} · ★ {repo.stars} · "
                f"forks {repo.forks} · issues {repo.issues} · {human_size(repo.size_kb)} · "
                f"last commit {short_date(repo.activity)}"
            )
        else:
            title = f"Permanently delete {count} repositories?"
            private = sum(1 for r in repos if r.private)
            archived = sum(1 for r in repos if r.archived)
            summary = f"{count} repos · {private} private · {archived} archived"
        shown = repos[: self.MAX_ROWS]
        listing = "\n".join(
            f"  [bold]{escape(r.full_name)}[/bold] [dim]{'priv' if r.private else 'pub'}"
            f" · {escape(r.language or '—')} · {human_size(r.size_kb)}"
            f" · {short_date(r.activity)}[/dim]"
            for r in shown
        )
        if count > len(shown):
            listing += f"\n  [dim]… and {count - len(shown)} more[/dim]"
        with Vertical(id="dialog"):
            yield Static(f"[bold red]{title}[/bold red]\n\n{summary}\n\n{listing}")
            yield Static(
                "[yellow]This cannot be undone.[/yellow] "
                "[dim]Forks made by other people stay alive.[/dim]",
                classes="hint",
            )
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button(
                    "Delete" if count == 1 else f"Delete {count} repositories",
                    id="confirm",
                    variant="error",
                )

    def on_mount(self) -> None:
        # Enter is safe by default: Cancel has the focus.
        self.query_one("#cancel", Button).focus()

    @on(Button.Pressed, "#confirm")
    def _confirm(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#cancel")
    def _cancel(self) -> None:
        self.dismiss(False)

    def action_cancel(self) -> None:
        self.dismiss(False)


# --------------------------------------------------------------------------- #
# app
# --------------------------------------------------------------------------- #


class GitHubAdminApp(App):
    TITLE = "github-admin"

    CSS = """
    Screen { layout: vertical; }

    #topbar { height: 3; padding: 0 1; background: $panel; }
    #filter {
        width: 1fr; height: 3;
        border: none; background: $panel; padding: 0 1;
    }
    #filter:focus { background: $boost; }
    #chips {
        width: auto; height: 3; content-align: right middle; padding: 0 1; color: $text-muted;
    }
    #chips.-error { color: $error; }

    #body { height: 1fr; }
    #table { width: 1fr; height: 1fr; }
    #table > .datatable--header { background: $panel; color: $text-muted; text-style: bold; }
    #table > .datatable--cursor { background: $accent 60%; color: $text; }
    #table > .datatable--hover { background: $boost; }

    #detail {
        width: 46; height: 1fr;
        border-left: solid $accent; background: $panel;
        padding: 1 2;
    }

    #status {
        height: 1; background: $panel; color: $text-muted;
        padding: 0 1; content-align: left middle;
    }

    ModalScreen { align: center middle; background: $background 70%; }
    #dialog {
        width: 78; max-width: 96%;
        height: auto; max-height: 90%;
        border: thick $error; background: $surface; padding: 1 2;
    }
    #dialog.help { border: thick $accent; }
    #dialog Input { margin: 1 0; }
    .hint { height: auto; margin-top: 1; }
    .buttons { height: auto; align-horizontal: right; }
    .buttons Button { margin-left: 2; }
    #dialog Button:disabled { opacity: 40%; }
    """

    BINDINGS = [
        Binding("slash", "focus_filter", "Filter"),
        Binding("r", "refresh", "Refresh"),
        Binding("i", "inspect", "Traffic"),
        Binding("o", "open_browser", "Open"),
        Binding("y", "copy_clone", "Copy URL"),
        Binding("d", "delete", "Delete"),
        Binding("A", "archive", "Archive"),
        Binding("space", "toggle_mark", "", show=False),
        Binding("asterisk", "mark_all", "", show=False),
        Binding("c", "clear_marks", "", show=False),
        Binding("s", "cycle_sort", "Sort"),
        Binding("S", "reverse_sort", "", show=False),
        Binding("a", "toggle_archived", "", show=False),
        Binding("f", "toggle_forks", "", show=False),
        Binding("v", "cycle_visibility", "", show=False),
        Binding("l", "cycle_language", "", show=False),
        Binding("question_mark", "help", "Help"),
        Binding("q", "quit", "Quit"),
        Binding("escape", "escape", "", show=False),
    ]

    def __init__(
        self,
        owner: str,
        client: Any | None = None,
        *,
        allow_delete: bool = False,
        ttl: float = DEFAULT_TTL,
        use_cache: bool = True,
    ) -> None:
        super().__init__()
        self.owner = owner
        self.allow_delete = allow_delete
        self.ttl = ttl
        self.use_cache = use_cache
        self._client = client
        self.repos: list[Repo] = []
        self.visible_repos: list[Repo] = []
        self.active_query = Query()
        self.sort_key = "committed"
        self.sort_reverse = True
        self.traffic: dict[str, Traffic | str] = {}
        self.marked: set[str] = set()
        self.filter_error = ""
        self.now = utcnow()
        self.title = f"github-admin · {owner}"

    # ----------------------------------------------------------------- plumbing
    @property
    def client(self) -> GitHubClient:
        if self._client is None:
            self._client = GitHubClient()
        return self._client

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="topbar"):
            yield Input(
                placeholder=(
                    "filter: text  lang:python  vis:private  archived:yes  "
                    "stars:>10  age:>6mo  (press /)"
                ),
                id="filter",
            )
            yield Static("", id="chips")
        with Horizontal(id="body"):
            yield DataTable(id="table", cursor_type="row", zebra_stripes=True)
            with VerticalScroll(id="detail"):
                yield Static("loading…", id="detail-text")
        yield Static("loading…", id="status")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#table", DataTable)
        for label, key, width in COLUMNS:
            table.add_column(label, width=width, key=key)
        table.focus()
        cached, fresh = (
            self.client.load_cache(self.owner, self.ttl) if self.use_cache else ([], False)
        )
        if cached:
            self.repos = cached
            self._apply()
        if not fresh:
            self.refresh_repos(notify_done=bool(cached) is False)
        else:
            self.notify(f"{len(cached)} repos from cache", timeout=2)

    # ------------------------------------------------------------------- data
    @work(thread=True, exclusive=True, group="refresh")
    def refresh_repos(self, notify_done: bool = True) -> None:
        self.call_from_thread(self._set_loading, True)
        try:
            repos = self.client.fetch_all(self.owner)
        except GitHubError as exc:
            self.call_from_thread(self._set_loading, False)
            self.call_from_thread(
                self.notify, str(exc), title="GitHub", severity="error", timeout=10
            )
            return
        self.call_from_thread(self._set_loading, False)
        if self.use_cache:
            self.client.save_cache(self.owner, repos)
        self.call_from_thread(self._on_repos, repos, notify_done)

    def _set_loading(self, loading: bool) -> None:
        self._set_status("refreshing…" if loading else self._counts())

    def _on_repos(self, repos: list[Repo], notify_done: bool) -> None:
        self.repos = repos
        self.now = utcnow()
        self._apply()
        if notify_done:
            self.notify(f"{len(repos)} repositories loaded", timeout=3)

    @work(thread=True, group="traffic")
    def load_traffic(self, repo: Repo) -> None:
        try:
            traffic: Traffic | str = self.client.traffic(repo.full_name)
        except GitHubError as exc:
            traffic = f"unavailable ({exc})"
        self.call_from_thread(self._traffic_loaded, repo.full_name, traffic)

    def _traffic_loaded(self, full_name: str, traffic: Traffic | str) -> None:
        self.traffic[full_name] = traffic
        if self._current and self._current.full_name == full_name:
            self._update_detail()

    # ----------------------------------------------------------------- filter
    @on(Input.Changed, "#filter")
    def _filter_changed(self) -> None:
        self._apply()

    @on(Input.Submitted, "#filter")
    def _filter_submitted(self) -> None:
        self.query_one("#table", DataTable).focus()

    def _apply(self) -> None:
        raw = self.query_one("#filter", Input).value
        try:
            self.active_query = parse_query(raw)
            self.filter_error = ""
        except ValueError as exc:
            self.filter_error = str(exc)
        previous = self._current.full_name if self._current else None
        self._refresh_table(previous)
        self._update_chips()
        self._update_detail()

    def _refresh_table(self, keep: str | None = None) -> None:
        table = self.query_one("#table", DataTable)
        self.visible_repos = sort_repos(
            filter_repos(self.repos, self.active_query, self.now), self.sort_key, self.sort_reverse
        )
        table.clear(columns=False)
        for repo in self.visible_repos:
            table.add_row(*cells(repo, repo.full_name in self.marked), key=repo.full_name)
        if self.visible_repos:
            index = 0
            if keep:
                for i, repo in enumerate(self.visible_repos):
                    if repo.full_name == keep:
                        index = i
                        break
            table.move_cursor(row=index)
        self._set_status(self._counts())

    def _set_status(self, text: str) -> None:
        if self.is_mounted:
            self.query_one("#status", Static).update(text)

    def _counts(self) -> str:
        shown = len(self.visible_repos)
        total = len(self.repos)
        arrow = "↓" if self.sort_reverse else "↑"
        label = dict((key, label) for label, key, _ in COLUMNS).get(self.sort_key, self.sort_key)
        base = f"{shown} / {total} repos · sort {label.lower()} {arrow}"
        if self.marked:
            marked_visible = sum(1 for r in self.visible_repos if r.full_name in self.marked)
            base += f" · {len(self.marked)} marked"
            hidden = len(self.marked) - marked_visible
            if hidden:
                base += f" ({hidden} hidden by filter)"
        if not self.allow_delete:
            base += " · delete locked"
        return base

    @property
    def _current(self) -> Repo | None:
        if not self.is_mounted:
            return None
        table = self.query_one("#table", DataTable)
        if not table or not self.visible_repos:
            return None
        row = table.cursor_row
        if 0 <= row < len(self.visible_repos):
            return self.visible_repos[row]
        return None

    # ------------------------------------------------------------ table events
    @on(DataTable.RowHighlighted)
    def _row_highlighted(self) -> None:
        self._update_detail()

    @on(DataTable.HeaderSelected)
    def _header_selected(self, event: DataTable.HeaderSelected) -> None:
        key = str(event.column_key.value)
        if key in {"mark", "flags"} or key not in {k for _, k, _ in COLUMNS}:
            return
        if key == self.sort_key:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_key = key
            self.sort_reverse = default_reverse(key)
        self._refresh_table(self._current.full_name if self._current else None)

    # ------------------------------------------------------------------- chips
    def _update_chips(self) -> None:
        chips = self.query_one("#chips", Static)
        if self.filter_error:
            chips.update(f"⚠ {escape(self.filter_error)}")
            chips.add_class("-error")
            return
        chips.remove_class("-error")
        parts: list[str] = []
        if self.active_query.visibility != "all":
            parts.append(self.active_query.visibility)
        if self.active_query.archived is not None:
            parts.append("archived" if self.active_query.archived else "no archived")
        if self.active_query.fork is not None:
            parts.append("forks" if self.active_query.fork else "no forks")
        if self.active_query.language:
            parts.append(f"lang:{self.active_query.language}")
        for cmp, name, unit in (
            (self.active_query.stars, "stars", ""),
            (self.active_query.age, "age", "d"),
            (self.active_query.size, "size", "MB"),
            (self.active_query.issues, "issues", ""),
        ):
            if cmp:
                parts.append(f"{name}{cmp.op}{cmp.value:g}{unit}")
        chips.update(" · ".join(parts) if parts else "")

    # ------------------------------------------------------------------ detail
    def _update_detail(self) -> None:
        repo = self._current
        panel = self.query_one("#detail-text", Static)
        if repo is None:
            panel.update("[dim]no matching repository[/dim]")
            return
        now = self.now
        traffic = self.traffic.get(repo.full_name)
        if isinstance(traffic, Traffic):
            traffic_line = escape(str(traffic))
        elif isinstance(traffic, str):
            traffic_line = escape(traffic)
        else:
            traffic_line = "press i to load"
        topics = ", ".join(repo.topics) if repo.topics else "—"
        url = repo.html_url
        lines = [
            f"[bold]{escape(repo.name)}[/bold]",
            f"[dim]{escape(repo.full_name)}[/dim]",
            "",
            escape(repo.description or "no description"),
            "",
            f"[dim]Visibility[/dim]  {'private' if repo.private else 'public'}",
            f"[dim]Language[/dim]    {escape(repo.language or '—')}",
            f"[dim]Branch[/dim]      {escape(repo.default_branch or '—')}",
            f"[dim]Stars[/dim]       {repo.stars}   [dim]Forks[/dim] {repo.forks}   "
            f"[dim]Issues[/dim] {repo.issues}",
            f"[dim]Size[/dim]        {human_size(repo.size_kb)}",
            "",
            f"[dim]Last commit[/dim] {short_date(repo.last_commit)} "
            f"[dim]({human_age(repo.last_commit, now)})[/dim]",
            f"[dim]Last push[/dim]   {short_date(repo.pushed_at)} "
            f"[dim]({human_age(repo.pushed_at, now)})[/dim]",
            f"[dim]Created[/dim]     {short_date(repo.created_at)}",
            "",
            f"[dim]14d traffic[/dim] {traffic_line}",
            "",
            f"[dim]Topics[/dim] {escape(topics)}",
            "",
            f"[dim]{escape(url)}[/dim]",
        ]
        if repo.archived:
            lines.insert(1, "[yellow]ARCHIVED[/yellow]")
        panel.update("\n".join(lines))

    # ----------------------------------------------------------------- actions
    def action_focus_filter(self) -> None:
        self.query_one("#filter", Input).focus()

    def action_escape(self) -> None:
        field = self.query_one("#filter", Input)
        if field.has_focus and field.value:
            field.value = ""
        elif field.has_focus:
            self.query_one("#table", DataTable).focus()

    def action_refresh(self) -> None:
        self.refresh_repos(notify_done=True)

    def action_inspect(self) -> None:
        repo = self._current
        if repo is None:
            return
        if repo.full_name in self.traffic:
            return
        self.traffic[repo.full_name] = "loading…"
        self._update_detail()
        self.load_traffic(repo)

    def action_open_browser(self) -> None:
        repo = self._current
        if repo and repo.html_url:
            webbrowser.open(repo.html_url)

    def action_copy_clone(self) -> None:
        repo = self._current
        if not repo or not repo.clone_url:
            return
        try:
            subprocess.run(["pbcopy"], input=repo.clone_url.encode(), check=True, timeout=5)
            self.notify(f"copied {repo.clone_url}", timeout=3)
        except OSError, subprocess.SubprocessError:
            self.notify(repo.clone_url, title="clone URL", timeout=6)

    def action_cycle_sort(self) -> None:
        keys = [k for _, k, _ in COLUMNS if k not in {"mark", "flags"}]
        try:
            index = keys.index(self.sort_key)
        except ValueError:
            index = 0
        self.sort_key = keys[(index + 1) % len(keys)]
        self.sort_reverse = default_reverse(self.sort_key)
        self._refresh_table(self._current.full_name if self._current else None)

    def action_reverse_sort(self) -> None:
        self.sort_reverse = not self.sort_reverse
        self._refresh_table(self._current.full_name if self._current else None)

    def _set_token(self, key: str, value: str | None) -> None:
        """Replace key:... in the filter bar, then re-apply."""
        field = self.query_one("#filter", Input)
        try:
            tokens = shlex.split(field.value)
        except ValueError:
            tokens = field.value.split()
        kept = [t for t in tokens if t.partition(":")[0].lower() != key]
        if value is not None:
            kept.append(f"{key}:{value}")
        field.value = " ".join(kept)
        field.focus()

    def action_toggle_archived(self) -> None:
        current = self.active_query.archived
        self._set_token("archived", {None: "yes", True: "no", False: None}[current])

    def action_toggle_forks(self) -> None:
        current = self.active_query.fork
        self._set_token("fork", {None: "yes", True: "no", False: None}[current])

    def action_cycle_visibility(self) -> None:
        current = self.active_query.visibility
        nxt = {"all": "public", "public": "private", "private": "all"}[current]
        self._set_token("vis", None if nxt == "all" else nxt)

    def action_cycle_language(self) -> None:
        languages = sorted({r.language for r in self.repos if r.language})
        if not languages:
            return
        current = self.active_query.language
        if not current:
            nxt: str | None = languages[0]
        else:
            matches = [lang for lang in languages if current in lang.lower()]
            index = languages.index(matches[0]) if matches else -1
            nxt = languages[index + 1] if index + 1 < len(languages) else None
        self._set_token("lang", nxt)

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    # --------------------------------------------------------------- selection
    def _targets(self) -> list[Repo]:
        """Marked rows that are currently visible, else the cursor row."""
        marked = [r for r in self.visible_repos if r.full_name in self.marked]
        if marked:
            return marked
        if self.marked:
            return []  # everything marked is hidden by the current filter
        current = self._current
        return [current] if current else []

    def _refresh_marks(self) -> None:
        current = self._current
        self._refresh_table(current.full_name if current else None)

    def action_toggle_mark(self) -> None:
        repo = self._current
        if repo is None or not self.visible_repos:
            return
        if repo.full_name in self.marked:
            self.marked.discard(repo.full_name)
        else:
            self.marked.add(repo.full_name)
        self._refresh_marks()

    def action_mark_all(self) -> None:
        self.marked.update(r.full_name for r in self.visible_repos)
        self._refresh_marks()

    def action_clear_marks(self) -> None:
        self.marked.clear()
        self._refresh_marks()

    # ------------------------------------------------------------------ delete
    def action_delete(self) -> None:
        targets = self._targets()
        if not targets:
            if self.marked:
                self.notify(
                    "All marked repos are hidden by the filter",
                    title="delete",
                    severity="warning",
                    timeout=5,
                )
            return
        if not self.allow_delete:
            self.notify(
                "Deletion is locked. Start with --allow-delete to unlock it.",
                title="delete",
                severity="warning",
                timeout=6,
            )
            return

        def after_confirm(ok: bool | None) -> None:
            if ok:
                self.delete_repos(targets)

        self.push_screen(DeleteConfirm(targets), after_confirm)

    @work(thread=True, group="delete")
    def delete_repos(self, repos: list[Repo]) -> None:
        if not self.allow_delete:
            return
        deleted: list[str] = []
        failed: list[str] = []
        for repo in repos:
            try:
                self.client.delete_repo(repo.full_name)
                if self.client.get_repo(repo.full_name) is None:
                    deleted.append(repo.full_name)
                else:
                    failed.append(f"{repo.full_name}: still exists after DELETE")
            except Exception as exc:  # noqa: BLE001 - report, never crash the worker
                failed.append(f"{repo.full_name}: {exc}")
        self.call_from_thread(self._deleted, deleted, failed)

    def _deleted(self, deleted: list[str], failed: list[str]) -> None:
        if deleted:
            gone = set(deleted)
            self.repos = [r for r in self.repos if r.full_name not in gone]
            for name in gone:
                self.traffic.pop(name, None)
                self.marked.discard(name)
            if self.use_cache:
                self.client.save_cache(self.owner, self.repos)
            self._apply()
            self.notify(f"{len(deleted)} deleted and verified (404)", title="deleted", timeout=5)
        if failed:
            self.notify(
                "\n".join(failed),
                title=f"{len(failed)} not deleted",
                severity="error",
                timeout=10,
            )

    # ----------------------------------------------------------------- archive
    def action_archive(self) -> None:
        targets = self._targets()
        if not targets:
            if self.marked:
                self.notify(
                    "All marked repos are hidden by the filter",
                    title="archive",
                    severity="warning",
                    timeout=5,
                )
            return
        # Archive everything unless every target is already archived.
        archived = not all(repo.archived for repo in targets)
        self.set_archived(targets, archived)

    @work(thread=True, group="archive")
    def set_archived(self, repos: list[Repo], archived: bool) -> None:
        done: list[str] = []
        failed: list[str] = []
        for repo in repos:
            try:
                self.client.set_archived(repo.full_name, archived)
                done.append(repo.full_name)
            except Exception as exc:  # noqa: BLE001 - report, never crash the worker
                failed.append(f"{repo.full_name}: {exc}")
        self.call_from_thread(self._archived, done, archived, failed)

    def _archived(self, names: list[str], archived: bool, failed: list[str]) -> None:
        if names:
            changed = set(names)
            self.repos = [
                replace(repo, archived=archived) if repo.full_name in changed else repo
                for repo in self.repos
            ]
            if self.use_cache:
                self.client.save_cache(self.owner, self.repos)
            self._apply()
            verb = "archived" if archived else "unarchived"
            self.notify(f"{len(names)} repo(s) {verb}", title=verb, timeout=4)
        if failed:
            self.notify(
                "\n".join(failed),
                title=f"{len(failed)} not {'archived' if archived else 'unarchived'}",
                severity="error",
                timeout=10,
            )
