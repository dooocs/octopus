-- Extend Mac local collection windows to include Instagram creators in fitness_photos.
begin;
alter table octp_x.windows drop constraint if exists windows_kind_check;
alter table octp_x.windows add constraint windows_kind_check
  check(kind in ('feed','account','keyword','instagram'));

create or replace function octp_x.plan() returns table(
  config_id uuid, version text, slug text, scraper text, accounts jsonb, keywords jsonb,
  options jsonb, filters jsonb, cursor_at text
) language sql stable security invoker set search_path='' as $$
  with ig_creators as (
    select
      coalesce(jsonb_agg(creator_key order by creator_key),'[]'::jsonb) as keys,
      coalesce(jsonb_object_agg(creator_key, jsonb_build_object(
        'account', account,
        'enrolled_at', enrolled_at,
        'lookback_hours', lookback_hours
      )),'{}'::jsonb) as profiles
    from public.octp_feed_creators
    where platform='instagram' and enabled
  ),
  sources as (
    select c.*,
      case
        when c.sub_source_type='x_feed_accounts'
          then coalesce((select jsonb_agg(account order by creator_key) from public.octp_feed_creators
                         where platform='x' and enabled),'[]'::jsonb)
        when c.sub_source_type='fitness_photo_creators'
          then (select keys from ig_creators)
        else coalesce(c.input#>'{source,watch_accounts}','[]'::jsonb)
      end as roster,
      case
        when c.sub_source_type='fitness_photo_creators' then (select profiles from ig_creators)
        else null
      end as ig_profiles
    from public.octp_scraper_configs c
    where c.archived_at is null and c.enabled
      and c.scraper in ('twitter_feed','twitter_twscrape','fitness_photos')
      and (c.collection_schedule='daily' or c.sub_source_type in ('x_feed_accounts','fitness_photo_creators'))
  )
  select
    c.id,
    case
      when c.scraper='fitness_photos'
        then md5(jsonb_build_array(c.scraper,c.input,c.roster,c.ig_profiles)::text)
      else md5(jsonb_build_array(c.scraper,c.input,c.roster)::text)
    end,
    c.sub_source_type::text,
    c.scraper::text,
    c.roster,
    coalesce(c.input#>'{source,tracked_keywords}','[]'::jsonb),
    case
      when c.scraper='fitness_photos'
        then coalesce(c.input->'fetch','{}'::jsonb) || jsonb_build_object(
          'creators', coalesce(c.ig_profiles,'{}'::jsonb),
          'checked_through', coalesce(s.state->'checked_through','{}'::jsonb)
        )
      else coalesce(c.input->'fetch','{}'::jsonb)
    end,
    coalesce(c.input->'filters','{}'::jsonb),
    s.state->>'feed_cursor'
  from sources c left join public.octp_scraper_state s on c.id=s.scraper_config_id
$$;
revoke execute on function octp_x.plan() from public,anon,authenticated;
grant execute on function octp_x.plan() to service_role;

create or replace function octp_x.receive(p_key text,p_window jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  cfg record;
  targets jsonb := p_window->'targets';
  kind text := p_window->>'kind';
  t0 timestamptz;
  t1 timestamptz;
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
  delete from octp_x.windows where end_at<now()-interval '72 hours';
  insert into octp_x.windows(config_id,version,kind,targets,start_at,end_at,items)
  values(cfg.config_id,cfg.version,kind,targets,t0,t1,p_window->'items')
  on conflict on constraint windows_pkey do nothing;
  return jsonb_build_object('accepted',true);
end $$;
revoke execute on function octp_x.receive(text,jsonb) from public,authenticated;
grant execute on function octp_x.receive(text,jsonb) to anon;

create or replace function public.octp_x_local_read(p_id uuid)
returns jsonb language sql stable security invoker set search_path='' as $$
  select coalesce(jsonb_agg(to_jsonb(w) order by end_at desc),'[]'::jsonb)
  from octp_x.windows w join octp_x.plan() p using(config_id,version)
  where w.config_id=p_id
    and end_at>=now()-(case when w.kind='instagram' then interval '12 hours' else interval '120 minutes' end)
$$;
revoke execute on function public.octp_x_local_read(uuid) from public,anon,authenticated;
grant execute on function public.octp_x_local_read(uuid) to service_role;
notify pgrst,'reload schema';
commit;
