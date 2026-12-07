-- Ensure production octp_scrape_tasks allows stage='prune' (renamed from 'select').
-- Idempotent standalone migration corresponding to sql/006_create_octp_scrape_runtime_tables.sql.

alter table public.octp_scrape_tasks
  drop constraint if exists octp_scrape_tasks_stage_check;

update public.octp_scrape_tasks
set stage = 'prune'
where stage = 'select';

alter table public.octp_scrape_tasks
  add constraint octp_scrape_tasks_stage_check
  check (stage in (
    'validate_config',
    'discover',
    'prune',
    'enrich',
    'normalize',
    'validate_output',
    'sink',
    'done'
  ));
