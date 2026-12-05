import { useEffect, useMemo, useState } from 'react'
import {
  AlertCircle,
  Database,
  ExternalLink,
  FileText,
  RefreshCw,
  Search,
  Tag,
  X
} from 'lucide-react'
import type { JsonValue, RawItemSnapshotRow } from '../types'
import { listObservations } from '../lib/rawItemsSnapshot'

type ItemTypeSummary = {
  itemType: string
  count: number
}

const ALL_TYPES = '__all__'

function formatDate(value?: string | null) {
  if (!value) return '-'
  const [year, month, day] = value.split('-')
  if (!year || !month || !day) return value
  return `${year}-${month}-${day}`
}

function formatTime(value?: string | null) {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '-'

  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit'
  }).format(date)
}

function previewText(value?: string | null, maxLength = 180) {
  const text = (value || '').replace(/\s+/g, ' ').trim()
  if (!text) return '无正文内容'
  if (text.length <= maxLength) return text
  return `${text.slice(0, maxLength)}...`
}

function formatJson(value: JsonValue | null | undefined) {
  if (value === undefined || value === null) return '-'
  return JSON.stringify(value, null, 2)
}

function itemMatchesQuery(row: RawItemSnapshotRow, query: string) {
  if (!query) return true
  const haystack = [
    row.id,
    row.title,
    row.url,
    row.author_id,
    row.source_type,
    row.sub_source_type,
    row.item_type,
    row.content
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase()

  return haystack.includes(query)
}

function summarizeItemTypes(rows: RawItemSnapshotRow[]) {
  const summaries = new Map<string, ItemTypeSummary>()
  for (const row of rows) {
    const itemType = row.item_type || 'unknown'
    const current = summaries.get(itemType) || { itemType, count: 0 }
    current.count += 1
    summaries.set(itemType, current)
  }

  return Array.from(summaries.values()).sort((left, right) => {
    if (right.count !== left.count) return right.count - left.count
    return left.itemType.localeCompare(right.itemType)
  })
}

export default function RawItemsSnapshotPanel() {
  const [rows, setRows] = useState<RawItemSnapshotRow[]>([])
  const [selectedItemType, setSelectedItemType] = useState(ALL_TYPES)
  const [selectedRow, setSelectedRow] = useState<RawItemSnapshotRow | null>(null)
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [requestedDate, setRequestedDate] = useState('')
  const [displayDate, setDisplayDate] = useState('')
  const [source, setSource] = useState('')
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError('')
    setRows([])
    setSelectedRow(null)
    async function load() {
      try {
        const result = await listObservations(requestedDate, controller.signal)
        if (controller.signal.aborted) return
        setRows(result.rows)
        setDisplayDate(result.date)
        setSource((current) => result.rows.some((r) => r.sub_source_type === current) ? current : '')
        setSelectedItemType((current) => result.rows.some((r) => r.item_type === current) ? current : ALL_TYPES)
      } catch (cause) {
        if (controller.signal.aborted) return
        setError(cause && typeof cause === 'object' && 'message' in cause ? String(cause.message) : String(cause))
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    }
    void load()
    return () => controller.abort()
  }, [requestedDate, refresh])

  const sources = useMemo(() => [...new Set(rows.map((row) => row.sub_source_type))].sort(), [rows])
  const sourceRows = useMemo(() => rows.filter((row) => !source || row.sub_source_type === source), [rows, source])
  const itemTypeSummaries = useMemo(() => summarizeItemTypes(sourceRows), [sourceRows])
  const normalizedQuery = query.trim().toLowerCase()

  const visibleRows = useMemo(() => {
    return sourceRows
      .filter((row) => selectedItemType === ALL_TYPES || row.item_type === selectedItemType)
      .filter((row) => itemMatchesQuery(row, normalizedQuery))
      .sort((left, right) => {
        const sourceCompare = left.sub_source_type.localeCompare(right.sub_source_type)
        if (sourceCompare !== 0) return sourceCompare
        return (right.updated_date || '').localeCompare(left.updated_date || '')
      })
  }, [normalizedQuery, sourceRows, selectedItemType])

  return (
    <section className="snapshot-panel" aria-labelledby="snapshot-title">
      <div className="section-head">
        <div>
          <h2 id="snapshot-title">采集记录</h2>
        </div>
        <button className="secondary-button" type="button" onClick={() => setRefresh((n) => n + 1)}>
          <RefreshCw size={16} aria-hidden="true" />
          <span>刷新</span>
        </button>
      </div>

      {error ? (
        <div className="notice notice-error snapshot-error">
          <AlertCircle size={18} aria-hidden="true" />
          <span>{error}</span>
        </div>
      ) : null}

      <div className="snapshot-toolbar">
        <div className="search-box snapshot-search">
          <Search size={16} aria-hidden="true" />
          <input
            value={query}
            placeholder="搜索 ID、标题、URL、作者或正文"
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
        <div className="observation-filters">
          <label className="field"><span>采集日期</span>
            <input type="date" value={requestedDate || displayDate}
              onChange={(event) => setRequestedDate(event.target.value)} />
          </label>
          <label className="field"><span id="observation-source-label">来源</span>
            <select aria-labelledby="observation-source-label" value={source}
              onChange={(event) => { setSource(event.target.value); setSelectedItemType(ALL_TYPES) }}>
              <option value="">全部来源</option>
              {sources.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </label>
        </div>
      </div>

      <div className="snapshot-layout">
        <div className="snapshot-list" aria-live="polite">
          {loading ? (
            <div className="empty-state">
              <RefreshCw className="spin" size={26} aria-hidden="true" />
              <span>加载采集记录中...</span>
            </div>
          ) : error ? null : visibleRows.length === 0 ? (
            <div className="empty-state">
              <FileText size={28} aria-hidden="true" />
              <span>{rows.length === 0 ? '当天没有采集记录。' : '没有匹配的采集记录。'}</span>
            </div>
          ) : (
            visibleRows.map((row) => (
              <button
                className="snapshot-row"
                key={JSON.stringify([row.snapshot_date, row.sub_source_type, row.id])}
                type="button"
                onClick={() => setSelectedRow(row)}
              >
                <div className="snapshot-row-icon">
                  <FileText size={18} aria-hidden="true" />
                </div>
                <div className="snapshot-row-main">
                  <div className="snapshot-row-title">
                    <strong>{row.title}</strong>
                    <span>{row.item_type || 'unknown'}</span>
                  </div>
                  <p>{previewText(row.content)}</p>
                  <div className="snapshot-row-meta">
                    <span>{row.source_type}</span>
                    <span>{row.sub_source_type}</span>
                    <span>{formatDate(row.snapshot_date)}</span>
                    {row.source_published_date ? <span>发布 {formatTime(row.source_published_date)}</span> : null}
                    <span>{formatTime(row.updated_date)}</span>
                    {row.author_id ? <span>{row.author_id}</span> : null}
                  </div>
                </div>
              </button>
            ))
          )}
        </div>

        <aside className="snapshot-rail" aria-label="采集记录分类">
          <div className="date-rail-head">
            <Tag size={16} aria-hidden="true" />
            <strong>分类</strong>
          </div>
          <div className="snapshot-type-list">
            <button
              className={`snapshot-type-item ${selectedItemType === ALL_TYPES ? 'active' : ''}`}
              type="button"
              onClick={() => setSelectedItemType(ALL_TYPES)}
            >
              <span>全部</span>
              <small>{sourceRows.length} 条</small>
            </button>
            {itemTypeSummaries.map((summary) => (
              <button
                className={`snapshot-type-item ${selectedItemType === summary.itemType ? 'active' : ''}`}
                key={summary.itemType}
                type="button"
                onClick={() => setSelectedItemType(summary.itemType)}
              >
                <span>{summary.itemType}</span>
                <small>{summary.count} 条</small>
              </button>
            ))}
          </div>
        </aside>
      </div>

      {selectedRow ? (
        <div className="modal-layer" role="presentation" onClick={() => setSelectedRow(null)}>
          <article
            className="snapshot-detail-modal"
            aria-labelledby="snapshot-detail-title"
            role="dialog"
            aria-modal="true"
            onClick={(event) => event.stopPropagation()}
          >
            <header className="modal-header">
              <div>
                <div className="eyebrow">Raw Item</div>
                <h2 id="snapshot-detail-title">{selectedRow.title}</h2>
              </div>
              <button className="icon-button" type="button" aria-label="关闭采集详情" onClick={() => setSelectedRow(null)}>
                <X size={17} aria-hidden="true" />
              </button>
            </header>

            <div className="snapshot-detail-body">
              <div className="snapshot-detail-meta">
                <span>{selectedRow.item_type}</span>
                <span>{selectedRow.source_type}</span>
                <span>{selectedRow.sub_source_type}</span>
                <span>采集日期 {formatDate(selectedRow.snapshot_date)}</span>
                <span>创建 {formatTime(selectedRow.created_date)}</span>
                <span>更新 {formatTime(selectedRow.updated_date)}</span>
                {selectedRow.source_published_date ? (
                  <span>发布 {formatTime(selectedRow.source_published_date)}</span>
                ) : null}
              </div>

              <div className="snapshot-detail-link">
                <Database size={15} aria-hidden="true" />
                <code>{selectedRow.id}</code>
              </div>

              <a className="snapshot-url" href={selectedRow.url} target="_blank" rel="noreferrer">
                <ExternalLink size={15} aria-hidden="true" />
                <span>{selectedRow.url}</span>
              </a>

              {selectedRow.author_id || selectedRow.author_url ? (
                <div className="snapshot-author">
                  <strong>{selectedRow.author_id || 'unknown author'}</strong>
                  {selectedRow.author_url ? (
                    <a href={selectedRow.author_url} target="_blank" rel="noreferrer">
                      {selectedRow.author_url}
                    </a>
                  ) : null}
                </div>
              ) : null}

              <section className="snapshot-content-block">
                <h3>正文</h3>
                <p>{selectedRow.content || '无正文内容'}</p>
              </section>

              <div className="snapshot-json-grid">
                <details open>
                  <summary>metrics</summary>
                  <pre>{formatJson(selectedRow.metrics)}</pre>
                </details>
                <details>
                  <summary>context_content</summary>
                  <pre>{formatJson(selectedRow.context_content)}</pre>
                </details>
                <details>
                  <summary>extra</summary>
                  <pre>{formatJson(selectedRow.extra)}</pre>
                </details>
                <details>
                  <summary>scrape_config_snapshot</summary>
                  <pre>{formatJson(selectedRow.scrape_config_snapshot)}</pre>
                </details>
              </div>
            </div>
          </article>
        </div>
      ) : null}
    </section>
  )
}
