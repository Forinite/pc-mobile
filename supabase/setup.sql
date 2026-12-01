-- Run once in the Supabase SQL editor. No auth settings need changing.
-- The table is locked; the apps can only call the four functions below.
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
