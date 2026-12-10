WITH provider(settings) AS (
    VALUES ('{"model":"deepseek-flash","base_url":"https://api.deepseek.com","api_key_env":"DEEPSEEK_API_KEY"}'::jsonb)
)
UPDATE public.octp_pipelines AS pipeline
SET input = jsonb_set(pipeline.input, '{llm}',
    COALESCE(NULLIF(pipeline.input->'llm', 'null'::jsonb), '{}'::jsonb) || provider.settings)
FROM provider
WHERE pipeline.kind = 'feed_digest'
  AND (pipeline.input->'llm' @> provider.settings) IS NOT TRUE;
