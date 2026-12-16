import { useEffect, useState } from 'react'
import { Plus, RefreshCw } from 'lucide-react'
import { categories, identity, listCreators, platforms, saveCreator } from '../lib/feedCreators'
import type { Creator, CreatorDraft, Platform } from '../lib/feedCreators'
import ToggleSwitch from './ToggleSwitch'
import '../styles/creators.css'

const blank: CreatorDraft = {
  name: '', platform: 'instagram', account: '', profile_url: '', category: 'fitness', tag: '', lookback_hours: 24,
}
const time = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Shanghai',
})
const workflows = 'https://github.com/dooocs/octopus/actions/workflows/'

function resultLabel(row: Creator) {
  if (!row.last_checked_at) return '待采集'
  if (row.last_deferred) return '限流暂缓'
  if (row.last_error) return '连续失败 ' + row.consecutive_failures + ' 次'
  return row.last_post_count ? '本轮匹配 ' + row.last_post_count + ' 条' : '本轮无匹配'
}

export default function FeedCreatorsPanel() {
  const [rows, setRows] = useState<Creator[]>([])
  const [search, setSearch] = useState('')
  const [platform, setPlatform] = useState('')
  const [issues, setIssues] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [draft, setDraft] = useState<CreatorDraft | null>(null)
  const [editing, setEditing] = useState<string | null>(null)
  const available = rows.filter(row => row.enabled)
  const failed = available.filter(row => row.last_error)
  const shown = (issues ? failed : rows).filter(row => (!platform || row.platform === platform)
    && [row.name, row.account, row.tag].join(' ').toLowerCase().includes(search.trim().toLowerCase()))

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    try { await action() } catch (e) { setError(e instanceof Error ? e.message : '操作失败，请刷新重试') }
    finally { setBusy(false) }
  }

  function refresh() {
    return run(async () => setRows(await listCreators()))
  }

  useEffect(() => { void refresh() }, [])

  function open(row?: Creator) {
    setError('')
    setEditing(row?.creator_key ?? null)
    setDraft(row || blank)
  }

  function update(row: Creator) {
    setRows(current => current.some(r => r.creator_key === row.creator_key)
      ? current.map(r => r.creator_key === row.creator_key ? row : r) : [row, ...current])
  }

  function toggle(row: Creator, field: 'enabled' | 'visible', value: boolean) {
    void run(async () => update(await saveCreator(row.creator_key, { [field]: value })))
  }

  function submit(form: CreatorDraft) {
    void run(async () => {
      const fields = { name: form.name.trim(), tag: form.tag.trim(), category: form.category, lookback_hours: form.lookback_hours }
      if (!fields.name) throw new Error('请填写展示名')
      const saved = await saveCreator(editing, editing ? fields : { ...fields, platform: form.platform, ...identity(form) })
      update(saved)
      setSearch('')
      setIssues(false)
      setPlatform('')
      setDraft(null)
    })
  }

  return (
    <section className="channel-detail fc-panel" aria-label="动态博主">
      <header className="section-head">
        <div>
          <strong>{rows.length} 位博主 · {available.length} 位开启采集</strong>
          <p>采集开关下次运行生效。关闭展示后，下次发布会隐藏该博主的全部动态，保留存档。</p>
        </div>
        <div className="fc-actions">
          <button className="icon-button" aria-label="刷新" disabled={busy} onClick={refresh}><RefreshCw size={15} /></button>
          <button className="primary-button" disabled={busy || !!draft} onClick={() => open()}><Plus size={15} />添加博主</button>
        </div>
      </header>

      {draft ? (
        <form onSubmit={event => { event.preventDefault(); submit(draft) }}>
          <div className="fc-fields">
            <label className="field"><span>平台</span>
              <select disabled={!!editing} value={draft.platform} onChange={event => {
                const platform = event.target.value as Platform
                setDraft({ ...draft, platform, account: '', profile_url: '', category: platform === 'x' ? 'auto' : 'fitness' })
              }}>
                {Object.entries(platforms).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
              </select>
            </label>
            <label className="field"><span>{draft.platform === 'sina' ? '新浪原始昵称' : '账号或主页链接'}</span>
              <input required disabled={!!editing} value={draft.account} onChange={e => setDraft({ ...draft, account: e.target.value })} />
            </label>
            {draft.platform === 'sina' && <label className="field"><span>新浪主页</span>
              <input type="url" required disabled={!!editing} value={draft.profile_url}
                onChange={e => setDraft({ ...draft, profile_url: e.target.value })} />
            </label>}
            <label className="field"><span>展示名</span>
              <input required maxLength={100} value={draft.name} onChange={e => setDraft({ ...draft, name: e.target.value })} />
            </label>
            <label className="field"><span>标签</span>
              <input maxLength={60} value={draft.tag} onChange={e => setDraft({ ...draft, tag: e.target.value })} />
            </label>
            <label className="field"><span>分类</span>
              <select value={draft.category} onChange={e => setDraft({ ...draft, category: e.target.value as Creator['category'] })}>
                {Object.entries(categories).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
              </select>
            </label>
            {draft.platform !== 'x' && <label className="field"><span>首次或恢复时回看小时数</span>
              <input type="number" min="0" max="24" required value={draft.lookback_hours}
                onChange={e => setDraft({ ...draft, lookback_hours: Number(e.target.value) })} />
            </label>}
          </div>
          <div className="fc-actions">
            <small>{editing ? '账号与历史动态绑定，换号请新增。' : '保存后默认开启采集和展示。'}</small>
            <button className="secondary-button" disabled={busy} type="button" onClick={() => { setDraft(null); setError('') }}>取消</button>
            <button className="primary-button" disabled={busy} type="submit">保存</button>
          </div>
        </form>
      ) : null}
      {error && <div role="alert" className="form-error">{error}</div>}
      <div className="fc-actions fc-tools">
        <input type="search" placeholder="搜索昵称、账号或标签" aria-label="搜索博主" value={search} onChange={e => setSearch(e.target.value)} />
        <select aria-label="筛选平台" value={platform} onChange={e => setPlatform(e.target.value)}>
          <option value="">全部平台</option>
          {Object.entries(platforms).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
        <label><input type="checkbox" checked={issues} onChange={e => setIssues(e.target.checked)} /> 仅异常 ({failed.length})</label>
      </div>
      <div className="fc-list">
        <table>
          <thead><tr><th>博主 / 账号</th><th>平台 / 分类</th><th>采集</th><th>展示</th><th>最近一轮</th><th>上次成功 · 北京</th><th>操作</th></tr></thead>
          <tbody>{shown.map(row => (
            <tr key={row.creator_key}>
              <td><a href={row.profile_url} target="_blank" rel="noreferrer">{row.name} ↗</a><small>{row.account}</small></td>
              <td>{platforms[row.platform]}<small>{categories[row.category]} {row.tag}</small></td>
              <td><ToggleSwitch label={'采集 ' + row.name} checked={row.enabled} disabled={busy || !!draft} onChange={v => toggle(row, 'enabled', v)} /></td>
              <td><ToggleSwitch label={'展示 ' + row.name} checked={row.visible} disabled={busy || !!draft} onChange={v => toggle(row, 'visible', v)} /></td>
              <td>
                <span className={row.last_error ? row.last_deferred ? 'fc-deferred' : 'fc-error' : ''}>{resultLabel(row)}</span>
                {row.last_checked_at && <small>{time.format(new Date(row.last_checked_at))}</small>}
                {row.last_error && <small>{row.last_error}</small>}
              </td>
              <td>{row.last_success_at ? time.format(new Date(row.last_success_at)) : '—'}</td>
              <td><button className="ghost-button" disabled={busy || !!draft} onClick={() => open(row)}>编辑</button></td>
            </tr>
          ))}</tbody>
        </table>
        {!shown.length && !error && <p>{busy ? '读取中…' : '没有匹配的博主'}</p>}
      </div>
      <footer className="fc-actions">
        <span>匹配数按采集结果统计。X 按批次检查。</span>
        <a href={workflows + 'probe_instagram.yml'} target="_blank" rel="noreferrer">Instagram 只读测试 ↗</a>
        <a href={workflows + 'fitness_photos.yml'} target="_blank" rel="noreferrer">运动采集记录与补跑 ↗</a>
        <a href={workflows + 'feed_collect.yml'} target="_blank" rel="noreferrer">X 采集记录与补跑 ↗</a>
      </footer>
    </section>
  )
}
