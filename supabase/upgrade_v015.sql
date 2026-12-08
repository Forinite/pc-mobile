-- Run once in the Supabase SQL editor (new installs: setup.sql already contains this). Safe to run more than once.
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
