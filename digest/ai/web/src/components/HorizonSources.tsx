import { useEffect, useState } from 'react'
import AIDigestFlow from './AIDigestFlow'
import { API } from './AINewsDigest'

interface SubredditRow {
  subreddit: string
  enabled: boolean
  sort: string
  time_filter: string
  fetch_limit: number
  min_score: number
}

interface RSSFeed {
  name: string
  url: string
  enabled: boolean
  category: string
  max_items?: number
  keywords?: string[]
}

interface HorizonConfig {
  version: string
  ai: Record<string, unknown>
  sources: {
    hackernews: { enabled: boolean; fetch_top_stories: number; min_score: number }
    reddit: { enabled: boolean; subreddits: SubredditRow[]; users: string[]; fetch_comments: number }
    rss: RSSFeed[]
    ossinsight: { enabled: boolean; period: string; languages: string[]; keywords: string[]; min_stars: number; max_items: number }
  }
  filtering: { ai_score_threshold: number; time_window_hours: number }
  output?: Record<string, unknown>
}

interface PromptTraceEntry {
  runId: string
  timestamp: string
  stage: 'scoring' | 'summary' | 'highlights'
  model: string
  prompt: string
  meta: Record<string, unknown>
}

interface PromptTrace {
  path: string | null
  updated_at: number | null
  entries: PromptTraceEntry[]
}

const API_URL = `${API}/config`
const PROMPTS_URL = 'http://127.0.0.1:1700/api/prompts'
const SORT_OPTIONS = ['hot', 'new', 'top', 'rising']
const PERIOD_OPTIONS = ['past_24_hours', 'past_7_days', 'past_28_days']
const CATEGORY_OPTIONS = ['ai-ml', 'ai-tools', 'engineering', 'product', 'research', 'agent', 'official', 'releases', 'zh-media']
const SORT_LABELS: Record<string, string> = {
  hot: '熱門',
  new: '最新',
  top: '最高分',
  rising: '上升中',
}
const PERIOD_LABELS: Record<string, string> = {
  past_24_hours: '過去 24 小時',
  past_7_days: '過去 7 天',
  past_28_days: '過去 28 天',
}
const CATEGORY_LABELS: Record<string, string> = {
  'ai-ml': 'AI / 機器學習',
  'ai-tools': 'AI 工具',
  engineering: '工程',
  product: '產品',
  research: '研究',
  agent: 'Agent',
  official: '官方',
  releases: '版本發布',
  'zh-media': '中文媒體',
}

interface Props { onClose: () => void }

function Toggle({ checked, onChange }: { checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="hz-toggle">
      <input type="checkbox" checked={checked} onChange={e => onChange(e.target.checked)} />
      <span className="hz-slider" />
    </label>
  )
}

function BackIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 14 14" fill="none">
      <path d="M9 2L4 7l5 5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

export default function HorizonSources({ onClose }: Props) {
  const [config, setConfig] = useState<HorizonConfig | null>(null)
  const [promptTrace, setPromptTrace] = useState<PromptTrace | null>(null)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [newSub, setNewSub] = useState({ subreddit: '', sort: 'hot', fetch_limit: 15, min_score: 20 })
  const [newRss, setNewRss] = useState({ name: '', url: '', category: 'ai-ml' })
  const [newKeyword, setNewKeyword] = useState('')
  const [newLang, setNewLang] = useState('')

  useEffect(() => {
    fetch(API_URL)
      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json() })
      .then((data: HorizonConfig) => setConfig(data))
      .catch(() => setError('無法連線到 AI Digest 來源設定 API（port 1700）。請先啟動 AI Digest config API。'))
  }, [])

  useEffect(() => {
    fetch(PROMPTS_URL)
      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json() })
      .then((data: PromptTrace) => setPromptTrace(data))
      .catch(() => {/* flow shows its own empty state */})
  }, [])

  const update = (fn: (c: HorizonConfig) => HorizonConfig) => {
    setConfig(prev => prev ? fn(prev) : prev)
    setDirty(true)
    setSaved(false)
  }

  const save = async () => {
    if (!config) return
    setSaving(true)
    setError('')
    try {
      const r = await fetch(API_URL, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(config, null, 2),
      })
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      setDirty(false)
      setSaved(true)
      setTimeout(() => setSaved(false), 2500)
    } catch (e) {
      setError(`儲存失敗：${e}`)
    } finally {
      setSaving(false)
    }
  }

  const addSubreddit = () => {
    if (!newSub.subreddit.trim()) return
    update(c => ({
      ...c,
      sources: {
        ...c.sources,
        reddit: {
          ...c.sources.reddit,
          subreddits: [...c.sources.reddit.subreddits, {
            subreddit: newSub.subreddit.trim().replace(/^r\//, ''),
            enabled: true, sort: newSub.sort, time_filter: 'day',
            fetch_limit: newSub.fetch_limit, min_score: newSub.min_score,
          }],
        },
      },
    }))
    setNewSub({ subreddit: '', sort: 'hot', fetch_limit: 15, min_score: 20 })
  }

  const addRssFeed = () => {
    if (!newRss.name.trim() || !newRss.url.trim()) return
    update(c => ({
      ...c,
      sources: { ...c.sources, rss: [...c.sources.rss, { name: newRss.name.trim(), url: newRss.url.trim(), enabled: true, category: newRss.category }] },
    }))
    setNewRss({ name: '', url: '', category: 'ai-ml' })
  }

  const pushKeyword = () => {
    if (!newKeyword.trim()) return
    update(c => ({ ...c, sources: { ...c.sources, ossinsight: { ...c.sources.ossinsight, keywords: [...c.sources.ossinsight.keywords, newKeyword.trim()] } } }))
    setNewKeyword('')
  }

  const pushLang = () => {
    if (!newLang.trim()) return
    update(c => ({ ...c, sources: { ...c.sources, ossinsight: { ...c.sources.ossinsight, languages: [...c.sources.ossinsight.languages, newLang.trim()] } } }))
    setNewLang('')
  }

  const updateHN = <K extends keyof HorizonConfig['sources']['hackernews']>(
    key: K, val: HorizonConfig['sources']['hackernews'][K]
  ) => update(c => ({ ...c, sources: { ...c.sources, hackernews: { ...c.sources.hackernews, [key]: val } } }))

  const updateOSS = <K extends keyof HorizonConfig['sources']['ossinsight']>(
    key: K, val: HorizonConfig['sources']['ossinsight'][K]
  ) => update(c => ({ ...c, sources: { ...c.sources, ossinsight: { ...c.sources.ossinsight, [key]: val } } }))

  const updateSub = (i: number, patch: Partial<SubredditRow>) => update(c => ({
    ...c,
    sources: {
      ...c.sources,
      reddit: { ...c.sources.reddit, subreddits: c.sources.reddit.subreddits.map((s, j) => j === i ? { ...s, ...patch } : s) },
    },
  }))

  const totalEnabled = config
    ? (config.sources.hackernews.enabled ? 1 : 0)
      + config.sources.reddit.subreddits.filter(s => s.enabled && config.sources.reddit.enabled).length
      + config.sources.rss.filter(f => f.enabled).length
      + (config.sources.ossinsight.enabled ? 1 : 0)
    : 0

  const totalSources = config
    ? 1 + config.sources.reddit.subreddits.length + config.sources.rss.length + 1
    : 0

  return (
    <div className="frame-wrapper automation-wrapper">
      <div className="frame-topbar">
        <button className="frame-back" onClick={onClose}>
          <BackIcon />
          <span>返回</span>
        </button>
        <div className="frame-breadcrumb">
          <span className="frame-glyph">◈</span>
          <span className="frame-app-name">AI Digest</span>
          <span className="frame-sep">-</span>
          <span className="frame-tagline">摘要來源管理</span>
        </div>
        <div className="frame-actions">
          {config && (
            <span className="frame-status">{totalEnabled} / {totalSources} 個來源已啟用</span>
          )}
          {error && <span className="hz-topbar-err">{error}</span>}
          <button
            className={`hz-save-btn${saved ? ' saved' : ''}`}
            disabled={saving || !dirty || !config}
            onClick={save}
          >
            {saving ? '儲存中...' : saved ? '已儲存' : '儲存設定'}
          </button>
        </div>
      </div>

      {!config ? (
        <div className="hz-loading">
          {error
            ? <div className="hz-error-block">{error}</div>
            : <><div className="loading-spinner" style={{ margin: '0 auto 16px' }} /><div>載入設定中...</div></>
          }
        </div>
      ) : (
        <div className="automation-content sdf-scroll">

          <AIDigestFlow prompts={promptTrace} />

          <div className="hz-grid">

          {/* ── HackerNews ── */}
          <section className="hz-section">
            <div className="hz-section-head">
              <div className="hz-section-left">
                <span className="hz-section-icon">HN</span>
                <span className="hz-section-title">Hacker News</span>
              </div>
              <Toggle checked={config.sources.hackernews.enabled} onChange={v => updateHN('enabled', v)} />
            </div>
            <div className="hz-body">
              <div className="hz-fields">
                <div className="hz-field">
                  <span className="hz-field-label">熱門文章數</span>
                  <input type="number" min={1} max={100} value={config.sources.hackernews.fetch_top_stories}
                    onChange={e => updateHN('fetch_top_stories', +e.target.value || 30)} />
                </div>
                <div className="hz-field">
                  <span className="hz-field-label">最低分數</span>
                  <input type="number" min={0} value={config.sources.hackernews.min_score}
                    onChange={e => updateHN('min_score', +e.target.value || 0)} />
                </div>
              </div>
            </div>
          </section>

          {/* ── Reddit ── */}
          <section className="hz-section">
            <div className="hz-section-head">
              <div className="hz-section-left">
                <span className="hz-section-icon">RD</span>
                <span className="hz-section-title">Reddit</span>
                <span className="hz-section-count">
                  {config.sources.reddit.subreddits.filter(s => s.enabled).length}/{config.sources.reddit.subreddits.length}
                </span>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                <label className="hz-inline-field">
                  <span className="hz-field-label">留言數</span>
                  <input type="number" min={0} max={20} className="hz-input-sm" style={{ width: 52 }}
                    value={config.sources.reddit.fetch_comments}
                    onChange={e => update(c => ({ ...c, sources: { ...c.sources, reddit: { ...c.sources.reddit, fetch_comments: +e.target.value || 0 } } }))} />
                </label>
                <Toggle checked={config.sources.reddit.enabled}
                  onChange={v => update(c => ({ ...c, sources: { ...c.sources, reddit: { ...c.sources.reddit, enabled: v } } }))} />
              </div>
            </div>
            <div className="hz-body">
              <table className="hz-table">
                <thead>
                  <tr>
                    <th className="hz-th">Subreddit</th>
                    <th className="hz-th">啟用</th>
                    <th className="hz-th">排序</th>
                    <th className="hz-th">數量</th>
                    <th className="hz-th">最低分數</th>
                    <th className="hz-th"></th>
                  </tr>
                </thead>
                <tbody>
                  {config.sources.reddit.subreddits.map((sub, i) => (
                    <tr key={i} className="hz-tr">
                      <td className="hz-td"><span className="hz-sub-name">r/{sub.subreddit}</span></td>
                      <td className="hz-td">
                        <Toggle checked={sub.enabled} onChange={v => updateSub(i, { enabled: v })} />
                      </td>
                      <td className="hz-td">
                        <select className="hz-select-sm" value={sub.sort} onChange={e => updateSub(i, { sort: e.target.value })}>
                          {SORT_OPTIONS.map(o => <option key={o} value={o}>{SORT_LABELS[o]}</option>)}
                        </select>
                      </td>
                      <td className="hz-td">
                        <input type="number" min={1} max={50} className="hz-input-sm"
                          value={sub.fetch_limit} onChange={e => updateSub(i, { fetch_limit: +e.target.value || 1 })} />
                      </td>
                      <td className="hz-td">
                        <input type="number" min={0} className="hz-input-sm"
                          value={sub.min_score} onChange={e => updateSub(i, { min_score: +e.target.value || 0 })} />
                      </td>
                      <td className="hz-td">
                        <button className="hz-del"
                          onClick={() => update(c => ({ ...c, sources: { ...c.sources, reddit: { ...c.sources.reddit, subreddits: c.sources.reddit.subreddits.filter((_, j) => j !== i) } } }))}
                        >×</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="hz-add-form">
                <input placeholder="subreddit 名稱" style={{ width: 140 }}
                  value={newSub.subreddit} onChange={e => setNewSub(p => ({ ...p, subreddit: e.target.value }))}
                  onKeyDown={e => e.key === 'Enter' && addSubreddit()} />
                <select value={newSub.sort} onChange={e => setNewSub(p => ({ ...p, sort: e.target.value }))}>
                  {SORT_OPTIONS.map(o => <option key={o} value={o}>{SORT_LABELS[o]}</option>)}
                </select>
                <input type="number" min={1} placeholder="數量" style={{ width: 60 }}
                  value={newSub.fetch_limit} onChange={e => setNewSub(p => ({ ...p, fetch_limit: +e.target.value || 15 }))} />
                <input type="number" min={0} placeholder="最低分" style={{ width: 76 }}
                  value={newSub.min_score} onChange={e => setNewSub(p => ({ ...p, min_score: +e.target.value || 0 }))} />
                <button className="hz-add-btn" disabled={!newSub.subreddit.trim()} onClick={addSubreddit}>+ 新增</button>
              </div>
            </div>
          </section>

          {/* ── RSS Feeds ── */}
          <section className="hz-section">
            <div className="hz-section-head">
              <div className="hz-section-left">
                <span className="hz-section-icon">RS</span>
                <span className="hz-section-title">RSS 訂閱來源</span>
                <span className="hz-section-count">
                  {config.sources.rss.filter(f => f.enabled).length}/{config.sources.rss.length}
                </span>
              </div>
            </div>
            <div className="hz-body">
              {config.sources.rss.map((feed, i) => (
                <div key={i} className="hz-rss-row">
                  <Toggle checked={feed.enabled}
                    onChange={v => update(c => ({ ...c, sources: { ...c.sources, rss: c.sources.rss.map((f, j) => j === i ? { ...f, enabled: v } : f) } }))} />
                  <span className="hz-rss-name">{feed.name}</span>
                  <span className={`hz-cat ${feed.category}`}>{CATEGORY_LABELS[feed.category] || feed.category}</span>
                  <span className="hz-rss-url" title={feed.url}>{feed.url}</span>
                  <button className="hz-del"
                    onClick={() => update(c => ({ ...c, sources: { ...c.sources, rss: c.sources.rss.filter((_, j) => j !== i) } }))}
                  >×</button>
                </div>
              ))}
              <div className="hz-add-form" style={{ marginTop: 12 }}>
                <input placeholder="名稱" style={{ width: 130 }}
                  value={newRss.name} onChange={e => setNewRss(p => ({ ...p, name: e.target.value }))} />
                <input placeholder="RSS 網址" style={{ width: 260 }}
                  value={newRss.url} onChange={e => setNewRss(p => ({ ...p, url: e.target.value }))}
                  onKeyDown={e => e.key === 'Enter' && addRssFeed()} />
                <select value={newRss.category} onChange={e => setNewRss(p => ({ ...p, category: e.target.value }))}>
                  {CATEGORY_OPTIONS.map(o => <option key={o} value={o}>{CATEGORY_LABELS[o]}</option>)}
                </select>
                <button className="hz-add-btn" disabled={!newRss.name.trim() || !newRss.url.trim()} onClick={addRssFeed}>
                  + 新增來源
                </button>
              </div>
            </div>
          </section>

          {/* ── GitHub 新爆紅（設定 key 沿用 ossinsight；OSS Insight 排行已停服，後端改用 GitHub 搜尋）── */}
          <section className="hz-section">
            <div className="hz-section-head">
              <div className="hz-section-left">
                <span className="hz-section-icon">GI</span>
                <span className="hz-section-title">GitHub 新爆紅（期間內新建、依星數）</span>
              </div>
              <Toggle checked={config.sources.ossinsight.enabled} onChange={v => updateOSS('enabled', v)} />
            </div>
            <div className="hz-body">
              <div className="hz-fields">
                <div className="hz-field">
                  <span className="hz-field-label">新建於</span>
                  <select value={config.sources.ossinsight.period} onChange={e => updateOSS('period', e.target.value)}>
                    {PERIOD_OPTIONS.map(o => <option key={o} value={o}>{PERIOD_LABELS[o]}</option>)}
                  </select>
                </div>
                <div className="hz-field">
                  <span className="hz-field-label">最低星數</span>
                  <input type="number" min={0} value={config.sources.ossinsight.min_stars}
                    onChange={e => updateOSS('min_stars', +e.target.value || 0)} />
                </div>
                <div className="hz-field">
                  <span className="hz-field-label">最大筆數</span>
                  <input type="number" min={1} value={config.sources.ossinsight.max_items}
                    onChange={e => updateOSS('max_items', +e.target.value || 1)} />
                </div>
              </div>

              <div style={{ marginTop: 16 }}>
                <div className="hz-field-label" style={{ marginBottom: 8 }}>關鍵字</div>
                <div className="hz-tag-list">
                  {config.sources.ossinsight.keywords.map((kw, i) => (
                    <span key={i} className="hz-tag">
                      {kw}
                      <button className="hz-tag-del"
                        onClick={() => updateOSS('keywords', config.sources.ossinsight.keywords.filter((_, j) => j !== i))}>×</button>
                    </span>
                  ))}
                  <input className="hz-tag-input" placeholder="+ 關鍵字" value={newKeyword}
                    onChange={e => setNewKeyword(e.target.value)}
                    onKeyDown={e => e.key === 'Enter' && pushKeyword()} />
                </div>
              </div>

              <div style={{ marginTop: 12 }}>
                <div className="hz-field-label" style={{ marginBottom: 8 }}>語言</div>
                <div className="hz-tag-list">
                  {config.sources.ossinsight.languages.map((lang, i) => (
                    <span key={i} className="hz-tag">
                      {lang}
                      <button className="hz-tag-del"
                        onClick={() => updateOSS('languages', config.sources.ossinsight.languages.filter((_, j) => j !== i))}>×</button>
                    </span>
                  ))}
                  <input className="hz-tag-input" placeholder="+ 語言" value={newLang}
                    onChange={e => setNewLang(e.target.value)}
                    onKeyDown={e => e.key === 'Enter' && pushLang()} />
                </div>
              </div>
            </div>
          </section>

          {/* ── Filtering ── */}
          <section className="hz-section">
            <div className="hz-section-head">
              <div className="hz-section-left">
                <span className="hz-section-icon">FL</span>
                <span className="hz-section-title">篩選設定</span>
              </div>
            </div>
            <div className="hz-body">
              <div className="hz-fields">
                <div className="hz-field">
                  <span className="hz-field-label">AI 評分門檻（/ 10）</span>
                  <input type="number" min={0} max={10} step={0.1} value={config.filtering.ai_score_threshold}
                    onChange={e => update(c => ({ ...c, filtering: { ...c.filtering, ai_score_threshold: +e.target.value || 6 } }))} />
                </div>
                <div className="hz-field">
                  <span className="hz-field-label">時間窗口（小時）</span>
                  <input type="number" min={1} value={config.filtering.time_window_hours}
                    onChange={e => update(c => ({ ...c, filtering: { ...c.filtering, time_window_hours: +e.target.value || 24 } }))} />
                </div>
              </div>
            </div>
          </section>

          </div>
        </div>
      )}
    </div>
  )
}
