-- Storage for the daily session-quality grader. Run supabase/cc_token_usage.sql first.
-- Safe to re-run. Only the secret key reads or writes these objects: RLS is on, there are no policies.

create table if not exists public.cc_session_grades (
  id bigint generated always as identity primary key,
  remote_session_id text not null,
  session_id text not null default '',   -- joins cc_token_usage.session_id, '' when unknown
  title text,
  repo text,
  session_created_at timestamptz not null,
  graded_at timestamptz not null default now(),
  graded_through timestamptz not null,
  rubric_version text not null,
  grader_model text,
  outcome text not null check (outcome in ('delivered', 'partial', 'failed', 'waiting')),
  -- real cannot hold 0.1 exactly, so compare the rounded value
  efficiency real not null check (round(efficiency::numeric, 1) in (0.1, 0.4, 0.7, 1.0)),
  pass boolean not null,
  user_turns int not null check (user_turns >= 0),
  tool_calls int not null check (tool_calls >= 0),
  tool_errors int not null check (tool_errors >= 0),
  user_corrections int not null check (user_corrections >= 0),
  hidden_workarounds int not null check (hidden_workarounds >= 0),
  cost_usd numeric,
  coverage_complete boolean not null,
  findings jsonb not null default '[]' check (jsonb_typeof(findings) = 'array'),
  unique (remote_session_id, rubric_version)
);

create table if not exists public.cc_improvement_proposals (
  id bigint generated always as identity primary key,
  pattern_key text not null,
  fix_target text not null,
  target text not null,
  title text not null,
  proposed_change text not null,
  evidence text[] not null,
  status text not null default 'proposed'
    check (status in ('proposed', 'pr_open', 'applied', 'rejected', 'not_working')),
  attempt int not null default 1 check (attempt in (1, 2)),
  pr_url text,
  created_at timestamptz not null default now(),
  applied_at timestamptz,
  rejected_at timestamptz,
  suppress_until timestamptz
);

create table if not exists public.cc_quality_reports (
  week date primary key,
  summary_md text not null,
  created_at timestamptz not null default now()
);

alter table public.cc_session_grades enable row level security;
alter table public.cc_improvement_proposals enable row level security;
alter table public.cc_quality_reports enable row level security;
revoke all on public.cc_session_grades from anon, authenticated;
revoke all on public.cc_improvement_proposals from anon, authenticated;
revoke all on public.cc_quality_reports from anon, authenticated;

-- Weekly quality trend per rubric version, with token use from the usage rows.
create or replace view public.cc_quality_weekly with (security_invoker = true) as
select date_trunc('week', g.session_created_at)::date as week,
       g.rubric_version,
       count(*)                                  as graded,
       avg(g.efficiency)                         as mean_efficiency,
       avg(g.pass::int)                          as pass_rate,
       avg(g.hidden_workarounds)                 as hidden_per_session,
       avg(g.user_corrections)                   as corrections_per_session,
       avg(u.total)                              as tokens_per_session,
       avg(g.cost_usd)                           as cost_per_session
from public.cc_session_grades g
left join public.cc_usage_sessions u
  on g.session_id <> '' and u.session_id = g.session_id
group by 1, 2
order by 1, 2;

-- How many sessions hit each finding pattern per week.
create or replace view public.cc_pattern_weekly with (security_invoker = true) as
select date_trunc('week', g.session_created_at)::date as week,
       f ->> 'pattern_key'                       as pattern_key,
       f ->> 'fix_target'                        as fix_target,
       count(distinct g.remote_session_id)       as sessions
from public.cc_session_grades g
cross join lateral jsonb_array_elements(g.findings) as f
group by 1, 2, 3
order by 1, 2, 3;

revoke all on public.cc_quality_weekly from anon, authenticated;
revoke all on public.cc_pattern_weekly from anon, authenticated;
