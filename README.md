# 日內交易掃描器

每 5 分鐘掃描 BTC、ETH、SOL、黃金（PAXG）。型態 A（亞洲區間順勢突破）、型態 B（紐約開盤區間順勢突破）或掃前日高低點的條件成立時，推播到 Telegram。手機版網頁放在 `docs/`，用 GitHub Pages 開啟。

## 設定（手機瀏覽器即可）
1. **Telegram 機器人**：在 Telegram 搜尋 @BotFather → 傳 `/newbot` → 照指示取名 → 複製它給的 token。接著打開你的新機器人，按「開始」並隨便傳一句話。
2. **你的 chat id**：在 Telegram 搜尋 @userinfobot → 按「開始」→ 它回覆的 `Id` 數字就是 chat id。
3. **GitHub Secrets**：儲存庫的 Settings → Secrets and variables → Actions → New repository secret，新增：
   - `TELEGRAM_TOKEN`：機器人 token
   - `TELEGRAM_CHAT_ID`：chat id
4. **（選用）Variables**：同一頁的 Variables 分頁，新增 `ACCOUNT_USD`（Vest 帳戶金額，預設 10000）、`RISK_PCT`（每筆風險 %，預設 0.5）。
5. **測試**：Actions → 「測試 Telegram」→ Run workflow，Telegram 應收到測試訊息。
6. **手機網頁**：Settings → Pages → Source 選「Deploy from a branch」，Branch 選 `main`、資料夾選 `/docs` → Save。幾分鐘後網址是 `https://你的帳號.github.io/儲存庫名稱/`，可以在手機瀏覽器「加入主畫面」。

## 注意
- GitHub 的排程不保證準時，忙碌時可能延遲 5–15 分鐘；網頁上方會顯示最近一次掃描時間。
- 儲存庫要設為公開，Actions 才不限分鐘數、Pages 才能免費使用。Token 和 chat id 存在 Secrets，不會公開。
- 儲存庫 60 天沒有任何更新時，GitHub 會暫停排程；有提醒紀錄寫入就會自動保持更新。
