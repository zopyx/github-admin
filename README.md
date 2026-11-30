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
- Sort by any column: click the header, or `s` to cycle and `S` to reverse.
- Detail pane with description, branch, topics, sizes, exact dates and ages.
- Caches the repo list locally (10 min) so restarts are instant; `r` refreshes.
- Delete only on explicit request with **two typed confirmations**.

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
| `s` / `S` | next sort column / reverse direction |
| `a` / `f` | archived: any → yes → no (filter cycle) |
| `v` | visibility: all → public → private |
| `l` | next language |
| `d` | delete (locked unless started with `--allow-delete`) |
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

Deleting a repository is irreversible on GitHub, so the tool makes it hard:

![second delete confirmation](docs/delete-confirm.png)

1. Deletion is **locked** unless the app was started with `--allow-delete`.
   Pressing `d` in a locked app only shows a warning.
2. First dialog: shows the repo's stats and requires typing the **exact repo name**.
3. Second dialog: shows the exact API call and requires typing
   `DELETE owner/name`.
4. After the API call the tool re-fetches the repo: the item is only removed from
   the table and reported as deleted when GitHub answers **404**.

Anything else — Escape, a typo, closing the dialog — cancels without side effects.

## Notes and limits

- GitHub keeps traffic data for 14 days only; there is no API for "last opened".
  `Last commit` / `Last push` are the honest long-term proxies.
- The repo list uses `/user/repos` for your own account and `/orgs/{owner}/repos`
  for organisations, so private repositories are included.
- Last commit dates are fetched in batches of 50 via one GraphQL query instead of
  one REST request per repo.
- Cache: `~/Library/Caches/github-admin/repos-<owner>.json` on macOS,
  `~/.cache/github-admin/` on Linux. Refresh with `r` or `--ttl 0`.

## Development

```bash
uv sync
uv run pytest            # 40 tests, incl. headless Textual app tests
uv run ruff check .
uv run ruff format --check .
```

CI runs the same three commands on Python 3.15 (`.github/workflows/ci.yml`).

## License

MIT — see [LICENSE](LICENSE).
