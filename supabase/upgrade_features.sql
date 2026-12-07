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
