# Octopus — Raw Observation & Ingestion Layer

Octopus writes normalized source observations directly to the consolidated Aliyun Supabase project (`spb-bp1i9c0v2h0d8a82`). `octp_raw_item_observations` stores each URL's primary `content`, structured `context_content`, and metadata per business date and channel. Downstream consumers (`dooocs/ahaIndexSync`) read observations through `octp_read_observations`.

> **2026 Operational Status**
> - **Active Scheduled Ingestion**: `deal_sources.yml` (`07:17` Beijing time via Cloudflare Scheduler) continuously collects 46+ official & community deal/benefit feeds for `ahaIndexSync`.
> - **Paused Non-Core Collectors**: `daily_sources.yml`, `feed_collect.yml`, and `fitness_photos.yml` are paused by default unless `vars.*_ENABLED == 'true'` or manually dispatched with `force=true`.
> - **Unified Operations Console**: Operational config and run management live in [`dooocs/ahaAdmin`](https://github.com/dooocs/ahaAdmin); `web/` is frozen for legacy compatibility only.

The original MySQL schema design is archived here:

- [docs/raw-items-output-schema.html](docs/raw-items-output-schema.html)

The crawler foundation refactor plan lives in:

- [docs/octopus-crawler-foundation.md](docs/octopus-crawler-foundation.md)

## Supabase storage and consumers

The collector, feed processor and admin all use the consolidated Aliyun Supabase project `spb-bp1i9c0v2h0d8a82`. The **Daily Sources** workflow collects every enabled channel with the daily schedule. Its dated run records the attempted channels, source failures and committed observation count. **Feed Collect** collects `x_feed_accounts`. Each source batch is written in one transaction. Sync selects its own subscriptions from the dated observations, prepares its daily inputs, and performs ranking and publication. Other consumers use the same observation API independently.

The source cutover migrations in `supabase/migrations` import the old Sync selectors, dated items and retained original comments and repository metadata. If a native collection updates the same URL on the same date, its previous Sync original is available in `context_content.legacy_sync_original`. The Sync repository owns `sync_daily_sources` and the projection into its scenario tables.

**采集记录** opens on the most recent visible collection date. An administrator can select a different date, filter by channel and find a URL or item ID. History follows the permissions of the channel in `octp_scraper_configs`, including archived channels. Observations with no matching channel configuration remain available to backend consumers. **Global Scrape** also maintains the older one-day preview for existing readers.

### Switching storage

1. On the consolidated project, apply [the observation migration](supabase/migrations/20261205104745_octopus_raw_observations.sql), [the admin read policy](supabase/migrations/20261205140223_octopus_admin_observation_reads.sql), [the MySQL archive](supabase/migrations/20261206040159_octopus_legacy_raw_items.sql) and [the retained collection exports](supabase/migrations/20261206041630_octopus_legacy_raw_archives.sql). The first migration preserves the stored preview as historical observations. The importer keeps every original MySQL ID and its payload in the service-only archive. When multiple IDs describe the same dated URL and channel, consumers see the latest update, with the canonical ID taking precedence on ties. The service-only export archive preserves the original JSONL bytes, row counts and SHA-256 hashes.
2. For the one-time historical copy, use a read-only MySQL account and the target Supabase credentials. Install `pip install '.[legacy-import]'` and run `python -m scripts.import_legacy_raw_items --mysql`. The legacy reader uses `OCTOPUS_RDS_HOST`, `OCTOPUS_RDS_USER`, `OCTOPUS_RDS_PASSWORD` and `OCTOPUS_RDS_DATABASE`, with optional `OCTOPUS_RDS_PORT` and `OCTOPUS_RDS_SSL_CA`. For dated JSONL archives, use `--jsonl FILE`. MySQL contains the last retained row per URL. Earlier overwritten observations require retained archives.
3. For the final copy, pause scheduled collectors and allow in-flight runs to finish. Repeat the import and check the same source with `--verify-only`. The check reports exact matches, legacy millisecond precision differences and newer observations separately. Missing rows and content differences print sample keys and return a failure. Review the counts before switching. Keep the previous deployment and a record of the cutoff time.
4. Switch Octopus to this version. Verify a collected batch in Supabase and the admin, compare the feed output and Sync’s daily subscription with their source rows, then resume the schedules. If returning to the former deployment, first account for observations and feed cursor changes since the cutoff.

## Source Adapters

The initial crawler sources were migrated from `ahaIndexSync` without moving the
Supabase pipeline, LLM processing, ranking, or public-site stages. Source logic
now lives in native `crawler/sources/*` adapters that implement `discover`,
`prune`, `enrich`, and `normalize`.

## Package Layout

- `crawler/core/`: contracts, adapter registry, runner, and validation.
- `crawler/sources/`: source-specific adapters.
- `crawler/outputs/`: output targets such as JSONL and Supabase.
- `crawler/runtime/`: managed run orchestration.
- `infra/`: external gateways, DAO access, and Supabase REST helpers.
- `scripts/`: thin CLI entry points and one-off utilities.

Current adapters:

- `github_trending`
- `github_search`
- `hackernews`
- `rss`
- `twitter_twscrape`
- `twitter_feed` (动态 tab: hourly windows of watched accounts' original posts, media archived to OSS; see `docs/feed-pipeline-design.md`)
- `ai_blog`
- `community_v2ex`
- `community_linuxdo`
- `reddit`
- `huggingface`
- `product_hunt`

## Local Run

Install dependencies:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install .
```

Run enabled Supabase scraper configs through the same runner used by the
`Global Scrape` Action:

```bash
python -m scripts.global_scrape --continue-on-error
```

Write JSONL to a file:

```bash
python -m scripts.global_scrape --continue-on-error --output outputs/global_scrape/raw_items.jsonl
```

## DAO Layer

Database writes live under `infra/dao/`. Callers should use `OctopusDao` as the
single DAO entry point instead of importing table-specific DAO classes in
business code.

Set `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` in the server environment using [.env.example](.env.example). Collection and Feed use these credentials. Sync reads the shared observations from its own trusted runtime.

```bash
python -m scripts.global_scrape --continue-on-error --write-supabase
```

## Web Admin

The React admin site lives in [`web/`](web/). It is a Vite app intended to be
deployed to Vercel with `web` as the project root directory.

It uses Supabase Auth with GitHub OAuth, matching the existing `ahaAdmin`
pattern. Configure the same consolidated Supabase project as the collector in
`VITE_AHA_ALIYUN_SUPABASE_URL`, its publishable key in
`VITE_AHA_ALIYUN_SUPABASE_PUBLISHABLE_KEY`, and the authorized administrator's
UUID in `VITE_AHA_ALIYUN_OCTOPUS_USER_ID`. See [web/.env.example](web/.env.example).

Supabase does not need a separate install step for this web app. Make sure the
GitHub Auth provider is enabled, the Auth redirect URL allow list includes the
Vercel domain and `http://localhost:5173`, and the Octopus admin tables
`octp_item_types`, `octp_scraper_configs`, and `octp_scraper_logs` remain
exposed with RLS policies that restrict reads/writes to the single allowed user.

Local development:

```bash
cd web
npm install
npm run dev
```

Build verification:

```bash
cd web
npm run build
```

The first screen groups all scraper configs by `item_type` on the left and shows
the selected rows from `octp_scraper_configs` on the right. Creating or editing
rows writes to the Supabase `octp_scraper_configs` table. Managed all-source runs
use the trusted GitHub Action described below.

## Global Scrape Action

**Global Scrape** reads enabled configs from Supabase and logs scraper executions. With `write_supabase` enabled, it commits observations and refreshes the compatibility preview for the selected date.

The collection workflows use the GitHub secrets `ALIYUN_SUPABASE_URL` and `ALIYUN_SUPABASE_SERVICE_ROLE_KEY`.

Provider secrets reused from `ahaIndexSync` where applicable:

```bash
GH_MODELS_TOKEN=
DEEPSEEK_API_KEY=
OSS_ACCESS_KEY_ID=
OSS_ACCESS_KEY_SECRET=
PRODUCTHUNT_TOKEN=
```

Manual local equivalent:

```bash
python -m scripts.global_scrape --continue-on-error --write-supabase
python -m scripts.sync_raw_items_snapshot
```

## Output Table

The final output table intentionally ignores crawler internals such as retries,
request logs, fetch status, temporary payloads, and debugging traces.

Core fields:

- `id`
- `url`
- `source_type`
- `sub_source_type`
- `item_type`
- `author_id`
- `author_url`
- `created_date`
- `updated_date`
- `source_published_date`
- `snapshot_date`
- `title`
- `metrics`
- `content`
- `context_content`
- `extra`
- `scrape_config_snapshot`

`content` is the primary text downstream consumers can index, summarize, or
vectorize by default. `context_content` is structured JSON for supporting
context such as summaries, comments, quoted posts, threads, README details,
discussion URLs, or product metadata.
