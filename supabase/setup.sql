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

-- ===== PC status + zip uploads. Same content as upgrade_features.sql =====

-- Run once in the Supabase SQL editor (new installs: setup.sql already contains this). Safe to run more than once.
-- Adds:
--   1) a PC -> phone "status" channel (is the PC online, is it charging, overlay / keep-awake settings)
--   2) zip upload from the phone to the PC (the file travels in small pieces; the PC downloads and re-assembles it)
-- Same security model as everything else: the tables are locked and the apps can only call the functions below;
-- the secret "room" code is what pairs a phone with a PC.

-- ===== 1) PC status (heartbeat) =====
create table if not exists public.pc_status (
  room       text primary key check (char_length(room) between 12 and 64),
  body       text not null check (char_length(body) <= 4000),          -- small JSON written by the PC every few seconds
  updated_at timestamptz not null default now()
);
alter table public.pc_status enable row level security;                  -- no policies = no direct access
revoke all on public.pc_status from anon, authenticated;

-- PC: report its state.
create or replace function public.put_status(p_room text, p_body text) returns void
language sql security definer set search_path = public as $$
  insert into pc_status (room, body) values (p_room, p_body)
  on conflict (room) do update set body = excluded.body, updated_at = now();
$$;

-- Phone: the PC's last report and how many seconds ago it was made (age is measured on the server, so clock differences don't matter).
create or replace function public.fetch_status(p_room text)
returns table (body text, age_s double precision)
language sql security definer set search_path = public as $$
  select s.body, extract(epoch from (now() - s.updated_at))::double precision from pc_status s where s.room = p_room;
$$;

grant execute on function public.put_status(text, text), public.fetch_status(text) to anon, authenticated;

-- ===== 2) Zip uploads (phone -> PC) =====
create table if not exists public.zip_uploads (
  id         bigint generated always as identity primary key,
  room       text not null check (char_length(room) between 12 and 64),
  name       text not null check (char_length(name) between 1 and 200),
  size       bigint not null default 0 check (size between 0 and 67108864),        -- bytes, at most 64 MB
  chunks     int    not null default 0 check (chunks between 0 and 130),
  sha256     text,
  status     text not null default 'uploading' check (status in ('uploading', 'ready', 'downloading', 'downloaded', 'failed')),
  note       text,                                                                  -- e.g. where the PC saved it, or why it failed
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists zip_uploads_room_id_idx on public.zip_uploads (room, id);

create table if not exists public.zip_chunks (
  upload_id bigint not null references public.zip_uploads (id) on delete cascade,
  idx       int    not null check (idx between 0 and 129),
  data      text   not null check (char_length(data) <= 1000000),                   -- base64 of up to 512 KB
  primary key (upload_id, idx)
);

alter table public.zip_uploads enable row level security;
alter table public.zip_chunks  enable row level security;
revoke all on public.zip_uploads from anon, authenticated;
revoke all on public.zip_chunks  from anon, authenticated;

-- Phone: start an upload. Also tidies up: anything older than 14 days, half-finished uploads older than a day,
-- and everything beyond the newest 50 per room is deleted (so storage cannot grow without limit).
create or replace function public.begin_zip(p_room text, p_name text) returns bigint
language plpgsql security definer set search_path = public as $$
declare new_id bigint;
begin
  delete from zip_uploads where room = p_room
    and (created_at < now() - interval '14 days' or (status = 'uploading' and created_at < now() - interval '1 day'));
  insert into zip_uploads (room, name) values (p_room, left(p_name, 200)) returning id into new_id;
  delete from zip_uploads where room = p_room
    and id not in (select u.id from zip_uploads u where u.room = p_room order by u.id desc limit 50);
  return new_id;
end;
$$;

-- Phone: one piece of the file (base64). Sending the same piece again just replaces it.
create or replace function public.put_zip_chunk(p_room text, p_id bigint, p_idx int, p_data text) returns void
language sql security definer set search_path = public as $$
  insert into zip_chunks (upload_id, idx, data)
  select u.id, p_idx, p_data from zip_uploads u where u.id = p_id and u.room = p_room and u.status = 'uploading'
  on conflict (upload_id, idx) do update set data = excluded.data;
$$;

-- Phone: all pieces sent. Returns false (and the file stays "uploading") if any piece is missing.
create or replace function public.finish_zip(p_room text, p_id bigint, p_chunks int, p_size bigint, p_sha256 text) returns boolean
language plpgsql security definer set search_path = public as $$
declare have int;
begin
  perform 1 from zip_uploads where id = p_id and room = p_room and status = 'uploading';
  if not found then return false; end if;
  select count(*) into have from zip_chunks where upload_id = p_id and idx < p_chunks;
  if have <> p_chunks or p_chunks < 1 then return false; end if;
  update zip_uploads set status = 'ready', chunks = p_chunks, size = p_size, sha256 = p_sha256, updated_at = now() where id = p_id;
  return true;
end;
$$;

-- Both apps: the list (newest first).
create or replace function public.list_zips(p_room text)
returns table (id bigint, name text, size bigint, chunks int, sha256 text, status text, note text, created_at timestamptz, updated_at timestamptz)
language sql security definer set search_path = public as $$
  select u.id, u.name, u.size, u.chunks, u.sha256, u.status, u.note, u.created_at, u.updated_at
    from zip_uploads u where u.room = p_room order by u.id desc limit 50;
$$;

-- PC: one piece of a ready file.
create or replace function public.fetch_zip_chunk(p_room text, p_id bigint, p_idx int) returns text
language sql security definer set search_path = public as $$
  select c.data from zip_chunks c join zip_uploads u on u.id = c.upload_id
   where u.room = p_room and u.id = p_id and c.idx = p_idx and u.status in ('ready', 'downloading', 'failed');
$$;

-- PC: report progress. "downloaded" also frees the stored pieces (the list entry stays as history).
create or replace function public.set_zip_status(p_room text, p_id bigint, p_status text, p_note text) returns void
language plpgsql security definer set search_path = public as $$
begin
  if p_status not in ('ready', 'downloading', 'downloaded', 'failed') then raise exception 'bad status'; end if;
  update zip_uploads set status = p_status, note = left(p_note, 500), updated_at = now()
   where id = p_id and room = p_room and status <> 'uploading';
  if p_status = 'downloaded' then
    delete from zip_chunks where upload_id = p_id and exists (select 1 from zip_uploads u where u.id = p_id and u.room = p_room);
  end if;
end;
$$;

-- Phone: remove an entry (and its stored pieces).
create or replace function public.delete_zip(p_room text, p_id bigint) returns void
language sql security definer set search_path = public as $$
  delete from zip_uploads where id = p_id and room = p_room;
$$;

grant execute on function public.begin_zip(text, text), public.put_zip_chunk(text, bigint, int, text),
  public.finish_zip(text, bigint, int, bigint, text), public.list_zips(text), public.fetch_zip_chunk(text, bigint, int),
  public.set_zip_status(text, bigint, text, text), public.delete_zip(text, bigint) to anon, authenticated;

-- ===== v0.14: live view + files from the PC to the phone. Same content as upgrade_v014.sql =====


-- ===== 1) Live view =====
create table if not exists public.live_frames (
  room       text primary key check (char_length(room) between 12 and 64),
  seq        bigint not null,                                                   -- goes up with every frame
  screen_w   int  not null check (screen_w between 1 and 30000),                -- the real screen size (for mouse positions)
  screen_h   int  not null check (screen_h between 1 and 30000),
  image_b64  text not null check (char_length(image_b64) between 1 and 3000000), -- base64 JPEG, phone-sized
  updated_at timestamptz not null default now(),
  viewer_at  timestamptz not null default now()                                 -- last time the phone looked
);
alter table public.live_frames enable row level security;                        -- no policies = no direct access
revoke all on public.live_frames from anon, authenticated;

-- PC: replace the frame. Returns how many seconds ago the phone last looked, so the PC can stop when nobody watches.
create or replace function public.put_frame(p_room text, p_seq bigint, p_screen_w int, p_screen_h int, p_image_b64 text)
returns double precision language sql security definer set search_path = public as $$
  insert into live_frames (room, seq, screen_w, screen_h, image_b64) values (p_room, p_seq, p_screen_w, p_screen_h, p_image_b64)
  on conflict (room) do update set seq = excluded.seq, screen_w = excluded.screen_w, screen_h = excluded.screen_h,
    image_b64 = excluded.image_b64, updated_at = now()
  returning extract(epoch from (now() - live_frames.viewer_at))::double precision;
$$;

-- Phone: the frame if it is newer than p_after (empty result = nothing new). Also says "I am still watching".
create or replace function public.fetch_frame(p_room text, p_after bigint)
returns table (seq bigint, screen_w int, screen_h int, image_b64 text, age_s double precision)
language plpgsql security definer set search_path = public as $$
begin
  update live_frames set viewer_at = now() where room = p_room and viewer_at < now() - interval '2 seconds';
  return query
    select f.seq, f.screen_w, f.screen_h, f.image_b64, extract(epoch from (now() - f.updated_at))::double precision
      from live_frames f where f.room = p_room and f.seq > p_after;
end;
$$;

grant execute on function public.put_frame(text, bigint, int, int, text), public.fetch_frame(text, bigint) to anon, authenticated;

-- ===== 2) Files from the PC to the phone =====
create table if not exists public.pc_files (
  id         bigint generated always as identity primary key,
  room       text not null check (char_length(room) between 12 and 64),
  req        text not null check (char_length(req) between 1 and 32),            -- the request id the phone made up
  name       text not null check (char_length(name) between 1 and 255),
  size       bigint not null check (size between 0 and 67108864),                 -- bytes, at most 64 MB
  chunks     int not null check (chunks between 1 and 130),
  sent       int not null default 0,                                              -- pieces uploaded so far (the phone can start early)
  sha256     text,
  status     text not null default 'uploading' check (status in ('uploading', 'ready', 'failed', 'received')),
  note       text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists pc_files_room_req_idx on public.pc_files (room, req);

create table if not exists public.pc_file_chunks (
  file_id bigint not null references public.pc_files (id) on delete cascade,
  idx     int    not null check (idx between 0 and 129),
  data    text   not null check (char_length(data) <= 1000000),                     -- base64 of up to 512 KB
  primary key (file_id, idx)
);

alter table public.pc_files       enable row level security;
alter table public.pc_file_chunks enable row level security;
revoke all on public.pc_files       from anon, authenticated;
revoke all on public.pc_file_chunks from anon, authenticated;

-- PC: start sending. Tidies up first: anything older than a day, and everything beyond the newest 10 per room.
create or replace function public.begin_pc_file(p_room text, p_req text, p_name text, p_size bigint, p_chunks int) returns bigint
language plpgsql security definer set search_path = public as $$
declare new_id bigint;
begin
  delete from pc_files where room = p_room and created_at < now() - interval '1 day';
  insert into pc_files (room, req, name, size, chunks) values (p_room, p_req, left(p_name, 255), p_size, p_chunks) returning id into new_id;
  delete from pc_files where room = p_room
    and id not in (select f.id from pc_files f where f.room = p_room order by f.id desc limit 10);
  return new_id;
end;
$$;

-- PC: one piece (base64). Sending the same piece again just replaces it.
create or replace function public.put_pc_file_chunk(p_room text, p_id bigint, p_idx int, p_data text) returns void
language plpgsql security definer set search_path = public as $$
begin
  perform 1 from pc_files where id = p_id and room = p_room and status = 'uploading' and p_idx < chunks;
  if not found then raise exception 'no such upload'; end if;
  insert into pc_file_chunks (file_id, idx, data) values (p_id, p_idx, p_data)
    on conflict (file_id, idx) do update set data = excluded.data;
  update pc_files set sent = greatest(sent, p_idx + 1), updated_at = now() where id = p_id;
end;
$$;

-- PC: all pieces sent. Returns false if any is missing.
create or replace function public.finish_pc_file(p_room text, p_id bigint, p_sha256 text) returns boolean
language plpgsql security definer set search_path = public as $$
declare want int; have int;
begin
  select chunks into want from pc_files where id = p_id and room = p_room and status = 'uploading';
  if not found then return false; end if;
  select count(*) into have from pc_file_chunks where file_id = p_id;
  if have <> want then return false; end if;
  update pc_files set status = 'ready', sha256 = p_sha256, updated_at = now() where id = p_id;
  return true;
end;
$$;

-- PC: it went wrong (the reason is shown on the phone).
create or replace function public.fail_pc_file(p_room text, p_id bigint, p_note text) returns void
language sql security definer set search_path = public as $$
  update pc_files set status = 'failed', note = left(p_note, 500), updated_at = now() where id = p_id and room = p_room;
  delete from pc_file_chunks where file_id = p_id and exists (select 1 from pc_files f where f.id = p_id and f.room = p_room);
$$;

-- Phone: how far the file it asked for (request id p_req) has got. Empty result = the PC has not started yet.
create or replace function public.pc_file_status(p_room text, p_req text)
returns table (id bigint, name text, size bigint, chunks int, sent int, sha256 text, status text, note text)
language sql security definer set search_path = public as $$
  select f.id, f.name, f.size, f.chunks, f.sent, f.sha256, f.status, f.note
    from pc_files f where f.room = p_room and f.req = p_req order by f.id desc limit 1;
$$;

-- Phone: one piece.
create or replace function public.fetch_pc_file_chunk(p_room text, p_id bigint, p_idx int) returns text
language sql security definer set search_path = public as $$
  select c.data from pc_file_chunks c join pc_files f on f.id = c.file_id
   where f.room = p_room and f.id = p_id and c.idx = p_idx;
$$;

-- Phone: got it (or gave up). Frees the stored pieces.
create or replace function public.received_pc_file(p_room text, p_id bigint) returns void
language sql security definer set search_path = public as $$
  update pc_files set status = case when status = 'ready' then 'received' else status end, updated_at = now()
   where id = p_id and room = p_room;
  delete from pc_file_chunks where file_id = p_id and exists (select 1 from pc_files f where f.id = p_id and f.room = p_room);
$$;

grant execute on function public.begin_pc_file(text, text, text, bigint, int), public.put_pc_file_chunk(text, bigint, int, text),
  public.finish_pc_file(text, bigint, text), public.fail_pc_file(text, bigint, text), public.pc_file_status(text, text),
  public.fetch_pc_file_chunk(text, bigint, int), public.received_pc_file(text, bigint) to anon, authenticated;

-- ============================================================================================
-- v0.15: pairing by QR code, forget_room, message tidy-up (same content as upgrade_v015.sql)
-- ============================================================================================
-- Adds (v0.15), for ONE Supabase project shared by many people, each with their own PC and phone:
--   1) pairing by QR code / long text: the PC makes a one-time token, the phone redeems it and gets the room code
--      (the room code itself is never shown in the QR and a used or old token is useless)
--   2) forget_room: the PC wipes everything stored for its old room when it makes a new one
--   3) send_message tidies old messages, so a busy shared project does not fill up
-- Everyone is kept apart by their own long random "room" code. Nobody can list rooms or read another room's data:
-- the tables are locked, and the apps can only call the functions in these scripts.

-- ===== 1) Pairing offers =====
create table if not exists public.pair_offers (
  token_hash  bytea primary key,                                         -- sha-256 of the one-time token: the token itself is never stored
  room        text  not null check (char_length(room) between 12 and 64),
  label       text  not null default '' check (char_length(label) <= 60), -- shown on the phone, e.g. "Forinite's PC"
  phone       text  check (char_length(phone) <= 60),                    -- filled in when a phone redeems it
  created_at  timestamptz not null default now(),
  expires_at  timestamptz not null,
  redeemed_at timestamptz
);
create index if not exists pair_offers_room_idx on public.pair_offers (room);
alter table public.pair_offers enable row level security;                -- no policies = no direct access
revoke all on public.pair_offers from anon, authenticated;

-- PC: make a one-time pairing offer that is good for 10 minutes. Old offers are tidied up, and each room keeps at most 5.
create or replace function public.create_pair_offer(p_token text, p_room text, p_label text) returns timestamptz
language plpgsql security definer set search_path = public as $$
declare exp timestamptz := now() + interval '10 minutes';
begin
  if p_token is null or char_length(p_token) not between 22 and 100 then raise exception 'bad token'; end if;
  if p_room is null or char_length(p_room) not between 12 and 64 then raise exception 'bad room'; end if;
  delete from pair_offers where expires_at < now() - interval '1 hour';
  delete from pair_offers where room = p_room and token_hash not in
    (select token_hash from pair_offers where room = p_room order by created_at desc limit 4);
  insert into pair_offers (token_hash, room, label, expires_at)
    values (sha256(convert_to(p_token, 'UTF8')), p_room, left(coalesce(p_label, ''), 60), exp);
  return exp;
end $$;

-- Phone: use the token. Works once, and only before it expires. Returns nothing at all when the token is wrong, used or old.
create or replace function public.redeem_pair_offer(p_token text, p_phone text)
returns table (pair_room text, pair_label text)
language plpgsql security definer set search_path = public as $$
declare h bytea; r public.pair_offers;
begin
  if p_token is null or char_length(p_token) not between 22 and 100 then return; end if;
  h := sha256(convert_to(p_token, 'UTF8'));
  select * into r from pair_offers where token_hash = h for update;
  if not found or r.redeemed_at is not null or r.expires_at < now() then return; end if;
  update pair_offers set redeemed_at = now(), phone = left(coalesce(p_phone, ''), 60) where token_hash = h;
  pair_room := r.room; pair_label := r.label;
  return next;
end $$;

-- PC: has the phone used the token yet? state = waiting | paired | expired
create or replace function public.pair_offer_state(p_token text)
returns table (state text, phone text)
language plpgsql security definer set search_path = public as $$
declare r public.pair_offers;
begin
  if p_token is null or char_length(p_token) not between 22 and 100 then state := 'expired'; return next; return; end if;
  select * into r from pair_offers where token_hash = sha256(convert_to(p_token, 'UTF8'));
  if not found then state := 'expired'; phone := null;
  elsif r.redeemed_at is not null then state := 'paired'; phone := r.phone;
  elsif r.expires_at < now() then state := 'expired'; phone := null;
  else state := 'waiting'; phone := null;
  end if;
  return next;
end $$;

-- ===== 2) forget_room: wipe everything stored for a room (the PC calls it when it makes a new code) =====
create or replace function public.forget_room(p_room text) returns void
language plpgsql security definer set search_path = public as $$
begin
  if p_room is null or char_length(p_room) not between 12 and 64 then return; end if;
  delete from messages     where room = p_room;
  delete from screenshots  where room = p_room;
  delete from clipboard    where room = p_room;
  delete from fs_results   where room = p_room;
  delete from pc_status    where room = p_room;
  delete from zip_uploads  where room = p_room;      -- its chunks go with it
  delete from live_frames  where room = p_room;
  delete from pc_files     where room = p_room;      -- its chunks go with it
  delete from pair_offers  where room = p_room;
end $$;

-- ===== 3) Messages: tidy old ones whenever a new one is sent =====
create or replace function public.send_message(p_room text, p_body text) returns bigint
language plpgsql security definer set search_path = public as $$
declare new_id bigint;
begin
  insert into messages (room, body) values (p_room, p_body) returning id into new_id;
  delete from messages where room = p_room and created_at < now() - interval '2 days';
  return new_id;
end $$;

grant execute on function public.create_pair_offer(text, text, text), public.redeem_pair_offer(text, text),
  public.pair_offer_state(text), public.forget_room(text), public.send_message(text, text) to anon, authenticated;

-- ============================================================================================
-- v0.16: the Quick bar (same content as upgrade_v016.sql)
-- ============================================================================================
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
