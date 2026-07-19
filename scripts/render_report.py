#!/usr/bin/env python3
"""把 data.json + analysis.json 組成互動式 HTML 報告，以及一封 email 用的摘要 HTML。"""
import json, os, html
from datetime import datetime, timedelta, timezone

TPE = timezone(timedelta(hours=8))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RDIR = os.path.join(ROOT, "reports")


def load(name, default):
    p = os.path.join(RDIR, name)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        try:
            return json.load(f)
        except Exception:
            return default


def esc(s):
    return html.escape(str(s if s is not None else ""))


def dsec(obj, key):
    """安全取出「應該是 dict」的區塊。
    analysis.json 是 Claude 產出的，某個欄位可能是 null 或型別不對，
    .get(key, {}) 遇到明確的 null 會回 None，接著 .get() 就會 AttributeError。"""
    v = obj.get(key) if isinstance(obj, dict) else None
    return v if isinstance(v, dict) else {}


def dlist(obj, key):
    v = obj.get(key) if isinstance(obj, dict) else None
    return v if isinstance(v, list) else []


def fnum(v):
    """只有真正是數字才回傳，否則 None（擋 None/字串進 format spec）"""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def sig_class(s):
    return {"偏多": "bull", "偏空": "bear"}.get(str(s), "neutral")


def pct(v, dp=2):
    if v is None:
        return "—"
    return f"{v:+.{dp}f}%"


# ═══════════════════════════════════════════════════════════
#  雲端出圖引擎（零 JS 方案）
#
#  ⚠ 為什麼不用瀏覽器端繪圖（Chart.js）：手機上從 Telegram 開啟 HTML 走的是
#    系統預覽器（iOS QuickLook），它「完全不執行任何腳本」——內嵌引擎也沒用，
#    連 JS 填的表格都會是空的。唯一治本解法：報告產出時就把圖畫成 PNG 內嵌、
#    表格由 Python 直接生成 → 整份報告零腳本，任何預覽器都能完整顯示。
# ═══════════════════════════════════════════════════════════
UPC, DNC, ACCC, MUTC, LINEC = "#ff5252", "#26a69a", "#58a6ff", "#8b949e", "#262d38"
PALC = ["#58a6ff", "#ff7b72", "#3fb950", "#d29922", "#bc8cff", "#39c5cf", "#f778ba",
        "#e3b341", "#79c0ff", "#ffa198"]


def _align_norm(series_map):
    """依 key（日期/時間戳）聯集對齊多條序列，各自以第一個可得值=100 正規化。
    缺值以 NaN 斷線（不硬連），避免不同行事曆造成的錯位。"""
    keys = sorted({k for rows in series_map.values() for k, _ in rows})
    out = {}
    for lab, rows in series_map.items():
        m = dict(rows)
        base, ys = None, []
        for k in keys:
            v = m.get(k)
            if not isinstance(v, (int, float)) or v <= 0:
                ys.append(float("nan"))
                continue
            if base is None:
                base = v
            ys.append(v / base * 100)
        out[lab] = ys
    return keys, out


def build_chart_images(charts):
    """把所有圖表畫成 PNG（base64 data URI）。任何一張失敗都不拖累其他張。"""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
    except Exception:
        return {}

    # 中文字型：CI 會裝 Noto CJK；找不到就退回英文標籤模式
    cjk = None
    for name in ("Noto Sans CJK TC", "Noto Sans TC", "Noto Sans CJK JP",
                 "Noto Sans CJK SC", "PingFang TC", "Heiti TC", "Microsoft JhengHei"):
        try:
            fp = font_manager.findfont(name, fallback_to_default=False)
            if fp:
                cjk = name
                break
        except Exception:
            continue
    plt.rcParams.update({
        "figure.facecolor": "#161b22", "axes.facecolor": "#161b22",
        "savefig.facecolor": "#161b22",
        "text.color": "#e6edf3", "axes.labelcolor": MUTC,
        "xtick.color": MUTC, "ytick.color": MUTC,
        "axes.edgecolor": LINEC, "grid.color": LINEC,
        "axes.grid": True, "grid.linewidth": 0.6,
        "font.size": 10.5, "legend.frameon": False,
        "axes.unicode_minus": False,
        "font.sans-serif": ([cjk] if cjk else []) + ["DejaVu Sans"],
    })
    T = (lambda zh, en: zh) if cjk else (lambda zh, en: en)

    import io as _io
    import base64 as _b64

    def fig_uri(fig):
        buf = _io.BytesIO()
        fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
        plt.close(fig)
        return "data:image/png;base64," + _b64.b64encode(buf.getvalue()).decode()

    def thin_ticks(ax, labels, maxn=8, rot=0, fs=8.5):
        n = len(labels)
        step = max(1, (n + maxn - 1) // maxn)
        idx = list(range(0, n, step))
        ax.set_xticks(idx)
        ax.set_xticklabels([labels[i] for i in idx], rotation=rot, fontsize=fs)

    def sma(px, n):
        out = []
        for i in range(len(px)):
            out.append(sum(px[i - n + 1:i + 1]) / n if i >= n - 1 else float("nan"))
        return out

    imgs = {}

    def _try(key, fn):
        try:
            imgs[key] = fn()
        except Exception:
            imgs[key] = None

    # ── 加權指數 + 均線 ──
    def _index():
        rows = charts["index"]
        if not rows:
            return None
        lb = [r["date"][5:] for r in rows]
        cl = [r["close"] for r in rows]
        fig, ax = plt.subplots(figsize=(7.6, 3.3))
        ax.plot(cl, color=ACCC, lw=2, label=T("收盤", "Close"))
        ax.plot(sma(cl, 20), color="#d29922", lw=1.2, label="MA20")
        ax.plot(sma(cl, 60), color="#bc8cff", lw=1.2, label="MA60")
        thin_ticks(ax, lb)
        ax.legend(loc="upper left", ncols=3, fontsize=9)
        return fig_uri(fig)
    _try("cIndex", _index)

    # ── 三大法人買賣超（億元）──
    def _inst():
        rows = charts["inst"]
        if not rows:
            return None
        lb = [r["date"][5:] for r in rows]
        x = list(range(len(rows)))
        fig, ax = plt.subplots(figsize=(7.6, 3.3))
        w = 0.27
        ax.bar([i - w for i in x], [r.get("foreign") or 0 for r in rows], w,
               color=ACCC, label=T("外資", "Foreign"))
        ax.bar(x, [r.get("trust") or 0 for r in rows], w,
               color="#3fb950", label=T("投信", "Trust"))
        ax.bar([i + w for i in x], [(r.get("dealer_self") or 0) + (r.get("dealer_hedge") or 0)
                                    for r in rows], w, color="#d29922", label=T("自營", "Dealer"))
        ax.axhline(0, color=MUTC, lw=0.8)
        thin_ticks(ax, lb, maxn=10)
        ax.legend(loc="best", ncols=3, fontsize=9)
        return fig_uri(fig)
    _try("cInst", _inst)

    # ── 台指期未平倉 ──
    def _fut():
        rows = charts["futOI"]
        if not rows:
            return None
        lb = [r["date"][5:] for r in rows]
        fig, ax = plt.subplots(figsize=(7.6, 3.3))
        for k, col, zh, en in (("foreign_net_oi", ACCC, "外資", "Foreign"),
                               ("trust_net_oi", "#3fb950", "投信", "Trust"),
                               ("dealer_net_oi", "#d29922", "自營", "Dealer")):
            ys = [r.get(k) if isinstance(r.get(k), (int, float)) else float("nan")
                  for r in rows]
            ax.plot(ys, color=col, lw=1.8, marker="o", ms=3.5, label=T(zh, en))
        ax.axhline(0, color=MUTC, lw=0.8)
        thin_ticks(ax, lb, maxn=10)
        ax.legend(loc="best", ncols=3, fontsize=9)
        return fig_uri(fig)
    _try("cFut", _fut)

    # ── 自選股相對強弱（含大盤對照）──
    def _rel():
        stocks = charts["stocks"]
        smap = {}
        for k, s in stocks.items():
            h = s.get("history") or []
            if h:
                lab = s.get("name", k) if cjk else k
                smap[lab] = [(r["date"], r.get("close")) for r in h]
        if not smap:
            return None
        keys, out = _align_norm(smap)
        fig, ax = plt.subplots(figsize=(7.6, 3.6))
        for i, (lab, ys) in enumerate(out.items()):
            ax.plot(ys, color=PALC[i % len(PALC)], lw=1.4, label=str(lab))
        if charts["index"]:
            _, iout = _align_norm({"_i": [(r["date"], r.get("close"))
                                          for r in charts["index"] if r["date"] in set(keys)]})
            # 以相同 key 軸重畫大盤
            m = dict((r["date"], r.get("close")) for r in charts["index"])
            base, ys = None, []
            for k in keys:
                v = m.get(k)
                if not isinstance(v, (int, float)):
                    ys.append(float("nan")); continue
                if base is None:
                    base = v
                ys.append(v / base * 100)
            ax.plot(ys, color=MUTC, lw=1.4, ls="--", label=T("加權指數", "TAIEX"))
        ax.axhline(100, color=MUTC, lw=0.6, ls=":")
        thin_ticks(ax, [k[5:] for k in keys])
        ax.legend(loc="upper left", ncols=3, fontsize=8)
        ax.set_ylabel(T("指數化（起點=100）", "Indexed (start=100)"), fontsize=9)
        return fig_uri(fig)
    _try("cRel", _rel)

    # ── 幣價 90 日相對走勢 ──
    def _sym():
        return {c.get("id"): c.get("symbol") for c in charts["cryptoMkt"]
                if isinstance(c, dict)}

    def _crypto():
        ch = charts["cryptoHist"]
        sym = _sym()
        smap = {sym.get(k, k): [(r["date"], r.get("close")) for r in v]
                for k, v in ch.items() if v}
        if not smap:
            return None
        keys, out = _align_norm(smap)
        fig, ax = plt.subplots(figsize=(7.6, 3.6))
        for i, (lab, ys) in enumerate(out.items()):
            ax.plot(ys, color=PALC[i % len(PALC)], lw=1.6, label=str(lab))
        ax.axhline(100, color=MUTC, lw=0.6, ls=":")
        thin_ticks(ax, [k[5:] for k in keys])
        ax.legend(loc="upper left", ncols=3, fontsize=9)
        ax.set_ylabel(T("指數化（90日前=100）", "Indexed (=100)"), fontsize=9)
        return fig_uri(fig)
    _try("cCrypto", _crypto)

    # ── 4H 相對走勢 ──
    def _c4h():
        ch = charts["crypto4h"]
        sym = _sym()
        smap = {sym.get(k, k): [(r.get("ts") or r.get("time"), r.get("close"))
                                for r in v] for k, v in ch.items() if v}
        if not smap:
            return None
        keys, out = _align_norm(smap)
        fig, ax = plt.subplots(figsize=(7.6, 3.6))
        for i, (lab, ys) in enumerate(out.items()):
            ax.plot(ys, color=PALC[i % len(PALC)], lw=1.5, label=str(lab))
        ax.axhline(100, color=MUTC, lw=0.6, ls=":")
        labs = []
        for k in keys:
            s = str(k)
            labs.append(f"{s[5:10]} {s[11:13]}" if "T" in s else s[:11])
        thin_ticks(ax, labs, maxn=8, fs=8)
        ax.legend(loc="upper left", ncols=3, fontsize=9)
        ax.set_ylabel(T("指數化（7日前=100）", "Indexed (=100)"), fontsize=9)
        return fig_uri(fig)
    _try("c4h", _c4h)

    # ── 恐懼貪婪 ──
    def _fng():
        rows = charts["fng"]
        if not rows:
            return None
        vals = [r["value"] for r in rows]
        cols = [DNC if v < 25 else "#3fb950" if v < 45 else MUTC if v < 55
                else "#d29922" if v < 75 else UPC for v in vals]
        fig, ax = plt.subplots(figsize=(7.6, 3.1))
        ax.bar(range(len(vals)), vals, color=cols, width=0.8)
        ax.set_ylim(0, 100)
        for y in (25, 75):
            ax.axhline(y, color=MUTC, lw=0.6, ls=":")
        thin_ticks(ax, [r["date"][5:] for r in rows])
        return fig_uri(fig)
    _try("cFng", _fng)

    # ── 總經正規化 ──
    def _macro():
        mac = charts["macro"]
        if not mac:
            return None
        smap = {}
        for tkr, m in mac.items():
            lab = (m.get("label") if cjk else tkr) or tkr
            smap[lab] = [(r["date"], r.get("close")) for r in (m.get("history") or [])]
        keys, out = _align_norm(smap)
        fig, ax = plt.subplots(figsize=(8.6, 4.0))
        for i, (lab, ys) in enumerate(out.items()):
            ax.plot(ys, color=PALC[i % len(PALC)], lw=1.3, label=str(lab))
        ax.axhline(100, color=MUTC, lw=0.6, ls=":")
        thin_ticks(ax, [k[5:] for k in keys])
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.13), ncols=3, fontsize=8.5)
        ax.set_ylabel(T("指數化（起點=100）", "Indexed (start=100)"), fontsize=9)
        return fig_uri(fig)
    _try("cMacro", _macro)

    return imgs


def main():
    data = load("data.json", {})
    an = load("analysis.json", {})
    sc = load("scorecard.json", {})
    data = data if isinstance(data, dict) else {}
    an = an if isinstance(an, dict) else {}
    sc = sc if isinstance(sc, dict) else {}
    today = datetime.now(TPE).strftime("%Y-%m-%d")
    title = dsec(data, "config").get("title", "每日財經晨報")

    d_tw = dsec(data, "tw")
    d_cr = dsec(data, "crypto")

    # ---------- 準備給前端的圖表資料 ----------
    charts = {
        "index": dlist(d_tw, "index"),
        "stocks": dsec(d_tw, "stocks"),
        "inst": dlist(d_tw, "institutional_market"),
        "futOI": dlist(d_tw, "futures_oi"),
        "cryptoHist": dsec(d_cr, "history"),
        "cryptoMkt": dlist(d_cr, "markets"),
        "fng": dlist(d_cr, "fear_greed"),
        "macro": dsec(data, "macro"),
        "valuation": dsec(d_tw, "valuation"),
        "instStocks": dsec(d_tw, "institutional_stocks"),
        "crypto4h": dsec(d_cr, "history_4h"),
        "session": dsec(d_cr, "session_analysis"),
        "cryptoMetrics": dsec(d_cr, "metrics"),
        "deriv": dsec(d_cr, "derivatives"),
        "idxMetrics": dsec(d_tw, "index_metrics"),
        "fund": dsec(d_tw, "fundamentals"),
    }
    prov = dsec(data, "provenance")

    # ---------- 摘要卡片 ----------
    idx = charts["index"]
    idx_last = fnum(idx[-1].get("close")) if idx else None
    idx_chg = None
    if len(idx) >= 2 and fnum(idx[-2].get("close")) and fnum(idx[-1].get("close")):
        idx_chg = (idx[-1]["close"] - idx[-2]["close"]) / idx[-2]["close"] * 100

    g = dsec(d_cr, "global")
    fng = charts["fng"]
    fng_last = fng[-1] if fng else None

    # 台股卡與加密卡分開（報告分成兩大部分，摘要卡也跟著分）
    tw_cards, cr_cards = [], []
    tw_cards.append(("加權指數", f"{idx_last:,.0f}" if idx_last else "資料缺漏", idx_chg))
    inst = charts["inst"]
    if inst:
        f = fnum(inst[-1].get("foreign"))
        tw_cards.append(("外資買賣超(上市)",
                         f"{f:+,.0f} 億" if f is not None else "—", None))
    else:
        tw_cards.append(("外資買賣超(上市)", "資料缺漏", None))
    if charts["futOI"]:
        fo = fnum(charts["futOI"][-1].get("foreign_net_oi"))
        tw_cards.append(("外資台指期未平倉", f"{fo:+,.0f} 口" if fo is not None else "—", None))
    else:
        tw_cards.append(("外資台指期未平倉", "資料缺漏", None))
    mgn = dsec(d_tw, "margin")
    mb, mc = fnum(mgn.get("margin_balance_e")), fnum(mgn.get("margin_change_e"))
    if mb is not None:
        chg_txt = f"（{mc:+,.1f} 億）" if mc is not None else ""
        tw_cards.append(("融資餘額", f"{mb:,.0f} 億{chg_txt}", None))
    sb = fnum(mgn.get("short_balance_lots"))
    if sb is not None:
        tw_cards.append(("融券餘額", f"{sb:,.0f} 張", None))
    if mb is None and sb is None:
        tw_cards.append(("融資/融券餘額", "資料缺漏", None))
    if g:
        # 備援來源可能給不出主導率 → 這些欄位允許是 None，不能直接丟進 format spec
        mcap = fnum(g.get("total_mcap_usd"))
        btcd = fnum(g.get("btc_dominance"))
        if mcap is not None:
            cr_cards.append(("加密總市值", f"${mcap/1e12:.2f}T", fnum(g.get("mcap_chg24h"))))
        if btcd is not None:
            cr_cards.append(("BTC 主導率", f"{btcd:.1f}%", None))
    if fng_last:
        cr_cards.append(("恐懼貪婪指數",
                         f"{fng_last.get('value', '—')} · {fng_last.get('label', '')}", None))

    def cards_html(cards):
        return "".join(
            f'<div class="card"><div class="card-label">{esc(l)}</div>'
            f'<div class="card-value">{esc(v)}</div>'
            f'<div class="card-chg {"up" if (c or 0) > 0 else "down" if (c or 0) < 0 else ""}">'
            f'{pct(c) if c is not None else ""}</div></div>'
            for l, v, c in cards
        )

    # 雲端出圖：所有圖表先畫成 PNG 內嵌（零 JS，任何預覽器都能顯示）
    imgs = build_chart_images(charts)

    def chart_or_msg(canvas_id, ok, msg, height=None):
        """有圖就嵌 PNG；沒有就明講缺什麼，不要留一片空白讓人猜。"""
        uri = imgs.get(canvas_id)
        if ok and uri:
            return (f'<img src="{uri}" alt="" '
                    f'style="width:100%;height:auto;border-radius:8px;display:block">')
        style = f' style="height:{height}px"' if height else ""
        if ok and not uri:
            msg = "圖表產生失敗（繪圖引擎異常）"
        return (f'<div class="chart-box nodata"{style}><div>⚠ {esc(msg)}<br>'
                f'<span style="font-size:12px">原因請見文末「資料來源稽核」；'
                f'備援與快取修復後，明日通常會恢復。</span></div></div>')

    # ---------- 個股 / 幣種分析卡 ----------
    def item_cards(items, key_id, key_sym, key_chg, meta=None):
        out = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            code = str(it.get(key_id) or "")
            m = (meta or {}).get(code, {})
            mkt = m.get("market", "")
            mkt_tag = f'<span class="mkt">{esc(mkt)}</span>' if mkt else ""
            src = m.get("source", "")
            src_tag = f'<span class="src">來源 {esc(src)}</span>' if src else ""
            out.append(f"""
      <div class="item {sig_class(it.get('signal'))}">
        <div class="item-head">
          <div>
            <span class="item-name">{esc(it.get(key_sym))}</span>
            <span class="item-code">{esc(code)}</span>{mkt_tag}
          </div>
          <div class="item-right">
            <span class="item-price">{esc(f"{it.get('price'):,.2f}" if isinstance(it.get('price'), (int, float)) else "—")}</span>
            <span class="badge {sig_class(it.get('signal'))}">{esc(it.get('signal', '中性'))}</span>
          </div>
        </div>
        <div class="chg {'up' if (it.get(key_chg) or 0) > 0 else 'down'}">{pct(it.get(key_chg))}</div>
        <p class="item-analysis">{esc(it.get('analysis'))}</p>
        {f'<p class="item-metrics"><strong>風險量級：</strong>{esc(it.get("risk_metrics"))}</p>' if it.get('risk_metrics') else ''}
        <p class="item-risk"><strong>風險：</strong>{esc(it.get('risks'))}</p>
        {src_tag}
      </div>""")
        return "".join(out)

    tw = dsec(an, "taiwan")
    cr = dsec(an, "crypto")
    an_macro = dsec(an, "macro")
    stock_cards = item_cards(dlist(tw, "stocks"), "code", "name", "chg_pct",
                             meta=charts["stocks"])
    coin_cards = item_cards(dlist(cr, "coins"), "id", "symbol", "chg24h")

    tldr = "".join(f"<li>{esc(x)}</li>" for x in dlist(an, "tldr"))
    watch = "".join(f"<li>{esc(x)}</li>" for x in dlist(an, "watch_today"))
    def news_item(n):
        zh = n.get("title_zh") or n.get("title") or ""
        en = n.get("title_en") or ""
        date_tag = f'<span class="tag">{esc(n.get("date"))}</span>' if n.get("date") else ""
        en_line = (f'<div style="color:var(--mut);font-size:12.5px;margin-top:2px">'
                   f'{esc(en)}</div>') if en and en != zh else ""
        return (f'<div class="news-item"><a href="{esc(n.get("url"))}" target="_blank">{esc(zh)}</a>'
                f'<span class="tag">{esc(n.get("impact"))}</span>{date_tag}'
                f'{en_line}<p>{esc(n.get("why_it_matters"))}</p></div>')

    news = "".join(news_item(n) for n in dlist(an, "news") if isinstance(n, dict))
    scn = dsec(an, "scenarios")
    scen = "".join(
        f'<div class="scen {k}"><div class="scen-h">{lbl} <b>{esc(dsec(scn, k).get("prob"))}</b></div>'
        f'<p>{esc(dsec(scn, k).get("desc"))}</p></div>'
        for k, lbl in [("bull", "樂觀"), ("base", "基準"), ("bear", "悲觀")] if scn.get(k)
    )

    regime = dsec(an, "market_regime")

    # ---------- 資料來源狀態 ----------
    backup = [k for k, v in prov.items() if "備援" in str(v) or "快取" in str(v)]
    dead = [k for k, v in prov.items() if v == "全部來源失敗"]
    # 社群輿論是加值資料，抓不到不影響核心分析 → 不進紅色警示，只輕聲註記
    dead_core = [k for k in dead if not k.startswith("social_")]
    dead_soft = [k for k in dead if k.startswith("social_")]
    err_html = ""
    if dead_core:
        err_html += ('<div class="warn err">✗ 以下資料所有來源（含備援與快取）皆失敗，相關分析已標註缺漏：'
                     + esc("、".join(dead_core)) + "</div>")
    if backup:
        err_html += ('<div class="warn">⚠ 以下資料的主來源異常，已自動切換至備援來源或前次快取（數字仍可用，快取表示少最新一日）：'
                     + esc("、".join(f"{k} → {prov[k]}" for k in backup[:8])) + "</div>")
    if dead_soft:
        err_html += ('<div class="warn" style="opacity:.75">ℹ 非關鍵資料今日未取得（不影響核心分析）：'
                     + esc("、".join(dead_soft)) + "</div>")

    prov_rows = "".join(
        f'<tr><td>{esc(k)}</td><td style="text-align:left;color:'
        f'{"var(--down)" if v == "全部來源失敗" else "var(--warn)" if "備援" in str(v) else "var(--mut)"}">'
        f'{esc(v)}</td></tr>'
        for k, v in sorted(prov.items())
    )

    # ---------- 記分卡：這份報告的預測準不準 ----------
    def hr_color(v):
        if v is None:
            return "var(--mut)"
        return "var(--up)" if v >= 60 else "var(--warn)" if v >= 50 else "var(--down)"

    def hr_txt(v):
        """命中率顯示：None 不要印成「None%」"""
        return "—" if v is None else f"{v}%"

    sc_html = ""
    if sc.get("n"):
        # 區間命中率卡
        rs = dsec(sc, "range_stats")
        rng_card = ""
        if rs.get("n"):
            rng_card = (f'<div class="card"><div class="card-label">區間命中率</div>'
                        f'<div class="card-value" style="color:{hr_color(rs.get("hit_rate"))}">'
                        f'{hr_txt(rs.get("hit_rate"))}</div>'
                        f'<div class="card-chg">平均寬度 {rs.get("avg_width_pct") or "—"}%'
                        f'（{rs.get("n")} 筆）</div></div>')
        # 無腦基準對照：命中率要贏過它才有超額價值
        ba = dsec(dsec(sc, "baselines"), "all")
        base_note = ""
        if ba.get("always_long") is not None:
            ov_ = sc.get("overall_hit_rate")
            best_b = max(ba.get("always_long") or 0, ba.get("always_short") or 0)
            beat = ov_ is not None and ov_ > best_b
            base_note = (f'<p style="color:{"var(--up)" if beat else "var(--down)"};font-size:13px">'
                         f'基準對照：同期間無腦「全押偏多」命中 {ba.get("always_long")}%、'
                         f'「全押偏空」命中 {ba.get("always_short")}%；本報告 {hr_txt(ov_)} → '
                         f'{"有超額資訊 ✓" if beat else "尚未贏過無腦基準，方向判斷請持保留態度 ✗"}</p>')
        lr = sc.get("last_review") or {}
        lr_items = "".join(
            f'<tr><td>{esc(i["name"])}</td><td>{esc(i["signal"])}</td>'
            f'<td class="{"up" if (i.get("chg_pct") or 0) > 0 else "down"}">{pct(i.get("chg_pct"))}</td>'
            f'<td style="color:{"var(--up)" if i["correct"] else "var(--down)"}">'
            f'{"✓ 對" if i["correct"] else "✗ 錯"}</td></tr>'
            for i in lr.get("items", [])
        )
        worst = "".join(f'<li>{esc(w["name"])} — 命中 {w["hit_rate"]}%（{w["n"]} 次）</li>'
                        for w in sc.get("worst", []))
        sig_rows = "".join(
            f'<tr><td>{esc(k)}</td><td>{v["n"]}</td>'
            f'<td style="color:{hr_color(v["hit_rate"])}">{v["hit_rate"]}%</td></tr>'
            for k, v in sc.get("by_signal", {}).items())
        sc_html = f"""
<h2 id="sec-score">預測記分卡</h2>
<div class="panel">
  <div class="cards" style="margin-bottom:16px">
    <div class="card"><div class="card-label">總命中率</div>
      <div class="card-value" style="color:{hr_color(sc.get('overall_hit_rate'))}">{hr_txt(sc.get('overall_hit_rate'))}</div>
      <div class="card-chg">{sc.get('n')} 筆預測 / {sc.get('days_tracked')} 天</div></div>
    <div class="card"><div class="card-label">近 10 日</div>
      <div class="card-value" style="color:{hr_color(sc.get('recent10_hit_rate'))}">{hr_txt(sc.get('recent10_hit_rate'))}</div>
      <div class="card-chg">近期是否失準</div></div>
    <div class="card"><div class="card-label">台股</div>
      <div class="card-value" style="color:{hr_color(sc.get('tw_hit_rate'))}">{hr_txt(sc.get('tw_hit_rate'))}</div></div>
    <div class="card"><div class="card-label">加密貨幣</div>
      <div class="card-value" style="color:{hr_color(sc.get('crypto_hit_rate'))}">{hr_txt(sc.get('crypto_hit_rate'))}</div></div>
    {rng_card}
  </div>
  {base_note}
  <div class="grid2">
    <div>
      <h3>上次預測回顧（{esc(lr.get('date', ''))} · 命中 {hr_txt(lr.get('hit_rate'))}）</h3>
      <table><thead><tr><th>標的</th><th>當時判斷</th><th>實際</th><th>結果</th></tr></thead>
      <tbody>{lr_items}</tbody></table>
    </div>
    <div>
      <h3>各類訊號命中率</h3>
      <table><thead><tr><th>訊號</th><th>次數</th><th>命中率</th></tr></thead><tbody>{sig_rows}</tbody></table>
      {f'<h3>最常看錯的標的</h3><ul>{worst}</ul>' if worst else ''}
    </div>
  </div>
  <p style="color:var(--mut);font-size:12.5px;margin-bottom:0">{esc(sc.get('baseline_note'))}</p>
  {f'<div class="warn err" style="margin-top:12px">✗ 總命中率低於 50%，方向判斷目前沒有統計價值。建議忽略 signal 欄位，只看事實與數據。</div>' if (sc.get('overall_hit_rate') or 100) < 50 else ''}
</div>"""
    else:
        sc_html = """
<h2 id="sec-score">預測記分卡</h2>
<div class="panel"><p style="color:var(--mut);margin:0">
尚未累積歷史預測。從今天起，每天的判斷都會被記錄，隔天用實際價格打分數——
幾天後這裡會出現總命中率、各標的表現、以及「最常看錯的標的」。
<br><br>一份不追蹤命中率的分析報告，跟星座運勢沒有本質差別。</p></div>"""

    # ---------- 零 JS：所有表格由 Python 直接生成（預覽器停用腳本也能看）----------
    def _n(v):
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    def dash_v(v):
        return "—" if v in (None, "") else esc(v)

    def pct_html(v, dp=2, sign=True):
        v = _n(v)
        if v is None:
            return "—"
        cls = "up" if v > 0 else "down" if v < 0 else ""
        s = (f"{v:+.{dp}f}%" if sign else f"{v:.{dp}f}%")
        return f'<span class="{cls}">{s}</span>'

    def rsi_html(v):
        v = _n(v)
        if v is None:
            return "—"
        col = "var(--up)" if v >= 70 else "var(--down)" if v <= 30 else "inherit"
        return f'<span style="color:{col}">{v}</span>'

    def pe_bar(pc):
        pc = _n(pc)
        if pc is None:
            return '<span style="color:var(--mut);font-size:11px">樣本不足</span>'
        col = ('#ff5252' if pc >= 90 else '#ff8a65' if pc >= 70 else
               '#8b949e' if pc >= 30 else '#66bb6a' if pc >= 10 else '#26a69a')
        lbl = ('極貴' if pc >= 90 else '偏貴' if pc >= 70 else
               '合理' if pc >= 30 else '偏便宜' if pc >= 10 else '極便宜')
        return (f'<div style="display:flex;align-items:center;gap:6px;justify-content:flex-end">'
                f'<div style="width:60px;height:6px;background:#21262d;border-radius:3px;overflow:hidden">'
                f'<div style="width:{pc:.0f}%;height:100%;background:{col}"></div></div>'
                f'<span style="color:{col};font-size:11.5px;min-width:52px;text-align:left">'
                f'{pc:.0f}% {lbl}</span></div>')

    def lots_html(v):
        v = _n(v)
        if v is None:
            return "—"
        cls = "up" if v > 0 else "down" if v < 0 else ""
        return f'<span class="{cls}">{v:+,.0f}</span>'

    # 估值與法人動向
    tw_rows = []
    for k, st in charts["stocks"].items():
        v = dsec(charts["valuation"], k)
        s = dsec(charts["instStocks"], k)
        vc = dsec(st, "valuation_context")
        h = st.get("history") or []
        last = _n(h[-1].get("close")) if h else None
        prev = _n(h[-2].get("close")) if len(h) > 1 else None
        chg = (last - prev) / prev * 100 if last and prev else None
        pe = v.get("pe") if v.get("pe") is not None else vc.get("pe")
        tip = (f' title="近 {vc.get("years_covered")} 年區間 {vc.get("pe_min")}–{vc.get("pe_max")}，'
               f'中位數 {vc.get("pe_median")}"') if vc.get("pe_median") else ""
        chg_s = (f' <span style="font-size:11px">({chg:+.2f}%)</span>' if chg is not None else "")
        cls = "up" if (chg or 0) > 0 else "down" if (chg or 0) < 0 else ""
        tw_rows.append(
            f'<tr><td><b>{esc(st.get("name"))}</b> <span style="color:var(--mut)">{esc(k)}</span></td>'
            f'<td style="color:var(--mut)">{esc(st.get("market") or "—")}</td>'
            f'<td class="{cls}">{f"{last:,.10g}" if last else "—"}{chg_s}</td>'
            f'<td{tip}>{dash_v(pe)}</td>'
            f'<td>{pe_bar(vc.get("pe_percentile"))}</td>'
            f'<td>{dash_v(v.get("pb"))}</td><td>{dash_v(v.get("dividend_yield"))}</td>'
            f'<td>{lots_html(s.get("foreign_lots"))}</td>'
            f'<td>{lots_html(s.get("trust_lots"))}</td>'
            f'<td>{lots_html(s.get("dealer_lots"))}</td></tr>')
    tblTW_html = "".join(tw_rows)

    # 技術指標總表（第一列加權指數）
    def tech_row(name, m):
        if not m:
            return (f'<tr><td><b>{esc(name)}</b></td>'
                    f'<td colspan="8" style="color:var(--mut)">指標樣本不足</td></tr>')
        stack = m.get("ma_stack") or "—"
        stack_h = (f'<span class="up">{esc(stack)}</span>' if stack == "多頭排列" else
                   f'<span class="down">{esc(stack)}</span>' if stack == "空頭排列" else esc(stack))
        return (f'<tr><td><b>{esc(name)}</b></td>'
                f'<td>{rsi_html(m.get("rsi14"))}</td><td>{stack_h}</td>'
                f'<td>{pct_html(m.get("bias20_pct"))}</td>'
                f'<td>{dash_v(m.get("atr_pct"))}</td><td>{dash_v(m.get("beta_vs_index"))}</td>'
                f'<td>{pct_html(m.get("ret_20d_pct"))}</td>'
                f'<td>{pct_html(m.get("drawdown_from_60d_high_pct"))}</td>'
                f'<td>{dash_v(m.get("vol_ratio"))}</td></tr>')
    tech_rows = []
    if charts["idxMetrics"]:
        tech_rows.append(tech_row("加權指數", charts["idxMetrics"]))
    for k, st in charts["stocks"].items():
        tech_rows.append(tech_row(f'{st.get("name")} {k}', dsec(st, "metrics")))
    tblTech_html = "".join(tech_rows)

    # 基本面表
    fund_rows = []
    for k, st in charts["stocks"].items():
        fx = dsec(charts["fund"], k)
        eps = _n(fx.get("eps_q"))
        eps_h = ("—" if eps is None else
                 f'{eps:.2f}' + (f' <span style="color:var(--mut);font-size:10.5px">'
                                 f'{esc(fx.get("eps_period"))}</span>' if fx.get("eps_period") else ""))
        ym = str(fx.get("rev_month") or "")
        ym_h = f"{ym[:-2]}/{ym[-2:]}" if ym.isdigit() and len(ym) in (5, 6) else (ym or "—")
        rev = _n(fx.get("rev_m_e"))
        fund_rows.append(
            f'<tr><td><b>{esc(st.get("name"))}</b> <span style="color:var(--mut)">{esc(k)}</span></td>'
            f'<td style="color:var(--mut)">{esc(fx.get("industry") or "—")}</td>'
            f'<td>{f"{rev:,.10g}" if rev is not None else "—"}</td>'
            f'<td>{pct_html(fx.get("rev_mom_pct"))}</td><td>{pct_html(fx.get("rev_yoy_pct"))}</td>'
            f'<td>{pct_html(fx.get("rev_ytd_yoy_pct"))}</td>'
            f'<td>{pct_html(fx.get("op_margin_pct"), sign=False)}</td>'
            f'<td class="{"down" if (eps or 0) < 0 else ""}">{eps_h}</td>'
            f'<td style="color:var(--mut)">{esc(ym_h)}</td></tr>')
    tblFund_html = "".join(fund_rows)

    # 幣種指標總表
    ct_rows = []
    by_id = {c.get("id"): c for c in charts["cryptoMkt"] if isinstance(c, dict)}
    ct_ids = list(dict.fromkeys([c.get("id") for c in charts["cryptoMkt"] if isinstance(c, dict)]
                                + list(charts["cryptoMetrics"])))
    for cid in ct_ids:
        c = by_id.get(cid) or {}
        m = dsec(charts["cryptoMetrics"], cid)
        px = _n(c.get("price"))
        px_h = ("—" if px is None else f"{px:,.0f}" if px >= 100 else f"{px:,.4g}")
        ct_rows.append(
            f'<tr><td><b>{esc(c.get("symbol") or cid)}</b></td><td>{px_h}</td>'
            f'<td>{pct_html(c.get("chg24h"))}</td><td>{pct_html(c.get("chg7d"), 1)}</td>'
            f'<td>{pct_html(c.get("chg30d"), 1)}</td>'
            f'<td>{rsi_html(m.get("rsi14"))}</td>'
            f'<td>{pct_html(m.get("drawdown_from_60d_high_pct"), 1)}</td>'
            f'<td>{dash_v(m.get("ann_vol_20d_pct"))}</td>'
            f'<td>{pct_html(c.get("ath_chg"), 1)}</td></tr>')
    tblCT_html = "".join(ct_rows)

    # 總經表
    macro_rows = []
    for tkr, m in charts["macro"].items():
        last = _n(m.get("last"))
        macro_rows.append(
            f'<tr><td>{esc(m.get("label") or tkr)}</td>'
            f'<td>{f"{last:,.10g}" if last is not None else "—"}</td>'
            f'<td>{pct_html(m.get("chg_pct"))}</td></tr>')
    tblMacro_html = "".join(macro_rows)

    # 隔夜時段拆解
    sess_rows = []
    sym_map = {c.get("id"): c.get("symbol") for c in charts["cryptoMkt"] if isinstance(c, dict)}
    for cid, sd in charts["session"].items():
        by = dsec(sd, "by_session_pct")
        cells = "".join(
            f'<td>{pct_html(by.get(z))}</td>' for z in ("亞洲", "歐洲", "美國"))
        sess_rows.append(f'<tr><td><b>{esc(sym_map.get(cid) or cid)}</b></td>{cells}</tr>')
    tblSess_html = "".join(sess_rows)

    # ---------- 集中度（台股與加密貨幣分開計算與呈現）----------
    def heatmap(con):
        """相關係數熱力圖：紅=正相關（同漲同跌）、綠=負相關，顏色越深越強。
        用染色表格實現——不依賴繪圖引擎，任何閱讀器都能顯示。"""
        mat = con.get("matrix") or {}
        keys = list(mat)
        if len(keys) < 3:
            return ""
        short = {k: str(k).split("(")[0][:5] for k in keys}
        head = "".join(
            f'<th style="font-size:10.5px;padding:5px 3px;color:var(--mut)">{esc(short[k])}</th>'
            for k in keys)
        body = []
        for a in keys:
            cells = []
            for b in keys:
                v = (mat.get(a) or {}).get(b)
                if a == b:
                    cells.append('<td style="background:#30363d;text-align:center;'
                                 'color:var(--mut);font-size:11px">1</td>')
                elif not isinstance(v, (int, float)):
                    cells.append('<td style="text-align:center;color:var(--mut)">—</td>')
                else:
                    alpha = 0.10 + 0.60 * min(abs(v), 1.0)
                    bg = (f"rgba(255,82,82,{alpha:.2f})" if v > 0
                          else f"rgba(38,166,154,{alpha:.2f})")
                    cells.append(f'<td style="background:{bg};text-align:center;'
                                 f'font-size:11.5px;padding:6px 3px">{v:.2f}</td>')
            body.append(f'<tr><td style="text-align:left;font-size:11.5px;'
                        f'white-space:nowrap;color:var(--mut)">{esc(short[a])}</td>'
                        + "".join(cells) + "</tr>")
        return (f'<h3>相關係數熱力圖（🔴 同漲同跌、🟢 反向對沖，越深越強）</h3>'
                f'<table style="border-collapse:collapse;min-width:420px">'
                f'<thead><tr><th></th>{head}</tr></thead>'
                f'<tbody>{"".join(body)}</tbody></table>')

    def con_panel(con, label):
        if not con.get("n_holdings"):
            return ""
        eff, n = con.get("effective_bets"), con["n_holdings"]
        dpct = con.get("diversification_pct") or 0
        tone = "var(--down)" if dpct < 40 else "var(--warn)" if dpct < 65 else "var(--up)"
        hi = "".join(
            f'<tr><td>{esc(p["a"])}</td><td>{esc(p["b"])}</td>'
            f'<td style="color:{"var(--down)" if (p["corr"] or 0) > .8 else "var(--warn)" if (p["corr"] or 0) > .6 else "var(--mut)"}">'
            f'{p["corr"]}</td></tr>' for p in con.get("highest_pairs", []))
        lo = "".join(f'<tr><td>{esc(p["a"])}</td><td>{esc(p["b"])}</td>'
                     f'<td style="color:var(--up)">{p["corr"]}</td></tr>'
                     for p in con.get("lowest_pairs", []))
        return f"""
<div class="panel">
  <h3 style="margin-top:0">{esc(label)}</h3>
  <div class="cards" style="margin-bottom:16px">
    <div class="card"><div class="card-label">實際持有標的</div>
      <div class="card-value">{n}</div></div>
    <div class="card"><div class="card-label">有效分散標的數</div>
      <div class="card-value" style="color:{tone}">{eff}</div>
      <div class="card-chg">扣掉互相連動後，真正獨立的注</div></div>
    <div class="card"><div class="card-label">分散效率</div>
      <div class="card-value" style="color:{tone}">{dpct}%</div></div>
    <div class="card"><div class="card-label">平均相關係數</div>
      <div class="card-value">{con['avg_correlation']}</div></div>
  </div>
  <div class="grid2">
    <div><h3>相關性最高的配對（風險：其實是同一注）</h3>
      <table><thead><tr><th>標的 A</th><th>標的 B</th><th>相關係數</th></tr></thead><tbody>{hi}</tbody></table></div>
    <div><h3>相關性最低的配對（真正的分散來源）</h3>
      <table><thead><tr><th>標的 A</th><th>標的 B</th><th>相關係數</th></tr></thead><tbody>{lo}</tbody></table></div>
  </div>
  {heatmap(con)}
  <p style="color:var(--mut);font-size:12.5px;margin-bottom:0">
  計算方式：近 90 個「共同交易日」的日報酬相關係數；有效分散標的數 = N ÷ (1 + (N−1)×平均相關)。
  台股與加密貨幣分開計算——兩者交易日曆（5 天 vs 7 天）與驅動因子不同，混算沒有統計意義。</p>
</div>"""

    con_tw = dsec(data, "concentration_tw") or dsec(data, "concentration")
    con_cr = dsec(data, "concentration_crypto")
    con = con_tw   # email 摘要沿用台股版
    # 高相關配對的「機制解讀」：不只給數字，還要講為什麼連動
    corr_reasons = ""
    cr_list = [r for r in dlist(an, "correlation_reasons") if isinstance(r, dict)]
    if cr_list:
        rows = "".join(
            f'<div class="ev"><div class="ev-t">{esc(r.get("pair"))}'
            f'<span class="tag">相關 {esc(r.get("corr"))}</span></div>'
            f'<p>{esc(r.get("reason"))}</p></div>' for r in cr_list)
        corr_reasons = (f'<div class="panel"><h3 style="margin-top:0">高相關配對 — 為什麼連動'
                        f'（機制解讀，非只是數學）</h3>{rows}'
                        f'<p style="color:var(--mut);font-size:12.5px;margin-bottom:0">'
                        f'相關係數只說「同漲同跌」，這裡解釋背後機制：同產業鏈上下游、'
                        f'同吃一個終端需求、同一個景氣 β、同樣對美元流動性與利率敏感等。'
                        f'知道機制才知道什麼情況下連動會斷裂。</p></div>')
    con_html = ""
    # 有集中度數據或有機制解讀，任一存在就要輸出（不要因為缺其中一個而整段吞掉）
    if con_tw.get("n_holdings") or con_cr.get("n_holdings") or corr_reasons:
        con_html = ("<h2>集中度 — 你以為你分散了嗎</h2>"
                    + (f'<div class="panel"><p style="font-size:14px;margin:0">'
                       f'{esc(an.get("concentration_warning", ""))}</p></div>'
                       if an.get("concentration_warning") else "")
                    + con_panel(con_tw, "台股自選股")
                    + con_panel(con_cr, "加密貨幣")
                    + corr_reasons)

    # ---------- 未來事件 ----------
    ev = dlist(an, "events_ahead") or [
        {"date": e.get("date"), "days_ahead": e.get("days_ahead"), "event": e.get("event"),
         "impact": "台股", "why": e.get("why")}
        for e in dlist(data, "events") if isinstance(e, dict)]
    ev_html = "".join(
        f'<div class="ev"><div class="ev-d">{esc(e.get("date"))}'
        f'<span class="ev-in">{esc(e.get("days_ahead"))} 天後</span></div>'
        f'<div class="ev-t">{esc(e.get("event"))}<span class="tag">{esc(e.get("impact"))}</span></div>'
        f'<p>{esc(e.get("why"))}</p></div>' for e in ev if isinstance(e, dict))

    # ---------- 紅隊 ----------
    rt = dsec(an, "red_team")
    rt_html = ""
    if rt:
        rt_html = f"""
<h2>紅隊 — 攻擊我自己的結論</h2>
<div class="panel redteam">
  <h3>我今天的主要結論</h3><p>{esc(rt.get('target'))}</p>
  <h3>最強的反方論證</h3><p>{esc(rt.get('strongest_counter'))}</p>
  <h3>什麼會證明我是錯的</h3><p>{esc(rt.get('what_would_prove_me_wrong'))}</p>
  <h3>自我攻擊後的信心</h3><p>{esc(rt.get('my_confidence_after'))}</p>
</div>"""

    # ---------- 幣圈衍生品表 ----------
    deriv = dsec(d_cr, "derivatives")
    dv_rows = "".join(
        f'<tr><td><b>{esc(d.get("symbol"))}</b></td>'
        f'<td class="{"up" if (d.get("funding_rate_pct") or 0) > 0 else "down"}">'
        f'{d.get("funding_rate_pct", "—")}%</td>'
        f'<td class="{"up" if (d.get("funding_annualized_pct") or 0) > 0 else "down"}">'
        f'{d.get("funding_annualized_pct", "—")}%</td>'
        f'<td class="{"up" if (d.get("oi_chg_7d_pct") or 0) > 0 else "down"}">'
        f'{pct(d.get("oi_chg_7d_pct"), 1)}</td>'
        f'<td>{d.get("long_short_ratio", "—")}</td></tr>'
        for d in deriv.values() if isinstance(d, dict))

    stable = dsec(d_cr, "stablecoins")
    stable_usd = fnum(stable.get("total_usd"))
    breadth = dsec(d_tw, "breadth")

    # ---------- 設定的幣種 vs 實際有資料的幣種（缺了要明講，不是默默少一條線）----------
    cfg_ids = [str(x) for x in dlist(dsec(data, "config"), "crypto")]
    sym_of = {c.get("id"): c.get("symbol") for c in charts["cryptoMkt"]
              if isinstance(c, dict) and c.get("id")}
    _nm = lambda cid: sym_of.get(cid) or str(cid).upper()
    miss_hist = [_nm(i) for i in cfg_ids if not charts["cryptoHist"].get(i)]
    miss_4h = [_nm(i) for i in cfg_ids if not charts["crypto4h"].get(i)]

    def missnote(missing, label):
        if not missing:
            return ""
        return (f'<p class="missnote">⚠ 設定要求分析的幣種中，{esc("、".join(missing))} '
                f'今日{esc(label)}資料所有來源皆抓取失敗，未能繪入此圖。</p>')

    # ---------- 開門見山：兩市場的標的結論總表（放報告最頂端）----------
    def verdict_rows(items, key_id, key_sym):
        rows = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            sig = str(it.get("signal") or "中性")
            one = it.get("one_line") or str(it.get("analysis") or "")[:38]
            rng = it.get("expected_range") if isinstance(it.get("expected_range"), dict) else {}
            lo, hi = fnum(rng.get("low")), fnum(rng.get("high"))
            rng_txt = (f"{lo:,.2f} – {hi:,.2f}".replace(".00", "")
                       if lo is not None and hi is not None else "—")
            name = esc(it.get(key_sym) or "")
            code = esc(it.get(key_id) or "")
            label = f"{name} <span style='color:var(--mut);font-size:11px'>{code}</span>" \
                if key_id != key_sym and code and code != name else name
            rows.append(
                f'<tr><td>{label}</td>'
                f'<td><span class="badge {sig_class(sig)}">{esc(sig)}</span></td>'
                f'<td style="text-align:left">{esc(one)}</td>'
                f'<td style="white-space:nowrap">{rng_txt}</td></tr>')
        return "".join(rows)

    v_tw = verdict_rows(dlist(tw, "stocks"), "code", "name")
    v_cr = verdict_rows(dlist(cr, "coins"), "id", "symbol")
    verdict_html = ""
    if v_tw or v_cr:
        def vpanel(rows, title, rng_label):
            if not rows:
                return ""
            return (f'<div class="panel"><h3 style="margin-top:0">{title}</h3>'
                    f'<table><thead><tr><th>標的</th><th>訊號</th>'
                    f'<th style="text-align:left">一句話結論</th><th>{rng_label}</th></tr></thead>'
                    f'<tbody>{rows}</tbody></table></div>')
        verdict_html = (
            '<h2 id="sec-verdict" style="margin-top:26px">開門見山 — 今日結論總覽</h2>'
            + vpanel(v_tw, "🇹🇼 台股標的", "下一交易日預期區間")
            + vpanel(v_cr, "₿ 加密貨幣標的", "未來 24 小時預期區間")
            + '<p class="chart-note">訊號與區間每天會被記分卡驗證（詳見「預測記分卡」）；'
              '完整依據、風險量級與反方論證在下方各市場章節。</p>')

    # ---------- 台股休市橫幅 ----------
    market_open = data.get("tw_market_open_today")
    tw_as_of = data.get("tw_data_as_of") or (idx[-1].get("date") if idx else "—")
    closed_banner = "" if market_open in (None, True) else (
        f'<div class="warn">🛌 今日台股休市（週末／假日）。以下台股區塊顯示的是最後交易日 '
        f'<b>{esc(tw_as_of)}</b> 的資料；休市日不記錄台股預測，回測不受污染。</div>')

    # ---------- 社群輿論 ----------
    soc = dsec(data, "social")
    an_soc = dsec(an, "social_sentiment")
    ptt_rows = "".join(
        f'<tr><td style="text-align:left"><a href="{esc(p.get("url"))}" target="_blank" '
        f'style="color:var(--tx);text-decoration:none">{esc(p.get("title"))}</a></td>'
        f'<td>{esc(p.get("push", ""))}</td></tr>'
        for p in dlist(soc, "ptt_stock")[:10] if isinstance(p, dict))
    def _soc_rows(key, score_key):
        rows = []
        for p in dlist(soc, key)[:10]:
            if not isinstance(p, dict):
                continue
            sub_tag = (f'<span class="tag">r/{esc(p.get("sub"))}</span>'
                       if p.get("sub") else "")
            rows.append(
                f'<tr><td style="text-align:left"><a href="{esc(p.get("url"))}" target="_blank" '
                f'style="color:var(--tx);text-decoration:none">{esc(p.get("title"))}</a>{sub_tag}</td>'
                f'<td>{esc(p.get(score_key, ""))}</td></tr>')
        return "".join(rows)

    rdt_rows = _soc_rows("reddit_crypto", "score")
    rdt_us_rows = _soc_rows("reddit_us_stocks", "score")
    m01_rows = _soc_rows("mobile01", "push")
    cp_rows = _soc_rows("cryptopanic", "score")
    trend_tags = " ".join(f'<span class="tag">{esc(t.get("symbol"))}</span>'
                          for t in dlist(soc, "trending_coins") if isinstance(t, dict))
    st_tags = " ".join(f'<span class="tag">{esc(t.get("symbol"))}</span>'
                       for t in dlist(soc, "stocktwits_trending") if isinstance(t, dict))
    # 每幣看多投票（CoinGecko 社群投票）
    cs = dsec(soc, "coin_sentiment")
    vote_tags = " ".join(
        f'<span class="tag">{esc(v.get("symbol") or k)} '
        f'<b class="{"up" if (v.get("vote_up_pct") or 0) >= 60 else "down" if (v.get("vote_up_pct") or 50) < 40 else ""}">'
        f'{round(v["vote_up_pct"])}%</b></span>'
        for k, v in cs.items()
        if isinstance(v, dict) and isinstance(v.get("vote_up_pct"), (int, float)))
    social_html = ""
    if ptt_rows or rdt_rows or rdt_us_rows or m01_rows or cp_rows or an_soc:
        social_html = f"""
<h2 id="sec-social">社群輿論（台灣 × 國際）</h2>
<div class="panel">
  {f'<h3>台股輿論解讀</h3><p>{esc(an_soc.get("tw"))}</p>' if an_soc.get('tw') else ''}
  {f'<h3>幣圈輿論解讀（含國際，中英對照）</h3><p>{esc(an_soc.get("crypto"))}</p>' if an_soc.get('crypto') else ''}
  {f'<h3>美股/國際輿論解讀（中英對照）</h3><p>{esc(an_soc.get("global"))}</p>' if an_soc.get('global') else ''}
  {f'<h3>輿論給今天的啟示</h3><p style="color:var(--acc)">{esc(an_soc.get("read"))}</p>' if an_soc.get('read') else ''}
  {f'<h3>搜尋趨勢幣（散戶 FOMO 溫度計）</h3><p>{trend_tags}</p>' if trend_tags else ''}
  {f'<h3>各幣社群看多比例（CoinGecko 投票）</h3><p>{vote_tags}</p>' if vote_tags else ''}
  {f'<h3>StockTwits 美股熱議標的</h3><p>{st_tags}</p>' if st_tags else ''}
  <div class="grid2">
    {f'<div><h3>PTT Stock 熱門（推文數）</h3><table><tbody>{ptt_rows}</tbody></table></div>' if ptt_rows else ''}
    {f'<div><h3>Mobile01 投資與理財 最新討論</h3><table><tbody>{m01_rows}</tbody></table></div>' if m01_rows else ''}
    {f'<div><h3>Reddit r/CryptoCurrency 熱門（讚數）</h3><table><tbody>{rdt_rows}</tbody></table></div>' if rdt_rows else ''}
    {f'<div><h3>CryptoPanic 幣圈輿論聚合</h3><table><tbody>{cp_rows}</tbody></table></div>' if cp_rows else ''}
    {f'<div><h3>Reddit 美股板熱門（r/stocks + r/wallstreetbets）</h3><table><tbody>{rdt_us_rows}</tbody></table></div>' if rdt_us_rows else ''}
  </div>
  <p style="color:var(--mut);font-size:12.5px;margin-bottom:0">
  <b>直接抓取的來源</b>：PTT Stock、Mobile01 投資與理財（台）；Reddit、CryptoPanic、
  CoinGecko 搜尋趨勢與社群投票（幣）；StockTwits（美股）——皆免費公開，抓取時間＝報告產出時。<br>
  <b>由 Claude 搜尋覆蓋的來源</b>（無免費 API，改以每日 WebSearch 摘要）：股市爆料同學會(CMoney)、
  Yahoo 股市個股討論、玩股網（台）；Kaito AI 注意力榜、Santiment、LunarCrush、CoinMarketCap（幣），
  重點會寫進上方解讀段落並附出處。<br>
  英文原文列於表中，重點由解讀段落翻成中文（中英對照）。
  輿論是「反向與確認指標的混合體」：極端一致的樂觀常見於頭部、極端悲觀常見於底部。</p>
</div>"""

    html_doc = f"""<!DOCTYPE html>
<html lang="zh-Hant"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} · {today}</title>
<style>
:root{{--bg:#0d1117;--panel:#161b22;--line:#262d38;--tx:#e6edf3;--mut:#8b949e;
--up:#ff5252;--down:#26a69a;--acc:#58a6ff;--warn:#f0b429}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--tx);font:15px/1.7 -apple-system,"Noto Sans TC","PingFang TC",sans-serif}}
.wrap{{max-width:1180px;margin:0 auto;padding:24px 18px 80px}}
header{{border-bottom:1px solid var(--line);padding-bottom:18px;margin-bottom:26px}}
h1{{margin:0;font-size:26px;letter-spacing:.5px}}
.sub{{color:var(--mut);font-size:13px;margin-top:6px}}
.headline{{margin-top:18px;font-size:20px;font-weight:600;color:var(--acc);line-height:1.5}}
.regime{{display:inline-block;margin-top:10px;padding:4px 12px;border:1px solid var(--acc);
border-radius:999px;font-size:13px;color:var(--acc)}}
h2{{font-size:19px;margin:38px 0 14px;padding-left:10px;border-left:3px solid var(--acc)}}
h2.part{{font-size:23px;margin-top:54px;padding:10px 14px;border-left:5px solid var(--acc);
background:linear-gradient(90deg,rgba(88,166,255,.12),transparent);border-radius:0 8px 8px 0}}
.nodata{{display:flex;align-items:center;justify-content:center;text-align:center;
color:var(--mut);border:1px dashed var(--line);border-radius:8px;font-size:13.5px;padding:14px}}
.missnote{{color:var(--warn);font-size:12.5px;margin:8px 0 0}}
.chart-note{{color:var(--mut);font-size:12px;margin:8px 0 0;line-height:1.6}}
h3{{font-size:15px;color:var(--mut);margin:22px 0 8px;font-weight:600}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}}
.card{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px}}
.card-label{{font-size:12px;color:var(--mut)}}
.card-value{{font-size:21px;font-weight:700;margin-top:4px}}
.card-chg{{font-size:13px;margin-top:2px}}
.up{{color:var(--up)}} .down{{color:var(--down)}}
.panel{{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px;margin-bottom:16px}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:16px}}
@media(max-width:820px){{.grid2{{grid-template-columns:1fr}}}}
.chart-box{{position:relative;height:280px}}
ul{{padding-left:20px;margin:8px 0}} li{{margin:6px 0}}
.items{{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:14px}}
.item{{background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--mut);
border-radius:10px;padding:14px}}
.item.bull{{border-left-color:var(--up)}} .item.bear{{border-left-color:var(--down)}}
.item-head{{display:flex;justify-content:space-between;align-items:baseline}}
.item-name{{font-weight:700;font-size:16px}}
.item-code{{color:var(--mut);font-size:12px;margin-left:6px}}
.mkt{{font-size:10px;margin-left:6px;padding:1px 6px;border-radius:4px;
background:#21262d;color:var(--mut);vertical-align:middle}}
.src{{display:block;margin-top:6px;font-size:11px;color:#5a6472}}
.item-price{{font-weight:600;margin-right:8px}}
.badge{{font-size:11px;padding:2px 8px;border-radius:999px;background:#30363d;color:var(--mut)}}
.badge.bull{{background:rgba(255,82,82,.15);color:var(--up)}}
.badge.bear{{background:rgba(38,166,154,.15);color:var(--down)}}
.chg{{font-size:13px;margin:2px 0 8px}}
.item-analysis{{margin:8px 0;font-size:14px}}
.item-metrics{{margin:8px 0;padding:8px 10px;background:#0d1117;border-radius:6px;
font-size:12.5px;color:#9aa4b0;line-height:1.6}}
.item-metrics strong{{color:var(--acc)}}
.item-risk{{margin:0;font-size:12.5px;color:var(--mut)}}
.news-item{{border-bottom:1px solid var(--line);padding:12px 0}}
.news-item:last-child{{border:0}}
.news-item a{{color:var(--acc);text-decoration:none;font-weight:600}}
.news-item p{{margin:5px 0 0;font-size:13.5px;color:var(--mut)}}
.tag{{font-size:11px;margin-left:8px;padding:2px 7px;border-radius:4px;background:#30363d;color:var(--mut)}}
.scens{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}}
@media(max-width:820px){{.scens{{grid-template-columns:1fr}}}}
.scen{{background:var(--panel);border:1px solid var(--line);border-top:3px solid var(--mut);
border-radius:10px;padding:14px}}
.scen.bull{{border-top-color:var(--up)}} .scen.bear{{border-top-color:var(--down)}}
.scen.base{{border-top-color:var(--acc)}}
.scen-h{{font-weight:600;margin-bottom:6px}}
.scen p{{margin:0;font-size:13.5px;color:var(--mut)}}
table{{width:100%;border-collapse:collapse;font-size:13.5px}}
th,td{{padding:8px 10px;text-align:right;border-bottom:1px solid var(--line)}}
th:first-child,td:first-child{{text-align:left}}
th{{color:var(--mut);font-weight:600;font-size:12px}}
.warn{{background:rgba(240,180,41,.12);border:1px solid rgba(240,180,41,.4);color:var(--warn);
padding:10px 14px;border-radius:8px;font-size:13px;margin-bottom:12px}}
.warn.err{{background:rgba(38,166,154,.12);border-color:rgba(38,166,154,.4);color:var(--down)}}
details{{margin-top:10px}}
summary{{cursor:pointer;color:var(--mut);font-size:13px;outline:none}}
.redteam{{border-left:3px solid var(--warn)}}
.redteam h3{{color:var(--warn)}}
.ev{{border-bottom:1px solid var(--line);padding:11px 0}}
.ev:last-child{{border:0}}
.ev-d{{font-size:12px;color:var(--mut)}}
.ev-in{{margin-left:8px;padding:1px 7px;border-radius:4px;background:#30363d;color:var(--acc);font-size:11px}}
.ev-t{{font-weight:600;margin-top:3px}}
.ev p{{margin:4px 0 0;font-size:13px;color:var(--mut)}}
.disc{{margin-top:50px;padding-top:16px;border-top:1px solid var(--line);
color:var(--mut);font-size:12px;line-height:1.6}}
/* ── 手機閱讀體驗 ── */
html{{scroll-behavior:smooth}}
.panel{{overflow-x:auto}}
.qnav{{position:sticky;top:0;z-index:50;display:flex;gap:8px;overflow-x:auto;
padding:10px 2px;margin:0 -2px 6px;background:rgba(13,17,23,.96);
-webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px);border-bottom:1px solid var(--line)}}
.qnav a{{flex:0 0 auto;padding:7px 14px;border:1px solid var(--line);border-radius:999px;
color:var(--tx);text-decoration:none;font-size:13.5px;background:var(--panel);white-space:nowrap}}
.qnav::-webkit-scrollbar{{display:none}}
@media(max-width:640px){{
  body{{font-size:16.5px;line-height:1.75}}
  h1{{font-size:22px}} h2{{font-size:19px}} h2.part{{font-size:21px}}
  table{{font-size:14px}} th,td{{padding:9px 8px}}
  .chart-note{{font-size:13px}} .missnote{{font-size:13px}}
  .card-value{{font-size:20px}} .item-analysis{{font-size:15px}}
  .item-risk,.item-metrics{{font-size:13.5px}}
  .wrap{{padding:14px 12px 70px}}
}}
</style></head><body><div class="wrap">

<nav class="qnav">
  <a href="#sec-verdict">📌 結論</a><a href="#sec-tw">🇹🇼 台股</a>
  <a href="#sec-crypto">₿ 加密</a><a href="#sec-macro">🌐 總經</a>
  <a href="#sec-social">💬 輿論</a><a href="#sec-score">🎯 記分卡</a>
  <a href="#sec-news">📰 新聞</a>
</nav>

<header>
  <h1>{esc(title)}</h1>
  <div class="sub">{today} · 產出時間 {esc(data.get('generated_at','')[:16].replace('T',' '))} (UTC+8)</div>
  <div class="headline">{esc(an.get('headline', '（分析尚未產出）'))}</div>
  {f'<div class="regime">市場狀態：{esc(regime.get("label"))} · 信心度 {esc(regime.get("confidence"))}</div>' if regime else ''}
</header>

{err_html}

{verdict_html}

<h2>今日重點</h2>
<div class="panel"><ul>{tldr}</ul>
{f'<h3>為什麼是這個判斷</h3><p>{esc(regime.get("reasoning"))}</p>' if regime.get('reasoning') else ''}
{f'<h3>自我檢討</h3><p style="color:var(--mut)">{esc(an.get("self_review"))}</p>' if an.get('self_review') else ''}
{f'<h3>自我修正（依據歷史命中率自動要求的調整）</h3><p style="color:var(--warn)">{esc(an.get("self_correction"))}</p>' if an.get('self_correction') else ''}
</div>

<h2>情境推演</h2>
<div class="scens">{scen}</div>

<h2 id="sec-tw" class="part">第一部分 · 台股</h2>
{closed_banner}
<div class="cards">{cards_html(tw_cards)}</div>
<p class="chart-note">台股資料截至最後交易日 {esc(tw_as_of)}（每日 08:00 台北時間抓取，內容為前一交易日收盤後資料）。</p>
<div class="grid2">
  <div class="panel"><h3>加權指數 · 均線</h3>
    {chart_or_msg('cIndex', bool(charts['index']), '加權指數今日所有資料來源抓取失敗，無法繪製均線圖')}
    <p class="chart-note">藍線＝收盤指數；黃線 MA20＝近 20 個交易日均價（月線）；紫線 MA60＝季線。收盤在均線之上且均線向上，代表趨勢偏多。</p></div>
  <div class="panel"><h3>三大法人買賣超（億元）</h3>
    {chart_or_msg('cInst', bool(charts['inst']), '三大法人買賣超今日資料來源失敗')}
    <p class="chart-note">Y 軸＝當日買賣超金額（億元，正＝買超、負＝賣超）。外資連續大額買/賣超通常是中期方向的主要推手。</p></div>
</div>
<div class="grid2">
  <div class="panel"><h3>三大法人台指期未平倉淨口數</h3>
    {chart_or_msg('cFut', bool(charts['futOI']), '台指期未平倉今日資料來源失敗（期交所）')}
    {f'<p class="missnote">ℹ 目前只有 {len(charts["futOI"])} 天資料：期交所歷史下載端點對雲端主機不穩，現由官方 OpenAPI 備援「每日一筆」累積中，約兩週後即為完整 10 日曲線。</p>' if 0 < len(charts['futOI']) < 5 else ''}
    <p class="chart-note">Y 軸＝淨未平倉口數（正＝淨多單、負＝淨空單）。外資期貨淨部位翻正/翻負，常領先現貨動作。</p></div>
  <div class="panel"><h3>自選股相對強弱（起點＝100）</h3>
    {chart_or_msg('cRel', bool(charts['stocks']), '個股日 K 今日資料來源失敗')}
    <p class="chart-note">Y 軸＝指數化價格：每檔股票以其可取得的第一天收盤價當 100，之後按漲跌幅累積。線在 100 之上＝期間累積上漲；比虛線（加權指數）高＝跑贏大盤。不同股票起始日不同時，以各自最早可得日為基準。</p></div>
</div>
{f'''<div class="panel"><h3>市場寬度</h3>
<div class="cards" style="margin-bottom:12px">
  <div class="card"><div class="card-label">上漲家數</div><div class="card-value up">{breadth.get('advancing')}</div></div>
  <div class="card"><div class="card-label">下跌家數</div><div class="card-value down">{breadth.get('declining')}</div></div>
  <div class="card"><div class="card-label">上漲比例</div><div class="card-value">{hr_txt(breadth.get('pct_advancing'))}</div></div>
  <div class="card"><div class="card-label">前20大成交值占比</div><div class="card-value">{hr_txt(breadth.get('top20_turnover_share_pct'))}</div>
    <div class="card-chg">越高代表資金越集中</div></div>
</div>
<p style="font-size:14px">{esc(tw.get('breadth'))}</p></div>''' if breadth else ''}

<div class="panel">
  <h3>盤勢分析</h3><p>{esc(tw.get('summary'))}</p>
  <h3>籌碼面</h3><p>{esc(tw.get('chips'))}</p>
  <h3>技術面</h3><p>{esc(tw.get('technical'))}</p>
  {f"<h3>關鍵價位</h3><p>支撐 <b>{esc(tw.get('key_levels',{}).get('support'))}</b> · 壓力 <b>{esc(tw.get('key_levels',{}).get('resistance'))}</b><br><span style='color:var(--mut);font-size:13px'>{esc(tw.get('key_levels',{}).get('note'))}</span></p>" if tw.get('key_levels') else ''}
</div>
<h3>自選股</h3>
<div class="items">{stock_cards}</div>
<div class="panel" style="margin-top:16px"><h3>估值與法人動向</h3>
<table><thead><tr><th>標的</th><th>市場</th><th>收盤</th><th>本益比</th>
<th>PE 歷史百分位</th><th>股價淨值比</th><th>殖利率%</th>
<th>外資(張)</th><th>投信(張)</th><th>自營(張)</th></tr></thead><tbody>{tblTW_html}</tbody></table>
<p style="color:var(--mut);font-size:12.5px;margin-bottom:0">
「本益比 24 倍」是貴還是便宜？要看它在自己歷史分布的位置。
百分位 90 = 比過去 90% 的時間都貴。<b>灰色 = 歷史樣本不足</b>，請執行一次
<code style="color:var(--acc)">python scripts/backfill_pe.py</code> 回補。<br>
<b>計算方式</b>：本益比＝股價 ÷ 近四季每股盈餘（虧損時無值）；股價淨值比＝股價 ÷ 每股淨值；
殖利率＝最近年度現金股利 ÷ 股價；PE 歷史百分位＝目前本益比在該股近三年每日本益比分布中的位置。<br>
<b>資料來源</b>：估值＝證交所 BWIBBU（上市）／櫃買中心個股本益比檔（上櫃），為最近交易日盤後資料；
法人買賣超＝證交所 T86／櫃買三大法人日報，單位「張」（1 張＝1,000 股）；收盤價＝個股日 K 來源（見文末稽核）。
異常值（如欄位錯位、髒資料）會被防呆規則濾除而顯示「—」。</p></div>

<div class="panel" style="margin-top:16px"><h3>技術指標與風險量級總表</h3>
<table><thead><tr><th>標的</th><th>RSI14</th><th>均線排列</th><th>20日乖離%</th>
<th>日均波動(ATR%)</th><th>β(對大盤)</th><th>20日報酬%</th><th>距60日高點%</th><th>量能比</th></tr></thead>
<tbody>{tblTech_html}</tbody></table>
<p style="color:var(--mut);font-size:12.5px;margin-bottom:0">
RSI&gt;70 過熱、&lt;30 超賣；乖離＝收盤偏離月線幅度；ATR%＝正常一天約會動多少（風險量級）；
β&gt;1 比大盤敏感；量能比&gt;1.5 代表出量。第一列「加權指數」為對照基準。<br>
<b>計算方式</b>：RSI14＝14 日相對強弱指標；均線排列＝MA5/MA20/MA60 的相對位置（5&gt;20&gt;60 為多頭排列）；
20日乖離%＝(收盤 − MA20) ÷ MA20；ATR%＝14 日平均真實波幅 ÷ 收盤；
β＝近 60 個「共同交易日」個股與加權指數日報酬的迴歸斜率（樣本短，僅供參考）；
20日報酬%＝近 20 個交易日累積漲跌；量能比＝當日成交量 ÷ 前 20 日均量。<br>
<b>資料來源</b>：個股與指數日 K（證交所／櫃買中心，備援 Yahoo Finance），所有指標由系統程式計算，非人工填寫。</p></div>

<div class="panel" style="margin-top:16px"><h3>基本面 — 營收動能與獲利</h3>
<table><thead><tr><th>標的</th><th>產業</th><th>當月營收(億)</th><th>月增%</th>
<th>年增%</th><th>累計年增%</th><th>營益率%</th><th>EPS(元/累計)</th><th>資料月份</th></tr></thead>
<tbody>{tblFund_html}</tbody></table>
<p style="color:var(--mut);font-size:12.5px;margin-bottom:0">
小型股的營收動能常比技術指標更早說話：<span class="up">年增率連月加速</span>是最有力的多方證據；
<span class="down">營收衰退＋本益比在歷史高檔</span>是雙重警訊。<br>
<b>資料來源</b>：證交所／櫃買中心 OpenAPI「每月營業收入彙總表」（每月 10 日前公布上月，
上市/上櫃兩邊的官方更新時點可能差幾天，故「資料月份」欄可能不同步）與「綜合損益彙總表」（季報）。<br>
<b>營益率</b>＝累計營業利益 ÷ 累計營業收入（本業賺錢效率，越高越好；金融業無此欄屬正常）；
<b>EPS 為年初至該季的「累計」基本每股盈餘</b>（Q2 表＝上半年累計），旁邊小字為所屬期間。
單一資料集當日抓取失敗時，缺漏欄位自動沿用前一日快取。</p></div>

<h2 id="sec-crypto" class="part">第二部分 · 加密貨幣</h2>
<div class="cards">{cards_html(cr_cards)}</div>
<p class="chart-note">加密貨幣 24 小時交易，以下為報告產出時的即時資料（台北時間）。</p>
<div class="grid2">
  <div class="panel"><h3>近 7 日相對走勢 — 4 小時一根（台北時間）</h3>
    {chart_or_msg('c4h', bool(charts['crypto4h']), '4 小時線今日所有資料來源抓取失敗')}
    {missnote(miss_4h, '4 小時線')}
    <p class="chart-note">X 軸＝台北時間（每 4 小時一個點）；Y 軸＝指數化價格：每個幣以 7 天前的價格當 100，
    之後按漲跌幅累積，讓價格差上萬倍的 BTC 與 DOGE 能放在同一張圖比較相對強弱。
    例：線在 105＝這 7 天累積上漲 5%。幣圈 24 小時交易——這張圖看得到你睡覺時（歐美盤）是誰在推動。</p></div>
  <div class="panel"><h3>近 90 日相對走勢（起點＝100）</h3>
    {chart_or_msg('cCrypto', bool(charts['cryptoHist']), '日線今日所有資料來源抓取失敗')}
    {missnote(miss_hist, '日線')}
    <p class="chart-note">Y 軸＝指數化價格：每個幣以 90 天前價格當 100。線在 100 之上＝這 90 天累積上漲；
    兩條線的差距＝相對強弱。這張圖比的是「漲跌幅」，不是價格本身。</p></div>
</div>
<div class="grid2">
  <div class="panel"><h3>恐懼貪婪指數</h3>
    {chart_or_msg('cFng', bool(charts['fng']), '恐懼貪婪指數今日資料來源失敗')}
    <p class="chart-note">Y 軸＝0（極度恐懼）～100（極度貪婪）。極端值常是反向訊號。</p></div>
  <div class="panel"><h3>隔夜時段拆解（近 24 小時）</h3>
    {('<table><thead><tr><th>幣種</th><th>亞洲盤</th><th>歐洲盤</th><th>美國盤</th></tr></thead>'
      '<tbody>' + tblSess_html + '</tbody></table>') if charts['session'] else
     '<div class="nodata" style="height:auto;padding:24px"><div>⚠ 今日 4 小時 K 線不足，無法拆解隔夜時段。</div></div>'}
    <p style="color:var(--mut);font-size:12px;margin:10px 0 0">
    數字＝該時段（台北時間 亞洲 08–16 / 歐洲 16–24 / 美國 00–08）內的累積漲跌幅%。
    亞洲盤帶動的漲勢持續性通常較弱；美國盤（機構時段）帶動的通常較有續航力。</p></div>
</div>
<div class="panel">
  <h3>市場分析</h3><p>{esc(cr.get('summary'))}</p>
  {f'<h3>隔夜復盤（你睡覺的時候發生了什麼）</h3><p>{esc(cr.get("overnight"))}</p>' if cr.get('overnight') else ''}
  <h3>資金面</h3><p>{esc(cr.get('flows'))}</p>
  {f'<h3>穩定幣總市值（場外待進場資金）</h3><p>${stable_usd/1e9:.1f}B — {esc(stable.get("note"))}</p>' if stable_usd else ''}
</div>
{f'''<div class="panel"><h3>衍生品 — 幣圈真正的籌碼面</h3>
<p style="font-size:14px">{esc(cr.get('derivatives'))}</p>
<table style="margin-top:10px"><thead><tr><th>幣種</th><th>資金費率</th><th>年化</th>
<th>未平倉7日變化</th><th>多空持倉比</th></tr></thead><tbody>{dv_rows}</tbody></table>
<p style="color:var(--mut);font-size:12.5px;margin-bottom:0">
資金費率為正 = 做多要付錢給做空，多方擁擠（年化 &gt;30% 通常過熱）；為負則相反。<br>
未平倉暴增 + 價格橫盤 = 槓桿堆積，連環清算風險升高。</p></div>''' if deriv else ''}

<div class="panel"><h3>幣種指標總表</h3>
<table><thead><tr><th>幣種</th><th>價格(USD)</th><th>24h%</th><th>7日%</th><th>30日%</th>
<th>RSI14</th><th>距60日高點%</th><th>年化波動%</th><th>距歷史高點%</th></tr></thead>
<tbody>{tblCT_html}</tbody></table>
<p style="color:var(--mut);font-size:12.5px;margin-bottom:0">
一張表看完所有幣的動能（24h/7日/30日）、技術位置（RSI、距高點回落）與風險量級（年化波動率）。</p></div>
<div class="items">{coin_cards}</div>

<h2 id="sec-macro" class="part">第三部分 · 總經 × 跨市場</h2>
<div class="panel">
  {chart_or_msg('cMacro', bool(charts['macro']), '總經指標今日所有資料來源（yfinance / Stooq / Yahoo API）抓取失敗', height=300)}
  <p class="chart-note">Y 軸＝指數化（各指標以 120 個交易日前＝100），用相對變化把股指、利率、匯率、原物料放在同一張圖比較。</p>
</div>
<div class="panel">
  <h3>總經環境</h3><p>{esc(an_macro.get('summary'))}</p>
  <h3>傳導鏈</h3><p>{esc(an_macro.get('cross_market'))}</p>
</div>
{('<div class="panel"><table><thead><tr><th>指標</th><th>最新</th><th>日變動</th></tr></thead>'
  '<tbody>' + tblMacro_html + '</tbody></table></div>') if charts['macro'] else
 '<div class="panel nodata" style="height:auto"><div>⚠ 總經指標表格今日無資料（來源失敗），已略過。</div></div>'}

{social_html}

{sc_html}

{con_html}

<h2 id="sec-news">新聞面（近 3 天 · 含國際外電，中英對照）</h2>
<div class="panel">{news or '<p style="color:var(--mut)">近 3 天無重大新聞</p>'}
<p style="color:var(--mut);font-size:12px;margin-bottom:0">
僅收錄最近 3 天內的新聞；英文外電附中文翻譯標題（灰字為原文）。來源連結可點擊查證。</p></div>

{f'<h2>未來兩週事件</h2><div class="panel">{ev_html}</div>' if ev_html else ''}

{rt_html}

<h2>今天盯這些</h2>
<div class="panel"><ul>{watch}</ul></div>

<h2>資料來源稽核</h2>
<div class="panel">
<p style="color:var(--mut);font-size:13px;margin-top:0">
每一項資料都有多個來源可用，主來源異常時自動切換備援。下表是今天實際採用的來源。</p>
<details><summary>展開查看（{len(prov)} 項）</summary>
<table style="margin-top:10px"><thead><tr><th>資料項目</th><th style="text-align:left">實際採用來源</th></tr></thead>
<tbody>{prov_rows}</tbody></table>
</details>
</div>

<div class="disc">
資料來源：台灣證券交易所、證券櫃檯買賣中心、台灣期貨交易所、CoinGecko、CoinCap、Binance、Alternative.me、Yahoo Finance、Stooq。
分析由 Claude 依上述資料自動產出，可能有誤或遺漏；
{esc(an.get('data_caveats', ''))}<br>
本報告僅為資訊整理與分析，不構成任何投資建議或要約。投資決策與風險由您自行承擔。
</div>
</div>

</body></html>"""

    out = os.path.join(RDIR, f"report_{today}.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html_doc)
    # latest 副本，方便固定連結
    with open(os.path.join(RDIR, "latest.html"), "w", encoding="utf-8") as f:
        f.write(html_doc)

    # ---------- Email 摘要（信箱不跑 JS，用純表格）----------
    def row(name, code, price, chg, sig, txt):
        col = "#c62828" if (chg or 0) > 0 else "#00796b"
        return (f'<tr><td style="padding:10px;border-bottom:1px solid #eee">'
                f'<b>{esc(name)}</b> <span style="color:#999;font-size:12px">{esc(code)}</span><br>'
                f'<span style="color:{col};font-weight:600">{esc(f"{price:,.2f}" if isinstance(price,(int,float)) else "—")} '
                f'({pct(chg)})</span> · <span style="font-size:12px;color:#666">{esc(sig)}</span><br>'
                f'<span style="font-size:13px;color:#444">{esc(txt)}</span></td></tr>')

    rows_tw = "".join(row(s.get("name"), s.get("code"), s.get("price"), s.get("chg_pct"),
                          s.get("signal"), s.get("analysis"))
                      for s in dlist(tw, "stocks") if isinstance(s, dict))
    rows_cr = "".join(row(c.get("symbol"), "", c.get("price"), c.get("chg24h"),
                          c.get("signal"), c.get("analysis"))
                      for c in dlist(cr, "coins") if isinstance(c, dict))
    tldr_mail = "".join(f"<li>{esc(x)}</li>" for x in dlist(an, "tldr"))
    watch_mail = "".join(f"<li>{esc(x)}</li>" for x in dlist(an, "watch_today"))

    email_html = f"""<div style="font-family:-apple-system,'Noto Sans TC',sans-serif;max-width:640px;margin:0 auto;color:#1a1a1a">
<h2 style="margin:0 0 4px">{esc(title)}</h2>
<div style="color:#888;font-size:13px">{today}</div>
<p style="font-size:17px;font-weight:600;color:#1565c0;line-height:1.5">{esc(an.get('headline',''))}</p>
{f'''<div style="background:#eef2f7;border-radius:8px;padding:12px 18px;margin:14px 0;
display:flex;gap:20px;font-size:13px">
  <div><span style="color:#888">總命中率</span><br>
    <b style="font-size:19px;color:{"#c62828" if (sc.get("overall_hit_rate") or 0) >= 60 else "#f57c00" if (sc.get("overall_hit_rate") or 0) >= 50 else "#00796b"}">{hr_txt(sc.get('overall_hit_rate'))}</b></div>
  <div><span style="color:#888">近 10 日</span><br><b style="font-size:19px">{hr_txt(sc.get('recent10_hit_rate'))}</b></div>
  <div><span style="color:#888">樣本</span><br><b style="font-size:19px">{sc.get('n')}</b> 筆 / {sc.get('days_tracked')} 天</div>
</div>''' if sc.get('n') else ''}
<div style="background:#f5f7fa;border-radius:8px;padding:14px 18px;margin:16px 0">
  <div style="font-size:12px;color:#888;letter-spacing:1px">今日重點</div>
  <ul style="margin:8px 0;padding-left:20px;font-size:14px">{tldr_mail}</ul>
</div>
{f'''<div style="background:#fff3e0;border-left:3px solid #f57c00;padding:12px 16px;margin:16px 0">
  <div style="font-size:12px;color:#8a6d3b;letter-spacing:1px">集中度警告 · 有效分散 {con.get('effective_bets')} / {con.get('n_holdings')} 檔（{con.get('diversification_pct')}%）</div>
  <p style="margin:6px 0 0;font-size:13.5px;line-height:1.6">{esc(an.get('concentration_warning'))}</p>
</div>''' if con and an.get('concentration_warning') else ''}
<h3 style="border-left:3px solid #1565c0;padding-left:8px;font-size:16px">台股</h3>
<p style="font-size:14px;line-height:1.7">{esc(tw.get('summary'))}</p>
<p style="font-size:13.5px;line-height:1.7;color:#555"><b>籌碼面：</b>{esc(tw.get('chips'))}</p>
<table style="width:100%;border-collapse:collapse">{rows_tw}</table>
<h3 style="border-left:3px solid #f7931a;padding-left:8px;font-size:16px;margin-top:26px">加密貨幣</h3>
<p style="font-size:14px;line-height:1.7">{esc(cr.get('summary'))}</p>
<p style="font-size:13.5px;line-height:1.7;color:#555"><b>資金面：</b>{esc(cr.get('flows'))}</p>
<table style="width:100%;border-collapse:collapse">{rows_cr}</table>
<h3 style="border-left:3px solid #666;padding-left:8px;font-size:16px;margin-top:26px">跨市場傳導</h3>
<p style="font-size:14px;line-height:1.7">{esc(an_macro.get('cross_market'))}</p>
{f'''<div style="background:#fffde7;border-left:3px solid #fbc02d;padding:14px 16px;margin:20px 0">
  <div style="font-size:12px;color:#8a6d3b;letter-spacing:1px">紅隊 · 攻擊我自己的結論</div>
  <p style="margin:8px 0 4px;font-size:13.5px;line-height:1.7"><b>最強反方論證：</b>{esc(rt.get('strongest_counter'))}</p>
  <p style="margin:4px 0;font-size:13.5px;line-height:1.7"><b>什麼會證明我錯：</b>{esc(rt.get('what_would_prove_me_wrong'))}</p>
</div>''' if rt else ''}
<div style="background:#fff8e1;border-radius:8px;padding:14px 18px;margin:20px 0">
  <div style="font-size:12px;color:#8a6d3b;letter-spacing:1px">今天盯這些</div>
  <ul style="margin:8px 0;padding-left:20px;font-size:14px">{watch_mail}</ul>
</div>
<p style="font-size:13px;color:#888;border-top:1px solid #eee;padding-top:14px;margin-top:26px">
完整圖表報告請開啟附件 <b>report_{today}.html</b>。<br>
本報告由 Claude 自動產出，僅供資訊參考，不構成投資建議。</p>
</div>"""
    with open(os.path.join(RDIR, "email.html"), "w", encoding="utf-8") as f:
        f.write(email_html)

    print(f"✓ {out}")
    print(f"✓ {os.path.join(RDIR, 'email.html')}")


if __name__ == "__main__":
    main()
