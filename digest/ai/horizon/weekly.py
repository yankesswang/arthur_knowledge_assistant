"""每週 AI 趨勢報告：把一週的新聞主線、熱門論文、影片筆記、開源專案串成幾條趨勢線。

每日 digest 回答「今天發生什麼」，這份回答「這一週什麼在升溫、什麼在降溫」。
素材全部來自已經產出的檔案，不重抓：
  _briefing.json   每天的戰情主線（已經是趨勢判斷）
  parse_digest     每天精選新聞的高分標題
  _trends.json     每天的 HF 熱門論文、影片筆記、GitHub 新爆紅

一次 LLM（gpt-5.4-mini）合成，證據用代號（N 新聞／P 論文／V 影片／R 專案）引用，
程式再把代號換回標題與連結，避免 LLM 自己編網址。

輸出：
  data/weekly/<YYYY-Www>.json   portal「週報」分頁讀（/api/digest/weekly）
  data/weekly/<YYYY-Www>.md     ai-digest.sh 同步進 Obsidian「AI Knowledge/Digest/週報/」

用法：
  uv run python weekly.py                     # 以最新一天為週末，往前 7 天
  uv run python weekly.py --end 2026-10-04 --force
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from datetime import date as Date, datetime, timedelta
from pathlib import Path

import digest_reader
import trends as trends_mod

WEEKLY_DIR = Path(__file__).parent / "data" / "weekly"
MODEL = os.environ.get("HORIZON_WEEKLY_MODEL", "gpt-5.4-mini")
DAYS = 7
NEWS_PER_DAY = 8


def week_label(end: str) -> str:
    y, w, _ = Date.fromisoformat(end).isocalendar()
    return f"{y}-W{w:02d}"


def _load_json(p: Path) -> dict | None:
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except (OSError, ValueError):
        return None


def gather(end: str) -> dict:
    """收集一週素材，並建立代號 → (類型, 標題, 連結) 對照表。"""
    end_d = Date.fromisoformat(end)
    days = [(end_d - timedelta(days=i)).isoformat() for i in range(DAYS - 1, -1, -1)]
    refs: dict[str, dict] = {}
    day_blocks: list[str] = []
    papers: dict[str, dict] = {}
    videos: dict[str, dict] = {}
    repos: dict[str, dict] = {}
    n = 0

    for d in days:
        lines = []
        syn = (_load_json(digest_reader.SUMMARIES_DIR / d / "_briefing.json") or {}).get("synthesis") or {}
        if syn.get("headline"):
            lines.append(f"戰情：{syn['headline']}")
        for th in syn.get("themes") or []:
            lines.append(f"  主線〔{th.get('signal', '')}〕{th.get('title', '')}：{(th.get('summary') or '')[:140]}")
        try:
            dg = digest_reader.parse_digest(d, dedupe=True)
            items = sorted((it for c in dg["categories"] for it in c["items"]),
                           key=lambda x: x.get("score") or 0, reverse=True)[:NEWS_PER_DAY]
        except (FileNotFoundError, ValueError):
            items = []
        for it in items:
            n += 1
            code = f"N{n}"
            refs[code] = {"type": "news", "title": it["title"], "url": it["url"]}
            lines.append(f"  {code} [{it.get('score')}] {it['title']}")
        t = trends_mod.load(d) or {}
        for p in t.get("papers") or []:
            cur = papers.get(p["id"])
            if not cur or p.get("upvotes", 0) > cur.get("upvotes", 0):
                papers[p["id"]] = p
        for v in t.get("videos") or []:
            videos.setdefault(v["key"], v)
        for r in t.get("repos") or []:
            cur = repos.get(r["repo"])
            if not cur or r.get("stars", 0) > cur.get("stars", 0):
                repos[r["repo"]] = r
        if lines:
            day_blocks.append(f"【{d}】\n" + "\n".join(lines))

    top_papers = sorted(papers.values(), key=lambda p: p.get("upvotes", 0), reverse=True)[:15]
    paper_lines = []
    for i, p in enumerate(top_papers, 1):
        refs[f"P{i}"] = {"type": "paper", "title": p.get("zh_title") or p["title"], "url": p["url"]}
        paper_lines.append(f"P{i} ▲{p.get('upvotes', 0)} {p.get('zh_title') or p['title']}：{p.get('one_line', '')}")
    video_list = list(videos.values())
    video_lines = []
    for i, v in enumerate(video_list, 1):
        refs[f"V{i}"] = {"type": "video", "title": v["title"], "url": v["url"], "channel": v.get("channel", "")}
        video_lines.append(f"V{i} 〔{v.get('channel', '')}〕{v['title']}：{(v.get('summary') or '')[:120]}")
    top_repos = sorted(repos.values(), key=lambda r: r.get("stars", 0), reverse=True)[:10]
    repo_lines = []
    for i, r in enumerate(top_repos, 1):
        refs[f"R{i}"] = {"type": "repo", "title": r["repo"], "url": r["url"]}
        repo_lines.append(f"R{i} ★{r.get('stars', 0)} {r['repo']}：{r.get('one_line') or r.get('description', '')}")

    return {
        "days": days, "refs": refs,
        "news_text": "\n\n".join(day_blocks) or "（無）",
        "papers_text": "\n".join(paper_lines) or "（無）",
        "videos_text": "\n".join(video_lines) or "（無）",
        "repos_text": "\n".join(repo_lines) or "（無）",
        "top_papers": top_papers[:5], "videos": video_list, "top_repos": top_repos[:5],
    }


SYSTEM_PROMPT = """你是 AI 產業與研究的趨勢分析師，替一位 AI 工程師兼內容創作者寫每週趨勢報告。
讀者重視：{focus}
讀者不太在意：{deprioritize}
規則：
- 繁體中文（台灣用語），專有名詞保留英文
- 只根據提供的素材，不要編造素材裡沒有的事實或數字
- 趨勢線要跨天、跨來源：好的趨勢線同時有新聞、論文或影片佐證
- 每條趨勢標明方向：升溫（本週明顯變多變強）、持續（一直都在）、降溫（熱度退了）
- 引用證據一律用代號（N 新聞、P 論文、V 影片、R 專案），不要寫網址
- 只輸出 JSON"""

USER_PROMPT = """週期：{start} ~ {end}

【每日戰情與高分新聞】
{news}

【本週熱門論文】
{papers}

【本週影片筆記】
{videos}

【本週 GitHub 新爆紅】
{repos}

輸出 JSON：
{{
  "headline": "一句話本週趨勢，≤36 字",
  "summary": "3–4 句總覽本週發生了什麼變化",
  "trends": [
    {{
      "title": "趨勢名稱 ≤16 字（寫趨勢不寫產品名）",
      "direction": "升溫 | 持續 | 降溫",
      "narrative": "3–4 句，串起這週的證據講清楚變化",
      "so_what": "對讀者的意義或可採取的行動，1–2 句",
      "evidence": ["代號", "..."]
    }}
  ],
  "watch_next": ["下週要盯的事，≤30 字"]
}}
數量：trends 4–6 條（依重要性排序，每條 evidence 3–8 個代號），watch_next ≤4。"""


async def synthesize(material: dict) -> dict:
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
            start=material["days"][0], end=material["days"][-1],
            news=material["news_text"], papers=material["papers_text"],
            videos=material["videos_text"], repos=material["repos_text"],
        ),
        temperature=0.4,
        max_tokens=5000,
    )
    raw = parse_json_response(response)
    if not raw:
        raise RuntimeError("LLM 回應無法解析成 JSON")
    raw["model"] = ai_cfg.model
    return raw


def build(end: str, material: dict, syn: dict) -> dict:
    refs = material["refs"]
    out_trends = []
    for t in syn.get("trends") or []:
        if not isinstance(t, dict):
            continue
        ev, seen = [], set()
        for c in t.get("evidence") or []:
            if c in refs and refs[c]["url"] not in seen and len(ev) < 8:  # 同一則新聞連兩天上榜會有兩個代號
                seen.add(refs[c]["url"])
                ev.append(dict(code=c, **refs[c]))
        out_trends.append({
            "title": t.get("title", ""), "direction": t.get("direction", ""),
            "narrative": t.get("narrative", ""), "so_what": t.get("so_what", ""), "evidence": ev,
        })
    return {
        "week": week_label(end), "start": material["days"][0], "end": end,
        "generated_at": datetime.now().isoformat(timespec="seconds"), "model": syn.get("model", ""),
        "headline": syn.get("headline", ""), "summary": syn.get("summary", ""),
        "trends": out_trends, "watch_next": [w for w in syn.get("watch_next") or [] if isinstance(w, str)],
        "top_papers": material["top_papers"], "videos": material["videos"], "top_repos": material["top_repos"],
    }


def to_markdown(w: dict) -> str:
    icon = {"升溫": "🔺", "持續": "▶️", "降溫": "🔻"}
    L = [f"# AI 趨勢週報 {w['week']}（{w['start']} ~ {w['end']}）", "", f"> {w['headline']}", "", w["summary"], ""]
    L += ["## 本週趨勢線", ""]
    for i, t in enumerate(w["trends"], 1):
        L += [f"### {i}. {icon.get(t['direction'], '')} {t['title']}（{t['direction']}）", "", t["narrative"], ""]
        if t.get("so_what"):
            L += [f"- **對你**：{t['so_what']}"]
        for e in t["evidence"]:
            L.append(f"- [{e['type']}] [{e['title']}]({e['url']})")
        L.append("")
    if w["watch_next"]:
        L += ["## 下週要盯", ""] + [f"- {x}" for x in w["watch_next"]] + [""]
    if w["top_papers"]:
        L += ["## 本週最熱論文", ""]
        L += [f"- ▲{p.get('upvotes', 0)} [{p.get('zh_title') or p['title']}]({p['url']})：{p.get('one_line', '')}" for p in w["top_papers"]]
        L.append("")
    if w["videos"]:
        L += ["## 本週影片筆記", ""]
        for v in w["videos"]:
            stem = Path(v["note_path"]).stem if v.get("note_path") else ""
            L.append(f"- {v.get('channel', '')}｜{'[[' + stem + ']]' if stem else v['title']}")
        L.append("")
    return "\n".join(L)


def weekly_path(week: str) -> Path:
    return WEEKLY_DIR / f"{week}.json"


def list_weeks() -> list[str]:
    if not WEEKLY_DIR.is_dir():
        return []
    return sorted((p.stem for p in WEEKLY_DIR.glob("*.json") if re.match(r"^\d{4}-W\d{2}$", p.stem)), reverse=True)


def load(week: str) -> dict | None:
    return _load_json(weekly_path(week))


def main() -> int:
    ap = argparse.ArgumentParser(description="每週 AI 趨勢報告")
    ap.add_argument("--end", help="週期最後一天 YYYY-MM-DD（預設最新一天 digest）")
    ap.add_argument("--force", action="store_true", help="已有本週報告也重產")
    args = ap.parse_args()

    end = args.end or digest_reader.latest_date()
    if not end:
        print("沒有任何 digest", file=sys.stderr)
        return 1
    week = week_label(end)
    if weekly_path(week).exists() and not args.force:
        print(f"{week} 已存在（--force 重產）")
        return 0
    material = gather(end)
    syn = asyncio.run(synthesize(material))
    w = build(end, material, syn)
    WEEKLY_DIR.mkdir(parents=True, exist_ok=True)
    weekly_path(week).write_text(json.dumps(w, ensure_ascii=False, indent=1), encoding="utf-8")
    (WEEKLY_DIR / f"{week}.md").write_text(to_markdown(w), encoding="utf-8")
    print(f"✅ {week} 週報：{w['headline']}（{len(w['trends'])} 條趨勢）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
