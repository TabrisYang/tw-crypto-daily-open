# 部署 — 跑一行指令就好

打開「終端機」(Terminal)，複製貼上這兩行：

```bash
cd ~/Desktop/ClaudeCowork_財經助手測試/tw-crypto-daily
bash setup.sh
```

腳本會自動處理：安裝套件、建 GitHub private repo、上傳程式碼、寫入 Secrets、回補歷史本益比。

**中途會停三次，等你動手**（這三件都涉及你的帳號憑證，我不該經手）：

| 停在哪 | 你要做什麼 | 花多久 |
|---|---|---|
| 步驟 2 | 瀏覽器登入 Claude → **複製 token** | 1 分鐘 |
| 步驟 3 | Telegram 找 `@BotFather` → `/newbot` → 複製 token | 2 分鐘 |
| 步驟 4 | 貼上這兩個 token | 30 秒 |

其餘全自動。**不需要 Gmail 密碼，不需要任何密碼。**

---

## 沒有 Telegram？

先裝一個（免費）：<https://telegram.org/>。用手機號碼註冊，30 秒。

它比 Email 適合這件事——推播即時、不會被歸到垃圾郵件、報告檔案可以直接在手機上點開看圖表。

---

## 跑完之後

腳本最後會給你一個網址，去那裡手動跑第一次：

**Actions** → 左邊「每日財經晨報」 → 右邊 **Run workflow** → 綠色按鈕

5–10 分鐘後，Telegram 應該會收到兩則訊息：**摘要**（滑一眼掌握重點）+ **完整 HTML 報告**（點開看互動圖表）。

之後每天 **早上 07:20（台北時間）** 自動執行。你的電腦關機也照跑。

---

## 第一次跑紅字了？

**很正常。** 真實 API 的回傳格式我在沙箱裡驗證不了。看是哪一步紅：

| 失敗的步驟 | 多半是什麼 |
|---|---|
| 抓取市場資料 | 資料源改版。備援應該接得住——全紅的話把 log 貼給 Claude |
| Claude 分析 | `CLAUDE_CODE_OAUTH_TOKEN` 沒設好，或 token 過期 |
| 推送晨報到 Telegram | `TELEGRAM_CHAT_ID` 錯了，或你還沒對 bot 按過 START |
| 保存報告與預測紀錄 | repo 權限，確認 workflow 有 `permissions: contents: write` |

把整段 log 貼給 Claude，會幫你修。

---

## 日常操作

**改自選股/幣種**

```bash
cd ~/Desktop/ClaudeCowork_財經助手測試/tw-crypto-daily
# 編輯 config.yaml
git add config.yaml && git commit -m "調整自選" && git push
```

新增台股記得補它的歷史 PE：`python3 scripts/backfill_pe.py --years 3`

**改分析口味**：編輯 `prompts/analysis.md`。純中文寫的，你自己改得動——想更保守、更激進、加指標、砍段落，改文字就好。

**看命中率**：每天推播最上方就有。或看 `reports/scorecard.json`。

**看歷史報告**：GitHub repo 的 `reports/` 資料夾，每天一份存檔。

---

## 要知道的事

- **前兩週的命中率是雜訊**，別當真。約兩週後才有統計意義。低於 50% 的話報告會自己跳警告叫你別信 signal。
- **OAuth token 會過期**，目前不會自動更新。哪天推播沒來，先懷疑這個 → 重跑 `claude setup-token`，到 GitHub Secrets 更新 `CLAUDE_CODE_OAUTH_TOKEN`。
- **千萬不要加 `ANTHROPIC_API_KEY`** 這個 Secret。它會蓋過訂閱，變成扣 API 帳單。
- **額度查看**：GitHub → Settings → Billing and licenses → Usage。這份報告一個月約 200–300 分鐘，免費額度 2,000 分鐘。
- **這是分析，不是明牌。** prompt 明確禁止 Claude 給買賣建議。它提供依據、風險量級、情境機率、以及攻擊自己結論的紅隊分析。決策是你的。
