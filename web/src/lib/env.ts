export const SUPABASE_URL = String(import.meta.env.VITE_AHA_ALIYUN_SUPABASE_URL || '').trim()
export const SUPABASE_KEY = String(
  import.meta.env.VITE_AHA_ALIYUN_SUPABASE_PUBLISHABLE_KEY || import.meta.env.VITE_AHA_ALIYUN_SUPABASE_ANON_KEY || ''
).trim()

export const ALLOWED_GITHUB_LOGIN = String(
  import.meta.env.VITE_ALLOWED_GITHUB_LOGIN || 'walihome'
)
  .trim()
  .toLowerCase()

export const ALLOWED_SUPABASE_USER_ID = String(
  import.meta.env.VITE_AHA_ALIYUN_OCTOPUS_USER_ID || ''
).trim()

export const isSupabaseConfigured = Boolean(
  SUPABASE_URL && SUPABASE_KEY
    && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(ALLOWED_SUPABASE_USER_ID)
)
