"""LinkedIn 貼文的延伸素材：同主題的其他報導、論文／影片、社群討論，以及原文圖片候選。

linkedin.py 每篇候選會呼叫 ``gather()``，拿到：

* ``sources``——給撰寫 LLM 交叉引用的其他來源（S1、S2…），每則附節錄：
  - 當天同主題報導（選題 LLM 標的 related id）
  - 前 7 天同主題報導（罕見 tag／標題字詞重疊，純計算；「LLM」「AI Agents」這種滿街都是的 tag 不算）
  - 熱門論文／影片筆記（_trends.json，選題 LLM 標的 P*/V*）
  - 社群討論：Hacker News 討論串（Algolia 找、Firebase 拿依排名的留言）、Reddit 原串留言
    （Reddit 的 .json 會 403，改走 thread 的 .rss）
* ``article``——原文全文；Reddit 串抓不到網頁全文，改用貼文本文
* ``images``——依優先序排好的圖片候選（原文正文圖 → 原文自帶圖 → 相關來源的圖），
  由 linkedin.py 依序下載；全部失敗才用生成圖卡

只用 httpx 與標準庫；所有網路呼叫失敗都回空，不擋貼文產生。
"""

from __future__ import annotations

import ast
import asyncio
import html
import json
import math
import re
from datetime import datetime, timedelta
from typing import Any

import httpx

import digest_reader

SUMMARIES_DIR = digest_reader.SUMMARIES_DIR
PAST_DAYS = 7
MAX_SAME_DAY = 2
MAX_PAST = 2
MAX_TRENDS = 2
RELATED_CHARS = 2500
COMMENTS = 6
COMMENT_CHARS = 380
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0 Safari/537.36")
# 站方預設分享圖、logo 之類：不算「原文的圖」
_GENERIC_IMG = re.compile(r"logo|favicon|default|placeholder|redditstatic|reddit_share|apple-touch|avatar|icon", re.I)
_STOP = set("the a an and or of to in for on with from by is are be as at it its this that how why what new your you we our "
            "using use via into than vs".split())


# ── 本地資料 ────────────────────────────────────────────────────────────────

def _records(date: str) -> list[dict[str, Any]]:
    try:
        data = json.loads((SUMMARIES_DIR / date / "_all_items.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in data.get("items", []) if r.get("selected")]


def _figures(date: str) -> dict[str, list[dict[str, Any]]]:
    try:
        return json.loads((SUMMARIES_DIR / date / "_figures.json").read_text(encoding="utf-8")).get("figures") or {}
    except (OSError, ValueError):
        return {}


def english_titles(date: str) -> dict[str, str]:
    """day_items 的標題是翻好的中文；搜 HN 要用原文標題。"""
    return {r["url"]: r.get("title") or "" for r in _records(date)}


def _as_list(v: Any) -> list:
    if isinstance(v, list):
        return v
    if isinstance(v, str) and v.startswith("["):
        try:
            return ast.literal_eval(v)
        except (ValueError, SyntaxError):
            return []
    return []


def trends_entries(date: str) -> list[dict[str, Any]]:
    """熱門論文（P*）與影片筆記（V*），給選題 LLM 標相關、給撰寫當佐證。"""
    try:
        t = json.loads((SUMMARIES_DIR / date / "_trends.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for i, p in enumerate((t.get("papers") or [])[:10] + (t.get("arxiv") or [])[:4], 1):
        text = "；".join(x for x in (p.get("problem"), p.get("claim"), p.get("numbers"), p.get("limits")) if x)
        out.append({"key": f"P{i}", "kind": "論文", "title": p.get("title") or "", "zh_title": p.get("zh_title") or "",
                    "source": p.get("org") or "arXiv", "url": p.get("url") or "",
                    "text": text or (p.get("abstract") or "")[:600], "figures": _as_list(p.get("figures"))})
    for i, v in enumerate((t.get("videos") or [])[:10], 1):
        out.append({"key": f"V{i}", "kind": "影片", "title": v.get("title") or "", "zh_title": "",
                    "source": v.get("channel") or "YouTube", "url": v.get("url") or "",
                    "text": (v.get("summary") or "")[:600], "figures": []})
    return out


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9][a-z0-9.+-]{2,}", (text or "").lower()) if w not in _STOP}


def _norm_tags(tags: Any) -> set[str]:
    return {re.sub(r"\s+", " ", str(t).strip().lstrip("#").lower()) for t in _as_list(tags) or [] if str(t).strip()}


def past_related(date: str, url: str, title_en: str, tags: list[str]) -> list[dict[str, Any]]:
    """前 PAST_DAYS 天講同一件事的精選。

    只算「罕見」的 tag 與標題字詞（在這段期間出現比例低於門檻）：通用 tag 會把整週的 agent 新聞都串在一起。
    分數＝罕見 tag 重疊 ×2 ＋ 罕見標題字重疊，≥3 才算。
    """
    base = datetime.strptime(date, "%Y-%m-%d")
    window = []
    for off in range(0, PAST_DAYS + 1):
        d = (base - timedelta(days=off)).strftime("%Y-%m-%d")
        window += [(d, r) for r in _records(d)]
    n = max(len(window), 1)
    tag_df: dict[str, int] = {}
    word_df: dict[str, int] = {}
    for _, r in window:
        for t in _norm_tags(r.get("tags")):
            tag_df[t] = tag_df.get(t, 0) + 1
        for w in _words(r.get("title") or ""):
            word_df[w] = word_df.get(w, 0) + 1
    rare_tag = lambda t: tag_df.get(t, 0) / n < 0.04  # noqa: E731
    rare_word = lambda w: word_df.get(w, 0) / n < 0.03  # noqa: E731
    my_tags = {t for t in _norm_tags(tags) if rare_tag(t)}
    my_words = {w for w in _words(title_en) if rare_word(w)}
    scored = []
    for d, r in window:
        if d == date or r.get("url") == url:
            continue
        shared_tags = my_tags & _norm_tags(r.get("tags"))
        shared_words = my_words & _words(r.get("title") or "")
        score = 2 * len(shared_tags) + len(shared_words)
        if score >= 3:
            scored.append((score + 0.01 * math.log(n), d, r))
    scored.sort(key=lambda x: -x[0])
    seen, out = set(), []
    for _, d, r in scored:
        if r["url"] in seen:
            continue
        seen.add(r["url"])
        out.append({"date": d, "title": r.get("title") or "", "url": r["url"], "source": r.get("source") or "",
                    "summary": r.get("summary") or "", "figures": _figures(d).get(r["url"]) or []})
        if len(out) >= MAX_PAST:
            break
    return out


# ── 網路 ────────────────────────────────────────────────────────────────────

def _strip_html(s: str) -> str:
    s = re.sub(r"<p>", "\n", s or "")
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"[ \t]+", " ", html.unescape(s)).strip()


async def hn_discussion(client: httpx.AsyncClient, url: str, title_en: str) -> dict[str, Any] | None:
    """Hacker News 上這篇的討論串：先用網址找、找不到用標題；留言取 HN 排名前幾則。"""
    hits: list[dict] = []
    my_words = _words(title_en)
    searches = [({"query": url, "restrictSearchableAttributes": "url", "tags": "story", "hitsPerPage": 5}, False)]
    # 標題太短（像「v0.23.0」）用標題搜只會撈到無關的串
    if len(my_words) >= 3:
        searches.append(({"query": title_en, "tags": "story", "hitsPerPage": 10}, True))
    for params, need_overlap in searches:
        try:
            r = await client.get("https://hn.algolia.com/api/v1/search", params=params)
            hits = [h for h in r.json().get("hits", []) if (h.get("num_comments") or 0) >= 5
                    and (not need_overlap or len(my_words & _words(h.get("title") or "")) >= 2)]
        except Exception:  # noqa: BLE001
            hits = []
        if hits:
            break
    if not hits:
        return None
    hit = max(hits, key=lambda h: h.get("num_comments") or 0)
    sid = hit.get("objectID")
    try:
        story = (await client.get(f"https://hacker-news.firebaseio.com/v0/item/{sid}.json")).json() or {}
        kids = (story.get("kids") or [])[: COMMENTS + 4]  # kids 依 HN 排名排序
        got = await asyncio.gather(*(client.get(f"https://hacker-news.firebaseio.com/v0/item/{k}.json") for k in kids),
                                   return_exceptions=True)
    except Exception:  # noqa: BLE001
        return None
    comments = []
    for g in got:
        if isinstance(g, BaseException):
            continue
        c = g.json() or {}
        text = _strip_html(c.get("text") or "")
        if c.get("dead") or c.get("deleted") or len(text) < 60:
            continue
        comments.append(f"- {text[:COMMENT_CHARS]}")
        if len(comments) >= COMMENTS:
            break
    if not comments:
        return None
    return {"kind": "社群討論", "title": f"HN 討論：{hit.get('title') or title_en}", "source": "Hacker News",
            "url": f"https://news.ycombinator.com/item?id={sid}",
            "meta": f"{hit.get('points') or 0} points · {hit.get('num_comments') or 0} comments",
            "excerpt": "\n".join(comments)}


async def reddit_thread(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    """Reddit 原串：本文（當原文用）、附圖、依讚數排的留言。走 thread 的 .rss（.json 會 403）。"""
    import feedparser

    out: dict[str, Any] = {"text": "", "images": [], "discussion": None}
    m = re.match(r"(https://(?:www\.|old\.)?reddit\.com/r/([^/]+)/comments/[^/]+)", url)
    if not m:
        return out
    body = ""
    for attempt in range(2):
        try:
            r = await client.get(m.group(1) + "/.rss", params={"sort": "top", "limit": 20}, headers={"User-Agent": UA})
        except Exception:  # noqa: BLE001
            return out
        if r.status_code == 429 and attempt == 0:
            await asyncio.sleep(min(int(r.headers.get("Retry-After", "5") or 5), 10))
            continue
        body = r.text if r.status_code == 200 else ""
        break
    feed = feedparser.parse(body)
    if not feed.entries:
        return out

    def content(e) -> str:
        return (e.get("content") or [{}])[0].get("value", "") or e.get("summary", "")

    post, comments_raw = feed.entries[0], feed.entries[1:]
    post_html = html.unescape(content(post))
    out["text"] = _strip_html(re.sub(r"<!-- SC_(?:OFF|ON) -->", "", post_html))[:7000]
    imgs = re.findall(r'https://(?:i|preview)\.redd\.it/[^"\s<>]+', post_html)
    seen: set[str] = set()
    out["images"] = [u.replace("&amp;", "&") for u in imgs if not (u in seen or seen.add(u))][:3]
    comments = []
    for e in comments_raw:
        text = _strip_html(html.unescape(content(e)))
        if len(text) < 60:
            continue
        text = re.sub(r"\s+", " ", text)
        comments.append(f"- {text[:COMMENT_CHARS]}")
        if len(comments) >= COMMENTS:
            break
    if comments:
        out["discussion"] = {"kind": "社群討論", "title": f"Reddit 原串留言：{post.get('title') or ''}",
                             "source": f"r/{m.group(2)}", "url": m.group(1), "meta": f"前 {len(comments)} 則高讚留言",
                             "excerpt": "\n".join(comments)}
    return out


async def og_image(client: httpx.AsyncClient, url: str) -> str | None:
    """原文自帶的分享圖（og:image / twitter:image）。站方預設 logo 不算。"""
    if any(h in url for h in ("reddit.com", "news.ycombinator.com", "youtube.com", "x.com", "twitter.com")):
        return None
    try:
        r = await client.get(url, headers={"User-Agent": UA})
        head = r.text[:200_000]
    except Exception:  # noqa: BLE001
        return None
    for prop in ("og:image", "twitter:image", "twitter:image:src"):
        m = (re.search(rf'<meta[^>]+(?:property|name)=["\']{prop}["\'][^>]+content=["\']([^"\']+)', head, re.I)
             or re.search(rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']{prop}["\']', head, re.I))
        if m:
            src = html.unescape(m.group(1)).strip()
            if src.startswith("//"):
                src = "https:" + src
            if src.startswith("http") and not _GENERIC_IMG.search(src):
                return src
    return None


# ── 組裝 ────────────────────────────────────────────────────────────────────

async def gather(date: str, pick: dict[str, Any], items: list[dict[str, Any]], trends: list[dict[str, Any]]) -> dict[str, Any]:
    from src.ai.article_fetch import fetch_article_text

    it = pick["item"]
    titles_en = english_titles(date)
    title_en = titles_en.get(it["url"]) or it["title"]
    by_id = {x["id"]: x for x in items}
    same_day = [by_id[i] for i in pick.get("related_ids") or [] if i in by_id and by_id[i]["url"] != it["url"]][:MAX_SAME_DAY]
    trend_map = {t["key"]: t for t in trends}
    trend_hits = [trend_map[k] for k in pick.get("trend_keys") or [] if k in trend_map][:MAX_TRENDS]
    past = past_related(date, it["url"], title_en, it.get("tags") or [])
    is_reddit = "reddit.com" in it["url"]

    async with httpx.AsyncClient(follow_redirects=True, timeout=12.0) as client:
        main_text, og, hn, rd, rel_texts = await asyncio.gather(
            fetch_article_text(it["url"], max_chars=7000),
            og_image(client, it["url"]),
            hn_discussion(client, it["url"], title_en),
            reddit_thread(client, it["url"]) if is_reddit else asyncio.sleep(0, result=None),
            asyncio.gather(*(fetch_article_text(x["url"], max_chars=RELATED_CHARS) for x in same_day + past)),
        )

    sources: list[dict[str, Any]] = []
    for x, text in zip(same_day + past, rel_texts):
        when = "當天" if x in same_day else x["date"]
        sources.append({"kind": "同主題報導", "title": titles_en.get(x["url"]) or x["title"], "source": x.get("source") or "",
                        "url": x["url"], "meta": when,
                        "excerpt": text or re.sub(r"\s+", " ", x.get("summary") or "")[:800]})
    for t in trend_hits:
        sources.append({"kind": t["kind"], "title": t["title"], "source": t["source"], "url": t["url"],
                        "meta": t.get("zh_title") or "", "excerpt": t["text"]})
    for d in (hn, (rd or {}).get("discussion")):
        if d:
            sources.append(d)
    for i, s in enumerate(sources, 1):
        s["key"] = f"S{i}"

    # 圖片候選，分三層：原文正文圖 → 原文自帶的圖 → 相關來源的圖
    def fig(src: str, tier: int, credit: str, referer: str, caption: str = "") -> dict[str, Any]:
        # source_url：第 3 層（相關來源的圖）只有在貼文真的引用那個來源時才會用
        return {"src": src, "tier": tier, "credit": credit, "referer": referer, "caption": caption, "source_url": referer}

    credit = it.get("source") or "原文"
    images = [fig(f["src"], 1, credit, it["url"], f.get("explain") or f.get("caption") or "") for f in it.get("figures") or []]
    images += [fig(u, 2, credit, it["url"]) for u in (rd or {}).get("images") or []]
    if og:
        images.append(fig(og, 2, credit, it["url"], "原文分享圖"))
    for x in same_day + past:
        images += [fig(f["src"], 3, x.get("source") or "相關報導", x["url"], f.get("explain") or f.get("caption") or "")
                   for f in x.get("figures") or []]
    for t in trend_hits:
        images += [fig(f["src"], 3, t["source"], t["url"], f.get("caption") or "") for f in t.get("figures") or [] if f.get("src")]

    return {"article": main_text or (rd or {}).get("text") or None, "sources": sources, "images": images}
