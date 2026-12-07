"""AI 收藏庫：從每日 digest 勾選重要的東西，集中保存並自動分類。

每天的新聞、論文、影片、開源專案都會被隔天的內容蓋掉。portal 上每則都有「收藏」
按鈕 → api_server POST /api/saved → 存進 data/saved/items.json（以 URL 為 key，
不會重複），背景用 gpt-5.4-mini 依固定分類表歸類＋補標籤。portal「收藏」分頁
依分類瀏覽、改分類、寫備註、移除。

每次變動都重寫 Obsidian 的「AI Knowledge/AI 收藏庫.md」（依分類列出），
在 Obsidian 也看得到同一份清單。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

STORE = Path(__file__).parent / "data" / "saved" / "items.json"
OBSIDIAN_MD = Path(os.environ.get(
    "SAVED_OBSIDIAN_MD",
    str(Path.home() / "Documents" / "arthurwang_DB" / "AI Knowledge" / "AI 收藏庫.md")))
MODEL = os.environ.get("HORIZON_SAVED_MODEL", "gpt-4o-mini")
UV = os.environ.get("UV_BIN", str(Path.home() / ".local" / "bin" / "uv"))
HERE = Path(__file__).parent

# 分類表依 data/config.json 的 profile.focus 訂；LLM 只能從這裡挑，使用者可在 portal 改
CATEGORIES = [
    "Agent 工程",
    "Coding Agent 與開發工具",
    "LLM 訓練與後訓練",
    "推論效率與成本",
    "評測與可靠性",
    "多模態",
    "產業與大廠動態",
    "開源專案與工具",
    "其他",
]
TYPES = {"news": "新聞", "paper": "論文", "video": "影片", "repo": "專案", "model": "模型"}
# 前端送來的欄位只收這些，避免把整包資料塞進收藏
FIELDS = ("type", "title", "url", "summary", "source", "digest_date", "paper_id",
          "claim", "numbers", "verdict", "channel", "note_path", "thumbnail", "image")

_lock = threading.RLock()


def _id(url: str) -> str:
    return hashlib.sha1(url.strip().encode()).hexdigest()[:12]


def _load() -> dict[str, dict]:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(items: dict[str, dict]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STORE)
    _export_obsidian(items)


def list_items() -> dict:
    with _lock:
        items = sorted(_load().values(), key=lambda x: x.get("saved_at", 0), reverse=True)
    return {"items": items, "categories": CATEGORIES, "types": TYPES}


def saved_urls() -> list[str]:
    with _lock:
        return [x["url"] for x in _load().values()]


def add(payload: dict) -> dict:
    url = str(payload.get("url") or "").strip()
    title = str(payload.get("title") or "").strip()
    if not url.startswith("http") or not title:
        raise ValueError("需要 url 與 title")
    if payload.get("type") not in TYPES:
        raise ValueError(f"type 必須是 {list(TYPES)}")
    sid = _id(url)
    with _lock:
        items = _load()
        if sid in items:
            return items[sid]
        item: dict = {k: str(payload.get(k) or "")[:2000] for k in FIELDS}
        item.update({"id": sid, "url": url, "title": title[:300], "saved_at": time.time(),
                     "category": "", "tags": [], "note": "", "classified": False})
        items[sid] = item
        _save(items)
    threading.Thread(target=_classify_bg, args=(sid,), daemon=True).start()
    return item


def remove(sid: str) -> bool:
    with _lock:
        items = _load()
        if items.pop(sid, None) is None:
            return False
        _save(items)
        return True


def update(sid: str, category: str | None = None, note: str | None = None) -> dict:
    with _lock:
        items = _load()
        if sid not in items:
            raise KeyError(sid)
        if category is not None:
            if category not in CATEGORIES:
                raise ValueError("不在分類表裡")
            items[sid]["category"] = category
            items[sid]["classified"] = True
            items[sid]["manual_category"] = True
        if note is not None:
            items[sid]["note"] = note[:2000]
        _save(items)
        return items[sid]


# ── 自動分類 ─────────────────────────────────────────────────────────────────

PROMPT = """把一則讀者收藏的 AI 內容歸進分類表，並給 2–4 個標籤。
分類表（只能選一個，照抄文字）：{cats}

類型：{type}
標題：{title}
摘要：{summary}
來源：{source}

只回 JSON：{{"category": "分類", "tags": ["標籤", "..."]}}
標籤用繁體中文或通用英文術語（如 MCP、RLHF、KV cache），要具體，不要「AI」「技術」這種泛詞。"""


def _classify_bg(sid: str) -> None:
    """api_server 用系統 python 跑、沒有 horizon venv 的套件，所以分類另開 `uv run` 子行程。"""
    try:
        r = subprocess.run([UV, "run", "python", "saved.py", "--classify", sid],
                           cwd=str(HERE), capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1:] or ["分類失敗"])
    except Exception as e:  # 分類失敗就留在「其他」，不影響收藏本身
        with _lock:
            items = _load()
            if sid in items and not items[sid].get("category"):
                items[sid].update(category="其他", classified=True, classify_error=str(e)[:200])
                _save(items)


async def _classify(sid: str) -> None:
    from dotenv import load_dotenv

    from src.ai.client import create_ai_client
    from src.ai.utils import parse_json_response
    from src.storage.manager import StorageManager

    with _lock:
        it = dict(_load().get(sid) or {})
    if not it:
        return
    load_dotenv(Path(__file__).parent / ".env")
    ai_cfg = StorageManager(data_dir=str(Path(__file__).parent / "data")).load_config().ai
    if ai_cfg.provider.value == "openai":
        ai_cfg = ai_cfg.model_copy(update={"model": MODEL})
    client = create_ai_client(ai_cfg)
    summary = " ".join(x for x in (it.get("summary"), it.get("claim"), it.get("numbers")) if x)
    resp = await client.complete(
        system="你是 AI 知識庫的編目員。繁體中文，只回 JSON。",
        user=PROMPT.format(cats="、".join(CATEGORIES), type=TYPES.get(it["type"], it["type"]),
                           title=it["title"], summary=summary[:800] or "（無）", source=it.get("source") or it.get("channel") or ""),
        temperature=0.1,
        max_tokens=300,
    )
    raw = parse_json_response(resp) or {}
    cat = raw.get("category") if raw.get("category") in CATEGORIES else "其他"
    tags = [str(t)[:24] for t in raw.get("tags") or [] if t][:4]
    with _lock:
        items = _load()
        if sid in items and not items[sid].get("manual_category"):
            items[sid].update(category=cat, tags=tags, classified=True)
            _save(items)


# ── Obsidian 匯出 ────────────────────────────────────────────────────────────

def _export_obsidian(items: dict[str, dict]) -> None:
    by_cat: dict[str, list[dict]] = {c: [] for c in CATEGORIES}
    for it in sorted(items.values(), key=lambda x: x.get("saved_at", 0), reverse=True):
        by_cat.setdefault(it.get("category") or "其他", []).append(it)
    L = ["---", "title: AI 收藏庫", "tags:", "  - AI收藏", "---", "",
         "# AI 收藏庫", "",
         f"> 從每日 AI digest 勾選收藏，自動分類。共 {len(items)} 則，"
         f"更新於 {datetime.now():%Y-%m-%d %H:%M}。在 portal「AI 新聞 → 收藏」可以改分類與備註。", ""]
    toc = [f"[[#{c}|{c} {len(v)}]]" for c, v in by_cat.items() if v]
    if toc:
        L += ["**目錄**：" + "　".join(toc), ""]
    for cat, rows in by_cat.items():
        if not rows:
            continue
        L += [f"## {cat}", ""]
        for it in rows:
            kind = TYPES.get(it.get("type", ""), "")
            date = datetime.fromtimestamp(it.get("saved_at", 0)).strftime("%Y-%m-%d")
            verdict = f"〔{it['verdict']}〕" if it.get("verdict") else ""
            L.append(f"- [ ] `{kind}` {verdict}[{it['title']}]({it['url']})　{date}")
            if it.get("note_path"):
                L.append(f"  - 筆記：[[{Path(it['note_path']).stem}]]")
            line = it.get("claim") or it.get("summary")
            if line:
                L.append(f"  - {line[:160]}")
            if it.get("numbers"):
                L.append(f"  - 數字：{it['numbers']}")
            if it.get("tags"):
                L.append("  - " + " ".join(f"#{t.replace(' ', '_')}" for t in it["tags"]))
            if it.get("note"):
                L.append(f"  - 備註：{it['note']}")
        L.append("")
    try:
        OBSIDIAN_MD.parent.mkdir(parents=True, exist_ok=True)
        OBSIDIAN_MD.write_text("\n".join(L), encoding="utf-8")
    except OSError:
        pass  # vault 暫時寫不進去（dataless / 權限）就算了，下次變動會再寫


if __name__ == "__main__":
    import argparse
    import asyncio

    ap = argparse.ArgumentParser(description="AI 收藏庫工具")
    ap.add_argument("--classify", metavar="ID", help="替一則收藏做自動分類（api_server 會呼叫）")
    ap.add_argument("--export", action="store_true", help="重寫 Obsidian 的 AI 收藏庫.md")
    args = ap.parse_args()
    if args.classify:
        asyncio.run(_classify(args.classify))
    if args.export:
        with _lock:
            _export_obsidian(_load())
    sys.exit(0)
