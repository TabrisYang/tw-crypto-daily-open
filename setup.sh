#!/usr/bin/env bash
#
#  一鍵部署 — 每日財經晨報
#
#  用法：在 Terminal 裡執行
#      cd ~/Desktop/ClaudeCowork_財經助手測試/tw-crypto-daily
#      bash setup.sh
#
#  這支腳本會幫你做掉所有能自動化的部分。
#  只有三件事需要你親自動手（涉及你的帳號憑證，我不該經手）：
#      1. claude setup-token  → 瀏覽器登入 Claude
#      2. @BotFather          → 申請 Telegram bot
#      3. 貼 3 個 Secret 到 GitHub
#  腳本會在該停的地方停下來，一步步告訴你怎麼做。
#
set -uo pipefail

BOLD=$'\033[1m'; DIM=$'\033[2m'; GRN=$'\033[32m'; YLW=$'\033[33m'
RED=$'\033[31m'; CYN=$'\033[36m'; RST=$'\033[0m'

say()  { printf "\n${BOLD}${CYN}▸ %s${RST}\n" "$*"; }
ok()   { printf "  ${GRN}✓${RST} %s\n" "$*"; }
warn() { printf "  ${YLW}⚠${RST} %s\n" "$*"; }
die()  { printf "\n  ${RED}✗ %s${RST}\n\n" "$*"; exit 1; }
pause(){ printf "\n${DIM}  —— 做完上面的動作後，按 Enter 繼續 ——${RST}"; read -r _; }

cd "$(dirname "$0")" || die "找不到專案資料夾"

cat <<'BANNER'

  ┌────────────────────────────────────────────┐
  │   每日財經晨報 · 一鍵部署                  │
  │   台股 9 檔 × 加密貨幣 5 種                │
  └────────────────────────────────────────────┘

BANNER

# ─────────────────────────────────────────────
say "步驟 0／6　檢查環境"

command -v git    >/dev/null || die "找不到 git。在 Terminal 執行 xcode-select --install 安裝。"
ok "git $(git --version | awk '{print $3}')"

command -v python3 >/dev/null || die "找不到 python3。請到 python.org 下載安裝。"
ok "python3 $(python3 --version | awk '{print $2}')"

command -v node   >/dev/null || die "找不到 node。請到 nodejs.org 下載 LTS 版安裝。"
ok "node $(node --version)"

HAS_GH=0
if command -v gh >/dev/null; then HAS_GH=1; ok "gh $(gh --version | head -1 | awk '{print $3}')（可自動建 repo）"
else warn "沒有 gh（GitHub CLI）。等一下要手動開 repo。"
     printf "    ${DIM}想省事的話可先安裝：brew install gh${RST}\n"
fi

# ─────────────────────────────────────────────
say "步驟 1／6　安裝 Python 套件"
python3 -m pip install -q --upgrade pip >/dev/null 2>&1
if python3 -m pip install -q -r requirements.txt; then ok "套件安裝完成"
else die "套件安裝失敗。試試看 python3 -m pip install -r requirements.txt 看完整錯誤。"; fi

# ─────────────────────────────────────────────
say "步驟 2／6　Claude 訂閱 token"
printf "  這一步讓 GitHub 的雲端機器用${BOLD}你的訂閱額度${RST}跑 Claude，不用另開 API 帳單。\n\n"

if ! command -v claude >/dev/null; then
  printf "  安裝 Claude Code…\n"
  npm install -g @anthropic-ai/claude-code >/dev/null 2>&1 || die "安裝失敗，請手動執行：npm install -g @anthropic-ai/claude-code"
  ok "Claude Code 已安裝"
fi

printf "\n  ${BOLD}接下來會開瀏覽器要你登入 Claude 帳號。${RST}\n"
printf "  登入完成後，終端機會印出一長串 token —— ${BOLD}${YLW}把它複製起來，等一下要用${RST}。\n"
pause

claude setup-token || warn "setup-token 沒有正常結束。如果你已經拿到 token 就繼續，否則稍後手動再跑一次。"

printf "\n  ${BOLD}${YLW}※ token 複製好了嗎？關掉視窗就看不到了。${RST}\n"
pause

# ─────────────────────────────────────────────
say "步驟 3／6　Telegram bot"
cat <<'TG'
  在手機或電腦的 Telegram 裡：

    1. 搜尋  @BotFather  並開始對話
    2. 傳送  /newbot
    3. 幫 bot 取個名字（隨便，例如 我的財經晨報）
    4. 再取一個帳號名（必須以 bot 結尾，例如 tony_finance_bot）
    5. BotFather 會回你一串 token，長得像：
           123456789:AAG7xY...

    6. 接著點開你剛建好的 bot，按 START，隨便傳一則「hi」
       （不做這步的話，Telegram 不會讓我們查到你的 chat id）
TG
pause

printf "  把 BotFather 給你的 token 貼在這裡（貼上後按 Enter）：\n  > "
read -r TG_TOKEN
[ -n "${TG_TOKEN:-}" ] || die "沒有輸入 token。重跑一次 bash setup.sh 即可。"

printf "\n"
if python3 scripts/get_telegram_chatid.py "$TG_TOKEN"; then
  ok "Telegram 測試訊息已送出，去手機看看收到了沒"
else
  die "Telegram 設定失敗。確認 token 正確、而且你已經對 bot 傳過訊息。"
fi

printf "\n  把上面顯示的 ${BOLD}CHAT_ID${RST} 貼在這裡（貼上後按 Enter）：\n  > "
read -r TG_CHAT
[ -n "${TG_CHAT:-}" ] || die "沒有輸入 CHAT_ID。"

# ─────────────────────────────────────────────
say "步驟 4／6　建立 GitHub repo 並上傳"

if [ ! -d .git ]; then
  git init -q
  git branch -M main
fi

# 裝上防呆 hook：commit 前自動掃描，擋下不小心貼進程式碼的 token
chmod +x .githooks/pre-commit 2>/dev/null || true
git config core.hooksPath .githooks
ok "已安裝 pre-commit 防呆 hook（會擋下含 token 的 commit）"

git add -A
if git diff --cached --quiet; then
  ok "沒有新變更需要 commit（之前已經 commit 過）"
else
  # 不要吞掉錯誤 —— commit 失敗（例如被 pre-commit hook 擋下）卻繼續往下跑，
  # 會在 push 時噴出「src refspec main does not match any」這種看不懂的訊息。
  if ! git commit -m "每日財經晨報系統"; then
    die "commit 失敗（訊息在上面）。
    如果是 pre-commit hook 擋下來的，代表有檔案含有疑似 token 的內容 —— 先處理它。
    確定是誤判的話，可以用：git commit --no-verify -m \"每日財經晨報系統\""
  fi
  ok "本機 commit 完成"
fi

# 確認真的有 commit 存在，否則 push 一定失敗
git rev-parse --verify HEAD >/dev/null 2>&1 \
  || die "目前沒有任何 commit，無法 push。請把上面的錯誤處理掉再重跑 bash setup.sh"

REPO_URL=""
if [ "$HAS_GH" -eq 1 ]; then
  if ! gh auth status >/dev/null 2>&1; then
    printf "\n  需要先登入 GitHub（會開瀏覽器）…\n"
    gh auth login || die "GitHub 登入失敗"
  fi
  if gh repo view tw-crypto-daily >/dev/null 2>&1; then
    warn "repo tw-crypto-daily 已存在，直接沿用"
    git remote add origin "$(gh repo view tw-crypto-daily --json sshUrl -q .sshUrl)" 2>/dev/null || true
  else
    printf "  建立 private repo…\n"
    gh repo create tw-crypto-daily --private --source=. --remote=origin || die "建立 repo 失敗"
  fi
  git push -u origin main || die "push 失敗"
  REPO_URL="$(gh repo view --json url -q .url)"
  ok "已上傳到 $REPO_URL"

  # ── 用 gh 直接寫入 Secrets，你不用手動貼 ──
  printf "\n  寫入 GitHub Secrets…\n"
  printf "%s" "$TG_TOKEN" | gh secret set TELEGRAM_BOT_TOKEN  && ok "TELEGRAM_BOT_TOKEN"
  printf "%s" "$TG_CHAT"  | gh secret set TELEGRAM_CHAT_ID    && ok "TELEGRAM_CHAT_ID"

  printf "\n  ${BOLD}最後一個：把步驟 2 的 Claude token 貼上（貼完按 Enter）：${RST}\n  > "
  read -r CC_TOKEN
  if [ -n "${CC_TOKEN:-}" ]; then
    printf "%s" "$CC_TOKEN" | gh secret set CLAUDE_CODE_OAUTH_TOKEN && ok "CLAUDE_CODE_OAUTH_TOKEN"
  else
    warn "沒貼 token —— 等一下要自己去 GitHub 網頁補上，否則 Claude 分析那步會失敗"
  fi
else
  cat <<'MANUAL'

  沒有 gh，請手動完成：

    1. 到 https://github.com/new
    2. Repository name 填：tw-crypto-daily
    3. 選 ★ Private ★（裡面有你的自選股清單）
    4. 不要勾 Add README / .gitignore / license
    5. 按 Create repository
MANUAL
  pause
  printf "  把 repo 網址貼在這裡（像 https://github.com/你的帳號/tw-crypto-daily）：\n  > "
  read -r REPO_URL
  [ -n "${REPO_URL:-}" ] || die "沒有輸入網址"
  git remote add origin "${REPO_URL}.git" 2>/dev/null || git remote set-url origin "${REPO_URL}.git"
  git push -u origin main || die "push 失敗（第一次可能要在瀏覽器授權）"
  ok "已上傳"

  cat <<MANUAL2

  接著手動設定 Secrets：
    到 ${REPO_URL}/settings/secrets/actions
    按 New repository secret，依序新增這三個：

      名稱                        值
      ─────────────────────────  ──────────────────────────
      TELEGRAM_BOT_TOKEN          ${TG_TOKEN}
      TELEGRAM_CHAT_ID            ${TG_CHAT}
      CLAUDE_CODE_OAUTH_TOKEN     （步驟 2 那串）

  ⚠ 千萬不要新增 ANTHROPIC_API_KEY —— 會蓋過訂閱、變成扣 API 帳單。
MANUAL2
  pause
fi

# ─────────────────────────────────────────────
say "步驟 4b／6　開啟 GitHub 的金鑰掃描（第二道保險）"
if [ "$HAS_GH" -eq 1 ] && [ -n "$REPO_URL" ]; then
  REPO_SLUG="$(gh repo view --json nameWithOwner -q .nameWithOwner 2>/dev/null || echo '')"
  if [ -n "$REPO_SLUG" ]; then
    gh api -X PATCH "repos/$REPO_SLUG" \
      -f 'security_and_analysis[secret_scanning][status]=enabled' \
      -f 'security_and_analysis[secret_scanning_push_protection][status]=enabled' \
      >/dev/null 2>&1 \
      && ok "Secret scanning + Push protection 已開啟" \
      || warn "自動開啟失敗（免費方案的 private repo 可能不支援）。
    手動開：${REPO_URL}/settings/security_analysis"
  fi
else
  printf "  到 ${BOLD}%s/settings/security_analysis${RST}\n" "${REPO_URL:-你的 repo}"
  printf "  開啟 ${BOLD}Secret scanning${RST} 與 ${BOLD}Push protection${RST}\n"
  printf "  ${DIM}（有金鑰的內容會直接被擋下來，push 不上去）${RST}\n"
fi

# ─────────────────────────────────────────────
say "步驟 5／6　回補歷史本益比（選用，但建議做）"
cat <<'PE'
  這一步讓報告從第一天就能說「本益比 27.6，近 3 年第 84 百分位，偏貴」，
  而不是等三個月才有參考價值。

  上櫃股要逐日抓，會跑 15–25 分鐘。可以去做別的事，跑完再回來。
PE
printf "\n  現在回補嗎？(y/N) > "
read -r DO_PE
if [[ "${DO_PE:-n}" =~ ^[Yy]$ ]]; then
  python3 scripts/backfill_pe.py --years 3 || warn "回補中途出錯，但已存的部分仍可用"
  if [ -f reports/pe_history.json ]; then
    git add reports/pe_history.json
    git commit -qm "回補 3 年歷史本益比" && git push -q origin main && ok "歷史本益比已上傳"
  fi
else
  warn "跳過。之後想補的話執行：python3 scripts/backfill_pe.py --years 3"
fi

# ─────────────────────────────────────────────
say "步驟 6／6　完成"
cat <<DONE

  ${GRN}${BOLD}部署完成。${RST}

  現在去這裡手動跑第一次，驗證整條路都通：

     ${BOLD}${REPO_URL}/actions${RST}

     → 左邊點「每日財經晨報」
     → 右邊點「Run workflow」→ 綠色按鈕

  5–10 分鐘後，Telegram 應該會收到報告。

  之後每天 ${BOLD}早上 07:20（台北時間）${RST} 自動執行，不用管它，電腦關機也照跑。

  ${DIM}要改自選股：編輯 config.yaml → git add . && git commit -m "調整" && git push
  要改分析口味：編輯 prompts/analysis.md（純中文，你自己改得動）
  第一次跑很可能會紅字，把 log 貼給 Claude 就好。${RST}

DONE
