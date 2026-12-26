-- Run once in the Supabase SQL editor (safe to run again).
-- The app connects with the secret (service_role) key. Public (anon / publishable) and signed-in keys get no access.

create table if not exists public.app_state (
    name    text primary key,
    data    jsonb not null,
    version bigint not null
);

create table if not exists public.audit_log (
    seq    bigint primary key,
    record text not null              -- exact JSON of the hash-chained record
);

create table if not exists public.locks (
    name       text primary key,
    owner      text not null,
    expires_at timestamptz not null
);

create table if not exists public.selections (     -- one row per "Select pump" press
    id         bigint generated always as identity primary key,
    created_at timestamptz not null default now()
);
alter table public.selections
    add column if not exists username  text,
    add column if not exists role      text,
    add column if not exists division  text,
    add column if not exists flow      double precision,
    add column if not exists flow_unit text,
    add column if not exists head      double precision,
    add column if not exists head_unit text,
    add column if not exists flow_m3h  double precision,
    add column if not exists head_m    double precision,
    add column if not exists sp_gr     double precision,
    add column if not exists models    jsonb,
    add column if not exists result    jsonb;

-- row level security on, with no policies: nothing is visible to anon or authenticated
alter table public.app_state  enable row level security;
alter table public.audit_log  enable row level security;
alter table public.locks      enable row level security;
alter table public.selections enable row level security;

revoke all on public.app_state, public.audit_log, public.locks, public.selections from public, anon, authenticated;
revoke all on public.audit_log from service_role;
grant select, insert on public.audit_log to service_role;          -- append only
grant select, insert, update, delete on public.app_state, public.locks, public.selections to service_role;

create or replace function public.acquire_lock(p_name text, p_owner text, p_seconds int)
returns boolean
language plpgsql
set search_path = ''
as $$
begin
    insert into public.locks as l (name, owner, expires_at)
    values (p_name, p_owner, now() + make_interval(secs => p_seconds))
    on conflict (name) do update set owner = excluded.owner, expires_at = excluded.expires_at
        where l.expires_at < now();
    return found;
end;
$$;

revoke all on function public.acquire_lock(text, text, int) from public, anon, authenticated;
grant execute on function public.acquire_lock(text, text, int) to service_role;

-- projects (the same as supabase_projects.sql)

create table if not exists public.projects (
    name_key   text primary key,          -- name without case or extra spaces
    name       text not null,
    created_by text not null,
    role       text not null,
    created_at timestamptz not null default now()
);
alter table public.selections add column if not exists project text;

-- nothing for public (anon / publishable) or signed-in Supabase keys; only the app's secret key
alter table public.projects enable row level security;
revoke all on public.projects from public, anon, authenticated, service_role;
grant select, insert on public.projects to service_role;

notify pgrst, 'reload schema';

-- unique project names (the same as supabase_project_names.sql)

create or replace function public.project_match_key(p text) returns text
language sql immutable set search_path = ''
as $$ select lower(regexp_replace(normalize(p, NFC), '[[:space:]_‐‑‒–—―−-]+', '', 'g')) $$;

alter table public.projects add column if not exists match_key text;

-- existing rows: only the oldest of each duplicate group takes the key, so the unique index can be built
update public.projects p set match_key = public.project_match_key(p.name)
from (select name_key, row_number() over (partition by public.project_match_key(name)
                                          order by (match_key is null), created_at, name_key) as n
      from public.projects) r
where p.name_key = r.name_key and r.n = 1 and p.match_key is null;

create unique index if not exists projects_match_key_uq on public.projects (match_key);

create or replace function public.projects_set_match_key() returns trigger
language plpgsql set search_path = ''
as $$
begin
    new.match_key := public.project_match_key(new.name);
    return new;
end;
$$;

create or replace trigger projects_match_key before insert or update of name on public.projects
for each row execute function public.projects_set_match_key();

revoke all on function public.project_match_key(text), public.projects_set_match_key() from public, anon, authenticated;
grant execute on function public.project_match_key(text), public.projects_set_match_key() to service_role;
notify pgrst, 'reload schema';

select public.project_match_key(name) as compared_as, count(*) as projects,
       string_agg(name || ' (by ' || created_by || ', ' || created_at::date || ')', '; ' order by created_at) as names
from public.projects
group by 1
having count(*) > 1;
