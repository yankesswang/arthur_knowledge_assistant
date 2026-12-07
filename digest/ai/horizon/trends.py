"""研究與趨勢：熱門論文、arXiv 新論文、GitHub 趨勢、HF 熱門模型、alpha_note 影片筆記。

每日 AI digest 的新聞來源抓不到「研究圈與開源圈在追什麼」，也看不到 alpha_note
每晚整理的 YouTube 影片筆記。這支把五個來源抓齊、用一次 LLM 寫成中文一句話，
寫進 data/summaries/<date>/_trends.json：
  - portal 完整報告／戰情室讀它（api_server /api/digest/trends）
  - briefing.py 合成戰情主線時把論文與影片觀點當補充素材
  - ai-digest-report.py 推送時附上論文與影片
  - 同時輸出 data/trends_md/<date>.md，ai-digest.sh 同步進 Obsidian

來源：
  HF Daily Papers  前一天的完整榜單，依社群票數取前 10
  arXiv            cs.AI / cs.CL / cs.LG 最新投稿，關鍵字初篩後由 LLM 挑 ≤5 篇
  GitHub           7 天內新建、AI 相關、依星數取前 8（OSS Insight 排行已停服）
  HF Models        trendingScore 前 10（排除 GGUF 轉檔與 uncensored 版）
  影片筆記          alpha_note /api/library/notes，最近兩天新增、前一天沒列過的

用法：
  uv run python trends.py                    # 最新一天
  uv run python trends.py --date 2026-10-02 --force
  uv run python trends.py --no-llm           # 只抓資料，不寫中文摘要
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path


import httpx

import digest_reader

TRENDS_FILE = "_trends.json"
MD_DIR = Path(__file__).parent / "data" / "trends_md"
MODEL = os.environ.get("HORIZON_TRENDS_MODEL", "gpt-4o-mini")
ALPHA_NOTE_API = os.environ.get("ALPHA_NOTE_API", "http://127.0.0.1:7654")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) ArthurDigest/1.0"

HF_PAPERS_TOP = 10
ARXIV_FETCH = 300
ARXIV_CANDIDATES = 120
ARXIV_PICKS = 5
REPOS_TOP = 8
MODELS_TOP = 10

# arXiv 每天上百篇，先用關鍵字收斂到跟 agent / LLM 工程相關的，再交給 LLM 挑
ARXIV_KEYWORDS = re.compile(
    r"\b(llms?|language models?|agents?|agentic|reasoning|reinforcement|rlhf|rlvr|inference|"
    r"transformers?|multimodal|retrieval|rag|benchmarks?|alignment|tool[- ]use|coding|code generation|"
    r"long[- ]context|memory|distillation|mixture[- ]of[- ]experts|moe|quantization|kv[- ]cache)\b",
    re.I,
)
MODEL_EXCLUDE = re.compile(r"gguf|uncensored|abliterated|nsfw|exl2|awq|-gptq|mlx-", re.I)


# ── 抓資料 ──────────────────────────────────────────────────────────────────

async def fetch_hf_papers(http: httpx.AsyncClient, day: str) -> list[dict]:
    r = await http.get("https://huggingface.co/api/daily_papers", params={"date": day, "limit": 100})
    r.raise_for_status()
    rows = []
    for d in r.json():
        p = d.get("paper") or {}
        if not p.get("id"):
            continue
        rows.append({
            "id": p["id"],
            "title": (p.get("title") or d.get("title") or "").strip(),
            "abstract": re.sub(r"\s+", " ", p.get("summary") or d.get("summary") or "").strip(),
            "upvotes": int(p.get("upvotes") or 0),
            "authors": [a.get("name") for a in (p.get("authors") or [])[:3] if a.get("name")],
            "org": ((d.get("organization") or {}).get("fullname") or ""),
            "comments": int(d.get("numComments") or 0),
            "url": f"https://huggingface.co/papers/{p['id']}",
        })
    rows.sort(key=lambda x: x["upvotes"], reverse=True)
    return rows[:HF_PAPERS_TOP]


async def fetch_arxiv(http: httpx.AsyncClient, skip_ids: set[str]) -> list[dict]:
    # arXiv API 要求請求間隔 ≥3 秒，短時間重跑會回 429；被限流就等一下重試
    for attempt in range(4):
        r = await http.get(
            "https://export.arxiv.org/api/query",
            params={
                "search_query": "cat:cs.AI OR cat:cs.CL OR cat:cs.LG",
                "sortBy": "submittedDate", "sortOrder": "descending",
                "max_results": ARXIV_FETCH,
            },
            timeout=60,
        )
        if r.status_code not in (429, 503) or attempt == 3:
            break
        await asyncio.sleep(10 * (attempt + 1))
    r.raise_for_status()
    ns = {"a": "http://www.w3.org/2005/Atom"}
    cutoff = datetime.now(timezone.utc) - timedelta(hours=60)  # 涵蓋週末沒有新投稿的空窗
    out = []
    for e in ET.fromstring(r.text).findall("a:entry", ns):
        aid = (e.findtext("a:id", "", ns) or "").rsplit("/", 1)[-1]
        aid = re.sub(r"v\d+$", "", aid)
        if not aid or aid in skip_ids:
            continue
        published = e.findtext("a:published", "", ns)
        try:
            if datetime.fromisoformat(published.replace("Z", "+00:00")) < cutoff:
                continue
        except ValueError:
            pass
        title = re.sub(r"\s+", " ", e.findtext("a:title", "", ns)).strip()
        abstract = re.sub(r"\s+", " ", e.findtext("a:summary", "", ns)).strip()
        if not ARXIV_KEYWORDS.search(f"{title} {abstract}"):
            continue
        out.append({
            "id": aid, "title": title, "abstract": abstract,
            "authors": [a.findtext("a:name", "", ns) for a in e.findall("a:author", ns)[:3]],
            "url": f"https://arxiv.org/abs/{aid}",
        })
        if len(out) >= ARXIV_CANDIDATES:
            break
    return out


async def fetch_github(http: httpx.AsyncClient, day: str) -> list[dict]:
    """最近 7 天新建、AI 相關、星數最多的 repo。

    原本 horizon 用 OSS Insight 的 24 小時 star 排行，但那個排行 2026-03-01 起就
    停止服務（API 回 data_quality.status=unavailable、rows 為空），所以改用
    GitHub 官方搜尋：新建 7 天內就衝上高星數，是「新爆紅專案」的直接訊號。
    """
    since = (Date.fromisoformat(day) - timedelta(days=7)).isoformat()
    headers = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    r = await http.get(
        "https://api.github.com/search/repositories",
        params={
            "q": f"created:>{since} stars:>30 llm OR agent OR mcp OR rag OR claude in:name,description,topics",
            "sort": "stars", "order": "desc", "per_page": REPOS_TOP,
        },
        headers=headers,
    )
    r.raise_for_status()
    return [{
        "repo": it["full_name"],
        "description": it.get("description") or "",
        "stars": int(it.get("stargazers_count") or 0),
        "language": it.get("language") or "",
        "created": (it.get("created_at") or "")[:10],
        "url": it["html_url"],
    } for it in r.json().get("items") or []]


async def fetch_hf_models(http: httpx.AsyncClient) -> list[dict]:
    r = await http.get("https://huggingface.co/api/models",
                       params={"sort": "trendingScore", "limit": 40, "full": "false"})
    r.raise_for_status()
    out = []
    for m in r.json():
        mid = m.get("id") or ""
        if MODEL_EXCLUDE.search(mid):
            continue
        out.append({
            "id": mid,
            "task": m.get("pipeline_tag") or "",
            "likes": int(m.get("likes") or 0),
            "downloads": int(m.get("downloads") or 0),
            "created": (m.get("createdAt") or "")[:10],
            "url": f"https://huggingface.co/{mid}",
        })
        if len(out) >= MODELS_TOP:
            break

    # 列表 API 只有名稱與任務類型，LLM 看不出是什麼模型；補讀 model card 開頭
    async def card(m: dict) -> None:
        try:
            rr = await http.get(f"https://huggingface.co/{m['id']}/raw/main/README.md", timeout=15)
            if rr.status_code == 200:
                text = re.sub(r"^---\n.*?\n---\n", "", rr.text, flags=re.S)      # frontmatter
                text = re.sub(r"!\[[^\]]*\]\([^)]*\)|<[^>]+>", " ", text)      # 圖片與 HTML
                m["card"] = re.sub(r"\s+", " ", text).strip()[:700]
        except httpx.HTTPError:
            pass

    await asyncio.gather(*(card(m) for m in out))
    return out


async def fetch_videos(http: httpx.AsyncClient, day: str, already: set[str]) -> list[dict]:
    """alpha_note 最近兩天新增的影片／podcast 筆記（扣掉前一天已列過的）。"""
    r = await http.get(f"{ALPHA_NOTE_API}/api/library/notes", params={"view": "all", "limit": 80}, timeout=15)
    r.raise_for_status()
    prev = (Date.fromisoformat(day) - timedelta(days=1)).isoformat()
    out = []
    for n in r.json().get("items") or []:
        if n.get("source_type") not in ("yt", "podcast") or n.get("key") in already:
            continue
        if (n.get("note_date") or "") not in (day, prev):
            continue
        summary = re.sub(r"\s+", " ", n.get("summary") or "")
        summary = re.sub(r"^核心主張[：:]\s*", "", summary)
        summary = re.split(r"\s*關鍵機制\s*/\s*問題[：:]", summary)[0].strip()
        out.append({
            "key": n["key"],
            "type": n.get("source_type"),
            "title": n.get("title") or "",
            "channel": n.get("channel") or "",
            "topic": n.get("topic") or "",
            "summary": summary[:220],
            "url": n.get("url") or "",
            "thumbnail": n.get("thumbnail") or "",
            "note_path": n.get("note_path") or "",
            "pub_date": n.get("pub_date") or "",
        })
    return out


# ── 中文摘要（一次 LLM）──────────────────────────────────────────────────────

SYSTEM_PROMPT = """你是 AI 研究與開源趨勢的編輯，讀者是做 LLM／agent 工程、也關心產業的工程師。
讀者重視：{focus}
讀者不太在意：{deprioritize}
全部用繁體中文，技術名詞、模型名、專案名保留英文。只回 JSON。"""

USER_PROMPT = """日期：{date}

【HF 熱門論文（依票數）】
{papers}

【arXiv 新論文候選】
{arxiv}

【GitHub 本週新爆紅專案（7 天內新建，依星數）】
{repos}

【HF 熱門模型】
{models}

輸出 JSON：
{{
  "summary": "一句話：今天研究與開源圈最值得注意的方向，≤40 字",
  "arxiv_picks": ["挑中的 arXiv 論文 id"],
  "repos": [{{"repo": "owner/name", "one_line": "這是什麼、為什麼紅，≤40 字"}}],
  "models": [{{"id": "模型 id", "one_line": "這是什麼模型、亮點，≤40 字"}}]
}}
規則：summary 要綜合論文與開源；arxiv_picks 從 arXiv 候選挑最多 {picks} 篇對讀者最有價值的，寧缺勿濫；
repos、models 全部都要寫。看不出內容的就據實寫「資訊不足」，不要編造。"""


# 第二步：每篇論文一份迷你 TL;DR，目的是讓讀者決定要不要深讀。
# 欄位取自 instructions/note-paper.md 的 TL;DR（核心主張／核心數字／適用條件與限制），
# 再加上「解決什麼問題」與明確的閱讀建議；給完整摘要，不再只給前 500 字。
TLDR_PROMPT = """以下是 {n} 篇論文的完整摘要。替每篇寫一份迷你 TL;DR，讓讀者 10 秒內判斷要不要點開深讀。

{papers}

輸出 JSON：
{{
  "papers": [
    {{
      "id": "論文 id",
      "zh_title": "中文標題 ≤24 字，講方法或發現，不要直譯成空話",
      "problem": "現有方法卡在哪、要解決什麼，≤40 字",
      "claim": "核心主張：用「具體做法」解決什麼，≤50 字",
      "numbers": "摘要裡的關鍵數字，寫成「指標 A → B」或「提升 X%（對比 Y）」，≤40 字；摘要沒有數字就給空字串，不准編",
      "limits": "適用條件或限制（只在某模型規模／任務／資料上驗證等），≤30 字；看不出來給空字串",
      "verdict": "深讀 | 略讀 | 跳過",
      "verdict_reason": "依讀者關注點說明為什麼，≤30 字"
    }}
  ]
}}
規則：
- 寫具體的機制名詞與數字，禁止「提升效能」「具有重要意義」「值得關注」這類空話
- numbers 一定要帶指標名稱與比較對象（好：「SWE-bench Verified +9.2%（對比無壓縮）」；壞：「0.886 vs 0.631」）
- verdict 要有區分度：跟讀者關注點（agent / LLM 工程 / 推論成本）直接相關且有新方法或強結果才給「深讀」，
  相關但增量小給「略讀」，跟讀者關注無關給「跳過」；10 篇裡「深讀」通常不超過 3 篇
- 每篇都要回，順序同輸入"""


def _fmt(rows: list[dict], fields: list[str], cut: int) -> str:
    lines = []
    for r in rows:
        parts = [f"{f}={str(r.get(f, ''))[:cut] if f in ('abstract', 'description') else r.get(f, '')}" for f in fields]
        lines.append("- " + " | ".join(parts))
    return "\n".join(lines) or "（無）"


async def summarize(day: str, data: dict) -> dict:
    from dotenv import load_dotenv

    from src.ai.client import create_ai_client
    from src.ai.utils import parse_json_response
    from src.storage.manager import StorageManager

    load_dotenv()
    config = StorageManager(data_dir="data").load_config()
    focus = list(config.profile.focus) if config.profile else []
    deprioritize = list(config.profile.deprioritize) if config.profile else []
    ai_cfg = config.ai
    if ai_cfg.provider.value == "openai":
        ai_cfg = ai_cfg.model_copy(update={"model": MODEL})
    client = create_ai_client(ai_cfg)
    response = await client.complete(
        system=SYSTEM_PROMPT.format(focus="；".join(focus) or "AI 工程與產業", deprioritize="；".join(deprioritize) or "無"),
        user=USER_PROMPT.format(
            date=day, picks=ARXIV_PICKS,
            papers=_fmt(data["papers"], ["id", "title", "upvotes", "abstract"], 500),
            arxiv=_fmt(data["arxiv_candidates"], ["id", "title", "abstract"], 220),
            repos=_fmt(data["repos"], ["repo", "stars", "created", "description"], 160),
            models=_fmt(data["models"], ["id", "task", "likes", "card"], 0),
        ),
        temperature=0.3,
        max_tokens=3000,
    )
    raw = parse_json_response(response) or {}

    # 第二步：HF 熱門論文＋挑中的 arXiv，給完整摘要寫 TL;DR
    cand = {c["id"]: c for c in data["arxiv_candidates"]}
    picks = [x if isinstance(x, str) else (x or {}).get("id") for x in raw.get("arxiv_picks") or []]
    picked = [cand[i] for i in picks if i in cand][:ARXIV_PICKS]
    targets = data["papers"] + picked
    raw["arxiv_picks"] = [p["id"] for p in picked]
    if targets:
        resp2 = await client.complete(
            system=SYSTEM_PROMPT.format(focus="；".join(focus) or "AI 工程與產業", deprioritize="；".join(deprioritize) or "無"),
            user=TLDR_PROMPT.format(n=len(targets), papers=_fmt(targets, ["id", "title", "abstract"], 2000)),
            temperature=0.2,
            max_tokens=6000,
        )
        raw["papers"] = (parse_json_response(resp2) or {}).get("papers") or []
    raw["model"] = ai_cfg.model
    return raw


TLDR_FIELDS = ("zh_title", "problem", "claim", "numbers", "limits", "verdict", "verdict_reason")


def merge(data: dict, llm: dict) -> dict:
    """把 LLM 的中文欄位依 id 併回原始資料；LLM 沒回的欄位就留空，不擋輸出。"""
    def by(key: str, rows: list | None) -> dict:
        return {str(r.get(key)): r for r in rows or [] if isinstance(r, dict)}

    tldr = by("id", llm.get("papers"))

    def with_tldr(p: dict) -> dict:
        t = tldr.get(p["id"], {})
        out = {**p, **{k: str(t.get(k) or "") for k in TLDR_FIELDS}}
        # 舊欄位留著給 briefing / weekly / 推送沿用
        out["one_line"], out["why"] = out["claim"], out["verdict_reason"]
        return out

    papers = [with_tldr(p) for p in data["papers"]]
    cand = {c["id"]: c for c in data["arxiv_candidates"]}
    arxiv = [with_tldr(cand[i]) for i in (llm.get("arxiv_picks") or []) if isinstance(i, str) and i in cand]
    zh_repos, zh_models = by("repo", llm.get("repos")), by("id", llm.get("models"))
    repos = [{**r, "one_line": zh_repos.get(r["repo"], {}).get("one_line", "")} for r in data["repos"]]
    models = [{**m, "one_line": zh_models.get(m["id"], {}).get("one_line", "")} for m in data["models"]]
    return {"summary": llm.get("summary", ""), "papers": papers, "arxiv": arxiv,
            "repos": repos, "models": models, "model": llm.get("model", "")}


# ── 論文關鍵圖：arXiv HTML 版的圖 → LLM 依圖說判斷重要性 → 看圖寫解說 ─────────────

PAPER_FIG_MAX = 2          # 每篇最多附幾張
PAPER_FIG_CANDIDATES = 12  # 每篇最多給 LLM 看幾張圖說
ARXIV_HTML_GAP = 3.2       # arXiv 要求請求間隔 ≥3 秒

FIG_SELECT_PROMPT = """下面是 {n} 篇論文，每篇附上它的 TL;DR 與全部圖說（編號＝index）。
替每篇挑出最多 {k} 張「讀者要決定要不要深讀時最該看」的圖，並判斷重要性。

{papers}

優先順序：
1. 方法流程圖／架構圖／系統總覽（Overview、Framework、Pipeline、Architecture、Concept）——看一張就懂方法怎麼運作
2. 呈現核心數字的關鍵結果圖（主結果、和 baseline 的對比、scaling 曲線）
不要挑：質化範例、prompt 範例、附錄消融、純裝飾插圖。沒有值得看的圖就回空陣列。

輸出 JSON：
{{"papers": [{{"id": "論文 id", "figures": [{{"index": 0, "role": "流程圖 | 架構圖 | 關鍵結果", "importance": "高 | 中", "reason": "為什麼這張重要，≤25 字"}}]}}]}}
規則：importance「高」＝不看這張就抓不到論文重點；「中」＝有幫助但非必要。每篇最多 {k} 張。"""


def _parse_arxiv_figures(page: str, base: str) -> list[dict]:
    """arXiv HTML 版的 <figure class="ltx_figure">：取第一張圖與圖說（表格、純向量圖沒有 img 就略過）。"""
    import html as html_mod

    out = []
    for block in re.findall(r'<figure[^>]*class="ltx_figure[^"]*"[^>]*>(.*?)</figcaption>', page, re.S):
        img = re.search(r'<img[^>]+src="([^"]+)"', block)
        cap = re.search(r"<figcaption[^>]*>(.*)$", block, re.S)
        if not img or not cap:
            continue
        caption = html_mod.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", cap.group(1)))).strip()
        if not caption.lower().startswith("figure"):
            continue
        src = img.group(1)
        if not src.startswith("http"):
            src = base + src.lstrip("/")
        out.append({"src": src, "caption": caption[:400]})
        if len(out) >= PAPER_FIG_CANDIDATES:
            break
    return out


async def attach_paper_figures(papers: list[dict], errors: dict) -> None:
    """替每篇論文挑 ≤2 張關鍵圖（流程圖優先），寫進 paper["figures"]。失敗只記 errors。"""
    if not papers:
        return
    from dotenv import load_dotenv

    from src.ai.client import create_ai_client
    from src.ai.utils import parse_json_response
    from src.storage.manager import StorageManager

    import figures as fig_mod

    candidates: dict[str, list[dict]] = {}
    async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": UA}) as http:
        for i, p in enumerate(papers):
            if i:
                await asyncio.sleep(ARXIV_HTML_GAP)
            try:
                r = await http.get(f"https://arxiv.org/html/{p['id']}")
                if r.status_code == 200:
                    candidates[p["id"]] = _parse_arxiv_figures(r.text, "https://arxiv.org/html/")
            except httpx.HTTPError:
                continue
    have = [p for p in papers if candidates.get(p["id"])]
    if not have:
        errors["paper_figures"] = "沒有任何論文抓到 arXiv HTML 圖片"
        return

    blocks = []
    for p in have:
        caps = "\n".join(f"    [{j}] {c['caption'][:220]}" for j, c in enumerate(candidates[p["id"]]))
        blocks.append(f"- id={p['id']}｜{p.get('zh_title') or p['title']}\n  主張：{p.get('claim', '')}\n  圖說：\n{caps}")

    load_dotenv()
    config = StorageManager(data_dir="data").load_config()
    ai_cfg = config.ai
    if ai_cfg.provider.value == "openai":
        ai_cfg = ai_cfg.model_copy(update={"model": MODEL})
    client = create_ai_client(ai_cfg)
    resp = await client.complete(
        system="你是 AI 研究編輯，替工程師讀者挑論文裡最關鍵的圖。繁體中文，只回 JSON。",
        user=FIG_SELECT_PROMPT.format(n=len(have), k=PAPER_FIG_MAX, papers="\n\n".join(blocks)),
        temperature=0.2,
        max_tokens=3000,
    )
    picks = {str(x.get("id")): x.get("figures") or []
             for x in (parse_json_response(resp) or {}).get("papers") or [] if isinstance(x, dict)}

    chosen: dict[str, list[dict]] = {}
    for p in have:
        cands = candidates[p["id"]]
        sel = []
        for f in picks.get(p["id"], [])[:PAPER_FIG_MAX]:
            idx = f.get("index") if isinstance(f, dict) else None
            if isinstance(idx, int) and 0 <= idx < len(cands):
                sel.append({**cands[idx], "w": 0, "h": 0,
                            "role": str(f.get("role") or ""), "importance": str(f.get("importance") or ""),
                            "reason": str(f.get("reason") or "")})
        # 重要性高的排前面
        sel.sort(key=lambda x: 0 if x["importance"] == "高" else 1)
        if sel:
            chosen[p["url"]] = sel
            p["figures"] = sel

    # 沿用 figures.py 的看圖解說（自己下載圖、gpt-5.4-mini 看圖）
    ctx = {p["url"]: {"title": p.get("zh_title") or p["title"], "summary": p.get("claim", "")} for p in have}
    await fig_mod._explain(chosen, ctx)


# ── 輸出 ────────────────────────────────────────────────────────────────────

def trends_path(day: str) -> Path:
    return digest_reader.SUMMARIES_DIR / day / TRENDS_FILE


def load(day: str) -> dict | None:
    p = trends_path(day)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _paper_md(p: dict, extra: str) -> list[str]:
    verdict = f"〔{p['verdict']}〕" if p.get("verdict") else ""
    out = [f"- {verdict}**[{p.get('zh_title') or p['title']}]({p['url']})**{extra}"]
    for label, key in (("問題", "problem"), ("主張", "claim"), ("數字", "numbers"), ("限制", "limits"), ("建議", "verdict_reason")):
        if p.get(key):
            out.append(f"  - **{label}**：{p[key]}")
    pid = p["id"]
    out.append(f"  - [arXiv](https://arxiv.org/abs/{pid})・[PDF](https://arxiv.org/pdf/{pid})・[HF 討論](https://huggingface.co/papers/{pid})")
    for f in p.get("figures") or []:
        out.append(f"  - **{f.get('role') or '關鍵圖'}（重要性{f.get('importance') or '中'}）**：{f.get('explain') or f.get('caption', '')}")
        out.append(f"    ![{f.get('role', '')}]({f['src']})")
    return out


def to_markdown(t: dict) -> str:
    L = [f"# 📚 研究與趨勢 {t['date']}", ""]
    if t.get("summary"):
        L += [f"> {t['summary']}", ""]
    # 開頭目錄：Obsidian 的 [[#標題]] 可以直接跳到同一份筆記的段落
    toc = [(h, label) for h, label, has in (
        ("熱門論文（Hugging Face Daily Papers）", f"熱門論文 {len(t.get('papers') or [])}", t.get("papers")),
        ("arXiv 精選", f"arXiv 精選 {len(t.get('arxiv') or [])}", t.get("arxiv")),
        ("影片筆記（alpha_note）", f"影片筆記 {len(t.get('videos') or [])}", t.get("videos")),
        ("GitHub 本週新爆紅專案", f"GitHub {len(t.get('repos') or [])}", t.get("repos")),
        ("Hugging Face 熱門模型", f"熱門模型 {len(t.get('models') or [])}", t.get("models")),
    ) if has]
    if toc:
        L += ["**目錄**：" + "　".join(f"[[#{h}|{label}]]" for h, label in toc), ""]
    if t.get("papers"):
        L += ["## 熱門論文（Hugging Face Daily Papers）", ""]
        for p in t["papers"]:
            L += _paper_md(p, f" ▲{p['upvotes']}")
        L.append("")
    if t.get("arxiv"):
        L += ["## arXiv 精選", ""]
        for p in t["arxiv"]:
            L += _paper_md(p, "")
        L.append("")
    if t.get("videos"):
        L += ["## 影片筆記（alpha_note）", ""]
        for v in t["videos"]:
            stem = Path(v["note_path"]).stem if v.get("note_path") else ""
            link = f"[[{stem}]]" if stem else v["title"]
            L.append(f"- **{v['channel']}**｜{link}")
            if v.get("summary"):
                L.append(f"  - {v['summary']}")
        L.append("")
    if t.get("repos"):
        L += ["## GitHub 本週新爆紅專案", ""]
        for r in t["repos"]:
            L.append(f"- [{r['repo']}]({r['url']}) ⭐{r['stars']}　{r.get('one_line') or r.get('description', '')}")
        L.append("")
    if t.get("models"):
        L += ["## Hugging Face 熱門模型", ""]
        for m in t["models"]:
            L.append(f"- [{m['id']}]({m['url']})（{m['task'] or '未標註'}）　{m.get('one_line', '')}")
        L.append("")
    return "\n".join(L)


async def collect(day: str) -> dict:
    prev_day = (Date.fromisoformat(day) - timedelta(days=1)).isoformat()
    prev = load(prev_day) or {}
    already = {v.get("key") for v in prev.get("videos") or []}
    errors: dict[str, str] = {}

    async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": UA}) as http:
        async def safe(name: str, coro):
            try:
                return await coro
            except Exception as e:  # 單一來源掛掉不影響其他來源
                errors[name] = f"{type(e).__name__}: {str(e)[:160]}"
                return []

        papers = await safe("hf_papers", fetch_hf_papers(http, prev_day))
        arxiv, repos, models, videos = await asyncio.gather(
            safe("arxiv", fetch_arxiv(http, {p["id"] for p in papers})),
            safe("github", fetch_github(http, day)),
            safe("hf_models", fetch_hf_models(http)),
            safe("videos", fetch_videos(http, day, already)),
        )
    return {"papers": papers, "arxiv_candidates": arxiv, "repos": repos,
            "models": models, "videos": videos, "errors": errors}


def generate(day: str, use_llm: bool = True) -> dict:
    data = asyncio.run(collect(day))
    llm: dict = {}
    if use_llm:
        try:
            llm = asyncio.run(summarize(day, data))
        except Exception as e:
            data["errors"]["llm"] = f"{type(e).__name__}: {str(e)[:160]}"
    merged = merge(data, llm)
    if use_llm:
        try:
            asyncio.run(attach_paper_figures(merged["papers"] + merged["arxiv"], data["errors"]))
        except Exception as e:
            data["errors"]["paper_figures"] = f"{type(e).__name__}: {str(e)[:160]}"
    out = {
        "date": day,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        **merged,
        "videos": data["videos"],
        "errors": data["errors"],
    }
    trends_path(day).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    MD_DIR.mkdir(parents=True, exist_ok=True)
    (MD_DIR / f"{day}.md").write_text(to_markdown(out), encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="抓論文／開源趨勢／影片筆記，寫 _trends.json")
    ap.add_argument("--date", help="YYYY-MM-DD（預設最新一天的 digest）")
    ap.add_argument("--force", action="store_true", help="已有 _trends.json 也重抓")
    ap.add_argument("--no-llm", action="store_true", help="不呼叫 LLM（沒有中文摘要）")
    ap.add_argument("--figures-only", action="store_true", help="不重抓來源，只替現有論文補關鍵圖")
    args = ap.parse_args()

    day = args.date or digest_reader.latest_date()
    if not day:
        print("沒有任何 digest", file=sys.stderr)
        return 1
    if args.figures_only:
        t = load(day)
        if not t:
            print(f"{TRENDS_FILE} 不存在", file=sys.stderr)
            return 1
        errs: dict = {}
        asyncio.run(attach_paper_figures(t["papers"] + t["arxiv"], errs))
        t["errors"] = {**(t.get("errors") or {}), **errs}
        trends_path(day).write_text(json.dumps(t, ensure_ascii=False, indent=1), encoding="utf-8")
        (MD_DIR / f"{day}.md").write_text(to_markdown(t), encoding="utf-8")
        n = sum(len(p.get("figures") or []) for p in t["papers"] + t["arxiv"])
        print(f"🖼  論文關鍵圖：{n} 張" + (f"（{errs}）" if errs else ""))
        return 0
    if trends_path(day).exists() and not args.force:
        print(f"{TRENDS_FILE} 已存在（--force 重抓）")
        return 0
    t = generate(day, use_llm=not args.no_llm)
    print(f"📚 {day}：HF 論文 {len(t['papers'])}、arXiv 精選 {len(t['arxiv'])}、"
          f"GitHub {len(t['repos'])}、模型 {len(t['models'])}、影片筆記 {len(t['videos'])}")
    if t.get("summary"):
        print(f"   {t['summary']}")
    for k, v in t["errors"].items():
        print(f"   ⚠️ {k}: {v}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
