#!/usr/bin/env python3
"""
週報 —— 每週日隨晨報一起推送，回顧整週表現。
純程式彙總（不呼叫 Claude、不耗訂閱額度）：
  - 本週已批改預測的命中率（與累計對照）
  - 區間預測命中率
  - 本週最準/最不準的標的、最大單日誤判
  - 本週資料來源健康度（幾天有缺漏）
"""
import os
import sys
import glob
import json
from datetime import datetime, timedelta, timezone

import requests

TPE = timezone(timedelta(hours=8))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RDIR = os.path.join(ROOT, "reports")
PDIR = os.path.join(RDIR, "predictions")


def load(p, d=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return d


def esc(s):
    return (str(s if s is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def rate(items):
    return round(sum(1 for i in items if i.get("correct")) / len(items) * 100, 1) if items else None


def main():
    now = datetime.now(TPE)
    week_ago = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    today = now.strftime("%Y-%m-%d")

    graded = []
    for fp in sorted(glob.glob(os.path.join(PDIR, "*.json"))):
        p = load(fp, {})
        if not isinstance(p, dict) or not (week_ago <= str(p.get("date", "")) < today):
            continue
        graded += [dict(i, pred_date=p.get("date")) for i in (p.get("items") or [])
                   if isinstance(i, dict) and i.get("correct") is not None]

    sc = load(os.path.join(RDIR, "scorecard.json"), {}) or {}

    P = [f"<b>📒 一週回顧 · {week_ago} → {today}</b>"]

    if not graded:
        P.append("本週尚無已批改的預測（系統剛啟用或假期較多），下週開始會有完整回顧。")
    else:
        tw = [i for i in graded if i.get("kind") == "tw"]
        cr = [i for i in graded if i.get("kind") == "crypto"]
        pctf = lambda v: "—" if v is None else f"{v}%"
        P.append(f"\n<b>方向命中率</b>：本週 <b>{pctf(rate(graded))}</b>（{len(graded)} 筆）"
                 f"｜台股 {pctf(rate(tw))}｜幣 {pctf(rate(cr))}"
                 f"｜累計 {pctf(sc.get('overall_hit_rate'))}")

        rng = [i for i in graded if isinstance(i.get("range_hit"), bool)]
        if rng:
            hitr = round(sum(1 for i in rng if i["range_hit"]) / len(rng) * 100, 1)
            P.append(f"<b>區間命中率</b>：本週 {hitr}%（{len(rng)} 筆）")

        # 各標的表現
        by = {}
        for i in graded:
            b = by.setdefault(i.get("name") or i.get("id"), {"n": 0, "hit": 0})
            b["n"] += 1
            b["hit"] += 1 if i["correct"] else 0
        ranked = sorted(by.items(), key=lambda x: x[1]["hit"] / x[1]["n"])
        if ranked:
            w_name, w = ranked[0]
            b_name, b = ranked[-1]
            P.append(f"\n✅ 最準：<b>{esc(b_name)}</b> {b['hit']}/{b['n']}")
            P.append(f"❌ 最不準：<b>{esc(w_name)}</b> {w['hit']}/{w['n']}")

        # 最大單筆誤判（方向錯且波動最大）
        misses = [i for i in graded if not i["correct"] and isinstance(i.get("chg_pct"), (int, float))]
        if misses:
            worst = max(misses, key=lambda i: abs(i["chg_pct"]))
            P.append(f"💥 最大誤判：{esc(worst.get('name'))} 判「{esc(worst.get('signal'))}」"
                     f"實際 {worst['chg_pct']:+.2f}%（{esc(worst.get('pred_date'))}）")

        ba = (sc.get("baselines") or {}).get("all") or {}
        if ba.get("always_long") is not None:
            P.append(f"\n<i>基準對照（累計）：全押多 {ba['always_long']}% / "
                     f"全押空 {ba['always_short']}% / 本報告 {sc.get('overall_hit_rate', '—')}%</i>")

    # 資料健康度：掃本週 data.json 的失敗紀錄（只有當天的可看，簡化為今天）
    data = load(os.path.join(RDIR, "data.json"), {}) or {}
    dead = [k for k, v in (data.get("provenance") or {}).items()
            if v == "全部來源失敗" and not k.startswith("social_")]
    if dead:
        P.append(f"\n⚠️ 今日資料缺漏：{esc('、'.join(dead))}")

    P.append("\n<i>週報由程式自動彙總（不耗 Claude 額度），僅供參考，不構成投資建議。</i>")
    msg = "\n".join(P)[:4000]

    with open(os.path.join(RDIR, "weekly.txt"), "w", encoding="utf-8") as f:
        f.write(msg)

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if token and chat:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": msg, "parse_mode": "HTML",
                                "disable_web_page_preview": True}, timeout=30)
        print("✓ 週報已推送" if r.ok else f"✗ 週報推送失敗：{r.status_code} {r.text[:200]}",
              file=sys.stderr if not r.ok else sys.stdout)
    else:
        print("（無 Telegram 設定，週報僅寫入 reports/weekly.txt）")


if __name__ == "__main__":
    main()
