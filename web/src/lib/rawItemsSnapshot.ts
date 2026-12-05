import type { RawItemSnapshotRow } from '../types'
import { supabase } from './supabase'

export async function listObservations(requestedDate: string, signal: AbortSignal) {
  if (!supabase) throw new Error('缺少 Supabase 配置')
  let date = requestedDate
  if (!date) {
    const { data, error } = await supabase.from('octp_raw_item_observations')
      .select('snapshot_date').order('snapshot_date', { ascending: false })
      .limit(1).abortSignal(signal).maybeSingle()
    if (error) throw error
    date = data?.snapshot_date || ''
  }
  const rows: RawItemSnapshotRow[] = []
  if (!date) return { date, rows }

  let afterId = ''
  let afterSource = ''
  const limit = 100
  while (true) {
    const { data, error } = await supabase.rpc('octp_read_observations', {
      p_sources: null, p_date: date, p_since: null, p_ids: null,
      p_after_id: afterId, p_after_source: afterSource, p_limit: limit
    }).abortSignal(signal)
    if (error) throw error
    if (!Array.isArray(data)) throw new Error('读取采集记录时收到无效结果')
    const page = data as RawItemSnapshotRow[]
    rows.push(...page)
    if (page.length < limit) return { date, rows }
    const last = page[page.length - 1]
    afterId = last.id
    afterSource = last.sub_source_type
  }
}
