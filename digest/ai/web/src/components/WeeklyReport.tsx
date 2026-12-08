import { useEffect, useState } from 'react'
import type { TrendPaper, TrendVideo } from './TrendsSections'
import { alphaNoteUrl } from '../apps'

// ── Types mirror horizon/weekly.py build()（/api/digest/weekly）──
interface Evidence {
  code: string
  type: 'news' | 'paper' | 'video' | 'repo'
  title: string
  url: string
  channel?: string
}
interface WeeklyTrend {
  title: string
  direction: string
  narrative: string
  so_what: string
  evidence: Evidence[]
}
interface Weekly {
  week: string
  start: string
  end: string
  headline: string
  summary: string
  trends: WeeklyTrend[]
  watch_next: string[]
  top_papers: TrendPaper[]
  videos: TrendVideo[]
  weeks: string[]
}

const EV_LABEL: Record<Evidence['type'], string> = { news: '新聞', paper: '論文', video: '影片', repo: '專案' }
const DIR_TONE: Record<string, string> = { 升溫: 'up', 持續: 'flat', 降溫: 'down' }

export default function WeeklyReport({ api }: { api: string }) {
  const [week, setWeek] = useState<string>('')
  const [data, setData] = useState<Weekly | null>(null)
  const [state, setState] = useState<'loading' | 'ready' | 'empty' | 'error'>('loading')

  useEffect(() => {
    let alive = true
    setState('loading')
    fetch(`${api}/digest/weekly${week ? `?week=${week}` : ''}`)
      .then((r) => r.json().then((j) => ({ ok: r.ok, j })))
      .then(({ ok, j }) => {
        if (!alive) return
        if (ok) { setData(j); setState('ready') } else { setData(null); setState(j?.weeks ? 'empty' : 'error') }
      })
      .catch(() => { if (alive) setState('error') })
    return () => { alive = false }
  }, [api, week])

  if (state === 'loading') {
    return <div className="ain-state"><div className="loading-spinner" style={{ margin: '0 auto 16px' }} />載入週報…</div>
  }
  if (state === 'empty') {
    return <div className="ain-state">還沒有週報。每週日 digest 跑完會自動產生，也可以手動跑 horizon 的 weekly.py。</div>
  }
  if (state === 'error' || !data) return <div className="ain-state ain-error">週報載入失敗。</div>

  return (
    <div className="ain-rep ain-wk">
      <header className="ain-rep-head ain-wk-head">
        <div>
          <h1 className="ain-rep-date">AI 趨勢週報 <span>{data.start} ~ {data.end}</span></h1>
          <p className="ain-wk-headline">{data.headline}</p>
        </div>
        {data.weeks.length > 1 && (
          <select className="ain-wk-select" value={data.week} onChange={(e) => setWeek(e.target.value)} aria-label="選擇週次">
            {data.weeks.map((w) => <option key={w} value={w}>{w}</option>)}
          </select>
        )}
      </header>

      <section className="ain-rep-syn">
        <p className="ain-wk-summary">{data.summary}</p>
        {data.watch_next.length > 0 && (
          <>
            <h3 className="ain-rep-h3">下週要盯</h3>
            <ul className="ain-brief-points">{data.watch_next.map((w, i) => <li key={i}>{w}</li>)}</ul>
          </>
        )}
      </section>

      <h2 className="ain-rep-h2">本週趨勢線<span>{data.trends.length} 條</span></h2>
      <ol className="ain-wk-trends">
        {data.trends.map((t, i) => (
          <li key={i} className="ain-wk-trend">
            <div className="ain-wk-trend-head">
              <span className="ain-rep-num">{i + 1}</span>
              <h3>{t.title}</h3>
              <span className={`ain-wk-dir ain-wk-dir--${DIR_TONE[t.direction] ?? 'flat'}`}>{t.direction}</span>
            </div>
            <p className="ain-wk-narr">{t.narrative}</p>
            {t.so_what && <p className="ain-rep-why"><span>對你</span>{t.so_what}</p>}
            {t.evidence.length > 0 && (
              <ul className="ain-wk-ev">
                {t.evidence.map((e) => (
                  <li key={e.code}>
                    <span className={`ain-wk-ev-type ain-wk-ev-type--${e.type}`}>{EV_LABEL[e.type]}</span>
                    <a href={e.url} target="_blank" rel="noreferrer">{e.title}</a>
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ol>

      {data.top_papers.length > 0 && (
        <>
          <h2 className="ain-rep-h2">本週最熱論文<span>{data.top_papers.length} 篇</span></h2>
          <ul className="ain-tr-oss ain-wk-list">
            {data.top_papers.map((p) => (
              <li key={p.id}>
                <a href={p.url} target="_blank" rel="noreferrer">{p.zh_title || p.title}</a>
                <span className="ain-tr-num">▲ {p.upvotes}</span>
                {p.one_line && <p>{p.one_line}</p>}
              </li>
            ))}
          </ul>
        </>
      )}

      {data.videos.length > 0 && (
        <>
          <h2 className="ain-rep-h2">本週影片筆記<span>{data.videos.length} 篇</span></h2>
          <ul className="ain-wk-videos">
            {data.videos.map((v) => (
              <li key={v.key}>
                <span className="ain-tr-channel">{v.channel}</span>
                <a href={alphaNoteUrl(v.key)} target="_blank" rel="noreferrer">{v.title}</a>
              </li>
            ))}
          </ul>
        </>
      )}

      <footer className="ain-footer">{data.week} 週報</footer>
    </div>
  )
}
