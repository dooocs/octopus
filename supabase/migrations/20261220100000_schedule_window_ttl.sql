-- Allow daily X windows collected at 05:00 Beijing time to be consumed by the 00:40 daily run,
-- and keep hourly/3x-daily X feed windows readable for 2 hours.
begin;
create or replace function public.octp_x_local_read(p_id uuid)
returns jsonb language sql stable security invoker set search_path='' as $$
  select coalesce(jsonb_agg(to_jsonb(w) order by end_at desc),'[]'::jsonb)
  from octp_x.windows w join octp_x.plan() p using(config_id,version)
  where w.config_id=p_id
    and end_at>=now()-(case
      when w.kind='instagram' then interval '12 hours'
      when w.kind='feed' and p.slug='x_feed_accounts' then interval '120 minutes'
      else interval '24 hours'
    end)
$$;
revoke execute on function public.octp_x_local_read(uuid) from public,anon,authenticated;
grant execute on function public.octp_x_local_read(uuid) to service_role;
notify pgrst,'reload schema';
commit;
