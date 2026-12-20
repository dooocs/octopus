-- Store creator follower counts on octp_feed_creators and let local Instagram windows refresh them.
begin;
alter table public.octp_feed_creators
  add column if not exists followers_count bigint check (followers_count >= 0),
  add column if not exists followers_updated_at timestamptz;

create or replace function octp_x.receive(p_key text, p_window jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  cfg record;
  targets jsonb := p_window->'targets';
  kind text := p_window->>'kind';
  t0 timestamptz;
  t1 timestamptz;
  followers bigint;
begin
  if length(p_key) is distinct from 64 or not exists (
    select from octp_x.devices where enabled and digest=encode(sha256(convert_to(p_key,'UTF8')),'hex')
  ) then raise exception 'invalid collector' using errcode='42501'; end if;
  if p_window is null then
    return coalesce((select jsonb_agg(to_jsonb(p)) from octp_x.plan() p),'[]'::jsonb);
  end if;
  select * into strict cfg from octp_x.plan() p
    where p.config_id=(p_window->>'config_id')::uuid and p.version=p_window->>'version';
  t0:=(p_window->>'start_at')::timestamptz;
  t1:=(p_window->>'end_at')::timestamptz;
  if p_window->>'complete' is distinct from 'true'
     or jsonb_typeof(targets) is distinct from 'array' or jsonb_array_length(targets) not between 1 and 32
     or jsonb_typeof(p_window->'items') is distinct from 'array' or jsonb_array_length(p_window->'items')>250
     or octet_length(p_window::text)>1500000
     or t0 is null or t1 is null or t0>=t1 or t1>now() or t1<now()-interval '90 minutes'
     or t1-t0>(case when kind='instagram' then interval '30 days' else interval '7 days' end)
     or (case when cfg.scraper='twitter_feed' then kind='feed' and cfg.accounts @> targets
              when cfg.scraper='fitness_photos' then kind='instagram' and cfg.accounts @> targets and jsonb_array_length(targets)=1
              when kind='account' then cfg.accounts @> targets
              when kind='keyword' then cfg.keywords @> targets and jsonb_array_length(targets)=1
              else false end) is not true
  then raise exception 'invalid local window'; end if;
  if kind='instagram'
     and jsonb_typeof(p_window->'followers_count')='number'
     and (p_window->>'followers_count') ~ '^[0-9]{1,11}$' then
    followers := (p_window->>'followers_count')::bigint;
    if followers >= 0 and followers <= 10000000000 then
      update public.octp_feed_creators
      set followers_count = followers,
          followers_updated_at = now()
      where creator_key = targets->>0 and platform = 'instagram';
    end if;
  end if;
  delete from octp_x.windows where end_at<now()-interval '72 hours';
  insert into octp_x.windows(config_id,version,kind,targets,start_at,end_at,items)
  values(cfg.config_id,cfg.version,kind,targets,t0,t1,p_window->'items')
  on conflict on constraint windows_pkey do nothing;
  return jsonb_build_object('accepted',true);
end $$;
revoke execute on function octp_x.receive(text,jsonb) from public,authenticated;
grant execute on function octp_x.receive(text,jsonb) to anon;

notify pgrst,'reload schema';
commit;
