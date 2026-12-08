import { useEffect, useState } from 'react'
import AINewsDigest from './components/AINewsDigest'
import AILibrary from './components/AILibrary'
import HorizonSources from './components/HorizonSources'

// 獨立版 AI Digest 檢視器：三個畫面用 hash 切換
//   #news（預設，含 #news/linkedin/... 深層連結）→ 新聞＋論文＋戰情室＋週報＋LinkedIn
//   #library → AI 收藏庫
//   #sources → 來源設定（寫回 horizon data/config.json）
type View = 'home' | 'news' | 'library' | 'sources'

function viewFromHash(): View {
  const h = window.location.hash
  if (h.startsWith('#library')) return 'library'
  if (h.startsWith('#sources')) return 'sources'
  if (h === '#home') return 'home'
  return 'news'
}

export default function App() {
  const [view, setView] = useState<View>(viewFromHash)

  useEffect(() => {
    const onHash = () => setView(viewFromHash())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const go = (v: View) => { window.location.hash = v === 'news' ? '' : v; setView(v) }
  const home = () => go('home')

  if (view === 'news') return <AINewsDigest onClose={home} />
  if (view === 'library') return <AILibrary onClose={home} />
  if (view === 'sources') {
    return (
      <div className="automation-wrapper">
        <div className="automation-content">
          <HorizonSources onClose={home} />
        </div>
      </div>
    )
  }
  return (
    <main className="adw-home">
      <h1>AI Digest</h1>
      <p>每日 AI 新聞、論文與趨勢</p>
      <nav>
        <button onClick={() => go('news')}><b>📰 每日報告</b><span>新聞、研究與趨勢、戰情室、週報、LinkedIn 候選</span></button>
        <button onClick={() => go('library')}><b>🗂 收藏庫</b><span>新聞、論文、影片、開源一站搜尋</span></button>
        <button onClick={() => go('sources')}><b>⚙️ 來源設定</b><span>RSS、評分門檻、AI 模型</span></button>
      </nav>
    </main>
  )
}
