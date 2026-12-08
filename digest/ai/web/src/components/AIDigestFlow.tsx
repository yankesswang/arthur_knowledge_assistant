import { useState } from 'react'

/**
 * AI Digest 端到端流程 — 縱向時間軸（5 大階段），與 Stock Digest 流程同款。
 * 每個階段把對應的實際 Prompt 內嵌進去（點開看全文）。
 * 真實管線：launchd com.golem.daily-digest（07:03）→ ai-digest.sh → `uv run horizon`
 *   → arthur_knowledge_assistant/digest/ai/horizon（orchestrator）
 *   → data/summaries/<date>/ → CNBC「AI 新聞精選」前端讀取
 * Prompt 來源：port 1700 /api/prompts（stage: scoring / summary / highlights）
 */

export interface AIPromptEntry {
  stage: string
  model: string
  prompt: string
  meta?: Record<string, unknown>
}
export interface AIPromptTrace {
  path: string | null
  updated_at: number | null
  entries: AIPromptEntry[]
}

interface Group { label: string; items: string[] }
interface Stage {
  n: string
  title: string
  meta: string
  accent: string
  groups: Group[]
  /** 對應 /api/prompts 的 stage 名稱 */
  promptStages?: string[]
}

// prompt stage 名稱 → 友善標籤
const PROMPT_LABELS: Record<string, string> = {
  scoring: '評分 · Prompt',
  summary: '摘要 · Prompt',
  highlights: '今日必追 · Prompt',
}

const STAGES: Stage[] = [
  {
    n: '1', title: '來源', meta: '並發抓取 · 近 48h', accent: '#f59e0b',
    groups: [
      { label: '📡 RSS ~90', items: ['Karpathy 技術部落格', '官方（OpenAI/Google/HF/NVIDIA）', 'arXiv cs.AI/CL/LG/SE', '版本發布（vLLM/SGLang/Ollama…）'] },
      { label: '💬 社群', items: ['Hacker News', 'Reddit（r/LocalLLaMA…）'] },
      { label: '🐙 GitHub 趨勢', items: ['OSS Insight（star 增長 repo）'] },
    ],
  },
  {
    n: '2', title: '篩選', meta: '降噪 → 留下重要的', accent: '#60a5fa',
    groups: [
      { label: 'AI 評分', items: ['GPT-4o-mini 給每篇 0–10 分', '個人興趣輪廓加權（agent / LLM / 產業）', '離題主題（醫療/生化/硬體）壓分 ≤5'] },
      { label: '門檻過濾', items: ['≥ 6.0 進精選'] },
      { label: '去重', items: ['跨源（同 URL 合併）', '語意（同主題只留最高分）'] },
    ],
    promptStages: ['scoring'],
  },
  {
    n: '3', title: '分析加工', meta: '補背景 · 第 2 次 AI pass', accent: '#a855f7',
    groups: [
      { label: '抽概念', items: ['挑出讀者可能不懂的技術名詞'] },
      { label: '查網路', items: ['搜尋相關報導補上下文'] },
      { label: '補欄位', items: ['whats_new / why_it_matters / background'] },
    ],
  },
  {
    n: '4', title: '輸出', meta: '→ summaries/<date>/ + CNBC 前端', accent: '#22c55e',
    groups: [
      { label: '🔥 今日必追', items: ['跨分類 must-read（依分數排序）'] },
      { label: '📁 分類資料夾', items: ['Agent / 產業動態 / Product / Research / Open-source / 其他…'] },
      { label: '🖥 前端', items: ['AI 新聞精選頭版（去重 + 分類 + 分日期）'] },
    ],
    promptStages: ['summary', 'highlights'],
  },
  {
    n: '5', title: '通知', meta: '萃取重點推播', accent: '#38bdf8',
    groups: [
      { label: '📱 Telegram + LINE', items: ['今日必追重點推送'] },
    ],
  },
]

interface Props { prompts: AIPromptTrace | null }

export default function AIDigestFlow({ prompts }: Props) {
  const [open, setOpen] = useState(true)
  const [openPrompt, setOpenPrompt] = useState<string | null>(null)

  const promptsFor = (s: Stage): AIPromptEntry[] => {
    if (!s.promptStages || !prompts) return []
    const order = s.promptStages
    // 每個 stage 只取第一筆（scoring 有多個 batch，取第一個代表）
    const seen = new Set<string>()
    return prompts.entries
      .filter(e => order.includes(e.stage))
      .filter(e => (seen.has(e.stage) ? false : (seen.add(e.stage), true)))
      .sort((a, b) => order.indexOf(a.stage) - order.indexOf(b.stage))
  }

  return (
    <section className="sdf">
      <button className="sdf-head" onClick={() => setOpen(o => !o)}>
        <span className="sdf-head-left">
          <span className="sdf-chevron" data-open={open}>▸</span>
          <span className="sdf-title">完整流程</span>
          <span className="sdf-sub">每日 07:03 · 來源 → 篩選 → 分析 → 輸出 → 通知 · 內含實際 Prompt</span>
        </span>
        <code className="sdf-src">digest/ai/horizon</code>
      </button>

      {open && (
        <div className="sdf-body">

          {/* 觸發 band */}
          <div className="sdf-trigger">
            <span className="sdf-clock">⏰ 07:03</span>
            <span className="sdf-tg-os">launchd</span>
            <code>ai-digest.sh</code>
            <span className="sdf-ar">→</span>
            <code>uv run horizon</code>
          </div>

          {/* 縱向時間軸 */}
          <div className="sdf-timeline">
            {STAGES.map((s, i) => {
              const stagePrompts = promptsFor(s)
              return (
                <div className="sdf-stage" key={s.n}>
                  <div className="sdf-railcol">
                    <span className="sdf-node" style={{ background: s.accent }}>{s.n}</span>
                    {i < STAGES.length - 1 && <span className="sdf-line" />}
                  </div>

                  <div className="sdf-content">
                    <div className="sdf-stage-head">
                      <span className="sdf-stage-title">{s.title}</span>
                      <span className="sdf-stage-meta">{s.meta}</span>
                    </div>

                    <div className="sdf-groups">
                      {s.groups.map(g => (
                        <div className="sdf-group" key={g.label}>
                          <span className="sdf-group-label" style={{ ['--gc' as string]: s.accent }}>{g.label}</span>
                          <div className="sdf-chip-wrap">
                            {g.items.map(it => <span className="sdf-chip" key={it}>{it}</span>)}
                          </div>
                        </div>
                      ))}
                    </div>

                    {/* 內嵌 Prompt */}
                    {s.promptStages && (
                      <div className="sdf-prompts">
                        <span className="sdf-prompts-label" style={{ ['--gc' as string]: s.accent }}>⌨ Prompt</span>
                        {stagePrompts.length === 0 ? (
                          <span className="sdf-prompt-empty">尚未載入（需 api_server.py 在 :1700 運行，且 pipeline 已執行過）</span>
                        ) : (
                          <div className="sdf-prompt-list">
                            {stagePrompts.map(e => {
                              const key = `${s.n}:${e.stage}`
                              const isOpen = openPrompt === key
                              return (
                                <div className={`sdf-prompt${isOpen ? ' open' : ''}`} key={key}>
                                  <button className="sdf-prompt-btn" onClick={() => setOpenPrompt(isOpen ? null : key)}>
                                    <span className="sdf-prompt-caret" data-open={isOpen}>▸</span>
                                    <span className="sdf-prompt-name">{PROMPT_LABELS[e.stage] || e.stage}</span>
                                    <code className="sdf-prompt-model">{e.model}</code>
                                  </button>
                                  {isOpen && <pre className="sdf-prompt-pre">{e.prompt}</pre>}
                                </div>
                              )
                            })}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )
            })}
          </div>

        </div>
      )}
    </section>
  )
}
