-- sitescout's usage log and access keys (SPEC.md, Deployment and Spend Control).
--
-- Only the backend reads or writes these, with the project's secret key (the service_role). Row level security is
-- on with no policies, table privileges are revoked from the public roles, and so is the spend function. Cell data
-- never goes in Postgres.
--
-- Nothing here holds a raw IP or a raw key: ip_hash is an HMAC of the client's address and key_hash a SHA-256 of
-- the token. To revoke a key, set expires_at; rows in scout_runs keep referring to it.

create table public.access_keys (
  id          uuid primary key default gen_random_uuid(),
  key_hash    text not null unique,
  label       text not null,
  expires_at  timestamptz,
  created_at  timestamptz not null default now()
);

create table public.scout_runs (
  id          uuid primary key default gen_random_uuid(),
  created_at  timestamptz not null default now(),
  ip_hash     text not null,
  key_id      uuid references public.access_keys,
  question    text not null check (char_length(question) <= 500),
  model       text not null,
  cost_usd    numeric(10, 6) not null,
  latency_ms  int not null,
  status      text not null check (status in ('ok', 'budget_exceeded', 'validator_failed', 'provider_error')),
  trace_id    text
);

-- The hourly limits: the latest runs from one IP without a key, or with one key. The key index also covers the
-- foreign key.
create index scout_runs_ip_hash_created_at_idx on public.scout_runs (ip_hash, created_at desc) where key_id is null;
create index scout_runs_key_id_created_at_idx on public.scout_runs (key_id, created_at desc);
-- The daily cap: today's runs.
create index scout_runs_created_at_idx on public.scout_runs (created_at);

alter table public.access_keys enable row level security;
alter table public.scout_runs enable row level security;
revoke all on public.access_keys, public.scout_runs from anon, authenticated;

-- Model spend since a time, for runs with a key (keyed) or without one: the two pools of the daily cap.
create function public.scout_spent_since(since timestamptz, keyed boolean)
returns numeric
language sql
stable
set search_path = ''
as $$
  select coalesce(sum(cost_usd), 0)
  from public.scout_runs
  where created_at >= since and (key_id is not null) = keyed
$$;

-- New functions are executable by everyone by default; this one is for the backend only.
revoke execute on function public.scout_spent_since(timestamptz, boolean) from public, anon, authenticated;
grant execute on function public.scout_spent_since(timestamptz, boolean) to service_role;
