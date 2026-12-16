-- Isolated CI database, after sql/002 and the observation tests.
alter table public.octp_scraper_configs add column if not exists archived_at timestamptz;
insert into public.octp_scraper_configs(name, scraper, source_type, sub_source_type, item_type, input)
values ('sample fitness','fitness_photos','social','fitness_photo_creators','post',
        '{"source":{"creators":["na-rin","yuri-yasui"]},"fetch":{"enrolled_at":{"na-rin":"2026-12-15T00:00Z"}}}'),
       ('sample X','twitter_feed','social','x_feed_accounts','post',
        '{"source":{"watch_accounts":["@Test","test"]}}');

\ir ../../supabase/migrations/20261216091000_feed_creators.sql
\ir ../../supabase/migrations/20261216091000_feed_creators.sql

set role authenticated;
set request.jwt.claim.sub='11111111-1111-1111-1111-111111111111';
do $$
begin
  assert not exists(select 1 from public.octp_feed_creators);
  assert not has_table_privilege('anon','public.octp_feed_creators','SELECT');
  assert not has_column_privilege('authenticated','public.octp_feed_creators','last_error','UPDATE');
  assert not has_function_privilege('authenticated','public.octp_record_feed_checks(timestamptz,jsonb)','EXECUTE');
end $$;

-- Match the administrator fixture in sql/002.
set request.jwt.claim.sub='e3bffb6b-3a56-4c40-b47f-8bcb2de7916a';
do $$
begin
  assert (select count(*) from public.octp_feed_creators where enabled)=2;
  assert (select count(*) from public.octp_feed_creators where not visible and not enabled)=2;
  assert (select enrolled_at from public.octp_feed_creators where creator_key='na-rin')='2026-12-15T00:00Z'::timestamptz;
  insert into public.octp_feed_creators(platform,account,name,profile_url)
  values ('instagram','sample_run','Sample','https://www.instagram.com/sample_run/');
  begin
    insert into public.octp_feed_creators(platform,account,name,profile_url)
    values ('instagram','bad','Invalid','https://example.com/bad/');
    raise exception 'off-platform URL accepted';
  exception when check_violation then null;
  end;
  update public.octp_feed_creators set enabled=false where account='sample_run';
  assert (select visible from public.octp_feed_creators where account='sample_run');
end $$;
reset role;

set role service_role;
do $$
begin
  assert public.octp_record_feed_checks('2026-12-16','[{"key":"na-rin","error":"429"}]')=1;
  assert public.octp_record_feed_checks('2026-12-16','[{"key":"na-rin","error":"429"}]')=0;
  perform public.octp_record_feed_checks('2026-12-17','[{"key":"na-rin","error":"deferred","deferred":true}]');
  assert (select last_deferred and consecutive_failures=1 and last_success_at is null
          from public.octp_feed_creators where creator_key='na-rin');
  perform public.octp_record_feed_checks('2026-12-18','[{"key":"na-rin","posts":0}]');
  assert (select consecutive_failures=0 and last_post_count=0 and last_success_at=last_checked_at
          from public.octp_feed_creators where creator_key='na-rin');
end $$;
reset role;
