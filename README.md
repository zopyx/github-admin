# github-admin

A terminal UI for a GitHub account or organisation: every repository in one table
with last activity, language, stars, size and flags — filterable, sortable, and
with a deliberately slow delete path.

![screenshot](docs/screenshot.png)

Built with [Textual](https://textual.textualize.io/), Rich, httpx and Python 3.15.

## What it does

- Lists **all** repositories of the owner — including private ones (168 for `zopyx`
  at the time of writing; the plain `/users/{owner}/repos` endpoint silently hides
  private repos, this tool does not).
- Shows two different "last usage" dates plus 14-day traffic:
  - **Last commit** — newest commit on the default branch (real work),
  - **Last push** — newest push to any branch (can be newer than the last commit,
    e.g. after a force-push or a push to a side branch),
  - **14d traffic** — views and clones, loaded per repo on demand (`i`).
- Filter with a small query language (`lang:python`, `vis:private`, `stars:>10`,
  `age:>6mo`, plain text, `-exclude`, …) — typing filters live.
- Mark any number of rows (`space`, `*` for all visible) and act on the whole
  selection: **delete** it with one confirmation, or **archive / unarchive** it
  (archiving is reversible, so it runs immediately).
- Sort by any column: click the header, or `s` to cycle and `S` to reverse.
- Detail pane with description, branch, topics, sizes, exact dates and ages.
- Caches the repo list locally (10 min) so restarts are instant; `r` refreshes.
- Delete only on explicit request with a single confirmation listing every
  target.

## Install

```bash
git clone https://github.com/zopyx/github-admin
cd github-admin
uv sync
uv run github-admin            # watches your own account
uv run github-admin plone      # any user or org you can see
```

Needs `gh auth login` (a token with `repo` scope) or `GITHUB_TOKEN` in the
environment. Deletion additionally needs the `delete_repo` scope and the
`--allow-delete` flag.

```
usage: github-admin [owner] [--allow-delete] [--ttl SECONDS] [--no-cache]
```

## Keys

| key | action |
| --- | --- |
| `/` | jump to the filter bar |
| `enter` | leave the filter bar, back to the table |
| `esc` | clear the filter |
| `r` | refresh from GitHub |
| `i` | load 14-day traffic for the selected repo |
| `o` / `y` | open in browser / copy clone URL |
| `space` | mark / unmark the row under the cursor |
| `*` | mark all visible rows |
| `c` | clear all marks |
| `s` / `S` | next sort column / reverse direction |
| `a` / `f` | archived: any → yes → no (filter cycle) |
| `v` | visibility: all → public → private |
| `l` | next language |
| `A` | archive marked rows (or the cursor row); `A` again unarchives them |
| `d` | delete marked rows (or the cursor row), one confirmation |
| `?` | help |
| `q` | quit |

Clicking a column header sorts by that column; clicking it again reverses.

## Filter language

Space separated; quoted phrases allowed. Everything is case-insensitive.

```
plone                name, description, topics or language contains "plone"
-legacy              exclude matches
lang:python          language contains "python" (lang:py works too)
vis:private          all | public | private
archived:yes         yes | no | any
fork:no              yes | no | any
stars:>10            any comparator (>=, >, <=, <, =); bare number means >=
issues:>0            open issues and pull requests
age:>6mo             time since last activity: 30d, 6w, 2mo, 1y
size:<10mb           repository size
```

Invalid input (e.g. `vis:secret`) is reported in the filter bar and the current
result set is kept.

## Deletion safety

Deleting a repository is irreversible on GitHub, so the tool keeps one hard gate:

![delete confirmation](docs/delete-confirm.png)

1. Deletion is **locked** unless the app was started with `--allow-delete`.
   Pressing `d` in a locked app only shows a warning.
2. `d` opens **one** confirmation dialog that lists every target (name, owner,
   visibility, size, last activity), so a multi-delete is never blind. Cancel
   has the keyboard focus — Enter is the safe choice.
3. After the API calls the tool re-fetches every repo: an item is only removed
   from the table and reported as deleted when GitHub answers **404**.
   Per-repo failures are reported and leave the repo in the list.

Archiving needs no confirmation because GitHub lets you unarchive at any time —
`A` toggles `archived` via `PATCH /repos/{owner}/{repo}`.

## Notes and limits

- GitHub keeps traffic data for 14 days only; there is no API for "last opened".
  `Last commit` / `Last push` are the honest long-term proxies.
- The repo list uses `/user/repos` for your own account and `/orgs/{owner}/repos`
  for organisations, so private repositories are included.
- Last commit dates are fetched in batches of 50 via one GraphQL query instead of
  one REST request per repo.
- Archiving uses `PATCH /repos/{owner}/{repo}` with `{"archived": true|false}`;
  a repo admin can always reverse it.
- Cache: `~/Library/Caches/github-admin/repos-<owner>.json` on macOS,
  `~/.cache/github-admin/` on Linux. Refresh with `r` or `--ttl 0`.

## Development

```bash
uv sync
uv run pytest            # 50 tests, incl. headless Textual app tests
uv run ruff check .
uv run ruff format --check .
```

CI runs the same three commands on Python 3.15 (`.github/workflows/ci.yml`).

## License

MIT — see [LICENSE](LICENSE).
