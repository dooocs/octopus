import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

function isPublicKey(key: string): boolean {
  if (/^sb_publishable_[A-Za-z0-9_-]+$/.test(key)) return true
  const pieces = key.split('.')
  if (pieces.length !== 3 || pieces.some(piece => !/^[A-Za-z0-9_-]+$/.test(piece))) return false
  try {
    const decode = (piece: string) => JSON.parse(atob(piece.replace(/-/g, '+').replace(/_/g, '/')))
    const [header, payload] = pieces.slice(0, 2).map(decode)
    return header?.alg === 'HS256' && header?.typ === 'JWT' && payload?.role === 'anon'
  } catch {
    return false
  }
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', 'VITE_')
  const url = env.VITE_AHA_ALIYUN_SUPABASE_URL?.trim().replace(/\/+$/, '')
  if (url && url !== 'https://spb-bp1i9c0v2h0d8a82.supabase.opentrust.net') {
    throw new Error('VITE_AHA_ALIYUN_SUPABASE_URL must point to the consolidated Octopus Supabase project.')
  }
  const keys = [env.VITE_AHA_ALIYUN_SUPABASE_PUBLISHABLE_KEY, env.VITE_AHA_ALIYUN_SUPABASE_ANON_KEY]
    .map(key => key?.trim() || '').filter(Boolean)
  if (keys.some(key => !isPublicKey(key))) {
    throw new Error('Set a publishable or legacy anon Supabase key for the Octopus frontend.')
  }
  return { plugins: [react()], build: { sourcemap: true } }
})
