#!/usr/bin/env python3
"""Parse Horizon daily summary markdown into structured JSON for the portal reader.

The pipeline writes per-category markdown files under
``data/summaries/<YYYY-MM-DD>/<emoji category>.md``. Each category file shares a
consistent item layout, e.g.::

    <a id="item-1"></a>
    ## [Title](https://url) ⭐️ 9.0/10

    ![](https://image)            # optional

    Summary paragraph...

    rss · OpenAI News · Jun 18, 08:00

    **背景**: background text

    **標籤**: `#AI`, `#Healthcare`

The ``🔥 今日必追`` file is the cross-category "must-read" headline set; it also
carries the day's overview blurb and a stats table. Everything here is plain
parsing — no pipeline re-run required, so historical days render too.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

SUMMARIES_DIR = Path(__file__).parent / "data" / "summaries"

# Filename (without .md) → display label without emoji. The leading emoji is
# kept separately so the frontend can render it as a badge.
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# `## [title](url) ⭐️ 9.0/10`  — url has no spaces; score optional.
_ITEM_HEADER_RE = re.compile(
    r"^##\s+\[(?P<title>.*?)\]\((?P<url>https?://[^\s)]+)\)(?:\s*⭐️?\s*(?P<score>[\d.]+)\s*/\s*10)?\s*$"
)
_IMAGE_RE = re.compile(r"^!\[[^\]]*\]\((?P<src>https?://[^\s)]+)\)\s*$")
# `rss · OpenAI News · Jun 18, 08:00`
_META_RE = re.compile(r"^(?P<stype>[A-Za-z0-9_]+)\s+·\s+(?P<source>.+?)\s+·\s+(?P<when>.+?)\s*$")
_BACKGROUND_RE = re.compile(r"^\*\*背景\*\*[:：]\s*(?P<text>.+)$")
_TAGS_RE = re.compile(r"^\*\*標籤\*\*[:：]\s*(?P<text>.+)$")
# `<details><summary>📖 原文全文（繁中）</summary> ... </details>` — full-article translation.
_FULL_ARTICLE_RE = re.compile(
    r"<details><summary>[^<]*原文全文[^<]*</summary>\s*(?P<text>.*?)\s*</details>",
    re.S,
)
_TAG_TOKEN_RE = re.compile(r"#([^,`]+)")
# Stats table data row: `| 141 篇 | 48h | 131 篇 | **46 篇** |`
_STATS_ROW_RE = re.compile(r"^\|\s*([\d,]+)\s*篇\s*\|\s*([^|]+?)\s*\|\s*([\d,]+)\s*篇\s*\|\s*\*\*([\d,]+)\s*篇\*\*\s*\|")


def list_dates() -> list[str]:
    """Return available digest dates, newest first."""
    if not SUMMARIES_DIR.is_dir():
        return []
    dates = [p.name for p in SUMMARIES_DIR.iterdir() if p.is_dir() and _DATE_RE.match(p.name)]
    return sorted(dates, reverse=True)


def latest_date() -> str | None:
    dates = list_dates()
    return dates[0] if dates else None


def _split_emoji(stem: str) -> tuple[str, str]:
    """Split a filename stem like '🔥 今日必追' into (emoji, label)."""
    parts = stem.split(" ", 1)
    if len(parts) == 2 and not parts[0].isascii():
        return parts[0], parts[1].strip()
    return "", stem.strip()


def _parse_tags(text: str) -> list[str]:
    return [t.strip().strip("`").strip() for t in _TAG_TOKEN_RE.findall(text) if t.strip()]


def _parse_item_block(header_match: re.Match[str], body_lines: list[str]) -> dict[str, Any]:
    """Build one item dict from its header match and the lines beneath it."""
    item: dict[str, Any] = {
        "title": header_match.group("title").strip(),
        "url": header_match.group("url").strip(),
        "score": float(header_match.group("score")) if header_match.group("score") else None,
        "image": None,
        "summary": "",
        "source_type": None,
        "source": None,
        "published": None,
        "background": None,
        "tags": [],
        "full_article": None,
    }

    # Pull out the (multi-line) full-article translation block first, then parse
    # the remaining lines field-by-field below.
    body_text = "\n".join(body_lines)
    fa = _FULL_ARTICLE_RE.search(body_text)
    if fa:
        item["full_article"] = fa.group("text").strip()
        body_text = _FULL_ARTICLE_RE.sub("", body_text)
        body_lines = body_text.splitlines()

    summary_parts: list[str] = []
    seen_meta = False
    for raw in body_lines:
        line = raw.strip()
        if not line:
            continue

        img = _IMAGE_RE.match(line)
        if img and item["image"] is None:
            item["image"] = img.group("src")
            continue

        bg = _BACKGROUND_RE.match(line)
        if bg:
            item["background"] = bg.group("text").strip()
            continue

        tags = _TAGS_RE.match(line)
        if tags:
            item["tags"] = _parse_tags(tags.group("text"))
            continue

        meta = _META_RE.match(line)
        if meta and not seen_meta:
            item["source_type"] = meta.group("stype").strip()
            item["source"] = meta.group("source").strip()
            item["published"] = meta.group("when").strip()
            seen_meta = True
            continue

        # Anything before the meta line that isn't an image is summary prose.
        if not seen_meta:
            summary_parts.append(line)

    item["summary"] = " ".join(summary_parts).strip()
    return item


def _parse_category_file(path: Path) -> dict[str, Any]:
    emoji, label = _split_emoji(path.stem)
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    headline = ""
    stats: dict[str, Any] | None = None
    items: list[dict[str, Any]] = []

    # Locate item headers, but stop at the "被篩掉的來源" appendix.
    header_idxs: list[int] = []
    cutoff = len(lines)
    for i, line in enumerate(lines):
        if line.startswith("## 📋") or "被篩掉的來源" in line:
            cutoff = i
            break
    for i in range(cutoff):
        if _ITEM_HEADER_RE.match(lines[i]):
            header_idxs.append(i)

    for n, start in enumerate(header_idxs):
        end = header_idxs[n + 1] if n + 1 < len(header_idxs) else cutoff
        m = _ITEM_HEADER_RE.match(lines[start])
        assert m is not None
        item = _parse_item_block(m, lines[start + 1:end])
        item["rank"] = n + 1
        item["category"] = label
        item["emoji"] = emoji
        items.append(item)

    # Overview blurb ("今日看點") and stats table — only present on 今日必追.
    in_overview = False
    overview_parts: list[str] = []
    for line in lines:
        if line.startswith("## ") and "今日看點" in line:
            in_overview = True
            continue
        if in_overview:
            if line.startswith("##") or line.startswith("---"):
                break
            if line.strip():
                overview_parts.append(line.strip())
    headline = " ".join(overview_parts).strip()

    for line in lines:
        sm = _STATS_ROW_RE.match(line)
        if sm:
            stats = {
                "fetched": int(sm.group(1).replace(",", "")),
                "window": sm.group(2).strip(),
                "passed": int(sm.group(3).replace(",", "")),
                "selected": int(sm.group(4).replace(",", "")),
            }
            break

    return {
        "key": path.stem,
        "emoji": emoji,
        "label": label,
        "headline": headline,
        "stats": stats,
        "items": items,
    }


# Render order: must-read first, then a sensible newsy flow.
_CATEGORY_ORDER = [
    "🔥 今日必追",
    "📡 產業動態",
    "🤖 Agent",
    "🚀 Product",
    "📚 Research",
    "🐙 Open-source",
    "💻 Local LLM",
    "📝 其他",
]


def _category_sort_key(stem: str) -> tuple[int, str]:
    try:
        return (_CATEGORY_ORDER.index(stem), stem)
    except ValueError:
        return (len(_CATEGORY_ORDER), stem)


def _prev_date(date: str) -> str | None:
    """The chronologically previous available digest date, if any."""
    dates = list_dates()  # newest first
    if date not in dates:
        return None
    i = dates.index(date)
    return dates[i + 1] if i + 1 < len(dates) else None


def _featured_urls(date: str) -> set[str]:
    """All article URLs featured on a given date (across every category)."""
    try:
        d = parse_digest(date, dedupe=False)
    except (FileNotFoundError, ValueError):
        return set()
    return {it["url"] for c in d["categories"] for it in c["items"]}


def parse_digest(date: str, dedupe: bool = True) -> dict[str, Any]:
    """Parse one day's digest into structured JSON.

    The pipeline uses a 48h fetch window, so an article published yesterday
    reappears in today's run. With ``dedupe=True`` (default) we hide items that
    already showed up on the previous available date, attributing each story to
    the day it first broke — so consecutive front pages stay distinct.
    """
    if not _DATE_RE.match(date):
        raise ValueError(f"invalid date: {date!r}")
    day_dir = SUMMARIES_DIR / date
    if not day_dir.is_dir():
        raise FileNotFoundError(f"no digest for {date}")

    seen_before: set[str] = set()
    if dedupe:
        prev = _prev_date(date)
        if prev:
            seen_before = _featured_urls(prev)

    # figures.py 抓的正文圖片（不是封面），依 URL 併進 item["figures"]
    figures: dict[str, list] = {}
    fpath = day_dir / "_figures.json"
    if fpath.exists():
        try:
            figures = _json.loads(fpath.read_text(encoding="utf-8")).get("figures", {})
        except (OSError, ValueError):
            figures = {}

    files = sorted(day_dir.glob("*.md"), key=lambda p: _category_sort_key(p.stem))
    categories: list[dict[str, Any]] = []
    headline = ""
    stats: dict[str, Any] | None = None
    carried_over = 0

    for f in files:
        cat = _parse_category_file(f)
        if cat["headline"] and not headline:
            headline = cat["headline"]
        if cat["stats"] and stats is None:
            stats = cat["stats"]

        items = cat["items"]
        for it in items:
            it["figures"] = figures.get(it["url"], [])
        if seen_before:
            kept = [it for it in items if it["url"] not in seen_before]
            carried_over += len(items) - len(kept)
            # Re-rank so the visible list stays 1..N.
            for n, it in enumerate(kept):
                it["rank"] = n + 1
            items = kept

        # Keep categories that still have items; drop empties.
        if items:
            categories.append({"key": cat["key"], "emoji": cat["emoji"], "label": cat["label"], "items": items})

    total = sum(len(c["items"]) for c in categories)
    return {
        "date": date,
        "headline": headline,
        "stats": stats,
        "total": total,
        "deduped": dedupe and bool(seen_before),
        "carried_over": carried_over,  # how many items were hidden as repeats of the prior day
        "categories": categories,
    }


# ── "All fetched" view ─────────────────────────────────────────────────────
import json as _json

# `- ⭐️ 5.5 [title](url)` in the 被篩掉 appendix.
_FILTERED_RE = re.compile(
    r"^-\s*⭐️?\s*(?P<score>[\d.]+|\?)\s*\[(?P<title>.*?)\]\((?P<url>https?://[^\s)]+)\)"
)
def _split_section_label(section: str) -> tuple[str, str]:
    """'🤖 Agent / Coding Agent' → ('🤖', 'Agent / Coding Agent')."""
    parts = (section or "").split(" ", 1)
    if len(parts) == 2 and not parts[0].isascii():
        return parts[0], parts[1].strip()
    return "", (section or "").strip()


def _parse_filtered_appendix(date: str) -> list[dict[str, Any]]:
    """Filtered-out items from the 被篩掉的來源 appendix of 🔥 今日必追.md."""
    path = SUMMARIES_DIR / date / "🔥 今日必追.md"
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[dict[str, Any]] = []
    started = False
    for i, line in enumerate(lines):
        if "被篩掉的來源" in line:
            started = True
            continue
        if not started:
            continue
        m = _FILTERED_RE.match(line.strip())
        if not m:
            continue
        # The following indented line holds `source` + reason snippet.
        src, reason = None, ""
        if i + 1 < len(lines):
            nxt = lines[i + 1].strip()
            sm = re.match(r"^`(?P<src>[^`]+)`\s*(?P<reason>.*)$", nxt)
            if sm:
                src, reason = sm.group("src"), sm.group("reason").strip()
        score = None if m.group("score") == "?" else float(m.group("score"))
        out.append({
            "title": m.group("title").strip(), "url": m.group("url").strip(),
            "score": score, "summary": reason, "source": src, "source_type": None,
            "published": None, "tags": [], "emoji": "", "category": "", "selected": False,
        })
    return out


def parse_all_items(date: str) -> dict[str, Any]:
    """Every article that was fetched & scored that day (selected + filtered).

    Prefers the lossless `_all_items.json` the pipeline writes; falls back to
    stitching curated picks + the markdown 被篩掉 appendix for older days.
    """
    if not _DATE_RE.match(date):
        raise ValueError(f"invalid date: {date!r}")
    day_dir = SUMMARIES_DIR / date
    if not day_dir.is_dir():
        raise FileNotFoundError(f"no digest for {date}")

    jpath = day_dir / "_all_items.json"
    if jpath.is_file():
        data = _json.loads(jpath.read_text(encoding="utf-8"))
        items = []
        for r in data.get("items", []):
            emoji, label = _split_section_label(r.get("section", ""))
            items.append({
                "title": r.get("title", ""), "url": r.get("url", ""),
                "score": r.get("score"),
                "summary": r.get("summary") or r.get("reason") or "",
                "source": r.get("source"), "source_type": r.get("source_type"),
                "published": r.get("published"), "tags": r.get("tags") or [],
                "emoji": emoji, "category": label, "selected": bool(r.get("selected")),
            })
        return {
            "date": date, "source": "json",
            "counts": {
                "fetched": data.get("total_fetched"),
                "analyzed": data.get("analyzed", len(items)),
                "selected": data.get("selected", sum(1 for x in items if x["selected"])),
            },
            "items": items,
        }

    # ── Fallback: curated (selected) + filtered appendix ──
    curated = parse_digest(date, dedupe=False)
    selected_items: list[dict[str, Any]] = []
    seen = set()
    # In this pipeline the 🔥 今日必追 top picks are NOT re-listed in the section
    # files, so every category (incl. 必追) contributes distinct selected items.
    for c in curated["categories"]:
        for it in c["items"]:
            if it["url"] in seen:
                continue
            seen.add(it["url"])
            selected_items.append({**it, "category": c["label"], "emoji": c["emoji"], "selected": True})
    filtered = [f for f in _parse_filtered_appendix(date) if f["url"] not in seen]
    items = selected_items + filtered
    items.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0)))
    stats = curated.get("stats") or {}
    return {
        "date": date, "source": "markdown",
        "counts": {
            "fetched": stats.get("fetched"),
            "analyzed": stats.get("passed"),  # 過門檻 column ≈ analyzed count
            "selected": len(selected_items),
        },
        "items": items,
        "partial": True,  # markdown only keeps top picks + top-20 filtered
    }


# ── Date-range view ────────────────────────────────────────────────────────
from datetime import datetime as _datetime

# Section labels differ between sources: `_all_items.json` carries full names
# ('Agent / Coding Agent'), markdown filenames carry short ones ('Agent'), and
# old-day 必追 picks carry '今日必追'. Normalise them so a range merges cleanly.
_CANON_CATS: list[tuple[tuple[str, ...], tuple[str, str]]] = [
    (("agent",), ("🤖", "Agent")),
    (("local llm", "inference", "local-llm"), ("💻", "Local LLM")),
    (("open-source", "open source", "repos"), ("🐙", "Open-source")),
    (("research", "paper"), ("📚", "Research")),
    (("product", "startup"), ("🚀", "Product")),
    (("產業", "官方"), ("📡", "產業動態")),
    (("今日必追", "必追", "精選"), ("🔥", "精選")),
]


def _canon_category(label: str | None) -> tuple[str, str]:
    low = (label or "").lower()
    for keys, val in _CANON_CATS:
        if any(k in low for k in keys):
            return val
    return ("📝", "其他")


def _fmt_pub(p: str | None) -> str | None:
    """Normalise an ISO timestamp to 'Jun 18, 08:00'; pass through other forms."""
    if not p:
        return None
    if "T" in p:
        try:
            return _datetime.fromisoformat(p).strftime("%b %d, %H:%M")
        except ValueError:
            return p
    return p


def parse_range(start: str, end: str) -> dict[str, Any]:
    """Aggregate the selected picks across [start, end] into one digest view.

    Items are de-duplicated by URL across days (the 48h window repeats them),
    keeping the highest score and earliest date. Shape mirrors ``parse_digest``
    so the same front-end layout renders it; the first category is the
    cross-range hero (key ``🔥 今日必追``, label ``區間精選``).
    """
    if not (_DATE_RE.match(start) and _DATE_RE.match(end)):
        raise ValueError(f"invalid range: {start}..{end}")
    if start > end:
        start, end = end, start

    dates = [d for d in list_dates() if start <= d <= end]  # newest-first
    if not dates:
        raise FileNotFoundError(f"no digests in {start}..{end}")

    by_url: dict[str, dict[str, Any]] = {}
    fetched_total = 0
    for d in dates:
        alld = parse_all_items(d)
        ft = (alld.get("counts") or {}).get("fetched")
        if ft:
            fetched_total += ft
        for it in alld["items"]:
            if not it.get("selected"):
                continue
            u = it["url"]
            cur = by_url.get(u)
            if cur is None:
                by_url[u] = {**it, "date": d, "published": _fmt_pub(it.get("published"))}
            elif (it.get("score") or 0) > (cur.get("score") or 0):
                by_url[u] = {**it, "date": min(d, cur["date"]), "published": _fmt_pub(it.get("published"))}
            else:
                cur["date"] = min(cur["date"], d)

    items = sorted(by_url.values(), key=lambda r: (r.get("score") is None, -(r.get("score") or 0)))
    for it in items:
        it.setdefault("image", None)
        it.setdefault("background", None)

    hero = [{**it, "rank": i + 1} for i, it in enumerate(items[:5])]
    rest = items[5:]
    groups: dict[str, dict[str, Any]] = {}
    for it in rest:
        emoji, label = _canon_category(it.get("category"))
        key = f"{emoji} {label}"
        groups.setdefault(key, {"key": key, "emoji": emoji, "label": label, "items": []})["items"].append(it)

    categories: list[dict[str, Any]] = []
    if hero:
        categories.append({"key": "🔥 今日必追", "emoji": "🔥", "label": "區間精選", "items": hero})
    categories += sorted(groups.values(), key=lambda c: -sum((x.get("score") or 0) for x in c["items"]))

    return {
        "date": None,
        "start": start,
        "end": end,
        "days": len(dates),
        "range": True,
        "headline": f"{start} – {end}（{len(dates)} 天）區間精選 **{len(items)} 篇**。",
        "stats": {"fetched": fetched_total, "window": f"{len(dates)} 天", "passed": None, "selected": len(items)},
        "total": len(items),
        "deduped": False,
        "carried_over": 0,
        "categories": categories,
    }
