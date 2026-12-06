-- Preserve the source material still retained by Sync. Daily digests are consumer outputs.
begin;
do $$
begin
  if exists(select from public.raw_items r where r.scraper_slug<>'octopus' and r.content_type<>'tweet_digest'
    and not exists(select from public.octp_scraper_configs c where c.sub_source_type=
      trim(both '_' from regexp_replace(lower(r.scraper_slug),'[^a-z0-9]+','_','g')))) then
    raise exception 'Unmapped historical source';
  end if;
end $$;
insert into public.octp_raw_item_observations
  (snapshot_date,sub_source_type,id,url,source_type,item_type,author_id,author_url,created_date,updated_date,
   source_published_date,title,metrics,content,context_content,extra,scrape_config_snapshot)
select distinct on (r.snapshot_date,c.sub_source_type,md5(r.original_url))
  r.snapshot_date,c.sub_source_type,md5(r.original_url),r.original_url,coalesce(r.source_type,c.source_type),c.item_type,
  r.author,r.author_url,r.created_at,coalesce(r.updated_at,r.created_at),r.published_at,r.title,r.raw_metrics,b.raw_body,
  jsonb_strip_nulls(jsonb_build_object('original_content',nullif(b.enriched_body,''))),
  coalesce(r.extra,'{}'::jsonb) || jsonb_build_object('legacy_sync_id',r.id),
  jsonb_build_object('id',c.id,'name',r.source_name,'sub_source_type',c.sub_source_type,'priority',c.priority,'imported_from','ahaIndexSync')
from public.raw_items r
join public.octp_scraper_configs c on c.sub_source_type=trim(both '_' from regexp_replace(lower(r.scraper_slug),'[^a-z0-9]+','_','g'))
left join public.items_content b on b.item_id=r.id
where r.scraper_slug<>'octopus' and r.content_type<>'tweet_digest' and r.snapshot_date is not null
  and nullif(r.original_url,'') is not null and nullif(r.title,'') is not null
order by r.snapshot_date,c.sub_source_type,md5(r.original_url),r.updated_at desc nulls last,r.id
on conflict (snapshot_date,sub_source_type,id) do nothing;
commit;
