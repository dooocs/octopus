# Octopus Agent Guide

This file applies to the `octopus` repository only. The parent
`amazing-sync` directory contains multiple independent repositories, so always
run git and verification commands from this repo root unless the task
explicitly says otherwise.

## Project Shape

- `crawler/core/`: shared contracts, adapter registry, runner, and validation.
- `crawler/sources/`: source-specific adapter implementations. Keep
  source-specific request, parsing, enrichment, selection, and normalization
  logic here.
- `crawler/outputs/`: output targets such as JSONL and Supabase.
- `crawler/runtime/`: managed scrape orchestration and output selection.
- `infra/dao/`: Supabase observation access. Use `OctopusDao` as the business-code
  entry point instead of importing table-specific DAO classes directly.
- `infra/supabase.py`: Supabase access for Octopus admin config and log tables.
- `scripts/global_scrape.py`: thin CLI wrapper for the managed runtime.
- `supabase/migrations/`: Supabase observation storage and access policies.
- `sql/`: existing Octopus admin tables and historical schemas.
- `web/`: React + Vite admin UI for scraper config and run management.
- `tests/`: Python unit tests for models, DAO mapping, scripts, and Supabase
  helpers.

## Core Contracts

- Managed crawls write the raw item contract to `octp_raw_item_observations`.
  Consumers read it through `octp_read_observations`.
- `content` is the primary text field for downstream indexing, summarization,
  and vectorization.
- `context_content` is structured JSON for supporting context such as comments,
  README details, discussion URLs, product metadata, quoted posts, or thread
  summaries.
- Crawler internals such as retries, request logs, temporary payloads, and
  debug traces should not be added to observations. Put orchestration or
  observability state in separate run/task/log tables.
- Managed scraper configuration is read from Supabase
  `octp_scraper_configs`; do not add committed production config files unless
  the task specifically asks for them.

## Python Commands

Use Python 3.12 or newer.

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install .
```

Run the managed scrape path without raw observation writes:

```bash
python -m scripts.global_scrape --continue-on-error
```

Run it with Supabase observation writes:

```bash
python -m scripts.global_scrape --continue-on-error --write-supabase
```

Run verification:

```bash
python -m compileall crawler infra processing scripts tests
python -m unittest discover tests
```

## Web Commands

The admin UI is under `web/`.

```bash
cd web
npm install
npm run dev
```

Build/type-check verification:

```bash
cd web
npm run build
```

## Environment And Secrets

- Use `.env.example` and `web/.env.example` as templates.
- Never commit real API keys, Supabase service-role keys, RDS credentials,
  provider tokens, OSS credentials, or OAuth secrets.
- Backend and Actions code may use `SUPABASE_SERVICE_ROLE_KEY`. Only the
  historical importer uses a read-only legacy database account.
- Frontend code under `web/` must only use publishable Supabase values. Never
  expose service-role or secret keys through Vite environment variables.
- Optional provider secrets include `GH_MODELS_TOKEN`, `DEEPSEEK_API_KEY`,
  `OSS_ACCESS_KEY_ID`, `OSS_ACCESS_KEY_SECRET`, `TWITTERAPI_IO_KEY`, and
  `PRODUCTHUNT_TOKEN`.

## Implementation Preferences

- Keep scraper changes idempotent where possible. Repeated runs for the same
  `snapshot_date` should not create duplicate logical items.
- Preserve the adapter registry pattern in `crawler/core/registry.py` when adding or
  renaming source adapters.
- Keep SQL migrations, Python models, DAO mappings, Supabase helpers, and web
  TypeScript types aligned when changing table or payload shapes.
- Prefer narrow, source-specific tests for scraper changes and broader model or
  DAO tests when changing shared output contracts.
- Match the admin UI's operational style: compact controls, clear status, and
  direct table-management workflows.

## Git Workflow

- Check `git status -sb` before editing. If the worktree contains unrelated
  user changes, keep them out of your branch and staging area.
- For GitHub-facing requests such as PRs, issues, checks, workflow runs, and
  repository metadata, use the local `gh` CLI by default.
- Use `codex/<description>` branch names for Codex-created work unless the user
  asks for another name.
- Stage explicit files when the worktree is mixed.
- Before opening a PR, run the narrowest meaningful verification command and
  report any command that could not run.
