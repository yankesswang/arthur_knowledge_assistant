"""AI 總收藏庫：把每天出現過的新聞、論文、影片筆記、開源專案／模型彙整成一個跨日的庫。

每日 digest 是一天一份，要找東西只能一天天翻；這裡把全部日期攤平：
同一個 URL 只留一筆（記第一次出現的日期與出現天數），portal 側欄「AI 收藏庫」
直接搜尋、依類型／分類／時間篩選。手動收藏（saved.py）不受影響，另以 saved 旗標標示。

純標準庫（api_server 用系統 python3 跑）。全量解析 114 天約 0.6 秒，
所以整份索引放記憶體，summaries 底下任何一天有更新（mtime 變）才重建。
"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

import briefing
import digest_reader
import paper_notes
import saved

SUMMARIES_DIR = digest_reader.SUMMARIES_DIR
TYPES = {"news": "新聞", "paper": "論文", "video": "影片筆記", "repo": "開源專案", "model": "模型"}
TYPE_RANK = {k: i for i, k in enumerate(TYPES)}  # 同一天內新聞排前面，模型排最後

_lock = threading.Lock()
_cache: dict[str, Any] = {"sig": None, "items": []}


def _signature() -> tuple:
    """每天資料夾與裡面檔案的 mtime；digest／trends 補跑都會反映在這裡。"""
    sig = []
    for d in digest_reader.list_dates():
        p = SUMMARIES_DIR / d
        try:
            sig.append((d, max((f.stat().st_mtime for f in p.iterdir()), default=0)))
        except OSError:
            continue
    return tuple(sig)


def _id(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:12]


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _build() -> list[dict[str, Any]]:
    by_url: dict[str, dict[str, Any]] = {}

    def add(url: str, date: str, entry: dict[str, Any]) -> None:
        if not url:
            return
        cur = by_url.get(url)
        if cur is None:
            by_url[url] = {"id": _id(url), "url": url, "date": date, "last_date": date, "days": 1, **entry}
            return
        # 日期由新到舊掃，所以後來遇到的是更早的日期；內容保留最新一天的版本
        if date != cur["date"]:
            cur["days"] += 1
            cur["date"] = date

    for date in digest_reader.list_dates():
        try:
            news = briefing.day_items(date)
        except Exception:  # 單日格式壞掉不影響整個庫
            news = []
        for it in news:
            add(it["url"], date, {
                "type": "news", "title": it.get("title") or "", "summary": it.get("summary") or "",
                "category": it.get("category") or "其他", "emoji": it.get("emoji") or "",
                "tags": it.get("tags") or [], "score": it.get("score"), "source": it.get("source") or "",
                "image": it.get("image") or "", "must_read": bool(it.get("must_read")),
            })
        t = _load_json(SUMMARIES_DIR / date / "_trends.json")
        for p in (t.get("papers") or []) + (t.get("arxiv") or []):
            add(p.get("url") or "", date, {
                "type": "paper", "title": p.get("zh_title") or p.get("title") or "", "subtitle": p.get("title") or "",
                "summary": p.get("claim") or p.get("one_line") or p.get("problem") or "",
                "numbers": p.get("numbers") or "", "verdict": p.get("verdict") or "",
                "paper_id": p.get("id") or "", "score": p.get("upvotes"),
                "source": "HF 熱門" if p.get("upvotes") is not None else "arXiv",
                "category": "HF 熱門" if p.get("upvotes") is not None else "arXiv 精選",
            })
        for v in t.get("videos") or []:
            add(v.get("url") or "", date, {
                "type": "video", "title": v.get("title") or "", "summary": v.get("summary") or "",
                "source": v.get("channel") or "", "category": v.get("channel") or "其他",
                "image": v.get("thumbnail") or "", "note_path": v.get("note_path") or "", "note_key": v.get("key") or "",
            })
        for r in t.get("repos") or []:
            add(r.get("url") or "", date, {
                "type": "repo", "title": r.get("repo") or "", "summary": r.get("one_line") or r.get("description") or "",
                "score": r.get("stars"), "source": r.get("language") or "", "category": r.get("language") or "其他",
            })
        for m in t.get("models") or []:
            add(m.get("url") or "", date, {
                "type": "model", "title": m.get("id") or "", "summary": m.get("one_line") or "",
                "score": m.get("likes"), "source": m.get("task") or "", "category": m.get("task") or "其他",
            })
    items = list(by_url.values())
    # 分數單位各類型不同（新聞 0–10、論文票數、星數、likes），跨類型排「高分」改比類型內的百分位
    for t in TYPES:
        group = sorted((it for it in items if it["type"] == t), key=lambda it: float(it.get("score") or 0))
        for i, it in enumerate(group):
            it["pct"] = (i + 1) / len(group) if it.get("score") is not None else 0.0
    return items


def _items() -> list[dict[str, Any]]:
    sig = _signature()
    with _lock:
        if _cache["sig"] != sig:
            _cache["items"] = _build()
            _cache["sig"] = sig
        return _cache["items"]


def _saved_urls() -> set[str]:
    return {str(x.get("url")) for x in saved._load().values() if isinstance(x, dict) and x.get("url")}


def query(type_: str = "", category: str = "", q: str = "", since: str = "", saved_only: bool = False,
          sort: str = "date", offset: int = 0, limit: int = 40) -> dict[str, Any]:
    items = _items()
    saved_urls = _saved_urls()
    notes = paper_notes._scan_notes()
    terms = [w for w in q.lower().split() if w]

    def match_common(it: dict[str, Any]) -> bool:
        if since and it["last_date"] < since:
            return False
        if saved_only and it["url"] not in saved_urls:
            return False
        if terms:
            hay = " ".join([it["title"], it.get("subtitle", ""), it["summary"], it.get("source", ""),
                            it.get("category", ""), " ".join(it.get("tags") or [])]).lower()
            if not all(w in hay for w in terms):
                return False
        return True

    base = [it for it in items if match_common(it)]
    # 篩選列的數字：類型數跟著搜尋／時間走；分類數再跟著類型走
    type_counts: dict[str, int] = {}
    for it in base:
        type_counts[it["type"]] = type_counts.get(it["type"], 0) + 1
    in_type = [it for it in base if not type_ or it["type"] == type_]
    cat_counts: dict[str, int] = {}
    if type_:
        for it in in_type:
            cat_counts[it["category"]] = cat_counts.get(it["category"], 0) + 1
    rows = [it for it in in_type if not category or it["category"] == category]

    if sort == "score":
        rows.sort(key=lambda it: (it.get("pct", 0), it["last_date"]), reverse=True)
    else:
        rows.sort(key=lambda it: (it["last_date"], -TYPE_RANK[it["type"]], float(it.get("score") or 0)), reverse=True)

    page = []
    for it in rows[offset: offset + limit]:
        out = {k: v for k, v in it.items() if k != "pct"}
        out["saved"] = it["url"] in saved_urls
        if it["type"] == "paper" and it.get("paper_id") in notes:
            out["note_path"] = notes[it["paper_id"]]
        page.append(out)
    dates = [it["date"] for it in items]
    return {
        "total": len(rows),
        "items": page,
        "types": [{"key": k, "label": v, "count": type_counts.get(k, 0)} for k, v in TYPES.items()],
        "categories": sorted(({"key": k, "count": n} for k, n in cat_counts.items()), key=lambda c: -c["count"]),
        "range": {"first": min(dates) if dates else None, "last": max(dates) if dates else None, "all": len(items)},
    }
