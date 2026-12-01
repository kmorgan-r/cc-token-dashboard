-- Storage for hooks/push_usage.py. Safe to re-run: run it again after each plugin upgrade.
-- One row per turn with the session's cumulative totals; the latest row per session wins.

create table if not exists public.cc_token_usage (
  id bigint generated always as identity primary key,
  created_at timestamptz not null default now(),
  session_id text not null,
  source text not null,          -- 'cloud' (Claude Code on the web) or 'local'
  cwd text,
  repo text,                     -- 'owner/name' from the git remote, '' when none
  branch text,
  input bigint not null,
  output bigint not null,
  cache_read bigint not null,
  cache_create bigint not null,
  total bigint not null,
  turns integer not null
);
alter table public.cc_token_usage add column if not exists pr_number text;
alter table public.cc_token_usage add column if not exists remote_session_id text;

create index if not exists cc_token_usage_session_idx
  on public.cc_token_usage (session_id, created_at desc);

-- The hook only holds the publishable key: it may add rows, never read or change them.
alter table public.cc_token_usage enable row level security;
revoke all on public.cc_token_usage from anon, authenticated;
grant insert on public.cc_token_usage to anon;
drop policy if exists "hook can insert" on public.cc_token_usage;
create policy "hook can insert" on public.cc_token_usage
  for insert to anon with check (total >= 0);

-- Latest row per session; the local dashboard reads this with the secret key.
-- security_invoker keeps RLS in force, so anon cannot read the views.
create or replace view public.cc_usage_sessions with (security_invoker = true) as
select distinct on (session_id) *
from public.cc_token_usage
order by session_id, created_at desc;

revoke all on public.cc_usage_sessions from anon, authenticated;

-- Per-repo totals.
create or replace view public.cc_usage_by_repo with (security_invoker = true) as
select coalesce(nullif(repo, ''), cwd) as repo,
       source,
       count(*)          as sessions,
       sum(turns)        as turns,
       sum(input)        as input,
       sum(output)       as output,
       sum(cache_read)   as cache_read,
       sum(cache_create) as cache_create,
       sum(total)        as total,
       max(created_at)   as last_active
from public.cc_usage_sessions
group by 1, 2
order by total desc;

revoke all on public.cc_usage_by_repo from anon, authenticated;
