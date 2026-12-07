#!/usr/bin/env python3
"""Minimal HTTP API for Horizon config management. Run with: python api_server.py"""

import json
import re
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import briefing
import digest_reader
import library
import link_notes
import linkedin
import paper_notes
import saved
import trends
import weekly

CONFIG_PATH = Path(__file__).parent / "data" / "config.json"
PROMPT_DIR = Path.home() / ".hn-daily-digest" / "prompts"
PORT = 1700
HORIZON_DIR = Path(__file__).parent
UV = shutil.which("uv") or str(Path.home() / ".local/bin/uv")
# 同一天的戰情簡報不要同時產兩份（使用者連點「產生」）
_briefing_lock = threading.Lock()
_linkedin_lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        print(f"[Horizon API] {self.address_string()} - {format % args}")

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(200)
        self._cors()
        self.end_headers()

    def _send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route = urlparse(self.path)
        path = route.path

        # ── Digest reader (CNBC-style portal front page) ──
        if path == "/api/digest/dates":
            try:
                self._send_json({"dates": digest_reader.list_dates()})
            except Exception as e:  # noqa: BLE001
                self._send_json({"error": str(e)}, status=500)
            return

        if path == "/api/digest":
            params = parse_qs(route.query)
            start = (params.get("start") or [None])[0]
            end = (params.get("end") or [None])[0]
            date = (params.get("date") or [None])[0] or digest_reader.latest_date()
            dedupe = (params.get("dedupe") or ["1"])[0] not in ("0", "false", "no")
            scope = (params.get("scope") or ["curated"])[0]
            try:
                if start and end:
                    self._send_json(digest_reader.parse_range(start, end))
                    return
                if not date:
                    self._send_json({"error": "no digests available"}, status=404)
                    return
                if scope == "all":
                    self._send_json(digest_reader.parse_all_items(date))
                else:
                    self._send_json(digest_reader.parse_digest(date, dedupe=dedupe))
            except FileNotFoundError as e:
                self._send_json({"error": str(e)}, status=404)
            except Exception as e:  # noqa: BLE001
                self._send_json({"error": str(e)}, status=500)
            return

        # ── 研究與趨勢（trends.py：論文、arXiv、GitHub、HF 模型、影片筆記）──
        if path == "/api/digest/trends":
            params = parse_qs(route.query)
            date = (params.get("date") or [None])[0] or digest_reader.latest_date()
            t = trends.load(date) if date else None
            if t is None:
                self._send_json({"error": f"no trends for {date}"}, status=404)
            else:
                self._send_json(t)
            return

        # ── AI 收藏庫 ──
        if path == "/api/saved":
            self._send_json(saved.list_items())
            return

        # ── AI 總收藏庫：跨日彙整的新聞／論文／影片／開源，伺服器端篩選分頁 ──
        if path == "/api/library":
            p = {k: v[0] for k, v in parse_qs(route.query).items()}
            try:
                offset = max(0, int(p.get("offset", 0)))
                limit = min(100, max(1, int(p.get("limit", 40))))
            except ValueError:
                self._send_json({"error": "offset/limit 要是數字"}, status=400)
                return
            self._send_json(library.query(
                type_=p.get("type", ""), category=p.get("category", ""), q=p.get("q", "")[:200],
                since=p.get("since", ""), saved_only=p.get("saved") == "1", sort=p.get("sort", "date"),
                offset=offset, limit=limit,
            ))
            return

        # ── 貼連結產生筆記：工作清單 ──
        if path == "/api/notes/jobs":
            self._send_json({"jobs": link_notes.jobs()})
            return

        # ── 論文筆記狀態：?ids=2609.1,2609.2 → {id: {status, note_path, ...}} ──
        if path == "/api/papers/notes":
            params = parse_qs(route.query)
            ids = [x for x in ((params.get("ids") or [""])[0]).split(",") if x]
            self._send_json(paper_notes.statuses(ids[:40]))
            return

        # ── 每週趨勢報告（weekly.py）：不帶 week 回最新一週，另附可選週次清單 ──
        if path == "/api/digest/weekly":
            params = parse_qs(route.query)
            weeks = weekly.list_weeks()
            week = (params.get("week") or [None])[0] or (weeks[0] if weeks else None)
            w = weekly.load(week) if week else None
            if w is None:
                self._send_json({"error": "no weekly report yet", "weeks": weeks}, status=404)
            else:
                self._send_json({**w, "weeks": weeks})
            return

        # ── LinkedIn 候選 ──
        if path == "/api/digest/linkedin/image":
            params = parse_qs(route.query)
            date = (params.get("date") or [""])[0]
            name = (params.get("name") or [""])[0]
            # 檔名白名單，避免路徑穿越
            if not digest_reader._DATE_RE.match(date) or not linkedin.IMG_NAME_RE.match(name) or not name.startswith(date):
                self._send_json({"error": "bad request"}, status=400)
                return
            f = linkedin.img_dir(date) / name
            if not f.is_file():
                self._send_json({"error": "not found"}, status=404)
                return
            body = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "no-cache")
            # ?download=1：瀏覽器直接存檔
            if (params.get("download") or [""])[0]:
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self._cors()
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/digest/linkedin":
            params = parse_qs(route.query)
            date = (params.get("date") or [None])[0] or digest_reader.latest_date()
            data = linkedin.load(date) if date else None
            if not data:
                self._send_json({"error": "這天還沒有 LinkedIn 候選", "date": date}, status=404)
                return
            self._send_json(data)
            return

        # ── AI 戰情室 ──
        if path == "/api/digest/briefing":
            params = parse_qs(route.query)
            date = (params.get("date") or [None])[0] or digest_reader.latest_date()
            if not date:
                self._send_json({"error": "no digests available"}, status=404)
                return
            try:
                self._send_json(briefing.build(date))
            except FileNotFoundError as e:
                self._send_json({"error": str(e)}, status=404)
            except Exception as e:  # noqa: BLE001
                self._send_json({"error": str(e)}, status=500)
            return

        if self.path == "/api/config":
            try:
                body = CONFIG_PATH.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self._cors()
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                self.send_response(500)
                self._cors()
                self.end_headers()
                self.wfile.write(str(e).encode())
            return

        if self.path == "/api/prompts":
            try:
                files = sorted(PROMPT_DIR.glob("digest-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
                latest = files[0] if files else None
                entries = []
                if latest:
                    for line in latest.read_text(encoding="utf-8").splitlines():
                        if line.strip():
                            entries.append(json.loads(line))
                body = json.dumps({
                    "path": str(latest) if latest else None,
                    "updated_at": latest.stat().st_mtime if latest else None,
                    "entries": entries,
                }, ensure_ascii=False).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self._cors()
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                self.send_response(500)
                self._cors()
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode())
            return

        if self.path != "/api/config":
            self.send_response(404)
            self.end_headers()
            return

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", 0) or 0)
        if not length:
            return {}
        return json.loads(self.rfile.read(min(length, 200_000)) or b"{}")

    def do_POST(self):
        route = urlparse(self.path)
        # AI 收藏庫：新增／更新（分類、備註）／移除
        if route.path in ("/api/saved", "/api/saved/update", "/api/saved/delete"):
            try:
                body = self._read_json()
                if route.path == "/api/saved":
                    self._send_json(saved.add(body))
                elif route.path == "/api/saved/update":
                    self._send_json(saved.update(str(body.get("id", "")), body.get("category"), body.get("note")))
                else:
                    self._send_json({"ok": saved.remove(str(body.get("id", "")))})
            except KeyError:
                self._send_json({"error": "找不到這則收藏"}, status=404)
            except ValueError as e:
                self._send_json({"error": str(e)}, status=400)
            return
        # 貼連結產生筆記：文章走 claude -p、論文轉 /paper-note；retry／delete 帶 job id
        if route.path in ("/api/notes/submit", "/api/notes/retry", "/api/notes/delete"):
            try:
                body = self._read_json()
                if route.path == "/api/notes/submit":
                    urls = [u for u in re.split(r"[\s,]+", str(body.get("urls") or "")) if u][:10]
                    if not urls:
                        self._send_json({"error": "沒有網址"}, status=400)
                        return
                    self._send_json({"results": [link_notes.submit(u) for u in urls]})
                elif route.path == "/api/notes/retry":
                    self._send_json(link_notes.retry(str(body.get("id", ""))))
                else:
                    self._send_json({"ok": link_notes.remove(str(body.get("id", "")))})
            except KeyError:
                self._send_json({"error": "找不到這個工作"}, status=404)
            return
        # 一鍵產生論文筆記：只接受 arXiv id，指令固定是 /paper-note，背景單線排隊
        if route.path == "/api/papers/note":
            params = parse_qs(route.query)
            pid = (params.get("id") or [""])[0]
            title = (params.get("title") or [""])[0][:200]
            st = paper_notes.start(pid, title)
            self._send_json(st, status=400 if st.get("error") == "不是 arXiv id" else 200)
            return
        if route.path == "/api/digest/linkedin/generate":
            self._generate_linkedin(route)
            return
        if route.path != "/api/digest/briefing/generate":
            self._send_json({"error": "not found"}, status=404)
            return
        params = parse_qs(route.query)
        date = (params.get("date") or [None])[0] or digest_reader.latest_date()
        if not date or not digest_reader._DATE_RE.match(date):
            self._send_json({"error": "invalid date"}, status=400)
            return
        if not _briefing_lock.acquire(blocking=False):
            self._send_json({"error": "另一份戰情簡報正在產生中，請稍候"}, status=409)
            return
        try:
            # LLM 依賴（openai、pydantic）只在 horizon 的 venv 裡，api_server 用系統 python 跑
            proc = subprocess.run(
                [UV, "run", "python", "briefing.py", "--date", date, "--force"],
                cwd=HORIZON_DIR, capture_output=True, text=True, timeout=300,
            )
            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
                self._send_json({"error": "產生失敗：" + " / ".join(tail)}, status=500)
                return
            self._send_json(briefing.build(date))
        except subprocess.TimeoutExpired:
            self._send_json({"error": "產生逾時（>300s）"}, status=504)
        finally:
            _briefing_lock.release()

    def _generate_linkedin(self, route):
        params = parse_qs(route.query)
        date = (params.get("date") or [None])[0] or digest_reader.latest_date()
        if not date or not digest_reader._DATE_RE.match(date):
            self._send_json({"error": "invalid date"}, status=400)
            return
        if not _linkedin_lock.acquire(blocking=False):
            self._send_json({"error": "LinkedIn 候選正在產生中，請稍候"}, status=409)
            return
        try:
            proc = subprocess.run(
                [UV, "run", "python", "linkedin.py", "--date", date, "--force"],
                cwd=HORIZON_DIR, capture_output=True, text=True, timeout=300,
            )
            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
                self._send_json({"error": "產生失敗：" + " / ".join(tail)}, status=500)
                return
            self._send_json(linkedin.load(date) or {"error": "產生後讀不到檔案"})
        except subprocess.TimeoutExpired:
            self._send_json({"error": "產生逾時（>300s）"}, status=504)
        finally:
            _linkedin_lock.release()

    def do_PUT(self):
        if self.path != "/api/config":
            self.send_response(404)
            self.end_headers()
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            config = json.loads(raw)
            CONFIG_PATH.write_text(json.dumps(config, indent=2, ensure_ascii=False))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._cors()
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
        except Exception as e:
            self.send_response(400)
            self._cors()
            self.end_headers()
            self.wfile.write(json.dumps({"error": str(e)}).encode())


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    # 收藏庫第一次建索引約 1 秒，開機先暖好
    threading.Thread(target=library.query, name="library-warmup", daemon=True).start()
    print(f"Horizon API server → http://127.0.0.1:{PORT}")
    print(f"Config path: {CONFIG_PATH}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
