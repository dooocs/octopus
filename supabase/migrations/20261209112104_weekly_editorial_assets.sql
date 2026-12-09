begin;

alter table public.octp_scraper_configs drop constraint if exists octp_scraper_configs_collection_schedule_check;
alter table public.octp_scraper_configs add constraint octp_scraper_configs_collection_schedule_check
  check (collection_schedule in ('daily','weekly'));

create table public.octp_weekly_batches (
  channel_id uuid not null references public.octp_scraper_configs(id),
  week_start date not null, collected_on date not null, row_count integer not null,
  sealed_at timestamptz not null default now(), primary key(channel_id,week_start)
);
create table public.octp_break_assets (
  id text primary key, channel_id uuid not null references public.octp_scraper_configs(id),
  kind text not null check (kind in ('portrait','pet')),
  src text not null unique check (src ~ '^https://www\.amazingindex\.com/media/daily-break/[0-9a-f]{64}\.(jpg|jpeg|png|webp)$'),
  source_url text not null unique check (source_url like 'https://%'),
  caption text not null check (length(trim(caption))>0), credit text not null check (length(trim(credit))>0),
  license text not null check (length(trim(license))>0), license_url text not null check (license_url like 'https://%'),
  received_at timestamptz not null default now(), withdrawn_at timestamptz
);
alter table public.octp_weekly_batches enable row level security;
alter table public.octp_break_assets enable row level security;
revoke all on public.octp_weekly_batches, public.octp_break_assets from public, anon, authenticated;
grant select on public.octp_weekly_batches, public.octp_break_assets to authenticated;
grant select, insert, update on public.octp_weekly_batches, public.octp_break_assets to service_role;
create policy weekly_owner_read on public.octp_weekly_batches for select to authenticated
  using ((select auth.uid()) = 'e3bffb6b-3a56-4c40-b47f-8bcb2de7916a'::uuid);
create policy break_asset_owner_read on public.octp_break_assets for select to authenticated
  using ((select auth.uid()) = 'e3bffb6b-3a56-4c40-b47f-8bcb2de7916a'::uuid);

create function public.octp_weekly_status(p_channel uuid, p_date date) returns jsonb
language sql stable security invoker set search_path = '' as $$
  select jsonb_build_object('sealed',exists(select from public.octp_weekly_batches
      where channel_id=p_channel and week_start=date_trunc('week',p_date::timestamp)::date),
    'known_sources',coalesce((select jsonb_agg(source_url) from public.octp_break_assets
      where channel_id=p_channel),'[]'::jsonb))
$$;

create function public.octp_seal_weekly(p_channel uuid, p_date date, p_rows jsonb) returns integer
language plpgsql security invoker set search_path = '' as $$
declare
  channel public.octp_scraper_configs%rowtype;
  affected integer;
begin
  select * into strict channel from public.octp_scraper_configs
    where id=p_channel and enabled and archived_at is null and collection_schedule='weekly' for share;
  if jsonb_typeof(p_rows) is distinct from 'array' or p_date is null then raise exception 'Invalid weekly batch'; end if;
  insert into public.octp_weekly_batches(channel_id,week_start,collected_on,row_count)
    values(p_channel,date_trunc('week',p_date::timestamp)::date,p_date,jsonb_array_length(p_rows))
    on conflict do nothing;
  if not found then return 0; end if;
  if exists(select from jsonb_array_elements(p_rows) r where (r->>'sub_source_type') is distinct from channel.sub_source_type
     or (r->>'snapshot_date')::date is distinct from p_date) then raise exception 'Weekly batch channel/date mismatch'; end if;
  affected := public.octp_record_observations(p_rows,false);
  if channel.scraper='reviewed_photos' then
    insert into public.octp_break_assets(id,channel_id,kind,src,source_url,caption,credit,license,license_url)
      select r->>'id', p_channel, m->>'slot', m->>'src', r->>'url', m->>'caption', m->>'credit',
             m->>'license',m->>'license_url'
      from jsonb_array_elements(p_rows) r
      cross join lateral (select r->'context_content' as m) photo
      on conflict do nothing;
  end if;
  return affected;
end $$;
revoke all on function public.octp_weekly_status(uuid,date),public.octp_seal_weekly(uuid,date,jsonb) from public,anon,authenticated;
grant execute on function public.octp_weekly_status(uuid,date),public.octp_seal_weekly(uuid,date,jsonb) to service_role;

insert into public.octp_item_types(item_type,name,description) values('photo','摄影','已审核来源的栏目图片') on conflict do nothing;

insert into public.octp_scraper_configs(name,scraper,enabled,priority,source_type,sub_source_type,item_type,collection_schedule,input)
values ('太空人物摄影','reviewed_photos',true,150,'editorial','daily_break_portrait','photo','weekly',
$photos${
  "source": {
    "slot": "portrait",
    "photos": [
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/3/3f/Jessica_Watkins_Official_NASA_Portrait_in_2021_%28cropped%29.jpg/960px-Jessica_Watkins_Official_NASA_Portrait_in_2021_%28cropped%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Jessica_Watkins_Official_NASA_Portrait_in_2021_(cropped).jpg",
        "credit": "Josh Valcarcel",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 杰西卡·沃特金斯"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/0c/Sally_Ride_%281984%29.jpg/960px-Sally_Ride_%281984%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Sally_Ride_(1984).jpg",
        "credit": "NASA; retouched by Coffeeandcrumbs",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 萨莉·赖德"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/5/55/Mae_Carol_Jemison.jpg/960px-Mae_Carol_Jemison.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Mae_Carol_Jemison.jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 梅·杰米森"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/8/88/Commander_Eileen_Collins_-_GPN-2000-001177.jpg/960px-Commander_Eileen_Collins_-_GPN-2000-001177.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Commander_Eileen_Collins_-_GPN-2000-001177.jpg",
        "credit": "Robert Markowitz",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 艾琳·柯林斯"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/9/9c/Kalpana_Chawla%2C_NASA_photo_portrait_in_orange_suit.jpg/960px-Kalpana_Chawla%2C_NASA_photo_portrait_in_orange_suit.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Kalpana_Chawla,_NASA_photo_portrait_in_orange_suit.jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 卡尔帕娜·乔拉"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/c/c3/Jsc2023e0016435_alt.jpg/960px-Jsc2023e0016435_alt.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Jsc2023e0016435_alt.jpg",
        "credit": "Josh Valcarcel",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 克里斯蒂娜·科赫"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/6/68/SpaceX_Crew-3_Mission_Specialist_Kayla_Barron_%28cropped%29.jpg/960px-SpaceX_Crew-3_Mission_Specialist_Kayla_Barron_%28cropped%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:SpaceX_Crew-3_Mission_Specialist_Kayla_Barron_(cropped).jpg",
        "credit": "Josh Valcarcel",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 凯拉·巴伦"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/d/dc/Jasmin_Moghbeli_official_portrait.jpg/960px-Jasmin_Moghbeli_official_portrait.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Jasmin_Moghbeli_official_portrait.jpg",
        "credit": "Bill Stafford",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 贾斯敏·莫格贝利"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/2a/Nicole_Mann_Official_Portrait.jpg/960px-Nicole_Mann_Official_Portrait.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Nicole_Mann_Official_Portrait.jpg",
        "credit": "NASA/Norah Moran",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 妮科尔·曼"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/e/e8/Ellen_Ochoa.jpg/960px-Ellen_Ochoa.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Ellen_Ochoa.jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 艾伦·奥乔亚"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/4/40/Portrait_Astronaut_Stephanie_Wilson_2019_%28cropped%29.jpg/960px-Portrait_Astronaut_Stephanie_Wilson_2019_%28cropped%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Portrait_Astronaut_Stephanie_Wilson_2019_(cropped).jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 斯蒂芬妮·威尔逊"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/b/be/Catherine_Coleman_2009.jpg/960px-Catherine_Coleman_2009.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Catherine_Coleman_2009.jpg",
        "credit": "Robert Markowitz",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 凯瑟琳·科尔曼"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/4/4e/Sunita_Williams_in_2018.jpg/960px-Sunita_Williams_in_2018.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Sunita_Williams_in_2018.jpg",
        "credit": "Robert Markowitz",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 苏尼塔·威廉姆斯"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/d/d4/Tracy_Dyson_portrait_2023.jpg/960px-Tracy_Dyson_portrait_2023.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Tracy_Dyson_portrait_2023.jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 特蕾西·戴森"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/6/69/NASA_astronaut_Anne_McClain%2C_SpaceX_Crew-10_Commander_and_Expedition_73_Flight_Engineer_%28jsc2024e066730_alt%29.jpg/960px-NASA_astronaut_Anne_McClain%2C_SpaceX_Crew-10_Commander_and_Expedition_73_Flight_Engineer_%28jsc2024e066730_alt%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:NASA_astronaut_Anne_McClain,_SpaceX_Crew-10_Commander_and_Expedition_73_Flight_Engineer_(jsc2024e066730_alt).jpg",
        "credit": "NASA Johnson Space Center / NASA/Bill Stafford/Helen Arase Vargas",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 安妮·麦克莱恩"
      },
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/a/a0/Yvonne_Cagle.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:Yvonne_Cagle.jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 伊冯·凯格尔"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/6/62/Peggy_Whitson_Friday_at_the_Smithsonian%27s_National_Air_and_Space_Museum_on_March_2%2C_2018_%28cropped%29.jpg/960px-Peggy_Whitson_Friday_at_the_Smithsonian%27s_National_Air_and_Space_Museum_on_March_2%2C_2018_%28cropped%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Peggy_Whitson_Friday_at_the_Smithsonian%27s_National_Air_and_Space_Museum_on_March_2,_2018_(cropped).jpg",
        "credit": "NASA, Joel Kowsky",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 佩吉·惠特森"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/27/Wendy_Lawrence_NASA_STS114.jpg/960px-Wendy_Lawrence_NASA_STS114.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Wendy_Lawrence_NASA_STS114.jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 温迪·劳伦斯"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/5/52/Helms_sj4.jpg/960px-Helms_sj4.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Helms_sj4.jpg",
        "credit": "Uncredited member of the USAF",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 苏珊·赫尔姆斯"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/1/1f/Judith_A._Resnik%2C_official_portrait_%28cropped%29.jpg/960px-Judith_A._Resnik%2C_official_portrait_%28cropped%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Judith_A._Resnik,_official_portrait_(cropped).jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 朱迪斯·雷斯尼克"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/01/MRSeddon.jpg/960px-MRSeddon.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:MRSeddon.jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 雷娅·塞登"
      },
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/9/93/Bonnie_J._Dunbar.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:Bonnie_J._Dunbar.jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 邦妮·邓巴"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ac/Janice_Voss.jpg/960px-Janice_Voss.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Janice_Voss.jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 珍妮丝·沃斯"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/f/f7/Megan_McArthur%2C_official_portrait_%282020%29_%28cropped%29.jpg/960px-Megan_McArthur%2C_official_portrait_%282020%29_%28cropped%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Megan_McArthur,_official_portrait_(2020)_(cropped).jpg",
        "credit": "Robert Markowitz",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 梅根·麦克阿瑟"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/9/96/Heidemarie_Stefanyshyn-Piper_in_white_space_suit.jpg/960px-Heidemarie_Stefanyshyn-Piper_in_white_space_suit.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Heidemarie_Stefanyshyn-Piper_in_white_space_suit.jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 海德马丽·斯特凡尼申-派珀"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/e/ed/Nancy_Currie.jpg/960px-Nancy_Currie.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Nancy_Currie.jpg",
        "credit": "NASA",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 南希·柯里"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/3/3b/Tamara_E._Jernigan.jpg/960px-Tamara_E._Jernigan.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Tamara_E._Jernigan.jpg",
        "credit": "NASA/JSC",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "宇航员 · 塔玛拉·杰尼根"
      }
    ]
  },
  "fetch": {
    "limit": 14
  },
  "filters": {},
  "enrich": []
}$photos$::jsonb) on conflict(sub_source_type) do nothing;

insert into public.octp_scraper_configs(name,scraper,enabled,priority,source_type,sub_source_type,item_type,collection_schedule,input)
values ('猫狗摄影','reviewed_photos',true,150,'editorial','daily_break_pet','photo','weekly',
$photos${
  "source": {
    "slot": "pet",
    "photos": [
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/6/64/Ragdoll_from_Gatil_Ragbelas.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:Ragdoll_from_Gatil_Ragbelas.jpg",
        "credit": "Simone Johnsson",
        "license": "CC BY-SA 2.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/2.0",
        "caption": "布偶猫"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/6/6b/Taka_Shiba.jpg/960px-Taka_Shiba.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Taka_Shiba.jpg",
        "credit": "Takashiba at English Wikipedia",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "柴犬"
      },
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/4/4f/Russian_blue_kitten_%28cropped%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:Russian_blue_kitten_(cropped).jpg",
        "credit": "Anna Utekhina http://kidsphoto.ru/",
        "license": "CC BY-SA 3.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/3.0",
        "caption": "俄罗斯蓝猫"
      },
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/b/bd/Golden_Retriever_Dukedestiny01_drvd.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:Golden_Retriever_Dukedestiny01_drvd.jpg",
        "credit": "Dukedestiny01.jpg: \"Janneke Vreugdenhil\" derivative work: Anka Friedrich ([[User talk:Ankaaswe Trix Friedrich|talk]])",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "金毛寻回犬"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/1/18/Samojed00.jpg/960px-Samojed00.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Samojed00.jpg",
        "credit": "No machine-readable author provided. Pleple2000 assumed (based on copyright claims).",
        "license": "CC BY-SA 3.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/3.0/",
        "caption": "萨摩耶犬"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/9/99/Welsh_Pembroke_Corgi.jpg/960px-Welsh_Pembroke_Corgi.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Welsh_Pembroke_Corgi.jpg",
        "credit": "Dog breed facts",
        "license": "CC BY-SA 4.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/4.0",
        "caption": "彭布罗克威尔士柯基犬"
      },
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/2/2a/Jewelkatz_Romeo_Of_Stalker-Bars.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:Jewelkatz_Romeo_Of_Stalker-Bars.jpg",
        "credit": "odin_aka_zero-one",
        "license": "CC BY-SA 3.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/3.0",
        "caption": "美国短毛猫"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/9/9b/Gustav_chocolate.jpg/960px-Gustav_chocolate.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Gustav_chocolate.jpg",
        "credit": "Karin Langner-Bahmann",
        "license": "CC BY-SA 3.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/3.0/",
        "caption": "阿比西尼亚猫"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/2d/Mystica_from_British_Empire_Cattery.jpg/960px-Mystica_from_British_Empire_Cattery.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Mystica_from_British_Empire_Cattery.jpg",
        "credit": "BritishEmpire",
        "license": "CC BY-SA 3.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/3.0",
        "caption": "英国短毛猫"
      },
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/e/e4/Border_Collie_600.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:Border_Collie_600.jpg",
        "credit": "Sannse",
        "license": "CC BY-SA 3.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/3.0/",
        "caption": "边境牧羊犬"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/7/76/Turkish_Angora_in_Ankara_Zoo_%28AO%C3%87%29.JPG/960px-Turkish_Angora_in_Ankara_Zoo_%28AO%C3%87%29.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Turkish_Angora_in_Ankara_Zoo_(AO%C3%87).JPG",
        "credit": "Ankarakediler",
        "license": "CC BY 3.0",
        "license_url": "https://creativecommons.org/licenses/by/3.0",
        "caption": "土耳其安哥拉猫"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/3/34/Labrador_on_Quantock_%282175262184%29.jpg/960px-Labrador_on_Quantock_%282175262184%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Labrador_on_Quantock_(2175262184).jpg",
        "credit": "IDS.photos from Tiverton, UK",
        "license": "CC BY-SA 2.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/2.0",
        "caption": "拉布拉多寻回犬"
      },
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/1/16/Siamese_cat_Vaillante.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:Siamese_cat_Vaillante.JPG",
        "credit": "Meekahoo",
        "license": "CC BY-SA 3.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/3.0",
        "caption": "暹罗猫"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/e/e1/%D0%A1%D0%BE%D0%BC%D0%B0%D0%BB%D0%B8%D0%B9%D1%81%D0%BA%D0%B0%D1%8F_%D0%BA%D0%BE%D1%88%D0%BA%D0%B0.jpg/960px-%D0%A1%D0%BE%D0%BC%D0%B0%D0%BB%D0%B8%D0%B9%D1%81%D0%BA%D0%B0%D1%8F_%D0%BA%D0%BE%D1%88%D0%BA%D0%B0.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:%D0%A1%D0%BE%D0%BC%D0%B0%D0%BB%D0%B8%D0%B9%D1%81%D0%BA%D0%B0%D1%8F_%D0%BA%D0%BE%D1%88%D0%BA%D0%B0.jpg",
        "credit": "Матвеева Ирина Владимировна",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "索马里猫"
      },
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/3/3c/IC_Blue_Melody_Flipper_CHA_male_EX1_CACIB.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:IC_Blue_Melody_Flipper_CHA_male_EX1_CACIB.jpg",
        "credit": "Heikki Siltala - catza.net",
        "license": "CC BY 3.0",
        "license_url": "https://creativecommons.org/licenses/by/3.0",
        "caption": "沙特尔猫"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/e/ed/A_Havanese_judging.jpg/960px-A_Havanese_judging.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:A_Havanese_judging.jpg",
        "credit": "audrey_sel",
        "license": "CC BY-SA 2.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/2.0",
        "caption": "哈瓦那犬"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/5/58/Australian_Shepherd_Blue_Merle.jpg/960px-Australian_Shepherd_Blue_Merle.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:Australian_Shepherd_Blue_Merle.jpg",
        "credit": "Martin Voss",
        "license": "CC BY-SA 3.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/3.0/",
        "caption": "澳大利亚牧羊犬"
      },
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/5/5f/CarterBIS.Tiki.13.6.09.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:CarterBIS.Tiki.13.6.09.jpg",
        "credit": "Andreweatock",
        "license": "CC BY-SA 3.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/3.0",
        "caption": "骑士查理王小猎犬"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/c/cc/3-BerneseMountainDogInGrass.jpg/960px-3-BerneseMountainDogInGrass.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:3-BerneseMountainDogInGrass.jpg",
        "credit": "FriendlyToaster",
        "license": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0",
        "caption": "伯恩山犬"
      },
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/c/ca/Pomeranian.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:Pomeranian.JPG",
        "credit": "Blackoranges",
        "license": "Public domain",
        "license_url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "caption": "博美犬"
      },
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/5/5c/British_burmese_-_Andel_Alois_at_Cat_show.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:British_burmese_-_Andel_Alois_at_Cat_show.JPG",
        "credit": "Heikkisiltala",
        "license": "CC BY 3.0",
        "license_url": "https://creativecommons.org/licenses/by/3.0",
        "caption": "缅甸猫"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/f/f5/BIR_Grupp_5-_JAPANSK_SPETS%2C_Chezzay%E2%80%99s_Nice_N%E2%80%99Easy_%2823938629860%29.jpg/960px-BIR_Grupp_5-_JAPANSK_SPETS%2C_Chezzay%E2%80%99s_Nice_N%E2%80%99Easy_%2823938629860%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:BIR_Grupp_5-_JAPANSK_SPETS,_Chezzay%E2%80%99s_Nice_N%E2%80%99Easy_(23938629860).jpg",
        "credit": "Svenska Mässan from Sweden",
        "license": "CC BY 2.0",
        "license_url": "https://creativecommons.org/licenses/by/2.0",
        "caption": "日本尖嘴犬"
      },
      {
        "src": "https://thumb.wikimedia.org/wikipedia/commons/thumb/7/7c/%22Bill%22_-_Cocker_spaniel_anglais_2.JPG/960px-%22Bill%22_-_Cocker_spaniel_anglais_2.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
        "source_url": "https://commons.wikimedia.org/wiki/File:%22Bill%22_-_Cocker_spaniel_anglais_2.JPG",
        "credit": "Jean-Pol GRANDMONT",
        "license": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0",
        "caption": "英国可卡犬"
      },
      {
        "src": "https://upload.wikimedia.org/wikipedia/commons/6/65/Dalaja-Doll-norv%C3%A9gien-ambre-blotched-tabby_avec-blanc_2008_%28cropped%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
        "source_url": "https://commons.wikimedia.org/wiki/File:Dalaja-Doll-norv%C3%A9gien-ambre-blotched-tabby_avec-blanc_2008_(cropped).jpg",
        "credit": "Gangburgondes",
        "license": "CC BY-SA 3.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/3.0",
        "caption": "挪威森林猫"
      }
    ]
  },
  "fetch": {
    "limit": 14
  },
  "filters": {},
  "enrich": []
}$photos$::jsonb) on conflict(sub_source_type) do nothing;

notify pgrst, 'reload schema';
commit;
