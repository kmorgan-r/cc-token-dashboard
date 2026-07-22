# cc-token-dashboard — packaging design

**Date:** 2026-07-22
**Status:** Approved, ready for implementation planning

## Problem

A working Claude Code token-usage dashboard exists as three loose files in `~/.claude/hooks/`:

- `log-session-end.py` — SessionEnd hook appending session metadata to `~/.claude/session-log.csv`
- `token-dashboard.py` — stdlib HTTP server rendering a browser dashboard from that CSV joined against transcript JSONLs
- `token-report.py` — CLI equivalent
- `token-dashboard.cmd` — Windows double-click launcher

It is not installable by anyone else. Installing it today means manually copying files, hand-editing `settings.json` to register the hook, and being on Windows. Several values are hardcoded to the author's setup.

## Goal

Package it so one or two macOS colleagues can install it in two commands, and so the author (on Windows) can keep using the same artifact.

Explicitly out of scope: public release polish, multi-plan pricing tables, a published marketplace listing.

## Approach

Ship as a **Claude Code plugin** in a GitHub repo that doubles as its own marketplace.

```
/plugin marketplace add kmorgan-r/cc-token-dashboard
/plugin install cc-token-dashboard
```

The plugin's `hooks/hooks.json` registers the SessionEnd hook automatically, so installation never touches the user's `settings.json`. Upgrades go through `/plugin update`.

Rejected alternatives:

- **Repo + `install.py`** — copies files into `~/.claude/hooks/` and patches `settings.json`. Same implementation effort, but mutating a user's settings file is invasive, has no clean uninstall, and no update path.
- **Zip/gist + README** — least work to produce, worst to install: manual copy, manual JSON edit, manual launcher.

## Repository layout

```
cc-token-dashboard/
├── .claude-plugin/
│   ├── marketplace.json          # repo hosts itself as a marketplace
│   └── plugin.json               # name, version, description, author
├── hooks/
│   ├── hooks.json                # SessionEnd → run.sh log_session_end.py
│   ├── run.sh                    # python interpreter resolver
│   └── log_session_end.py
├── scripts/
│   ├── ccusage.py                # shared parsing/aggregation module
│   ├── dashboard.py              # HTTP server + embedded HTML
│   └── report.py                 # terminal report
├── vendor/
│   └── chart.umd.min.js
├── commands/
│   └── token-dashboard.md        # /token-dashboard slash command
├── tests/
│   ├── fixtures/                 # sample transcript JSONL + session-log CSV
│   └── test_ccusage.py
├── README.md
└── LICENSE
```

## Components

### `scripts/ccusage.py` (new)

The single source of truth for reading usage data. Currently `sum_transcript()` and `load_sessions()` are copy-pasted between `token-dashboard.py` and `token-report.py`; they will drift. Extracting them is the main structural change.

Public surface:

- `sum_transcript(path) -> dict | None` — sums `input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens` and turn count over a transcript JSONL. Returns `None` when the file is missing or unreadable.
- `load_sessions(since=None, until=None) -> list[dict]` — reads `~/.claude/session-log.csv`, filters on the `YYYY-MM-DD` prefix of `timestamp_utc`, and dedupes to the latest row per `session_id` (SessionEnd fires again on each resume).
- `repo_from_cwd(cwd) -> str` — derives `owner/name` from `git remote get-url origin`, memoized per cwd, empty string on any failure.
- `build_report(by, since, until) -> dict` — joins the two, groups by `pr` / `branch` / `repo`, returns groups, per-session rows, and totals.

Depends on: stdlib only, plus `git` on PATH for `repo_from_cwd`.

### `hooks/log_session_end.py`

Logic unchanged. Renamed from `log-session-end.py` — a hyphen makes the file unimportable as a Python module, and the underscore matches the script naming elsewhere.

Reads the hook payload from stdin, resolves branch via `git rev-parse --abbrev-ref HEAD` and PR number via `gh pr view`, appends a row to `~/.claude/session-log.csv` with header `timestamp_utc, session_id, cwd, branch, pr_number, transcript_path`.

`gh` is optional: when absent or the branch has no PR, `pr_number` is empty and grouping falls back to branch.

### `hooks/run.sh`

Resolves a Python interpreter, trying `python3`, then `python`, then `py -3`, and execs the script passed as its first argument. Needed because the author is on Windows (`python`) and the colleagues are on macOS (`python3`); `hooks.json` cannot branch on platform. Invoked as `bash "${CLAUDE_PLUGIN_ROOT}/hooks/run.sh" "${CLAUDE_PLUGIN_ROOT}/hooks/log_session_end.py"`, matching how first-party plugins shim Python.

Exits 0 without output if no interpreter is found — a missing Python must not break the user's session.

### `scripts/dashboard.py`

Threaded stdlib HTTP server, default `127.0.0.1:18765`. Routes:

- `GET /` → the embedded HTML page
- `GET /api/report?by=&since=&until=` → JSON from `ccusage.build_report`
- `GET /vendor/chart.js` → the vendored Chart.js bundle (new)

Every request re-parses the CSV and transcripts, so Refresh always reflects current state.

**Plan cost becomes client-side.** The hardcoded `PLAN_COST = 200` is replaced by a number input in the controls bar, persisted to `localStorage`. The server returns only token counts; the `$` column and pie-chart tooltips are a pure client-side multiply against the percentage share. This keeps the server stateless, adds no config file, and lets a colleague on a different plan tier get correct numbers with no install step.

**Chart.js is vendored** at `vendor/chart.umd.min.js` and served locally, replacing the jsdelivr CDN `<script>` tag. The dashboard then works offline and pulls nothing from a third party at runtime.

Everything else carries over unchanged: dark theme, group-by PR/branch/repo, billing periods running the 2nd of a month through the 1st of the next, stat tiles, groups table, top-50 sessions table.

### `scripts/report.py`

Terminal equivalent, kept because it is useful over SSH and in scripts. Reduced to argument parsing and formatting once the shared logic moves to `ccusage.py`.

### `commands/token-dashboard.md`

Slash command `/token-dashboard` that launches `scripts/dashboard.py` in the background via `${CLAUDE_PLUGIN_ROOT}` and reports the URL. This replaces `token-dashboard.cmd` and works identically on macOS and Windows, removing the need for per-platform launcher files.

## Data flow

```
session ends
   └─> SessionEnd hook (log_session_end.py)
         └─> appends row to ~/.claude/session-log.csv
                                  │
/token-dashboard                  │
   └─> dashboard.py ──> ccusage.load_sessions() ──┘
                    └─> ccusage.sum_transcript(transcript_path) per session
                    └─> ccusage.build_report() ──> JSON ──> browser
                                                              └─> × plan cost (localStorage)
```

`session-log.csv` lives in `~/.claude/`, not in the plugin directory, because it is user data that must survive plugin upgrades. Consequence: uninstalling the plugin leaves the CSV behind. This is documented in the README rather than solved.

## Error handling

The guiding rule: this is observability tooling and must never disrupt a session or lose data.

- The hook wraps git and `gh` calls in try/except with short timeouts and falls back to empty values. A missing `gh`, a detached HEAD, or a non-git cwd all produce a usable row.
- `run.sh` exits silently when no interpreter is found.
- `sum_transcript` returns `None` for missing or unreadable transcripts; those sessions are skipped rather than counted as zero, so a deleted transcript does not silently understate a group.
- Malformed JSONL lines are skipped individually — a single bad line must not discard a whole session.
- `/api/report` returns HTTP 500 with a JSON `error` field; the page surfaces it in the status line instead of rendering stale numbers.
- The CSV is append-only and never rewritten, so a crash mid-write costs at most one row.

## Testing

`tests/test_ccusage.py` using stdlib `unittest` against checked-in fixtures (a small transcript JSONL and a session-log CSV):

- token summing across multiple usage-bearing lines, including cache fields
- malformed JSONL lines skipped without failing the file
- missing transcript path returns `None`
- session dedupe keeps the latest row per `session_id`
- `since` / `until` date filtering is inclusive on both ends
- grouping by pr / branch / repo, including the `(no PR)` and `(no remote)` fallback keys

No network, no git, no live Claude Code session required — `repo_from_cwd` is stubbed.

Manual smoke test before handing it over: install the plugin from a clean checkout, end a session, confirm a new CSV row, run `/token-dashboard`, confirm the page renders and the plan-cost input recomputes the `$` column.

## Open questions

None.
