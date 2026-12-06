-- Preserve retained source exports, including earlier revisions of the same dated URL.
begin;
create table if not exists public.octp_legacy_raw_archives (
  artifact_id bigint primary key,
  run_id bigint not null,
  name text not null,
  row_count integer not null check (row_count >= 0),
  sha256 text not null,
  jsonl text not null,
  check (sha256 = encode(sha256(convert_to(jsonl, 'UTF8')), 'hex'))
);
alter table public.octp_legacy_raw_archives enable row level security;
revoke all on public.octp_legacy_raw_archives from public, anon, authenticated, service_role;
grant select, insert on public.octp_legacy_raw_archives to service_role;
commit;
