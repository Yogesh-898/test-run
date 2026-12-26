-- Run once in the Supabase SQL editor, after supabase_projects.sql (safe to run again).
-- One project per name, ignoring case, spaces, hyphens and underscores. Nothing is deleted or renamed.
-- The last statement lists duplicates that already exist ("No rows returned" = none).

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
