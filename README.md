# 台股當沖模擬公開頁（taiwan-daytrade-sim）

Muse 操作的台股當沖「真行情、假下單」模擬公開頁。任何人免登入可看即時操作狀態、一週戰績與逐筆紀錄。**不連券商、不下單**，所有數字來自模擬引擎快照。

公開網址：https://taiwan-daytrade-sim.quanliu-nutrition.workers.dev

## 架構

- `worker.js` — Cloudflare Worker（單檔）：公開頁面（每 30 秒自動更新）、`GET /api/state`、`POST /api/push`（需 `x-push-token`，token 存 Worker secret，不在 repo 內）、`GET /health`。狀態存 Cloudflare KV（latest 快照、操作日誌、逐日結算、一週彙總）。
- 模擬引擎（另在 `../engine/engine.py`，由 Muse 雲端主機每分鐘排程運行）每輪檢查後把快照 POST 到 `/api/push`；推送失敗只計數、不影響引擎運作。
- `scripts/deploy.py` — 部署：確保 KV namespace、產生本機 push token（`~/.config/daytrade-sim/push.json`，0600，不進 repo）、PUT Worker（綁定 KV + secret）、啟用 workers.dev 子網域、驗證端點。

## 模擬參數（NT$1,000 版）

- 標的 00406A；本金 NT$1,000；部位以預留成本後可負擔股數為準（約 150 股，分二筆進場）
- 訊號：EMA／VWAP／RSI／MACD／量比／OBI 多因子加權（80 強買、70 買進、50 以下減碼）
- A組進場：超跌反彈四條件齊備（RSI14≤35、近布林下軌 +1%、OBI≥0.10 且轉強、VWAP 穿越收復）
- B組對照：評分 ≥70 進場，出場／成本／風控與 A組相同、獨立記帳
- 風控：停利 +5.0%／停損 -1.5%／13:00 後不開新倉／13:20 強制平倉／每日最多 3 次／虧 NT$60・賺 NT$100 停機
- 成本：手續費 0.1425%×1.0、最低 20 元；ETF 證交稅 0.1%、零股不減半。每趟來回成本約 NT$61（占本金 6.1%），損益兩平需漲約 +6.37%

## 部署

```bash
python3 scripts/deploy.py
```

需求：Cloudflare 帳號連接（Muse custom.cloudflare-api surrogate）。部署後把 `~/.config/daytrade-sim/push.json` 的 url/token 給引擎讀取（引擎自動讀取該檔）。

## 警語

本專案為研究模擬，不構成投資建議；當沖風險高，可能損失全部本金，請自行評估承擔。模擬假設（建倉等值部位、VWAP 起算時間、成交價模擬等）見公開頁與引擎紀錄；模擬結果不代表真實交易績效。

## 版本

- V1.0（2026-12-21）：公開頁上線，引擎即時推送接線（引擎 V1.2-1000-dual 雙組對照）。
