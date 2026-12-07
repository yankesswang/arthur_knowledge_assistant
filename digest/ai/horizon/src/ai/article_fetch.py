"""Fetch the readable body text of an article URL.

Used by the full-article translation feature: we download the original
blog/news page and strip it down to its main prose so it can be machine
translated. Best-effort only — returns None when the page can't be fetched
or yields too little text to be worth translating.
"""

from __future__ import annotations

import re

import httpx
from bs4 import BeautifulSoup

# Aggregator / discussion hosts whose URLs point at a thread, not an article.
# Translating these adds noise, so we skip full-text fetch for them.
_SKIP_HOSTS = (
    "reddit.com",
    "news.ycombinator.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "youtu.be",
)

# Tags that never contain article prose.
_STRIP_TAGS = ("script", "style", "nav", "header", "footer", "aside", "form",
               "noscript", "svg", "button", "iframe")


def _clean_text(text: str) -> str:
    """Collapse runs of blank lines / trailing whitespace into tidy prose."""
    lines = [ln.strip() for ln in text.splitlines()]
    out: list[str] = []
    blank = False
    for ln in lines:
        if not ln:
            if not blank and out:
                out.append("")
            blank = True
            continue
        blank = False
        out.append(ln)
    return "\n".join(out).strip()


def _truncate(text: str, max_chars: int) -> str:
    """Trim to max_chars on a paragraph boundary when possible."""
    if len(text) <= max_chars:
        return text
    cut = text.rfind("\n", 0, max_chars)
    return text[: cut if cut > max_chars // 2 else max_chars].rstrip()


def _extract_with_bs4(html: str) -> str:
    """Fallback extraction: strip non-content tags, take the main container."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(list(_STRIP_TAGS)):
        tag.decompose()
    container = soup.find("article") or soup.find("main") or soup.body or soup
    text = _clean_text(container.get_text(separator="\n"))
    return re.sub(r"[ \t]{2,}", " ", text)


def extract_main_text(html: str, max_chars: int = 6000) -> str:
    """Extract the main readable text from a page's HTML.

    Uses trafilatura's boilerplate-removal (drops nav / sidebars / footers /
    related-links), and falls back to a plain BeautifulSoup container grab when
    trafilatura returns nothing. Truncated to ``max_chars`` so downstream
    translation stays bounded.
    """
    text = ""
    try:
        import trafilatura

        extracted = trafilatura.extract(
            html,
            include_comments=False,
            include_tables=False,
            no_fallback=False,
        )
        if extracted:
            text = _clean_text(extracted)
    except Exception:
        text = ""

    if not text:
        text = _extract_with_bs4(html)

    return _truncate(text, max_chars)


async def fetch_article_text(url: str, max_chars: int = 6000) -> str | None:
    """Download ``url`` and return its main body text, or None on failure."""
    if not url.startswith("http") or any(h in url for h in _SKIP_HOSTS):
        return None
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=12.0) as client:
            resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0"})
        ctype = resp.headers.get("content-type", "")
        if "html" not in ctype and "text" not in ctype:
            return None
        text = extract_main_text(resp.text, max_chars=max_chars)
        # Too little to be a real article body — not worth translating.
        if len(text) < 200:
            return None
        return text
    except Exception:
        return None
