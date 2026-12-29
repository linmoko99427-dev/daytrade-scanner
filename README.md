# 日內交易掃描器

每 5 分鐘掃描 BTC、ETH、SOL、黃金（PAXG）。型態 A（亞洲區間順勢突破）、型態 B（紐約開盤區間順勢突破）或掃前日高低點的條件成立時，推播到手機（Telegram、Bark 或 ntfy，可任選一種或同時用）。手機版網頁放在 `docs/`，用 GitHub Pages 開啟。

## 設定（手機瀏覽器即可）
1. **Telegram 機器人**：在 Telegram 搜尋 @BotFather → 傳 `/newbot` → 照指示取名 → 複製它給的 token。接著打開你的新機器人，按「開始」並隨便傳一句話。
2. **你的 chat id**：在 Telegram 搜尋 @userinfobot → 按「開始」→ 它回覆的 `Id` 數字就是 chat id。
3. **GitHub Secrets**：儲存庫的 Settings → Secrets and variables → Actions → New repository secret，新增：
   - `TELEGRAM_TOKEN`：機器人 token
   - `TELEGRAM_CHAT_ID`：chat id
4. **（選用）Variables**：同一頁的 Variables 分頁，新增 `ACCOUNT_USD`（Vest 帳戶金額，預設 10000）、`RISK_PCT`（每筆風險 %，預設 0.5）。
5. **測試**：Actions → 「測試推播」→ Run workflow，Telegram 應收到測試訊息。
6. **手機網頁**：Settings → Pages → Source 選「Deploy from a branch」，Branch 選 `main`、資料夾選 `/docs` → Save。幾分鐘後網址是 `https://你的帳號.github.io/儲存庫名稱/`，可以在手機瀏覽器「加入主畫面」。

## 注意
- GitHub 的排程不保證準時，忙碌時可能延遲 5–15 分鐘；網頁上方會顯示最近一次掃描時間。
- 儲存庫要設為公開，Actions 才不限分鐘數、Pages 才能免費使用。Token 和 chat id 存在 Secrets，不會公開。
- 儲存庫 60 天沒有任何更新時，GitHub 會暫停排程；有提醒紀錄寫入就會自動保持更新。

## 其他推播方式（擇一或並用，設定在同一個 Secrets 頁）
- **Bark（iPhone 專用，建議）**：App Store 安裝 Bark → 打開後首頁網址 `https://api.day.app/` 後面那一段就是 key → 新增 secret `BARK_KEY`。進場提醒會用「時效性通知」，專注模式下也會響。
- **ntfy**：App Store 安裝 ntfy → 訂閱一個自己取、別人猜不到的頻道名稱（例如 `pan-` 加一串亂碼）→ 新增 secret `NTFY_TOPIC` 填同一個名稱。

## 加到 iPhone 主畫面
用 Safari 打開網頁 → 下方分享按鈕 → 「加入主畫面」。

## 黃金版（2026/12 起）
- `engine.py`：多週期結構、SNR 關鍵價位、擁塞區、評分、美元數據行事曆。
- `scanner.py`：每 5 分鐘只盯盤前計畫（`docs/plan.json`）裡的價位，出現確認就推播完整進出場建議，並自動追蹤結果（`docs/journal.json`）。
- `charts.py`：多週期 K 線圖（`docs/charts/`），供盤前分析與手機網頁使用。
- `docs/playbook.md`：盤前主觀分析的交易手冊。
- 行情：GitHub Secrets 設定 `TWELVEDATA_KEY`（Twelve Data 免費金鑰）後使用 XAU/USD 即時報價（有快取，每天約 500 次查詢，在免費額度 800 次內）；也支援 `OANDA_TOKEN`；都沒有設定時暫用幣安 PAXG。

## 核心日內策略版（2026/12/22 起，取代黃金掃描）
- `core.py`：每 5 分鐘掃描那斯達克（NQ 期貨）、歐元/美元、德國指數（DAX 現貨）、ETH，另外觀察日圓和黃金（只記錄、不推播）。突破類先推播 OCO 掛單價，觸發後推播成交、停損、出場方式和部位大小，並自動記錄模擬交易結果。
- 手機網頁：`core.html`（同一個 GitHub Pages 網址後面加 `core.html`）。
- 行情：那斯達克、歐元、德國、日圓、黃金用 Yahoo Finance，ETH 用幣安公開資料，都不需要金鑰。德國用 DAX 現貨（只有白天行情），收盤後的停損無法即時追蹤，紀錄以隔天開盤價近似。
- 帳戶大小和每筆風險：Variables 的 `ACCOUNT_USD`（預設 2500）、`RISK_PCT`（基本風險，預設 0.35）。離固定底線（本金 93%）越近，風險自動降到 0.15%、0.10%、0.05%。
- 淨值：預設假設 `EVAL_START`（預設 2026-12-30）起每筆推播都照做來估計；實際淨值不同時，在 Variables 設 `EQUITY_USD`。
- 黃金掃描的程式（`scanner.py`、`engine.py`）保留，目前不執行。
- 策略分區與復盤（2026/12/23 起）：`core.html#all` 看每個策略的成績和資金曲線，點進策略可以看每筆訂單的復盤（分類、規則檢查、持倉過程、出場後走勢、5 分鐘 K 線圖）和每日狀態。復盤程式在 `review.py`，回測基準在 `docs/core_baseline.json`，`backfill.py` 用最近約 60 天資料產生「回放」紀錄。
