-- PC Pilot: the AI chat is stored under the request names 'aichat' (the conversation) and 'aishot' (the last screenshot the AI saw).
-- Only the newest of each is kept, and they no longer push the phone's other answers out of the 'newest 20' window.
-- Run once in the Supabase SQL editor if your database was created before PC Pilot (new installs: setup.sql already has it). Safe to run again.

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

grant execute on function public.put_fs(text, text, text), public.fetch_fs(text, text) to anon, authenticated;
