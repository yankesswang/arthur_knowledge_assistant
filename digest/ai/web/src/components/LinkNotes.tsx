import { useCallback, useEffect, useState } from 'react'
import { obsidianLink } from './PaperNotes'

// ── 貼連結產生筆記（horizon/link_notes.py，/api/notes/*）──
// 文章：claude -p 照 arthur_knowledge_assistant 的 instructions 寫筆記；論文：轉給 /paper-note。
// 一次只跑一篇（跟論文「生成筆記」共用排隊），所以這裡只負責送出＋看進度。

interface Job {
  id: string
  kind: 'article' | 'paper'
  url: string
  title: string
  status: 'queued' | 'running' | 'done' | 'failed' | 'limited' | 'none'
  note_path?: string
  error?: string
  resets_at?: number
  queued_at?: number
}

const STATUS_LABEL: Record<Job['status'], string> = {
  queued: '排隊中', running: '產生中', done: '完成', failed: '失敗', limited: '額度用完', none: '未開始',
}

const fmtTime = (s?: number) =>
  s ? new Date(s * 1000).toLocaleString('zh-TW', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }) : ''

// compact：放在 AI 收藏庫頂端的精簡版，只顯示輸入框和最近 3 筆
export default function LinkNotes({ api, compact = false }: { api: string; compact?: boolean }) {
  const [jobs, setJobs] = useState<Job[] | null>(null)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)

  const reload = useCallback(() => {
    fetch(`${api}/notes/jobs`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (d) setJobs(d.jobs) })
      .catch(() => {})
  }, [api])

  useEffect(() => { reload() }, [reload])
  // 有工作在跑就每 5 秒刷新；全部結束就停
  const active = jobs?.some((j) => j.status === 'queued' || j.status === 'running')
  useEffect(() => {
    if (!active) return
    const t = setInterval(reload, 5000)
    return () => clearInterval(t)
  }, [active, reload])

  const post = (path: string, body: unknown) =>
    fetch(`${api}/notes/${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then((r) => r.json())

  const submit = async () => {
    if (!text.trim() || busy) return
    setBusy(true)
    setMsg(null)
    try {
      const d = await post('submit', { urls: text })
      if (d.error) { setMsg(d.error); return }
      const bad = (d.results as Job[]).filter((r) => r.status === 'failed' && r.error)
      setMsg(bad.length ? bad.map((r) => `${r.url}：${r.error}`).join('\n') : null)
      if (!bad.length) setText('')
      reload()
    } catch {
      setMsg('送不出去：AI 新聞 API（:1700）沒回應')
    } finally {
      setBusy(false)
    }
  }

  const form = (
    <>
      <div className="ain-ln-form">
        <textarea
          className="ain-sv-search ain-ln-input"
          placeholder={'貼上文章或論文連結 https://...\n一行一個，最多 10 個'}
          value={text}
          rows={compact ? 2 : 3}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) submit() }}
          aria-label="文章或論文連結"
        />
        <button className="ain-tr-note ain-ln-submit" onClick={submit} disabled={busy || !text.trim()}>
          {busy ? '送出中…' : '產生筆記'}
        </button>
      </div>
      {msg && <p className="ain-ln-msg">{msg}</p>}
    </>
  )

  if (compact) {
    const recent = (jobs ?? []).slice(0, 3)
    return (
      <section className="ain-ln-compact" aria-label="貼連結產生筆記">
        <h2 className="ain-ln-compact-h">貼連結產生筆記<span>文章依內容寫成 AI 技術／投資／推文筆記；arXiv 走論文筆記。一次一篇，約 3–10 分鐘</span></h2>
        {form}
        {recent.length > 0 && (
          <ul className="ain-ln-mini">
            {recent.map((j) => (
              <li key={j.id}>
                <span className={`ain-ln-status ain-ln-status--${j.status}`}>{STATUS_LABEL[j.status] ?? j.status}</span>
                {j.status === 'done' && j.note_path
                  ? <a href={obsidianLink(j.note_path)} title="在 Obsidian 開啟">{j.title || j.url}</a>
                  : <a href={j.url} target="_blank" rel="noreferrer">{j.title || j.url}</a>}
                {j.status === 'failed' && j.error && <em>{j.error}</em>}
              </li>
            ))}
          </ul>
        )}
      </section>
    )
  }

  return (
    <div className="ain-rep ain-sv">
      <header className="ain-rep-head">
        <h1 className="ain-rep-date">產生筆記</h1>
        <p className="ain-sv-intro">
          貼上文章或論文連結，背景會幫你整理成 Obsidian 筆記：文章依內容判斷是 AI 技術、投資還是推文，照對應格式寫；
          arXiv／HF Papers 連結走論文筆記流程。一次跑一篇，一篇約 3–10 分鐘。
        </p>
      </header>

      {form}

      {jobs === null ? (
        <div className="ain-state">載入中…</div>
      ) : jobs.length === 0 ? (
        <div className="ain-state">還沒有送過連結。</div>
      ) : (
        <ul className="ain-sv-list ain-ln-list">
          {jobs.map((j) => (
            <li key={j.id} className="ain-sv-card">
              <div className="ain-sv-meta">
                <span className="ain-sv-type">{j.kind === 'paper' ? '論文' : '文章'}</span>
                <span className={`ain-ln-status ain-ln-status--${j.status}`}>{STATUS_LABEL[j.status] ?? j.status}</span>
                <span>{fmtTime(j.queued_at)}</span>
              </div>
              <a className="ain-sv-title" href={j.url} target="_blank" rel="noreferrer">{j.title || j.url}</a>
              <p className="ain-ln-url">{j.url}</p>
              {j.status === 'failed' && j.error && <p className="ain-tr-note-err">{j.error}</p>}
              {j.status === 'limited' && <p className="ain-tr-note-err">Claude 額度用完{j.resets_at ? `，${fmtTime(j.resets_at)} 後可重試` : ''}</p>}
              <div className="ain-tr-actions">
                {j.status === 'done' && j.note_path && (
                  <a className="ain-tr-note ain-tr-note--done" href={obsidianLink(j.note_path)}>在 Obsidian 開啟筆記</a>
                )}
                {(j.status === 'failed' || j.status === 'limited') && (
                  <button className="ain-tr-note" onClick={() => post('retry', { id: j.id }).then(reload)}>重試</button>
                )}
                {j.status !== 'queued' && j.status !== 'running' && (
                  <button className="ain-ln-remove" onClick={() => post('delete', { id: j.id }).then(reload)}>移除紀錄</button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
