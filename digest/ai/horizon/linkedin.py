#!/usr/bin/env python3
"""LinkedIn 每日候選：從當天精選挑 3 篇適合發 LinkedIn 的新聞，寫好英文＋繁中貼文草稿。

兩段 LLM：

* **選題**（便宜模型，一次呼叫）——看當天所有精選，挑 3 篇角度不重複、有具體數字或
  反直覺觀點、AI 從業者會想轉發的；避開近 14 天已經選過的主題。
* **延伸素材**（linkedin_sources.py，不呼叫 LLM）——同主題的其他報導（當天＋前 7 天）、
  熱門論文／影片筆記、HN／Reddit 討論串，給撰寫交叉引用。
* **撰寫**（較強模型，每篇一次）——原文全文＋延伸素材，依 ``instructions/write-linkedin.md``
  （Arthur 的聲音與貼文公式，跟手動 /write-linkedin 同一份規範）寫英文版＋中文審閱版。

產出：

* ``data/summaries/<date>/_linkedin.json``——portal「LinkedIn」分頁讀這份
* ``data/linkedin_md/<date>.md``——ai-digest.sh 複製到 Obsidian Arthur_Blog/LinkedIn 候選/
* ``data/summaries/<date>/linkedin/``——可直接貼文的圖（PNG，最多 3 張）。優先序：
  原文正文圖 → 原文自帶的圖（og:image、Reddit 附圖）→ 相關來源的圖；
  全部沒有才用 ``linkedin_card.html`` 生成 1080×1350 圖卡（英／中）
* ``--telegram-out DIR``——寫出推送用的索引（給 LINE），路徑印到 stdout
* ``--push-telegram``——Telegram 推一則索引：每篇標題＋角度＋portal 深層連結（完整貼文在網頁看），
  靜音時段走 quiet_hours 佇列

頂層只 import 標準庫：api_server.py 用系統 python3 跑，LLM 依賴只在 horizon 的 venv。

用法::

    uv run python linkedin.py                         # 最新一天
    uv run python linkedin.py --date 2026-10-03 [--force]
    uv run python linkedin.py --date 2026-10-03 --render-only   # 只重畫圖（改模板後用）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import briefing
import digest_reader

SUMMARIES_DIR = digest_reader.SUMMARIES_DIR
HORIZON_DIR = Path(__file__).parent
LINKEDIN_FILE = "_linkedin.json"
MD_DIR = HORIZON_DIR / "data" / "linkedin_md"
STYLE_GUIDE = HORIZON_DIR.parents[2] / "instructions" / "write-linkedin.md"
VOICE_DIR = HORIZON_DIR / "linkedin_voice"
CARD_TEMPLATE = HORIZON_DIR / "linkedin_card.html"
IMG_SUBDIR = "linkedin"
IMG_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-\d-(card-en|card-zh|img\d)\.png$")
MAX_IMAGES = 3
CARD_W, CARD_H = 1080, 1350  # 4:5 直式，LinkedIn 動態牆上佔版面最大
AUTHOR = "Arthur Wang"
TAGLINE = {"en": "AI Engineering Notes", "zh": "AI 工程筆記"}
QUIET_HOURS_DIR = Path.home() / "Projects" / "Arthur_App" / "scripts" / "lib"
N_PICKS = 3
HISTORY_DAYS = 14
ARTICLE_CHARS = 7000
DEFAULT_PICK_MODEL = "gpt-5.4-mini"
DEFAULT_WRITE_MODEL = "gpt-5.4-mini"  # 2026-12-01 由 gpt-5.4 降級省錢


# ── 選題 ────────────────────────────────────────────────────────────────────

PICK_SYSTEM = """你是 Arthur 的 LinkedIn 內容編輯。Arthur 是 AI 工程師／架構師，在 LinkedIn 分享「讀完論文與產業新聞後提煉出的可執行洞見」，
讀者是 AI 工程師、技術主管、做 AI 產品的人。
Arthur 關注：{focus}
Arthur 不寫：{deprioritize}

挑選標準（依重要性）：
1. 有「反直覺／打破迷思」的角度，或一個讓人停下來的具體數字（成本、倍數、準確率、規模）。
2. 從業者讀完能帶走一個做法或判斷，不是只有「某公司發布了某產品」。
3. 素材夠厚：有方法、數據或案例可以拆成 3–5 點；單薄的公告、純融資新聞、純八卦不要。
4. 三篇彼此主題不重複（例如不要三篇都是 agent 框架），最好橫跨研究／工程實務／產業判斷。
5. 避開近期已經選過的主題（下面會列）。同一件事換一家媒體報導也算重複。
6. 評分只是參考，低分但角度好的可以選。

只輸出 JSON，不要其他文字。"""

PICK_USER = """日期：{date}
近 {days} 天已選過的主題（避開）：
{history}

今日精選 {n} 則：

{items}

熱門論文與影片筆記（可當佐證，不能被挑成主角）：
{trends}

挑 {k} 篇，輸出：
{{
  "picks": [
    {{
      "id": 新聞編號,
      "angle": "這篇貼文的核心主張，一句話、要有立場（繁中 ≤40 字），例如「多數 agent 失敗不是模型笨，是 harness 沒給它回饋」",
      "why": "為什麼適合 LinkedIn（繁中 ≤40 字）",
      "audience": "最會被打中的讀者（例：做 RAG 的工程師）",
      "related": ["講同一件事、或直接回答同一個技術問題的其他素材：今日精選編號（數字）或論文／影片代號（P1、V2）。只是同屬 agent／LLM 大類不算；寧缺勿濫，0–3 個，沒有就空陣列"]
    }}
  ]
}}"""


def _history(date: str) -> list[dict[str, Any]]:
    """近 HISTORY_DAYS 天選過的貼文（不含當天），給選題避重複。"""
    base = datetime.strptime(date, "%Y-%m-%d")
    out = []
    for off in range(1, HISTORY_DAYS + 1):
        d = (base - timedelta(days=off)).strftime("%Y-%m-%d")
        data = load(d)
        for p in (data or {}).get("posts") or []:
            out.append({"date": d, "title": p.get("title"), "angle": p.get("angle"), "url": p.get("url")})
    return out


def _items_for_pick(items: list[dict[str, Any]]) -> str:
    lines = []
    for it in items[: briefing.MAX_ITEMS_FOR_LLM]:
        summary = re.sub(r"\s+", " ", it.get("summary") or "")[:320]
        tags = ", ".join((it.get("tags") or [])[:4])
        lines.append(
            f"[{it['id']}] ({it.get('category') or '其他'} · {it.get('score') or '?'}/10 · {it.get('source') or ''}) {it['title']}\n"
            f"    {summary}" + (f"\n    tags: {tags}" if tags else "")
        )
    return "\n".join(lines)


def _trends_for_pick(trends: list[dict[str, Any]]) -> str:
    lines = [f"[{t['key']}] ({t['kind']} · {t['source']}) {t['zh_title'] or t['title']}：{t['text'][:160]}" for t in trends]
    return "\n".join(lines) or "（無）"


async def _pick(date: str, items: list[dict[str, Any]], trends: list[dict[str, Any]], config: Any,
                client_for) -> list[dict[str, Any]]:
    from src.ai.utils import parse_json_response

    hist = _history(date)
    seen_urls = {h["url"] for h in hist if h.get("url")}
    candidates = [it for it in items if it["url"] not in seen_urls]
    focus = list(config.profile.focus) if config.profile else []
    deprioritize = list(config.profile.deprioritize) if config.profile else []
    system = PICK_SYSTEM.format(focus="；".join(focus) or "AI 工程與產業", deprioritize="；".join(deprioritize) or "無")
    hist_txt = "\n".join(f"- {h['date']}：{h['title']}（{h.get('angle') or ''}）" for h in hist) or "（無）"
    user = PICK_USER.format(date=date, days=HISTORY_DAYS, history=hist_txt, n=len(candidates[: briefing.MAX_ITEMS_FOR_LLM]),
                            items=_items_for_pick(candidates), trends=_trends_for_pick(trends), k=N_PICKS)
    client = client_for(os.environ.get("HORIZON_LINKEDIN_PICK_MODEL", DEFAULT_PICK_MODEL))
    raw = parse_json_response(await client.complete(system=system, user=user, temperature=0.3, max_tokens=1500)) or {}

    by_id = {it["id"]: it for it in candidates}
    picks: list[dict[str, Any]] = []
    for p in raw.get("picks") or []:
        try:
            it = by_id[int(p.get("id"))]
        except (KeyError, TypeError, ValueError):
            continue
        if any(x["item"]["url"] == it["url"] for x in picks):
            continue
        related = [str(x).strip() for x in p.get("related") or []]
        clean = lambda v: strip_dashes(str(v or "").strip(), zh=True)  # noqa: E731
        picks.append({"item": it, "angle": clean(p.get("angle")),
                      "why": clean(p.get("why")), "audience": clean(p.get("audience")),
                      "related_ids": [int(x) for x in related if x.isdigit()],
                      "trend_keys": [x.upper() for x in related if re.fullmatch(r"[PVpv]\d+", x)]})
    # LLM 少給或給錯 id：用分數最高的補滿
    for it in candidates:
        if len(picks) >= N_PICKS:
            break
        if all(x["item"]["url"] != it["url"] for x in picks):
            picks.append({"item": it, "angle": "", "why": "（自動補位：分數最高）", "audience": "",
                          "related_ids": [], "trend_keys": []})
    return picks[:N_PICKS]


# ── 撰寫 ────────────────────────────────────────────────────────────────────

WRITE_RULES = """
---

# 這次任務的額外規則（優先於上面的規範）

- 素材是「別人的」新聞／論文／文章，不是 Arthur 自己做的專案。
  「I／我」時刻只能是**閱讀後的反應、判斷、疑問、立場**（「看到這個數字我愣了一下」「我不同意的是…」），
  **絕對不能捏造 Arthur 的經歷**（不能寫「我們團隊上線了…」「我花了兩週 benchmark…」「上禮拜我打開自己的…」）。
- 所有數字、名稱、引述只能來自提供的素材；素材沒有的數字不要寫，寧可少一點。
- 開頭第一行就是 Hook，必須含核心關鍵字（產品名／論文名／公司名）。
- 粗體用 **雙星號** 標記（程式會轉成 LinkedIn 可顯示的 Unicode 粗體），編號用 1️⃣ 2️⃣ 3️⃣ 或 𝟭. 𝟮. 𝟯.。
- 不要用 markdown 標題（#）、不要用連結語法 [text](url)；原文連結放在結尾 👇 後面，直接貼網址。
- 長度：英文 200–350 字、中文 180–320 字。LinkedIn 不是部落格，寧可精、不要全。
- 中文版不是英文版的直譯，要用中文的節奏重寫（台灣用語、繁體）。
- **完全不用破折號**：英文不用 em dash（—）和 en dash（–），中文不用「——」。這是讀者一眼認出 AI 寫作的記號。
  要停頓或補充時改用句號斷句、逗號、冒號或括號；數字範圍用一般連字號（2–3 寫成 2-3）。
- 結尾 hashtag：英文 6–10 個、中文 6–10 個（中文版可混入中文 tag）。
- 有提供「其他來源」時，至少用 1–2 個來充實內容：佐證主張、補一個原文沒有的數字、或提出反方觀點，
  而且要在文中點名來源（「Databricks 另一篇…」「HN 討論串裡有人反駁…」「這篇 arXiv 論文量到…」）。
  社群留言只能寫成「有人認為／有工程師指出」，不能當成事實；跟主題無關的來源不要硬塞。
- 結尾 👇 只放原文一個連結；其他來源用名字點到就好，不放網址。
"""

WRITE_USER = """# 素材

標題：{title}
來源：{source}
網址：{url}
分類：{category}
編輯給的角度：{angle}
目標讀者：{audience}

## Digest 摘要
{summary}

## 背景
{background}

## 原文節錄
{article}

## 其他來源（交叉引用用）
{others}

# 輸出 JSON（不要其他文字）
{{
  "slug": "kebab-case 英文短代號，≤6 個字",
  "hook": "英文版第一行（也就是 post_en 的第一行）",
  "post_en": "英文 LinkedIn 貼文全文（含 hashtag），用 \\n 換行",
  "post_zh": "繁體中文 LinkedIn 貼文全文（含 hashtag），用 \\n 換行",
  "sources_used": ["實際有用到的其他來源代號，例如 S1、S3；沒用就空陣列"],
  "personal_slot": "建議 Arthur 可以在哪裡補一句自己的真實經驗、補什麼（繁中 ≤50 字）；素材跟他的工作無關就給空字串",
  "card_en": {{
    "kicker": "主題標籤，英文 1–3 個字，例如 AGENT INFRA、EVALS",
    "title": "圖卡主標，跟 hook 同一個主張但更短更有力，英文 ≤10 words",
    "stat": "素材裡最震撼的一個數字，可帶單位或箭頭（例：97% → 61%、100 TB、8.5×），≤12 字元；素材沒有可信數字就給空字串",
    "stat_label": "這個數字代表什麼，英文 ≤10 words",
    "points": ["3 條重點，每條英文 ≤9 words，是讀者帶得走的判斷"]
  }},
  "card_zh": {{
    "kicker": "主題標籤，中文 2–6 字或沿用英文",
    "title": "中文圖卡主標 ≤20 字",
    "stat": "同 card_en 的數字",
    "stat_label": "中文 ≤16 字",
    "points": ["3 條重點，每條中文 ≤16 字"]
  }}
}}

圖卡只能用素材裡的事實與數字。stat 要是讓人停下來的量（比例、倍數、規模、成本、時間）；
版本號、年份、日期、名次都不算，沒有就給空字串（圖卡會自動改成只放標題與重點）。"""


def _system_for_write() -> str:
    guide = STYLE_GUIDE.read_text(encoding="utf-8")
    # 第九節是手動 skill 的存檔路徑，跟這裡無關
    guide = re.split(r"\n## 九、輸出規範", guide)[0]
    examples = []
    for name, label in (("example_en.md", "英文範例"), ("example_zh.md", "中文範例")):
        p = VOICE_DIR / name
        if p.exists():
            examples.append(f"## Arthur 過去實際發過的貼文（{label}，學語氣與節奏，不要抄內容；裡面的個人經驗是他真的做過的）\n\n"
                            + strip_dashes(p.read_text(encoding="utf-8").strip(), zh=name.endswith("_zh.md")))
    return guide + WRITE_RULES + "\n\n" + "\n\n".join(examples)


def _others_for_write(sources: list[dict[str, Any]]) -> str:
    if not sources:
        return "（無）"
    blocks = []
    for s in sources:
        head = f"[{s['key']}] {s['kind']}｜{s['title']}｜{s.get('source') or ''}" + (f"｜{s['meta']}" if s.get("meta") else "")
        blocks.append(head + "\n" + (s.get("excerpt") or "").strip())
    return "\n\n".join(blocks)


async def _write_one(pick: dict[str, Any], article: str | None, system: str, client,
                     sources: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    from src.ai.utils import parse_json_response

    it = pick["item"]
    user = WRITE_USER.format(
        title=it["title"], source=it.get("source") or "", url=it["url"], category=it.get("category") or "",
        angle=pick["angle"] or "（自己找最有張力的角度）", audience=pick["audience"] or "AI 工程師與技術主管",
        summary=it.get("summary") or "", background=it.get("background") or "（無）",
        article=article or "（原文抓不到，只能用上面的摘要與背景；不要補素材裡沒有的細節）",
        others=_others_for_write(sources or []),
    )
    raw = parse_json_response(await client.complete(system=system, user=user, temperature=0.7, max_tokens=4000)) or {}
    if not raw.get("post_en") or not raw.get("post_zh"):
        raise RuntimeError(f"撰寫回應缺欄位：{it['title']}")
    return raw


# ── LinkedIn 格式 ────────────────────────────────────────────────────────────

def _bold_char(c: str) -> str:
    o = ord(c)
    if 0x41 <= o <= 0x5A:
        return chr(0x1D5D4 + o - 0x41)  # 𝗔
    if 0x61 <= o <= 0x7A:
        return chr(0x1D5EE + o - 0x61)  # 𝗮
    if 0x30 <= o <= 0x39:
        return chr(0x1D7EC + o - 0x30)  # 𝟬
    return c


def _bold(text: str) -> str:
    # 1️⃣ 這種 keycap emoji 的數字不能轉，不然會變成「𝟭️⃣」壞字
    parts = re.split(r"([0-9#*]\ufe0f?\u20e3)", text)
    return "".join(x if i % 2 else "".join(_bold_char(c) for c in x) for i, x in enumerate(parts))


def strip_dashes(text: str, zh: bool = False) -> str:
    """破折號是 AI 寫作的記號：prompt 已禁止，這裡再保底換掉（範例貼文也先洗過，免得模型學去）。

    數字之間的 –／— 當範圍，換成連字號；其他當停頓，中文換「，」、英文換「, 」。
    """
    text = re.sub(r"(?<=\d)\s*[–—]\s*(?=\d)", "-", text)
    if zh:
        text = re.sub(r"\s*(?:——|—|–)\s*", "，", text)
        text = re.sub(r"，(?=[，。！？：；）」])", "", text)
    else:
        text = re.sub(r"\s*[—–]\s*", ", ", text)
        text = re.sub(r",\s*(?=[,.!?:;)])", "", text)
    # 換完若在行首（原本是 — 開頭的列點），去掉殘留的逗號
    return re.sub(r"(?m)^[，,]\s*", "", text)


def to_linkedin(text: str, bold: bool = True) -> str:
    """LinkedIn 不吃 markdown：**粗體** 轉 Unicode 粗體，清掉殘留語法。

    中文版 bold=False 直接拿掉標記：中文字沒有 Unicode 粗體，只把夾在中間的英文詞加粗反而很雜。
    """
    text = re.sub(r"\*\*(.+?)\*\*", lambda m: _bold(m.group(1)) if bold else m.group(1), text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 \2", text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.M)
    text = text.replace("**", "")
    text = strip_dashes(text, zh=not bold)
    text = re.sub(r"(?<![*\w])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![*\w])", r"\1", text)  # *斜體* LinkedIn 也不吃
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ── 圖片 ────────────────────────────────────────────────────────────────────

def _clean_card(c: Any) -> dict[str, Any]:
    c = c if isinstance(c, dict) else {}
    strip = lambda v: re.sub(r"\*\*", "", str(v or "")).strip()  # noqa: E731
    return {
        "kicker": strip(c.get("kicker"))[:28],
        "title": strip(c.get("title")),
        "stat": strip(c.get("stat"))[:16],
        "stat_label": strip(c.get("stat_label")),
        "points": [strip(x) for x in (c.get("points") or []) if strip(x)][:3],
    }


def post_images(post: dict[str, Any]) -> list[dict[str, Any]]:
    imgs = post.get("images")
    return imgs if isinstance(imgs, list) else []


def img_dir(date: str) -> Path:
    return SUMMARIES_DIR / date / IMG_SUBDIR


def img_name(date: str, n: int, kind: str) -> str:
    # 檔名帶日期：Obsidian 的 assets/ 跨天共用一個資料夾
    return f"{date}-{n}-{kind}.png"


async def _render_card(page, card: dict[str, Any], out: Path) -> None:
    await page.add_init_script(f"window.CARD = {json.dumps(card, ensure_ascii=False)};")
    await page.goto(CARD_TEMPLATE.as_uri())
    await page.wait_for_selector("body[data-ready='1']", timeout=10000)
    await page.screenshot(path=str(out), clip={"x": 0, "y": 0, "width": CARD_W, "height": CARD_H})


async def _render_remote(page, src: str, referer: str, out: Path) -> bool:
    """遠端圖多半是 webp：在空白頁載入後截圖，順便轉成 LinkedIn 收的 PNG。防盜連或 404 回 False。"""
    await page.set_extra_http_headers({"Referer": referer})
    await page.set_content('<body style="margin:0;background:#fff"><img id="f" style="display:block;max-width:2000px"></body>'
                           f"<script>document.getElementById('f').src = {json.dumps(src)};</script>")
    try:
        await page.wait_for_function(
            "() => { const i = document.getElementById('f'); return i.complete && i.naturalWidth >= 400 && i.naturalHeight >= 200 }",
            timeout=15000)
    except Exception:  # noqa: BLE001
        return False
    await page.locator("#f").screenshot(path=str(out))
    return True


async def _post_images(browser, date: str, n: int, post: dict[str, Any], d: Path) -> list[dict[str, Any]]:
    """依優先層下載：第一個抓得到圖的層就停（不混層），最多 MAX_IMAGES 張；全部抓不到才畫圖卡。"""
    used_urls = {x["url"] for x in post.get("sources") or [] if x.get("used")}
    # 相關來源的圖：只用貼文真的有引用的來源，不然圖文對不上
    cands = [c for c in post.get("image_candidates") or [] if c["tier"] < 3 or c.get("source_url") in used_urls]
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for tier in (1, 2, 3):
        for c in cands:
            if c["tier"] != tier or c["src"] in seen or len(out) >= MAX_IMAGES:
                continue
            seen.add(c["src"])
            page = await browser.new_page(viewport={"width": 2000, "height": 1400})
            try:
                name = img_name(date, n, f"img{len(out) + 1}")
                if await _render_remote(page, c["src"], c["referer"], d / name):
                    out.append({"name": name, "kind": {1: "原文圖", 2: "原文分享圖", 3: "相關來源圖"}[tier],
                                "credit": c["credit"], "caption": c.get("caption") or "", "src": c["src"]})
            except Exception as e:  # noqa: BLE001
                print(f"WARNING: 圖 {n} 下載失敗 {c['src'][:80]}：{e}", file=sys.stderr)
            finally:
                await page.close()
        if out:
            return out
    # 原文與相關來源都沒有可用的圖：才生成圖卡
    for lang in ("en", "zh"):
        card = post.get(f"card_{lang}") or {}
        if not card.get("title"):
            continue
        page = await browser.new_page(viewport={"width": CARD_W, "height": CARD_H})
        try:
            name = img_name(date, n, f"card-{lang}")
            await _render_card(page, dict(card, lang=lang, source=post.get("source") or "",
                                          author=AUTHOR, tagline=TAGLINE[lang], date=date), d / name)
            out.append({"name": name, "kind": "生成圖卡", "lang": lang, "credit": "", "caption": ""})
        except Exception as e:  # noqa: BLE001
            print(f"WARNING: 圖卡 {n}/{lang} 失敗：{e}", file=sys.stderr)
        finally:
            await page.close()
    return out


async def _render_images(data: dict[str, Any]) -> None:
    from playwright.async_api import async_playwright

    date = data["date"]
    d = img_dir(date)
    d.mkdir(parents=True, exist_ok=True)
    for old in d.glob(f"{date}-*.png"):  # 重畫時清掉上一輪，避免 md／推送撿到舊圖
        old.unlink()
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            for n, post in enumerate(data["posts"], 1):
                post["images"] = await _post_images(browser, date, n, post, d)
        finally:
            await browser.close()


async def _render_and_save(data: dict[str, Any]) -> dict[str, Any]:
    """畫圖並寫回 _linkedin.json 與 Obsidian md。失敗不影響文字稿。"""
    try:
        await _render_images(data)
    except Exception as e:  # noqa: BLE001
        print(f"WARNING: 圖片產生失敗：{e}", file=sys.stderr)
    path_for(data["date"]).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(data)
    return data


def render_images(data: dict[str, Any]) -> dict[str, Any]:
    import asyncio

    return asyncio.run(_render_and_save(data))


# ── 主流程 ──────────────────────────────────────────────────────────────────

async def _generate(date: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    import asyncio

    from dotenv import load_dotenv

    from src.ai.client import create_ai_client
    from src.storage.manager import StorageManager

    load_dotenv()
    config = StorageManager(data_dir="data").load_config()

    def client_for(model: str):
        cfg = config.ai
        if cfg.provider.value == "openai":
            cfg = cfg.model_copy(update={"model": model})
        return create_ai_client(cfg)

    import linkedin_sources

    trends = linkedin_sources.trends_entries(date)
    picks = await _pick(date, items, trends, config, client_for)
    if not picks:
        raise RuntimeError(f"{date} 挑不出候選")

    extras = await asyncio.gather(*(linkedin_sources.gather(date, p, items, trends) for p in picks))
    articles = [e["article"] for e in extras]
    system = _system_for_write()
    write_model = os.environ.get("HORIZON_LINKEDIN_MODEL", DEFAULT_WRITE_MODEL)

    async def write(pick, extra):
        # 每篇各自一個 client：OpenAIClient 遇到 max_tokens 400 會翻自己的旗標重試，
        # 共用一個 client 併發時只有第一個會翻，其他兩個會直接拋錯
        args = (pick, extra["article"], system)
        try:
            return await _write_one(*args, client_for(write_model), extra["sources"]), write_model
        except Exception as e:  # noqa: BLE001 — 強模型失敗（額度／名稱）退回選題模型，至少有稿
            print(f"WARNING: {write_model} 撰寫失敗（{e}），改用 {DEFAULT_PICK_MODEL}", file=sys.stderr)
            return await _write_one(*args, client_for(DEFAULT_PICK_MODEL), extra["sources"]), DEFAULT_PICK_MODEL

    results = await asyncio.gather(*(write(p, e) for p, e in zip(picks, extras)), return_exceptions=True)

    posts = []
    for pick, article, extra, res in zip(picks, articles, extras, results):
        it = pick["item"]
        if isinstance(res, BaseException):
            print(f"WARNING: 略過「{it['title']}」：{res}", file=sys.stderr)
            continue
        raw, model = res
        posts.append({
            "title": it["title"], "url": it["url"], "source": it.get("source"), "category": it.get("category"),
            "emoji": it.get("emoji"), "score": it.get("score"), "image": it.get("image"),
            "angle": pick["angle"], "why": pick["why"], "audience": pick["audience"],
            "slug": re.sub(r"[^a-z0-9-]+", "-", str(raw.get("slug") or "post").lower()).strip("-")[:60] or "post",
            "hook": to_linkedin(str(raw.get("hook") or "")).splitlines()[0] if raw.get("hook") else "",
            "post_en": to_linkedin(str(raw["post_en"])),
            "post_zh": to_linkedin(str(raw["post_zh"]), bold=False),
            "personal_slot": strip_dashes(str(raw.get("personal_slot") or "").strip(), zh=True),
            "had_full_article": bool(article),
            "model": model,
            "card_en": _clean_card(raw.get("card_en")),
            "card_zh": _clean_card(raw.get("card_zh")),
            "sources": [
                {k: s.get(k) for k in ("key", "kind", "title", "source", "url", "meta")}
                | {"used": s["key"] in {str(x).upper() for x in raw.get("sources_used") or []}}
                for s in extra["sources"]
            ],
            "image_candidates": extra["images"],
        })
    if not posts:
        raise RuntimeError("三篇都撰寫失敗")
    for p in posts:
        p["hook"] = p["hook"] or p["post_en"].splitlines()[0]
    return {"posts": posts}


def path_for(date: str) -> Path:
    return SUMMARIES_DIR / date / LINKEDIN_FILE


def load(date: str) -> dict[str, Any] | None:
    try:
        return json.loads(path_for(date).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def generate(date: str, force: bool = False) -> dict[str, Any]:
    import asyncio

    if not force and (cached := load(date)):
        return cached
    items = briefing.day_items(date)
    if not items:
        raise RuntimeError(f"{date} 沒有精選新聞")

    # 撰寫與畫圖同一個 event loop：分兩次 asyncio.run 的話，第一個 loop 的 OpenAI client
    # 會在第二個 loop 裡被回收，噴「Event loop is closed」
    async def run() -> dict[str, Any]:
        out = await _generate(date, items)
        out["date"] = date
        out["generated_at"] = datetime.now().isoformat(timespec="seconds")
        path_for(date).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        return await _render_and_save(out)

    return asyncio.run(run())


def write_markdown(data: dict[str, Any]) -> Path:
    """Obsidian 審稿用：一天一檔，三篇各附英文版＋中文版。"""
    date = data["date"]
    L = ["---", f"date: {date}", "type: linkedin-candidates", "tags: [linkedin, draft]", "---", "",
         f"# LinkedIn 候選 {date}", ""]
    for i, p in enumerate(data["posts"], 1):
        L.append(f"- {i}. [{p['title']}]({p['url']})：{p['angle'] or p['why']}")
    for i, p in enumerate(data["posts"], 1):
        L += ["", "---", "", f"## {i}. {p['title']}", "",
              f"- 來源：[{p.get('source') or '原文'}]({p['url']})",
              f"- 角度：{p['angle']}", f"- 為什麼選：{p['why']}", f"- 讀者：{p['audience']}"]
        if p.get("personal_slot"):
            L.append(f"- ✍️ 可補個人經驗：{p['personal_slot']}")
        if not p.get("had_full_article"):
            L.append("- ⚠️ 原文抓不到，只根據摘要寫，發之前請對一下原文")
        imgs = post_images(p)
        if imgs:
            L += ["", "### 圖片", ""]
            for im in imgs:
                L.append(f"![[assets/{im['name']}|360]]")
                note = "（生成圖卡）" if im["kind"] == "生成圖卡" else f"{im['kind']}・出處：{im['credit']}"
                L.append(f"{note}{'　' + im['caption'] if im.get('caption') else ''}\n")
        used = [x for x in p.get("sources") or [] if x.get("used")]
        if used:
            L += ["", "### 參考來源（文中有引用）", ""]
            L += [f"- {x['kind']}：[{x['title']}]({x['url']})" + (f"（{x['meta']}）" if x.get("meta") else "") for x in used]
        L += ["", "### English", "", "```text", p["post_en"], "```", "", "### 中文", "", "```text", p["post_zh"], "```"]
    MD_DIR.mkdir(parents=True, exist_ok=True)
    out = MD_DIR / f"{date}.md"
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    return out


def public_base_url() -> str | None:
    """portal 的公開網址（手機點得到的那個）。

    優先序：環境變數 LINKEDIN_PUBLIC_URL／CF_PUBLIC_URL（具名 tunnel 的固定網域）→
    cloudflared quick tunnel 的本機 metrics（/quicktunnel 回目前的 trycloudflare 網址；
    quick tunnel 每次重啟都換網址，所以推送當下才查，不寫死）。

    本機可能同時跑好幾條 quick tunnel（TREK 的 :5173 先開、會搶到 20241），
    所以要看 /config 的 ingress，只取指向 gateway（GATEWAY_PORT，預設 8080）的那條。
    """
    import urllib.request

    for key in ("LINKEDIN_PUBLIC_URL", "CF_PUBLIC_URL"):
        if os.environ.get(key):
            return os.environ[key].rstrip("/")

    def _get(port: int, path: str) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as r:
            return json.loads(r.read() or b"{}")

    gw_port = os.environ.get("GATEWAY_PORT", "8080")
    for port in range(20241, 20251):
        try:
            ingress = _get(port, "/config").get("config", {}).get("ingress") or []
            if not any(str(x.get("service", "")).rstrip("/").endswith(f":{gw_port}") for x in ingress):
                continue
            host = _get(port, "/quicktunnel").get("hostname")
        except Exception:  # noqa: BLE001
            continue
        if host:
            return f"https://{host}"
    return None


def post_link(base: str | None, date: str, n: int) -> str | None:
    # portal 的深層連結：#news/linkedin/<date>/<第幾篇>，開起來直接是那篇（預設中文）
    return f"{base}/#news/linkedin/{date}/{n}" if base else None


def write_telegram(data: dict[str, Any], out_dir: Path) -> list[Path]:
    """推送只送一則短索引：每篇標題＋角度＋連結，點進 portal 看完整貼文、圖片、複製。

    Telegram 與 LINE 共用這一則（LINE 群發有額度，只吃 1 則）。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    date = data["date"]
    base = public_base_url()
    lines = [f"💼 LinkedIn 候選 {date}", ""]
    for i, p in enumerate(data["posts"], 1):
        lines.append(f"{i}. {p['title']}")
        if p.get("angle"):
            lines.append(f"• 角度：{p['angle']}")
        link = post_link(base, date, i)
        lines.append(f"👉 {link}" if link else "👉 portal「AI 新聞 → LinkedIn」分頁")
        lines.append("")
    if not base:
        lines.append("（目前抓不到公開網址，Cloudflare tunnel 可能沒在跑）")
    out = out_dir / f"linkedin-{date}-0.txt"
    out.write_text("\n".join(lines).strip(), encoding="utf-8")
    return [out]


def _tg_post(token: str, method: str, body: bytes, content_type: str, label: str) -> None:
    import urllib.request

    url = f"https://api.telegram.org/bot{token}/{method}"
    headers = {"Content-Type": content_type}
    try:
        sys.path.insert(0, str(QUIET_HOURS_DIR))
        import quiet_hours  # 靜音時段（23–07）排隊，早上 flush 時送

        if quiet_hours.maybe_defer(url, data=body, headers=headers, label=label):
            return
    except ImportError:
        pass
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        r.read()


def push_telegram(token: str, chat_id: str, text: str) -> None:
    from urllib.parse import urlencode

    # 關掉連結預覽：三個連結都是 portal，預覽卡只會佔版面
    body = urlencode({"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": "true"}).encode()
    _tg_post(token, "sendMessage", body, "application/x-www-form-urlencoded", "linkedin")


def main() -> int:
    ap = argparse.ArgumentParser(description="從當天 AI 精選挑 3 篇並寫 LinkedIn 貼文")
    ap.add_argument("--date", default=None)
    ap.add_argument("--force", action="store_true", help="忽略快取重新產生")
    ap.add_argument("--telegram-out", default=None, help="寫出推送 chunk 的目錄；路徑逐行印到 stdout")
    ap.add_argument("--render-only", action="store_true", help="不呼叫 LLM，只用快取重畫圖片")
    ap.add_argument("--push-telegram", action="store_true", help="用 env TELEGRAM_TOKEN / TELEGRAM_ADMIN_ID 推送索引（附 portal 連結）")
    args = ap.parse_args()
    date = args.date or digest_reader.latest_date()
    if not date:
        print("沒有任何 digest", file=sys.stderr)
        return 1
    if args.render_only:
        if not (data := load(date)):
            print(f"{date} 沒有快取，先不帶 --render-only 跑一次", file=sys.stderr)
            return 1
        render_images(data)
    else:
        data = generate(date, force=args.force)
    if args.push_telegram:
        token, chat = os.environ.get("TELEGRAM_TOKEN"), os.environ.get("TELEGRAM_ADMIN_ID")
        if not token or not chat:
            print("缺 TELEGRAM_TOKEN / TELEGRAM_ADMIN_ID", file=sys.stderr)
            return 1
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            text = write_telegram(data, Path(tmp))[0].read_text(encoding="utf-8")
        push_telegram(token, chat, text)
        print("✅ Telegram 已推送")
    if args.telegram_out:
        for p in write_telegram(data, Path(args.telegram_out)):
            print(p)
    else:
        for p in data["posts"]:
            print(f"✅ {p['title']}\n   {p['hook']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
