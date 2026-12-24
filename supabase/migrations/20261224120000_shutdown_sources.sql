-- Seed managed product shutdown sources (产品关闭) in octp_scraper_configs.
-- Detached from daily (collection_schedule remains NULL) and deals (deals_*).
-- Idempotent: safe to re-run without overwriting operator toggles.
begin;

insert into public.octp_scraper_configs (
  name, scraper, enabled, priority, source_type, sub_source_type, item_type, input_schema_version, input
) values
  (
    'Killed by AI (Graveyard)', 'shutdowns', true, 10, 'SHUTDOWN', 'shutdowns_killedbyai', 'article', 1,
    '{"source":{"news_url":"https://killedbyai.net/graveyard.json","source_tag":"产品关闭","metadata":{"catalog_id":"SD01","source_kind":"registry","category_hint":"ai_saas","tags":["AI","SaaS","停服档案"]}},"fetch":{"limit":60},"filters":{},"enrich":[]}'::jsonb
  ),
  (
    'Killed by AI (Coming Soon)', 'shutdowns', true, 11, 'SHUTDOWN', 'shutdowns_killedbyai_upcoming', 'article', 1,
    '{"source":{"news_url":"https://killedbyai.net/coming-soon.json","source_tag":"产品关闭","metadata":{"catalog_id":"SD02","source_kind":"registry","category_hint":"ai_saas","tags":["AI","即将停服"]}},"fetch":{"limit":60},"filters":{},"enrich":[]}'::jsonb
  ),
  (
    'Killed by Google', 'shutdowns', true, 12, 'SHUTDOWN', 'shutdowns_killedbygoogle', 'article', 1,
    '{"source":{"news_url":"https://raw.githubusercontent.com/codyogden/killedbygoogle/main/graveyard.json","source_tag":"产品关闭","metadata":{"catalog_id":"SD03","source_kind":"registry","category_hint":"big_tech","tags":["Google","大厂停服"]}},"fetch":{"limit":60},"filters":{},"enrich":[]}'::jsonb
  ),
  (
    'Killed by Microsoft', 'shutdowns', true, 13, 'SHUTDOWN', 'shutdowns_killedbymicrosoft', 'article', 1,
    '{"source":{"news_url":"https://raw.githubusercontent.com/fabianoriccardi/killed-by-microsoft/master/graveyard.json","source_tag":"产品关闭","metadata":{"catalog_id":"SD04","source_kind":"registry","category_hint":"big_tech","tags":["Microsoft","大厂停服"]}},"fetch":{"limit":60},"filters":{},"enrich":[]}'::jsonb
  ),
  (
    'IT之家 · 产品停服快讯', 'shutdowns', true, 20, 'SHUTDOWN', 'shutdowns_ithome', 'article', 1,
    '{"source":{"news_url":"https://www.ithome.com/rss/","source_tag":"产品关闭","metadata":{"catalog_id":"SD05","source_kind":"media","category_hint":"other","tags":["国内科技","游戏停服","消费App"]}},"fetch":{"limit":60},"filters":{},"enrich":[]}'::jsonb
  ),
  (
    '36氪 · 产品与业务关停', 'shutdowns', true, 21, 'SHUTDOWN', 'shutdowns_36kr', 'article', 1,
    '{"source":{"news_url":"https://36kr.com/feed","source_tag":"产品关闭","metadata":{"catalog_id":"SD06","source_kind":"media","category_hint":"other","tags":["国内互联网","创业公司"]}},"fetch":{"limit":60},"filters":{},"enrich":[]}'::jsonb
  ),
  (
    '少数派 · 应用与服务停服', 'shutdowns', true, 22, 'SHUTDOWN', 'shutdowns_sspai', 'article', 1,
    '{"source":{"news_url":"https://sspai.com/feed","source_tag":"产品关闭","metadata":{"catalog_id":"SD07","source_kind":"media","category_hint":"consumer_app","tags":["消费App","效率工具"]}},"fetch":{"limit":60},"filters":{},"enrich":[]}'::jsonb
  ),
  (
    'V2EX · 社区停服线索', 'shutdowns', true, 30, 'SHUTDOWN', 'shutdowns_v2ex', 'article', 1,
    '{"source":{"news_url":"https://www.v2ex.com/api/topics/latest.json","source_tag":"产品关闭","metadata":{"catalog_id":"SD08","source_kind":"community","category_hint":"dev_tool","tags":["开发者社区","国内服务"]}},"fetch":{"limit":60},"filters":{},"enrich":[]}'::jsonb
  ),
  (
    'Hacker News · Shutdown Signals', 'shutdowns', true, 31, 'SHUTDOWN', 'shutdowns_hn', 'article', 1,
    '{"source":{"news_url":"https://hn.algolia.com/api/v1/search_by_date","source_tag":"产品关闭","metadata":{"catalog_id":"SD09","source_kind":"community","category_hint":"ai_saas","tags":["全球科技","SaaS","开发者工具"]}},"fetch":{"limit":60},"filters":{},"enrich":[]}'::jsonb
  ),
  (
    'GitHub Changelog · Deprecations', 'shutdowns', true, 25, 'SHUTDOWN', 'shutdowns_github_changelog', 'article', 1,
    '{"source":{"news_url":"https://github.blog/changelog/feed/","source_tag":"产品关闭","metadata":{"catalog_id":"SD10","source_kind":"official","category_hint":"dev_tool","tags":["开发者工具","官方弃用"]}},"fetch":{"limit":60},"filters":{},"enrich":[]}'::jsonb
  ),
  (
    'The Verge · Tech & Gaming Shutdowns', 'shutdowns', true, 26, 'SHUTDOWN', 'shutdowns_theverge', 'article', 1,
    '{"source":{"news_url":"https://www.theverge.com/rss/index.xml","source_tag":"产品关闭","metadata":{"catalog_id":"SD11","source_kind":"media","category_hint":"consumer_app","tags":["消费科技","游戏","海外产品"]}},"fetch":{"limit":60},"filters":{},"enrich":[]}'::jsonb
  ),
  (
    'TechCrunch · Startup & Product Shutdowns', 'shutdowns', true, 27, 'SHUTDOWN', 'shutdowns_techcrunch', 'article', 1,
    '{"source":{"news_url":"https://techcrunch.com/feed/","source_tag":"产品关闭","metadata":{"catalog_id":"SD12","source_kind":"media","category_hint":"ai_saas","tags":["创业公司","SaaS","AI"]}},"fetch":{"limit":60},"filters":{},"enrich":[]}'::jsonb
  )
on conflict (sub_source_type) do nothing;

commit;
