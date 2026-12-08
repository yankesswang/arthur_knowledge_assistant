import { useEffect, useMemo, useState } from 'react'
import './AIWarRoom.css'
import { WarTrends, useTrends } from './TrendsSections'

// ── Types mirror horizon/briefing.py build() ──
export interface WarItem {
  id: number
  rank: number
  title: string
  url: string
  score: number | null
  image: string | null
  summary: string
  source_type: string | null
  source: string | null
  published: string | null
  background: string | null
  tags: string[]
  full_article: string | null
  category: string
  emoji: string
  must_read: boolean
}

interface Theme {
  title: string
  signal: string
  summary: string
  so_what: string
  item_ids: number[]
}

interface Synthesis {
  headline: string
  mood: { label: string; reason: string }
  takeaways: string[]
  themes: Theme[]
  players: { name: string; move: string; item_ids: number[] }[]
  try_list: { title: string; why: string; item_id: number | null }[]
  watch: string[]
  model?: string
  generated_at?: string
}

interface Metrics {
  heat: { key: string; emoji: string; count: number; avg_score: number | null; top: { id: number; title: string } | null }[]
  trends: { tag: string; today: number; avg: number; delta: number; new: boolean }[]
  sources: { name: string; count: number }[]
  volume: { date: string; selected: number }[]
  with_image: number
}

interface Briefing {
  date: string
  stats: { fetched: number; window: string; passed: number; selected: number } | null
  carried_over: number
  items: WarItem[]
  metrics: Metrics
  synthesis: Synthesis | null
}

interface Props {
  api: string
  date: string
  onRead: (item: WarItem) => void
  onOpenReport?: () => void
}

// 管線帶的分類 emoji 不上畫面，只留文字
const EMOJI_RE = /[\p{Extended_Pictographic}\uFE0F\u200D]/gu
const plain = (s: string | null | undefined) => (s || '').replace(EMOJI_RE, '').replace(/\s{2,}/g, ' ').trim()

const MOOD_TONE: Record<string, string> = { 爆發: 'hot', 活躍: 'warm', 平穩: 'calm', 清淡: 'cold' }
const SIGNAL_TONE: Record<string, string> = { 強: 'hot', 中: 'warm', 弱: 'calm' }

function Panel({ label, aside, className = '', children }: {
  label?: string; aside?: React.ReactNode; className?: string; children: React.ReactNode
}) {
  return (
    <section className={`awr-panel ${className}`}>
      <i className="awr-corner awr-corner--tl" /><i className="awr-corner awr-corner--tr" />
      <i className="awr-corner awr-corner--bl" /><i className="awr-corner awr-corner--br" />
      {label && (
        <header className="awr-panel-head">
          <span className="awr-panel-label">{label}</span>
          {aside}
        </header>
      )}
      {children}
    </section>
  )
}

// Hot-linked news images often 403 or vanish — fall back to a category tile.
// fit="contain": wide slots crop text-heavy OG cards (GitHub, AWS blog) badly,
// so show the whole image over a blurred copy of itself.
function Thumb({ item, className = '', fit = 'cover' }: {
  item: WarItem | undefined; className?: string; fit?: 'cover' | 'contain'
}) {
  const [broken, setBroken] = useState(false)
  if (!item) return <div className={`awr-thumb awr-thumb--empty ${className}`} />
  if (!item.image || broken) {
    return (
      <div className={`awr-thumb awr-thumb--empty ${className}`}>
        <span className="awr-thumb-emoji">{plain(item.category).slice(0, 1) || 'AI'}</span>
      </div>
    )
  }
  return (
    <div className={`awr-thumb awr-thumb--${fit} ${className}`}>
      {fit === 'contain' && <img className="awr-thumb-blur" src={item.image} alt="" aria-hidden="true" referrerPolicy="no-referrer" />}
      <img src={item.image} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setBroken(true)} />
    </div>
  )
}

function Score({ score }: { score: number | null }) {
  if (score == null) return null
  const tier = score >= 8.5 ? 'hot' : score >= 7 ? 'high' : 'mid'
  return <span className={`awr-score awr-score--${tier}`}>{score.toFixed(1)}</span>
}

// 一條主線：小縮圖 + 標題 + 「對你」為主句，摘要收成兩行，相關新聞只列標題
function ThemeRow({ theme, index, byId, leadId }: {
  theme: Theme; index: number; byId: Map<number, WarItem>; leadId?: number
}) {
  const items = theme.item_ids.map((id) => byId.get(id)).filter(Boolean) as WarItem[]
  // 頭條圖上面已經放大過，主線縮圖優先換一張
  const cover = items.find((it) => it.image && it.id !== leadId) ?? items.find((it) => it.image) ?? items[0]
  const tone = SIGNAL_TONE[theme.signal] ?? 'calm'
  const shown = items.slice(0, 3)
  return (
    <li className="awr-trow">
      <Thumb item={cover} className="awr-trow-thumb" fit="contain" />
      <div className="awr-trow-body">
        <div className="awr-trow-head">
          <span className="awr-trow-num">{index + 1}</span>
          <h3 className="awr-trow-title">{theme.title}</h3>
          <span className={`awr-signal awr-tone--${tone}`}>訊號{theme.signal}</span>
        </div>
        {theme.so_what && (
          <p className="awr-trow-sowhat"><span className="awr-sowhat-tag">對你</span>{theme.so_what}</p>
        )}
        <p className="awr-trow-summary">{theme.summary}</p>
        {shown.length > 0 && (
          <ul className="awr-trow-links">
            {shown.map((it) => (
              <li key={it.id}>
                <Score score={it.score} />
                <a href={it.url} target="_blank" rel="noreferrer">{it.title}</a>
              </li>
            ))}
            {items.length > shown.length && <li className="awr-muted">另有 {items.length - shown.length} 則</li>}
          </ul>
        )}
      </div>
    </li>
  )
}

function fmtTime(iso?: string) {
  if (!iso) return ''
  const d = new Date(iso)
  return `${String(d.getMonth() + 1).padStart(2, '0')}/${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

export default function AIWarRoom({ api, date, onRead, onOpenReport }: Props) {
  const [data, setData] = useState<Briefing | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [generating, setGenerating] = useState(false)
  const [genError, setGenError] = useState('')
  const trends = useTrends(api, date)

  useEffect(() => {
    if (!date) return
    let alive = true
    setLoading(true)
    setError('')
    setGenError('')
    fetch(`${api}/digest/briefing?date=${date}`)
      .then((r) => r.json().then((j) => { if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`); return j }))
      .then((d: Briefing) => { if (alive) { setData(d); setLoading(false) } })
      .catch((e) => { if (alive) { setError(String(e.message || e)); setLoading(false) } })
    return () => { alive = false }
  }, [api, date])

  const generate = () => {
    setGenerating(true)
    setGenError('')
    fetch(`${api}/digest/briefing/generate?date=${date}`, { method: 'POST' })
      .then((r) => r.json().then((j) => { if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`); return j }))
      .then((d: Briefing) => setData(d))
      .catch((e) => setGenError(String(e.message || e)))
      .finally(() => setGenerating(false))
  }

  const byId = useMemo(() => new Map((data?.items ?? []).map((it) => [it.id, it])), [data])
  const themeOf = useMemo(() => {
    const m = new Map<number, number>()
    data?.synthesis?.themes.forEach((t, i) => t.item_ids.forEach((id) => { if (!m.has(id)) m.set(id, i) }))
    return m
  }, [data])

  if (loading) {
    return <div className="awr-state"><div className="loading-spinner" style={{ margin: '0 auto 16px' }} />載入戰情室…</div>
  }
  if (error || !data) return <div className="awr-state awr-state--error">戰情室載入失敗：{error}</div>

  const s = data.synthesis
  const m = data.metrics
  const lead = data.items.find((it) => it.image) ?? data.items[0]
  const loose = data.items.filter((it) => !themeOf.has(it.id) && it.id !== lead?.id)
  const maxHeat = Math.max(1, ...m.heat.map((h) => h.count))
  const maxTrend = Math.max(1, ...m.trends.map((t) => t.today))
  const maxVol = Math.max(1, ...m.volume.map((v) => v.selected))
  const mood = s?.mood?.label ? (MOOD_TONE[s.mood.label] ?? 'calm') : 'calm'

  return (
    <div className="awr">
      {/* ── 狀態列 ── */}
      <Panel className="awr-status">
        <div className="awr-status-row">
          <span className="awr-status-title">AI 戰情室</span>
          <span className="awr-status-date">{data.date}</span>
          {s?.mood?.label && <span className={`awr-mood awr-tone--${mood}`}>{s.mood.label}</span>}
          <span className="awr-status-stats">
            精選 <b>{data.items.length}</b>
            {data.stats && <>　抓取 <b>{data.stats.fetched}</b></>}
            {data.carried_over > 0 && <>　已濾重複 <b>{data.carried_over}</b></>}
          </span>
          <span className="awr-status-spacer" />
          {s && <span className="awr-status-gen">{fmtTime(s.generated_at)} 產生</span>}
          <button className="awr-btn" onClick={generate} disabled={generating}>
            {generating ? '產生中…約 20 秒' : s ? '重新產生' : '產生戰情簡報'}
          </button>
        </div>
        {genError && <div className="awr-gen-error">{genError}</div>}
      </Panel>

      {/* ── 今日戰情 + 頭條圖 ── */}
      <div className="awr-hero">
        <Panel label="今日戰情" className="awr-hero-brief">
          {s ? (
            <>
              <h1 className="awr-headline">{s.headline}</h1>
              {s.mood?.reason && <p className="awr-mood-reason">{s.mood.reason}</p>}
              <ol className="awr-takeaways">
                {s.takeaways.map((t, i) => (
                  <li key={i}><span className="awr-take-num">{i + 1}</span><span>{t}</span></li>
                ))}
              </ol>
            </>
          ) : (
            <div className="awr-empty-brief">
              <p>這一天還沒有戰情簡報。</p>
              <p className="awr-muted">按「產生戰情簡報」會用一次 LLM 把當天 {data.items.length} 則精選串成主線、玩家動態與待辦。</p>
              <button className="awr-btn awr-btn--primary" onClick={generate} disabled={generating}>
                {generating ? '產生中…' : '產生戰情簡報'}
              </button>
            </div>
          )}
        </Panel>
        {lead && (
          <a className="awr-lead" href={lead.url} target="_blank" rel="noreferrer">
            <Thumb item={lead} className="awr-lead-media" />
            <div className="awr-lead-overlay">
              <span className="awr-lead-kicker">頭條 <Score score={lead.score} /></span>
              <h2 className="awr-lead-title">{lead.title}</h2>
              <p className="awr-lead-summary">{lead.summary}</p>
            </div>
          </a>
        )}
      </div>

      {/* ── 今日主線：條列，一條一個重點 ── */}
      {s && s.themes.length > 0 && (
        <Panel label="今日主線" aside={<span className="awr-panel-aside">{s.themes.length} 條，涵蓋 {themeOf.size}/{data.items.length} 則</span>}>
          <ol className="awr-trows">
            {s.themes.map((t, i) => <ThemeRow key={i} theme={t} index={i} byId={byId} leadId={lead?.id} />)}
          </ol>
        </Panel>
      )}

      {/* ── 行動：能做什麼、要盯什麼 ── */}
      {s && (s.try_list.length > 0 || s.watch.length > 0) && (
        <div className="awr-grid2">
          <Panel label="值得動手試">
            <ul className="awr-trylist">
              {s.try_list.map((t, i) => {
                const it = t.item_id ? byId.get(t.item_id) : undefined
                return (
                  <li key={i} className="awr-try">
                    <Thumb item={it} className="awr-try-thumb" />
                    <div>
                      {it ? (
                        <a className="awr-try-title" href={it.url} target="_blank" rel="noreferrer">{t.title}</a>
                      ) : <span className="awr-try-title">{t.title}</span>}
                      <p className="awr-try-why">{t.why}</p>
                    </div>
                  </li>
                )
              })}
              {!s.try_list.length && <li className="awr-muted">沒有可直接上手的工具</li>}
            </ul>
          </Panel>
          <Panel label="接下來要盯">
            <ul className="awr-watch">
              {s.watch.map((w, i) => <li key={i}>{w}</li>)}
              {!s.watch.length && <li className="awr-muted">尚無</li>}
            </ul>
          </Panel>
        </div>
      )}

      {/* ── 研究與影片：熱門論文前 5、alpha_note 影片筆記 ── */}
      {trends && <WarTrends t={trends} />}

      {/* ── 沒歸進主線的新聞：只列標題 ── */}
      {s && loose.length > 0 && (
        <Panel label="其他新聞" aside={<span className="awr-panel-aside">{loose.length} 則</span>}>
          <ul className="awr-loose">
            {loose.map((it) => (
              <li key={it.id}>
                <Score score={it.score} />
                <a href={it.url} target="_blank" rel="noreferrer">{it.title}</a>
                <span className="awr-loose-src">{it.source}</span>
                {it.full_article && <button className="awr-linkbtn" onClick={() => onRead(it)}>全文</button>}
              </li>
            ))}
          </ul>
        </Panel>
      )}

      {onOpenReport && (
        <button className="awr-to-report" onClick={onOpenReport}>
          看 {data.items.length} 則精選的逐篇摘要（完整報告）
        </button>
      )}

      {/* ── 次要資訊：預設收合 ── */}
      <details className="awr-more">
        <summary>玩家動態與數據</summary>
        <div className="awr-more-body">
          {s && (
            <Panel label="玩家動態">
              <ul className="awr-players">
                {s.players.map((p, i) => {
                  const it = p.item_ids.map((id) => byId.get(id)).find(Boolean)
                  return (
                    <li key={i} className="awr-player">
                      <span className="awr-player-mark">{p.name.slice(0, 1).toUpperCase()}</span>
                      <div className="awr-player-body">
                        <span className="awr-player-name">{p.name}</span>
                        {it ? (
                          <a className="awr-player-move" href={it.url} target="_blank" rel="noreferrer">{p.move}</a>
                        ) : <span className="awr-player-move">{p.move}</span>}
                      </div>
                    </li>
                  )
                })}
                {!s.players.length && <li className="awr-muted">今天沒有明顯的大廠動作</li>}
              </ul>
            </Panel>
          )}
          <div className="awr-grid3">
            <Panel label="分類熱區" aside={<span className="awr-panel-aside">面積是則數，亮度是平均分</span>}>
              <div className="awr-heat">
                {m.heat.map((h) => (
                  <div
                    key={h.key}
                    className="awr-heat-cell"
                    style={{
                      flexGrow: h.count,
                      flexBasis: `${Math.max(22, (h.count / maxHeat) * 48)}%`,
                      ['--heat' as string]: Math.min(1, Math.max(0.15, ((h.avg_score ?? 6) - 5.5) / 3.5)),
                    }}
                    title={h.top ? `最高分：${h.top.title}` : undefined}
                  >
                    <span className="awr-heat-label">{plain(h.key)}</span>
                    <span className="awr-heat-num">{h.count}<small> 則，均 {h.avg_score?.toFixed(1) ?? '-'}</small></span>
                  </div>
                ))}
              </div>
            </Panel>
            <Panel label="上升話題" aside={<span className="awr-panel-aside">今天 vs 前 7 日均</span>}>
              <ul className="awr-trends">
                {m.trends.slice(0, 8).map((t) => (
                  <li key={t.tag} className="awr-trend">
                    <span className="awr-trend-tag">{t.tag}{t.new && <em className="awr-new">NEW</em>}</span>
                    <span className="awr-trend-bar">
                      <i className="awr-trend-avg" style={{ width: `${(Math.min(t.avg, maxTrend) / maxTrend) * 100}%` }} />
                      <i className="awr-trend-today" style={{ width: `${(t.today / maxTrend) * 100}%` }} />
                    </span>
                    <span className="awr-trend-num">{t.today}<small>/{t.avg.toFixed(1)}</small></span>
                  </li>
                ))}
                {!m.trends.length && <li className="awr-muted">樣本不足</li>}
              </ul>
            </Panel>
            <Panel label="7 日精選量">
              <div className="awr-volume">
                {m.volume.map((v) => (
                  <div key={v.date} className={`awr-vol${v.date === data.date ? ' awr-vol--today' : ''}`}>
                    <span className="awr-vol-num">{v.selected || ''}</span>
                    <i style={{ height: `${(v.selected / maxVol) * 100}%` }} />
                    <span className="awr-vol-date">{v.date.slice(5)}</span>
                  </div>
                ))}
              </div>
              <div className="awr-sources">
                {m.sources.slice(0, 6).map((src) => (
                  <span key={src.name} className="awr-source-chip">{src.name}<b>{src.count}</b></span>
                ))}
              </div>
            </Panel>
          </div>
        </div>
      </details>
    </div>
  )
}
