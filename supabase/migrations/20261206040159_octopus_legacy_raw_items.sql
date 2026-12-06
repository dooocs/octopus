-- The former MySQL table had one row per legacy ID. Several different IDs
-- can map to the same dated URL, so retain that original data separately.
begin;
create table if not exists public.octp_legacy_raw_items (
  legacy_id text primary key,
  payload jsonb not null,
  observation_id text generated always as (md5(payload->>'url')) stored,
  constraint octp_legacy_payload_key check (
    jsonb_typeof(payload) = 'object' and payload ?& array['id','url','snapshot_date','sub_source_type']
    and payload->>'id' = legacy_id and length(payload->>'url') > 0
  )
);
create index if not exists octp_legacy_observation_idx on public.octp_legacy_raw_items
  ((payload->>'snapshot_date'), (payload->>'sub_source_type'), observation_id);
alter table public.octp_legacy_raw_items enable row level security;
revoke all on public.octp_legacy_raw_items from public, anon, authenticated, service_role;
grant select, insert, update on public.octp_legacy_raw_items to service_role;
commit;
