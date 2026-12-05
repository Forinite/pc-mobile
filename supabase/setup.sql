-- Run once in the Supabase SQL editor. No auth settings need changing.
-- The tables are locked; the apps can only call the functions below (messages, screenshots, copied-text clipboard).
-- The "room" (a random secret code made by the PC app) is what pairs a phone with a PC.

create table public.messages (
  id          bigint generated always as identity primary key,
  room        text not null check (char_length(room) between 12 and 64),
  body        text not null check (char_length(body) between 1 and 20000),
  created_at  timestamptz not null default now(),
  received_at timestamptz
);
create index messages_room_id_idx on public.messages (room, id);

alter table public.messages enable row level security;          -- no policies = no direct access
revoke all on public.messages from anon, authenticated;

-- Phone: send a text message.
create function public.send_message(p_room text, p_body text) returns bigint
language sql security definer set search_path = public as $$
  insert into messages (room, body) values (p_room, p_body) returning id;
$$;

-- PC: get messages newer than p_after.
create function public.fetch_new_messages(p_room text, p_after bigint)
returns table (id bigint, body text, created_at timestamptz, received_at timestamptz)
language sql security definer set search_path = public as $$
  select m.id, m.body, m.created_at, m.received_at
    from messages m where m.room = p_room and m.id > p_after order by m.id limit 200;
$$;

-- PC: acknowledge everything up to p_up_to.
create function public.ack_messages(p_room text, p_up_to bigint) returns void
language sql security definer set search_path = public as $$
  update messages set received_at = now() where room = p_room and id <= p_up_to and received_at is null;
$$;

-- Phone: has the PC acknowledged message p_id?
create function public.message_status(p_room text, p_id bigint) returns boolean
language sql security definer set search_path = public as $$
  select coalesce((select m.received_at is not null from messages m where m.room = p_room and m.id = p_id), false);
$$;

grant execute on function public.send_message(text, text), public.fetch_new_messages(text, bigint),
  public.ack_messages(text, bigint), public.message_status(text, bigint) to anon, authenticated;

-- ===== Screenshots (PC -> phone). Same content as upgrade_screenshots.sql =====

-- apps can only call the two functions below; the secret "room" code is what pairs a phone with a PC.

create table if not exists public.screenshots (
  id         bigint generated always as identity primary key,
  room       text not null check (char_length(room) between 12 and 64),
  screen_w   int  not null check (screen_w between 1 and 30000),
  screen_h   int  not null check (screen_h between 1 and 30000),
  image_b64  text not null check (char_length(image_b64) between 1 and 6000000),   -- base64 PNG, phone-sized
  created_at timestamptz not null default now()
);
create index if not exists screenshots_room_id_idx on public.screenshots (room, id);

alter table public.screenshots enable row level security;       -- no policies = no direct access
revoke all on public.screenshots from anon, authenticated;

-- PC: store a screenshot. Only the newest 3 per room are kept, so storage can't grow without limit.
create or replace function public.put_screenshot(p_room text, p_screen_w int, p_screen_h int, p_image_b64 text)
returns bigint language plpgsql security definer set search_path = public as $$
declare new_id bigint;
begin
  insert into screenshots (room, screen_w, screen_h, image_b64)
    values (p_room, p_screen_w, p_screen_h, p_image_b64) returning id into new_id;
  delete from screenshots where room = p_room
    and id not in (select s.id from screenshots s where s.room = p_room order by s.id desc limit 3);
  return new_id;
end;
$$;

-- Phone: the newest screenshot with id > p_after (empty result if there is nothing newer).
create or replace function public.fetch_screenshot(p_room text, p_after bigint)
returns table (id bigint, screen_w int, screen_h int, image_b64 text, created_at timestamptz)
language sql security definer set search_path = public as $$
  select s.id, s.screen_w, s.screen_h, s.image_b64, s.created_at
    from screenshots s where s.room = p_room and s.id > p_after order by s.id desc limit 1;
$$;

grant execute on function public.put_screenshot(text, int, int, text), public.fetch_screenshot(text, bigint)
  to anon, authenticated;

-- ===== Copied text + longer messages (PC -> phone). Same content as upgrade_clipboard.sql =====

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

-- ===== Folder / file-name listings (PC -> phone). Same content as upgrade_fs.sql =====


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
  -- the folder the PC pushed ('push') and the saved extract folders ('dests') only ever need their latest version
  if p_req in ('push', 'dests') then
    delete from fs_results where room = p_room and req = p_req and id <> new_id;
  end if;
  -- everything else (answers to phone requests): only the newest 20 per room are kept
  delete from fs_results where room = p_room and req not in ('push', 'dests')
    and id not in (select f.id from fs_results f where f.room = p_room and f.req not in ('push', 'dests') order by f.id desc limit 20);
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
