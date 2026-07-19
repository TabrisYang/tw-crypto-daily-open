# 台股 × 加密貨幣 每日晨報（開源模板）

每天**台北時間早上**自動抓資料、由 AI（Claude）產生分析，把一份含圖表的報告推到你的 Telegram。
**跑在 GitHub 雲端，你的電腦關機也照跑。** 分析走你的 **Claude Pro/Max 訂閱額度**，不需要 API credits。

> ⚠️ **這是資訊整理工具，不是投資建議。** 所有判斷與預測由 AI 自動產生、可能有誤，
> 投資決策與風險請自行承擔。詳見 **[DISCLAIMER.md](DISCLAIMER.md)**。

## 👉 第一次使用？請看 **[GETTING_STARTED.md](GETTING_STARTED.md)**（給零程式基礎的一步步指南）

功能：台股/加密雙市場分析、技術面＋籌碼面＋估值＋基本面、三大法人、台指期未平倉、
社群輿論、跨市場總經、預測記分卡（自我追蹤命中率並修正）、每週回顧。
報告為零腳本靜態 HTML（手機任何閱讀器都能顯示圖表）。

---

以下為進階設定細節（新手請先看上面的 GETTING_STARTED.md）：

> GitHub Actions 的排程在尖峰時段可能延遲 5–20 分鐘（平台限制），
> 偶爾會晚到 09:00 前後，屬正常現象。

**建議加設一個選配 Secret：`COINGECKO_API_KEY`**（CoinGecko 免費 Demo key，
coingecko.com → 註冊 → Developers Dashboard 取得）。不設也能跑，
設了可大幅降低幣價資料被限速（429）的機率。

## 快速開始

```bash
bash setup.sh
```

一行搞定。詳見 **[DEPLOY.md](DEPLOY.md)**。

---

## 一次性設定（約 15 分鐘）

### 1. 建 repo 並上傳

```bash
cd tw-crypto-daily
git init && git add -A && git commit -m "init"
gh repo create tw-crypto-daily --private --source=. --push
# 沒有 gh 指令的話：先在 github.com 開一個 private repo，再 git remote add origin ... && git push -u origin main
```

> **一定要設 private。** 報告會 commit 回 repo，裡面是你的自選股清單。

### 2. 產生 Claude 訂閱用的 OAuth token

在你自己的電腦上：

```bash
npm install -g @anthropic-ai/claude-code
claude setup-token
```

會開瀏覽器要你登入，完成後印出一串 token。**複製起來。**

### 3. 產生 Gmail 應用程式密碼

Gmail 不能用一般密碼登入 SMTP，要用 App Password：

1. Google 帳號 → 安全性 → 開啟**兩步驟驗證**（必要前提）
2. 前往 <https://myaccount.google.com/apppasswords>
3. 建立一組，名稱隨意（例如 `daily-report`）
4. 複製那 16 碼密碼

### 4. 設定 GitHub Secrets

Repo → Settings → Secrets and variables → Actions → New repository secret，新增三個：

| Name | Value |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | 步驟 2 拿到的 token |
| `GMAIL_USER` | 你的 Gmail 地址 |
| `GMAIL_APP_PASSWORD` | 步驟 3 的 16 碼密碼 |

> ⚠️ **千萬不要另外設 `ANTHROPIC_API_KEY`。** 兩者同時存在時 API key 優先，會變成扣 API 帳單而不是你的訂閱額度。

### 5. 手動跑一次驗證

Repo → Actions → 「每日財經晨報」 → **Run workflow**。
約 5–8 分鐘後信箱應該會收到報告。第一次跑失敗很正常，看 log 哪一步紅了：

- **抓取市場資料** 紅 → 某個資料源改版，看錯誤訊息
- **Claude 分析** 紅 → token 沒設好或過期
- **寄出晨報** 紅 → Gmail App Password 錯了

---

## 日常使用：改自選股

只要編輯 `config.yaml`，push 上去就生效：

```yaml
taiwan_stocks:
  - code: "2330"
    name: "台積電"
  - code: "6488"       # 加一檔
    name: "環球晶"

crypto:
  - bitcoin
  - ethereum
  - solana             # 加一個幣（用 CoinGecko 的 id）
```

```bash
git add config.yaml && git commit -m "調整自選" && git push
```

幣種 id 去 <https://www.coingecko.com> 找，網址列 `/coins/solana` 的 `solana` 就是 id。

---

## 報告內容

**六個面向，每個結論都要指向具體數字或新聞**（這是寫在 prompt 裡的鐵律）：

| 面向 | 內容 |
|---|---|
| 籌碼面 | 三大法人買賣超、個股法人買賣超、融資融券餘額 |
| 資金面 | 台指期三大法人未平倉淨口數、加密總市值與 BTC 主導率、成交量 |
| 技術面 | MA5/20/60、RSI14、乖離、量能比、相對強弱（Claude 自己算） |
| 基本面 | 本益比、股價淨值比、殖利率 |
| 總經面 | 美債殖利率、美元指數、VIX、黃金、原油 |
| 跨市場 | 費半/納斯達克 → 台股、美元與利率 → 幣圈的傳導鏈 |
| 新聞面 | Claude 每天用 WebSearch 搜當日新聞並標註來源連結 |

---

## 資料來源與備援

**每一類資料都有 2–3 個來源，主來源掛掉自動切備援，不會整份報告開天窗。**

| 資料 | 主來源 | 備援 1 | 備援 2 |
|---|---|---|---|
| 上市個股日K | 證交所 TWSE | Yahoo Finance (.TW) | — |
| 上櫃個股日K | 櫃買中心 TPEx | TPEx 舊版 API | Yahoo Finance (.TWO) |
| 加權指數 | 證交所 | Yahoo Finance (^TWII) | — |
| 股票名稱/市場別 | TWSE+TPEx OpenAPI | 證交所 ISIN 總表 | — |
| 歷史本益比 | TWSE BWIBBU / TPEx | — | — |
| 市場寬度（漲跌家數） | TWSE 全市場 OpenAPI | — | — |
| 三大法人 | 證交所 BFI82U | — | — |
| 個股法人買賣超 | TWSE T86（上市）/ TPEx（上櫃） | — | — |
| 台指期未平倉 | 期交所 TAIFEX | — | — |
| 幣價行情 | CoinGecko | CoinCap | Binance |
| 幣價日線 | CoinGecko | Binance | CoinCap |
| 幣價 4H K 線 | Binance | CoinGecko | — |
| 資金費率/未平倉/多空比 | Binance 永續合約 | — | — |
| 穩定幣市值 | CoinGecko | — | — |
| 恐懼貪婪指數 | Alternative.me | — | — |
| 總經指標 | Yahoo Finance | Stooq | — |

沒有備援的項目（期交所、三大法人、恐懼貪婪）掛掉時，報告照出，該面向會標「資料缺漏」，
Claude 會據此降低相關結論的信心度——**不會用猜的填補**。

報告最下方有「資料來源稽核」區塊，展開就能看到**今天每一項資料實際是誰給的**。
看到「(備援)」表示主來源當天有問題但已被接住；看到「全部來源失敗」就要留意該面向的分析。

### 一次性回補：歷史本益比

「本益比 24 倍」是貴還是便宜？沒有歷史脈絡就沒有意義。**跑一次這個，之後每天自動累加：**

```bash
python scripts/backfill_pe.py            # 回補 3 年
python scripts/backfill_pe.py --years 5  # 回補 5 年
```

上市股很快；上櫃股因為官方只提供「每日全市場」檔案，得逐日抓，**3 年約 15–25 分鐘**。
跑完會產生 `reports/pe_history.json`，**記得 commit 進 repo**，之後就不用再跑。

報告裡會顯示「本益比 27.6（近 3 年第 84 百分位，偏貴）」+ 視覺化條狀圖。

> **為什麼不爬 Goodinfo / Wantgoo / HiStock？**
> 這幾個站的使用條款明文禁止自動化擷取，反爬蟲也會封 IP。
> 證交所（BWIBBU）與櫃買中心官方就有這份資料——免費、合法、穩定，沒有理由去撞牆。

### 資料的「即時性」到哪裡

| 資料 | 最新到什麼時候 |
|---|---|
| 台股價格、法人、融資券 | **最近一個交易日收盤**（報告 07:20 跑，台股 09:00 才開盤，所以早報必然是「昨日收盤 + 今日預判」；週一的報告是上週五收盤） |
| 加密貨幣現價 | **執行當下的即時價** |
| 加密貨幣 K 線 | 日線 90 天 + **4 小時 K 線近 7 天**（42 根） |
| 幣圈衍生品 | 執行當下的資金費率、未平倉、多空比 |

**4H K 線是刻意加的**：台股有收盤，幣圈沒有。你睡覺的 12 小時裡市場照跑，日線完全看不出來。
報告會把隔夜拆成**亞洲盤 / 歐洲盤 / 美國盤**——如果大漲全發生在亞洲盤而美國盤在賣，這是警訊。

### 股票名稱與市場別是自動查的

你在 `config.yaml` 只要填代號。程式每天開跑時會去證交所和櫃買中心的清單比對，
自動查出正式名稱和市場別（上市/上櫃），報告全程顯示「**名稱(代號)**」。
所以你加代號時不用管它是上市還是上櫃，也不怕哪天它轉板。

輸出：

- **信件內文** — TL;DR、台股與幣圈分析、跨市場傳導、今天要盯的事
- **附件 HTML** — 7 張互動圖表（指數均線、三大法人、期貨未平倉、自選股相對強弱、幣價正規化、恐懼貪婪、跨市場），手機電腦都能開
- **repo 存檔** — 每天的報告都 commit 進 `reports/`，之後可以回頭驗證預測準不準

先看 `docs/sample_report.html`（用假資料產的），長什麼樣一目了然。

---

## 需要知道的限制

- **排程時間會飄。** GitHub 的 cron 在尖峰時段常延遲 5–20 分鐘。所以我排 07:20 台北時間，留緩衝給 08:00。
- **OAuth token 會過期，目前不會自動更新。** 哪天信沒來，多半是這個 —— 重跑一次 `claude setup-token` 更新 Secret 即可。
- **訂閱額度是共用的。** 這份報告每天會吃掉一些，跟你在 Claude 桌面版用的是同一個池子。用量不大，但你如果那天狂用 Claude Code，可能會撞到上限。
- **免費資料源會壞。** 這就是做備援的原因。單一來源掛掉會自動切換，報告頂端顯示黃色警告；全部掛掉才會標「資料缺漏」。
- **這是分析，不是明牌。** prompt 明確禁止 Claude 給買賣建議，它只提供依據和情境機率。準確度請自己用 `reports/` 的歷史存檔驗證。

---

## GitHub Actions 的額度與限制

免費方案（private repo）：

**餘額在哪看**：GitHub → 右上頭像 → Settings → **Billing and licenses** → **Usage**。
可以設用量警示（到 75% 寄信通知）。

| 項目 | 免費額度 |
|---|---|
| Linux 執行時間 | **2,000 分鐘 / 月** |
| 儲存空間（artifacts） | 500 MB |
| 單一 job 最長 | 6 小時 |
| 排程觸發最短間隔 | 5 分鐘 |

**這份報告每天約用 6–10 分鐘 → 一個月約 200–300 分鐘，只佔免費額度的 10–15%。**
所以你還有很大的空間放別的自動化任務。

要注意的幾點：

- **Windows 算 2 倍、macOS 算 10 倍。** 一定要用 `ubuntu-latest`（本專案已經是）。
- **超額會停跑，不會自動扣錢**（除非你自己設了付費上限）。超額後 Linux 每分鐘約 $0.006。
- **排程會延遲。** GitHub 的 cron 在整點尖峰常延遲 5–20 分鐘，極端狀況甚至跳過。所以我排 07:20 給 08:00 留緩衝。
- **60 天沒有 commit 活動，排程會自動停用。** 但這個 workflow 每天都會 commit 報告回 repo，所以不會發生。
- **public repo 完全免費無上限**，但你的自選股會公開——不建議。
- 秘密資訊一律走 Secrets，**不要寫進程式碼**（會被 GitHub 掃描並封鎖 push）。

---

## 想改分析的口味

編輯 `prompts/analysis.md`。想要更保守、更激進、更著重某個面向、加入新的指標，直接改文字就好。
想改報告長相（顏色、圖表種類），改 `scripts/render_report.py`。
