import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { gsap, useGSAP, ScrollTrigger, EASE, DUR, STAGGER } from '../anim'
import AIWarRoom from './AIWarRoom'
import { ReportTrends, trendGroups, useTrends, type FilterGroup, type Shows } from './TrendsSections'
import WeeklyReport from './WeeklyReport'
import LinkedInPosts from './LinkedInPosts'
import LinkNotes from './LinkNotes'
import { SaveButton, SavedLibrary, SavedProvider, useSavedStore } from './SavedLibrary'
// 統一視覺層要排在 index.css 與 AIWarRoom.css 之後載入
import './AINewsTheme.css'

// ── Types mirror digest_reader.py output ──
interface DigestItem {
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
  figures?: Figure[]
}

// figures.py 從文章正文抓的重點圖（架構圖、圖表、截圖），不是封面
interface Figure {
  src: string
  w: number
  h: number
  caption: string
  explain?: string  // gpt-5.4-mini 看圖寫的繁中解說
}

interface DigestCategory {
  key: string
  emoji: string
  label: string
  items: DigestItem[]
}

interface DigestStats {
  fetched: number
  window: string
  passed: number
  selected: number
}

interface Digest {
  date: string | null
  headline: string
  stats: DigestStats | null
  total: number
  deduped: boolean
  carried_over: number
  categories: DigestCategory[]
  // present only for range responses
  range?: boolean
  start?: string
  end?: string
  days?: number
}

interface DateRange { start: string; end: string }
type Scope = 'report' | 'warroom' | 'weekly' | 'linkedin' | 'saved' | 'notes' | 'curated' | 'all'

// "All fetched" view (scope=all)
interface AllItem {
  title: string
  url: string
  score: number | null
  summary: string
  source: string | null
  source_type: string | null
  published: string | null
  tags: string[]
  emoji: string
  category: string
  selected: boolean
}
interface AllData {
  date: string
  source: 'json' | 'markdown'
  counts: { fetched: number | null; analyzed: number | null; selected: number | null }
  items: AllItem[]
  partial?: boolean
}

// The AI-news data API lives on the server's :1700 (HORIZON_API_PORT). On bare
// local dev (:9000) the browser can reach it directly. Behind the gateway —
// local :8080 OR a remote Cloudflare tunnel — the browser is NOT on the server,
// so 127.0.0.1:1700 would point at the viewer's own machine and fail. There we
// go same-origin through the gateway, which proxies /__ai-news → :1700.
const behindGateway =
  window.location.port === '8080' ||
  (!window.location.hostname.includes('localhost') &&
    !window.location.hostname.includes('127.0.0.1'))
// 獨立版：VITE_HORIZON_API 可直接指定 API 位址（例如 http://192.168.1.10:1700/api）；
// 沒設時，非 localhost 一律走同源 /__ai-news/api（vite dev/preview 會代理到 :1700）。
const envApi = (import.meta.env.VITE_HORIZON_API as string | undefined)?.replace(/\/$/, '')
export const API = envApi
  ? envApi
  : behindGateway
    ? `${window.location.origin}/__ai-news/api`
    : 'http://127.0.0.1:1700/api'
const MUST_READ_KEY = '🔥 今日必追'

// 深層連結：#news/linkedin[/YYYY-MM-DD[/第幾篇]]，推播的 LinkedIn 連結直接開到那天那篇
function parseDeepLink(): { scope?: 'linkedin'; date?: string; post?: number } {
  const m = window.location.hash.match(/^#news\/linkedin(?:\/(\d{4}-\d{2}-\d{2}))?(?:\/(\d+))?/)
  if (!m) return {}
  return { scope: 'linkedin', date: m[1], post: m[2] ? Math.max(0, Number(m[2]) - 1) : undefined }
}

// 淺色／深色：預設淺色，選擇記在瀏覽器（讀寫失敗就用預設，不擋畫面）
export type Theme = 'light' | 'dark'
const THEME_KEY = 'ain-theme'
export function loadTheme(): Theme {
  try { return localStorage.getItem(THEME_KEY) === 'dark' ? 'dark' : 'light' } catch { return 'light' }
}
// 閱讀器 portal 到 <body>，不在 .ain-wrapper 底下，靠 context 拿主題
const ThemeCtx = createContext<Theme>('light')

export function BackIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 14 14" fill="none">
      <path d="M9 2L4 7l5 5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

function ExtLinkIcon() {
  return (
    <svg width="11" height="11" viewBox="0 0 12 12" fill="none" aria-hidden="true">
      <path d="M4.5 2h5.5v5.5M10 2L4 8" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M8 10H2V4" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

function formatDate(d: string): { weekday: string; long: string } {
  const dt = new Date(`${d}T00:00:00`)
  return {
    weekday: dt.toLocaleDateString('zh-TW', { weekday: 'long' }),
    long: dt.toLocaleDateString('zh-TW', { year: 'numeric', month: 'long', day: 'numeric' }),
  }
}

function scoreTier(score: number | null): string {
  if (score == null) return 'none'
  if (score >= 8.5) return 'hot'
  if (score >= 7) return 'high'
  if (score >= 5.5) return 'mid'
  return 'low'
}

// 分類標籤與標題由管線帶 emoji（🔥 今日必追、🤖 Agent…），畫面上一律拿掉，
// 只留文字；分類本身的位置與標題已經足夠辨識。
const EMOJI_RE = /[\p{Extended_Pictographic}\uFE0F\u200D]/gu
function plain(s: string | null | undefined): string {
  return (s || '').replace(EMOJI_RE, '').replace(/\s{2,}/g, ' ').trim()
}

// published 可能是「Oct 1, 16:18 · [社群討論](https://news.ycombinator…)」：
// 拆成時間與討論串連結，不讓 markdown 原文漏到畫面上。
function parsePublished(p: string | null): { time: string; discuss: string | null } {
  if (!p) return { time: '', discuss: null }
  const m = p.match(/\[[^\]]*\]\((https?:[^)]+)\)/)
  const time = p.replace(/\s*·?\s*\[[^\]]*\]\([^)]*\)/g, '').trim()
  return { time, discuss: m ? m[1] : null }
}

// withLinks：外層不是 <a> 時才渲染討論串連結（卡片本身就是連結，不能巢狀）
function SourceMeta({ item, withLinks = false }: { item: DigestItem; withLinks?: boolean }) {
  const { time, discuss } = parsePublished(item.published)
  return (
    <span className="ain-meta">
      {item.source && <span className="ain-source">{item.source}</span>}
      {time && <span className="ain-time">{time}</span>}
      {withLinks && discuss && (
        <a className="ain-discuss" href={discuss} target="_blank" rel="noreferrer">HN 討論</a>
      )}
    </span>
  )
}

function ScoreBadge({ score }: { score: number | null }) {
  if (score == null) return null
  return <span className={`ain-score ain-score--${scoreTier(score)}`}>{score.toFixed(1)}</span>
}

function Tags({ tags, max = 4 }: { tags: string[]; max?: number }) {
  if (!tags.length) return null
  return (
    <div className="ain-tags">
      {tags.slice(0, max).map((t) => (
        <span key={t} className="ain-tag">{t}</span>
      ))}
    </div>
  )
}

// Full-screen reader view for the Traditional-Chinese translation — a clean,
// centered single-column article layout (the original article design, in
// Chinese) rather than a cramped inline box. Portaled to <body> so the card's
// overflow / transform never clips it.
function ReaderModal({ item, onClose }: { item: DigestItem; onClose: () => void }) {
  const theme = useContext(ThemeCtx)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    document.addEventListener('keydown', onKey)
    const prevOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', onKey)
      document.body.style.overflow = prevOverflow
    }
  }, [onClose])

  const paras = (item.full_article || '')
    .split(/\n{2,}|\n/)
    .map((p) => p.trim())
    .filter(Boolean)

  return createPortal(
    <div className="ain-reader-backdrop" data-theme={theme} onClick={onClose}>
      <article className="ain-reader" onClick={(e) => e.stopPropagation()}>
        <button className="ain-reader-close" onClick={onClose} aria-label="關閉">✕</button>
        <div className="ain-reader-inner">
          <div className="ain-reader-kicker">
            {item.source && <span className="ain-reader-source">{item.source}</span>}
            <ScoreBadge score={item.score} />
          </div>
          <h1 className="ain-reader-title">{item.title}</h1>
          <div className="ain-reader-meta">
            {item.published && <span>{item.published}</span>}
            {item.source_type && <span>· {item.source_type}</span>}
            <a className="ain-reader-origin" href={item.url} target="_blank" rel="noreferrer">
              看英文原文 <ExtLinkIcon />
            </a>
          </div>
          <div className="ain-reader-body">
            {paras.map((p, i) => {
              const bullet = /^[-•*]\s+/.test(p)
              return bullet
                ? <p key={i} className="ain-reader-li">{p.replace(/^[-•*]\s+/, '')}</p>
                : <p key={i}>{p}</p>
            })}
          </div>
          <div className="ain-reader-footer">
            <span className="ain-reader-note">本文由原文機器翻譯為繁體中文，僅供快速閱讀參考。</span>
          </div>
        </div>
      </article>
    </div>,
    document.body,
  )
}

// Trigger button shown under a card; opens the reader view.
function FullArticle({ item }: { item: DigestItem }) {
  const [open, setOpen] = useState(false)
  if (!item.full_article) return null
  return (
    <div className="ain-full">
      <button className="ain-full-toggle" onClick={() => setOpen(true)}>
        閱讀繁中全文
      </button>
      {open && <ReaderModal item={item} onClose={() => setOpen(false)} />}
    </div>
  )
}

// Big lead story — the day's #1 must-read.
function LeadCard({ item }: { item: DigestItem }) {
  return (
    <div className="ain-lead-wrap">
      <a className="ain-lead" href={item.url} target="_blank" rel="noreferrer">
        {item.image && (
          <div className="ain-lead-media" style={{ backgroundImage: `url(${item.image})` }} />
        )}
        <div className="ain-lead-body">
          <div className="ain-lead-kicker">
            <span className="ain-breaking">頭條</span>
            <ScoreBadge score={item.score} />
          </div>
          <h2 className="ain-lead-title">
            {item.title}
            <span className="ain-ext"><ExtLinkIcon /></span>
          </h2>
          <p className="ain-lead-summary">{cleanText(item.summary)}</p>
          <SourceMeta item={item} />
          <Tags tags={item.tags} max={6} />
        </div>
      </a>
      <FullArticle item={item} />
    </div>
  )
}

// Compact ranked row — used for the rest of the must-read rail.
function RankRow({ item }: { item: DigestItem }) {
  return (
    <a className="ain-rank-row" href={item.url} target="_blank" rel="noreferrer">
      <span className="ain-rank-num">{item.rank}</span>
      <div className="ain-rank-body">
        <div className="ain-rank-title">
          {item.title}
          <span className="ain-ext"><ExtLinkIcon /></span>
        </div>
        <SourceMeta item={item} />
      </div>
      <ScoreBadge score={item.score} />
    </a>
  )
}

// Standard story card for category sections.
function StoryCard({ item }: { item: DigestItem }) {
  return (
    <div className="ain-card-wrap">
      <a className="ain-card" href={item.url} target="_blank" rel="noreferrer">
        {item.image && (
          <div className="ain-card-media" style={{ backgroundImage: `url(${item.image})` }} />
        )}
        <div className="ain-card-body">
          <div className="ain-card-head">
            <ScoreBadge score={item.score} />
            <SourceMeta item={item} />
          </div>
          <h3 className="ain-card-title">
            {item.title}
            <span className="ain-ext"><ExtLinkIcon /></span>
          </h3>
          <p className="ain-card-summary">{cleanText(item.summary)}</p>
          <Tags tags={item.tags} />
        </div>
      </a>
      <FullArticle item={item} />
    </div>
  )
}

// Render a line of lightweight markdown from the pipeline (**bold**, *italic*)
// so the day's blurb shows formatted text instead of literal asterisks.
function InlineMd({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*|\*[^*]+\*)/g).filter(Boolean)
  return (
    <>
      {parts.map((p, i) => {
        if (p.startsWith('**') && p.endsWith('**')) return <strong key={i}>{p.slice(2, -2)}</strong>
        if (p.startsWith('*') && p.endsWith('*')) return <em key={i}>{p.slice(1, -1)}</em>
        return <span key={i}>{p}</span>
      })}
    </>
  )
}

// 完整報告條列的重點標粗：片語來自 highlights.py（_highlights.json），都是摘要裡逐字出現的子字串
function Marked({ text, marks }: { text: string; marks?: string[] }) {
  const hits = (marks ?? []).filter((m) => m && text.includes(m))
  if (!hits.length) return <>{text}</>
  const esc = (m: string) => m.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  // 長的先比，避免短片語先吃掉長片語的一部分
  const re = new RegExp(`(${[...hits].sort((a, b) => b.length - a.length).map(esc).join('|')})`, 'g')
  return <>{text.split(re).map((part, i) => (hits.includes(part) ? <strong key={i} className="ain-hl">{part}</strong> : part))}</>
}

function fmtPublished(p: string | null): string {
  if (!p) return ''
  if (p.includes('T')) {
    const d = new Date(p)
    if (!isNaN(d.getTime())) {
      return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) +
        ', ' + d.toLocaleTimeString('en-US', { hour12: false, hour: '2-digit', minute: '2-digit' })
    }
  }
  return p
}

// Card used in the "all fetched" grid — same look as curated cards, plus a
// 精選 / 未選 marker showing whether the item passed the score threshold.
function AllCard({ item }: { item: AllItem }) {
  return (
    <a className="ain-card" href={item.url} target="_blank" rel="noreferrer">
      <div className="ain-card-body">
        <div className="ain-card-head">
          <ScoreBadge score={item.score} />
          <span className={`ain-pick ain-pick--${item.selected ? 'yes' : 'no'}`}>
            {item.selected ? '精選' : '未選'}
          </span>
          <span className="ain-meta">
            {item.source && <span className="ain-source">{item.source}</span>}
            {item.published && <span className="ain-time">{fmtPublished(item.published)}</span>}
          </span>
        </div>
        <h3 className="ain-card-title">
          {item.title}
          <span className="ain-ext"><ExtLinkIcon /></span>
        </h3>
        {item.summary && <p className="ain-card-summary">{cleanText(item.summary)}</p>}
        <Tags tags={item.tags} />
      </div>
    </a>
  )
}

const REPORT_MEDALS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '10']

// 把一段中文摘要切成條列（以句號／驚嘆／問號斷句），給懶人包用。
// 用 match 取「非標點 + 結尾標點」而非 lookbehind split——後者在部分
// 瀏覽器/webview 不支援會在模組載入時丟 SyntaxError 把整頁弄掛。
// 摘要偶爾夾帶 markdown 圖片／連結與 HTML 跳脫字元（&#x2f;），先清掉再切句
function cleanText(t: string): string {
  return t
    .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/&#x([0-9a-f]+);/gi, (_, h) => String.fromCodePoint(parseInt(h, 16)))
    .replace(/&#(\d+);/g, (_, d) => String.fromCodePoint(Number(d)))
    .replace(/&amp;/g, '&').replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
    .replace(/\s{2,}/g, ' ')
    .trim()
}

function summaryPoints(summary: string): string[] {
  summary = cleanText(summary)
  const parts = summary.match(/[^。！？]+[。！？]?/g) || [summary]
  return parts.map((s) => s.trim()).filter(Boolean)
}

// 「今日報告 · 懶人包」— 跨分類取分數最高的 Top N，一次讀完不必點開。
// 與 Telegram 的 ai-digest-report.py 同概念，只是在前端用已載入的資料即時算。
function Briefing({
  items, open, onToggle,
}: { items: DigestItem[]; open: boolean; onToggle: () => void }) {
  if (!items.length) return null
  return (
    <section className="ain-brief">
      <div className="ain-section-rail ain-rail--hot">
        <h2 className="ain-section-title">今日報告 · 懶人包</h2>
        <span className="ain-section-count">{items.length} 篇重點</span>
        <button className="ain-brief-toggle" onClick={onToggle}>
          {open ? '收合' : '展開'}
        </button>
      </div>
      {open && (
        <ol className="ain-brief-list">
          {items.map((it, i) => (
            <li className="ain-brief-row" key={it.url}>
              <span className="ain-brief-rank">{REPORT_MEDALS[i] ?? i + 1}</span>
              <div className="ain-brief-body">
                <a className="ain-brief-title" href={it.url} target="_blank" rel="noreferrer">
                  {it.title}
                  <span className="ain-ext"><ExtLinkIcon /></span>
                </a>
                {it.summary && (
                  <ul className="ain-brief-points">
                    {summaryPoints(it.summary).map((pt, j) => (
                      <li key={j}>{pt}</li>
                    ))}
                  </ul>
                )}
                <div className="ain-brief-meta">
                  <ScoreBadge score={it.score} />
                  <SourceMeta item={it} />
                </div>
              </div>
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}

// ── 完整報告：一頁從頭讀到尾（戰情摘要 → 目錄 → 每篇條列摘要）──

// 戰情室合成層的子集（/digest/briefing 的 synthesis），只取報告用得到的欄位
interface ReportSynthesis {
  headline: string
  takeaways: string[]
  themes: { title: string; summary: string; so_what: string }[]
  watch: string[]
}

// 「這一發展具有重要意義，因為…」→ 單獨標成重要性，其餘句子照原樣條列
const WHY_RE = /^(這一?\S{0,6}|此\S{0,4}|這)?(具有重要意義|很重要|至關重要)[，,]\s*(因為)?/

function reportPoints(summary: string): { why: string | null; points: string[] } {
  let why: string | null = null
  const points: string[] = []
  for (const pt of summaryPoints(summary)) {
    const m = pt.match(WHY_RE)
    if (m && !why) why = pt.slice(m[0].length)
    else points.push(pt)
  }
  return { why, points }
}

// 正文重點圖：第一張放大，其餘並排；圖下放繁中解說，點圖開原圖。
// 原文圖說偶爾跟圖對不上（AWS 部落格會錯位），所以有解說時只顯示解說。
// 外站圖常 403，載不到就整張拿掉，不留破圖。
function FigureImg({ fig, lead }: { fig: Figure; lead: boolean }) {
  const [broken, setBroken] = useState(false)
  if (broken) return null
  return (
    <figure className={`ain-rep-fig${lead ? ' ain-rep-fig--lead' : ''}`}>
      <a className="ain-rep-fig-frame" href={fig.src} target="_blank" rel="noreferrer"
        style={{ aspectRatio: `${fig.w} / ${fig.h}` }}>
        <img src={fig.src} alt={fig.explain || fig.caption} loading="lazy" referrerPolicy="no-referrer"
          onError={() => setBroken(true)} />
      </a>
      {fig.explain
        ? <figcaption className="ain-rep-fig-explain">{fig.explain}</figcaption>
        : fig.caption && <figcaption>{fig.caption}</figcaption>}
    </figure>
  )
}

function ReportFigures({ figures }: { figures: Figure[] }) {
  if (!figures.length) return null
  const [first, ...rest] = figures
  return (
    <div className="ain-rep-figs">
      <FigureImg fig={first} lead />
      {rest.length > 0 && (
        <div className="ain-rep-figs-row">
          {rest.map((f) => <FigureImg key={f.src} fig={f} lead={false} />)}
        </div>
      )}
    </div>
  )
}

function ReportItem({ item, n, onRead, date, marks }: { item: DigestItem; n: number; onRead: (it: DigestItem) => void; date: string; marks?: string[] }) {
  const { why, points } = reportPoints(item.summary || '')
  return (
    <article className="ain-rep-item">
      <div className="ain-rep-num">{n}</div>
      <div className="ain-rep-body">
        <a className="ain-rep-title" href={item.url} target="_blank" rel="noreferrer">
          {item.title}
          <span className="ain-ext"><ExtLinkIcon /></span>
        </a>
        <div className="ain-rep-meta">
          <ScoreBadge score={item.score} />
          <SourceMeta item={item} withLinks />
        </div>
        {points.length > 0 && (
          <ul className="ain-brief-points">
            {points.map((pt, j) => <li key={j}><Marked text={pt} marks={marks} /></li>)}
          </ul>
        )}
        {why && <p className="ain-rep-why"><span>重要性</span><Marked text={why} marks={marks} /></p>}
        <ReportFigures figures={item.figures ?? []} />
        {item.background && <p className="ain-rep-bg"><span>背景</span>{cleanText(item.background)}</p>}
        <div className="ain-rep-foot">
          <Tags tags={item.tags} max={5} />
          <div className="ain-rep-btns">
            {item.full_article && (
              <button className="ain-rep-read" onClick={() => onRead(item)}>閱讀全文</button>
            )}
            <SaveButton payload={{
              type: 'news', title: item.title, url: item.url, summary: cleanText(item.summary || '').slice(0, 400),
              source: item.source || '', digest_date: date, image: item.image || '',
            }} />
          </div>
        </div>
      </div>
    </article>
  )
}

// 完整報告篩選：兩層（大類 → 子分類），sub 為 null＝整個大類
const REPORT_FILTER_KEY = 'ain-report-filter-v2'
interface ReportFilter { group: string; sub: string | null }
const ALL_FILTER: ReportFilter = { group: 'all', sub: null }
function loadReportFilter(): ReportFilter {
  try {
    const v = JSON.parse(localStorage.getItem(REPORT_FILTER_KEY) || 'null')
    if (v && typeof v.group === 'string') return { group: v.group, sub: typeof v.sub === 'string' ? v.sub : null }
  } catch { /* 讀不到就從全部開始 */ }
  return ALL_FILTER
}

function FullReport({
  api, digest, onRead,
}: { api: string; digest: Digest; onRead: (it: DigestItem) => void }) {
  const [syn, setSyn] = useState<ReportSynthesis | null>(null)
  const [marks, setMarks] = useState<Record<string, string[]>>({})

  useEffect(() => {
    if (!digest.date) return
    let alive = true
    setSyn(null)
    setMarks({})
    fetch(`${api}/digest/briefing?date=${digest.date}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (alive) { setSyn(d?.synthesis ?? null); setMarks(d?.highlights ?? {}) } })
      .catch(() => {})
    return () => { alive = false }
  }, [api, digest.date])

  const trends = useTrends(api, digest.date)
  const cats = digest.categories.filter((c) => c.items.length)
  const info = digest.date ? formatDate(digest.date) : null
  // 篩選列第一層：今日戰情、新聞（底下是各新聞分類）、論文、影片、開源
  const groups: FilterGroup[] = [
    ...(syn ? [{ key: 'syn', label: '今日戰情', count: 0, subs: [] }] : []),
    ...(cats.length ? [{
      key: 'news', label: '新聞', count: cats.reduce((a, c) => a + c.items.length, 0),
      subs: cats.map((c) => ({ key: c.key, label: plain(c.label), count: c.items.length })),
    }] : []),
    ...trendGroups(trends),
  ]
  // 記在 localStorage，隔天打開還是「只看論文」
  const [filter, setFilterState] = useState<ReportFilter>(loadReportFilter)
  const setFilter = (next: ReportFilter) => {
    setFilterState(next)
    try { localStorage.setItem(REPORT_FILTER_KEY, JSON.stringify(next)) } catch { /* 存不了就只在這次有效 */ }
    window.scrollTo({ top: 0 })
  }
  // 選到的大類／子分類今天剛好沒內容時退回全部，免得整頁空白
  const group = groups.find((g) => g.key === filter.group)
  const sub = group?.subs.find((x) => x.key === filter.sub)
  const cur: ReportFilter = group ? { group: group.key, sub: sub ? sub.key : null } : ALL_FILTER
  const shows: Shows = (g, s) => cur.group === 'all' || (cur.group === g && (!cur.sub || !s || cur.sub === s))
  let n = 0

  return (
    <div className="ain-rep">
      <header className="ain-rep-head">
        <h1 className="ain-rep-date">{info?.long} <span>{info?.weekday}</span></h1>
        {digest.stats && (
          <dl className="ain-rep-stats">
            <div><dt>精選</dt><dd>{digest.total}</dd></div>
            <div><dt>過門檻</dt><dd>{digest.stats.passed}</dd></div>
            <div><dt>抓取</dt><dd>{digest.stats.fetched}</dd></div>
          </dl>
        )}
      </header>

      {/* 分類篩選：第一層選大類，有子分類的大類展開第二層 */}
      <nav className="ain-rep-toc" aria-label="分類篩選">
        <ol>
          <li>
            <button className={cur.group === 'all' ? 'is-on' : undefined} aria-pressed={cur.group === 'all'} onClick={() => setFilter(ALL_FILTER)}>全部</button>
          </li>
          {groups.map((g) => (
            <li key={g.key}>
              <button
                className={cur.group === g.key ? 'is-on' : undefined}
                aria-pressed={cur.group === g.key}
                onClick={() => setFilter({ group: g.key, sub: null })}
              >
                {g.label}{g.count > 0 && <span>{g.count}</span>}
              </button>
            </li>
          ))}
        </ol>
        {group && group.subs.length > 1 && (
          <ol className="ain-rep-toc-sub" aria-label={`${group.label}子分類`}>
            <li>
              <button className={!cur.sub ? 'is-on' : undefined} aria-pressed={!cur.sub} onClick={() => setFilter({ group: group.key, sub: null })}>
                全部{group.label}
              </button>
            </li>
            {group.subs.map((x) => (
              <li key={x.key}>
                <button className={cur.sub === x.key ? 'is-on' : undefined} aria-pressed={cur.sub === x.key} onClick={() => setFilter({ group: group.key, sub: x.key })}>
                  {x.label}<span>{x.count}</span>
                </button>
              </li>
            ))}
          </ol>
        )}
      </nav>

      {syn && shows('syn') && (
        <section id="rep-syn" className="ain-rep-syn">
          <h2 className="ain-rep-h2">今日戰情</h2>
          {syn.headline && <p className="ain-rep-headline">{syn.headline}</p>}
          {syn.takeaways?.length > 0 && (
            <>
              <h3 className="ain-rep-h3">30 秒結論</h3>
              <ul className="ain-brief-points">
                {syn.takeaways.map((t, i) => <li key={i}>{t}</li>)}
              </ul>
            </>
          )}
          {syn.themes?.length > 0 && (
            <>
              <h3 className="ain-rep-h3">今日主線</h3>
              <ol className="ain-rep-themes">
                {syn.themes.map((t, i) => (
                  <li key={i}>
                    <strong>{t.title}</strong>
                    <p>{t.summary}</p>
                    {t.so_what && <p className="ain-rep-why"><span>對你</span>{t.so_what}</p>}
                  </li>
                ))}
              </ol>
            </>
          )}
          {syn.watch?.length > 0 && (
            <>
              <h3 className="ain-rep-h3">接下來要盯</h3>
              <ul className="ain-brief-points">
                {syn.watch.map((w, i) => <li key={i}>{w}</li>)}
              </ul>
            </>
          )}
        </section>
      )}


      {cats.filter((c) => shows('news', c.key)).map((c) => (
        <section key={c.key} id={`rep-${c.key}`} className="ain-rep-cat">
          <h2 className="ain-rep-h2">{plain(c.label)}<span>{c.items.length} 篇</span></h2>
          {c.items.map((it) => <ReportItem key={it.url} item={it} n={++n} onRead={onRead} date={digest.date || ''} marks={marks[it.url]} />)}
        </section>
      ))}

      {trends && <ReportTrends t={trends} api={api} shows={shows} />}

      <footer className="ain-footer">{digest.date} 精選 {digest.total} 篇</footer>
    </div>
  )
}

const pad2 = (n: number) => String(n).padStart(2, '0')
const WEEKDAYS = ['日', '一', '二', '三', '四', '五', '六']

function isoOf(d: Date) { return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}` }
function minusDays(ds: string, n: number) {
  const d = new Date(`${ds}T00:00:00`); d.setDate(d.getDate() - n); return isoOf(d)
}

// Month-grid calendar with single-day picking, quick range presets, and a
// custom range mode (click start, then end). Only dates with a digest are live.
function DateCalendar({
  dates, selected, range, onPick, onPickRange, onClose,
}: {
  dates: string[]; selected: string; range: DateRange | null
  onPick: (d: string) => void; onPickRange: (start: string, end: string) => void; onClose: () => void
}) {
  const available = useMemo(() => new Set(dates), [dates])
  const latest = dates[0]
  const oldest = dates[dates.length - 1]
  const anchor = new Date(`${range?.end || selected}T00:00:00`)
  const [view, setView] = useState({ y: anchor.getFullYear(), m: anchor.getMonth() })
  const [rangeMode, setRangeMode] = useState(!!range)
  const [pending, setPending] = useState<string | null>(null)

  const shift = (delta: number) => setView((v) => {
    const dt = new Date(v.y, v.m + delta, 1)
    return { y: dt.getFullYear(), m: dt.getMonth() }
  })

  const onCell = (ds: string) => {
    if (!available.has(ds)) return
    if (!rangeMode) { onPick(ds); onClose(); return }
    if (!pending) { setPending(ds); return }
    const [s, e] = pending <= ds ? [pending, ds] : [ds, pending]
    onPickRange(s, e); onClose()
  }

  const startDow = new Date(view.y, view.m, 1).getDay()
  const daysInMonth = new Date(view.y, view.m + 1, 0).getDate()
  const cells: (number | null)[] = []
  for (let i = 0; i < startDow; i++) cells.push(null)
  for (let d = 1; d <= daysInMonth; d++) cells.push(d)

  const presets: { label: string; n: number }[] = [
    { label: '近 3 天', n: 3 }, { label: '近 7 天', n: 7 }, { label: '近 14 天', n: 14 },
  ]

  return (
    <>
      <div className="ain-cal-backdrop" onClick={onClose} />
      <div className="ain-cal" role="dialog" aria-label="選擇日期或區間">
        <div className="ain-cal-presets">
          <button className="ain-cal-preset" onClick={() => { onPick(latest); onClose() }}>今日</button>
          {presets.map((p) => (
            <button key={p.n} className="ain-cal-preset"
              onClick={() => { onPickRange(minusDays(latest, p.n - 1), latest); onClose() }}
            >{p.label}</button>
          ))}
          <button className="ain-cal-preset" onClick={() => { onPickRange(oldest, latest); onClose() }}>全部</button>
        </div>

        <div className="ain-cal-moderow">
          <button className={`ain-cal-mode${!rangeMode ? ' active' : ''}`} onClick={() => { setRangeMode(false); setPending(null) }}>單日</button>
          <button className={`ain-cal-mode${rangeMode ? ' active' : ''}`} onClick={() => { setRangeMode(true); setPending(null) }}>自訂區間</button>
          {rangeMode && <span className="ain-cal-hint">{pending ? `起：${pending} · 再選結束日` : '點選起始日'}</span>}
        </div>

        <div className="ain-cal-head">
          <button className="ain-cal-nav" onClick={() => shift(-1)} aria-label="上個月">‹</button>
          <span className="ain-cal-month">{view.y} 年 {view.m + 1} 月</span>
          <button className="ain-cal-nav" onClick={() => shift(1)} aria-label="下個月">›</button>
        </div>
        <div className="ain-cal-grid">
          {WEEKDAYS.map((w) => <span key={w} className="ain-cal-wd">{w}</span>)}
          {cells.map((d, i) => {
            if (d == null) return <span key={`e${i}`} className="ain-cal-cell ain-cal-empty" />
            const ds = `${view.y}-${pad2(view.m + 1)}-${pad2(d)}`
            const has = available.has(ds)
            const inRange = !!range && ds >= range.start && ds <= range.end
            const isSel = (!rangeMode && ds === selected) || ds === pending || (rangeMode && inRange)
            return (
              <button
                key={ds}
                className={`ain-cal-cell${has ? ' has' : ''}${isSel ? ' sel' : ''}`}
                disabled={!has}
                onClick={() => onCell(ds)}
              >
                {d}
                {has && !isSel && <span className="ain-cal-dot" />}
              </button>
            )
          })}
        </div>
      </div>
    </>
  )
}

interface Props {
  onClose: () => void
}

export default function AINewsDigest({ onClose }: Props) {
  const [dates, setDates] = useState<string[]>([])
  const deepLink = useMemo(parseDeepLink, [])
  const [date, setDate] = useState<string>(deepLink.date || '')
  const [digest, setDigest] = useState<Digest | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [activeCat, setActiveCat] = useState<string>('all')
  const [showAll, setShowAll] = useState(false) // 預設只看當日新增（跨日去重）；true = 顯示全部含前一日重複
  const [calOpen, setCalOpen] = useState(false)
  const [scope, setScope] = useState<Scope>(deepLink.scope || 'report') // 預設進完整報告；深層連結可指定分頁
  const [reading, setReading] = useState<DigestItem | null>(null) // 戰情室／完整報告點「全文」
  const [allData, setAllData] = useState<AllData | null>(null)
  const [allLoading, setAllLoading] = useState(false)
  const [range, setRange] = useState<DateRange | null>(null) // null = 單日模式
  const [showBrief, setShowBrief] = useState(false) // 今日報告·懶人包 預設收合
  const [theme, setTheme] = useState<Theme>(loadTheme)
  const savedStore = useSavedStore(API)
  useEffect(() => {
    try { localStorage.setItem(THEME_KEY, theme) } catch { /* 無痕模式等情況存不了，照樣切換 */ }
  }, [theme])

  // Load available dates once.
  useEffect(() => {
    fetch(`${API}/digest/dates`)
      .then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json() })
      .then((d: { dates: string[] }) => {
        setDates(d.dates)
        setDate((prev) => prev || d.dates[0] || '')
        if (!d.dates.length) { setLoading(false); setError('目前沒有任何 digest。請先執行每日 AI 精選管線。') }
      })
      .catch(() => {
        setLoading(false)
        setError('無法連線到 Horizon API（port 1700）。請先啟動：cd arthur_knowledge_assistant/digest/ai/horizon && python api_server.py')
      })
  }, [])

  // Load the digest: a date range (aggregated) or a single day.
  useEffect(() => {
    if (!range && !date) return
    setLoading(true)
    setError('')
    setActiveCat('all')
    const url = range
      ? `${API}/digest?start=${range.start}&end=${range.end}`
      : `${API}/digest?date=${date}${showAll ? '&dedupe=0' : ''}`
    fetch(url)
      .then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json() })
      .then((d: Digest) => { setDigest(d); setLoading(false) })
      .catch((e) => { setError(`載入失敗：${e}`); setLoading(false) })
  }, [date, showAll, range])

  // Load the full "all fetched" list lazily, only when that scope is active.
  useEffect(() => {
    if (!date || scope !== 'all') return
    setAllLoading(true)
    fetch(`${API}/digest?date=${date}&scope=all`)
      .then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json() })
      .then((d: AllData) => { setAllData(d); setAllLoading(false) })
      .catch(() => { setAllData(null); setAllLoading(false) })
  }, [date, scope])

  const mustRead = useMemo(
    () => digest?.categories.find((c) => c.key === MUST_READ_KEY) ?? null,
    [digest],
  )
  const sections = useMemo(
    () => digest?.categories.filter((c) => c.key !== MUST_READ_KEY) ?? [],
    [digest],
  )

  const lead = mustRead?.items[0] ?? null
  const restMustRead = mustRead?.items.slice(1) ?? []

  // Top 8 懶人包：跨所有分類用 URL 去重保留最高分，再依分數排序。
  const report = useMemo(() => {
    if (!digest) return [] as DigestItem[]
    const best = new Map<string, DigestItem>()
    for (const c of digest.categories) {
      for (const it of c.items) {
        const cur = best.get(it.url)
        if (!cur || (it.score ?? 0) > (cur.score ?? 0)) best.set(it.url, it)
      }
    }
    return [...best.values()]
      .sort((a, b) =>
        (b.score ?? 0) - (a.score ?? 0) || (b.summary?.length ?? 0) - (a.summary?.length ?? 0))
      .slice(0, 8)
  }, [digest])

  const visibleSections = activeCat === 'all'
    ? sections
    : sections.filter((c) => c.key === activeCat)
  const showHero = activeCat === 'all' || activeCat === MUST_READ_KEY

  const dateInfo = digest && digest.date ? formatDate(digest.date) : null

  // dates is newest-first; ‹ goes older, › goes newer.
  const dateIdx = dates.indexOf(date)
  const olderDate = dateIdx >= 0 && dateIdx < dates.length - 1 ? dates[dateIdx + 1] : null
  const newerDate = dateIdx > 0 ? dates[dateIdx - 1] : null
  const curWeekday = date ? formatDate(date).weekday : ''

  const switchScope = (s: Scope) => { setScope(s); setActiveCat('all') }

  // 分頁列放不下時：左右出現箭頭、滾輪可橫向捲，切分頁時把選中的捲進可視範圍
  const scopeRef = useRef<HTMLDivElement>(null)
  const [scopeEdge, setScopeEdge] = useState({ l: false, r: false })
  const measureScope = () => {
    const el = scopeRef.current
    if (!el) return
    const l = el.scrollLeft > 2
    const r = el.scrollLeft + el.clientWidth < el.scrollWidth - 2
    setScopeEdge((e) => (e.l === l && e.r === r ? e : { l, r }))
  }
  useEffect(() => {
    const el = scopeRef.current
    if (!el) return
    measureScope()
    const ro = new ResizeObserver(measureScope)
    ro.observe(el)
    const onWheel = (e: WheelEvent) => {
      if (el.scrollWidth <= el.clientWidth || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return
      e.preventDefault()
      el.scrollLeft += e.deltaY
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => { ro.disconnect(); el.removeEventListener('wheel', onWheel) }
    // 分頁列只在非區間模式才掛上
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [range])
  useEffect(() => {
    scopeRef.current?.querySelector('.ain-scope-btn.active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    measureScope()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope])
  const nudgeScope = (dir: number) => scopeRef.current?.scrollBy({ left: dir * 220, behavior: 'smooth' })
  // 選單日不改分頁（戰情室看別天還是戰情室）；區間只有精選版支援
  const pickDate = (d: string) => { setRange(null); setScope((s) => (s === 'all' ? 'curated' : s)); setDate(d) }
  const pickRange = (s: string, e: string) => { setScope('curated'); setRange({ start: s, end: e }) }

  // ── "All fetched" derived: category chips + filtered rows ──
  const allCats = useMemo(() => {
    if (!allData) return [] as { key: string; emoji: string; count: number }[]
    const m = new Map<string, { key: string; emoji: string; count: number }>()
    for (const it of allData.items) {
      const key = it.category || '未分類'
      const e = m.get(key) || { key, emoji: it.emoji || '', count: 0 }
      e.count++
      m.set(key, e)
    }
    return [...m.values()].sort((a, b) => b.count - a.count)
  }, [allData])

  const visibleAllItems = useMemo(() => {
    if (!allData) return []
    if (activeCat === 'all') return allData.items
    return allData.items.filter((it) => (it.category || '未分類') === activeCat)
  }, [allData, activeCat])

  // ── GSAP motion (matches Welcome). .ain-scroll is the scroll container,
  //    so every ScrollTrigger must use it as `scroller`. ──
  const root = useRef<HTMLDivElement>(null)
  const scrollRef = useRef<HTMLDivElement>(null)

  // Changes whenever a new dataset is shown (date / range / scope / load).
  const loadKey = `${scope}|${range ? `${range.start}~${range.end}` : date}|${digest?.date ?? ''}|${allData?.date ?? ''}|${loading}|${allLoading}`

  // Masthead slides in once per visit (the component remounts on each open).
  useGSAP(
    () => {
      const mm = gsap.matchMedia()
      mm.add('(prefers-reduced-motion: no-preference)', () => {
        gsap.from('.ain-masthead', { y: -14, opacity: 0, duration: 0.5, ease: EASE })
      })
    },
    { scope: root },
  )

  // Header + category chips replay when a new dataset loads (not on filter).
  useGSAP(
    () => {
      const mm = gsap.matchMedia()
      mm.add('(prefers-reduced-motion: no-preference)', () => {
        gsap
          .timeline({ defaults: { ease: EASE, duration: 0.5 } })
          .from('.ain-header', { y: 16, opacity: 0 })
          // clearProps so no inline transform lingers to block :hover lift.
          .from('.ain-cat-chip', { y: 10, opacity: 0, stagger: 0.04, clearProps: 'transform' }, '-=0.25')
      })
      mm.add('(prefers-reduced-motion: reduce)', () => {
        gsap.set('.ain-header, .ain-cat-chip', { opacity: 1, clearProps: 'transform' })
      })
    },
    { dependencies: [loadKey], scope: root, revertOnUpdate: true },
  )

  // Story content reveals as it scrolls into view; re-runs on load AND on
  // category filter so newly-shown sections animate in too.
  useGSAP(
    () => {
      const scroller = scrollRef.current
      if (!scroller) return
      const REVEAL = '.ain-section-rail, .ain-lead, .ain-rank-row, .ain-card'
      const mm = gsap.matchMedia()
      mm.add('(prefers-reduced-motion: no-preference)', () => {
        gsap.set(REVEAL, { opacity: 0, y: 24 })
        ScrollTrigger.batch(REVEAL, {
          scroller,
          start: 'top 94%',
          onEnter: (els) =>
            gsap.to(els, {
              opacity: 1, y: 0, stagger: STAGGER, duration: DUR, ease: EASE, overwrite: true,
              // Drop the inline transform so CSS :hover translateY works again.
              onComplete: () => gsap.set(els, { clearProps: 'transform' }),
            }),
        })
        ScrollTrigger.refresh()
      })
      mm.add('(prefers-reduced-motion: reduce)', () => {
        gsap.set(REVEAL, { opacity: 1, clearProps: 'transform' })
      })
    },
    { dependencies: [loadKey, activeCat], scope: root, revertOnUpdate: true },
  )

  return (
    <ThemeCtx.Provider value={theme}>
    <SavedProvider value={savedStore}>
    <div className="frame-wrapper ain-wrapper" data-theme={theme} ref={root}>
      {/* ── Masthead ── */}
      <div className="frame-topbar ain-topbar">
        <button className="frame-back" onClick={onClose}>
          <BackIcon />
          <span>返回</span>
        </button>
        <div className="ain-masthead">
          <span className="ain-wordmark">AI 新聞</span>
        </div>
        <div className="frame-actions ain-actions">
          {/* 精選 / 全部抓取 切換（區間模式不適用） */}
          {!range && (
            <div className="ain-scope-wrap">
            {scopeEdge.l && <button className="ain-scope-arrow ain-scope-arrow--l" onClick={() => nudgeScope(-1)} aria-label="往左看更多分頁">‹</button>}
            <div className="ain-scope" role="tablist" ref={scopeRef} onScroll={measureScope}>
              <button
                className={`ain-scope-btn${scope === 'report' ? ' active' : ''}`}
                onClick={() => switchScope('report')}
                title="當天精選一頁讀完：戰情摘要 + 每篇條列摘要"
              >完整報告</button>
              <button
                className={`ain-scope-btn${scope === 'warroom' ? ' active' : ''}`}
                onClick={() => switchScope('warroom')}
                title="AI 把當天新聞串成主線、玩家動態與待辦的整合簡報"
              >戰情室</button>
              <button
                className={`ain-scope-btn${scope === 'weekly' ? ' active' : ''}`}
                onClick={() => switchScope('weekly')}
                title="一週的新聞、論文、影片串成的趨勢線"
              >週報</button>
              <button
                className={`ain-scope-btn${scope === 'linkedin' ? ' active' : ''}`}
                onClick={() => switchScope('linkedin')}
                title="每天從精選挑 3 篇，寫好 LinkedIn 英文稿與中文稿"
              >LinkedIn</button>
              <button
                className={`ain-scope-btn${scope === 'saved' ? ' active' : ''}`}
                onClick={() => switchScope('saved')}
                title="勾選收藏的新聞、論文、影片、專案，自動分類集中管理"
              >收藏{savedStore.items.length > 0 && <span className="ain-scope-count">{savedStore.items.length}</span>}</button>
              <button
                className={`ain-scope-btn${scope === 'notes' ? ' active' : ''}`}
                onClick={() => switchScope('notes')}
                title="貼文章或論文連結，背景幫你產生 Obsidian 筆記"
              >產生筆記</button>
              <button
                className={`ain-scope-btn${scope === 'curated' ? ' active' : ''}`}
                onClick={() => switchScope('curated')}
                title="我幫你過濾後的精選"
              >精選</button>
              <button
                className={`ain-scope-btn${scope === 'all' ? ' active' : ''}`}
                onClick={() => switchScope('all')}
                title="當日抓到的所有文章（含未過門檻）"
              >全部抓取</button>
            </div>
            {scopeEdge.r && <button className="ain-scope-arrow ain-scope-arrow--r" onClick={() => nudgeScope(1)} aria-label="往右看更多分頁">›</button>}
            </div>
          )}
          {/* 只在精選分頁有作用，但永遠佔位，切分頁時旁邊的按鈕才不會跳位 */}
          {!range && (
            <button
              className={`ain-dedupe-toggle${showAll ? '' : ' active'}`}
              style={scope === 'curated' ? undefined : { visibility: 'hidden' }}
              aria-hidden={scope !== 'curated'}
              tabIndex={scope === 'curated' ? 0 : -1}
              onClick={() => setShowAll((v) => !v)}
              title="48h 抓取窗口會讓相鄰兩天重複；開啟時只顯示當日首次出現的文章"
            >
              {showAll ? '顯示全部' : '只看當日新增'}
            </button>
          )}
          <button
            className="ain-theme-toggle"
            onClick={() => setTheme((t) => (t === 'light' ? 'dark' : 'light'))}
            aria-label={theme === 'light' ? '切換成深色' : '切換成淺色'}
          >
            {theme === 'light' ? '深色' : '淺色'}
          </button>
          {dates.length > 0 && (
            <div className="ain-datenav">
              {!range && (
                <button
                  className="ain-datenav-arrow"
                  disabled={!olderDate}
                  onClick={() => olderDate && setDate(olderDate)}
                  aria-label="前一天"
                >‹</button>
              )}
              <button className="ain-datenav-current" onClick={() => setCalOpen((o) => !o)}>
                {range ? (
                  <>
                    <span className="ain-datenav-date">{range.start} ~ {range.end}</span>
                    <span className="ain-datenav-wd">{digest?.days ?? ''} 天</span>
                  </>
                ) : (
                  <>
                    <span className="ain-datenav-date">{date}</span>
                    <span className="ain-datenav-wd">{curWeekday}</span>
                  </>
                )}
                <span className="ain-datenav-caret" data-open={calOpen}>▾</span>
              </button>
              {!range && (
                <button
                  className="ain-datenav-arrow"
                  disabled={!newerDate}
                  onClick={() => newerDate && setDate(newerDate)}
                  aria-label="後一天"
                >›</button>
              )}
              {calOpen && (
                <DateCalendar
                  dates={dates}
                  selected={date}
                  range={range}
                  onPick={pickDate}
                  onPickRange={pickRange}
                  onClose={() => setCalOpen(false)}
                />
              )}
            </div>
          )}
        </div>
      </div>

      <div className="ain-scroll" ref={scrollRef}>
        {scope === 'notes' && !range ? (
          <LinkNotes api={API} />
        ) : scope === 'saved' && !range ? (
          <SavedLibrary api={API} />
        ) : scope === 'weekly' && !range ? (
          <WeeklyReport api={API} />
        ) : scope === 'linkedin' && !range ? (
          date ? <LinkedInPosts api={API} date={date} initialPost={date === deepLink.date ? deepLink.post : undefined} />
            : error ? <div className="ain-state ain-error">{error}</div> : null
        ) : scope === 'report' && !range ? (
          loading ? (
            <div className="ain-state">
              <div className="loading-spinner" style={{ margin: '0 auto 16px' }} />
              <div>載入完整報告…</div>
            </div>
          ) : error ? <div className="ain-state ain-error">{error}</div>
            : digest ? <FullReport api={API} digest={digest} onRead={setReading} /> : null
        ) : scope === 'warroom' && !range ? (
          date ? <AIWarRoom api={API} date={date} onRead={(it) => setReading(it as DigestItem)} onOpenReport={() => { switchScope('report'); scrollRef.current?.scrollTo({ top: 0 }) }} />
            : error ? <div className="ain-state ain-error">{error}</div> : null
        ) : scope === 'all' ? (
          allLoading && !allData ? (
            <div className="ain-state">
              <div className="loading-spinner" style={{ margin: '0 auto 16px' }} />
              <div>載入全部抓取…</div>
            </div>
          ) : !allData ? (
            <div className="ain-state ain-error">無法載入全部抓取資料。</div>
          ) : (
            <>
              <header className="ain-header">
                <div className="ain-dateline">
                  <span className="ain-date-big">{dateInfo?.long}</span>
                  <span className="ain-date-weekday">{dateInfo?.weekday}</span>
                </div>
                <p className="ain-blurb">
                  今日抓取 <strong>{allData.counts.fetched ?? '-'}</strong> 篇，
                  分析 <strong>{allData.counts.analyzed ?? '-'}</strong> 篇，
                  精選 <strong>{allData.counts.selected ?? '-'}</strong> 篇
                  {allData.partial && (
                    <span className="ain-allmeta-note">
                      （此日僅保留精選 + 前 20 篇被篩掉的文章；新日期會有完整清單）
                    </span>
                  )}
                </p>
              </header>

              {/* ── Category nav (all) ── */}
              <nav className="ain-catnav">
                <button
                  className={`ain-cat-chip${activeCat === 'all' ? ' active' : ''}`}
                  onClick={() => setActiveCat('all')}
                >全部<span className="ain-cat-count">{allData.items.length}</span></button>
                {allCats.map((c) => (
                  <button
                    key={c.key}
                    className={`ain-cat-chip${activeCat === c.key ? ' active' : ''}`}
                    onClick={() => setActiveCat(c.key)}
                  >{plain(c.key)}<span className="ain-cat-count">{c.count}</span></button>
                ))}
              </nav>

              <section className="ain-section ain-all-section">
                <div className="ain-card-grid">
                  {visibleAllItems.map((it) => <AllCard key={it.url} item={it} />)}
                </div>
              </section>

              <footer className="ain-footer">
                全部抓取（含未過門檻）· 依 AI 分數排序 · 綠標＝進入精選 · {allData.date}
              </footer>
            </>
          )
        ) : loading ? (
          <div className="ain-state">
            <div className="loading-spinner" style={{ margin: '0 auto 16px' }} />
            <div>載入今日精選…</div>
          </div>
        ) : error ? (
          <div className="ain-state ain-error">{error}</div>
        ) : !digest ? null : (
          <>
            {/* ── Date line + lead blurb ── */}
            <header className="ain-header">
              <div className="ain-dateline">
                {digest.range ? (
                  <>
                    <span className="ain-date-big">{digest.start} ~ {digest.end}</span>
                    <span className="ain-date-weekday">區間 · {digest.days} 天</span>
                  </>
                ) : (
                  <>
                    <span className="ain-date-big">{dateInfo?.long}</span>
                    <span className="ain-date-weekday">{dateInfo?.weekday}</span>
                  </>
                )}
              </div>
              {digest.headline && <p className="ain-blurb"><InlineMd text={plain(digest.headline)} /></p>}
              {digest.deduped && digest.carried_over > 0 && (
                <p className="ain-dedupe-note">
                  已隱藏 {digest.carried_over} 篇前一日已出現的文章（48h 抓取窗口造成的重複）。
                  <button className="ain-dedupe-link" onClick={() => setShowAll(true)}>顯示全部</button>
                </p>
              )}
            </header>

            {/* ── 今日報告 · 懶人包（Top 8，一次讀完不必點開）── */}
            {activeCat === 'all' && (
              <Briefing items={report} open={showBrief} onToggle={() => setShowBrief((v) => !v)} />
            )}

            {/* ── Category nav ── */}
            <nav className="ain-catnav">
              <button
                className={`ain-cat-chip${activeCat === 'all' ? ' active' : ''}`}
                onClick={() => setActiveCat('all')}
              >全部</button>
              {mustRead && (
                <button
                  className={`ain-cat-chip ain-cat-chip--hot${activeCat === MUST_READ_KEY ? ' active' : ''}`}
                  onClick={() => setActiveCat(MUST_READ_KEY)}
                >{plain(mustRead.label)}<span className="ain-cat-count">{mustRead.items.length}</span></button>
              )}
              {sections.map((c) => (
                <button
                  key={c.key}
                  className={`ain-cat-chip${activeCat === c.key ? ' active' : ''}`}
                  onClick={() => setActiveCat(c.key)}
                >{plain(c.label)}<span className="ain-cat-count">{c.items.length}</span></button>
              ))}
            </nav>

            {/* ── Hero: must-read ── */}
            {showHero && lead && (
              <section className="ain-hero">
                <div className="ain-section-rail ain-rail--hot">
                  <h2 className="ain-section-title">{plain(mustRead?.label) || '今日必追'}</h2>
                </div>
                <div className="ain-hero-grid">
                  <LeadCard item={lead} />
                  {restMustRead.length > 0 && (
                    <div className="ain-rank-list">
                      {restMustRead.map((it) => <RankRow key={it.url} item={it} />)}
                    </div>
                  )}
                </div>
              </section>
            )}

            {/* ── Category sections ── */}
            {visibleSections.map((cat) => (
              <section key={cat.key} className="ain-section">
                <div className="ain-section-rail">
                  <h2 className="ain-section-title">{plain(cat.label)}</h2>
                  <span className="ain-section-count">{cat.items.length} 篇</span>
                </div>
                <div className="ain-card-grid">
                  {cat.items.map((it) => <StoryCard key={it.url} item={it} />)}
                </div>
              </section>
            ))}

            <footer className="ain-footer">
              來源由 Arthur 自訂篩選 · Horizon 管線 AI 評分排序 · {digest.date}
            </footer>
          </>
        )}
      </div>
      {reading && <ReaderModal item={reading} onClose={() => setReading(null)} />}
    </div>
    </SavedProvider>
    </ThemeCtx.Provider>
  )
}
