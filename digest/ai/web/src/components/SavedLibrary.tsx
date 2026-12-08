import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { NoteButton, obsidianLink, usePaperNotes } from './PaperNotes'

// ── AI 收藏庫（horizon/saved.py，/api/saved）──
// 每日 digest 的東西隔天就被蓋掉；勾「收藏」的會存進中央收藏庫並自動分類。

export type SavedType = 'news' | 'paper' | 'video' | 'repo' | 'model'

export interface SavePayload {
  type: SavedType
  title: string
  url: string
  summary?: string
  source?: string
  digest_date?: string
  paper_id?: string
  claim?: string
  numbers?: string
  verdict?: string
  channel?: string
  note_path?: string
  thumbnail?: string
  image?: string
}

export interface SavedItem extends SavePayload {
  id: string
  saved_at: number
  category: string
  tags: string[]
  note: string
  classified: boolean
}

interface SavedStore {
  items: SavedItem[]
  categories: string[]
  types: Record<string, string>
  isSaved: (url: string) => boolean
  toggle: (p: SavePayload) => void
  update: (id: string, patch: { category?: string; note?: string }) => void
  remove: (id: string) => void
  reload: () => void
}

const SavedCtx = createContext<SavedStore | null>(null)

export function useSavedStore(api: string): SavedStore {
  const [items, setItems] = useState<SavedItem[]>([])
  const [categories, setCategories] = useState<string[]>([])
  const [types, setTypes] = useState<Record<string, string>>({})

  const reload = useCallback(() => {
    fetch(`${api}/saved`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!d) return
        setItems(d.items)
        setCategories(d.categories)
        setTypes(d.types)
      })
      .catch(() => {})
  }, [api])

  useEffect(() => { reload() }, [reload])

  // 新收藏要等背景分類（幾秒），有未分類的就輪詢到分類完
  const pending = items.some((it) => !it.classified)
  useEffect(() => {
    if (!pending) return
    const t = window.setInterval(reload, 4000)
    return () => window.clearInterval(t)
  }, [pending, reload])

  const post = (path: string, body: object) =>
    fetch(`${api}${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

  const byUrl = useMemo(() => new Map(items.map((it) => [it.url, it])), [items])

  return {
    items,
    categories,
    types,
    isSaved: (url) => byUrl.has(url),
    toggle: (p) => {
      const cur = byUrl.get(p.url)
      if (cur) {
        setItems((xs) => xs.filter((x) => x.id !== cur.id))
        post('/saved/delete', { id: cur.id }).finally(reload)
      } else {
        // 先樂觀顯示「已收藏」，伺服器回來再換成正式資料
        setItems((xs) => [{ ...p, id: `tmp-${p.url}`, saved_at: Date.now() / 1000, category: '', tags: [], note: '', classified: false }, ...xs])
        post('/saved', p).finally(reload)
      }
    },
    update: (id, patch) => {
      setItems((xs) => xs.map((x) => (x.id === id ? { ...x, ...patch, classified: true } : x)))
      post('/saved/update', { id, ...patch }).finally(reload)
    },
    remove: (id) => {
      setItems((xs) => xs.filter((x) => x.id !== id))
      post('/saved/delete', { id }).finally(reload)
    },
    reload,
  }
}

export const SavedProvider = SavedCtx.Provider

export function SaveButton({ payload }: { payload: SavePayload }) {
  const store = useContext(SavedCtx)
  if (!store) return null
  const saved = store.isSaved(payload.url)
  return (
    <button
      className={`ain-save${saved ? ' ain-save--on' : ''}`}
      onClick={(e) => { e.preventDefault(); e.stopPropagation(); store.toggle(payload) }}
      aria-pressed={saved}
      title={saved ? '已在收藏庫，再按一次取消' : '收進中央收藏庫並自動分類'}
    >
      {saved ? '已收藏' : '收藏'}
    </button>
  )
}

// ── 收藏分頁 ─────────────────────────────────────────────────────────────────

function SavedCard({ it, store, note, onNote }: {
  it: SavedItem
  store: SavedStore
  note?: Parameters<typeof NoteButton>[0]['st']
  onNote: () => void
}) {
  const [draft, setDraft] = useState(it.note)
  useEffect(() => setDraft(it.note), [it.note])
  const date = new Date(it.saved_at * 1000)
  return (
    <li className="ain-sv-card">
      <div className="ain-sv-meta">
        <span className="ain-sv-type">{store.types[it.type] ?? it.type}</span>
        {it.verdict && <span className="ain-sv-verdict">{it.verdict}</span>}
        <span>{it.source || it.channel}</span>
        <span>{`${date.getMonth() + 1}/${date.getDate()} 收藏`}</span>
      </div>
      <a className="ain-sv-title" href={it.url} target="_blank" rel="noreferrer">{it.title}</a>
      {(it.claim || it.summary) && <p className="ain-sv-line">{it.claim || it.summary}</p>}
      {it.numbers && <p className="ain-sv-num">{it.numbers}</p>}
      {it.tags.length > 0 && (
        <div className="ain-sv-tags">{it.tags.map((t) => <span key={t}>{t}</span>)}</div>
      )}
      <textarea
        className="ain-sv-note"
        placeholder="備註：為什麼收這則、想拿來做什麼"
        aria-label="備註"
        value={draft}
        rows={draft ? 2 : 1}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => { if (draft !== it.note) store.update(it.id, { note: draft }) }}
      />
      <div className="ain-sv-actions">
        <label className="ain-sv-cat">
          <span>分類</span>
          <select
            value={it.category || ''}
            onChange={(e) => store.update(it.id, { category: e.target.value })}
            disabled={!it.classified && !it.category}
          >
            {!it.category && <option value="">分類中…</option>}
            {store.categories.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
        {it.note_path && <a href={obsidianLink(it.note_path)}>Obsidian 筆記</a>}
        {it.type === 'paper' && it.paper_id && <NoteButton st={note} onStart={onNote} />}
        <button className="ain-sv-remove" onClick={() => store.remove(it.id)}>移除</button>
      </div>
    </li>
  )
}

export function SavedLibrary({ api }: { api: string }) {
  const store = useContext(SavedCtx)
  const [type, setType] = useState<string>('all')
  const [cat, setCat] = useState<string>('all')
  const [q, setQ] = useState('')
  const paperIds = (store?.items ?? []).filter((it) => it.type === 'paper' && it.paper_id).map((it) => it.paper_id!)
  const { notes, start } = usePaperNotes(api, paperIds)

  if (!store) return null
  const needle = q.trim().toLowerCase()
  const shown = store.items.filter((it) =>
    (type === 'all' || it.type === type) &&
    (cat === 'all' || (it.category || '其他') === cat) &&
    (!needle || [it.title, it.summary, it.claim, it.note, ...it.tags].join(' ').toLowerCase().includes(needle)))
  const groups = store.categories
    .map((c) => ({ c, rows: shown.filter((it) => (it.category || '其他') === c || (!it.category && c === '其他')) }))
    .filter((g) => g.rows.length)
  const countBy = (c: string) => store.items.filter((it) => (it.category || '其他') === c).length

  return (
    <div className="ain-rep ain-sv">
      <header className="ain-rep-head">
        <h1 className="ain-rep-date">收藏庫 <span>{store.items.length} 則</span></h1>
        <p className="ain-sv-intro">在日報裡按「收藏」就會存到這裡並自動分類，不會隨每天的新內容被洗掉。也同步到 Obsidian「AI Knowledge/AI 收藏庫.md」。</p>
      </header>

      {store.items.length === 0 ? (
        <div className="ain-state">還沒有收藏。到「完整報告」裡，在想留下的新聞、論文、影片或專案旁按「收藏」。</div>
      ) : (
        <>
          <div className="ain-sv-filters">
            <input className="ain-sv-search" placeholder="搜尋標題、摘要、標籤、備註" value={q} onChange={(e) => setQ(e.target.value)} aria-label="搜尋收藏" />
            <div className="ain-sv-chips" role="group" aria-label="類型">
              {['all', ...Object.keys(store.types)].map((t) => (
                <button key={t} className={`ain-cat-chip${type === t ? ' active' : ''}`} onClick={() => setType(t)}>
                  {t === 'all' ? '全部類型' : store.types[t]}
                </button>
              ))}
            </div>
            <div className="ain-sv-chips" role="group" aria-label="分類">
              <button className={`ain-cat-chip${cat === 'all' ? ' active' : ''}`} onClick={() => setCat('all')}>全部分類</button>
              {store.categories.filter((c) => countBy(c)).map((c) => (
                <button key={c} className={`ain-cat-chip${cat === c ? ' active' : ''}`} onClick={() => setCat(c)}>
                  {c}<span className="ain-cat-count">{countBy(c)}</span>
                </button>
              ))}
            </div>
          </div>

          {groups.length === 0 && <div className="ain-state">沒有符合條件的收藏。</div>}
          {groups.map((g) => (
            <section key={g.c} className="ain-rep-cat">
              <h2 className="ain-rep-h2">{g.c}<span>{g.rows.length} 則</span></h2>
              <ul className="ain-sv-list">
                {g.rows.map((it) => (
                  <SavedCard key={it.id} it={it} store={store}
                    note={it.paper_id ? notes[it.paper_id] : undefined}
                    onNote={() => it.paper_id && start(it.paper_id, it.title)} />
                ))}
              </ul>
            </section>
          ))}
        </>
      )}
    </div>
  )
}
