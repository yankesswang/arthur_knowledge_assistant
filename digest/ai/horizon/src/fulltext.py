"""Lightweight article full-text fetcher.

Used to give the AI scorer real article body when a feed only provides a
title (many RSS / ticker-news feeds have empty summaries). Best-effort:
returns "" on any failure so the pipeline never breaks.
"""

import asyncio
import os

# Firecrawl resolves redirects (e.g. Google News), renders JS, and bypasses
# most bot-blocks — succeeds where the plain httpx fetch below fails. Uses the
# cloud API; FIRECRAWL_API_KEY is optional (free keyless tier works, rate-limited).
FIRECRAWL_ENDPOINT = "https://api.firecrawl.dev/v1/scrape"


async def firecrawl_fetch(url: str, max_chars: int = 6000, timeout: float = 60.0) -> str:
    if not url or not url.startswith("http"):
        return ""
    try:
        import httpx

        headers = {"Content-Type": "application/json"}
        key = os.environ.get("FIRECRAWL_API_KEY")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                FIRECRAWL_ENDPOINT,
                headers=headers,
                json={"url": url, "formats": ["markdown"], "onlyMainContent": True},
            )
        if resp.status_code != 200:
            return ""
        md = ((resp.json() or {}).get("data") or {}).get("markdown") or ""
        return " ".join(md.split())[:max_chars].strip()
    except Exception:
        return ""


_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


async def playwright_enrich_all(items, concurrency: int = 5, min_gain: int = 400,
                                per_timeout: int = 25000, max_chars: int = 8000) -> int:
    """Fetch full article text via headless Chromium for every item, in place.

    Playwright follows Google-News redirects and renders JS, so it gets the real
    publisher article where a plain HTTP fetch can't. Each item's ``content`` is
    replaced only when the fetched text is substantially longer than what it
    already had (the feed summary). Best-effort: returns how many were filled and
    never raises (falls back to existing content on any failure).
    """
    targets = [it for it in items if str(getattr(it, "url", "")).startswith("http")]
    if not targets:
        return 0
    try:
        from playwright.async_api import async_playwright
    except Exception:
        return 0

    filled = 0
    sem = asyncio.Semaphore(concurrency)
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)

        async def _one(it):
            nonlocal filled
            async with sem:
                page = await browser.new_page(user_agent=_UA)
                try:
                    await page.goto(str(it.url), wait_until="domcontentloaded", timeout=per_timeout)
                    await page.wait_for_timeout(2500)  # let Google-News JS-redirect to publisher
                    text = await page.evaluate(
                        "() => { const e = document.querySelector('article') || "
                        "document.querySelector('main') || document.body; return e ? e.innerText : ''; }"
                    )
                    text = " ".join((text or "").split())
                    if len(text) > len((getattr(it, "content", "") or "")) + min_gain:
                        it.content = text[:max_chars]
                        filled += 1
                except Exception:
                    pass
                finally:
                    try:
                        await page.close()
                    except Exception:
                        pass

        await asyncio.gather(*[_one(it) for it in targets], return_exceptions=True)
        try:
            await browser.close()
        except Exception:
            pass
    return filled


# Domains where fetching the URL won't yield useful article text.
_SKIP = ("reddit.com", "news.ycombinator.com", "twitter.com", "x.com", "youtube.com")


async def fetch_fulltext(url: str, max_chars: int = 4000, timeout: float = 8.0) -> str:
    if not url or not url.startswith("http"):
        return ""
    if any(d in url for d in _SKIP):
        return ""
    try:
        import httpx
        from bs4 import BeautifulSoup

        async with httpx.AsyncClient(follow_redirects=True, timeout=timeout) as client:
            resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; HorizonBot/1.0)"})
        if resp.status_code != 200 or "html" not in resp.headers.get("content-type", "").lower():
            return ""

        soup = BeautifulSoup(resp.text, "lxml")
        for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form", "noscript"]):
            tag.decompose()

        root = soup.find("article") or soup.find("main") or soup.body or soup
        find_all = getattr(root, "find_all", None)
        paras = [p.get_text(" ", strip=True) for p in (find_all("p") if find_all else [])]
        text = "\n".join(t for t in paras if len(t) > 40)
        if len(text) < 200:  # fallback when the page isn't <p>-structured
            text = root.get_text(" ", strip=True)
        return " ".join(text.split())[:max_chars].strip()
    except Exception:
        return ""


async def enrich_missing(items, min_len: int = 200, concurrency: int = 8) -> int:
    """For items whose content is empty/too short, fetch the article body in
    place. Returns the number of items successfully filled."""
    targets = [it for it in items if len(((getattr(it, "content", "") or "")).strip()) < min_len]
    if not targets:
        return 0
    sem = asyncio.Semaphore(concurrency)
    filled = 0

    async def _one(it):
        nonlocal filled
        async with sem:
            txt = await fetch_fulltext(str(getattr(it, "url", "")))
            if txt and len(txt) > len((getattr(it, "content", "") or "")):
                it.content = txt
                filled += 1

    await asyncio.gather(*[_one(it) for it in targets], return_exceptions=True)
    return filled
