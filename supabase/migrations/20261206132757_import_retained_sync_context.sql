-- Sync stored some original provider data alongside its editorial enrichment.
begin;
create temporary table retained_octp_context on commit drop as
select e.id as evidence_id,e.item_id,e.snapshot_date,e.created_at,
  coalesce(nullif(p.original_url,''),nullif(r.original_url,''),o.url) as url,
  coalesce(nullif(p.raw_title,''),nullif(r.title,''),o.title) as title,
  case when e.enricher_name='hn_comments' then 'hackernews'
       when p.source_name='GitHub Trending' then 'github_trending'
       when p.source_name='GitHub Search' then 'github_search'
       when r.scraper_slug in ('github-trending','github-search') then replace(r.scraper_slug,'-','_')
       when o.sub_source_type in ('github_trending','github_search') then o.sub_source_type end as channel,
  case when e.enricher_name='hn_comments' then jsonb_build_object(
         'legacy_sync_top_comments',e.data->'top_comments_raw','top_comments',e.data->'top_comments_raw')
       else jsonb_build_object('legacy_sync_repo_metadata',jsonb_strip_nulls(jsonb_build_object(
         'full_name',e.data->'repo_full_name','stars',e.data->'stars','topics',e.data->'topics'))) end as context
from public.item_enrichments e
left join public.raw_items r on r.id=e.item_id
left join lateral (select original_url,raw_title,source_name from public.processed_items p where p.item_id=e.item_id
  order by (p.snapshot_date=e.snapshot_date) desc,p.snapshot_date desc limit 1) p on true
left join lateral (select url,title,sub_source_type from public.octp_raw_item_observations o where o.id=e.item_id
  order by (o.snapshot_date=e.snapshot_date) desc,o.snapshot_date desc,o.sub_source_type limit 1) o on true
where (e.enricher_name='hn_comments' and jsonb_typeof(e.data->'top_comments_raw')='array' and e.data->'top_comments_raw'<>'[]')
   or (e.enricher_name='github_ecosystem' and nullif(e.data->>'repo_full_name','') is not null);

do $$
declare missing integer;
begin
  select count(*) into missing from retained_octp_context where channel is null or url is null or title is null;
  if missing>0 then raise exception 'Unmapped retained source evidence: %',missing; end if;
  if exists(select from retained_octp_context group by snapshot_date,channel,md5(url) having count(*)>1) then
    raise exception 'Multiple retained source records match one observation';
  end if;
end $$;

insert into public.octp_raw_item_observations as existing
(snapshot_date,sub_source_type,id,url,source_type,item_type,created_date,updated_date,title,context_content,extra,scrape_config_snapshot)
select e.snapshot_date,e.channel,md5(e.url),e.url,c.source_type,c.item_type,e.created_at,e.created_at,e.title,
  e.context,jsonb_build_object('legacy_sync_id',e.item_id),
  jsonb_build_object('id',c.id,'name',c.name,'sub_source_type',e.channel,'priority',c.priority,'imported_from','ahaIndexSync.item_enrichments')
from retained_octp_context e join public.octp_scraper_configs c on c.sub_source_type=e.channel
on conflict(snapshot_date,sub_source_type,id) do update set
  context_content=excluded.context_content || coalesce(existing.context_content,'{}')
where not coalesce(existing.context_content,'{}') @> (excluded.context_content-'top_comments');

do $$
begin
  if exists (select from retained_octp_context e left join public.octp_raw_item_observations o
    on o.snapshot_date=e.snapshot_date and o.sub_source_type=e.channel and o.id=md5(e.url)
    where not coalesce(o.context_content,'{}') @> (e.context-'top_comments')) then
    raise exception 'Retained source evidence mismatch';
  end if;
end $$;
commit;
