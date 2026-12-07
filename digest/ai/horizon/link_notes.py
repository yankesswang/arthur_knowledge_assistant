"""從 portal 貼連結產生筆記：文章走 `claude -p`，論文轉給 paper_notes 的 /paper-note。

portal AI 新聞「產生筆記」分頁 → api_server POST /api/notes/submit {urls: [...]}
→ 這裡依網址分流：

* arXiv／HF Papers → paper_notes.start(<id>)（原本論文「生成筆記」按鈕那條，狀態共用）
* 其他文章 → 排進背景 worker，在 arthur_knowledge_assistant/ 底下跑 claude -p，
  讓它讀那裡的 CLAUDE.md 判斷筆記類型、照 instructions/*.md 的格式寫進 vault

兩條都拿 paper_notes.RUN_LOCK，一次只跑一個 claude，避免一口氣燒光額度。
狀態存在 data/link_notes/<job>.json；狀態流程同 paper_notes：
queued → running → done（note_path）／failed（error）／limited（resets_at）
"""

from __future__ import annotations

import hashlib
import json
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import paper_notes

DATA_DIR = Path(__file__).parent / "data" / "link_notes"
KNOWLEDGE_DIR = Path(__file__).resolve().parents[3]  # arthur_knowledge_assistant/
VAULT = Path.home() / "Documents" / "arthurwang_DB"
TIMEOUT = 30 * 60
MAX_JOBS_LISTED = 40
ARXIV_RE = re.compile(r"(?:arxiv\.org/(?:abs|pdf|html)|huggingface\.co/papers|alphaxiv\.org/(?:abs|overview))/(\d{4}\.\d{4,5})")
VIDEO_HOSTS = ("youtube.com", "youtu.be", "podcasts.apple.com", "open.spotify.com")

PROMPT = """請把這篇文章整理成 Obsidian 筆記：{url}

這是 portal 背景自動執行，不要問問題、不要等確認，照下面做完：

1. 抓全文：先用 defuddle skill；抓不到（付費牆、JS 渲染、反爬）再用 /web-scrape。
   真的抓不到正文時不要憑標題硬寫，直接結束，最後一行輸出 `NOTE_ERROR: <原因>`。
2. 依本目錄 CLAUDE.md 的 Instruction 索引判斷類型，讀對應的 instructions/*.md，完全照它的格式寫
   （投資→note-investment、X 推文→note-clipping-x、AI 技術文章／講座→note-ai-lecture、論文→note-paper）。
3. 存到 Mac vault {vault}：
   - 投資筆記照 note-investment.md 的路徑與檔名規則（含操作建議總表）
   - AI 類依主題放「AI Knowledge/」底下既有的子資料夾（Agent 工程、LLM 技術、Claude Code、開發工具、
     產業與策略、創業、Evaluation、Harness Engineering…），都對不上就放「AI Knowledge/」根目錄
   - frontmatter 要有 `url: {url}`
4. 加到待閱讀清單：用 `python3 {article_list} --link "<筆記標題>" --section "<子分區>"`（不要直接改清單檔）。
5. 最後一行只輸出 `NOTE_PATH: <筆記的絕對路徑>`。"""

_queue: "queue.Queue[str]" = queue.Queue()
_lock = threading.Lock()
_worker: threading.Thread | None = None


# ── 狀態檔 ──────────────────────────────────────────────────────────────────

def _job_id(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:12]


def _path(jid: str) -> Path:
    return DATA_DIR / f"{jid}.json"


def _read(jid: str) -> dict:
    try:
        return json.loads(_path(jid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(jid: str, **fields) -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    st = {**_read(jid), **fields, "id": jid}
    _path(jid).write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    return st


def _status(jid: str) -> dict:
    st = _read(jid)
    if st.get("kind") == "paper":
        # 論文的進度在 paper_notes 那邊，這裡只記「是從這個分頁送出的」
        p = paper_notes.status(st["paper_id"])
        return {**st, **{k: p[k] for k in ("status", "note_path", "error", "resets_at") if k in p}}
    if st.get("status") in ("queued", "running"):
        since = st.get("started_at") or st.get("queued_at") or 0
        if time.time() - since > TIMEOUT + 120 or (st.get("status") == "queued" and _worker is None):
            return _write(jid, status="failed", error="上次的工作被中斷（伺服器重啟），請重試")
    return st


# ── 對外 ────────────────────────────────────────────────────────────────────

def _normalize(raw: str) -> str | None:
    raw = raw.strip().strip("<>")
    if not raw:
        return None
    if not re.match(r"^https?://", raw):
        raw = "https://" + raw
    u = urlparse(raw)
    if not u.netloc or "." not in u.netloc:
        return None
    return raw


def submit(url_raw: str) -> dict:
    url = _normalize(url_raw)
    if not url:
        return {"url": url_raw, "status": "failed", "error": "不是有效的網址"}
    host = urlparse(url).netloc.lower()
    if any(host == h or host.endswith("." + h) for h in VIDEO_HOSTS):
        return {"url": url, "status": "failed", "error": "影片／Podcast 請貼到 Alpha Note"}
    jid = _job_id(url)

    if m := ARXIV_RE.search(url):
        pid = m.group(1)
        _write(jid, kind="paper", paper_id=pid, url=f"https://arxiv.org/abs/{pid}",
               title=_read(jid).get("title") or f"arXiv {pid}", queued_at=time.time())
        paper_notes.start(pid)
        return _status(jid)

    cur = _status(jid)
    if cur.get("status") in ("queued", "running", "done"):
        return cur
    until = paper_notes._blocked_until()
    if until:
        return _write(jid, kind="article", url=url, title=host, status="limited", resets_at=until, queued_at=time.time())
    st = _write(jid, kind="article", url=url, title=cur.get("title") or host, status="queued",
                queued_at=time.time(), error="", note_path="")
    _queue.put(jid)
    _ensure_worker()
    return st


def retry(jid: str) -> dict:
    st = _read(jid)
    if not st:
        raise KeyError(jid)
    if st.get("kind") == "article" and st.get("status") in ("failed", "limited"):
        _write(jid, status="none")
    return submit(st["url"])


def jobs() -> list[dict]:
    if not DATA_DIR.is_dir():
        return []
    files = sorted(DATA_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    out = [_status(p.stem) for p in files[:MAX_JOBS_LISTED]]
    return sorted(out, key=lambda s: -(s.get("queued_at") or 0))


def remove(jid: str) -> bool:
    st = _read(jid)
    if st.get("status") in ("queued", "running") and st.get("kind") == "article":
        return False  # 跑到一半刪掉狀態檔，worker 會寫回一個殘缺的
    try:
        _path(jid).unlink()
        return True
    except OSError:
        return False


# ── 背景 worker ─────────────────────────────────────────────────────────────

def _ensure_worker() -> None:
    global _worker
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, name="link-note-worker", daemon=True)
            _worker.start()


def _work() -> None:
    while True:
        jid = _queue.get()
        try:
            _run_one(jid)
        except Exception as e:  # worker 不能死，單篇失敗記下來就好
            _write(jid, status="failed", error=f"{type(e).__name__}: {e}"[:300])
        finally:
            _queue.task_done()


def _run_one(jid: str) -> None:
    st = _read(jid)
    url = st["url"]
    log_path = DATA_DIR / f"{jid}.log"
    with paper_notes.RUN_LOCK:
        started = time.time()
        _write(jid, status="running", started_at=started, log=str(log_path))
        prompt = PROMPT.format(url=url, vault=VAULT, article_list=paper_notes.WORKDIR / "scripts" / "lib" / "article_list.py")
        try:
            with log_path.open("w", encoding="utf-8") as log:
                rc = subprocess.run(
                    [paper_notes.CLAUDE, "-p", prompt, "--dangerously-skip-permissions",
                     "--strict-mcp-config", "--exclude-dynamic-system-prompt-sections", "--output-format", "text"],
                    cwd=str(KNOWLEDGE_DIR), stdout=log, stderr=subprocess.STDOUT, timeout=TIMEOUT,
                ).returncode
        except subprocess.TimeoutExpired:
            _write(jid, status="failed", error=f"超過 {TIMEOUT // 60} 分鐘沒跑完", finished_at=time.time())
            return
        except FileNotFoundError:
            _write(jid, status="failed", error=f"找不到 claude 執行檔：{paper_notes.CLAUDE}", finished_at=time.time())
            return

    output = log_path.read_text(encoding="utf-8", errors="ignore")
    if re.search(r"hit your .{0,24}limit", output, re.I):
        subprocess.run([sys.executable, str(paper_notes.GUARD), "note-limit", "--text-file", str(log_path)],
                       capture_output=True, timeout=30)
        _write(jid, status="limited", resets_at=paper_notes._blocked_until(), finished_at=time.time())
        return
    if m := re.search(r"NOTE_ERROR:\s*(.+)", output):
        _write(jid, status="failed", error=m.group(1).strip()[:300], finished_at=time.time())
        return

    path = ""
    if m := re.search(r"NOTE_PATH:\s*`?([^`\n]+\.md)`?", output):
        path = m.group(1).strip()
    if not path or not Path(path).exists():
        path = _newest_note(started)
    if rc == 0 and path:
        _write(jid, status="done", note_path=path, title=Path(path).stem, finished_at=time.time(), error="")
    else:
        tail = output.strip().splitlines()[-1:] or [""]
        _write(jid, status="failed", finished_at=time.time(), error=f"exit {rc}，沒找到產出的筆記：{tail[0][:200]}")


def _newest_note(since: float) -> str:
    """claude 沒照格式回報路徑時，找這次跑完後 vault 裡新寫的筆記（清單類檔案除外）。"""
    skip = ("清單", "總表", "Decision Log")
    best: tuple[float, str] = (0.0, "")
    for root in (VAULT / "AI Knowledge", VAULT / "投資"):
        for p in root.rglob("*.md"):
            try:
                mt = p.stat().st_mtime
            except OSError:
                continue
            if mt >= since and mt > best[0] and not any(s in p.name for s in skip):
                best = (mt, str(p))
    return best[1]
