begin;
-- Deploy before the workers. Existing scraper rows remain available for rollback.
create table if not exists public.octp_feed_creators (
  creator_key text primary key default gen_random_uuid()::text check (creator_key ~ '^[a-z0-9][a-z0-9_-]{0,79}$'),
  platform text not null check (platform in ('x','instagram','sina','ameba','naver')),
  account text not null check (account=btrim(account) and length(account) between 1 and 80),
  name text not null check (length(btrim(name)) between 1 and 100),
  tag text not null default '' check (length(tag)<=60),
  category text not null default 'auto' check (category in ('auto','ai','opc','fitness','other')),
  profile_url text not null,
  enabled boolean not null default true,
  visible boolean not null default true,
  lookback_hours smallint not null default 24 check (lookback_hours between 0 and 24),
  enrolled_at timestamptz not null default now(),
  last_checked_at timestamptz,
  last_success_at timestamptz,
  last_error text,
  last_deferred boolean not null default false,
  consecutive_failures integer not null default 0 check (consecutive_failures>=0),
  last_post_count integer,
  check (case platform
    when 'x' then account ~ '^[a-zA-Z0-9_]{1,15}$' and profile_url='https://x.com/'||account
    when 'instagram' then account ~ '^[a-z0-9_.]{1,30}$' and account not in ('.','..') and profile_url='https://www.instagram.com/'||account||'/'
    when 'sina' then profile_url ~ '^https://www[.]sina[.]cn/media/[0-9]{1,20}$'
    when 'ameba' then account ~ '^[a-zA-Z0-9_-]+$' and profile_url='https://ameblo.jp/'||account||'/'
    when 'naver' then account ~ '^[a-zA-Z0-9_-]+$' and profile_url='https://blog.naver.com/'||account
    else false end)
);
create unique index if not exists octp_feed_creators_account on public.octp_feed_creators(platform,lower(account));
create unique index if not exists octp_feed_creators_profile on public.octp_feed_creators(lower(profile_url));
alter table public.octp_feed_creators enable row level security;
revoke all on public.octp_feed_creators from public, anon, authenticated;
grant select,insert(platform,account,name,tag,category,profile_url,enabled,visible,lookback_hours),
      update(name,tag,category,enabled,visible,lookback_hours) on public.octp_feed_creators to authenticated;
grant select,insert,update on public.octp_feed_creators to service_role;
drop policy if exists octp_creator_owner on public.octp_feed_creators;
-- Follow the existing admin RLS on the matching scraper, independently per channel.
-- Fail closed if channel RLS is off or this role cannot edit scraper configurations.
create policy octp_creator_owner on public.octp_feed_creators for all to authenticated
 using ((select auth.uid()) is not null
    and (select row_security_active('public.octp_scraper_configs'::regclass))
    and (select has_table_privilege('public.octp_scraper_configs', 'UPDATE'))
    and (case when platform='x' then 'x_feed_accounts' else 'fitness_photo_creators' end)
        in (select sub_source_type from public.octp_scraper_configs where archived_at is null));

-- Freeze the initial registry, independent of any later changes to repository fixtures.
with seeds(k,platform,account,name,tag,url) as (values
  ('fenhong-feifei','sina','粉红霏菲','粉红霏菲','球场日常','https://www.sina.cn/media/1222268993'),
  ('liu-genghong','sina','刘畊宏willliu','刘畊宏','亲子运动','https://www.sina.cn/media/1767819164'),
  ('emi-wong','instagram','emiwong_','王乐婷 Emi Wong','健身搭子','https://www.instagram.com/emiwong_/'),
  ('larry-gao','instagram','larry_gao','Larry Gao','健身与穿搭','https://www.instagram.com/larry_gao/'),
  ('yuqing','sina','语晴的健康生活','语晴','网球与徒步','https://www.sina.cn/media/3093062145'),
  ('zoey-zhou','sina','周六野Zoey','周六野 Zoey','一起运动','https://www.sina.cn/media/1562293297'),
  ('zoella-wang','sina','Zoella-wang','Zoella-wang','健身房日常','https://www.sina.cn/media/1771635433'),
  ('chen-nuanyang','sina','陈暖央','陈暖央','健身房日常','https://www.sina.cn/media/2882083237'),
  ('chloe-ting','instagram','chloe_t','Chloe Ting','居家运动','https://www.instagram.com/chloe_t/'),
  ('tanshui-wu','sina','碳水吴W','碳水吴W','健身日常','https://www.sina.cn/media/5471958918'),
  ('shiying-vivi','sina','诗颖vivi','诗颖vivi','健身房日记','https://www.sina.cn/media/3775962410'),
  ('angela-waiwai','sina','Angela雅典娜歪歪','Angela雅典娜歪歪','健身与户外','https://www.sina.cn/media/2139155362'),
  ('muqi-miya','sina','母其弥雅','母其弥雅','瑜伽日常','https://www.sina.cn/media/1703704777'),
  ('shim-euddeum','instagram','euddeume_','Shim Euddeum 심으뜸','韩国 · 综合体能','https://www.instagram.com/euddeume_/'),
  ('park-seoyeon','instagram','yeonpilates','Park Seo-yeon 박서연','韩国 · 普拉提','https://www.instagram.com/yeonpilates/'),
  ('kim-nayoung-runner','naver','knydiary','Nomad Runner 김나영','韩国 · 马拉松','https://blog.naver.com/knydiary'),
  ('tomo-okabe','instagram','tomo_fitness','岡部友','日本 · 力量训练','https://www.instagram.com/tomo_fitness/'),
  ('aya-fitness','instagram','aya_fitness','AYA','日本 · 功能性训练','https://www.instagram.com/aya_fitness/'),
  ('na-rin','instagram','rrin___175','Na Rin','韩国 · 健身日常','https://www.instagram.com/rrin___175/'),
  ('yuri-nakajima','instagram','yuri1229','中嶋友里','日本 · 越野跑','https://www.instagram.com/yuri1229/'),
  ('yuri-yasui','ameba','yuriyasui','安井友梨','日本 · 健身竞赛','https://ameblo.jp/yuriyasui/')
), source as (
 select input#>'{source,creators}' active, input#>'{fetch,enrolled_at}' joined,
        nullif(input#>>'{fetch,since}','')::timestamptz started
 from public.octp_scraper_configs where sub_source_type='fitness_photo_creators' and archived_at is null
)
insert into public.octp_feed_creators(creator_key,platform,account,name,tag,profile_url,category,enabled,visible,enrolled_at)
select k,platform,account,name,tag,url,'fitness',coalesce(active ? k,false) and k<>'yuri-yasui',
       k<>'yuri-yasui',coalesce((joined->>k)::timestamptz,started,now())
from seeds left join source on true on conflict do nothing;
-- Abort the transaction if a previously unknown active subscription would be lost.
do $$
begin
 if exists (
   select 1 from public.octp_scraper_configs c
   cross join lateral jsonb_array_elements_text(c.input#>'{source,creators}') as active(key)
   where c.sub_source_type='fitness_photo_creators' and c.archived_at is null
     and not exists (select 1 from public.octp_feed_creators r
                     where r.creator_key=active.key and r.platform<>'x')
 ) then
   raise exception 'Unmapped fitness subscription. Reconcile the existing creator registry before migration.';
 end if;
end $$;

with handles as (
 select distinct lower(ltrim(trim(a),'@')) handle from public.octp_scraper_configs c
 cross join lateral jsonb_array_elements_text(c.input#>'{source,watch_accounts}') a
 where c.sub_source_type='x_feed_accounts' and c.archived_at is null and nullif(trim(a),'') is not null
)
insert into public.octp_feed_creators(creator_key,platform,account,name,profile_url,visible)
select 'x-'||handle,'x',handle,handle,'https://x.com/'||handle,handle<>'clementdelangue' from handles
on conflict do nothing;

-- Preserve hidden history even if the handle was already removed from the watch list.
insert into public.octp_feed_creators(creator_key,platform,account,name,profile_url,enabled,visible)
values ('x-clementdelangue','x','clementdelangue','ClementDelangue','https://x.com/clementdelangue',false,false)
on conflict do nothing;

-- Re-enabling an account starts a fresh lookback window. Background checks cannot change it.
create or replace function public.octp_feed_rejoin() returns trigger language plpgsql
security invoker set search_path='' as $$
begin
 if new.enabled and not old.enabled then new.enrolled_at:=now(); end if;
 return new;
end $$;
revoke all on function public.octp_feed_rejoin() from public, anon, authenticated;
drop trigger if exists feed_rejoin on public.octp_feed_creators;
create trigger feed_rejoin before update of enabled on public.octp_feed_creators
for each row execute function public.octp_feed_rejoin();

-- Idempotent on transport retries. No client-supplied credentials or raw upstream bodies.
create or replace function public.octp_record_feed_checks(p_checked_at timestamptz, p_checks jsonb)
returns integer language plpgsql security invoker set search_path='' as $$
declare changed integer;
begin
 update public.octp_feed_creators c set last_checked_at=p_checked_at,
   last_success_at=case when r.error is null then p_checked_at else c.last_success_at end,
   last_deferred=coalesce(r.deferred,false),
   consecutive_failures=case when r.deferred then c.consecutive_failures
                             when r.error is null then 0 else c.consecutive_failures+1 end,
   last_error=left(r.error,200),last_post_count=case when r.error is null then r.posts end
 from jsonb_to_recordset(p_checks) as r(key text,error text,posts integer,deferred boolean)
 where c.creator_key=r.key and c.enabled and c.enrolled_at<=p_checked_at
   and (c.last_checked_at is null or c.last_checked_at<p_checked_at);
 get diagnostics changed = row_count;
 return changed;
end $$;
revoke all on function public.octp_record_feed_checks(timestamptz,jsonb) from public, anon, authenticated;
grant execute on function public.octp_record_feed_checks(timestamptz,jsonb) to service_role;
notify pgrst,'reload schema';
commit;
