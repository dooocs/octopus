# Octopus Web Admin (Frozen / Legacy)

> **Status**: Frozen. Operational management for Octopus scraper configs, runs, and observations has been consolidated into [`dooocs/ahaAdmin`](https://github.com/dooocs/ahaAdmin). Do not add new UI features here; keep changes limited to breaking schema compatibility fixes until retired.

React + Vite management UI for Octopus scraper configs.

## Local Development

Copy .env.example to .env.local. Set the Supabase origin, its public API key,
and the allowed account's Supabase Auth UUID. The GitHub login name labels the
account on the sign-in screen.

```bash
npm install
npm run dev
```

## Supabase Setup

This app does not need to be installed into Supabase. It uses the existing
Supabase project over the public Data API.

Required Supabase pieces:

- GitHub Auth provider enabled.
- GitHub OAuth callback URL set to the configured Supabase origin plus `/auth/v1/callback`.
- Supabase Auth URL configuration includes the deployed Vercel domain and local
  dev URL, for example `http://localhost:5173`.
- Existing Octopus admin tables: `public.octp_item_types`,
  `public.octp_scraper_configs`, `public.octp_scrape_tasks` and `public.octp_pipelines`.
- Apply the two [observation migrations](../supabase/migrations) to read dated records through the signed-in admin session.
- RLS policies should restrict Octopus admin table reads/writes to the one
  allowed authenticated user. The client-side gate is for UX only. Use
  [`../sql/002_create_octp_scraper_admin_tables.sql`](../sql/002_create_octp_scraper_admin_tables.sql)
  as the SQL template.

## Vercel

Create a Vercel project with:

- Root Directory: `web`
- Build Command: `npm run build`
- Output Directory: `dist`
- Framework Preset: Vite

Set the same environment variables for the Vercel project, using the public
Supabase origin and the verified Auth UUID in that project.

Never use a Supabase service-role or secret key in this frontend.
