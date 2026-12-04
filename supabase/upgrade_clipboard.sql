-- Run once in the Supabase SQL editor (new installs: setup.sql already contains this). Safe to run more than once.
-- Adds: (1) a PC -> phone channel for the text the PC has just copied, (2) a longer limit for message text,
-- so the phone can paste long text on the PC (paste:<text> is sent as an ordinary message).
-- Same security model as everything else: the table is locked and the apps can only call the functions below.

-- 1) Messages may now be up to 20000 characters (was 1000).
alter table public.messages drop constraint if exists messages_body_check;
alter table public.messages add constraint messages_body_check check (char_length(body) between 1 and 20000);

-- 2) The PC's most recently copied text. One row per room, overwritten on every copy (nothing is kept as history).
create table if not exists public.clipboard (
  room       text primary key check (char_length(room) between 12 and 64),
  ver        bigint not null default 1,                                  -- goes up by 1 on every copy
  body       text not null check (char_length(body) between 1 and 20000),
  updated_at timestamptz not null default now()
);
alter table public.clipboard enable row level security;                  -- no policies = no direct access
revoke all on public.clipboard from anon, authenticated;

-- PC: store the text that was just copied. Returns the new version number.
create or replace function public.put_clipboard(p_room text, p_body text) returns bigint
language sql security definer set search_path = public as $$
  insert into clipboard (room, body) values (p_room, p_body)
  on conflict (room) do update set body = excluded.body, ver = clipboard.ver + 1, updated_at = now()
  returning ver;
$$;

-- Phone: the current copied text, but only if it differs from the version the phone already has (empty result = nothing new).
create or replace function public.fetch_clipboard(p_room text, p_after bigint)
returns table (ver bigint, body text, updated_at timestamptz)
language sql security definer set search_path = public as $$
  select c.ver, c.body, c.updated_at from clipboard c where c.room = p_room and c.ver <> p_after;
$$;

grant execute on function public.put_clipboard(text, text), public.fetch_clipboard(text, bigint) to anon, authenticated;
