"""Free (unofficial) Google Translate via the gtx web endpoint.

No API key required. This is the same endpoint the translate.google.com
web UI uses, so it has no formal SLA and is rate-limited per IP — fine for
the daily digest's modest volume, not for bulk jobs. Each request is capped
well under the endpoint's segment limit and text is chunked on paragraph
boundaries; a small delay between chunks keeps us under the rate limit.
"""

from __future__ import annotations

import asyncio

import httpx

_ENDPOINT = "https://translate.googleapis.com/translate_a/single"

# Stay comfortably under the endpoint's per-request segment limit (~5000).
_CHUNK_CHARS = 4000
# Politeness delay between chunk requests to avoid tripping rate limits.
_INTER_CHUNK_DELAY = 0.4


def _chunk(text: str, size: int = _CHUNK_CHARS) -> list[str]:
    """Split text into <=size pieces, breaking on paragraph/line boundaries."""
    chunks: list[str] = []
    buf = ""
    for para in text.split("\n"):
        # A single paragraph longer than the limit: hard-split it.
        if len(para) > size:
            if buf:
                chunks.append(buf)
                buf = ""
            for i in range(0, len(para), size):
                chunks.append(para[i : i + size])
            continue
        if len(buf) + len(para) + 1 > size:
            chunks.append(buf)
            buf = para
        else:
            buf = f"{buf}\n{para}" if buf else para
    if buf:
        chunks.append(buf)
    return chunks


def _parse(payload) -> str:
    """Pull the translated sentences out of the gtx JSON response."""
    # payload[0] is a list of [translated, original, ...] segment arrays.
    segments = payload[0] or []
    return "".join(seg[0] for seg in segments if seg and seg[0])


async def translate_text(
    text: str,
    target: str = "zh-TW",
    source: str = "auto",
) -> str | None:
    """Translate ``text`` to ``target`` via the gtx endpoint. None on failure."""
    if not text or not text.strip():
        return None
    chunks = _chunk(text)
    out: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            for idx, chunk in enumerate(chunks):
                if idx:
                    await asyncio.sleep(_INTER_CHUNK_DELAY)
                resp = await client.get(
                    _ENDPOINT,
                    params={
                        "client": "gtx",
                        "sl": source,
                        "tl": target,
                        "dt": "t",
                        "q": chunk,
                    },
                    headers={"User-Agent": "Mozilla/5.0"},
                )
                resp.raise_for_status()
                out.append(_parse(resp.json()))
    except Exception:
        # Return whatever we managed so far rather than nothing, if any.
        return "".join(out) or None
    result = "".join(out).strip()
    return result or None
