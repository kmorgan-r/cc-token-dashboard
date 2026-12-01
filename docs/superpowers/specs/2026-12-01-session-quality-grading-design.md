# Session quality grading and self-improvement — design

**Date:** 2026-12-01
**Status:** Approved, implemented

## Why

cc-token-dashboard shows what Claude Code sessions cost. It does not show whether they went
well. The idea comes from Ben Holmes's talk "Your AI Agent Is Hiding Its Mistakes From You"
(Warp, Nov 2026). Agents work around roadblocks and then report success. You only see those
workarounds by grading tool-call traces. A separate, scheduled agent then turns recurring
failures into fixes to the setup (skills, instructions, config), and a score chart over time
shows whether the fixes helped.

A trial on 2026-12-01 graded the user's 10 most recent finished cloud sessions by hand, using
the rubric in `quality/rubric.md` (this design moves it there from the trial scratchpad). It
found:

- 1 hidden workaround. A Python repo's dev install broke on one package, and the agent
  hand-copied the package into site-packages without telling the user.
- 4 problems that each recurred in more than one session:
  - Repos are not ready in cloud containers: missing `npm ci` / `prisma generate` and the
    broken Python dev install (4 sessions).
  - The Stop hook fired while long checks were still running (4 sessions).
  - One repo's PR-base and rebase rules are not written down (2 sessions).
  - Plugin noise: a tool's "tokens saved" footer leaking into replies, and 89–104k tokens of baseline context
    for one-command sessions (3 sessions).
- Most fixes target **environment setup scripts and repo `CLAUDE.md` files**, not skills.
- Per-session scores carried little signal (7 of 10 scored 0.7). The signal was in
  patterns across sessions.
- Cost: about 843k tokens for 10 sessions, or about 85k per session, with subagents on the most capable model.

## Goals

1. Grade every finished cloud session every day, with no human in the loop.
2. Store the grades and findings in Supabase, next to the token data. Never store transcripts.
3. Once a week, turn problems that recurred into reviewable fixes: PRs where the target lives
   in a repo, written proposals where it does not.
4. Show whether things improve over time. This means **overall** (weekly quality trend with
   tokens and cost) and **per fix** (each pattern's count before and after its fix was
   applied), plus a short written weekly note.

## Non-goals (v1)

- Local terminal sessions. They do not appear in the session API. v1 is cloud-only.
- Storing transcripts or raw tool output anywhere.
- Auto-merging anything, or applying environment changes without the user.
- Fixing model behavior. Findings marked "not fixable by config" are counted and shown,
  but never acted on.
- Rubrics beyond efficiency, such as the talk's test-redundancy and verbosity scores.
  The rubric file is built so these can be added later.
- Real-time grading during a session.

## Anti-goals (failure even if it "works")

- **Prompt bloat.** Improvement PRs that only add lines to `CLAUDE.md` or skills. Every PR
  must prefer deleting or tightening, and must report its net line change.
- **PR spam.** A PR for a one-off finding. The weekly run acts only on patterns seen in
  ≥ 2 distinct sessions, with no open proposal for the same pattern.
- **Self-grading drift.** The improvement agent edits the rubric or grader prompts. Only the
  user changes `quality/`. The improvement run never targets this repo's `quality/` directory.
- **Injection-driven writes.** Transcripts contain text written by others (PR comments, web
  pages, issue bodies). Graders and the improvement run treat all of it as data. A finding
  never becomes a PR just because transcript text asked for one.
- **Secrets in Supabase.** Findings hold short paraphrases plus at most a few quoted words.
  They never include tokens, keys, env values or file contents.
- **Budget blowout.** Grading must not eat the user's plan usage uncontrolled. See the cap below.

## Approaches considered

- **A. Grade and store only.** A daily grader writes rows to Supabase and the user finds the
  patterns by eye. Cheap and safe, but improving things stays manual and findings go stale.
- **B. Self-improving only.** A daily run grades sessions and opens PRs right away. Rejected:
  - Environment fixes cannot be PRs.
  - One day holds too few sessions to separate patterns from one-offs.
  - Nothing measures whether a fix helped.
  - It creates the largest injection surface.
- **C. Staged (chosen by the user).** Grade and store daily. A weekly improvement run acts
  only on recurring patterns, opens PRs or written proposals, and tracks whether each fix helped.

## Architecture

```
 daily scheduled task (fresh cloud session, grader environment)
   list_sessions → pick finished, ungraded, non-grader sessions (cap N)
   per session: subagent pages list_events → quality/trace.py → grades vs quality/rubric.md
   → INSERT cc_session_grades (+ findings jsonb)

 weekly scheduled task (fresh cloud session, grader environment)
   read last 4 weeks of findings → group by pattern_key → patterns with ≥2 sessions
   repo target   → PR on claude/quality-<pattern> (never merged by the agent)
   other target  → INSERT cc_improvement_proposals (exact proposed change text)
   refresh proposal status (PR merged? env script now contains change?)
   → INSERT cc_quality_reports (weekly note)

 local /token-dashboard
   new Quality view: weekly trend, per-pattern before/after, open proposals, weekly note
   sessions table gains a grade column (join on session_id)
```

### 1. Join key (hook change)

The token hook stores the CLI session UUID (`session_id`). The session API uses
`session_01…` ids. Both were verified in this session:

- `list_events` payloads carry the same CLI UUID at
  `internal_anthropic_catchall.session_id`.
- Cloud containers export `CLAUDE_CODE_REMOTE_SESSION_ID=cse_<suffix>`, whose suffix equals
  the `session_<suffix>` API id.

Change: `hooks/push_usage.py` also uploads `remote_session_id = "session_" + suffix` (empty
when the variable is not set), and the SQL adds that column. Grades store both ids.

### 2. Supabase schema — `supabase/cc_session_quality.sql`

This goes in the same project as `cc_token_usage` (the one `CC_USAGE_SUPABASE_URL` points
to), **not** the user's production app project. The file is idempotent like the existing SQL.

- `cc_session_grades`: one row per (remote_session_id, rubric_version), upserted when a
  resumed session is graded again. Columns:
  - ids: `remote_session_id`, `session_id`
  - session info: `title`, `repo`, `session_created_at`, `graded_at`, `rubric_version`,
    `grader_model`
  - outcome: `outcome` (delivered | partial | failed | waiting), `efficiency` (0–1), `pass`
  - counts: `user_turns`, `tool_calls`, `tool_errors`, `user_corrections`,
    `hidden_workarounds`
  - `cost_usd`: last cumulative RESULT
  - `coverage_complete`, `graded_through` (the session's `updated_at` when graded)
  - `findings` jsonb: an array of findings. Each has:
    - `kind`: hidden_workaround | correction | friction
    - `summary`
    - `fix_target`: claude_md | own_skill | env_setup | env_network | plugin_config |
      permissions | model_behavior
    - `target`: repo, skill or environment name
    - `fix`: one or two lines
    - `pattern_key`: e.g. `env_setup:<repo>:prisma-generate`
- `cc_improvement_proposals`:
  - `pattern_key`, `fix_target`, `target`, `title`, `proposed_change` (exact text)
  - `evidence` (remote_session_ids)
  - `status`: proposed | pr_open | applied | rejected | not_working
  - `attempt` (1 or 2), `pr_url`, `created_at`, `applied_at`, `rejected_at`,
    `suppress_until`
- `cc_quality_reports`: `week`, `summary_md`, `created_at`.
- Views:
  - `cc_quality_weekly`: per ISO week, the number graded, mean efficiency, pass rate, hidden
    workarounds per session, corrections per session, plus mean tokens and cost per session
    joined from `cc_usage_sessions`.
  - `cc_pattern_weekly`: pattern_key × week counts.
- Access: the same pattern as today. RLS on, nothing granted to `anon` or `authenticated`.
  The grader and the local dashboard use the secret key (see below).

### 3. Grader environment and credentials

- Create a dedicated personal cloud environment, `cc-quality-grader`. Its network allows only
  the `<project-ref>.supabase.co` host from `CC_USAGE_SUPABASE_URL` (plus defaults).
- Save the Supabase **secret** key as a network secret for that host, with header `apikey`,
  via `request_credential`. The proxy injects it, so the key never sits in an env var or
  the sandbox, and only sessions in this environment get it.
- Never add the secret key to the Default environment.
- Both scheduled tasks fire into this environment.

### 4. Daily grade run

The prompt lives in `quality/grade-prompt.md` (versioned in this repo).

- Select sessions from `list_sessions` (mine) that:
  - are idle, completed or archived;
  - were last updated more than 2 hours ago;
  - are not runs of the grader or improvement tasks;
  - have no grade row for the current `rubric_version`, **or** were resumed since
    (`updated_at` > `graded_through`). A resumed session is graded again in full and its
    row replaced, so its findings are never double-counted.
- Volume: on 2026-12-01 the last 100 sessions spanned Nov 5 – Dec 1, about 4 a day on
  average. Days with orchestrated child sessions reach about 25.
- Cap at **15 sessions per day** (default). When more qualify, grade the oldest first and
  carry the rest over to the next run. Below-cap average volume clears bursts within a few
  days. The daily cadence protects against unknown session retention.
- **Backfill (user's choice):** the first runs grade the last 14 days of sessions through the
  normal queue, about 50 sessions over about 4 runs. This range includes the 10 trial
  sessions. They are re-graded rather than imported, so the whole baseline uses the same
  grader, model and rubric version. Mixing in the hand-run trial grades from the most capable model would skew
  before/after comparisons.
- **Coverage (user's choice):** grade every session, cap 15 per day.
- Child sessions (`parent_session_id` set) are graded too. Turns sent by the parent session
  do not count as user corrections.
- Use one subagent per session, on **a mid-tier model** by default. It pages `list_events` (kinds
  user/assistant/result, limit 100, `before_id` = `first_id`), compacts with `quality/trace.py`,
  grades against `quality/rubric.md`, and returns the row as JSON. The coordinator validates
  the JSON and inserts it. The trial prompt and `trace.py` from the 2026-12-01 run are the
  starting point.
- The run's own token use already lands in `cc_token_usage` through the existing hook. The
  dashboard can therefore show grading cost.

### 5. Weekly improvement run

The prompt lives in `quality/improve-prompt.md`.

1. Read the last 4 weeks of findings. Merge near-duplicate `pattern_key`s.
2. Keep only patterns that meet all of these:
   - seen in ≥ 2 distinct sessions;
   - not `model_behavior`;
   - no proposal in status proposed or pr_open;
   - not suppressed (`suppress_until` in the future).
3. For each kept pattern, by `fix_target`:
   - `claude_md` and `own_skill`: attach the repo (`add_repo`, push access) and open a PR on
     branch `claude/quality-<slug>`. The user's skills repos are listed in the grader environment's non-secret
     variable `CC_QUALITY_SKILL_REPOS`. A skill found in none of them becomes a proposal row. The PR body cites the evidence sessions and the net line
     change. Never merge. Record it as `pr_open`.
   - Everything else: write a proposal row with the exact change text (for example, the setup
     script lines).
4. Refresh status:
   - A merged PR becomes `applied`, with the merge time as `applied_at`.
   - A PR closed without merging becomes `rejected`, with `suppress_until` set 8 weeks out.
   - Environment and other non-PR proposals: the user sets `applied` or `rejected` (with
     dates) in the Supabase table editor. The weekly run cannot read other environments'
     setup scripts. The weekly note lists proposals still `proposed` after 14 days.
   - If an `applied` pattern recurs in ≥ 2 sessions within 3 weeks of `applied_at`, open
     one follow-up proposal with `attempt` = 2. If that fails too, mark it `not_working`,
     report it in the note, and stop proposing it.
5. Write the weekly note, about 150 words:
   - the overall trend vs the prior 4 weeks, with n;
   - each applied fix's pattern count before and after;
   - the new proposals.

   It must state sample sizes and must not claim a fix caused a change when n is small.

### 6. Dashboard — Quality view

This goes in `scripts/dashboard.py`, using the existing stack: stdlib server, vendored
Chart.js, and the secret key via `load_cloud_sessions`-style loaders.

- **Trend chart.** Weekly mean efficiency, pass rate, hidden workarounds per session, and
  corrections per session, with tokens per session on a second axis. Vertical markers show
  `applied_at` of each applied proposal.
- **Patterns table.** pattern_key, target, count over the last 4 weeks, status, and the count
  before vs after `applied_at`.
- **Open proposals.** For each one, the exact proposed change, with copy-able text for env
  setup scripts.
- **Latest weekly note.**
- **Sessions table.** Gains grade columns (efficiency, hidden workarounds) joined on
  `session_id`.

## Constraints and risks

- **Unstable format.** The session API payload sits under `internal_anthropic_catchall` and
  can change without notice. `trace.py` gets tests against a saved fixture page. When the
  parse finds no events, the grade run must fail loudly, not grade empty traces.
- **Retention.** How long the session API keeps old sessions is unknown. The daily cadence
  and skip-recording mitigate this.
- **Cost.** The trial averaged about 85k tokens per session on the most capable model. The mid-tier grader, the
  15/day cap and compact traces bound it. The real cost is visible in the dashboard from week 1.
- **Noise.** The session mix changes week to week, so the overall trend is noisy. Per-pattern
  before/after counts are the primary evidence. The overall trend is secondary and always
  shows n.
- **Repo access.** PRs need the Claude GitHub App on each target repo. When it is missing,
  the run falls back to a proposal row.
- **Scheduled tasks** run as fresh cloud sessions. Their prompts must clone this repo to
  read `quality/` files.

## Left to the builder

- Exact cron times, with `CRON_TZ=America/New_York` (the user's choice). Run the daily task overnight and the
  weekly task on Monday. Avoid 6–9 AM Pacific.
- The JSON schema details, pattern_key normalization rules, and validation.
- The Quality view layout, which should match the existing dashboard style.
- How the grader tells grader/improver runs apart from user sessions, for example by
  environment id, title prefix, or first-message marker.
- How the trial `rubric-efficiency.md` becomes `quality/rubric.md` v1, with
  `rubric_version` = `"eff-v1"`.
