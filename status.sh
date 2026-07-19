#!/usr/bin/env bash
#
#  查看晨報系統狀態 —— 你只要記這一個指令
#
#      cd ~/Desktop/ClaudeCowork_財經助手測試/tw-crypto-daily && bash status.sh
#
#  沒帶參數 = 看最近 5 次執行結果
#  加 -f    = 如果最新一次失敗了，直接印出錯誤 log
#  加 -w    = 即時盯著目前正在跑的那次
#  加 -r    = 手動觸發一次（不用等明天早上）
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1

BOLD=$'\033[1m'; DIM=$'\033[2m'; GRN=$'\033[32m'; RED=$'\033[31m'
YLW=$'\033[33m'; CYN=$'\033[36m'; RST=$'\033[0m'

command -v gh >/dev/null || { echo "找不到 gh，請先 brew install gh"; exit 1; }

latest_id() { gh run list --limit 1 --json databaseId -q '.[0].databaseId' 2>/dev/null; }

case "${1:-}" in
  -r|--run)
    printf "\n${CYN}${BOLD}▸ 手動觸發一次${RST}\n"
    gh workflow run daily-report.yml -f force=true && echo "  ✓ 已送出（強制重跑模式），約 30 秒後開始跑"
    printf "\n  想盯著看：${BOLD}bash status.sh -w${RST}\n\n"
    exit 0 ;;

  -w|--watch)
    printf "\n${CYN}${BOLD}▸ 即時追蹤（Ctrl+C 可隨時離開，不影響雲端執行）${RST}\n\n"
    ID=$(latest_id)
    [ -n "$ID" ] && gh run watch "$ID" || echo "  找不到執行紀錄"
    exit 0 ;;

  -f|--fail)
    ID=$(latest_id)
    printf "\n${RED}${BOLD}▸ 最新一次的失敗 log${RST}\n\n"
    gh run view "$ID" --log-failed | tail -50
    printf "\n${DIM}  把上面的內容貼給 Claude，它會幫你修。${RST}\n\n"
    exit 0 ;;

  -h|--help)
    sed -n '2,12p' "$0" | sed 's/^#//'
    exit 0 ;;
esac

# ── 預設：狀態總覽 ──────────────────────────────
printf "\n${BOLD}${CYN}  每日財經晨報 · 系統狀態${RST}\n"
printf "${DIM}  ────────────────────────────────────────────${RST}\n\n"

printf "${BOLD}最近 5 次執行${RST}\n"
gh run list --limit 5 --json status,conclusion,createdAt,displayTitle \
  -q '.[] | "  \(if .conclusion=="success" then "✅" elif .conclusion=="failure" then "❌" elif .status=="in_progress" then "⏳" else "⏸" end)  \(.createdAt[0:16] | sub("T";" "))  \(.displayTitle)"' \
  2>/dev/null || echo "  （查不到，可能還沒跑過）"

echo
LAST=$(gh run list --limit 1 --json conclusion,status -q '.[0] | "\(.status)/\(.conclusion)"' 2>/dev/null)
case "$LAST" in
  completed/success)
    printf "${GRN}${BOLD}  ✅ 最新一次成功 —— 報告應該已經在你的 Telegram 裡了${RST}\n" ;;
  completed/failure)
    printf "${RED}${BOLD}  ❌ 最新一次失敗${RST}\n"
    printf "     看錯誤原因：${BOLD}bash status.sh -f${RST}\n" ;;
  in_progress/*)
    printf "${YLW}${BOLD}  ⏳ 正在執行中（雲端跑，你可以關電腦）${RST}\n"
    printf "     盯著看：${BOLD}bash status.sh -w${RST}\n" ;;
esac

# ── 命中率 ────────────────────────────────────
if [ -f reports/scorecard.json ]; then
  echo
  printf "${BOLD}預測記分卡${RST}\n"
  python3 - <<'PY' 2>/dev/null
import json
try:
    d = json.load(open("reports/scorecard.json"))
except Exception:
    raise SystemExit
if not d.get("n"):
    print("  尚未累積歷史預測（跑幾天後才有）")
else:
    hr = d.get("overall_hit_rate")
    mark = "🟢" if (hr or 0) >= 60 else "🟡" if (hr or 0) >= 50 else "🔴"
    print(f"  {mark} 累計命中率 {hr}%（近10日 {d.get('recent10_hit_rate')}%）"
          f"·{d.get('n')} 筆 / {d.get('days_tracked')} 天")
    if (hr or 100) < 50:
        print("     ⚠️  低於隨機水準 —— 方向判斷暫時別當真，只看數據與事實")
    for w in (d.get("worst") or [])[:2]:
        print(f"     最常看錯：{w['name']} {w['hit_rate']}%（{w['n']} 次）")
PY
fi

# ── 額度 ──────────────────────────────────────
echo
printf "${DIM}  額度查看：https://github.com/settings/billing${RST}\n"
printf "${DIM}  歷史報告：你的 repo 的 reports/ 資料夾${RST}\n"

printf "\n${BOLD}其他指令${RST}\n"
printf "  ${BOLD}bash status.sh -w${RST}   即時盯著目前這次\n"
printf "  ${BOLD}bash status.sh -f${RST}   看失敗的錯誤訊息\n"
printf "  ${BOLD}bash status.sh -r${RST}   手動觸發一次（不等明早）\n\n"
