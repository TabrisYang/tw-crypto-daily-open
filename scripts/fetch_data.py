#!/usr/bin/env python3
"""
抓取台股 + 台指期 + 加密貨幣 + 總經跨市場資料 → reports/data.json

多來源備援：每一類資料都有 2–3 個來源，主來源掛了自動切備援。
最後會把「今天實際用了哪個來源」寫進報告，讓你知道數字是誰給的。
"""
import os
import sys
import json
import time
from datetime import datetime

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sources as S

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "reports", "data.json")


def load_prev():
    """昨天的 data.json（每天被 commit 回 repo → 天然快取）。
    今天某來源全掛時，沿用昨天的序列，圖表不會開天窗，只是少最新一天。"""
    try:
        with open(OUT, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def fallback(value, prev_value, kind, min_len=1):
    """來源全掛 → 沿用昨日快取並在 provenance 標註"""
    ok = value and (len(value) >= min_len if hasattr(value, "__len__") else True)
    if ok:
        return value
    if prev_value:
        S.PROVENANCE[kind] = "沿用前次快取（今日來源失敗）"
        return prev_value
    return value


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)   # reports/ 可能不存在（乾淨 clone）
    with open(os.path.join(ROOT, "config.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    prev = load_prev()
    prev_tw = prev.get("tw") or {}
    prev_cr = prev.get("crypto") or {}

    codes = [str(s["code"]) for s in cfg["taiwan_stocks"]]
    lookback = int(cfg["report"].get("lookback_days", 90))

    # ── 1. 解析代號 → 名稱 + 市場別 ────────────────────
    print("→ 查詢股票名稱與市場別 …")
    meta = S.resolve_stocks(codes)
    for c in codes:
        print(f"   {c}  {meta[c]['name']}  ({meta[c]['market']})")
    market_of = {c: meta[c]["market"] for c in codes}

    # ── 2. 大盤 ───────────────────────────────────────
    print("→ 加權指數 …")
    idx, idx_src = S.index_history()
    idx = fallback(idx, prev_tw.get("index"), "tw_index", min_len=15)
    print(f"   來源：{S.PROVENANCE.get('tw_index')}  {len(idx or [])} 筆")

    # ── 3. 個股日 K ───────────────────────────────────
    print("→ 個股日 K …")
    stocks = {}
    prev_stocks = prev_tw.get("stocks") or {}
    for c in codes:
        h, src = S.stock_history(c, market_of[c])
        h = fallback(h, (prev_stocks.get(c) or {}).get("history"),
                     f"stock_{c}", min_len=15)
        src = S.PROVENANCE.get(f"stock_{c}", src)
        if h:
            # ⚠ 不可取名 prev：外層的 prev 是「昨日整份 data.json 快取」，
            #   覆寫掉會讓後面的 macro 快取回退直接 AttributeError。
            pc = h[-2]["close"] if len(h) > 1 else h[-1]["close"]
            chg = (h[-1]["close"] - pc) / pc * 100 if pc else 0
            stocks[c] = {"name": meta[c]["name"], "market": meta[c]["market"],
                         "source": src, "history": h[-lookback:]}
            print(f"   {c} {meta[c]['name']:<8} {h[-1]['close']:>9,.2f} "
                  f"{chg:+6.2f}%  [{src}]")
        else:
            print(f"   {c} {meta[c]['name']:<8} ✗ 全部來源失敗", file=sys.stderr)

    # ── 4. 籌碼面 ─────────────────────────────────────
    print("→ 籌碼面 …")
    im, im_src = S.inst_market()
    prev_im = prev_tw.get("institutional_market") or []
    if im and prev_im:
        _by = {r["date"]: r for r in prev_im}
        _by.update({r["date"]: r for r in im})
        im = [_by[k] for k in sorted(_by)][-10:]
    else:
        im = fallback(im, prev_im, "inst_market")
    ist = S.inst_stocks(market_of) or prev_tw.get("institutional_stocks") or {}
    mg = S.margin() or prev_tw.get("margin") or {}
    val = S.valuation(market_of) or prev_tw.get("valuation") or {}
    print(f"   三大法人：{S.PROVENANCE.get('inst_market')} · 個股法人 {len(ist)}/{len(codes)} 檔 "
          f"· 估值 {len(val)}/{len(codes)} 檔")

    # ── 5. 台指期 + 市場寬度 ──────────────────────────
    print("→ 台指期未平倉 …")
    fut = S.futures_oi()
    # OpenAPI 備援只給最近一日 → 與昨日快取合併，慢慢累積回 10 日序列
    prev_fut = prev_tw.get("futures_oi") or []
    if fut and prev_fut:
        by_date = {r["date"]: r for r in prev_fut}
        by_date.update({r["date"]: r for r in fut})
        fut = [by_date[k] for k in sorted(by_date)][-10:]
    elif not fut:
        fut = fallback(fut, prev_fut, "futures_oi") or []
    print(f"   {len(fut)} 筆")

    print("→ 市場寬度（全市場漲跌家數）…")
    breadth = S.market_breadth()
    if breadth:
        print(f"   上漲 {breadth['advancing']} / 下跌 {breadth['declining']} 家"
              f"（{breadth['pct_advancing']}% 上漲）"
              f"，前 20 大成交值占比 {breadth['top20_turnover_share_pct']}%")

    # ── 6. 加密貨幣 ───────────────────────────────────
    print("→ 加密貨幣 …")
    ids = list(cfg["crypto"])
    cmkt, cmkt_src = S.crypto_markets(ids)
    print(f"   行情來源：{cmkt_src}")
    chist, c4h = {}, {}
    prev_hist = prev_cr.get("history") or {}
    for cid in ids:
        h, src = S.crypto_history(cid, lookback)
        h = fallback(h, prev_hist.get(cid), f"crypto_hist_{cid}", min_len=15)
        if h:
            chist[cid] = h
            print(f"   {cid:<10} 日線 {len(h)} 筆  [{S.PROVENANCE.get(f'crypto_hist_{cid}')}]")
        # 4H K 線：幣圈 24 小時交易，日線看不出隔夜各時段發生什麼
        b, bsrc = S.crypto_4h(cid, 42)
        b = fallback(b, (prev_cr.get("history_4h") or {}).get(cid),
                     f"crypto_4h_{cid}", min_len=6)
        if b:
            c4h[cid] = b
            first, last = b[0].get("close"), b[-1].get("close")
            chg7 = f"{(last - first) / first * 100:+.1f}%" if first else "—"
            print(f"   {cid:<10} 4H {len(b)} 根（近 7 日 {chg7}）"
                  f"  最後一根 {b[-1].get('time')} {b[-1].get('session')}盤  [{bsrc}]")
        time.sleep(2.0)   # CoinGecko 免費版限速
    cg = S.crypto_global()
    fng = S.fear_greed()

    print("→ 幣圈衍生品（資金費率 / 未平倉 / 多空比）…")
    deriv = S.crypto_derivatives(ids)
    for cid, d in deriv.items():
        print(f"   {d['symbol']:<5} 資金費率 {d.get('funding_rate_pct', '—')}% "
              f"(年化 {d.get('funding_annualized_pct', '—')}%) · "
              f"未平倉 7 日 {d.get('oi_chg_7d_pct', '—')}%")
    stable = S.stablecoin_supply()
    if stable.get("total_usd"):
        print(f"   穩定幣總市值 ${stable['total_usd']/1e9:.1f}B（場外資金）")

    # ── 7. 總經 ───────────────────────────────────────
    print("→ 總經 / 跨市場 …")
    mac = S.macro(cfg["macro_tickers"])
    if not mac:
        mac = fallback(mac, prev.get("macro"), "macro") or {}
    print(f"   {len(mac)}/{len(cfg['macro_tickers'])} 個指標  [{S.PROVENANCE.get('macro')}]")

    # ── 7b. 社群輿論（best-effort，抓不到不影響其他資料）──
    print("→ 社群輿論（PTT / Mobile01 / Reddit / CryptoPanic / 投票 / 趨勢）…")
    social = S.social_sentiment(ids)
    print(f"   PTT {len(social.get('ptt_stock') or [])} · "
          f"Mobile01 {len(social.get('mobile01') or [])} · "
          f"Reddit幣圈 {len(social.get('reddit_crypto') or [])} · "
          f"CryptoPanic {len(social.get('cryptopanic') or [])} · "
          f"幣投票 {len(social.get('coin_sentiment') or {})} · "
          f"Reddit美股 {len(social.get('reddit_us_stocks') or [])} · "
          f"StockTwits {len(social.get('stocktwits_trending') or [])} · "
          f"趨勢幣 {len(social.get('trending_coins') or [])}")

    # ── 7c. 台股交易日判斷（週末 + 證交所休市行事曆）──
    now_tpe = datetime.now(S.TPE)
    tw_last_date = (idx or [{}])[-1].get("date") if idx else None
    holidays = S.tw_holidays()
    today_iso = f"{now_tpe:%Y-%m-%d}"
    tw_market_open_today = now_tpe.weekday() < 5 and today_iso not in holidays
    why = ("週末" if now_tpe.weekday() >= 5 else
           "國定假日/休市日" if today_iso in holidays else "")
    print(f"→ 今日({today_iso} {'週' + '一二三四五六日'[now_tpe.weekday()]})"
          f"台股{'預計開盤' if tw_market_open_today else f'休市（{why}）'}，"
          f"台股資料截至 {tw_last_date}"
          f"（行事曆 {len(holidays)} 個休市日{'' if holidays else '，抓取失敗改用週末規則'}）")

    # ── 7d. 台股基本面（月營收動能 + EPS + 產業別）──────
    print("→ 台股基本面（月營收 / EPS / 產業別）…")
    fund = S.fundamentals(market_of)
    # 逐檔逐欄與昨日快取合併：官方四個資料集是獨立呼叫，
    # 「月營收成功、EPS 失敗」這種部分失敗很常見——缺的欄位用昨天的補，
    # 不要讓表格出現整排空白（基本面資料一天內幾乎不會變）。
    prev_fund = prev_tw.get("fundamentals") or {}
    for c in codes:
        new, old = fund.get(c) or {}, prev_fund.get(c) or {}
        if old:
            merged = dict(old)
            merged.update({k: v for k, v in new.items() if v is not None and v != ""})
            fund[c] = merged
        elif new:
            fund[c] = new
    for c in codes:
        fx = fund.get(c) or {}
        if fx:
            # 用 or 而非 .get 預設值：key 存在但值為 None 時 .get 的預設不會生效
            print(f"   {c} {meta[c]['name']:<8} 月營收 {fx.get('rev_m_e') or '—'} 億 "
                  f"YoY {fx.get('rev_yoy_pct') if fx.get('rev_yoy_pct') is not None else '—'}% · "
                  f"累計EPS {fx.get('eps_q') if fx.get('eps_q') is not None else '—'} "
                  f"[{fx.get('industry') or ''}]")

    # ── 7e. 新聞頭條池（Google News RSS，近 3 天）──────
    print("→ 新聞頭條池（Google News RSS）…")
    news_pool = S.news_headlines()
    print("   " + " · ".join(f"{k} {len(v)} 則" for k, v in news_pool.items())
          if news_pool else "   抓取失敗（Claude 仍會用 WebSearch 補新聞）")

    # ── 8. 輸出 ───────────────────────────────────────
    data = {
        "generated_at": datetime.now(S.TPE).isoformat(),
        "tw_market_open_today": tw_market_open_today,
        "tw_data_as_of": tw_last_date,
        "config": {
            "stocks": {c: meta[c] for c in codes},
            "crypto": ids,
            "lookback_days": lookback,
            "title": cfg["report"]["title"],
        },
        "tw": {
            "index": (idx or [])[-lookback:],
            "stocks": stocks,
            "institutional_market": im or [],
            "institutional_stocks": ist,
            "margin": mg,
            "valuation": val,
            "futures_oi": fut,
            "breadth": breadth,
            "fundamentals": fund,
        },
        "crypto": {
            "markets": cmkt or [],
            "history": chist,
            "history_4h": c4h,
            "global": cg,
            "fear_greed": fng,
            "derivatives": deriv,
            "stablecoins": stable,
        },
        "macro": mac,
        "social": social,               # 社群輿論原始素材（Claude 分析用）
        "news_pool": news_pool,         # 近 3 天新聞頭條池（Google News RSS）
        "provenance": S.PROVENANCE,     # 每項資料實際用了哪個來源
        "fetch_errors": S.FAILURES,     # 失敗紀錄（含已被備援救回來的）
    }

    # ── 9. 累加今日本益比到歷史檔（供百分位計算）──────
    pe_path = os.path.join(ROOT, "reports", "pe_history.json")
    pe_hist = {}
    if os.path.exists(pe_path):
        try:
            with open(pe_path, encoding="utf-8") as f:
                pe_hist = json.load(f)
        except Exception:
            pass
    today_str = datetime.now(S.TPE).strftime("%Y-%m-%d")
    for c, v in (val or {}).items():
        if not v.get("pe"):
            continue
        rows = {r["date"]: r for r in pe_hist.get(c, [])}
        rows[today_str] = {"date": today_str, "pe": v.get("pe"), "pb": v.get("pb"),
                           "dividend_yield": v.get("dividend_yield")}
        pe_hist[c] = sorted(rows.values(), key=lambda r: r["date"])
    if pe_hist:
        with open(pe_path, "w", encoding="utf-8") as f:
            json.dump(pe_hist, f, ensure_ascii=False)
        n_hist = sum(1 for c in codes if len(pe_hist.get(c, [])) >= 60)
        print(f"→ 本益比歷史：{n_hist}/{len(codes)} 檔有足夠樣本可算百分位")
    else:
        print("→ 本益比歷史：尚未回補（跑 scripts/backfill_pe.py 一次即可）")
    data["pe_history_available"] = bool(pe_hist)

    # ── 10. 計算衍生指標（風險量級、相關性、集中度、估值百分位）──
    print("→ 計算風險與集中度指標 …")
    import analytics
    data = analytics.enrich(data, pe_hist)
    con = data.get("concentration", {})
    if con:
        print(f"   {con['n_holdings']} 個標的，平均相關 {con['avg_correlation']}，"
              f"有效分散度僅 {con['effective_bets']} 個（{con['diversification_pct']}%）")
        for p in con.get("highest_pairs", [])[:3]:
            print(f"   高相關：{p['a']} ↔ {p['b']} = {p['corr']}")
    for e in data.get("events", []):
        print(f"   事件：{e['date']}（{e['days_ahead']} 天後）{e['event']}")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)

    # ── 摘要 ──────────────────────────────────────────
    print(f"\n✓ 已輸出 {OUT} ({os.path.getsize(OUT)/1024:.0f} KB)")
    backup = [k for k, v in S.PROVENANCE.items()
              if "備援" in str(v) or "快取" in str(v)]
    dead = [k for k, v in S.PROVENANCE.items() if v == "全部來源失敗"]
    if backup:
        print(f"⚠ {len(backup)} 項改用備援來源：{', '.join(backup[:6])}")
    if dead:
        print(f"✗ {len(dead)} 項全部來源失敗：{', '.join(dead)}")
    if S.FAILURES:
        print(f"\n（共 {len(S.FAILURES)} 筆來源錯誤，多數已由備援接手）")
        for e in S.FAILURES[:10]:
            print("   -", e)

    # 只有「大盤與所有個股都抓不到」才算致命
    if not idx and not stocks:
        print("\n✗ 台股資料完全抓不到，中止。", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
