-- Run only in a disposable database.
begin;
insert into octp_x.devices values(encode(sha256(convert_to(repeat('a',64),'UTF8')),'hex'),true);
set local role anon;
do $$
declare cfg jsonb; ig jsonb; data jsonb; ig_data jsonb;
begin
  assert not has_table_privilege('anon','octp_x.windows','SELECT');
  assert not has_table_privilege('anon','octp_x.windows','INSERT');
  assert not has_function_privilege('anon','public.octp_x_local_read(uuid)','EXECUTE');
  begin
    perform public.octp_x_device(repeat('b',64),null);
    raise exception 'bad credential accepted';
  exception when insufficient_privilege then null; end;
  select j into strict cfg from jsonb_array_elements(public.octp_x_device(repeat('a',64),null)) j
     where j->>'slug'='x_feed_accounts';
  data := cfg || jsonb_build_object('kind','feed','targets',jsonb_build_array(cfg->'accounts'->0),
    'start_at',now()-interval '1 hour','end_at',now(),'items','[]'::jsonb,'complete',true);
  perform public.octp_x_device(repeat('a',64),data);
  perform public.octp_x_device(repeat('a',64),data);
  begin
    perform public.octp_x_device(repeat('a',64), data||'{"complete":false}'::jsonb);
    raise exception 'partial upload accepted';
  exception when raise_exception then assert sqlerrm='invalid local window'; end;
  begin
    perform public.octp_x_device(repeat('a',64), data||'{"targets":["unrelated_99"]}'::jsonb);
    raise exception 'unrelated target accepted';
  exception when raise_exception then assert sqlerrm='invalid local window'; end;
  -- Instagram creator window (accepts up to 30 days lookback and 1 creator per window).
  select j into strict ig from jsonb_array_elements(public.octp_x_device(repeat('a',64),null)) j
     where j->>'slug'='fitness_photo_creators';
  assert (ig->'options'->'creators') is not null;
  ig_data := ig || jsonb_build_object('kind','instagram','targets',jsonb_build_array(ig->'accounts'->0),
    'start_at',now()-interval '14 days','end_at',now(),'items','[]'::jsonb,'complete',true,'followers_count',123456);
  perform public.octp_x_device(repeat('a',64),ig_data);
  begin
    perform public.octp_x_device(repeat('a',64), ig_data||'{"targets":["na-rin","other"]}'::jsonb);
    raise exception 'multi-target instagram accepted';
  exception when raise_exception then assert sqlerrm='invalid local window'; end;
end $$;
reset role;
grant select on public.octp_scraper_configs,public.octp_feed_creators,public.octp_scraper_state to service_role;
set local role service_role;
do $$ begin
  assert jsonb_array_length(public.octp_x_local_read((select config_id from octp_x.windows where kind='feed' limit 1)))=1;
  assert jsonb_array_length(public.octp_x_local_read((select config_id from octp_x.windows where kind='instagram' limit 1)))=1;
  assert (select followers_count from public.octp_feed_creators where platform='instagram' and enabled order by creator_key limit 1)=123456;
end $$;
reset role;
update public.octp_feed_creators set enabled=false where platform='x';
set local role service_role;
do $$ begin
  assert public.octp_x_local_read((select config_id from octp_x.windows where kind='feed' limit 1))='[]'::jsonb;
end $$;
rollback;
