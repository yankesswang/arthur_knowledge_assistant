"""從 portal 一鍵產生論文筆記：背景跑 `claude -p "/paper-note <arXiv>"`。

portal 完整報告的熱門論文每篇有「生成筆記」按鈕 → api_server POST /api/papers/note
→ 這裡排進單一背景 worker（一次只跑一篇，避免一口氣燒光 Claude 額度）。
paper-note skill（~/.claude/skills/paper-note）會抓 arXiv HTML、下載圖、照
instructions/note-paper.md 寫完整筆記到 vault 的「AI Knowledge/論文筆記/」。

狀態存在 data/paper_notes/<id>.json；「已經有筆記」靠掃描論文筆記資料夾的
frontmatter url（https://arxiv.org/abs/<id>）判斷，所以手動寫過的筆記也認得。

狀態：none（沒筆記）→ queued → running → done（附 note_path）
      failed（附 error，可重試）／limited（Claude 額度用完，附 resets_at）
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data" / "paper_notes"
NOTE_DIR = Path(os.environ.get(
    "PAPER_NOTE_DIR", str(Path.home() / "Documents" / "arthurwang_DB" / "AI Knowledge" / "論文筆記")))
CLAUDE = os.environ.get("CLAUDE_BIN", str(Path.home() / ".local" / "bin" / "claude"))
WORKDIR = Path.home() / "Projects" / "Arthur_App"
GUARD = WORKDIR / "scripts" / "lib" / "claude_guard.py"
TIMEOUT = 30 * 60
ID_RE = re.compile(r"^\d{4}\.\d{4,5}$")
URL_ID_RE = re.compile(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})")

_queue: "queue.Queue[str]" = queue.Queue()
_lock = threading.Lock()
# 論文筆記和 link_notes（portal 貼連結）共用：一次只跑一個 claude
RUN_LOCK = threading.Lock()
_worker: threading.Thread | None = None
_index: dict[str, str] = {}
_index_at = 0.0


# ── 已存在的筆記 ─────────────────────────────────────────────────────────────

def _scan_notes() -> dict[str, str]:
    """arXiv id → 筆記路徑（讀每篇前 40 行的 url 欄位）。30 秒內重用快取。"""
    global _index, _index_at
    if time.time() - _index_at < 30:
        return _index
    idx: dict[str, str] = {}
    for root, _dirs, files in os.walk(NOTE_DIR):
        for f in files:
            if not f.endswith(".md"):
                continue
            p = Path(root) / f
            try:
                with p.open(encoding="utf-8", errors="ignore") as fh:
                    head = "".join(next(fh, "") for _ in range(40))
            except OSError:
                continue
            m = URL_ID_RE.search(head)
            if m:
                idx.setdefault(m.group(1), str(p))
    _index, _index_at = idx, time.time()
    return idx


# ── 狀態檔 ──────────────────────────────────────────────────────────────────

def _state_path(pid: str) -> Path:
    return DATA_DIR / f"{pid}.json"


def _read(pid: str) -> dict:
    try:
        return json.loads(_state_path(pid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(pid: str, **fields) -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    st = {**_read(pid), **fields, "id": pid}
    _state_path(pid).write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    return st


def status(pid: str) -> dict:
    st = _read(pid)
    if st.get("status") == "running" and _scan_notes().get(pid):
        # 筆記已經寫出來了（例如 claude 跑完前 api_server 被重啟），直接算完成
        return _write(pid, status="done", note_path=_scan_notes()[pid], finished_at=time.time(), error="")
    if st.get("status") in ("queued", "running"):
        # api_server 重啟會帶走背景 worker，狀態檔停在 running；超過時限就當中斷，讓人可以重試
        since = st.get("started_at") or st.get("queued_at") or 0
        if time.time() - since > TIMEOUT + 120 or (st.get("status") == "queued" and _worker is None):
            return _write(pid, status="failed", error="上次的工作被中斷（伺服器重啟），請重試")
        return st
    path = _scan_notes().get(pid)
    if path:
        return {**st, "id": pid, "status": "done", "note_path": path}
    return st or {"id": pid, "status": "none"}


def statuses(ids: list[str]) -> dict[str, dict]:
    return {pid: status(pid) for pid in ids if ID_RE.match(pid)}


# ── 產生 ────────────────────────────────────────────────────────────────────

def _blocked_until() -> float | None:
    """claude_guard 記錄的額度重置時間（還沒重置才回傳）。"""
    try:
        sys.path.insert(0, str(GUARD.parent))
        import claude_guard  # noqa: E402
        return claude_guard.blocked_until()
    except Exception:
        return None


def start(pid: str, title: str = "") -> dict:
    if not ID_RE.match(pid):
        return {"id": pid, "status": "failed", "error": "不是 arXiv id"}
    cur = status(pid)
    if cur.get("status") in ("queued", "running", "done"):
        return cur
    until = _blocked_until()
    if until:
        return _write(pid, status="limited", resets_at=until, title=title)
    st = _write(pid, status="queued", title=title, queued_at=time.time(), error="", note_path="")
    _queue.put(pid)
    _ensure_worker()
    return st


def _ensure_worker() -> None:
    global _worker
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, name="paper-note-worker", daemon=True)
            _worker.start()


def _work() -> None:
    while True:
        pid = _queue.get()
        try:
            _run_one(pid)
        except Exception as e:  # worker 不能死，單篇失敗記下來就好
            _write(pid, status="failed", error=f"{type(e).__name__}: {e}"[:300])
        finally:
            _queue.task_done()


def _run_one(pid: str) -> None:
    with RUN_LOCK:
        _run_one_locked(pid)


def _run_one_locked(pid: str) -> None:
    started = time.time()
    log_path = DATA_DIR / f"{pid}.log"
    _write(pid, status="running", started_at=started, log=str(log_path))
    prompt = f"/paper-note https://arxiv.org/abs/{pid}"
    try:
        with log_path.open("w", encoding="utf-8") as log:
            rc = subprocess.run(
                # /paper-note 是 skill，skills 不能關；只砍 MCP、把動態段落移出前綴（同 claude_guard.SKILL_JOB_ARGS）
                [CLAUDE, "-p", prompt, "--dangerously-skip-permissions",
                 "--strict-mcp-config", "--exclude-dynamic-system-prompt-sections", "--output-format", "text"],
                cwd=str(WORKDIR), stdout=log, stderr=subprocess.STDOUT, timeout=TIMEOUT,
            ).returncode
    except subprocess.TimeoutExpired:
        _write(pid, status="failed", error=f"超過 {TIMEOUT // 60} 分鐘沒跑完", finished_at=time.time())
        return
    except FileNotFoundError:
        _write(pid, status="failed", error=f"找不到 claude 執行檔：{CLAUDE}", finished_at=time.time())
        return

    output = log_path.read_text(encoding="utf-8", errors="ignore")
    if re.search(r"hit your .{0,24}limit", output, re.I):
        # 交給 claude_guard 記下重置時間，portal 顯示「額度用完」
        subprocess.run([sys.executable, str(GUARD), "note-limit", "--text-file", str(log_path)],
                       capture_output=True, timeout=30)
        _write(pid, status="limited", resets_at=_blocked_until(), finished_at=time.time())
        return

    global _index_at
    _index_at = 0  # 強制重掃
    path = _scan_notes().get(pid)
    if not path:
        # url 欄位沒寫成 arxiv.org/abs/<id> 的話，退而找這次跑完後新出現的筆記
        recent = sorted((p for p in NOTE_DIR.rglob("*.md") if p.stat().st_mtime >= started),
                        key=lambda p: p.stat().st_mtime, reverse=True)
        path = str(recent[0]) if recent else ""
    if rc == 0 and path:
        _write(pid, status="done", note_path=path, finished_at=time.time(), error="")
    else:
        tail = output.strip().splitlines()[-1:] or [""]
        _write(pid, status="failed", finished_at=time.time(),
               error=f"exit {rc}，沒找到產出的筆記：{tail[0][:200]}")
