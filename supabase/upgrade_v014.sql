-- Run once in the Supabase SQL editor (new installs: setup.sql already contains this). Safe to run more than once.
-- Adds (v0.14):
--   1) live view: the PC keeps ONE small frame per room up to date; the phone polls it while the Live switch is on
--   2) files from the PC to the phone: the PC uploads a file in pieces, the phone downloads and re-assembles it
-- Same security model as everything else: the tables are locked and the apps can only call the functions below;
-- the secret "room" code is what pairs a phone with a PC.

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
