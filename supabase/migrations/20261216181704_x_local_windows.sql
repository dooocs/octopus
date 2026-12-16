-- Only validated, finished X searches can replace a paid request.
begin;
create schema if not exists octp_x;
revoke all on schema octp_x from public,anon,authenticated;
grant usage on schema octp_x to anon,service_role;

create table if not exists octp_x.devices (
  digest text primary key check(digest ~ '^[a-f0-9]{64}$'),
  enabled boolean not null default true
);
create table if not exists octp_x.windows (
  config_id uuid not null references public.octp_scraper_configs(id) on delete cascade,
  version text not null,
  kind text not null check(kind in ('feed','account','keyword')),
  targets jsonb not null,
  start_at timestamptz not null,
  end_at timestamptz not null,
  received_at timestamptz not null default now(),
  items jsonb not null,
  primary key(config_id,version,kind,targets,end_at)
);
alter table octp_x.devices enable row level security;
alter table octp_x.windows enable row level security;
revoke all on all tables in schema octp_x from public,anon,authenticated;
grant select on octp_x.windows to service_role;

-- A roster change also invalidates outstanding uploads. The device sees no other sources or secrets.
create or replace function octp_x.plan() returns table(
  config_id uuid, version text, slug text, scraper text, accounts jsonb, keywords jsonb,
  options jsonb, filters jsonb, cursor_at text
) language sql stable security invoker set search_path='' as $$
  with sources as (
    select c.*,case when c.sub_source_type='x_feed_accounts'
      then coalesce((select jsonb_agg(account order by creator_key) from public.octp_feed_creators
                     where platform='x' and enabled),'[]'::jsonb)
      else coalesce(c.input#>'{source,watch_accounts}','[]'::jsonb) end as roster
    from public.octp_scraper_configs c
    where c.archived_at is null and c.enabled and c.scraper in ('twitter_feed','twitter_twscrape')
      and (c.collection_schedule='daily' or c.sub_source_type='x_feed_accounts')
  )
  select c.id,md5(jsonb_build_array(c.scraper,c.input,c.roster)::text),c.sub_source_type::text,
    c.scraper::text,c.roster,coalesce(c.input#>'{source,tracked_keywords}','[]'::jsonb),
    coalesce(c.input->'fetch','{}'::jsonb),coalesce(c.input->'filters','{}'::jsonb),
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
     or t1-t0>interval '7 days'
     or (case when cfg.scraper='twitter_feed' then kind='feed' and cfg.accounts @> targets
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

create or replace function public.octp_x_device(p_key text,p_window jsonb)
returns jsonb language sql security invoker set search_path='' as $$
  select octp_x.receive(p_key,p_window)
$$;
revoke execute on function public.octp_x_device(text,jsonb) from public,authenticated;
grant execute on function public.octp_x_device(text,jsonb) to anon;

create or replace function public.octp_x_local_read(p_id uuid)
returns jsonb language sql stable security invoker set search_path='' as $$
  select coalesce(jsonb_agg(to_jsonb(w) order by end_at desc),'[]'::jsonb)
  from octp_x.windows w join octp_x.plan() p using(config_id,version)
  where w.config_id=p_id and end_at>=now()-interval '90 minutes'
$$;
revoke execute on function public.octp_x_local_read(uuid) from public,anon,authenticated;
grant execute on function public.octp_x_local_read(uuid) to service_role;
notify pgrst,'reload schema';
commit;
