"""抓精選文章「正文裡」的重要圖片，寫進 data/summaries/<date>/_figures.json。

為什麼要這支：管線的全文抓取只留 innerText，item 上唯一的圖是 og:image（封面／
分享卡），完整報告想放的是文章內的架構圖、圖表、截圖，不是封面。

做法：Playwright 打開每篇精選文章，捲到底觸發 lazy-load，在 <article>/<main>
裡挑圖：夠大（≥400×200）、比例正常、不在 header/nav/footer/aside、不是
logo/頭像/徽章/svg、不是封面本身。每篇取前 N 張（文件順序，通常就是作者
放的重點圖）。不呼叫任何 LLM。

抓完後再用 gpt-5.4-mini（看圖）幫每張圖寫 1～2 句繁中解說，存在 figure["explain"]。
圖片由這支自己下載再以 base64 送出（不少站會擋 OpenAI 直接抓圖）。

用法：
  uv run python figures.py                 # 最新一天：抓圖 + 解說
  uv run python figures.py --date 2026-10-02
  uv run python figures.py --force         # 已有結果也重抓
  uv run python figures.py --explain-only  # 不重抓，只補還沒有解說的圖
  uv run python figures.py --no-explain    # 只抓圖，不呼叫 LLM

portal 由 digest_reader.parse_digest 依 URL 合併成 item["figures"]。
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import sys
from datetime import datetime
from urllib.parse import urlsplit

import digest_reader

PER_ITEM = 3
CONCURRENCY = 4
PAGE_TIMEOUT_MS = 25_000
EXPLAIN_MODEL = os.environ.get("HORIZON_FIGURE_MODEL", "gpt-5.4-mini")
EXPLAIN_CONCURRENCY = 4
MAX_IMAGE_BYTES = 6_000_000
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0 Safari/537.36")

EXPLAIN_SYSTEM = """你是科技媒體的圖片編輯，替讀者寫圖片下方的解說。
規則：
- 繁體中文，1～2 句，合計 80 字以內
- 說清楚這張圖在呈現什麼，以及讀者最該注意的重點（數字、趨勢、流程走向、元件關係）
- 圖上有關鍵數字就引用；看不清楚的不要猜
- 不要用「這張圖顯示」「此圖」開頭，直接講內容
- 產品名、技術名詞保留英文
只回 JSON：{"explain": "..."}"""

# 在頁面裡跑：回傳正文內的候選圖片（文件順序）
EXTRACT_JS = r"""
() => {
  const root = document.querySelector('article') || document.querySelector('main')
    || document.querySelector('[role="main"]') || document.body;
  const bad = /logo|avatar|icon|badge|emoji|sprite|gravatar|shields\.io|favicon|pixel|tracking|profile|headshot|author|banner|cover|hero|thumbnail/i;
  const skipBox = 'header,nav,footer,aside,[class*="author"],[class*="share"],[class*="related"],[class*="comment"],[class*="newsletter"],[class*="sidebar"]';
  // 正文第一段（夠長的 <p>）之前的圖＝頁首橫幅／封面，不算正文圖
  const firstPara = [...root.querySelectorAll('p')].find((p) => p.innerText.trim().length > 80);
  const out = [];
  for (const img of root.querySelectorAll('img')) {
    if (firstPara && (img.compareDocumentPosition(firstPara) & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
    if (img.closest(skipBox)) continue;
    const src = img.currentSrc || img.src || img.getAttribute('data-src') || '';
    if (!src || src.startsWith('data:') || /\.svg(\?|$)/i.test(src)) continue;
    const w = img.naturalWidth || +img.getAttribute('width') || 0;
    const h = img.naturalHeight || +img.getAttribute('height') || 0;
    if (w < 400 || h < 200) continue;
    const r = w / h;
    if (r < 0.5 || r > 4) continue;
    if (bad.test(src) || bad.test(img.alt || '') || bad.test(String(img.className || ''))) continue;
    const fig = img.closest('figure');
    const cap = (fig && fig.querySelector('figcaption') && fig.querySelector('figcaption').innerText) || img.alt || '';
    out.push({ src, w, h, caption: cap.trim().slice(0, 200) });
  }
  const og = document.querySelector('meta[property="og:image"]');
  return { figures: out, og: og ? og.content : '' };
}
"""


def _img_key(src: str) -> str:
    """比對封面用：去掉 query 與 WordPress 類的 -800x450 尺寸尾巴。"""
    path = urlsplit(src).path.rsplit("/", 1)[-1].lower()
    path = re.sub(r"-\d+x\d+", "", path)                      # WordPress 縮圖尺寸
    path = re.sub(r"-(png|jpe?g|webp)(?=\.\w+$)", "", path)    # agentic-ai-png.webp 這類轉檔尾巴
    return re.sub(r"\.\w+$", "", path)                           # 同一張圖常有 png/webp 兩種副檔名


_JUNK_CAPTION = re.compile(
    r"^(image|img|photo|picture|screenshot|figure)?[\s_-]*\d*$"   # 空的或只有編號
    r"|\.(png|jpe?g|webp|gif)$"                                    # 檔名
    r"|google docs|-image-\d|\(\d+\)$|^untitled",                # 文件匯出時的預設名
    re.I)


def _clean(figs: list[dict], covers: set[str]) -> list[dict]:
    out, seen = [], set()
    for f in figs:
        key = _img_key(f["src"])
        if not key or key in seen or key in covers:
            continue
        seen.add(key)
        cap = f.get("caption") or ""
        if _JUNK_CAPTION.search(cap.strip()):
            cap = ""
        # 正文第一張、沒圖說、16:9 左右的橫幅，幾乎都是頁首封面換了網址
        if not out and not cap and 1.65 <= f["w"] / max(f["h"], 1) <= 2.1:
            continue
        out.append({"src": f["src"], "w": f["w"], "h": f["h"], "caption": cap})
        if len(out) >= PER_ITEM:
            break
    return out


async def _collect(items: list[dict]) -> dict[str, list[dict]]:
    from playwright.async_api import async_playwright

    result: dict[str, list[dict]] = {}
    sem = asyncio.Semaphore(CONCURRENCY)
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        ctx = await browser.new_context(viewport={"width": 1280, "height": 900}, user_agent=UA)

        async def one(it: dict) -> None:
            async with sem:
                page = await ctx.new_page()
                try:
                    await page.goto(it["url"], wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
                    await page.wait_for_timeout(1500)
                    for _ in range(8):  # 觸發 lazy-load
                        await page.evaluate("window.scrollBy(0, window.innerHeight)")
                        await page.wait_for_timeout(250)
                    await page.wait_for_timeout(800)
                    data = await page.evaluate(EXTRACT_JS)
                    covers = {_img_key(x) for x in (it.get("image"), data.get("og")) if x}
                    result[it["url"]] = _clean(data.get("figures") or [], covers)
                except Exception as e:  # 單篇失敗不影響其他篇
                    print(f"  ✗ {it['url'][:80]}: {type(e).__name__}", file=sys.stderr)
                finally:
                    await page.close()

        await asyncio.gather(*(one(it) for it in items))
        await browser.close()
    return result


def _mime(data: bytes, url: str) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:4] == b"GIF8":
        return "image/gif"
    return "image/png" if url.lower().split("?")[0].endswith(".png") else "image/jpeg"


async def _explain(figures: dict[str, list[dict]], items: dict[str, dict]) -> tuple[int, int, int]:
    """幫還沒有 explain 的圖寫解說，直接改 figures。回傳 (完成張數, input tokens, output tokens)。"""
    import httpx
    from dotenv import load_dotenv

    from src.ai.client import create_ai_client
    from src.ai.tokens import record_usage
    from src.ai.utils import parse_json_response
    from src.storage.manager import StorageManager

    load_dotenv()
    ai_cfg = StorageManager(data_dir="data").load_config().ai
    if ai_cfg.provider.value != "openai":
        print(f"  解說只支援 OpenAI（目前是 {ai_cfg.provider.value}），略過", file=sys.stderr)
        return 0, 0, 0
    oa = create_ai_client(ai_cfg.model_copy(update={"model": EXPLAIN_MODEL})).client

    todo = [(url, f) for url, figs in figures.items() for f in figs if not f.get("explain")]
    sem = asyncio.Semaphore(EXPLAIN_CONCURRENCY)
    done = tok_in = tok_out = 0

    async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as http:
        async def one(url: str, fig: dict) -> None:
            nonlocal done, tok_in, tok_out
            async with sem:
                try:
                    r = await http.get(fig["src"], headers={"Referer": url})
                    r.raise_for_status()
                    if len(r.content) > MAX_IMAGE_BYTES:
                        return
                    data_url = f"data:{_mime(r.content, fig['src'])};base64,{base64.b64encode(r.content).decode()}"
                    it = items.get(url, {})
                    context = (f"文章標題：{it.get('title', '')}\n"
                               f"文章摘要：{(it.get('summary') or '')[:300]}\n"
                               f"原文圖說：{fig.get('caption') or '（無）'}")
                    resp = await oa.chat.completions.create(
                        model=EXPLAIN_MODEL,
                        messages=[
                            {"role": "system", "content": EXPLAIN_SYSTEM},
                            {"role": "user", "content": [
                                {"type": "text", "text": context},
                                {"type": "image_url", "image_url": {"url": data_url, "detail": os.environ.get("HORIZON_FIGURE_DETAIL", "low")}},
                            ]},
                        ],
                        max_completion_tokens=600,
                        response_format={"type": "json_object"},
                    )
                    u = resp.usage
                    if u is not None:
                        tok_in += u.prompt_tokens or 0
                        tok_out += u.completion_tokens or 0
                        record_usage("openai", input_tokens=u.prompt_tokens or 0, output_tokens=u.completion_tokens or 0)
                    text = (parse_json_response(resp.choices[0].message.content or "") or {}).get("explain", "")
                    if text:
                        fig["explain"] = str(text).strip()
                        done += 1
                except Exception as e:  # 單張失敗就沒有解說，不影響其他張
                    print(f"  ✗ 解說失敗 {fig['src'][:70]}: {type(e).__name__} {str(e)[:120]}", file=sys.stderr)

        await asyncio.gather(*(one(u, f) for u, f in todo))
    return done, tok_in, tok_out


def main() -> int:
    ap = argparse.ArgumentParser(description="抓精選文章正文內的重要圖片")
    ap.add_argument("--date", help="YYYY-MM-DD（預設最新一天）")
    ap.add_argument("--force", action="store_true", help="已有 _figures.json 也重抓")
    ap.add_argument("--explain-only", action="store_true", help="不重抓，只補還沒有解說的圖")
    ap.add_argument("--no-explain", action="store_true", help="只抓圖，不呼叫 LLM 寫解說")
    args = ap.parse_args()

    date = args.date or digest_reader.latest_date()
    if not date:
        print("沒有任何 digest", file=sys.stderr)
        return 1
    out_path = digest_reader.SUMMARIES_DIR / date / "_figures.json"
    digest = digest_reader.parse_digest(date, dedupe=False)
    items = [it for c in digest["categories"] for it in c["items"]]
    uniq = list({it["url"]: it for it in items}.values())
    by_url = {it["url"]: it for it in uniq}

    existing = None
    if out_path.exists():
        existing = json.loads(out_path.read_text(encoding="utf-8"))

    if args.explain_only:
        if not existing:
            print(f"{out_path} 不存在，先跑一次不帶 --explain-only", file=sys.stderr)
            return 1
        figures = existing["figures"]
    elif existing and not args.force:
        print(f"{out_path.name} 已存在（--force 重抓）")
        figures = existing["figures"]
    else:
        print(f"📷 {date}：抓 {len(uniq)} 篇正文圖片…")
        figures = asyncio.run(_collect(uniq))
        with_figs = sum(1 for v in figures.values() if v)
        print(f"   {with_figs}/{len(uniq)} 篇有正文圖片，共 {sum(len(v) for v in figures.values())} 張")

    if not args.no_explain:
        done, tin, tout = asyncio.run(_explain(figures, by_url))
        total = sum(len(v) for v in figures.values())
        have = sum(1 for v in figures.values() for f in v if f.get("explain"))
        print(f"   🧠 解說：本次寫了 {done} 張（共 {have}/{total} 張有解說），{EXPLAIN_MODEL} tokens in {tin} / out {tout}")

    out_path.write_text(json.dumps({
        "date": date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "figures": figures,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"✅ 已寫入 {out_path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
