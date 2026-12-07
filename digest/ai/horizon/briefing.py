#!/usr/bin/env python3
"""AI 戰情室：把一天的精選新聞合成一份「戰情簡報」。

兩層資料：

* **合成層（LLM，快取）**——一次 gpt 呼叫把當天所有精選串成主線、玩家動態、
  值得動手試、接下來要盯的事，寫進 ``data/summaries/<date>/_briefing.json``。
  由每日管線（ai-digest.sh）在 horizon 跑完後呼叫；portal 也能對舊日期補產。
* **量化層（純計算，每次即時算）**——分類熱度、近 7 日上升話題、來源分布。
  只用標準庫，因為 api_server.py 用系統 python3 跑、沒有 horizon 的 venv。

用法::

    uv run python briefing.py                 # 最新一天
    uv run python briefing.py --date 2026-10-01 [--force]
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import digest_reader

SUMMARIES_DIR = digest_reader.SUMMARIES_DIR
BRIEFING_FILE = "_briefing.json"
TREND_DAYS = 7
MAX_ITEMS_FOR_LLM = 40
MUST_READ_KEY = "🔥 今日必追"
DEFAULT_MODEL = "gpt-5.4-mini"


# ── 當日素材 ────────────────────────────────────────────────────────────────

def day_items(date: str) -> list[dict[str, Any]]:
    """當天精選（跨分類以 URL 去重；今日必追的條目改掛回它所屬的分類）。

    每則給一個穩定的 ``id``（1..N，依分數排序），合成層用它引用新聞。
    """
    digest = digest_reader.parse_digest(date, dedupe=True)
    by_url: dict[str, dict[str, Any]] = {}
    must_read: set[str] = set()
    for cat in digest["categories"]:
        for it in cat["items"]:
            if cat["key"] == MUST_READ_KEY:
                must_read.add(it["url"])
            cur = by_url.get(it["url"])
            if cur is None:
                by_url[it["url"]] = dict(it, category_key=cat["key"])
            elif cur["category_key"] == MUST_READ_KEY and cat["key"] != MUST_READ_KEY:
                # 改用真正的分類標籤；圖片／背景缺的話用必追那份補上
                merged = dict(it, category_key=cat["key"])
                for k in ("image", "background", "full_article"):
                    merged[k] = merged.get(k) or cur.get(k)
                by_url[it["url"]] = merged
    # 只出現在「今日必追」的條目：用 _all_items.json 的 section 對回真正分類
    sections = {r.get("url"): r.get("section") for r in _selected_records(date)}
    for it in by_url.values():
        if it["category_key"] == MUST_READ_KEY and sections.get(it["url"]):
            it["emoji"], it["category"] = digest_reader._canon_category(sections[it["url"]])
    items = sorted(by_url.values(), key=lambda x: -(x.get("score") or 0))
    for n, it in enumerate(items, 1):
        it["id"] = n
        it["summary"] = _clean_text(it.get("summary") or "")
        it["must_read"] = it["url"] in must_read
    return items


def _selected_records(date: str) -> list[dict[str, Any]]:
    path = SUMMARIES_DIR / date / "_all_items.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in data.get("items", []) if r.get("selected")]


_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")


def _clean_text(text: str) -> str:
    """去掉摘要裡殘留的 markdown 圖片語法與 HTML entity（&#x2f; 之類）。"""
    text = html.unescape(_MD_IMAGE_RE.sub("", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def _norm_tag(t: str) -> str:
    return re.sub(r"\s+", " ", t.strip().lstrip("#").lower())


# ── 量化層 ──────────────────────────────────────────────────────────────────

def compute_stats(date: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    """分類熱度、上升話題、來源分布——不呼叫 LLM。"""
    # 分類熱度
    cats: dict[str, dict[str, Any]] = {}
    for it in items:
        key = it.get("category") or "其他"
        c = cats.setdefault(key, {"key": key, "emoji": it.get("emoji") or "", "count": 0, "score_sum": 0.0, "top": None})
        c["count"] += 1
        c["score_sum"] += it.get("score") or 0
        if c["top"] is None or (it.get("score") or 0) > (c["top"]["score"] or 0):
            c["top"] = {"id": it["id"], "title": it["title"], "score": it.get("score")}
    heat = []
    for c in cats.values():
        c["avg_score"] = round(c.pop("score_sum") / c["count"], 2) if c["count"] else None
        heat.append(c)
    heat.sort(key=lambda c: (-c["count"], -(c["avg_score"] or 0)))

    # 上升話題：今天的 tag 次數 vs 前 7 天的日均（用 _all_items.json 的精選）
    today_tags = Counter(_norm_tag(t) for it in items for t in it.get("tags") or [] if t.strip())
    base = datetime.strptime(date, "%Y-%m-%d")
    hist: Counter = Counter()
    hist_days = 0
    for off in range(1, TREND_DAYS + 1):
        recs = _selected_records((base - timedelta(days=off)).strftime("%Y-%m-%d"))
        if not recs:
            continue
        hist_days += 1
        hist.update(_norm_tag(t) for r in recs for t in r.get("tags") or [] if t.strip())
    trends = []
    for tag, n in today_tags.most_common(40):
        if n < 2 and hist_days:
            continue
        avg = hist[tag] / hist_days if hist_days else 0.0
        trends.append({"tag": tag, "today": n, "avg": round(avg, 2), "delta": round(n - avg, 2), "new": hist[tag] == 0})
    trends.sort(key=lambda t: (-t["delta"], -t["today"]))

    # 來源分布
    sources = Counter(it.get("source") or it.get("source_type") or "其他" for it in items)

    # 近 7 日精選量（含今天）走勢
    volume = []
    for off in range(TREND_DAYS - 1, -1, -1):
        d = (base - timedelta(days=off)).strftime("%Y-%m-%d")
        volume.append({"date": d, "selected": len(_selected_records(d)) or (len(items) if not off else 0)})

    return {
        "heat": heat,
        "trends": trends[:12],
        "sources": [{"name": k, "count": v} for k, v in sources.most_common(10)],
        "volume": volume,
        "with_image": sum(1 for it in items if it.get("image")),
    }


# ── 合成層（LLM）──────────────────────────────────────────────────────────

SYSTEM_PROMPT = """你是 AI 產業情報室的首席分析師，替一位 AI 工程師兼內容創作者寫每日戰情簡報。
讀者關注：{focus}
讀者不在意：{deprioritize}

規則：
- 全部用繁體中文（台灣用語），專有名詞保留英文。
- 只根據提供的新聞，不要編造新聞裡沒有的事實或數字。
- 「主線」是趨勢判斷：把 2 則以上講同一件大事的新聞歸成一條（例如「Agent 可觀測性成為標配」底下放三家廠商各自推出的追蹤工具）。
  只有單則新聞重要到自成一條時才允許一條主線只有 1 則。主線合計要涵蓋大部分新聞；一則新聞最多屬於一條主線。
- 主線名稱寫「趨勢」不寫「產品名」：好「推論成本戰升溫」，壞「GPT-6.1 Sol 發布」。
- 30 秒結論每條要有觀點（變化 + 意義），不能只是把標題改寫一次。
- 引用新聞一律用它的編號 id。
- 若有提供「研究與影片補充」：可以用來佐證或延伸主線（在 summary / so_what 裡點名論文或影片，例如「Dwarkesh 訪談也提到…」），
  但 item_ids 只能放新聞 id；不要為了論文或影片硬開一條主線。
- 只輸出 JSON，不要其他文字。"""

USER_PROMPT = """日期：{date}
今日精選 {n} 則：

{items}
{extra}
輸出 JSON（欄位都要有，沒有內容就給空陣列）：
{{
  "headline": "一句話今日戰情，≤36 字，點出最重要的變化",
  "mood": {{"label": "爆發 | 活躍 | 平穩 | 清淡 擇一", "reason": "≤30 字"}},
  "takeaways": ["30 秒結論，3 條，每條 ≤40 字，要有判斷不要只是標題"],
  "themes": [
    {{
      "title": "主線名稱 ≤14 字",
      "signal": "強 | 中 | 弱",
      "summary": "2–3 句，串起這條主線下的新聞、講出趨勢",
      "so_what": "對讀者（agent/LLM 工程、產業判斷）的意義或可採取的行動，1–2 句",
      "item_ids": [主線包含的新聞 id，通常 2–6 則，第一個放最具代表性的那則]
    }}
  ],
  "players": [{{"name": "公司或專案名", "move": "今天做了什麼，≤30 字", "item_ids": [id]}}],
  "try_list": [{{"title": "值得動手試的工具／模型／版本", "why": "≤30 字", "item_id": id}}],
  "watch": ["接下來要盯的事，≤30 字"]
}}

數量：themes 3–5 條（依強度排序）、players ≤6、try_list ≤4、watch ≤3。"""


def _trends_for_prompt(date: str) -> str:
    """trends.py 抓的熱門論文與 alpha_note 影片筆記，當作主線的補充素材（沒有就回空字串）。"""
    p = SUMMARIES_DIR / date / "_trends.json"
    if not p.exists():
        return ""
    try:
        t = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    lines = []
    for x in (t.get("papers") or [])[:8] + (t.get("arxiv") or [])[:3]:
        lines.append(f"- [論文] {x.get('zh_title') or x.get('title')}：{x.get('one_line', '')}")
    for v in (t.get("videos") or [])[:10]:
        lines.append(f"- [影片 {v.get('channel', '')}] {v.get('title', '')}：{(v.get('summary') or '')[:160]}")
    if not lines:
        return ""
    return "\n研究與影片補充（不是新聞，不能放進 item_ids）：\n" + "\n".join(lines) + "\n"


def _items_for_prompt(items: list[dict[str, Any]]) -> str:
    lines = []
    for it in items[:MAX_ITEMS_FOR_LLM]:
        summary = re.sub(r"\s+", " ", it.get("summary") or "")[:280]
        tags = ", ".join((it.get("tags") or [])[:4])
        score = it.get("score")
        lines.append(
            f"[{it['id']}] ({it.get('category') or '其他'} · {score if score is not None else '?'}/10) {it['title']}\n"
            f"    {summary}" + (f"\n    tags: {tags}" if tags else "")
        )
    return "\n".join(lines)


def _clean_synthesis(raw: dict[str, Any], valid_ids: set[int]) -> dict[str, Any]:
    """丟掉 LLM 引用了不存在 id 的部分，避免前端連到空的卡。"""
    def ids(v: Any) -> list[int]:
        out = []
        for x in v or []:
            try:
                x = int(x)
            except (TypeError, ValueError):
                continue
            if x in valid_ids and x not in out:
                out.append(x)
        return out

    themes = []
    for t in raw.get("themes") or []:
        t["item_ids"] = ids(t.get("item_ids"))
        if t.get("title") and t["item_ids"]:
            themes.append(t)
    players = []
    for p in raw.get("players") or []:
        p["item_ids"] = ids(p.get("item_ids"))
        if p.get("name"):
            players.append(p)
    try_list = []
    for t in raw.get("try_list") or []:
        got = ids([t.get("item_id")])
        t["item_id"] = got[0] if got else None
        if t.get("title"):
            try_list.append(t)
    mood = raw.get("mood") if isinstance(raw.get("mood"), dict) else {}
    return {
        "headline": str(raw.get("headline") or "").strip(),
        "mood": {"label": str(mood.get("label") or "").strip(), "reason": str(mood.get("reason") or "").strip()},
        "takeaways": [str(x) for x in raw.get("takeaways") or [] if x][:3],
        "themes": themes[:5],
        "players": players[:6],
        "try_list": try_list[:4],
        "watch": [str(x) for x in raw.get("watch") or [] if x][:3],
    }


async def _synthesize(date: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    from dotenv import load_dotenv

    from src.ai.client import create_ai_client
    from src.ai.utils import parse_json_response
    from src.storage.manager import StorageManager

    load_dotenv()
    config = StorageManager(data_dir="data").load_config()
    focus = list(config.profile.focus) if config.profile else []
    deprioritize = list(config.profile.deprioritize) if config.profile else []
    system = SYSTEM_PROMPT.format(
        focus="；".join(focus) or "AI 工程與產業",
        deprioritize="；".join(deprioritize) or "無",
    )
    user = USER_PROMPT.format(date=date, n=min(len(items), MAX_ITEMS_FOR_LLM), items=_items_for_prompt(items),
                              extra=_trends_for_prompt(date))
    # 一天只跑一次，用比評分管線（gpt-4o-mini）強的模型：實測主線涵蓋率 5/25 → 18/25
    ai_cfg = config.ai
    if ai_cfg.provider.value == "openai":
        ai_cfg = ai_cfg.model_copy(update={"model": os.environ.get("HORIZON_BRIEFING_MODEL", DEFAULT_MODEL)})
    client = create_ai_client(ai_cfg)
    response = await client.complete(system=system, user=user, temperature=0.4, max_tokens=3000)
    raw = parse_json_response(response)
    if not raw:
        raise RuntimeError("LLM 回應無法解析成 JSON")
    out = _clean_synthesis(raw, {it["id"] for it in items})
    out["model"] = ai_cfg.model
    return out


def briefing_path(date: str) -> Path:
    return SUMMARIES_DIR / date / BRIEFING_FILE


def load_synthesis(date: str) -> dict[str, Any] | None:
    try:
        return json.loads(briefing_path(date).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def generate(date: str, force: bool = False) -> dict[str, Any]:
    import asyncio

    if not force and (cached := load_synthesis(date)):
        return cached
    items = day_items(date)
    if not items:
        raise RuntimeError(f"{date} 沒有精選新聞")
    synth = asyncio.run(_synthesize(date, items))
    synth["date"] = date
    synth["generated_at"] = datetime.now().isoformat(timespec="seconds")
    synth["item_urls"] = {str(it["id"]): it["url"] for it in items}
    briefing_path(date).write_text(json.dumps(synth, ensure_ascii=False, indent=2), encoding="utf-8")
    return synth


# ── API 組裝 ────────────────────────────────────────────────────────────────

def build(date: str) -> dict[str, Any]:
    """前端要的整包：當日新聞 + 量化層 + 快取的合成層（沒有就是 None）。"""
    items = day_items(date)
    synth = load_synthesis(date)
    if synth and synth.get("item_urls"):
        # 合成時的 id 對應 URL；若之後 digest 重跑導致 id 位移，用 URL 重新對回來
        url_to_id = {it["url"]: it["id"] for it in items}
        remap: dict[int, int] = {}
        for k, u in synth["item_urls"].items():
            if u in url_to_id:
                remap[int(k)] = url_to_id[u]

        def fix(v: list[int]) -> list[int]:
            return [remap[i] for i in v if i in remap]

        for t in synth.get("themes") or []:
            t["item_ids"] = fix(t.get("item_ids") or [])
        for p in synth.get("players") or []:
            p["item_ids"] = fix(p.get("item_ids") or [])
        for t in synth.get("try_list") or []:
            t["item_id"] = remap.get(t.get("item_id")) if t.get("item_id") else None
        synth.pop("item_urls", None)

    digest = digest_reader.parse_digest(date, dedupe=True)
    return {
        "date": date,
        "stats": digest.get("stats"),
        "carried_over": digest.get("carried_over", 0),
        "items": items,
        "metrics": compute_stats(date, items),
        "synthesis": synth,
        "highlights": _load_highlights(date),
    }


def _load_highlights(date: str) -> dict[str, list[str]]:
    """highlights.py 產的條列重點片語（{url: [片語]}），沒有就空的。"""
    try:
        data = json.loads((SUMMARIES_DIR / date / "_highlights.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data.get("items") or {}


def main() -> int:
    ap = argparse.ArgumentParser(description="產生 AI 戰情室簡報")
    ap.add_argument("--date", default=None)
    ap.add_argument("--force", action="store_true", help="忽略快取重新產生")
    args = ap.parse_args()
    date = args.date or digest_reader.latest_date()
    if not date:
        print("沒有任何 digest", file=sys.stderr)
        return 1
    synth = generate(date, force=args.force)
    print(f"✅ {date} 戰情簡報：{synth['headline']}（{len(synth['themes'])} 條主線）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
