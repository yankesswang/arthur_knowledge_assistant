#!/usr/bin/env python3
"""完整報告的條列重點標粗：每則新聞挑出「該看哪」的關鍵片語。

摘要原文不動（推送、LinkedIn、收藏庫都直接用摘要，塞 ** 會跑出星號），
改成另存 ``data/summaries/<date>/_highlights.json``：``{url: [片語, ...]}``，
片語一定是摘要裡逐字出現的子字串，portal 渲染時把它們包成粗體。

一天一次 LLM 呼叫（全部精選一起送），由 ai-digest.sh 在 briefing 之後跑。

用法::

    uv run python highlights.py                 # 最新一天
    uv run python highlights.py --date 2026-10-01 [--force]
    uv run python highlights.py --days 14       # 補最近 14 天（已有的跳過）
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import briefing
import digest_reader

HIGHLIGHTS_FILE = "_highlights.json"
MAX_PER_ITEM = 5

SYSTEM_PROMPT = """你是 AI 新聞編輯，幫讀者在每則新聞的條列摘要裡標出「一眼就該看到」的重點。

規則：
- 每個句子最多挑 1 個片語，整則最多 {max_n} 個；不重要的句子（例如泛泛的背景）可以不挑。
- 優先挑：具體數字／規模（價格、百分比、倍數、參數量、日期）、誰做了什麼（產品或公司＋動作）、結論或影響。
- 片語長度 4–20 字，要是能獨立讀懂的意義單位，不要只挑一個公司名或一個詞。
- 片語必須「逐字」出現在該則摘要裡（含標點與空白），不要改寫、不要翻譯、不要加字。
- 只輸出 JSON，不要其他文字。"""

USER_PROMPT = """以下是今天的精選新聞摘要，每則以 [id] 開頭：

{items}

輸出 JSON：{{"<id>": ["片語1", "片語2"], ...}}"""


def highlights_path(date: str) -> Path:
    return briefing.SUMMARIES_DIR / date / HIGHLIGHTS_FILE


def load(date: str) -> dict[str, list[str]]:
    try:
        data = json.loads(highlights_path(date).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data.get("items") or {}


def _clean(raw: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, list[str]]:
    """只留逐字出現在摘要裡的片語（LLM 偶爾會改寫），並去掉互相包含的重複。"""
    by_id = {str(it["id"]): it for it in items}
    out: dict[str, list[str]] = {}
    for k, phrases in raw.items():
        it = by_id.get(str(k))
        if not it or not isinstance(phrases, list):
            continue
        summary = it["summary"]
        keep: list[str] = []
        for p in phrases:
            p = str(p).strip().strip("*")
            if len(p) < 2 or p not in summary or any(p in q or q in p for q in keep):
                continue
            keep.append(p)
        if keep:
            out[it["url"]] = keep[:MAX_PER_ITEM]
    return out


async def _pick(items: list[dict[str, Any]]) -> tuple[dict[str, list[str]], str]:
    from dotenv import load_dotenv

    from src.ai.client import create_ai_client
    from src.ai.utils import parse_json_response
    from src.storage.manager import StorageManager

    load_dotenv()
    config = StorageManager(data_dir="data").load_config()
    ai_cfg = config.ai
    if ai_cfg.provider.value == "openai":
        ai_cfg = ai_cfg.model_copy(update={"model": os.environ.get("HORIZON_HIGHLIGHTS_MODEL", "gpt-4o-mini")})
    client = create_ai_client(ai_cfg)
    lines = [f"[{it['id']}] {it['summary']}" for it in items if it.get("summary")]
    response = await client.complete(
        system=SYSTEM_PROMPT.format(max_n=MAX_PER_ITEM),
        user=USER_PROMPT.format(items="\n\n".join(lines)),
        temperature=0.2, max_tokens=4000,
    )
    raw = parse_json_response(response)
    if not isinstance(raw, dict):
        raise RuntimeError("LLM 回應無法解析成 JSON")
    return _clean(raw, items), ai_cfg.model


def generate(date: str, force: bool = False) -> dict[str, list[str]]:
    if not force and highlights_path(date).exists():
        return load(date)
    items = briefing.day_items(date)
    if not items:
        raise RuntimeError(f"{date} 沒有精選新聞")
    picked, model = asyncio.run(_pick(items))
    highlights_path(date).write_text(json.dumps({
        "date": date, "model": model,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "items": picked,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return picked


def main() -> int:
    ap = argparse.ArgumentParser(description="產生完整報告的條列重點標粗")
    ap.add_argument("--date", default=None)
    ap.add_argument("--days", type=int, default=0, help="補最近 N 天")
    ap.add_argument("--force", action="store_true", help="忽略快取重新產生")
    args = ap.parse_args()
    if args.days:
        dates = digest_reader.list_dates()[: args.days]
    else:
        d = args.date or digest_reader.latest_date()
        dates = [d] if d else []
    if not dates:
        print("沒有任何 digest", file=sys.stderr)
        return 1
    rc = 0
    for d in dates:
        try:
            got = generate(d, force=args.force)
            print(f"✅ {d} 重點標粗：{len(got)} 則、{sum(len(v) for v in got.values())} 個片語")
        except Exception as e:  # noqa: BLE001 — 補跑多天時單日失敗不中斷
            print(f"⚠️ {d} 失敗：{e}", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
