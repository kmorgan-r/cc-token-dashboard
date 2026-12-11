# cc-token-dashboard

A local browser dashboard and terminal report for per-PR / per-session Claude Code token usage. Ships as a Claude Code plugin.

## Install

```bash
/plugin marketplace add kmorgan-r/cc-token-dashboard
/plugin install cc-token-dashboard
```

On macOS and Windows alike, installing the plugin registers the SessionEnd hook automatically — no `settings.json` edits. Upgrades go through `/plugin update`.

## What it does

- A **SessionEnd hook** appends one row per session to `~/.claude/session-log.csv` (`timestamp_utc, session_id, cwd, branch, pr_number, transcript_path`). `gh` is optional; when absent or a branch has no PR, `pr_number` is empty and grouping falls back to branch.
- `/token-dashboard` launches a local HTTP server at `http://127.0.0.1:18765` rendering per-PR / per-branch / per-repo attribution. It reads every transcript under `~/.claude/projects` directly (subagents included), so running sessions and sessions from before the plugin was installed show up too; the CSV adds PR numbers for ended sessions. Cloud sessions are merged in from Supabase when configured (see below). Every request re-reads all sources, so Refresh is always live.
- `/token-statusline` adds `repo · branch · session tokens · today's tokens` to the terminal status line (see below).
- `python scripts/report.py` prints the same data to the terminal (handy over SSH and in scripts).

## Cloud sessions (Claude Code on the web)

Cloud containers are deleted after each session, so the local CSV and transcripts vanish with them. A **Stop hook** (`hooks/push_usage.py`) uploads each session's running totals to a Supabase table after every turn. It is a no-op unless both variables are set:

- `CC_USAGE_SUPABASE_URL` — e.g. `https://<project-ref>.supabase.co`
- `CC_USAGE_SUPABASE_KEY` — the project's **publishable** key (`sb_publishable_...`)

Setup:

1. Run `supabase/cc_token_usage.sql` in the project's SQL editor. It creates the `cc_token_usage` table and the `cc_usage_sessions` and `cc_usage_by_repo` views. The publishable key may only insert rows; it cannot read or change them. The file is safe to re-run: **run it again after each plugin upgrade, before cloud sessions pick up the new version**, or uploads with new columns are rejected.
2. In the cloud environment's settings, add the two variables above.
3. Add to the environment's setup script so every cloud session installs the plugin:

   ```bash
   claude plugin marketplace add kmorgan-r/cc-token-dashboard || true
   claude plugin install cc-token-dashboard@cc-token-dashboard || true
   ```

Rows are tagged `source = 'cloud'` or `'local'`, so setting the same two variables on your own machine tracks local sessions in the same table. PR numbers come from the GitHub REST API (`gh api`), which works in cloud sessions.

### See cloud sessions in the local dashboard

Set these on **your own machine only** — never in a cloud environment, because the secret key bypasses row-level security:

- `CC_USAGE_SUPABASE_URL` — as above
- `CC_USAGE_SUPABASE_SECRET_KEY` — the project's secret key (`sb_secret_...`)

`/token-dashboard` and `scripts/report.py` then merge the latest row of every cloud session (the `cc_usage_sessions` view) with your local transcripts; the Source column says which is which. If Supabase is unreachable, local data still shows with a warning. You can also browse `cc_usage_by_repo` in the Supabase table editor.

## Session quality grading (cloud)

A daily scheduled cloud session grades every finished, ungraded cloud session from the last 28 days (not before the backfill floor, 2026-11-17), oldest first, up to 15 a day (`quality/grade-prompt.md`). A weekly one finds recurring problems and proposes environment changes or opens PRs (`quality/improve-prompt.md`). Results land in the tables from `supabase/cc_session_quality.sql`; the local dashboard shows them in a **Quality** view once `CC_USAGE_SUPABASE_SECRET_KEY` is set on your machine.

Setup:

1. In the Supabase SQL editor run `supabase/cc_token_usage.sql`, then `supabase/cc_session_quality.sql`. Re-run both after each upgrade. Run the token SQL before cloud sessions get a plugin version with grading: it adds the `remote_session_id` column that the hook now sends. Until that column exists, the hook uploads its rows without the field.
2. Create a separate grader environment:
   - Allowed host: only the Supabase project host (`<project-ref>.supabase.co`).
   - Network secret: the project's **secret** key for that host, header `apikey`, no prefix. Never an env var.
   - Env vars: `CC_USAGE_SUPABASE_URL`, `CC_USAGE_SUPABASE_KEY` (publishable, so the hook records grader cost), and optionally `CC_QUALITY_SKILL_REPOS` (comma-separated `owner/repo` list the weekly run may search for skills to improve).
   - Setup script: the two plugin-install lines from "Cloud sessions" above.
3. Start one session in that environment with this repo: the grader session. A session that a scheduled task starts on its own can't grade, because it doesn't get `get_session`, `list_sessions` or `list_events`.
4. Create two scheduled tasks that send their message into the grader session (`persistent_session_id`), time zone America/New_York:
   - daily grade at 02:17, which follows `quality/grade-prompt.md`
   - weekly improve on Monday at 03:47, which follows `quality/improve-prompt.md`

   Each prompt starts with `cc-quality daily grade run.` or `cc-quality weekly improve run.`, and says: this message is the trigger text, and earlier runs in the conversation are history only. Pull or clone the default branch of this repo into a temporary directory, follow the prompt file from that clone, and send the final summary with PushNotification. Tasks that send into an existing session can't turn on run notifications. A run that fails still ends normally, with a report that starts `FAILED:`, so you only see it if it notifies you.

The grader session has your account's connectors. The grading subagents use this plugin's `cc-quality-grader` agent, which can call only Read, Write, Bash, ToolSearch and `list_events`, so they can't call connector tools. Bash is not sandboxed: it can reach anything the grader environment's network allows, including the Supabase project with the secret key. That network is the real limit, so keep its allowed hosts to the Supabase host. The daily run stops with `FAILED: setup` if that agent is missing.

The grader session reuses its first setup each time it resumes, so its setup script doesn't run again and the plugin never updates by itself. After each plugin upgrade, ask the grader session to run `claude plugin marketplace update cc-token-dashboard` and then `claude plugin update cc-token-dashboard@cc-token-dashboard`. The new version loads the next time the session starts Claude Code, normally at the next run.

Extra words in the task's prompt:

- `SMOKE` grades at most 2 sessions (daily task only).
- `DRY RUN` writes nothing and reports what it would do.
- `Grader model: <name>` picks the model for the grading subagents (daily task only).

Put them in the task's own prompt. Text you add when firing a task by hand arrives as a separate message after the run has started, so it doesn't change that run.

Before their first real runs, try `SMOKE` with `DRY RUN` on the daily task, and `DRY RUN` on the weekly task. Run `SMOKE` on the daily task again after each plugin upgrade that changes `agents/`.

### Marking proposals

Weekly runs store environment proposals in `cc_improvement_proposals`. After you act, open it in the Supabase table editor and set `status` together with its date:

- `applied` and `applied_at`
- `rejected` and `rejected_at` (optionally `suppress_until`, the date before which the pattern is not proposed again)

If you leave a date out, the next weekly run fills it: `applied_at` with the run time, `suppress_until` with the rejection date plus 56 days.

### Cost

Grading is an LLM run per session (roughly 85k tokens each in the design trial), capped at 15 sessions per day. Grader sessions report their own usage like any other, so the real cost shows in the dashboard from week one.

## Status line

Run `/token-statusline` once. It points `statusLine` in `~/.claude/settings.json` at `scripts/statusline.py`, which prints e.g.

```
kmorgan-r/cc-token-dashboard · main · session 412.0k · today 3.1M
```

"today" counts sessions in the same project folder active since local midnight. Plugins cannot register a status line themselves and the plugin's path includes its version, so **re-run `/token-statusline` after each upgrade**. It will not replace a different status line you already have unless you confirm. The status line is a terminal feature; Claude Code's docs do not say the web or mobile apps show it.

## Plan cost

The dashboard's `$` column and pie-chart tooltips multiply each group's percentage share by a plan cost you set in the controls bar (`Plan $`). The value persists in your browser's `localStorage`, so a colleague on a different plan tier gets correct numbers with no install step. The server stays stateless and returns only token counts.

## Offline

Chart.js is vendored at `vendor/chart.umd.min.js` and served locally. The browser loads nothing from a third party at runtime; the dashboard server contacts Supabase only when `CC_USAGE_SUPABASE_SECRET_KEY` is set.

## Data location

`~/.claude/session-log.csv` is user data and lives outside the plugin directory so it survives plugin upgrades. **Uninstalling the plugin leaves the CSV behind** — delete it manually if you want it gone.

## Requirements

- Python 3 on PATH (`python3` on macOS, `python` or `py -3` on Windows). The launcher shim `hooks/run.sh` finds whichever exists and exits silently if none is found, so a missing Python never breaks your session.
- `git` on PATH for repo attribution. `gh` is optional (only used to resolve PR numbers).

## Development

```bash
python -m unittest discover -s tests -v   # run the ccusage tests
python scripts/dashboard.py --no-open    # serve the dashboard
python scripts/report.py --by pr         # terminal report
```