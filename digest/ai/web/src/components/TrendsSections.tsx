import { useEffect, useState } from 'react'
import { NoteButton, obsidianLink, usePaperNotes, type NoteStatus } from './PaperNotes'
import { SaveButton } from './SavedLibrary'
import { alphaNoteUrl } from '../apps'

// ── Types mirror horizon/trends.py output（/api/digest/trends）──
export interface TrendPaper {
  id: string
  title: string
  zh_title?: string
  one_line?: string
  why?: string
  upvotes?: number
  url: string
  // 迷你 TL;DR（trends.py 第二步）：讓人 10 秒內決定要不要深讀
  problem?: string
  claim?: string
  numbers?: string
  limits?: string
  verdict?: string
  verdict_reason?: string
  figures?: PaperFigure[]
}
// 論文裡挑出的關鍵圖（arXiv HTML）：LLM 依圖說判斷重要性，再看圖寫解說
export interface PaperFigure {
  src: string
  caption: string
  role: string        // 流程圖 | 架構圖 | 關鍵結果
  importance: string  // 高 | 中
  reason: string
  explain?: string
}
export interface TrendVideo {
  key: string
  type: string
  title: string
  channel: string
  topic: string
  summary: string
  url: string
  thumbnail: string
  note_path: string
}
export interface TrendRepo {
  repo: string
  description: string
  stars: number
  language: string
  one_line?: string
  url: string
}
export interface TrendModel {
  id: string
  task: string
  likes: number
  one_line?: string
  url: string
}
export interface Trends {
  date: string
  summary: string
  papers: TrendPaper[]
  arxiv: TrendPaper[]
  videos: TrendVideo[]
  repos: TrendRepo[]
  models: TrendModel[]
}

export function useTrends(api: string, date: string | null): Trends | null {
  const [t, setT] = useState<Trends | null>(null)
  useEffect(() => {
    if (!date) return
    let alive = true
    setT(null)
    fetch(`${api}/digest/trends?date=${date}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (alive) setT(d) })
      .catch(() => {})
    return () => { alive = false }
  }, [api, date])
  return t
}

// 完整報告篩選列的第一層（論文／影片／開源）與其子分類；沒有內容的不列
export interface FilterGroup { key: string; label: string; count: number; subs: { key: string; label: string; count: number }[] }
export function trendGroups(t: Trends | null): FilterGroup[] {
  if (!t) return []
  const nonEmpty = <T extends { count: number }>(xs: T[]) => xs.filter((x) => x.count > 0)
  return nonEmpty([
    { key: 'papers', label: '論文', count: t.papers.length + t.arxiv.length,
      subs: nonEmpty([{ key: 'hf', label: 'HF 熱門', count: t.papers.length }, { key: 'arxiv', label: 'arXiv 精選', count: t.arxiv.length }]) },
    { key: 'videos', label: '影片筆記', count: t.videos.length, subs: [] },
    { key: 'oss', label: '開源', count: t.repos.length + t.models.length,
      subs: nonEmpty([{ key: 'repos', label: 'GitHub', count: t.repos.length }, { key: 'models', label: 'HF 模型', count: t.models.length }]) },
  ])
}

// shows(group, sub?)：篩選列目前選到的有沒有包含這個區塊
export type Shows = (group: string, sub?: string) => boolean

const VERDICT_TONE: Record<string, string> = { 深讀: 'deep', 略讀: 'skim', 跳過: 'skip' }

function PaperFig({ f, lead }: { f: PaperFigure; lead: boolean }) {
  const [broken, setBroken] = useState(false)
  if (broken) return null
  return (
    <figure className={`ain-rep-fig${lead ? ' ain-rep-fig--lead' : ''}`}>
      <div className="ain-tr-fig-tag">
        <span className={`ain-tr-imp ain-tr-imp--${f.importance === '高' ? 'high' : 'mid'}`}>{f.role || '關鍵圖'}・重要性{f.importance || '中'}</span>
        {f.reason && <span className="ain-tr-fig-reason">{f.reason}</span>}
      </div>
      <a className="ain-rep-fig-frame" href={f.src} target="_blank" rel="noreferrer">
        <img src={f.src} alt={f.explain || f.caption} loading="lazy" referrerPolicy="no-referrer" onError={() => setBroken(true)} />
      </a>
      {f.explain
        ? <figcaption className="ain-rep-fig-explain">{f.explain}</figcaption>
        : f.caption && <figcaption>{f.caption}</figcaption>}
    </figure>
  )
}

function PaperFigures({ figs }: { figs: PaperFigure[] }) {
  if (!figs.length) return null
  const [first, ...rest] = figs
  return (
    <div className="ain-rep-figs">
      <PaperFig f={first} lead />
      {rest.length > 0 && <div className="ain-rep-figs-row">{rest.map((f) => <PaperFig key={f.src} f={f} lead={false} />)}</div>}
    </div>
  )
}

function PaperRow({ p, n, note, onNote, date }: { p: TrendPaper; n: number; note?: NoteStatus; onNote: () => void; date: string }) {
  const fields: [string, string | undefined][] = [
    ['問題', p.problem], ['主張', p.claim || p.one_line], ['數字', p.numbers], ['限制', p.limits],
  ]
  return (
    <li className={`ain-tr-paper${p.verdict === '跳過' ? ' ain-tr-paper--skip' : ''}`}>
      <span className="ain-rep-num">{n}</span>
      <div className="ain-tr-body">
        <div className="ain-tr-head">
          {p.verdict && <span className={`ain-tr-verdict ain-tr-verdict--${VERDICT_TONE[p.verdict] ?? 'skim'}`}>{p.verdict}</span>}
          <a className="ain-tr-title" href={p.url} target="_blank" rel="noreferrer">{p.zh_title || p.title}</a>
        </div>
        <div className="ain-tr-sub">
          {p.upvotes != null && <span className="ain-tr-votes">▲ {p.upvotes}</span>}
          <span className="ain-tr-en">{p.title}</span>
        </div>
        <dl className="ain-tr-tldr">
          {fields.filter(([, v]) => v).map(([k, v]) => (
            <div key={k} className={k === '數字' ? 'ain-tr-tldr--num' : undefined}><dt>{k}</dt><dd>{v}</dd></div>
          ))}
        </dl>
        {(p.verdict_reason || p.why) && <p className="ain-rep-why"><span>建議</span>{p.verdict_reason || p.why}</p>}
        <div className="ain-tr-actions">
          <a href={`https://arxiv.org/abs/${p.id}`} target="_blank" rel="noreferrer">arXiv</a>
          <a href={`https://arxiv.org/pdf/${p.id}`} target="_blank" rel="noreferrer">PDF</a>
          <a href={`https://huggingface.co/papers/${p.id}`} target="_blank" rel="noreferrer">HF 討論</a>
          <NoteButton st={note} onStart={onNote} />
          <SaveButton payload={{
            type: 'paper', title: p.zh_title || p.title, url: p.url, paper_id: p.id, digest_date: date,
            summary: p.problem, claim: p.claim || p.one_line, numbers: p.numbers, verdict: p.verdict,
            source: p.upvotes != null ? `HF ▲${p.upvotes}` : 'arXiv', note_path: note?.status === 'done' ? note.note_path : undefined,
          }} />
        </div>
        {note?.status === 'failed' && note.error && <p className="ain-tr-note-err">{note.error}</p>}
        <PaperFigures figs={p.figures ?? []} />
      </div>
    </li>
  )
}

// ── 完整報告：新聞之後的三個區塊 ──
export function ReportTrends({ t, api, shows = () => true }: { t: Trends; api: string; shows?: Shows }) {
  const { notes, start } = usePaperNotes(api, [...t.papers, ...t.arxiv].map((p) => p.id))
  const row = (p: TrendPaper, i: number) => (
    <PaperRow key={p.id} p={p} n={i + 1} note={notes[p.id]} onNote={() => start(p.id, p.zh_title || p.title)} date={t.date} />
  )
  return (
    <>
      {((shows('papers', 'hf') && t.papers.length > 0) || (shows('papers', 'arxiv') && t.arxiv.length > 0)) && (
        <section id="rep-papers" className="ain-rep-cat">
          <h2 className="ain-rep-h2">熱門論文<span>{t.papers.length + t.arxiv.length} 篇</span></h2>
          {t.summary && <p className="ain-tr-summary">{t.summary}</p>}
          {shows('papers', 'hf') && t.papers.length > 0 && (
            <>
              <h3 className="ain-rep-h3">Hugging Face 每日熱門（依社群票數）</h3>
              <ol className="ain-tr-list">{t.papers.map(row)}</ol>
            </>
          )}
          {shows('papers', 'arxiv') && t.arxiv.length > 0 && (
            <>
              <h3 className="ain-rep-h3">arXiv 精選</h3>
              <ol className="ain-tr-list">{t.arxiv.map(row)}</ol>
            </>
          )}
        </section>
      )}

      {shows('videos') && t.videos.length > 0 && (
        <section id="rep-videos" className="ain-rep-cat">
          <h2 className="ain-rep-h2">影片筆記<span>{t.videos.length} 篇</span></h2>
          <ul className="ain-tr-videos">
            {t.videos.map((v) => (
              <li key={v.key} className="ain-tr-video">
                {v.thumbnail && (
                  <a className="ain-tr-thumb" href={alphaNoteUrl(v.key)} target="_blank" rel="noreferrer">
                    <img src={v.thumbnail} alt="" loading="lazy" referrerPolicy="no-referrer" />
                  </a>
                )}
                <div className="ain-tr-body">
                  <div className="ain-tr-sub"><span className="ain-tr-channel">{v.channel}</span>{v.topic && <span>{v.topic}</span>}</div>
                  <a className="ain-tr-title" href={alphaNoteUrl(v.key)} target="_blank" rel="noreferrer">{v.title}</a>
                  {v.summary && <p className="ain-tr-line">{v.summary}</p>}
                  <div className="ain-tr-actions">
                    {v.note_path && <a className="ain-tr-obsidian" href={obsidianLink(v.note_path)}>在 Obsidian 開啟筆記</a>}
                    {v.url && <a className="ain-tr-obsidian" href={v.url} target="_blank" rel="noreferrer">原始影片</a>}
                    <SaveButton payload={{
                      type: 'video', title: v.title, url: v.url, channel: v.channel, source: v.channel,
                      summary: v.summary, note_path: v.note_path, thumbnail: v.thumbnail, digest_date: t.date,
                    }} />
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {((shows('oss', 'repos') && t.repos.length > 0) || (shows('oss', 'models') && t.models.length > 0)) && (
        <section id="rep-oss" className="ain-rep-cat">
          <h2 className="ain-rep-h2">開源趨勢<span>{t.repos.length + t.models.length} 項</span></h2>
          {shows('oss', 'repos') && t.repos.length > 0 && (
            <>
              <h3 className="ain-rep-h3">GitHub 本週新爆紅專案（7 天內新建，依星數）</h3>
              <ul className="ain-tr-oss">
                {t.repos.map((r) => (
                  <li key={r.repo}>
                    <a href={r.url} target="_blank" rel="noreferrer">{r.repo}</a>
                    <span className="ain-tr-num">★ {r.stars.toLocaleString()}</span>
                    <SaveButton payload={{ type: 'repo', title: r.repo, url: r.url, summary: r.one_line || r.description, source: `GitHub ★${r.stars}`, digest_date: t.date }} />
                    <p>{r.one_line || r.description}</p>
                  </li>
                ))}
              </ul>
            </>
          )}
          {shows('oss', 'models') && t.models.length > 0 && (
            <>
              <h3 className="ain-rep-h3">Hugging Face 熱門模型</h3>
              <ul className="ain-tr-oss">
                {t.models.map((m) => (
                  <li key={m.id}>
                    <a href={m.url} target="_blank" rel="noreferrer">{m.id}</a>
                    {m.task && <span className="ain-tr-task">{m.task}</span>}
                    <SaveButton payload={{ type: 'model', title: m.id, url: m.url, summary: m.one_line, source: m.task, digest_date: t.date }} />
                    <p>{m.one_line}</p>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>
      )}
    </>
  )
}

// ── 戰情室：精簡版，論文前 5 + 影片標題 ──
export function WarTrends({ t }: { t: Trends }) {
  if (!t.papers.length && !t.videos.length) return null
  return (
    <div className="awr-grid2">
      {t.papers.length > 0 && (
        <section className="awr-panel">
          <header className="awr-panel-head"><span className="awr-panel-label">熱門論文</span></header>
          {t.summary && <p className="awr-tr-summary">{t.summary}</p>}
          <ol className="awr-tr-list">
            {t.papers.slice(0, 5).map((p) => (
              <li key={p.id}>
                {p.verdict && <span className={`ain-tr-verdict ain-tr-verdict--${VERDICT_TONE[p.verdict] ?? 'skim'}`}>{p.verdict}</span>}
                <a href={p.url} target="_blank" rel="noreferrer">{p.zh_title || p.title}</a>
                {(p.claim || p.one_line) && <p>{p.claim || p.one_line}</p>}
                {p.numbers && <p className="awr-tr-num">{p.numbers}</p>}
              </li>
            ))}
          </ol>
        </section>
      )}
      {t.videos.length > 0 && (
        <section className="awr-panel">
          <header className="awr-panel-head"><span className="awr-panel-label">影片筆記</span></header>
          <ul className="awr-tr-list awr-tr-list--plain">
            {t.videos.map((v) => (
              <li key={v.key}>
                <span className="awr-tr-channel">{v.channel}</span>
                <a href={alphaNoteUrl(v.key)} target="_blank" rel="noreferrer">{v.title}</a>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}
