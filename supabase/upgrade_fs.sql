-- Run once in the Supabase SQL editor (new installs: setup.sql already contains this). Safe to run more than once.
-- Adds a PC -> phone channel for folder / file-name listings (the phone's "Files" screen).
-- Same security model as everything else: the table is locked and the apps can only call the two functions below;
-- the secret "room" code is what pairs a phone with a PC. Only names and sizes ever travel here, never file contents.

create table if not exists public.fs_results (
  id         bigint generated always as identity primary key,
  room       text not null check (char_length(room) between 12 and 64),
  req        text not null check (char_length(req) between 1 and 32),       -- the request id the phone made up
  body       text not null check (char_length(body) between 1 and 4000000), -- JSON answer
  created_at timestamptz not null default now()
);
create index if not exists fs_results_room_req_idx on public.fs_results (room, req);

alter table public.fs_results enable row level security;       -- no policies = no direct access
revoke all on public.fs_results from anon, authenticated;

-- PC: store an answer. Storage can't grow without limit (see the pruning below).
create or replace function public.put_fs(p_room text, p_req text, p_body text)
returns bigint language plpgsql security definer set search_path = public as $$
declare new_id bigint;
begin
  insert into fs_results (room, req, body) values (p_room, p_req, p_body) returning id into new_id;
  -- the folder the PC pushed ('push'), the saved extract folders ('dests') and the AI chat ('aichat', 'aishot') only ever need their latest version
  if p_req in ('push', 'dests', 'aichat', 'aishot') then
    delete from fs_results where room = p_room and req = p_req and id <> new_id;
  end if;
  -- everything else (answers to phone requests): only the newest 20 per room are kept
  delete from fs_results where room = p_room and req not in ('push', 'dests', 'aichat', 'aishot')
    and id not in (select f.id from fs_results f where f.room = p_room and f.req not in ('push', 'dests', 'aichat', 'aishot') order by f.id desc limit 20);
  return new_id;
end;
$$;

-- Phone: the answer to request p_req (empty result = the PC has not answered yet).
create or replace function public.fetch_fs(p_room text, p_req text)
returns table (body text, created_at timestamptz)
language sql security definer set search_path = public as $$
  select f.body, f.created_at from fs_results f where f.room = p_room and f.req = p_req order by f.id desc limit 1;
$$;

grant execute on function public.put_fs(text, text, text), public.fetch_fs(text, text) to anon, authenticated;
