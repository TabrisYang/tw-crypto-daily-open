# 新手安裝指南（一步一步，約 30 分鐘）

這份指南假設你**完全沒有寫程式經驗**。照著做就能讓這個晨報系統跑在你自己的 GitHub 上，
每天早上把台股 × 加密貨幣的分析報告推到你的 Telegram。

> ⚠️ **重要：這是資訊整理工具，不是投資建議。** 報告中的所有判斷、預測、訊號都由 AI 自動產生，
> 可能有誤。投資決策與風險請自行承擔。詳見 [DISCLAIMER.md](DISCLAIMER.md)。

---

## 你需要準備的東西

1. 一個 **GitHub 帳號**（免費，github.com 註冊）
2. 一個 **Claude 訂閱**（Pro 或 Max）—— 分析由 Claude 產生，走你的訂閱額度，不額外收費
3. 一支 **Telegram** —— 用來收報告
4. 約 30 分鐘

---

## 步驟 1：複製這個專案到你自己的 GitHub

1. 在這個專案頁面右上角點 **「Fork」**（複製一份到你自己的帳號）
2. Fork 時**建議把 repository 設成 Private**（你的自選股清單會存在裡面）
3. 完成後你就有一個自己的複本了

## 步驟 2：填入你的自選股

1. 在你複本裡打開 **`config.yaml`**
2. 把 `taiwan_stocks` 底下的範例代號改成你自己的持股（只要填代號，名稱程式會自動查）
3. `crypto` 底下改成你想追蹤的幣（用 CoinGecko 的 id，例如 bitcoin、ethereum）
4. 存檔（GitHub 網頁上直接編輯就能存）

## 步驟 3：產生 Claude 訂閱用的金鑰

在你自己的電腦終端機執行：

```bash
npm install -g @anthropic-ai/claude-code
claude setup-token
```

會開瀏覽器要你登入，完成後印出一串 token，**複製起來**（下一步用）。

## 步驟 4：建立 Telegram bot

1. Telegram 搜尋 **@BotFather**，傳 `/newbot`，照指示命名，拿到 **bot token**
2. 跟你的新 bot 傳一句話（隨便什麼都行，讓它知道你是誰）
3. 拿你的 chat id：把 bot token 填進本專案的 `scripts/get_telegram_chatid.py` 說明照做，
   或直接瀏覽器開 `https://api.telegram.org/bot<你的BotToken>/getUpdates`，找到 `"chat":{"id":數字}`

## 步驟 5：把金鑰設進 GitHub Secrets

你複本頁面 → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**，
新增這三個：

| Name | Value |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | 步驟 3 的 token |
| `TELEGRAM_BOT_TOKEN` | 步驟 4 的 bot token |
| `TELEGRAM_CHAT_ID` | 步驟 4 的 chat id |

（選配）再加一個 `COINGECKO_API_KEY`（coingecko.com 免費 Demo key），可降低幣價被限速。

> ⚠️ **千萬不要設 `ANTHROPIC_API_KEY`。** 設了會變成扣 API 帳單而不是你的訂閱額度。

## 步驟 6：開啟排程並測試

1. 你複本頁面 → **Actions** 分頁 → 若看到「Enable」按鈕就按下去啟用
2. 左側點「每日財經晨報」→ 右邊 **Run workflow** → 綠色按鈕
3. 約 20–25 分鐘後，你的 Telegram 應該會收到報告 🎉

## 步驟 7（強烈建議）：設定外部鬧鐘確保準時

GitHub 的免費排程器**不保證準時、甚至常常直接跳過**。要每天穩定收到，設一個免費外部鬧鐘：
詳見 [DEPLOY.md](DEPLOY.md) 的「外部鬧鐘」章節（用 cron-job.org 定時呼叫 GitHub API）。

---

## 之後的日常

- 每天早上自動收報告，什麼都不用做
- 想手動補跑：`bash status.sh -r`
- 想看執行狀態：`bash status.sh`
- 想換模型（Opus↔Sonnet）、改時間：見 `.github/workflows/daily-report.yml` 內的註解

## 常見問題

**Q：手機打開報告圖表空白？**
報告已改為靜態圖片（PNG），任何閱讀器都能顯示。若仍異常，用 Safari/Chrome 開啟。

**Q：某天沒收到報告？**
多半是 GitHub 排程被跳過（見步驟 7）或當天 Claude 額度用罄。跑 `bash status.sh -f` 看錯誤。

**Q：可以只看台股、不看幣嗎？**
把 `config.yaml` 的 `crypto` 清單清空即可（反之亦然）。
