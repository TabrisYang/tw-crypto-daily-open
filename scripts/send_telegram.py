#!/usr/bin/env python3
"""
把晨報推到手機（Telegram）。

送兩則：
  1. 摘要訊息 —— 早上滑一眼就掌握重點（含記分卡、集中度警告、紅隊）
  2. 完整報告 HTML 檔 —— 想看圖表時點開

需要兩個環境變數（GitHub Secrets）：
  TELEGRAM_BOT_TOKEN  跟 @BotFather 申請，形如 123456:ABC-DEF...
  TELEGRAM_CHAT_ID    你的 chat id（跑 scripts/get_telegram_chatid.py 會告訴你）
"""
import os
import sys
import json
from datetime import datetime, timedelta, timezone

import requests

TPE = timezone(timedelta(hours=8))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RDIR = os.path.join(ROOT, "reports")
API = "https://api.telegram.org/bot{token}/{method}"
LIMIT = 4000   # Telegram 單則訊息上限 4096，留點餘裕


def load(name, default=None):
    p = os.path.join(RDIR, name)
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def esc(s):
    """Telegram HTML parse_mode 只允許少數標籤，其餘要跳脫"""
    return (str(s if s is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def d(obj, k):
    v = obj.get(k) if isinstance(obj, dict) else None
    return v if isinstance(v, dict) else {}


def l(obj, k):
    v = obj.get(k) if isinstance(obj, dict) else None
    return v if isinstance(v, list) else []


def arrow(v):
    if not isinstance(v, (int, float)):
        return ""
    return f" {'🔴' if v > 0 else '🟢' if v < 0 else '⚪️'} {v:+.2f}%"


def build_message(an, data, sc):
    today = datetime.now(TPE).strftime("%Y-%m-%d (%a)")
    tw, cr = d(an, "taiwan"), d(an, "crypto")
    con = d(data, "concentration")
    rt = d(an, "red_team")
    regime = d(an, "market_regime")

    P = []
    P.append(f"<b>📈 每日晨報 · {today}</b>")
    if an.get("headline"):
        P.append(f"<b>{esc(an['headline'])}</b>")

    # 記分卡 —— 放最前面，先看看昨天講的準不準
    if sc.get("n"):
        hr = sc.get("overall_hit_rate")
        mark = "✅" if (hr or 0) >= 60 else "⚠️" if (hr or 0) >= 50 else "❌"
        P.append(f"\n{mark} <b>預測記分卡</b>　累計 <b>{hr}%</b>"
                 f"（近10日 {sc.get('recent10_hit_rate')}%・{sc.get('n')} 筆）")
        if (hr or 100) < 50:
            P.append("<i>命中率低於隨機水準——今天的方向判斷請當雜訊看，只採信數據與事實。</i>")
        lr = d(sc, "last_review")
        if lr.get("items"):
            hits = [i for i in l(lr, "items") if i.get("correct")]
            P.append(f"<i>上次（{esc(lr.get('date'))}）命中 {len(hits)}/{len(l(lr, 'items'))}</i>")
    else:
        P.append("\n<i>📊 記分卡：首次執行，尚無歷史預測可比對</i>")

    if regime.get("label"):
        P.append(f"\n<b>市場狀態</b>：{esc(regime['label'])}"
                 f"（信心 {esc(regime.get('confidence'))}）")

    # 重點
    tldr = l(an, "tldr")
    if tldr:
        P.append("\n<b>今日重點</b>")
        P += [f"• {esc(x)}" for x in tldr[:5]]

    # 集中度警告
    if con and an.get("concentration_warning"):
        P.append(f"\n⚠️ <b>集中度</b>　有效分散 <b>{con.get('effective_bets')}</b>"
                 f" / {con.get('n_holdings')} 檔（{con.get('diversification_pct')}%）")
        P.append(esc(an["concentration_warning"])[:400])

    # 台股
    stocks = l(tw, "stocks")
    if stocks:
        P.append("\n<b>🇹🇼 台股</b>")
        if tw.get("breadth"):
            P.append(f"<i>{esc(tw['breadth'])[:180]}</i>")
        for s in stocks:
            if not isinstance(s, dict):
                continue
            sig = s.get("signal", "")
            icon = {"偏多": "▲", "偏空": "▼"}.get(sig, "—")
            price = s.get("price")
            ps = f"{price:,.2f}" if isinstance(price, (int, float)) else "—"
            P.append(f"{icon} <b>{esc(s.get('name'))}({esc(s.get('code'))})</b> "
                     f"{ps}{arrow(s.get('chg_pct'))} · {esc(sig)}")

    # 幣圈
    coins = l(cr, "coins")
    if coins:
        P.append("\n<b>₿ 加密貨幣</b>")
        if cr.get("overnight"):
            P.append(f"<i>隔夜：{esc(cr['overnight'])[:220]}</i>")
        for c in coins:
            if not isinstance(c, dict):
                continue
            sig = c.get("signal", "")
            icon = {"偏多": "▲", "偏空": "▼"}.get(sig, "—")
            price = c.get("price")
            ps = f"${price:,.4f}".rstrip("0").rstrip(".") if isinstance(price, (int, float)) else "—"
            P.append(f"{icon} <b>{esc(c.get('symbol'))}</b> {ps}"
                     f"{arrow(c.get('chg24h'))} · {esc(sig)}")

    # 紅隊 —— 最有價值的一段，一定要推
    if rt.get("strongest_counter"):
        P.append("\n<b>🔻 紅隊（我可能錯在哪）</b>")
        P.append(esc(rt["strongest_counter"])[:380])
        if rt.get("what_would_prove_me_wrong"):
            P.append(f"<i>證偽條件：{esc(rt['what_would_prove_me_wrong'])[:220]}</i>")

    # 今天盯這些
    watch = l(an, "watch_today")
    if watch:
        P.append("\n<b>👀 今天盯這些</b>")
        P += [f"• {esc(x)}" for x in watch[:5]]

    # 未來事件
    ev = l(an, "events_ahead") or l(data, "events")
    if ev:
        P.append("\n<b>📅 未來事件</b>")
        for e in ev[:3]:
            if isinstance(e, dict):
                P.append(f"• {esc(e.get('date'))}"
                         f"（{esc(e.get('days_ahead'))} 天後）"
                         f"{esc(e.get('event'))}")

    # 資料源異常
    prov = d(data, "provenance")
    dead = [k for k, v in prov.items() if v == "全部來源失敗"]
    if dead:
        P.append(f"\n⚠️ <i>資料缺漏：{esc('、'.join(dead))}</i>")

    P.append("\n<i>本報告由 Claude 自動產出，僅供資訊參考，不構成投資建議。</i>")

    msg = "\n".join(P)
    return msg[:LIMIT] + ("\n…（完整內容見附件）" if len(msg) > LIMIT else "")


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("✗ 缺少 TELEGRAM_BOT_TOKEN 或 TELEGRAM_CHAT_ID，無法推播。\n"
              "  請到 GitHub repo → Settings → Secrets and variables → Actions 設定。",
              file=sys.stderr)
        sys.exit(1)

    an = load("analysis.json", {}) or {}
    data = load("data.json", {}) or {}
    sc = load("scorecard.json", {}) or {}
    today = datetime.now(TPE).strftime("%Y-%m-%d")

    # 1) 摘要訊息
    text = build_message(an, data, sc)
    r = requests.post(API.format(token=token, method="sendMessage"),
                      json={"chat_id": chat, "text": text,
                            "parse_mode": "HTML",
                            "disable_web_page_preview": True},
                      timeout=30)
    if not r.ok:
        print(f"✗ 摘要推播失敗：{r.status_code} {r.text[:300]}", file=sys.stderr)
        sys.exit(1)
    print("✓ 摘要已推送到 Telegram")

    # 2) 完整報告 HTML
    report = os.path.join(RDIR, f"report_{today}.html")
    if not os.path.exists(report):
        report = os.path.join(RDIR, "latest.html")
    if os.path.exists(report):
        with open(report, "rb") as f:
            r2 = requests.post(
                API.format(token=token, method="sendDocument"),
                data={"chat_id": chat,
                      "caption": f"完整圖表報告 · {today}（點開可看互動圖表）"},
                files={"document": (f"report_{today}.html", f, "text/html")},
                timeout=60)
        if r2.ok:
            print("✓ 完整報告已推送")
        else:
            print(f"⚠ 報告檔推送失敗（摘要已送達）：{r2.status_code} {r2.text[:200]}",
                  file=sys.stderr)


if __name__ == "__main__":
    main()
