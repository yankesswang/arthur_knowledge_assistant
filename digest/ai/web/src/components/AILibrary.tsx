import { useEffect, useRef, useState } from 'react'
import { API, BackIcon, loadTheme } from './AINewsDigest'
import { obsidianLink } from './PaperNotes'
import { SaveButton, SavedProvider, useSavedStore, type SavedType } from './SavedLibrary'
import { alphaNoteUrl } from '../apps'
import LinkNotes from './LinkNotes'
import './AINewsTheme.css'

// ── AI 收藏庫（側欄獨立入口）：horizon/library.py 把每天的新聞、論文、影片、開源攤平成一個庫 ──
// 不用一天天翻：搜尋＋類型→分類兩層篩選＋時間範圍，伺服器端篩選分頁。

interface LibItem {
  id: string
  type: 'news' | 'paper' | 'video' | 'repo' | 'model'
  url: string
  title: string
  subtitle?: string
  summary: string
  date: string
  last_date: string
  days: number
  category: string
  emoji?: string
  tags?: string[]
  score?: number | null
  source?: string
  image?: string
  numbers?: string
  verdict?: string
  paper_id?: string
  note_path?: string
  note_key?: string
  must_read?: boolean
  saved: boolean
}
interface LibResp {
  total: number
  items: LibItem[]
  types: { key: string; label: string; count: number }[]
  categories: { key: string; count: number }[]
  range: { first: string | null; last: string | null; all: number }
}

const TYPE_LABEL: Record<LibItem['type'], string> = { news: '新聞', paper: '論文', video: '影片筆記', repo: '開源專案', model: '模型' }
const SPANS = [
  { key: '', label: '全部時間' },
  { key: '7', label: '近 7 天' },
  { key: '30', label: '近 30 天' },
  { key: '90', label: '近 90 天' },
]
const PAGE = 40

function sinceOf(days: string): string {
  if (!days) return ''
  const d = new Date()
  d.setDate(d.getDate() - Number(days))
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function scoreText(it: LibItem): string | null {
  if (it.score == null) return null
  if (it.type === 'news') return it.score.toFixed(1)
  if (it.type === 'paper') return `▲ ${it.score}`
  if (it.type === 'repo') return `★ ${it.score.toLocaleString()}`
  if (it.type === 'model') return `♥ ${it.score.toLocaleString()}`
  return null
}

function Card({ it }: { it: LibItem }) {
  const href = it.type === 'video' && it.note_key ? alphaNoteUrl(it.note_key) : it.url
  const score = scoreText(it)
  return (
    <li className="ain-sv-card ain-lib-card">
      {it.image && it.type === 'video' && (
        <a className="ain-lib-thumb" href={href} target="_blank" rel="noreferrer">
          <img src={it.image} alt="" loading="lazy" referrerPolicy="no-referrer" />
        </a>
      )}
      <div className="ain-lib-body">
        <div className="ain-sv-meta">
          <span className="ain-sv-type">{TYPE_LABEL[it.type]}</span>
          {it.verdict && <span className="ain-sv-verdict">{it.verdict}</span>}
          <span>{it.emoji ? `${it.emoji} ` : ''}{it.category}</span>
          {score && <span className="ain-lib-score">{score}</span>}
          <span>{it.last_date}{it.days > 1 ? `（${it.days} 天上榜）` : ''}</span>
          {it.source && it.source !== it.category && <span>{it.source}</span>}
        </div>
        <a className="ain-sv-title" href={href} target="_blank" rel="noreferrer">{it.title}</a>
        {it.subtitle && it.subtitle !== it.title && <p className="ain-lib-sub">{it.subtitle}</p>}
        {it.summary && <p className="ain-sv-line ain-lib-summary">{it.summary}</p>}
        {it.numbers && <p className="ain-sv-num">{it.numbers}</p>}
        {it.tags && it.tags.length > 0 && (
          <div className="ain-sv-tags">{it.tags.slice(0, 5).map((t) => <span key={t}>{t}</span>)}</div>
        )}
        <div className="ain-tr-actions">
          {it.note_path && <a className="ain-tr-obsidian" href={obsidianLink(it.note_path)}>在 Obsidian 開啟筆記</a>}
          {it.type === 'video' && it.note_key && <a href={it.url} target="_blank" rel="noreferrer">原始影片</a>}
          {it.type === 'paper' && it.paper_id && <a href={`https://arxiv.org/abs/${it.paper_id}`} target="_blank" rel="noreferrer">arXiv</a>}
          <SaveButton payload={{
            type: it.type as SavedType, title: it.title, url: it.url, summary: it.summary.slice(0, 400),
            source: it.source || it.category, digest_date: it.last_date, paper_id: it.paper_id,
            numbers: it.numbers, verdict: it.verdict, note_path: it.note_path,
            thumbnail: it.type === 'video' ? it.image : undefined, image: it.type === 'news' ? it.image : undefined,
          }} />
        </div>
      </div>
    </li>
  )
}

export default function AILibrary({ onClose }: { onClose: () => void }) {
  const savedStore = useSavedStore(API)
  const [theme] = useState(loadTheme)
  const [q, setQ] = useState('')
  const [debQ, setDebQ] = useState('')
  const [type, setType] = useState('')
  const [category, setCategory] = useState('')
  const [span, setSpan] = useState('')
  const [sort, setSort] = useState<'date' | 'score'>('date')
  const [savedOnly, setSavedOnly] = useState(false)
  const [data, setData] = useState<LibResp | null>(null)
  const [items, setItems] = useState<LibItem[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const scrollRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const t = setTimeout(() => setDebQ(q.trim()), 250)
    return () => clearTimeout(t)
  }, [q])

  const fetchPage = (offset: number) => {
    const p = new URLSearchParams({ offset: String(offset), limit: String(PAGE), sort })
    if (type) p.set('type', type)
    if (category) p.set('category', category)
    if (debQ) p.set('q', debQ)
    if (span) p.set('since', sinceOf(span))
    if (savedOnly) p.set('saved', '1')
    return fetch(`${API}/library?${p}`).then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      return r.json() as Promise<LibResp>
    })
  }

  // 篩選一變就從第一頁重抓
  useEffect(() => {
    let alive = true
    setLoading(true)
    setError(null)
    fetchPage(0)
      .then((d) => {
        if (!alive) return
        setData(d)
        setItems(d.items)
        scrollRef.current?.scrollTo({ top: 0 })
      })
      .catch(() => { if (alive) setError('讀不到收藏庫：AI 新聞 API（:1700）沒回應') })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [type, category, debQ, span, sort, savedOnly])

  const more = () => {
    setLoading(true)
    fetchPage(items.length)
      .then((d) => setItems((cur) => [...cur, ...d.items]))
      .catch(() => setError('載入更多失敗'))
      .finally(() => setLoading(false))
  }

  const pickType = (t: string) => { setType(t); setCategory('') }
  const chip = (on: boolean) => (on ? 'is-on' : undefined)

  return (
    <SavedProvider value={savedStore}>
      <div className="frame-wrapper ain-wrapper" data-theme={theme}>
        <div className="frame-topbar ain-topbar">
          <button className="frame-back" onClick={onClose}>
            <BackIcon />
            <span>返回</span>
          </button>
          <div className="ain-masthead">
            <span className="ain-wordmark">AI 收藏庫</span>
          </div>
        </div>

        <div className="ain-scroll" ref={scrollRef}>
          <div className="ain-rep ain-sv">
            <header className="ain-rep-head">
              <h1 className="ain-rep-date">AI 收藏庫 <span>{data ? `${data.range.all.toLocaleString()} 則` : ''}</span></h1>
              <p className="ain-sv-intro">
                每天日報出現過的新聞、論文、影片筆記、開源專案都在這裡（{data?.range.first ?? '…'} 起），同一篇只列一次。
                按「收藏」的會另外進收藏清單並同步到 Obsidian。
              </p>
            </header>

            <LinkNotes api={API} compact />

            <div className="ain-sv-filters">
              <input
                className="ain-sv-search"
                placeholder="搜尋標題、摘要、標籤、來源（空白分隔多個關鍵字）"
                value={q}
                onChange={(e) => setQ(e.target.value)}
                aria-label="搜尋收藏庫"
              />
            </div>

            {/* 兩層篩選：類型 → 分類（同完整報告的篩選列） */}
            <nav className="ain-rep-toc ain-lib-toc" aria-label="類型篩選">
              <ol>
                <li><button className={chip(!type)} aria-pressed={!type} onClick={() => pickType('')}>
                  全部<span>{data ? data.types.reduce((a, t) => a + t.count, 0) : ''}</span>
                </button></li>
                {data?.types.filter((t) => t.count > 0 || t.key === type).map((t) => (
                  <li key={t.key}><button className={chip(type === t.key)} aria-pressed={type === t.key} onClick={() => pickType(t.key)}>
                    {t.label}<span>{t.count}</span>
                  </button></li>
                ))}
              </ol>
              {type && data && data.categories.length > 1 && (
                <ol className="ain-rep-toc-sub" aria-label="分類">
                  <li><button className={chip(!category)} aria-pressed={!category} onClick={() => setCategory('')}>全部分類</button></li>
                  {data.categories.map((c) => (
                    <li key={c.key}><button className={chip(category === c.key)} aria-pressed={category === c.key} onClick={() => setCategory(c.key)}>
                      {c.key}<span>{c.count}</span>
                    </button></li>
                  ))}
                </ol>
              )}
            </nav>

            <div className="ain-lib-bar">
              <div className="ain-lib-seg" role="group" aria-label="時間範圍">
                {SPANS.map((s) => (
                  <button key={s.key} className={chip(span === s.key)} aria-pressed={span === s.key} onClick={() => setSpan(s.key)}>{s.label}</button>
                ))}
              </div>
              <div className="ain-lib-seg" role="group" aria-label="排序">
                <button className={chip(sort === 'date')} aria-pressed={sort === 'date'} onClick={() => setSort('date')}>最新</button>
                <button className={chip(sort === 'score')} aria-pressed={sort === 'score'} onClick={() => setSort('score')}>高分／熱門</button>
              </div>
              <button className={`ain-lib-saved${savedOnly ? ' is-on' : ''}`} aria-pressed={savedOnly} onClick={() => setSavedOnly((v) => !v)}>
                只看我收藏的{savedStore.items.length > 0 && <span>{savedStore.items.length}</span>}
              </button>
            </div>

            {error ? (
              <div className="ain-state ain-error">{error}</div>
            ) : !data ? (
              <div className="ain-state"><div className="loading-spinner" style={{ margin: '0 auto 16px' }} />載入收藏庫…</div>
            ) : items.length === 0 ? (
              <div className="ain-state">{savedOnly ? '還沒有收藏符合這些條件的內容。' : '沒有符合條件的內容，換個關鍵字或放寬時間試試。'}</div>
            ) : (
              <>
                <p className="ain-lib-count">共 {data.total.toLocaleString()} 則{loading ? '・更新中…' : ''}</p>
                <ul className="ain-sv-list">{items.map((it) => <Card key={it.id} it={it} />)}</ul>
                {items.length < data.total && (
                  <button className="ain-lib-more" onClick={more} disabled={loading}>
                    {loading ? '載入中…' : `再載入 ${Math.min(PAGE, data.total - items.length)} 則（還有 ${data.total - items.length}）`}
                  </button>
                )}
              </>
            )}
          </div>
        </div>
      </div>
    </SavedProvider>
  )
}
