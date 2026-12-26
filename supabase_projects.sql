-- Run once in the Supabase SQL editor of the existing database (safe to run again).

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
