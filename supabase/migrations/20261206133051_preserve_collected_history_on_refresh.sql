-- When the native collector revisits an imported observation, retain the original material.
begin;
create or replace function public.octp_preserve_sync_material() returns trigger
language plpgsql security invoker set search_path='' as $$
declare
  saved jsonb := jsonb_strip_nulls(jsonb_build_object(
    'legacy_sync_original',old.context_content->'legacy_sync_original',
    'legacy_sync_top_comments',old.context_content->'legacy_sync_top_comments',
    'legacy_sync_repo_metadata',old.context_content->'legacy_sync_repo_metadata'));
begin
  if old.scrape_config_snapshot->>'imported_from'='ahaIndexSync'
     and new.scrape_config_snapshot->>'imported_from' is distinct from 'ahaIndexSync'
     and not (saved ? 'legacy_sync_original') then
    saved:=saved || jsonb_build_object('legacy_sync_original',jsonb_strip_nulls(jsonb_build_object(
      'id',old.extra->'legacy_sync_id','url',old.url,'title',old.title,'author',old.author_id,
      'author_url',old.author_url,'published_at',old.source_published_date,'metrics',old.metrics,
      'extra',old.extra-'legacy_sync_id','raw_body',old.content,'full_text',old.context_content->>'original_content')));
  end if;
  if saved<>'{}'::jsonb then
    new.context_content:=coalesce(new.context_content,'{}') || saved;
    if not (new.context_content ? 'top_comments') and saved ? 'legacy_sync_top_comments' then
      new.context_content:=new.context_content || jsonb_build_object('top_comments',saved->'legacy_sync_top_comments');
    end if;
  end if;
  if old.extra ? 'legacy_sync_id' then
    new.extra:=coalesce(new.extra,'{}') || jsonb_build_object('legacy_sync_id',old.extra->'legacy_sync_id');
  end if;
  return new;
end $$;
revoke all on function public.octp_preserve_sync_material() from public,anon,authenticated;
create or replace trigger octp_preserve_sync_material before update on public.octp_raw_item_observations
for each row when (old.extra ? 'legacy_sync_id' or old.context_content ?| array['legacy_sync_original','legacy_sync_top_comments','legacy_sync_repo_metadata'])
execute function public.octp_preserve_sync_material();

-- Native observations already present at cutover have their own title, metrics and body.
update public.octp_raw_item_observations o set
  context_content=coalesce(o.context_content,'{}') || jsonb_build_object('legacy_sync_original',
    jsonb_strip_nulls(jsonb_build_object('id',r.id,'url',r.original_url,'title',r.title,'author',r.author,
      'author_url',r.author_url,'published_at',r.published_at,'metrics',r.raw_metrics,'extra',r.extra,
      'raw_body',b.raw_body,'full_text',nullif(b.enriched_body,'')))),
  extra=coalesce(o.extra,'{}') || jsonb_build_object('legacy_sync_id',r.id)
from public.raw_items r left join public.items_content b on b.item_id=r.id
where r.scraper_slug<>'octopus' and r.content_type<>'tweet_digest' and o.snapshot_date=r.snapshot_date
  and o.sub_source_type=trim(both '_' from regexp_replace(lower(r.scraper_slug),'[^a-z0-9]+','_','g'))
  and o.id=md5(r.original_url) and o.scrape_config_snapshot->>'imported_from' is distinct from 'ahaIndexSync'
  and not coalesce(o.context_content ? 'legacy_sync_original',false);
commit;
