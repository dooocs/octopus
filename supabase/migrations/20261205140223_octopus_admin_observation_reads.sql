-- Admins may read observations for the same channels visible to their logged-in
-- account under the deployed scraper config policies, including archived channels.
begin;
grant select on public.octp_raw_item_observations to authenticated;
drop policy if exists octp_read_visible_channels on public.octp_raw_item_observations;
create policy octp_read_visible_channels on public.octp_raw_item_observations
  for select to authenticated
  using (sub_source_type in (select c.sub_source_type from public.octp_scraper_configs c));
grant execute on function public.octp_read_observations(text[],date,timestamptz,text[],text,text,int) to authenticated;
commit;
