-- Run once in the Supabase SQL editor. No auth settings need changing.
-- The tables are locked; the apps can only call the functions below (four for messages, two for screenshots).
-- The "room" (a random secret code made by the PC app) is what pairs a phone with a PC.

create table public.messages (
  id          bigint generated always as identity primary key,
  room        text not null check (char_length(room) between 12 and 64),
  body        text not null check (char_length(body) between 1 and 1000),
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
