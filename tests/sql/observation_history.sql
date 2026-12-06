-- Execute after the Octopus observation schema in a disposable database.
create table public.raw_items(id text,original_url text,title text,author text,author_url text,published_at timestamptz,
  raw_metrics jsonb,extra jsonb,scraper_slug text,content_type text,snapshot_date date);
create table public.items_content(item_id text,raw_body text,enriched_body text);
\ir ../../supabase/migrations/20261206133051_preserve_collected_history_on_refresh.sql
begin;
insert into public.octp_raw_item_observations (snapshot_date,sub_source_type,id,url,source_type,item_type,created_date,updated_date,
  title,content,context_content,extra,scrape_config_snapshot)
values('2026-06-01','fixture',md5('fixture'),'fixture','website','article',now(),now(),'Imported','Original body',
  '{"legacy_sync_top_comments":[{"text":"retained"}],"original_content":"Original full text"}',
  '{"legacy_sync_id":"imported-id"}','{"imported_from":"ahaIndexSync"}');
do $$
declare row public.octp_raw_item_observations%rowtype;
begin
  select * into strict row from public.octp_raw_item_observations where sub_source_type='fixture' and id=md5('fixture');
  row.title:='Native';
  row.content:='New body';
  row.context_content:='{"top_comments":[{"text":"new comment"}]}';
  row.extra:='{}'; row.scrape_config_snapshot:='{}'; row.updated_date:=row.updated_date+interval '1 second';
  perform public.octp_record_observations(jsonb_build_array(to_jsonb(row)));
  row.updated_date:=row.updated_date+interval '1 second';
  perform public.octp_record_observations(jsonb_build_array(to_jsonb(row)));
  select * into strict row from public.octp_raw_item_observations where sub_source_type='fixture' and id=md5('fixture');
  assert row.content='New body';
  assert row.context_content#>>'{legacy_sync_original,raw_body}'='Original body';
  assert row.context_content#>>'{legacy_sync_original,full_text}'='Original full text';
  assert row.context_content#>>'{legacy_sync_top_comments,0,text}'='retained';
  assert row.context_content#>>'{top_comments,0,text}'='new comment';
  assert row.extra->>'legacy_sync_id'='imported-id';
end $$;
rollback;
