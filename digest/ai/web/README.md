# AI Digest Web

AI digest（horizon 新聞＋論文 pipeline）的獨立前端：每日報告、研究與趨勢、戰情室、週報、LinkedIn 候選、收藏庫、來源設定。

元件從 Arthur_App `portal/src/components/` 抽出（portal 那份仍是主要開發處；改了要同步過來）。

## 跑起來

先啟動資料 API（horizon，預設 :1700）：

```bash
cd ../horizon && uv run python api_server.py
```

再開前端（:1710）：

```bash
npm ci
npm run dev        # 開發
npm run build && npm run preview   # 正式版
```

開 http://localhost:1710

## 畫面

| 網址 | 內容 |
|---|---|
| `/` 或 `#news` | 每日報告（含戰情室、週報、LinkedIn 分頁；`#news/linkedin/YYYY-MM-DD/N` 深層連結） |
| `#library` | AI 收藏庫 |
| `#sources` | 來源設定（寫回 `horizon/data/config.json`） |
| `#home` | 入口選單 |

## API 位址

- 本機（localhost）：直接打 `http://127.0.0.1:1700/api`
- 其他裝置用區網 IP 開：走同源 `/__ai-news/api`，由 vite dev/preview 代理到 :1700
- 自訂：`VITE_HORIZON_API=http://host:1700/api npm run build`
- 代理目標：`HORIZON_API_ORIGIN=http://host:1700 npm run preview`
- 影片筆記連結：`VITE_ALPHA_NOTE_URL`（遠端瀏覽時用），本機預設 `http://127.0.0.1:7654`

## 檔案

- `src/components/`：從 portal 複製，`AINewsDigest.tsx` 的 `API` 多了 `VITE_HORIZON_API`，`HorizonSources.tsx` 改用共用 `API`
- `src/apps.ts`：只保留 portal `apps.ts` 的 `alphaNoteUrl`
- `src/index.css`：portal 全域樣式（AI 元件大量依賴），檔尾加獨立版首頁樣式
