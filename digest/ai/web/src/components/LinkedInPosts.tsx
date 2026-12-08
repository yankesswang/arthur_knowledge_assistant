import { useEffect, useMemo, useState } from 'react'
import './LinkedInPosts.css'

// ── Types mirror horizon/linkedin.py（/api/digest/linkedin）──
type Lang = 'en' | 'zh'
interface PostImageInfo {
  name: string
  kind: '原文圖' | '原文分享圖' | '相關來源圖' | '生成圖卡'
  credit: string
  caption: string
  lang?: Lang
}
interface PostSource {
  key: string
  kind: string
  title: string
  source?: string
  url: string
  meta?: string
  used: boolean
}
interface LinkedInPost {
  title: string
  url: string
  source?: string
  category?: string
  emoji?: string
  angle: string
  why: string
  audience: string
  hook: string
  post_en: string
  post_zh: string
  personal_slot: string
  had_full_article: boolean
  model: string
  images?: PostImageInfo[]
  sources?: PostSource[]
}
interface LinkedInDay {
  date: string
  generated_at: string
  posts: LinkedInPost[]
}

const LINKEDIN_LIMIT = 3000 // LinkedIn 貼文字數上限
const FOLD_CHARS = 210 // 動態牆在「…更多」之前大約顯示的字數（桌機）
const AUTHOR = 'Arthur Wang'
const TAGLINE = 'AI Engineering Notes'

function fmtTime(iso?: string) {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function postImages(post: LinkedInPost, lang: Lang): PostImageInfo[] {
  // 舊資料的 images 是物件，當成沒圖；生成圖卡只顯示目前語言那張
  return (Array.isArray(post.images) ? post.images : []).filter((im) => !im.lang || im.lang === lang)
}

// 截在「…更多」的位置：盡量落在換行或空白，不切斷單字
function foldText(text: string): { head: string; folded: boolean } {
  if (text.length <= FOLD_CHARS + 40) return { head: text, folded: false }
  const slice = text.slice(0, FOLD_CHARS)
  const cut = Math.max(slice.lastIndexOf('\n'), slice.lastIndexOf(' '))
  return { head: slice.slice(0, cut > FOLD_CHARS * 0.6 ? cut : FOLD_CHARS).trimEnd(), folded: true }
}

function useCopied(): [string, (key: string) => void] {
  const [copied, setCopied] = useState('')
  const mark = (key: string) => {
    setCopied(key)
    window.setTimeout(() => setCopied((k) => (k === key ? '' : k)), 1800)
  }
  return [copied, mark]
}

// ── 左欄：LinkedIn 動態牆預覽 ───────────────────────────────────────────

function FeedPreview({ text, images, imgUrl }: { text: string; images: PostImageInfo[]; imgUrl: (n: string) => string }) {
  const [expanded, setExpanded] = useState(false)
  useEffect(() => setExpanded(false), [text])
  const { head, folded } = foldText(text)
  const shown = images.slice(0, 3)

  return (
    <article className="li-feed" aria-label="LinkedIn 預覽">
      <header className="li-feed-author">
        <span className="li-avatar" aria-hidden="true">AW</span>
        <div>
          <div className="li-feed-name">{AUTHOR}</div>
          <div className="li-feed-sub">{TAGLINE}</div>
        </div>
      </header>
      <div className="li-feed-text">
        {expanded || !folded ? text : head}
        {folded && !expanded && (
          <>
            {'… '}
            <button className="li-more" onClick={() => setExpanded(true)}>更多</button>
          </>
        )}
      </div>
      {folded && expanded && (
        <button className="li-more li-more--less" onClick={() => setExpanded(false)}>收合</button>
      )}
      {shown.length > 0 && (
        <div className={`li-feed-media li-feed-media--${shown.length}`}>
          {shown.map((im) => (
            <img key={im.name} src={imgUrl(im.name)} alt={im.caption || im.kind} loading="lazy" />
          ))}
        </div>
      )}
    </article>
  )
}

// ── 右欄：發文工具 ────────────────────────────────────────────────────────

function ImageRow({ im, src }: { im: PostImageInfo; src: string }) {
  const [state, setState] = useState<'' | 'copied' | 'failed'>('')
  // 複製成圖片，在 LinkedIn 發文框直接貼上；瀏覽器不支援就提示改用下載
  const copyImage = () => {
    const blob = fetch(src).then((r) => r.blob())
    navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })])
      .then(() => setState('copied'))
      .catch(() => setState('failed'))
      .finally(() => window.setTimeout(() => setState(''), 1800))
  }
  const generated = im.kind === '生成圖卡'
  return (
    <li className="li-img-row">
      <a className="li-img-thumb" href={src} target="_blank" rel="noreferrer" aria-label={`開啟${im.kind}`}>
        <img src={src} alt="" loading="lazy" />
      </a>
      <div className="li-img-info">
        <span className="li-img-kind">{im.kind}</span>
        <span className="li-img-credit">{generated ? '原文與引用來源都沒有可用的圖' : `出處：${im.credit}`}</span>
      </div>
      <div className="li-img-actions">
        <button className="li-btn li-btn--sm" onClick={copyImage} aria-live="polite">
          {state === 'copied' ? '已複製' : state === 'failed' ? '改用下載' : '複製'}
        </button>
        <a className="li-btn li-btn--sm" href={`${src}&download=1`}>下載</a>
      </div>
    </li>
  )
}

function PostDetail({ post, imgUrl }: { post: LinkedInPost; imgUrl: (n: string) => string }) {
  const [lang, setLang] = useState<Lang>('zh') // 預設中文，要發英文版再切
  const [copied, markCopied] = useCopied()
  const text = lang === 'en' ? post.post_en : post.post_zh
  const images = postImages(post, lang)
  const used = (post.sources || []).filter((s) => s.used)
  const over = text.length > LINKEDIN_LIMIT
  const needsCredit = images.some((im) => im.kind !== '生成圖卡')
  const captioned = images.filter((im) => im.caption)

  const copyText = () => {
    navigator.clipboard.writeText(text).then(() => markCopied('text')).catch(() => { /* 權限被擋：預覽文字仍可手動選取 */ })
  }

  return (
    <div className="li-detail">
      <div className="li-preview-col">
        <FeedPreview text={text} images={images} imgUrl={imgUrl} />
        {captioned.length > 0 && (
          <ul className="li-captions">
            {captioned.map((im) => (
              <li key={im.name}><span>圖 {images.indexOf(im) + 1}</span>{im.caption}</li>
            ))}
          </ul>
        )}
      </div>

      <aside className="li-panel" aria-label="發文工具">
        <section className="li-panel-block">
          <div className="li-seg" role="tablist" aria-label="語言">
            <button role="tab" aria-selected={lang === 'en'} className={lang === 'en' ? 'is-on' : ''} onClick={() => setLang('en')}>English</button>
            <button role="tab" aria-selected={lang === 'zh'} className={lang === 'zh' ? 'is-on' : ''} onClick={() => setLang('zh')}>中文</button>
          </div>
          <button className="li-btn li-btn--primary" onClick={copyText} aria-live="polite">
            {copied === 'text' ? '已複製貼文' : '複製貼文'}
          </button>
          <a className="li-btn li-btn--block" href="https://www.linkedin.com/feed/?shareActive=true" target="_blank" rel="noreferrer">開啟 LinkedIn 發文</a>
          <p className={`li-count${over ? ' is-over' : ''}`}>
            {text.length.toLocaleString()} 字元，{over ? '超過' : ''}上限 {LINKEDIN_LIMIT.toLocaleString()}
          </p>
        </section>

        {images.length > 0 && (
          <section className="li-panel-block">
            <h3 className="li-h3">圖片</h3>
            <ul className="li-img-list">
              {images.map((im) => <ImageRow key={im.name} im={im} src={imgUrl(im.name)} />)}
            </ul>
            {needsCredit && <p className="li-hint">原文圖片貼文時請在內文註明出處。</p>}
          </section>
        )}

        <section className="li-panel-block">
          <h3 className="li-h3">切入角度</h3>
          <p className="li-angle">{post.angle || post.why}</p>
          <dl className="li-facts">
            {post.why && post.angle && <div><dt>選它的理由</dt><dd>{post.why}</dd></div>}
            {post.audience && <div><dt>寫給</dt><dd>{post.audience}</dd></div>}
          </dl>
          {post.personal_slot && (
            <div className="li-callout">
              <span className="li-callout-label">可以補一句自己的經驗</span>
              {post.personal_slot}
            </div>
          )}
          {!post.had_full_article && (
            <div className="li-callout li-callout--warn">
              <span className="li-callout-label">原文抓不到</span>
              這篇只根據摘要寫，發之前請對一下原文。
            </div>
          )}
        </section>

        <section className="li-panel-block">
          <h3 className="li-h3">來源</h3>
          <ul className="li-sources">
            <li>
              <span className="li-tag">原文</span>
              <a href={post.url} target="_blank" rel="noreferrer">{post.source || post.title}</a>
            </li>
            {used.map((s) => (
              <li key={s.key}>
                <span className="li-tag">{s.kind}</span>
                <a href={s.url} target="_blank" rel="noreferrer">{s.title}</a>
                {(s.source || s.meta) && <span className="li-src-meta">{[s.source, s.meta].filter(Boolean).join('，')}</span>}
              </li>
            ))}
          </ul>
        </section>
      </aside>
    </div>
  )
}

// ── 頁面 ──────────────────────────────────────────────────────────────────

function PickTabs({ posts, active, onPick, imgUrl }: {
  posts: LinkedInPost[]; active: number; onPick: (i: number) => void; imgUrl: (n: string) => string
}) {
  return (
    <div className="li-picks" role="tablist" aria-label="今天的候選">
      {posts.map((p, i) => {
        const thumb = postImages(p, 'zh')[0]
        return (
          <button
            key={p.url}
            role="tab"
            aria-selected={i === active}
            className={`li-pick${i === active ? ' is-on' : ''}`}
            onClick={() => onPick(i)}
          >
            <span className="li-pick-thumb">
              {thumb ? <img src={imgUrl(thumb.name)} alt="" loading="lazy" /> : <span>{i + 1}</span>}
            </span>
            <span className="li-pick-text">
              <span className="li-pick-meta">第 {i + 1} 篇{p.category ? `，${p.category}` : ''}</span>
              <span className="li-pick-title">{p.title}</span>
              {p.angle && <span className="li-pick-angle">{p.angle}</span>}
            </span>
          </button>
        )
      })}
    </div>
  )
}

function Skeleton() {
  return (
    <div className="li-page" aria-busy="true" aria-label="載入中">
      <div className="li-skel li-skel--title" />
      <div className="li-picks">{[0, 1, 2].map((i) => <div key={i} className="li-skel li-skel--pick" />)}</div>
      <div className="li-detail">
        <div className="li-skel li-skel--feed" />
        <div className="li-skel li-skel--panel" />
      </div>
    </div>
  )
}

export default function LinkedInPosts({ api, date, initialPost }: { api: string; date: string; initialPost?: number }) {
  const [data, setData] = useState<LinkedInDay | null>(null)
  const [state, setState] = useState<'loading' | 'ready' | 'empty' | 'error'>('loading')
  const [generating, setGenerating] = useState(false)
  const [genError, setGenError] = useState('')
  const [active, setActive] = useState(initialPost ?? 0)

  useEffect(() => {
    let alive = true
    setState('loading')
    setGenError('')
    setActive(initialPost ?? 0)
    fetch(`${api}/digest/linkedin?date=${date}`)
      .then((r) => r.json().then((j) => ({ ok: r.ok, status: r.status, j })))
      .then(({ ok, status, j }) => {
        if (!alive) return
        if (ok) { setData(j); setState('ready') } else { setData(null); setState(status === 404 ? 'empty' : 'error') }
      })
      .catch(() => { if (alive) setState('error') })
    return () => { alive = false }
  }, [api, date, initialPost])

  const generate = () => {
    setGenerating(true)
    setGenError('')
    fetch(`${api}/digest/linkedin/generate?date=${date}`, { method: 'POST' })
      .then((r) => r.json().then((j) => ({ ok: r.ok, j })))
      .then(({ ok, j }) => {
        if (ok && j.posts) { setData(j); setState('ready'); setActive(0) } else setGenError(j.error || '產生失敗')
      })
      .catch(() => setGenError('產生失敗：連不到 API'))
      .finally(() => setGenerating(false))
  }

  const imgDate = data?.date ?? date
  const imgUrl = useMemo(
    () => (name: string) => `${api}/digest/linkedin/image?date=${imgDate}&name=${encodeURIComponent(name)}`,
    [api, imgDate],
  )

  if (state === 'loading') return <Skeleton />
  if (state === 'error') {
    return (
      <div className="li-page">
        <div className="li-empty">
          <h2>LinkedIn 候選載入失敗</h2>
          <p>Horizon API（:1700）可能沒在跑。</p>
        </div>
      </div>
    )
  }

  const post = data && data.posts.length ? data.posts[Math.min(active, data.posts.length - 1)] : null

  return (
    <div className="li-page">
      <header className="li-head">
        <div>
          <h1 className="li-title">LinkedIn 候選</h1>
          <p className="li-sub">{date}{data && `，${fmtTime(data.generated_at)} 產生`}</p>
        </div>
        <button className="li-btn" onClick={generate} disabled={generating}>
          {generating ? '產生中，約 1 分鐘' : data ? '重新產生' : '產生候選'}
        </button>
      </header>
      {genError && <p className="li-error" role="alert">{genError}</p>}

      {!data || !post ? (
        <div className="li-empty">
          <h2>這天還沒有候選</h2>
          <p>每天 digest 跑完會自動挑 3 篇，也可以按右上「產生候選」。</p>
        </div>
      ) : (
        <>
          <PickTabs posts={data.posts} active={active} onPick={setActive} imgUrl={imgUrl} />
          <h2 className="li-post-title">
            <a href={post.url} target="_blank" rel="noreferrer">{post.title}</a>
          </h2>
          <PostDetail key={post.url} post={post} imgUrl={imgUrl} />
        </>
      )}
    </div>
  )
}
