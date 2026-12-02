-- Run once in the Supabase SQL editor if you already ran setup.sql before screenshots existed.
-- (New installs: setup.sql already contains this.) Safe to run more than once.
-- Adds a PC -> phone channel for screenshots. Same security model as messages: the table is locked and the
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
