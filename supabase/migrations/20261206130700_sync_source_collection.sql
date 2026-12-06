-- Transfer the existing selectors once. Subsequent changes belong to Octopus.
begin;
do $$
declare
  s record;
  c public.octp_scraper_configs%rowtype;
  handoff jsonb;
  input_value jsonb;
  settings jsonb;
  key text;
  section text;
  enrich_name text;
  skipped jsonb;
begin
  if exists(select from information_schema.columns where table_schema='public'
    and table_name='octp_scraper_configs' and column_name='collection_schedule') then return; end if;
  alter table public.octp_scraper_configs add column collection_schedule text check (collection_schedule='daily');
  alter table public.octp_scraper_configs add column article_context jsonb not null default '{}'
    check (jsonb_typeof(article_context)='object');
  select input->'sources' into strict handoff from public.octp_pipelines where slug='aha_daily_handoff';
  if jsonb_typeof(handoff) is distinct from 'object' then raise exception 'Missing existing daily subscription'; end if;
  select coalesce(jsonb_agg(value order by value),'[]'::jsonb) into skipped
    from public.content_fetch_rules where enabled and rule_type='skip_domain';
  for s in select * from public.scraper_configs where scraper_type<>'octopus' order by priority,slug loop
    select * into strict c from public.octp_scraper_configs
      where id=s.id or sub_source_type=trim(both '_' from regexp_replace(lower(s.slug),'[^a-z0-9]+','_','g'));
    if not s.enabled and s.scraper_type<>'twitter_nitter' then continue; end if;
    if s.enabled and c.archived_at is not null then raise exception 'Active source is archived: %',s.slug; end if;
    if s.scraper_type='twitter_nitter' then
      if nullif(s.config->>'twitter_user','') is null then raise exception 'Missing X account for %',s.slug; end if;
      update public.octp_scraper_configs set scraper='twitter_feed', input_schema_version=1,
        input=jsonb_build_object('source',jsonb_build_object('watch_accounts',jsonb_build_array(s.config->>'twitter_user')),
          'fetch',jsonb_build_object('max_lookback_hours',coalesce((s.config->>'fetch_window_hours')::int,24)),
          'filters','{}'::jsonb,'enrich','[]'::jsonb) where id=c.id;
    elsif c.scraper<>s.scraper_type then
      raise exception 'Incompatible adapter for % (% / %)',s.slug,c.scraper,s.scraper_type;
    else
      input_value:=c.input-'runtime';
      if not (input_value ?& array['source','fetch','filters','enrich']) then raise exception 'Invalid input for %',s.slug; end if;
      -- Existing Octopus-only options survive. Copy the selectors used by the predecessor.
      for key in select jsonb_object_keys(coalesce(s.config,'{}'::jsonb)) loop
        section:=case
          when key=any(array['url','queries','watch_accounts','tracked_keywords','subreddit','base_url','news_url','author','link_selector']) then 'source'
          when key=any(array['timeout','per_page','fetch_window_days','max_readme_images','badge_patterns','new_n','cutoff_hours','fetch_workers',
              'max_age_days','max_retries','post_limit','max_comments_to_keep','keep_top','fetch_window_hours','max_items','top_n','limit',
              'max_replies_to_fetch','max_replies_to_keep']) then 'fetch'
          when key=any(array['min_score','min_stars','skip_nsfw','skip_stickied','skip_discussion_below','skip_self_text_below',
              'min_likes','min_downloads','timeline_min_faves','quant_suffixes','deriv_suffixes']) then 'filters'
          else null end;
        if section is not null then
          input_value:=jsonb_set(input_value,array[section,key],s.config->key);
        end if;
      end loop;
      update public.octp_scraper_configs set input=input_value where id=c.id;
    end if;
    if s.enabled then
      update public.octp_scraper_configs set collection_schedule='daily',enabled=true where id=c.id;
    end if;
  end loop;
  if exists(select from jsonb_object_keys(handoff) as k(name) where not exists(select from public.octp_scraper_configs
    where sub_source_type=k.name and archived_at is null)) then raise exception 'Unmapped legacy handoff channel'; end if;
  update public.octp_scraper_configs set collection_schedule='daily',enabled=true
    where archived_at is null and handoff ? sub_source_type;
  for c in select * from public.octp_scraper_configs where collection_schedule='daily' loop
    enrich_name:=case c.scraper when 'github_search' then 'related_repositories' when 'github_trending' then 'related_repositories'
      when 'rss' then 'full_text' when 'hackernews' then 'top_comments' end;
    input_value:=c.input-'runtime';
    if enrich_name is not null and not (input_value->'enrich' @> jsonb_build_array(jsonb_build_object('name',enrich_name))) then
      input_value:=jsonb_set(input_value,'{enrich}',input_value->'enrich' || jsonb_build_array(jsonb_build_object('name',enrich_name,'when','always')));
    end if;
    settings:=jsonb_build_object('full_text',true,'archive_images',true,'check_links',true,'skip_domains',skipped,
      'web_search',coalesce((select content_type in ('article','hf_papers') from public.scraper_configs where
        id=c.id or trim(both '_' from regexp_replace(lower(slug),'[^a-z0-9]+','_','g'))=c.sub_source_type limit 1),
        handoff->c.sub_source_type->>'content_type' in ('article','hf_papers'),false));
    update public.octp_scraper_configs set input=input_value,article_context=settings where id=c.id;
  end loop;
end $$;
commit;
