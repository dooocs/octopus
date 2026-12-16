import { supabase } from './supabase'

export const platforms = { instagram: 'Instagram', x: 'X', sina: '新浪', naver: 'Naver', ameba: 'Ameba' }
export const categories = { auto: '自动识别', ai: 'AI', opc: 'OPC / 独立开发', fitness: '健身', other: '其他' }
export type Platform = keyof typeof platforms

export type CreatorDraft = {
  platform: Platform
  account: string
  profile_url: string
  name: string
  tag: string
  category: keyof typeof categories
  lookback_hours: number
}

export type Creator = CreatorDraft & {
  creator_key: string
  enabled: boolean
  visible: boolean
  last_checked_at: string | null
  last_success_at: string | null
  last_post_count: number | null
  last_error: string | null
  last_deferred: boolean
  consecutive_failures: number
}

export function identity(draft: CreatorDraft) {
  let account = draft.account.trim()
  if (draft.platform === 'sina') {
    const profile_url = draft.profile_url.trim().replace(/\/$/, '')
    if (!account || !/^https:\/\/www\.sina\.cn\/media\/\d{1,20}$/.test(profile_url)) {
      throw new Error('请填写新浪原始昵称和 https://www.sina.cn/media/数字 格式的主页')
    }
    return { account, profile_url }
  }
  const formats = {
    instagram: { base: 'https://www.instagram.com/', pattern: /^[a-z0-9_.]{1,30}$/ },
    x: { base: 'https://x.com/', pattern: /^[a-zA-Z0-9_]{1,15}$/ },
    naver: { base: 'https://blog.naver.com/', pattern: /^[a-zA-Z0-9_-]{1,80}$/ },
    ameba: { base: 'https://ameblo.jp/', pattern: /^[a-zA-Z0-9_-]{1,80}$/ },
  }
  const { base, pattern } = formats[draft.platform]
  if (account.startsWith(base)) account = account.slice(base.length).split(/[?#]/)[0].replace(/\/$/, '')
  account = account.replace(/^@/, '')
  if (draft.platform === 'instagram') account = account.toLowerCase()
  if (!pattern.test(account) || account === '.' || account === '..') {
    throw new Error('请填写账号或完整的 ' + base + ' 主页链接')
  }
  const slash = draft.platform === 'instagram' || draft.platform === 'ameba'
  return { account, profile_url: base + account + (slash ? '/' : '') }
}

const table = 'octp_feed_creators'

export async function listCreators() {
  if (!supabase) throw new Error('数据库未配置')
  const rows: Creator[] = []
  for (;;) {
    const { data, error } = await supabase.from(table).select('*')
      .order('creator_key').range(rows.length, rows.length + 199)
    if (error) throw new Error('读取博主失败，请核对迁移和管理权限。' + error.message)
    rows.push(...data)
    if (data.length < 200) return rows
  }
}

type Changes = Partial<CreatorDraft & Pick<Creator, 'visible' | 'enabled'>>

export async function saveCreator(key: string | null, changes: Changes): Promise<Creator> {
  if (!supabase) throw new Error('数据库未配置')
  const query = key ? supabase.from(table).update(changes).eq('creator_key', key)
    : supabase.from(table).insert(changes)
  const { data, error } = await query.select('*').single()
  if (error) throw new Error(error.code === '23505' ? '账号或主页已存在，请搜索后编辑原记录。' : error.message)
  return data
}
