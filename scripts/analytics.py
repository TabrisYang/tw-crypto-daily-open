#!/usr/bin/env python3
"""
把原始價量資料轉成「決策級」指標。
Claude 拿到的是算好的數字，不用自己心算，也不會算錯。

包含專業投資人會問、但一般報告不給的東西：
  - 風險量級：ATR、年化波動率、最大回撤、下檔波動
  - 集中度：相關係數矩陣、有效分散標的數（你以為分散了嗎？）
  - 相對強弱：beta、超額報酬
  - 估值脈絡：本益比歷史百分位
"""
import math
import statistics as st
from datetime import datetime, timedelta, timezone

# runner 是 UTC，排程在 00:00 UTC（= 台北 08:00）→ 一律用台北日期算事件天數，
# 否則「幾天後結算」會整整差一天。
TPE = timezone(timedelta(hours=8))


# ─── 基本序列工具 ────────────────────────────────────────
def closes(hist):
    """只取有效的正數收盤價（擋掉 None / 0 / NaN / inf，避免下游除以零或算出 NaN）"""
    out = []
    for h in hist or []:
        c = h.get("close") if isinstance(h, dict) else None
        if isinstance(c, (int, float)) and not isinstance(c, bool) \
                and math.isfinite(c) and c > 0:
            out.append(float(c))
    return out


def returns(px):
    return [(px[i] - px[i - 1]) / px[i - 1] for i in range(1, len(px)) if px[i - 1]]


def sma(px, n):
    return round(sum(px[-n:]) / n, 2) if len(px) >= n else None


def rsi(px, n=14):
    if len(px) < n + 1:
        return None
    d = [px[i] - px[i - 1] for i in range(1, len(px))]
    g = [max(x, 0) for x in d[-n:]]
    l = [abs(min(x, 0)) for x in d[-n:]]
    ag, al = sum(g) / n, sum(l) / n
    if al == 0:
        return 100.0
    return round(100 - 100 / (1 + ag / al), 1)


def _fin(v):
    """是有限數字才回傳，否則 None"""
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
        return float(v)
    return None


def atr(hist, n=14):
    """真實波動幅度 —— 「正常一天會動多少」，用來抓停損距離"""
    if len(hist) < n + 1:
        return None
    trs = []
    for i in range(1, len(hist)):
        h, l = _fin(hist[i].get("high")), _fin(hist[i].get("low"))
        pc = _fin(hist[i - 1].get("close"))
        if None in (h, l, pc):
            continue
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return round(sum(trs[-n:]) / n, 2) if len(trs) >= n else None


def ann_vol(px, days=20):
    r = returns(px[-(days + 1):])
    if len(r) < 5:
        return None
    return round(st.pstdev(r) * math.sqrt(252) * 100, 1)


def downside_vol(px, days=60):
    r = [x for x in returns(px[-(days + 1):]) if x < 0]
    if len(r) < 5:
        return None
    return round(st.pstdev(r) * math.sqrt(252) * 100, 1)


def max_drawdown(px):
    if not px:
        return None
    peak, mdd = px[0], 0.0
    for p in px:
        peak = max(peak, p)
        if peak:
            mdd = min(mdd, (p - peak) / peak)
    return round(mdd * 100, 1)


def dd_from_high(px, days=60):
    w = px[-days:]
    if not w:
        return None
    hi = max(w)
    return round((w[-1] - hi) / hi * 100, 1) if hi else None


def pct_rank(series, value):
    """value 在 series 裡的百分位（0=史上最低，100=史上最高）"""
    if not series or value is None:
        return None
    below = sum(1 for x in series if x < value)
    return round(below / len(series) * 100)


# ── 日期對齊工具 ─────────────────────────────────────────
# ⚠ β 與相關係數「一定要按日期對齊」再算。
#   舊版只把兩條序列的尾巴湊在一起：只要一邊多一天/少一天（來源不同、
#   假日行事曆不同、快取回補），整條報酬序列就整段錯位，
#   算出來的 β 會趨近 0（實測：台積電 β=0，明顯荒謬）。
def date_close_map(hist):
    out = {}
    for h in hist or []:
        c = h.get("close") if isinstance(h, dict) else None
        d = h.get("date") if isinstance(h, dict) else None
        if d and isinstance(c, (int, float)) and not isinstance(c, bool) \
                and math.isfinite(c) and c > 0:
            out[str(d)] = float(c)
    return out


def aligned_closes(hist_a, hist_b, last_n=None):
    """兩條序列在「共同交易日」上的收盤價（日期排序）。"""
    ma, mb = date_close_map(hist_a), date_close_map(hist_b)
    days = sorted(set(ma) & set(mb))
    if last_n:
        days = days[-last_n:]
    return [ma[d] for d in days], [mb[d] for d in days]


def beta_vs(hist, bench_hist, days=60):
    a, b = aligned_closes(hist, bench_hist, days + 1)
    if len(a) < 30:
        return None
    ra, rb = returns(a), returns(b)
    m = min(len(ra), len(rb))
    if m < 20:
        return None
    vb = st.pvariance(rb)
    if vb == 0:
        return None
    mean_a, mean_b = sum(ra) / m, sum(rb) / m
    cov = sum((ra[i] - mean_a) * (rb[i] - mean_b) for i in range(m)) / m
    return round(cov / vb, 2)


def corr_hist(hist_a, hist_b, days=90):
    a, b = aligned_closes(hist_a, hist_b, days + 1)
    if len(a) < 20:
        return None
    ra, rb = returns(a), returns(b)
    m = min(len(ra), len(rb))
    sa, sb = st.pstdev(ra), st.pstdev(rb)
    if sa == 0 or sb == 0:
        return None
    ma_, mb_ = sum(ra) / m, sum(rb) / m
    cov = sum((ra[i] - ma_) * (rb[i] - mb_) for i in range(m)) / m
    return round(cov / (sa * sb), 2)


# ─── 個股 / 幣種指標包 ───────────────────────────────────
def analyze_series(hist, bench_hist=None, is_stock=True):
    px = closes(hist)
    if len(px) < 20:
        return {}
    last = px[-1]
    prev = px[-2]
    vols = [_fin(h.get("volume")) or 0.0 for h in hist]
    v20 = sum(vols[-21:-1]) / 20 if len(vols) > 21 and any(vols) else None

    ma5, ma20, ma60 = sma(px, 5), sma(px, 20), sma(px, 60)
    a = atr(hist) if is_stock else None

    out = {
        "last": round(last, 4),
        "chg_pct": round((last - prev) / prev * 100, 2) if prev else None,
        "ma5": ma5, "ma20": ma20, "ma60": ma60,
        "ma_stack": ("多頭排列" if ma5 and ma20 and ma60 and ma5 > ma20 > ma60
                     else "空頭排列" if ma5 and ma20 and ma60 and ma5 < ma20 < ma60
                     else "糾結"),
        "bias20_pct": round((last - ma20) / ma20 * 100, 2) if ma20 else None,
        "rsi14": rsi(px),
        "ann_vol_20d_pct": ann_vol(px, 20),
        "ann_vol_60d_pct": ann_vol(px, 60),
        "downside_vol_60d_pct": downside_vol(px),
        "max_drawdown_90d_pct": max_drawdown(px[-90:]),
        "drawdown_from_60d_high_pct": dd_from_high(px),
        "pct_rank_90d": pct_rank(px[-90:], last),
        "ret_5d_pct": round((last - px[-6]) / px[-6] * 100, 2) if len(px) > 6 else None,
        "ret_20d_pct": round((last - px[-21]) / px[-21] * 100, 2) if len(px) > 21 else None,
        "ret_60d_pct": round((last - px[-61]) / px[-61] * 100, 2) if len(px) > 61 else None,
    }
    if a:
        out["atr14"] = a
        out["atr_pct"] = round(a / last * 100, 2)
        # 常用的 2×ATR 停損距離，僅作風險量級參考，非建議
        out["atr2_stop_ref"] = round(last - 2 * a, 2)
    if v20 and vols[-1]:
        out["vol_ratio"] = round(vols[-1] / v20, 2)
    if bench_hist:
        out["beta_vs_index"] = beta_vs(hist, bench_hist)
        # 超額報酬也按「共同交易日」計算，避免行事曆不同造成的偏移
        a, b = aligned_closes(hist, bench_hist, 21)
        if len(a) > 15 and a[0] and b[0]:
            out["excess_ret_20d_pct"] = round(
                (a[-1] - a[0]) / a[0] * 100 - (b[-1] - b[0]) / b[0] * 100, 2)
    return out


# ─── 集中度：你以為你分散了嗎 ────────────────────────────
def concentration(hist_map):
    """
    輸入 {名稱: 日K序列（含 date/close）}，相關係數按共同交易日對齊計算。
    回傳相關係數矩陣 + 有效分散標的數 + 高相關配對警示
    有效標的數 = N / (1 + (N-1) * 平均相關係數)
      → 9 檔全部相關係數 1.0，有效標的數就只有 1（等於只押一注）
    ※ 台股與加密貨幣「分開計算」：交易日曆不同（5 天 vs 7 天）、
      驅動因子不同，混在一起算相關係數在統計上沒有意義。
    """
    keys = [k for k, v in hist_map.items() if len(date_close_map(v)) >= 30]
    if len(keys) < 2:
        return {}
    mat = {}
    pairs = []
    for i, a in enumerate(keys):
        mat[a] = {}
        for j, b in enumerate(keys):
            c = 1.0 if i == j else corr_hist(hist_map[a], hist_map[b])
            mat[a][b] = c
            if i < j and c is not None:
                pairs.append((a, b, c))
    off = [c for _, _, c in pairs if c is not None]
    avg = sum(off) / len(off) if off else 0
    n = len(keys)
    eff = round(n / (1 + (n - 1) * max(avg, 0)), 1) if avg > -1 / (n - 1) else n
    pairs.sort(key=lambda x: -(x[2] or 0))
    return {
        "matrix": mat,
        "avg_correlation": round(avg, 2),
        "n_holdings": n,
        "effective_bets": eff,
        "diversification_pct": round(eff / n * 100),
        "highest_pairs": [{"a": a, "b": b, "corr": c} for a, b, c in pairs[:5]],
        "lowest_pairs": [{"a": a, "b": b, "corr": c} for a, b, c in pairs[-3:]],
    }


# ─── 事件行事曆 ─────────────────────────────────────────
def tw_settlement_day(d):
    """台指期每月結算日 = 第三個週三"""
    first = d.replace(day=1)
    wed = [first + timedelta(days=i) for i in range(31)
           if (first + timedelta(days=i)).month == d.month
           and (first + timedelta(days=i)).weekday() == 2]
    return wed[2] if len(wed) >= 3 else None


def upcoming_events(today):
    """程式能確定推算的事件（其餘由 Claude 用 WebSearch 補）"""
    ev = []
    for m in (today, (today.replace(day=28) + timedelta(days=8)).replace(day=1)):
        s = tw_settlement_day(m)
        if s and 0 <= (s - today).days <= 14:
            ev.append({"date": s.strftime("%Y-%m-%d"),
                       "days_ahead": (s - today).days,
                       "event": "台指期/選擇權結算日",
                       "why": "結算前後法人調整部位，指數易出現非基本面的波動與軋空/殺多"})
    # 台股月營收公布截止日：每月 10 日
    for add in (0, 1):
        mm = today.replace(day=1) + timedelta(days=32 * add)
        rev = mm.replace(day=10)
        if 0 <= (rev - today).days <= 14:
            ev.append({"date": rev.strftime("%Y-%m-%d"),
                       "days_ahead": (rev - today).days,
                       "event": "上市櫃月營收公布截止",
                       "why": "個股營收動能兌現或落空，小型股反應通常更劇烈"})
    return sorted(ev, key=lambda e: e["days_ahead"])


# ─── 估值百分位：24 倍本益比是貴還是便宜？ ───────────────
def valuation_context(code, current, pe_hist):
    """把「本益比 24.1」變成「本益比 24.1，3 年來第 78 百分位，偏貴」"""
    rows = [r for r in (pe_hist or {}).get(code, []) if r.get("pe")]
    if len(rows) < 60 or not current or not current.get("pe"):
        return {"status": "歷史樣本不足（需 60 筆以上），無法計算百分位"}
    pes = [r["pe"] for r in rows]
    pbs = [r["pb"] for r in rows if r.get("pb")]
    cur_pe = current["pe"]
    rank = pct_rank(pes, cur_pe)
    band = ("極貴（歷史前 10%）" if rank >= 90 else
            "偏貴" if rank >= 70 else
            "合理區間" if rank >= 30 else
            "偏便宜" if rank >= 10 else
            "極便宜（歷史後 10%）")
    srt = sorted(pes)
    out = {
        "pe": cur_pe,
        "pe_percentile": rank,
        "pe_band": band,
        "pe_min": round(srt[0], 1),
        "pe_p25": round(srt[len(srt) // 4], 1),
        "pe_median": round(srt[len(srt) // 2], 1),
        "pe_p75": round(srt[len(srt) * 3 // 4], 1),
        "pe_max": round(srt[-1], 1),
        "n_samples": len(pes),
        "years_covered": round(len(pes) / 245, 1),
    }
    if pbs and current.get("pb"):
        out["pb"] = current["pb"]
        out["pb_percentile"] = pct_rank(pbs, current["pb"])
    return out


# ─── 主入口 ─────────────────────────────────────────────
def enrich(data, pe_hist=None):
    # 這幾個區塊一定要存在，否則後面 data["crypto"][...] 之類的寫入會 KeyError
    # （例如某天台股或幣圈整批抓失敗、或單獨拿舊的 data.json 來跑）
    data = data if isinstance(data, dict) else {}
    tw = data.setdefault("tw", {})
    cry = data.setdefault("crypto", {})
    idx_hist = tw.get("index") or []
    val = tw.get("valuation") or {}

    # 個股（β 與超額報酬按共同交易日對齊，見 beta_vs 註解）
    for code, s in (tw.get("stocks") or {}).items():
        s["metrics"] = analyze_series(s.get("history") or [],
                                      bench_hist=idx_hist, is_stock=True)
        s["valuation_context"] = valuation_context(code, val.get(code), pe_hist)

    # 幣圈 4H：隔夜各時段（亞洲/歐洲/美國盤）表現
    h4 = cry.get("history_4h") or {}
    sess = {}
    for cid, bars in h4.items():
        bars = bars or []
        if len(bars) < 6:
            continue

        def _chg(b):
            o, c = _fin(b.get("open")), _fin(b.get("close"))
            return round((c - o) / o * 100, 2) if o and c else None

        by = {}
        for b in bars[-6:]:   # 最近 24 小時的 6 根
            r = _chg(b)
            if r is not None:
                by.setdefault(b.get("session", "—"), []).append(r)
        sess[cid] = {
            "last_24h": [{"time": b.get("time"), "session": b.get("session"),
                          "chg_pct": _chg(b)} for b in bars[-6:]],
            "by_session_pct": {k: round(sum(v), 2) for k, v in by.items()},
            "note": "看隔夜是哪個時區在推動 —— 亞洲盤帶動通常持續性較弱，"
                    "美國盤帶動（機構時段）通常較有續航力",
        }
    if sess:
        cry["session_analysis"] = sess

    # 大盤
    if tw.get("index"):
        tw["index_metrics"] = analyze_series(tw["index"], is_stock=True)

    # 幣種
    ch = cry.get("history") or {}
    sym = {c["id"]: c["symbol"] for c in (cry.get("markets") or [])
           if c.get("id") and c.get("symbol")}
    cry["metrics"] = {
        cid: analyze_series(h, is_stock=False) for cid, h in ch.items() if h
    }

    # 集中度：台股與加密貨幣「分開」計算（交易日曆與驅動因子不同，混算無意義）
    tw_series = {f"{s.get('name', code)}({code})": (s.get("history") or [])
                 for code, s in (tw.get("stocks") or {}).items()}
    cr_series = {str(sym.get(cid, cid)).upper(): h for cid, h in ch.items()}
    data["concentration_tw"] = concentration(tw_series)
    data["concentration_crypto"] = concentration(cr_series)
    # 舊欄位保留為台股版（向下相容：舊報告/舊 prompt 引用 concentration 時不會爆）
    data["concentration"] = data["concentration_tw"]

    # 事件
    data["events"] = upcoming_events(datetime.now(TPE).date())
    return data


if __name__ == "__main__":
    import json, os, sys
    base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reports")
    p = os.path.join(base, "data.json")
    pe = os.path.join(base, "pe_history.json")
    ph = json.load(open(pe, encoding="utf-8")) if os.path.exists(pe) else {}
    d = json.load(open(p, encoding="utf-8"))
    d = enrich(d, ph)
    json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    c = d.get("concentration", {})
    print(f"✓ 指標已計算")
    if c:
        print(f"  持有 {c['n_holdings']} 個標的，平均相關 {c['avg_correlation']}，"
              f"有效分散度僅 {c['effective_bets']} 個（{c['diversification_pct']}%）")
        for p_ in c.get("highest_pairs", [])[:3]:
            print(f"  高相關：{p_['a']} ↔ {p_['b']} = {p_['corr']}")
