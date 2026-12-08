import { useEffect, useState } from 'react'

export const obsidianLink = (path: string) => `obsidian://open?path=${encodeURIComponent(path)}`

// ── 一鍵產生論文筆記（api_server → paper_notes.py → claude -p /paper-note）──
export interface NoteStatus {
  id: string
  status: 'none' | 'queued' | 'running' | 'done' | 'failed' | 'limited'
  note_path?: string
  error?: string
  resets_at?: number
}
type NoteMap = Record<string, NoteStatus>

export function usePaperNotes(api: string, ids: string[]) {
  const [notes, setNotes] = useState<NoteMap>({})
  const key = ids.join(',')
  const busy = Object.values(notes).some((n) => n.status === 'queued' || n.status === 'running')

  useEffect(() => {
    if (!key) return
    let alive = true
    const load = () => fetch(`${api}/papers/notes?ids=${key}`)
      .then((r) => (r.ok ? r.json() : {}))
      .then((d: NoteMap) => { if (alive) setNotes(d) })
      .catch(() => {})
    load()
    // 有筆記在排隊或生成中才輪詢，生成一篇大約 3–5 分鐘
    const timer = busy ? window.setInterval(load, 8000) : undefined
    return () => { alive = false; if (timer) window.clearInterval(timer) }
  }, [api, key, busy])

  const start = (id: string, title: string) => {
    setNotes((m) => ({ ...m, [id]: { id, status: 'queued' } }))
    fetch(`${api}/papers/note?id=${encodeURIComponent(id)}&title=${encodeURIComponent(title)}`, { method: 'POST' })
      .then((r) => r.json())
      .then((st: NoteStatus) => setNotes((m) => ({ ...m, [id]: st })))
      .catch(() => setNotes((m) => ({ ...m, [id]: { id, status: 'failed', error: '連不到伺服器' } })))
  }
  return { notes, start }
}

const hhmm = (epoch?: number) => {
  if (!epoch) return ''
  const d = new Date(epoch * 1000)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

export function NoteButton({ st, onStart }: { st?: NoteStatus; onStart: () => void }) {
  const s = st?.status ?? 'none'
  if (s === 'done' && st?.note_path) {
    return <a className="ain-tr-note ain-tr-note--done" href={obsidianLink(st.note_path)}>在 Obsidian 開啟筆記</a>
  }
  if (s === 'queued') return <span className="ain-tr-note ain-tr-note--busy">排隊中…</span>
  if (s === 'running') return <span className="ain-tr-note ain-tr-note--busy">生成中，約 3–5 分鐘…</span>
  if (s === 'limited') {
    return (
      <button className="ain-tr-note" onClick={onStart} title="Claude 額度用完，重置後再按一次">
        額度用完{st?.resets_at ? `，${hhmm(st.resets_at)} 後` : '，稍後'}重試
      </button>
    )
  }
  return (
    <button className="ain-tr-note" onClick={onStart} title={s === 'failed' ? st?.error : '用 paper-note 產生完整論文筆記到 Obsidian'}>
      {s === 'failed' ? '失敗，重試生成筆記' : '生成筆記'}
    </button>
  )
}

