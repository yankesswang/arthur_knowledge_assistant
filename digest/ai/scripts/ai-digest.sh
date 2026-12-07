#!/usr/bin/env bash
# ============================================================
# AI Daily Digest — horizon 版 (無互動)
# 由 launchd 或 cron 觸發，不需要使用者手動操作
# ============================================================
set -euo pipefail

# launchd 預設 C locale → bash 的 ${#msg} / ${msg:0:N} 會按「位元組」算，
# 中文報告超過 4000 bytes 時 telegram_send 的截斷會把多位元組字切一半，
# 導致 Telegram 回 400「strings must be encoded in UTF-8」。強制 UTF-8 locale
# 讓字串運算改以「字元」為單位（截斷也落在字元邊界）。
export LANG="en_US.UTF-8"
export LC_ALL="en_US.UTF-8"

HORIZON_DIR="/Users/yankesswang/Desktop/Projects/Arthur_App/arthur_knowledge_assistant/digest/ai/horizon"
LOG_DIR="$HOME/Library/Logs/ai-digest"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/$(date +%Y-%m-%d).log"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOG"; }

LINE_NOTIFY_SH="/Users/yankesswang/Projects/Arthur_App/scripts/lib/line_notify.sh"
[ -f "$LINE_NOTIFY_SH" ] && source "$LINE_NOTIFY_SH"

# ── 讀取 Telegram 憑證
GOLEM_ENV="$HOME/.config/digest/.env"
[ ! -f "$GOLEM_ENV" ] && GOLEM_ENV="/Users/yankesswang/Desktop/Projects/Arthur_App/.env"
TELEGRAM_TOKEN=""
TELEGRAM_ADMIN_ID=""
if [ -f "$GOLEM_ENV" ]; then
    TELEGRAM_TOKEN=$(grep '^TELEGRAM_TOKEN=' "$GOLEM_ENV" | cut -d= -f2- || true)
    TELEGRAM_ADMIN_ID=$(grep '^ADMIN_ID=' "$GOLEM_ENV" | cut -d= -f2- || true)
fi

telegram_send() {
    local msg="$1"
    local kind="${2:-general}"
    local telegram_msg="$msg"
    if [ -z "${TELEGRAM_TOKEN:-}" ] || [ -z "${TELEGRAM_ADMIN_ID:-}" ]; then
        log "Telegram 通知略過：未設定 token"
    else
        if [ ${#telegram_msg} -gt 4000 ]; then telegram_msg="${telegram_msg:0:4000}…"; fi
        if declare -F quiet_defer_telegram >/dev/null 2>&1 \
            && quiet_defer_telegram "$TELEGRAM_TOKEN" "$TELEGRAM_ADMIN_ID" "$telegram_msg" ai-digest; then
            log "Telegram 已排隊（靜音時段，早上送出）"
            declare -F line_notify_text >/dev/null 2>&1 && line_notify_text "$msg" "$kind"
            return 0
        fi
        local tmp http_code
        tmp="$(mktemp)"
        http_code=$(curl -sS -o "$tmp" -w "%{http_code}" \
            -X POST "https://api.telegram.org/bot${TELEGRAM_TOKEN}/sendMessage" \
            --data-urlencode "chat_id=${TELEGRAM_ADMIN_ID}" \
            --data-urlencode "text=${telegram_msg}" \
            2>> "$LOG" || true)
        if [ "$http_code" = "200" ]; then
            log "✅ Telegram 發送成功"
        else
            log "⚠️  Telegram 失敗 HTTP ${http_code}: $(cut -c1-200 "$tmp")"
        fi
        rm -f "$tmp"
    fi
    declare -F line_notify_text >/dev/null 2>&1 && line_notify_text "$msg" "$kind"
}

log "========== AI Digest Start =========="

cd "$HORIZON_DIR"

# 補跑用：HORIZON_HOURS=168 可拉長回看視窗（不設則維持預設 24h 行為）
HORIZON_ARGS=""
[ -n "${HORIZON_HOURS:-}" ] && HORIZON_ARGS="--hours ${HORIZON_HOURS}"

if ! /Users/yankesswang/.local/bin/uv run horizon $HORIZON_ARGS >> "$LOG" 2>&1; then
    log "ERROR: horizon pipeline 執行失敗"
    telegram_send "❌ AI Digest 失敗（$(date '+%Y-%m-%d %H:%M')）
請查看 log：$LOG"
    exit 1
fi

TODAY=$(date +%Y-%m-%d)
# horizon 用 UTC 時間命名，找最新輸出避免時區差
HORIZON_DATE=$(ls -t "$HORIZON_DIR/data/summaries/" 2>/dev/null | grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' | head -1 || echo "$TODAY")
SRC_DIR="$HORIZON_DIR/data/summaries/$HORIZON_DATE"
SRC_FLAT=$(ls -t "$HORIZON_DIR/data/summaries/horizon-"*"-zh-tw.md" 2>/dev/null | head -1 || true)
DST_DIGEST="/Users/yankesswang/Documents/arthurwang_DB/Digest/ai/$TODAY/"
DST_OBSIDIAN="/Users/yankesswang/Documents/arthurwang_DB/AI Knowledge/Digest/$TODAY/"

# ── 研究與趨勢：HF 熱門論文、arXiv、GitHub 新爆紅、HF 熱門模型、alpha_note 影片筆記
#    要在 sync 與戰情簡報之前跑（簡報會引用、Obsidian 要同步 md）；失敗不擋後面
TRENDS_MD="$HORIZON_DIR/data/trends_md/${HORIZON_DATE}.md"
if [ -d "$SRC_DIR" ]; then
    if /Users/yankesswang/.local/bin/uv run python trends.py --date "${HORIZON_DATE}" >> "$LOG" 2>&1; then
        log "✅ 研究與趨勢已抓取（${HORIZON_DATE}）"
    else
        log "WARNING: 研究與趨勢抓取失敗（${HORIZON_DATE}），可手動跑 trends.py 補"
    fi
fi

if [ -d "$SRC_DIR" ] || [ -f "$SRC_FLAT" ]; then
    mkdir -p "$DST_DIGEST" "$DST_OBSIDIAN"
    # cp + retry (NOT python shutil) — writing ~/Documents under launchd hits
    # intermittent EDEADLK "Resource deadlock avoided"; cp with retries is stable.
    sync_ok=1
    for DST in "$DST_DIGEST" "$DST_OBSIDIAN"; do
        mkdir -p "$DST"
        if [ -d "$SRC_DIR" ]; then
            for f in "$SRC_DIR"/*; do
                [ -f "$f" ] || continue
                base=$(basename "$f")
                copied=0
                for attempt in 1 2 3 4 5; do
                    if cp -f "$f" "$DST$base" 2>>"$LOG"; then copied=1; break; fi
                    sleep 1
                done
                [ "$copied" = 1 ] || { sync_ok=0; log "WARNING: 複製失敗 $base → $DST"; }
            done
            # 研究與趨勢的可讀版（放在 summaries 外面，避免被 digest_reader 當成新聞分類）
            if [ -f "$TRENDS_MD" ]; then
                for attempt in 1 2 3 4 5; do
                    cp -f "$TRENDS_MD" "${DST}📚 研究與趨勢.md" 2>>"$LOG" && break
                    sleep 1
                done
            fi
        elif [ -f "$SRC_FLAT" ]; then
            base=$(basename "$SRC_FLAT")
            copied=0
            for attempt in 1 2 3 4 5; do
                if cp -f "$SRC_FLAT" "$DST$base" 2>>"$LOG"; then copied=1; break; fi
                sleep 1
            done
            [ "$copied" = 1 ] || sync_ok=0
        fi
    done
    [ "$sync_ok" = 1 ] && log "✅ Synced → Digest/ai/$TODAY & AI Knowledge/Digest/$TODAY" || log "WARNING: sync 部分失敗"
else
    log "WARNING: 找不到今日輸出（${SRC_DIR} 或 ${SRC_FLAT}），跳過 sync"
fi

# ── AI 戰情室：把當天精選合成主線／玩家／值得試（portal 戰情室分頁讀 _briefing.json）
#    失敗不擋推送；portal 上也能按「產生」補跑。
if [ -d "$SRC_DIR" ]; then
    if /Users/yankesswang/.local/bin/uv run python briefing.py --date "$HORIZON_DATE" >> "$LOG" 2>&1; then
        log "✅ 戰情簡報已產生（${HORIZON_DATE}）"
    else
        log "WARNING: 戰情簡報產生失敗（${HORIZON_DATE}），portal 可手動補產"
    fi
fi

# ── 完整報告條列重點標粗：每則挑關鍵片語寫進 _highlights.json（摘要原文不動）
#    失敗不擋推送，可手動補跑 highlights.py
if [ -d "$SRC_DIR" ]; then
    if /Users/yankesswang/.local/bin/uv run python highlights.py --date "$HORIZON_DATE" >> "$LOG" 2>&1; then
        log "✅ 條列重點已標出（${HORIZON_DATE}）"
    else
        log "WARNING: 條列重點標粗失敗（${HORIZON_DATE}），可手動跑 highlights.py 補"
    fi
fi

# ── 正文重點圖：完整報告用的文章內圖片（不是封面），寫進 _figures.json
#    Playwright 逐篇開頁，約 30 秒；失敗不擋推送，可手動補跑 figures.py
if [ -d "$SRC_DIR" ]; then
    if /Users/yankesswang/.local/bin/uv run python figures.py --date "${HORIZON_DATE}" >> "$LOG" 2>&1; then
        log "✅ 正文圖片已抓取（${HORIZON_DATE}）"
    else
        log "WARNING: 正文圖片抓取失敗（${HORIZON_DATE}），可手動跑 figures.py 補"
    fi
fi

# ── 整理成「可直讀摘要報」：跨分類彙整 Top 8，每篇 2~3 句中文摘要 ──
# 來源優先用資料夾（含各分類 .md），退回 flat file。報告由 python 切成
# ≤Telegram 上限的數個 chunk，逐則發送，使用者不必點進文章就讀得懂。
REPORT_SRC="$SRC_DIR"
[ -d "$REPORT_SRC" ] || REPORT_SRC="$SRC_FLAT"

CHUNK_FILES=$(python3 "$HOME/Library/Scripts/ai-digest-report.py" "$REPORT_SRC" "$TODAY" 8 2>>"$LOG" || true)

log "========== AI Digest Done =========="

if [ -n "$CHUNK_FILES" ]; then
    sent=0
    while IFS= read -r cf; do
        [ -f "$cf" ] || continue
        telegram_send "$(cat "$cf")" report
        rm -f "$cf"
        sent=$((sent + 1))
        sleep 1
    done <<< "$CHUNK_FILES"
    log "✅ 已發送摘要報 ${sent} 則"
else
    log "WARNING: 報告萃取失敗，改發簡訊版"
    telegram_send "📰 AI Digest — ${TODAY}
（今日報告萃取失敗，請改看 Obsidian）
📂 AI Knowledge/Digest/${TODAY}/" report
fi

# ── LinkedIn 候選：從當天精選挑 3 篇、依 instructions/write-linkedin.md 寫英文＋中文稿
#    portal「LinkedIn」分頁讀 _linkedin.json；審稿版同步到 Obsidian Arthur_Blog/LinkedIn 候選/
#    推送：Telegram＋LINE 各一則索引（標題＋角度＋portal 深層連結，完整貼文點進網頁看）。失敗只記 log。
if [ -d "$SRC_DIR" ]; then
    LI_TMP="$(mktemp -d)"
    if LI_CHUNKS=$(/Users/yankesswang/.local/bin/uv run python linkedin.py --date "${HORIZON_DATE}" --telegram-out "$LI_TMP" 2>>"$LOG"); then
        LI_MD="$HORIZON_DIR/data/linkedin_md/${HORIZON_DATE}.md"
        LI_DST="/Users/yankesswang/Documents/arthurwang_DB/Arthur_Blog/LinkedIn 候選/"
        mkdir -p "$LI_DST"
        for attempt in 1 2 3 4 5; do
            cp -f "$LI_MD" "${LI_DST}${HORIZON_DATE}.md" 2>>"$LOG" && break
            sleep 1
        done
        # 圖卡＋原文圖：md 用 ![[assets/...]] 嵌入
        mkdir -p "${LI_DST}assets"
        rm -f "${LI_DST}assets/${HORIZON_DATE}-"*.png  # 重產時清掉同一天的舊圖
        for img in "$HORIZON_DIR/data/summaries/${HORIZON_DATE}/linkedin/"*.png; do
            [ -f "$img" ] || continue
            for attempt in 1 2 3 4 5; do
                cp -f "$img" "${LI_DST}assets/" 2>>"$LOG" && break
                sleep 1
            done
        done
        # Telegram 交給 linkedin.py 送（連結要當下查 tunnel 網址；靜音時段它會自己排進 quiet_hours 佇列）
        if [ -n "${TELEGRAM_TOKEN:-}" ] && [ -n "${TELEGRAM_ADMIN_ID:-}" ]; then
            TELEGRAM_TOKEN="$TELEGRAM_TOKEN" TELEGRAM_ADMIN_ID="$TELEGRAM_ADMIN_ID" \
                /Users/yankesswang/.local/bin/uv run python linkedin.py --date "${HORIZON_DATE}" --push-telegram >> "$LOG" 2>&1 \
                || log "WARNING: LinkedIn Telegram 推送失敗"
        fi
        # LINE 收同一則索引（群發有額度，只用 1 則）
        if declare -F line_notify_text >/dev/null 2>&1; then
            while IFS= read -r cf; do
                [ -f "$cf" ] || continue
                line_notify_text "$(cat "$cf")" report
            done <<< "$LI_CHUNKS"
        fi
        log "✅ LinkedIn 候選已產生並推送（${HORIZON_DATE}）"
    else
        log "WARNING: LinkedIn 候選產生失敗（${HORIZON_DATE}），可手動跑 linkedin.py 或在 portal 按「產生」"
    fi
    rm -rf "$LI_TMP"
fi

# ── 每週趨勢報告：週日跑，把一週的新聞主線、熱門論文、影片筆記、GitHub 串成趨勢線
#    WEEKLY_FORCE=1 可在非週日手動觸發。失敗只記 log。
if [ "$(date +%u)" = "7" ] || [ "${WEEKLY_FORCE:-0}" = "1" ]; then
    if /Users/yankesswang/.local/bin/uv run python weekly.py --end "${HORIZON_DATE}" ${WEEKLY_FORCE:+--force} >> "$LOG" 2>&1; then
        WEEK=$(python3 -c "import weekly; print(weekly.week_label('${HORIZON_DATE}'))" 2>>"$LOG")
        WEEK_MD="$HORIZON_DIR/data/weekly/${WEEK}.md"
        WEEK_DST="/Users/yankesswang/Documents/arthurwang_DB/AI Knowledge/Digest/週報/"
        mkdir -p "$WEEK_DST"
        for attempt in 1 2 3 4 5; do
            cp -f "$WEEK_MD" "${WEEK_DST}${WEEK} AI 趨勢週報.md" 2>>"$LOG" && break
            sleep 1
        done
        WEEK_MSG=$(python3 - "$HORIZON_DIR/data/weekly/${WEEK}.json" <<'PY' 2>>"$LOG"
import json, sys
w = json.load(open(sys.argv[1], encoding="utf-8"))
icon = {"升溫": "🔺", "持續": "▶️", "降溫": "🔻"}
lines = [f"📈 AI 趨勢週報 {w['week']}（{w['start']} ~ {w['end']}）", "", w["headline"], ""]
for i, t in enumerate(w["trends"], 1):
    lines.append(f"{icon.get(t['direction'], '•')} {i}. {t['title']}（{t['direction']}）")
    if t.get("so_what"):
        lines.append(f"• {t['so_what']}")
    lines.append("")
if w.get("watch_next"):
    lines.append("👀 下週要盯")
    lines += [f"• {x}" for x in w["watch_next"]]
    lines.append("")
lines.append(f"📂 AI Knowledge/Digest/週報/{w['week']} AI 趨勢週報.md")
print("\n".join(lines))
PY
)
        [ -n "$WEEK_MSG" ] && telegram_send "$WEEK_MSG" report
        log "✅ 週報 ${WEEK} 已產生並推送"
    else
        log "WARNING: 週報產生失敗，可手動跑 weekly.py"
    fi
fi
