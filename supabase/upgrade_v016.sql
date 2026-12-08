-- Run once in the Supabase SQL editor (new installs: setup.sql already contains this). Safe to run more than once.
-- v0.16: the Quick bar. Shortcuts (links, folders, terminals) are saved per room, so the PC and the phone share one list:
-- a shortcut added or renamed on one shows on the other. The apps work out groups and default names themselves; the server
-- only stores what was saved (name is NULL while the shortcut still has its automatic name).

create table if not exists public.quick_items (
  room     text not null check (char_length(room) between 12 and 64),
  id       text not null check (char_length(id) between 6 and 40),
  kind     text not null check (kind in ('url', 'folder', 'terminal')),
  target   text not null default '' check (char_length(target) <= 2000),   -- the address, folder path, or the folder the terminal opens in ('' = default)
  name     text check (char_length(name) <= 80),                            -- NULL = automatic name
  added_at timestamptz not null default now(),
  primary key (room, id)
);
create table if not exists public.quick_meta (
  room text primary key check (char_length(room) between 12 and 64),
  rev  bigint not null default 0                                            -- goes up on every change, so a device can tell cheaply that something changed
);
alter table public.quick_items enable row level security;
alter table public.quick_meta  enable row level security;
revoke all on public.quick_items, public.quick_meta from anon, authenticated;

create or replace function public.quick_rev(p_room text) returns bigint
language sql security definer set search_path = public as $$
  select coalesce((select rev from quick_meta where room = p_room), 0)
$$;

create or replace function public.quick_list(p_room text)
returns table (id text, kind text, target text, name text, added_at timestamptz)
language sql security definer set search_path = public as $$
  select i.id, i.kind, i.target, i.name, i.added_at from quick_items i where i.room = p_room order by i.added_at, i.id
$$;

-- Add a shortcut, or change an existing one (same id). At most 100 per room.
create or replace function public.quick_put(p_room text, p_id text, p_kind text, p_target text, p_name text) returns bigint
language plpgsql security definer set search_path = public as $$
declare r bigint;
begin
  if p_room is null or char_length(p_room) not between 12 and 64 then raise exception 'bad room'; end if;
  if p_kind = 'url' and p_target !~ '^https?://[^ ]+$' then raise exception 'bad link'; end if;
  if not exists (select 1 from quick_items where room = p_room and id = p_id)
     and (select count(*) from quick_items where room = p_room) >= 100 then raise exception 'too many shortcuts'; end if;
  insert into quick_items (room, id, kind, target, name)
    values (p_room, p_id, p_kind, p_target, nullif(btrim(coalesce(p_name, '')), ''))
  on conflict (room, id) do update set kind = excluded.kind, target = excluded.target, name = excluded.name;
  insert into quick_meta (room, rev) values (p_room, 1) on conflict (room) do update set rev = quick_meta.rev + 1
    returning rev into r;
  return r;
end $$;

create or replace function public.quick_delete(p_room text, p_id text) returns bigint
language plpgsql security definer set search_path = public as $$
declare r bigint;
begin
  delete from quick_items where room = p_room and id = p_id;
  insert into quick_meta (room, rev) values (p_room, 1) on conflict (room) do update set rev = quick_meta.rev + 1
    returning rev into r;
  return r;
end $$;

-- forget_room (v0.15) now wipes the shortcuts too
create or replace function public.forget_room(p_room text) returns void
language plpgsql security definer set search_path = public as $$
begin
  if p_room is null or char_length(p_room) not between 12 and 64 then return; end if;
  delete from messages     where room = p_room;
  delete from screenshots  where room = p_room;
  delete from clipboard    where room = p_room;
  delete from fs_results   where room = p_room;
  delete from pc_status    where room = p_room;
  delete from zip_uploads  where room = p_room;
  delete from live_frames  where room = p_room;
  delete from pc_files     where room = p_room;
  delete from pair_offers  where room = p_room;
  delete from quick_items  where room = p_room;
  delete from quick_meta   where room = p_room;
end $$;

grant execute on function public.quick_rev(text), public.quick_list(text), public.quick_put(text, text, text, text, text),
  public.quick_delete(text, text), public.forget_room(text) to anon, authenticated;
