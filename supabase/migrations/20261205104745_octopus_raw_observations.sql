-- Consolidated Supabase. Octopus owns these source observations. Daily Sync owns raw_items.
begin;
set local timezone to 'UTC';

create table if not exists public.octp_raw_item_observations (
  id text not null check (length(id) = 32),
  url text not null,
  source_type text not null,
  sub_source_type text not null,
  item_type text not null,
  author_id text,
  author_url text,
  created_date timestamptz not null,
  updated_date timestamptz not null,
  source_published_date timestamptz,
  snapshot_date date not null,
  title text not null,
  metrics jsonb,
  content text,
  context_content jsonb,
  extra jsonb,
  scrape_config_snapshot jsonb,
  primary key (snapshot_date, sub_source_type, id)
);
create index if not exists octp_raw_observations_published_idx
  on public.octp_raw_item_observations (sub_source_type, source_published_date);
create index if not exists octp_raw_observations_latest_idx
  on public.octp_raw_item_observations (id, snapshot_date desc, updated_date desc, sub_source_type);
alter table public.octp_raw_item_observations enable row level security;
revoke all on public.octp_raw_item_observations from public, anon, authenticated;
grant select, insert, update on public.octp_raw_item_observations to service_role;

-- Preserve the one-day preview already present on Supabase. Legacy timestamps are UTC.
insert into public.octp_raw_item_observations
  (id,url,source_type,sub_source_type,item_type,author_id,author_url,created_date,updated_date,
   source_published_date,snapshot_date,title,metrics,content,context_content,extra,scrape_config_snapshot)
select id,url,source_type,sub_source_type,item_type,author_id,author_url,created_date,updated_date,
   source_published_date,snapshot_date,title,metrics,content,context_content,extra,scrape_config_snapshot
from public.octp_snapshot_raw_items on conflict do nothing;

create or replace function public.octp_record_observations(p_rows jsonb, p_importing boolean default false)
returns integer language plpgsql security invoker set search_path = '' as $$
begin
  if jsonb_typeof(p_rows) is distinct from 'array' then
    raise exception 'Expected an array of observations';
  end if;
  insert into public.octp_raw_item_observations as o
  select distinct on (r.snapshot_date,r.sub_source_type,r.id) r.*
  from jsonb_array_elements(p_rows) with ordinality as a(item,seq)
  cross join lateral jsonb_populate_record(null::public.octp_raw_item_observations,a.item) as r
  order by r.snapshot_date,r.sub_source_type,r.id,r.updated_date desc,a.seq desc
  on conflict (snapshot_date,sub_source_type,id) do update set
    url=excluded.url, source_type=excluded.source_type, item_type=excluded.item_type,
    author_id=excluded.author_id, author_url=excluded.author_url,
    created_date=least(o.created_date,excluded.created_date), updated_date=excluded.updated_date,
    source_published_date=excluded.source_published_date, title=excluded.title, metrics=excluded.metrics,
    content=excluded.content, context_content=excluded.context_content, extra=excluded.extra,
    scrape_config_snapshot=excluded.scrape_config_snapshot
  where excluded.updated_date > o.updated_date or (excluded.updated_date = o.updated_date and not p_importing);
  return jsonb_array_length(p_rows);
end $$;

-- Date subscriptions receive every channel's observation. Other reads receive the
-- latest observation per URL within the subscription, even if another channel saw it later.
create or replace function public.octp_read_observations(
  p_sources text[], p_date date, p_since timestamptz, p_ids text[],
  p_after_id text, p_after_source text, p_limit int
) returns jsonb language sql stable security invoker set search_path = '' as $$
  with page as (
    select distinct on (o.id, case when p_date is null then '' else o.sub_source_type end)
      o as observation, o.id, case when p_date is null then '' else o.sub_source_type end as channel
    from public.octp_raw_item_observations o
    where (p_sources is null or o.sub_source_type=any(p_sources))
      and (p_date is null or o.snapshot_date=p_date)
      and (p_since is null or o.source_published_date>=p_since)
      and (p_ids is null or o.id=any(p_ids))
      and (o.id, case when p_date is null then '' else o.sub_source_type end) > (p_after_id,p_after_source)
    order by o.id, case when p_date is null then '' else o.sub_source_type end,
             o.snapshot_date desc, o.updated_date desc, o.sub_source_type
    limit greatest(1,least(p_limit,200))
  )
  select coalesce(jsonb_agg(observation order by id,channel),'[]'::jsonb) from page
$$;

-- Keep the admin's single-day preview atomic, including during a concurrent refresh.
create or replace function public.octp_refresh_raw_snapshot(p_date date)
returns integer language plpgsql security invoker set search_path = '' set timezone = 'UTC' as $$
declare written integer;
begin
  if p_date is null then raise exception 'Expected snapshot date'; end if;
  perform pg_advisory_xact_lock(hashtext('octp_refresh_raw_snapshot'));
  if not exists (select 1 from public.octp_raw_item_observations where snapshot_date=p_date) then
    return 0;
  end if;
  delete from public.octp_snapshot_raw_items;
  insert into public.octp_snapshot_raw_items
    (id,url,source_type,sub_source_type,item_type,author_id,author_url,created_date,updated_date,
     source_published_date,snapshot_date,title,metrics,content,context_content,extra,scrape_config_snapshot)
  select distinct on (id) id,url,source_type,sub_source_type,item_type,author_id,author_url,created_date,
    updated_date,source_published_date,snapshot_date,title,metrics,content,context_content,extra,scrape_config_snapshot
  from public.octp_raw_item_observations where snapshot_date=p_date
  order by id,updated_date desc,sub_source_type;
  get diagnostics written = row_count;
  return written;
end $$;

revoke all on function public.octp_record_observations(jsonb,boolean), public.octp_read_observations(text[],date,timestamptz,text[],text,text,int), public.octp_refresh_raw_snapshot(date) from public,anon,authenticated;
grant execute on function public.octp_record_observations(jsonb,boolean), public.octp_read_observations(text[],date,timestamptz,text[],text,text,int), public.octp_refresh_raw_snapshot(date) to service_role;
commit;
