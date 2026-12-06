-- Run after the observation migration on a disposable database, as the collector role.
begin;
insert into public.octp_scraper_configs(name,scraper,source_type,sub_source_type,item_type)
  values ('Fixture','rss','site','fixture_daily','article');
set local role service_role;
do $$
declare
  item jsonb := jsonb_build_object(
    'id',md5('octopus-fixture'),'url','https://example.test/fixture','source_type','site','item_type','article',
    'sub_source_type','fixture_daily','snapshot_date','2026-12-04','created_date','2026-12-04T00:00:00Z',
    'updated_date','2026-12-04T01:00:00Z','source_published_date','2026-12-01T00:00:00Z','title','one'
  );
  next_day jsonb := item || '{"snapshot_date":"2026-12-05","updated_date":"2026-12-05T01:00:00Z","title":"two"}';
  other jsonb := next_day || '{"sub_source_type":"fixture_feed","title":"feed"}';
  source_list text[] := array['fixture_daily','fixture_feed'];
  url_id text[] := array[item->>'id'];
  page jsonb;
begin
  assert not has_table_privilege('authenticated','public.octp_legacy_raw_archives','select');
  insert into public.octp_legacy_raw_archives (artifact_id,run_id,name,row_count,sha256,jsonl)
    values (1,1,'fixture',1,encode(sha256(convert_to(E'{}\n','UTF8')),'hex'),E'{}\n');
  perform public.octp_record_observations(jsonb_build_array(item,next_day,other,item));
  perform public.octp_record_observations(jsonb_build_array(item,next_day,other));
  perform public.octp_record_observations(jsonb_build_array(next_day || '{"title":"late import"}'),true);
  perform public.octp_record_observations(jsonb_build_array(next_day || '{"title":"stale","updated_date":"2026-12-04T00:00:00Z"}'));
  page := public.octp_read_observations(source_list,'2026-12-04',null,url_id,'','',200);
  assert jsonb_array_length(page)=1 and page->0->>'title'='one','historical date';
  page := public.octp_read_observations(array['fixture_daily'],null,'2026-11-30',url_id,'','',200);
  assert jsonb_array_length(page)=1 and page->0->>'title'='two','latest subscribed source';
  page := public.octp_read_observations(source_list,'2026-12-05',null,url_id,'','',1);
  assert page->0->>'title'='two','first cursor page';
  page := public.octp_read_observations(source_list,'2026-12-05',null,url_id,item->>'id',page->0->>'sub_source_type',1);
  assert page->0->>'title'='feed','second channel on the same URL';
  begin
    perform public.octp_record_observations(jsonb_build_array(
      item || '{"title":"must roll back"}', item || '{"id":"invalid"}'
    ));
    raise exception 'Expected constraint failure';
  exception when check_violation then null;
  end;
  page := public.octp_read_observations(source_list,'2026-12-04',null,url_id,'','',200);
  assert page->0->>'title'='one','atomic batch rollback';
  perform public.octp_refresh_raw_snapshot('2026-12-05');
  assert (select count(*)=1 from public.octp_snapshot_raw_items where id=item->>'id'),'unique admin preview';
  perform public.octp_refresh_raw_snapshot('1900-01-01');
  assert exists (select 1 from public.octp_snapshot_raw_items where id=item->>'id'),'retain preview on empty day';
  assert not has_table_privilege('anon','public.octp_raw_item_observations','SELECT'),'private raw rows';
  assert not has_table_privilege('authenticated','public.octp_legacy_raw_items','SELECT'),'private historical originals';
  insert into public.octp_legacy_raw_items(legacy_id,payload) values ('old-id', item || '{"id":"old-id"}');
  assert (select observation_id=md5(item->>'url') from public.octp_legacy_raw_items where legacy_id='old-id'),
    'original MySQL identity remains available separately';
  assert not has_function_privilege('authenticated','public.octp_record_observations(jsonb,boolean)','EXECUTE'),'service-only writes';
end $$;
reset role;
set local role authenticated;
set local "request.jwt.claim.sub" = 'e3bffb6b-3a56-4c40-b47f-8bcb2de7916a';
do $$ begin
  assert (select count(*)=2 from public.octp_raw_item_observations where id=md5('octopus-fixture')),
    'the admin sees both dates of the configured source';
  assert jsonb_array_length(public.octp_read_observations(null,'2026-12-05',null,array[md5('octopus-fixture')],'','',100))=1,
    'admin RPC respects channel permissions';
  assert not has_table_privilege(current_user,'public.octp_raw_item_observations','UPDATE'),'admin read only';
end $$;
set local "request.jwt.claim.sub" = '00000000-0000-4000-8000-000000000099';
do $$ begin
  assert not exists(select 1 from public.octp_raw_item_observations where id=md5('octopus-fixture')),'other account';
  assert jsonb_array_length(public.octp_read_observations(null,'2026-12-05',null,array[md5('octopus-fixture')],'','',100))=0,
    'read RPC cannot bypass RLS';
end $$;
rollback;
