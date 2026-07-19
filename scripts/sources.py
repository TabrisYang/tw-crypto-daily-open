#!/usr/bin/env python3
"""
多來源備援層。
每一類資料都定義成「一串候選來源」，依序嘗試，第一個成功的就用。
每次成功都會記錄用了哪個來源，寫進報告，讓你知道今天的數字是誰給的。
"""
import io
import os
import csv
import json
import math
import time
from datetime import datetime, timedelta, timezone

import requests

TPE = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
      "Accept": "application/json, text/plain, */*"}

# 全域紀錄：哪些資料用了哪個來源、哪些來源掛了
PROVENANCE = {}   # {"tw_index": "TWSE", "crypto_markets": "CoinCap(備援)"}
FAILURES = []     # ["TWSE index: HTTPError 500", ...]


def _log_fail(src, e):
    FAILURES.append(f"{src}: {type(e).__name__}: {str(e)[:120]}")


def chain(kind, *candidates):
    """依序嘗試候選來源，回傳 (資料, 來源名)。全掛則回 (None, None)。"""
    for i, (name, fn) in enumerate(candidates):
        try:
            r = fn()
            if r:  # 空 list / 空 dict 視為失敗，往下一個備援
                label = name if i == 0 else f"{name}(備援)"
                PROVENANCE[kind] = label
                return r, label
            _log_fail(f"{kind}/{name}", ValueError("回傳空資料"))
        except Exception as e:
            _log_fail(f"{kind}/{name}", e)
    PROVENANCE[kind] = "全部來源失敗"
    return None, None


def get(url, tries=3, timeout=25, headers=None, **kw):
    h = dict(UA)
    if headers:
        h.update(headers)
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=h, timeout=timeout, **kw)
            # 429 = 被限速。等更久再試，而不是 1.5 秒後馬上再撞一次牆。
            if r.status_code == 429:
                last = requests.HTTPError(f"429 Too Many Requests: {url[:80]}")
                time.sleep(8 * (i + 1))
                continue
            r.raise_for_status()
            return r
        except Exception as e:
            last = e
            time.sleep(1.5 * (i + 1))
    raise last


def gj(url, **kw):
    return get(url, **kw).json()


def num(s):
    if s is None:
        return None
    s = str(s).replace(",", "").replace("+", "").strip()
    if s in ("", "--", "---", "-", "X", "N/A", "null", "無"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def roc_iso(s):
    """民國日期 → ISO。支援 115/07/10、115/7/10、1150710（OpenAPI 常見無分隔格式）、
    20260710 與 2026/07/10。"""
    s = str(s).strip()
    if s.isdigit():
        if len(s) == 7:      # 民國無分隔：1150710
            return f"{int(s[:3]) + 1911:04d}-{s[3:5]}-{s[5:7]}"
        if len(s) == 8:      # 西元無分隔：20260710
            return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    p = s.replace("-", "/").split("/")
    if len(p) == 3 and len(p[0]) <= 3 and p[0].isdigit():
        return f"{int(p[0]) + 1911:04d}-{int(p[1]):02d}-{int(p[2]):02d}"
    return s.replace("/", "-")


def trading_days(n=6):
    d = datetime.now(TPE)
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out


def recent_months(n=4):
    d = datetime.now(TPE).replace(day=1)
    out = []
    for _ in range(n):
        out.append(d)
        d = (d - timedelta(days=1)).replace(day=1)
    return out


# ═══════════════════════════════════════════════════════════
#  A. 上市/上櫃清單 → 自動判斷代號的名稱與市場別
# ═══════════════════════════════════════════════════════════
def twse_listing():
    """證交所上市股清單（含名稱）"""
    j = gj("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL")
    return {str(r["Code"]).strip(): {"name": str(r["Name"]).strip(), "market": "上市"}
            for r in j if r.get("Code")}


def tpex_listing():
    """櫃買中心上櫃股清單（含名稱）"""
    j = gj("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes")
    out = {}
    for r in j:
        code = str(r.get("SecuritiesCompanyCode") or r.get("Code") or "").strip()
        name = str(r.get("CompanyName") or r.get("Name") or "").strip()
        if code:
            out[code] = {"name": name, "market": "上櫃"}
    return out


def isin_listing():
    """備援：證交所 ISIN 總表（上市 strMode=2 / 上櫃 strMode=4），Big5 網頁"""
    out = {}
    for mode, mkt in [("2", "上市"), ("4", "上櫃")]:
        r = get(f"https://isin.twse.com.tw/isin/C_public.jsp?strMode={mode}", timeout=30)
        r.encoding = "big5"
        for line in r.text.split("<tr")[1:]:
            cells = [c.split("</td>")[0].split(">")[-1].strip()
                     for c in line.split("<td")[1:]]
            if not cells:
                continue
            first = cells[0].replace("　", " ").split()
            if len(first) >= 2 and first[0].isdigit() and len(first[0]) == 4:
                out[first[0]] = {"name": first[1], "market": mkt}
    return out


def _openapi_listing():
    """上市+上櫃合併。其中一邊掛掉不該讓另一邊也一起陪葬 → 逐個容錯。"""
    out = {}
    for name, fn in (("TWSE OpenAPI", twse_listing), ("TPEx OpenAPI", tpex_listing)):
        try:
            out.update(fn())
        except Exception as e:
            _log_fail(f"tw_listing/{name}", e)
    return out


def resolve_stocks(codes):
    """回傳 {code: {name, market}}，三層備援；查不到就標 unknown。"""
    listing, src = chain(
        "tw_listing",
        ("TWSE+TPEx OpenAPI", _openapi_listing),
        ("TWSE ISIN 總表", isin_listing),
    )
    listing = listing or {}
    out = {}
    for c in codes:
        c = str(c)
        info = listing.get(c)
        if info and info.get("name"):
            out[c] = {"name": info["name"], "market": info["market"]}
        else:
            out[c] = {"name": c, "market": "未知"}
            FAILURES.append(f"代號 {c} 在上市/上櫃清單中查無，將以 yfinance 嘗試")
    return out


# ═══════════════════════════════════════════════════════════
#  B. 台股個股日 K —— 三層備援
#     上市：TWSE → yfinance(.TW)
#     上櫃：TPEx(新版) → TPEx(舊版) → yfinance(.TWO)
# ═══════════════════════════════════════════════════════════
def twse_stock(code, months=4):
    rows = []
    for d in recent_months(months):
        j = gj(f"https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY"
               f"?date={d:%Y%m%d}&stockNo={code}&response=json")
        for r in j.get("data") or []:
            rows.append({"date": roc_iso(r[0]), "volume": num(r[1]),
                         "open": num(r[3]), "high": num(r[4]),
                         "low": num(r[5]), "close": num(r[6])})
        time.sleep(0.9)
    return _clean(rows)


def tpex_stock_new(code, months=4):
    rows = []
    for d in recent_months(months):
        j = gj(f"https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingStock"
               f"?code={code}&date={d:%Y/%m/%d}&id=&response=json")
        for r in j.get("tables", [{}])[0].get("data") or j.get("aaData") or []:
            rows.append({"date": roc_iso(r[0]), "volume": num(r[1]),
                         "open": num(r[3]), "high": num(r[4]),
                         "low": num(r[5]), "close": num(r[6])})
        time.sleep(0.9)
    return _clean(rows)


def tpex_stock_legacy(code, months=4):
    rows = []
    for d in recent_months(months):
        roc = f"{d.year - 1911}/{d.month:02d}"
        j = gj("https://www.tpex.org.tw/web/stock/aftertrading/daily_trading_info/"
               f"st43_result.php?l=zh-tw&d={roc}&stkno={code}")
        for r in j.get("aaData") or []:
            rows.append({"date": roc_iso(r[0]), "volume": num(r[1]),
                         "open": num(r[3]), "high": num(r[4]),
                         "low": num(r[5]), "close": num(r[6])})
        time.sleep(0.9)
    return _clean(rows)


def yf_stock(code, suffix, days=130):
    import yfinance as yf
    df = yf.Ticker(f"{code}{suffix}").history(period=f"{days}d", interval="1d")
    rows = [{"date": i.strftime("%Y-%m-%d"), "open": round(float(r.Open), 2),
             "high": round(float(r.High), 2), "low": round(float(r.Low), 2),
             "close": round(float(r.Close), 2), "volume": float(r.Volume)}
            for i, r in df.iterrows()]
    return _clean(rows)


def _clean(rows):
    # yfinance 可能吐出 NaN；NaN 是 truthy，會一路帶進統計運算把結果污染成 NaN
    # （json.dump 還會寫出非法 JSON 的 NaN 字面值），所以在源頭就擋掉。
    def ok(c):
        return isinstance(c, (int, float)) and not isinstance(c, bool) \
            and math.isfinite(c) and c > 0
    rows = [r for r in rows if ok(r.get("close"))]
    seen, out = set(), []
    for r in sorted(rows, key=lambda x: x["date"]):
        if r["date"] not in seen:
            seen.add(r["date"])
            out.append(r)
    return out if len(out) >= 15 else []   # 太少視為失敗，換備援


def stock_history(code, market):
    if market == "上市":
        cands = [("TWSE", lambda: twse_stock(code)),
                 ("yfinance", lambda: yf_stock(code, ".TW"))]
    elif market == "上櫃":
        cands = [("TPEx", lambda: tpex_stock_new(code)),
                 ("TPEx舊版", lambda: tpex_stock_legacy(code)),
                 ("yfinance", lambda: yf_stock(code, ".TWO"))]
    else:  # 未知市場：兩邊都試
        cands = [("yfinance(.TW)", lambda: yf_stock(code, ".TW")),
                 ("yfinance(.TWO)", lambda: yf_stock(code, ".TWO")),
                 ("TWSE", lambda: twse_stock(code))]
    return chain(f"stock_{code}", *cands)


# ═══════════════════════════════════════════════════════════
#  C. 加權指數 —— TWSE → yfinance(^TWII)
# ═══════════════════════════════════════════════════════════
def twse_index(months=4):
    rows = []
    for d in recent_months(months):
        j = gj(f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_5MINS_HIST"
               f"?date={d:%Y%m%d}&response=json")
        for r in j.get("data") or []:
            rows.append({"date": roc_iso(r[0]), "open": num(r[1]), "high": num(r[2]),
                         "low": num(r[3]), "close": num(r[4])})
        time.sleep(0.9)
    return _clean(rows)


def yf_index():
    import yfinance as yf
    df = yf.Ticker("^TWII").history(period="130d", interval="1d")
    return _clean([{"date": i.strftime("%Y-%m-%d"), "open": round(float(r.Open), 2),
                    "high": round(float(r.High), 2), "low": round(float(r.Low), 2),
                    "close": round(float(r.Close), 2)} for i, r in df.iterrows()])


def yahoo_chart(symbol, rng="6mo", interval="1d"):
    """直接打 Yahoo chart API（yfinance 套件被 429 時，裸 API 常常還活著）"""
    j = gj(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?range={rng}&interval={interval}", timeout=20)
    res = j["chart"]["result"][0]
    ts = res.get("timestamp") or []
    q = res["indicators"]["quote"][0]
    def at(key, i):
        arr = q.get(key) or []
        return arr[i] if i < len(arr) else None

    rows = []
    for i, t in enumerate(ts):
        c = at("close", i)
        if c is None:
            continue
        rows.append({"date": datetime.fromtimestamp(t, TPE).strftime("%Y-%m-%d"),
                     "open": at("open", i), "high": at("high", i),
                     "low": at("low", i), "close": round(float(c), 4),
                     "volume": at("volume", i)})
    return rows


def index_history():
    return chain("tw_index",
                 ("TWSE", twse_index),
                 ("yfinance ^TWII", yf_index),
                 ("Yahoo chart API ^TWII", lambda: _clean(yahoo_chart("^TWII"))))


# ═══════════════════════════════════════════════════════════
#  D. 籌碼面
# ═══════════════════════════════════════════════════════════
def _bfi82u_row(rec, nm, v):
    """單位名稱 → 欄位。
    ⚠ 舊版 bug：官方名稱是「外資及陸資(不含外資自營商)」，字串裡含「自營」，
    用 `"外資" in nm and "自營" not in nm` 會把外資整列丟掉 → 報告永遠沒有外資買賣超。
    改成先比對開頭。"""
    if nm.startswith("外資自營"):
        pass  # 外資自營商金額極小，不另列
    elif nm.startswith("外資") or nm.startswith("外陸資"):
        rec["foreign"] = v
    elif nm.startswith("投信"):
        rec["trust"] = v
    elif nm.startswith("自營商(自行"):
        rec["dealer_self"] = v
    elif nm.startswith("自營商(避險"):
        rec["dealer_hedge"] = v
    elif nm.startswith("自營商") and "避險" not in nm:
        rec["dealer_self"] = v
    elif "合計" in nm:
        rec["total"] = v


def inst_market():
    """三大法人買賣超（大盤，億元）"""
    def _twse():
        out = []
        for d in trading_days(12):
            try:
                j = gj(f"https://www.twse.com.tw/rwd/zh/fund/BFI82U"
                       f"?dayDate={d:%Y%m%d}&type=day&response=json")
                if j.get("stat") != "OK" or not j.get("data"):
                    continue
                rec = {"date": f"{d:%Y-%m-%d}"}
                for r in j["data"]:
                    nm, v = r[0].strip(), num(r[3])
                    if v is None:
                        continue
                    _bfi82u_row(rec, nm, round(v / 1e8, 2))
                if len(rec) > 1:
                    out.append(rec)
            except Exception:
                pass
            time.sleep(0.7)
            if len(out) >= 10:
                break
        return sorted(out, key=lambda r: r["date"])

    def _openapi():
        """備援：TWSE OpenAPI 只給最近一個交易日，但至少讓今天的卡片有數字。
        欄位名稱不硬猜（官方 schema 改過名）：單位名稱＝值含中文法人關鍵字的欄位；
        買賣差額＝鍵名含 Dif/Net 的欄位，找不到就用 買進-賣出 自己算。"""
        j = gj("https://openapi.twse.com.tw/v1/fund/BFI82U")
        rec, date = {}, None
        for r in j:
            if not isinstance(r, dict):
                continue
            nm = next((str(v).strip() for v in r.values()
                       if isinstance(v, str) and any(k in v for k in
                       ("外資", "投信", "自營", "合計"))), "")
            if not nm:
                continue
            date = date or next((str(v) for k, v in r.items() if "Date" in str(k)), None)
            v = next((num(v) for k, v in r.items()
                      if ("Dif" in str(k) or "Net" in str(k)) and num(v) is not None), None)
            if v is None:
                buy = next((num(v) for k, v in r.items() if "Buy" in str(k)), None)
                sell = next((num(v) for k, v in r.items() if "Sell" in str(k)), None)
                v = (buy - sell) if buy is not None and sell is not None else None
            if v is not None:
                _bfi82u_row(rec, nm, v)   # 先存原始值，單位最後一次校正
        if not rec:
            return []
        # 單位防呆：主來源是「元」（外資買賣超量級通常 1e9–1e11 元）。
        # 若 OpenAPI 哪天改用千元，量級會掉 1000 倍 → 用最大絕對值推回單位再換算億元。
        # 門檻取 1e8：元制的最大值幾乎必 ≥1e8；千元制要 ≥1e8（=1000億）才會誤判，實務上不會發生。
        mx = max(abs(x) for x in rec.values())
        scale = 1e8 if mx >= 1e8 else (1e5 if mx >= 1e5 else 1e2)
        rec = {k: round(x / scale, 2) for k, x in rec.items()}
        rec["date"] = roc_iso(date) if date else f"{trading_days(1)[0]:%Y-%m-%d}"
        return [rec]

    return chain("inst_market", ("TWSE BFI82U", _twse),
                 ("TWSE OpenAPI(僅最近一日)", _openapi))


def inst_stocks(codes_by_market):
    """個股三大法人買賣超（張）。上市走 T86，上櫃走 TPEx。"""
    res = {}

    def _twse(codes):
        for d in trading_days(6):
            try:
                j = gj(f"https://www.twse.com.tw/rwd/zh/fund/T86"
                       f"?date={d:%Y%m%d}&selectType=ALL&response=json")
                if j.get("stat") != "OK" or not j.get("data"):
                    continue
                f = j.get("fields", [])
                ix = lambda kw, ex=None: next(
                    (i for i, x in enumerate(f) if kw in x and (ex is None or ex not in x)), -1)
                i_for, i_tr = ix("外陸資買賣超股數") if ix("外陸資買賣超股數") >= 0 else ix("外資買賣超股數"), ix("投信買賣超股數")
                i_de, i_to = ix("自營商買賣超股數", "避險"), ix("三大法人買賣超股數")
                got = {}
                for r in j["data"]:
                    c = r[0].strip()
                    if c in codes:
                        L = lambda i: round((num(r[i]) or 0) / 1000) if i >= 0 else None
                        got[c] = {"date": f"{d:%Y-%m-%d}", "foreign_lots": L(i_for),
                                  "trust_lots": L(i_tr), "dealer_lots": L(i_de),
                                  "total_lots": L(i_to)}
                if got:
                    return got
            except Exception:
                pass
            time.sleep(0.7)
        return {}

    def _tpex(codes):
        def col(fields, *kws, exclude=()):
            """在欄位名稱裡找同時含所有關鍵字（且不含排除字）的欄位索引"""
            for i, f in enumerate(fields):
                f = str(f)
                if all(k in f for k in kws) and not any(x in f for x in exclude):
                    return i
            return -1

        for d in trading_days(6):
            roc = f"{d.year - 1911}/{d.month:02d}/{d.day:02d}"
            for url in [
                f"https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW&date={roc}&id=&response=json",
                f"https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW&date={d:%Y/%m/%d}&id=&response=json",
                f"https://www.tpex.org.tw/web/stock/3insti/daily_trade/3itrade_hedge_result.php?l=zh-tw&se=EW&t=D&d={roc}",
            ]:
                try:
                    j = gj(url)
                    tbl = (j.get("tables") or [{}])[0] if j.get("tables") else {}
                    rows = tbl.get("data") or j.get("aaData") or []
                    fields = tbl.get("fields") or []
                    # 有欄位名就按名稱對，沒有（舊版 API）就用已知順序
                    if fields:
                        # ⚠ 官方外資欄名是「外資及陸資(不含外資自營商)買賣超股數」，
                        #   字串本身含「自營」，絕不能用 exclude("自營") 去濾
                        #   （會把外資整欄誤殺，跟 BFI82U 那個 bug 同病）。
                        #   「外資及陸資」四字不會出現在外資自營商欄名裡，直接比對即可。
                        i_for = col(fields, "外資及陸資", "買賣超")
                        if i_for < 0:
                            i_for = col(fields, "外資", "買賣超", exclude=("外資自營",))
                        i_tr = col(fields, "投信", "買賣超")
                        i_de = col(fields, "自營商", "買賣超", exclude=("避險", "自行", "外資"))
                        i_to = col(fields, "三大法人", "買賣超")
                        if i_to < 0:
                            i_to = len(rows[0]) - 1 if rows else -1
                    else:
                        # 舊版 API 無欄名：已知順序，最後一欄 = 三大法人合計
                        i_for, i_tr, i_de = 4, 10, 16
                        i_to = len(rows[0]) - 1 if rows else -1
                    got = {}
                    for r in rows:
                        if not isinstance(r, list) or len(r) < 5:
                            continue
                        c = str(r[0]).strip()
                        if c in codes:
                            L = lambda i: (round((num(r[i]) or 0) / 1000)
                                           if 0 <= i < len(r) else None)
                            got[c] = {"date": f"{d:%Y-%m-%d}",
                                      "foreign_lots": L(i_for),
                                      "trust_lots": L(i_tr),
                                      "dealer_lots": L(i_de),
                                      "total_lots": L(i_to)}
                    if got:
                        return got
                except Exception:
                    pass
            time.sleep(0.7)
        return {}

    listed = {c for c, m in codes_by_market.items() if m == "上市"}
    otc = {c for c, m in codes_by_market.items() if m == "上櫃"}
    if listed:
        r, _ = chain("inst_listed", ("TWSE T86", lambda: _twse(listed)))
        res.update(r or {})
    if otc:
        r, _ = chain("inst_otc", ("TPEx 三大法人", lambda: _tpex(otc)))
        res.update(r or {})
    return res


def _val_sane(v):
    """估值合理性防呆：欄位位移或髒資料時，寧可空白也不要給錯的數字。"""
    if not isinstance(v, dict):
        return v
    pe, pb, dy = v.get("pe"), v.get("pb"), v.get("dividend_yield")
    if pe is not None and not (0 < pe < 600):
        v["pe"] = None
    if pb is not None and not (0 < pb < 80):
        v["pb"] = None
    if dy is not None and not (0 <= dy < 25):
        v["dividend_yield"] = None
    return v


def valuation(codes_by_market):
    res = {}

    def _twse(codes):
        # ⚠ 2026-07 實測：BWIBBU_d 的欄位序改過（多了「收盤價」欄），
        #   舊程式用固定索引整排位移：本益比拿到「股利年度(114)」、
        #   股價淨值比拿到「本益比」、殖利率拿到「收盤價」。
        #   一律改用回傳的 fields 欄名對位，不再硬記位置。
        for d in trading_days(6):
            try:
                j = gj(f"https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d"
                       f"?date={d:%Y%m%d}&selectType=ALL&response=json")
                if j.get("stat") != "OK" or not j.get("data"):
                    continue
                f = [str(x) for x in (j.get("fields") or [])]
                ix = lambda kw, dft: next((i for i, x in enumerate(f) if kw in x), dft)
                i_dy, i_pe, i_pb = ix("殖利率", 2), ix("本益比", 4), ix("淨值比", 5)
                V = lambda r, i: num(r[i]) if 0 <= i < len(r) else None
                got = {r[0].strip(): _val_sane({"dividend_yield": V(r, i_dy),
                                                "pe": V(r, i_pe), "pb": V(r, i_pb)})
                       for r in j["data"] if str(r[0]).strip() in codes}
                if got:
                    return got
            except Exception:
                pass
            time.sleep(0.7)
        return {}

    def _tpex(codes):
        # ⚠ 舊版 bug：欄位順序其實是 代號,名稱,本益比,每股股利,股利年度,殖利率,股價淨值比
        #   舊程式把「每股股利」當殖利率、把「殖利率」當股價淨值比 → 估值表數字整欄錯位。
        #   改成優先用 API 回傳的欄位名稱對位。
        def col(fields, kw):
            return next((i for i, f in enumerate(fields) if kw in str(f)), -1)

        for d in trading_days(6):
            roc = f"{d.year - 1911}/{d.month:02d}/{d.day:02d}"
            for url in [
                f"https://www.tpex.org.tw/www/zh-tw/afterTrading/peQryDate?date={roc}&id=&response=json",
                f"https://www.tpex.org.tw/www/zh-tw/afterTrading/peQryDate?date={d:%Y/%m/%d}&id=&response=json",
                f"https://www.tpex.org.tw/web/stock/aftertrading/peratio_analysis/pera_result.php?l=zh-tw&d={roc}",
            ]:
                try:
                    j = gj(url)
                    tbl = (j.get("tables") or [{}])[0] if j.get("tables") else {}
                    rows = tbl.get("data") or j.get("aaData") or []
                    fields = tbl.get("fields") or []
                    if fields:
                        i_pe = col(fields, "本益比")
                        i_dy = col(fields, "殖利率")
                        i_pb = col(fields, "淨值比")
                    else:
                        i_pe, i_dy, i_pb = 2, 5, 6
                    got = {}
                    for r in rows:
                        if not isinstance(r, list) or len(r) < 4:
                            continue
                        c = str(r[0]).strip()
                        if c in codes:
                            V = lambda i: num(r[i]) if 0 <= i < len(r) else None
                            got[c] = _val_sane({"pe": V(i_pe), "dividend_yield": V(i_dy),
                                                "pb": V(i_pb)})
                    if got:
                        return got
                except Exception:
                    pass
            time.sleep(0.7)
        return {}

    listed = {c for c, m in codes_by_market.items() if m == "上市"}
    otc = {c for c, m in codes_by_market.items() if m == "上櫃"}
    if listed:
        r, _ = chain("val_listed", ("TWSE BWIBBU", lambda: _twse(listed)))
        res.update(r or {})
    if otc:
        r, _ = chain("val_otc", ("TPEx 本益比", lambda: _tpex(otc)))
        res.update(r or {})
    return res


def margin():
    def _twse():
        for d in trading_days(6):
            try:
                j = gj(f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN"
                       f"?date={d:%Y%m%d}&selectType=MS&response=json")
                if j.get("stat") != "OK":
                    continue
                rec = {"date": f"{d:%Y-%m-%d}"}
                for t in j.get("tables") or []:
                    for r in t.get("data") or []:
                        lab = str(r[0])
                        if "融資金額" in lab:
                            # 官方單位是「仟元」：換算億元要 /1e5（1 億 = 10 萬仟元）。
                            # 舊版 /1e4 會把融資餘額高估 10 倍。
                            rec["margin_balance_e"] = round((num(r[5]) or 0) / 1e5, 1)
                            rec["margin_change_e"] = round(
                                ((num(r[5]) or 0) - (num(r[4]) or 0)) / 1e5, 1)
                        elif "融券" in lab and "金額" not in lab:
                            # 列名是「融券(交易單位)」，沒有「股數」字樣；單位即張
                            rec["short_balance_lots"] = round(num(r[5]) or 0)
                if len(rec) > 1:
                    return rec
            except Exception:
                pass
            time.sleep(0.7)
        return {}
    r, _ = chain("margin", ("TWSE 融資融券", _twse))
    return r or {}


# ═══════════════════════════════════════════════════════════
#  E. 台指期（期交所，無官方備援 → 失敗就標明缺漏）
# ═══════════════════════════════════════════════════════════
def futures_oi():
    def _taifex():
        # ⚠ 2026-07-15 兩個實測教訓：
        #   1. 請求頭帶 Accept: application/json（全域 UA 預設）→ 回空殼，只能帶 User-Agent。
        #   2. 結束日不能是「今天」——早上跑的時候今天的資料還沒公布（約 15:00 才出），
        #      範圍含今天整個查詢會被打回空結果。結束日一律用昨天。
        end = datetime.now(TPE) - timedelta(days=1)
        start = end - timedelta(days=19)
        r = requests.post("https://www.taifex.com.tw/cht/3/futContractsDateDown",
                          data={"firstDate": f"{start:%Y/%m/%d}", "lastDate": f"{end:%Y/%m/%d}",
                                "queryStartDate": f"{start:%Y/%m/%d}",
                                "queryEndDate": f"{end:%Y/%m/%d}", "commodityId": "TXF"},
                          headers={"User-Agent": "Mozilla/5.0"}, timeout=35)
        r.raise_for_status()
        # 官方標示 MS950（= cp950，Big5 的超集）
        rows = list(csv.reader(io.StringIO(r.content.decode("cp950", errors="ignore"))))
        by = {}
        for x in rows[1:]:
            if len(x) < 10:
                continue
            # commodityId 若被伺服器忽略會回全部商品 → 明確只留臺股期貨
            if "臺股期貨" not in x[1] and "台股期貨" not in x[1]:
                continue
            date, ident = x[0].strip(), x[2].strip()
            if not date or not ident:
                continue
            try:
                net = int(str(x[-2]).replace(",", ""))   # 多空未平倉口數淨額
            except Exception:
                continue
            d = by.setdefault(date.replace("/", "-"), {})
            if "外資" in ident:
                d["foreign_net_oi"] = net
            elif "投信" in ident:
                d["trust_net_oi"] = net
            elif "自營" in ident:
                d["dealer_net_oi"] = net
        return [dict(date=k, **v) for k, v in sorted(by.items())][-10:]

    def _taifex_openapi():
        """備援：期交所 OpenAPI「三大法人-區分各期貨契約-依日期」，只有最近一個交易日，
        但搭配每日 commit 的快取可以慢慢累積成序列。
        ⚠ 2026-07-14 實測：正確資料集名稱是 ...BytheDate（不是 ByDate），
          舊網址會被導回 Swagger 首頁 → 回傳 HTML → 解析失敗。保留兩個候選以防官方改名。"""
        j = None
        for ds in ("MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate",
                   "MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsByDate"):
            try:
                j = gj(f"https://openapi.taifex.com.tw/v1/{ds}", timeout=30, tries=1)
                if isinstance(j, list) and j:
                    break
            except Exception as e:
                _log_fail(f"taifex_openapi/{ds}", e)
                j = None
        if not isinstance(j, list):
            raise ValueError("OpenAPI 無有效回應")
        by = {}
        for r in j:
            if not isinstance(r, dict):
                continue
            vals = [str(v) for v in r.values() if isinstance(v, str)]
            # 契約：TXF / 臺股期貨（欄位名不硬猜，掃值）
            if not any(("臺股期貨" in v or "台股期貨" in v or v.strip() == "TXF")
                       for v in vals):
                continue
            ident = next((v for v in vals
                          if any(k in v for k in ("外資", "投信", "自營"))), "")
            date = next((str(v) for k, v in r.items() if "Date" in str(k)), "")
            date = roc_iso(date)
            # 淨未平倉：優先找鍵名含 Net + OpenInterest；
            # 找不到就用 多方未平倉 - 空方未平倉 自己算
            net = next((num(v) for k, v in r.items()
                        if "Net" in str(k) and "OpenInterest" in str(k)
                        and num(v) is not None), None)
            if net is None:
                lng = next((num(v) for k, v in r.items()
                            if "Long" in str(k) and "OpenInterest" in str(k)
                            and "Value" not in str(k)), None)
                sht = next((num(v) for k, v in r.items()
                            if "Short" in str(k) and "OpenInterest" in str(k)
                            and "Value" not in str(k)), None)
                net = (lng - sht) if lng is not None and sht is not None else None
            if not date or not ident or net is None:
                continue
            d = by.setdefault(date, {})
            if "外資" in ident:
                d["foreign_net_oi"] = int(net)
            elif "投信" in ident:
                d["trust_net_oi"] = int(net)
            elif "自營" in ident:
                d["dealer_net_oi"] = int(net)
        return [dict(date=k, **v) for k, v in sorted(by.items())]

    r, _ = chain("futures_oi", ("TAIFEX", _taifex),
                 ("TAIFEX OpenAPI(僅最近一日)", _taifex_openapi))
    return r or []


# ═══════════════════════════════════════════════════════════
#  F. 加密貨幣 —— 每種資料 4–5 層備援
#
#  為什麼要這麼多層（2026-07 實測的血淚）：
#   - CoinCap v2 API 已於 2025 年停止服務 → 移除
#   - api.binance.com / fapi.binance.com 對美國 IP 回 HTTP 451，
#     GitHub Actions 的 runner 就在美國 → 主站必掛，
#     改用官方公開行情鏡像 data-api.binance.vision（不受地區限制）
#   - CoinGecko 免費版對雲端共用 IP 限速極兇（429），
#     支援 COINGECKO_API_KEY（免費 demo key）可大幅改善
#   - 再加 Kraken / Coinbase / CryptoCompare 三個對雲端 IP 友善的來源
# ═══════════════════════════════════════════════════════════
BINANCE_SPOT = ["https://data-api.binance.vision", "https://api.binance.com"]


def bn_get(path):
    """Binance 現貨行情：先走不分地區的公開鏡像，再走主站。"""
    last = None
    for base in BINANCE_SPOT:
        try:
            return gj(f"{base}{path}", tries=1, timeout=20)
        except Exception as e:
            last = e
    raise last


def cg_headers():
    k = os.environ.get("COINGECKO_API_KEY", "").strip()
    return {"x-cg-demo-api-key": k} if k else {}
# CoinGecko id ↔ 交易所 symbol 對照（備援用）
SYMBOL_MAP = {
    "bitcoin": "BTC", "ethereum": "ETH", "cardano": "ADA", "polkadot": "DOT",
    "dogecoin": "DOGE", "solana": "SOL", "ripple": "XRP", "chainlink": "LINK",
    "binancecoin": "BNB", "avalanche-2": "AVAX", "sui": "SUI", "aptos": "APT",
    "toncoin": "TON", "near": "NEAR", "arbitrum": "ARB", "optimism": "OP",
    "litecoin": "LTC", "tron": "TRX", "polygon-ecosystem-token": "POL",
    "shiba-inu": "SHIB", "uniswap": "UNI", "cosmos": "ATOM", "stellar": "XLM",
    "hedera-hashgraph": "HBAR", "internet-computer": "ICP", "filecoin": "FIL",
}
NAME_MAP = {"BTC": "Bitcoin", "ETH": "Ethereum", "ADA": "Cardano",
            "DOT": "Polkadot", "DOGE": "Dogecoin"}
CG = "https://api.coingecko.com/api/v3"


def cg_markets(ids):
    j = gj(f"{CG}/coins/markets?vs_currency=usd&ids={','.join(ids)}"
           "&price_change_percentage=1h,24h,7d,30d&sparkline=false",
           headers=cg_headers())
    return [{"id": c["id"], "symbol": c["symbol"].upper(), "name": c["name"],
             "price": c["current_price"], "mcap": c.get("market_cap"),
             "vol24h": c.get("total_volume"),
             "chg24h": c.get("price_change_percentage_24h_in_currency"),
             "chg7d": c.get("price_change_percentage_7d_in_currency"),
             "chg30d": c.get("price_change_percentage_30d_in_currency"),
             "ath": c.get("ath"), "ath_chg": c.get("ath_change_percentage")} for c in j]


def binance_markets(ids):
    j = bn_get("/api/v3/ticker/24hr")
    idx = {x["symbol"]: x for x in j}
    out = []
    for i in ids:
        s = SYMBOL_MAP.get(i, i.upper())
        t = idx.get(f"{s}USDT")
        if not t:
            continue
        out.append({"id": i, "symbol": s, "name": NAME_MAP.get(s, s),
                    "price": float(t["lastPrice"]), "mcap": None,
                    "vol24h": float(t["quoteVolume"]),
                    "chg24h": float(t["priceChangePercent"]),
                    "chg7d": None, "chg30d": None, "ath": None, "ath_chg": None})
    return out


def cryptocompare_markets(ids):
    syms = ",".join(SYMBOL_MAP.get(i, i.upper()) for i in ids)
    j = gj(f"https://min-api.cryptocompare.com/data/pricemultifull"
           f"?fsyms={syms}&tsyms=USD")
    raw = j.get("RAW", {})
    out = []
    for i in ids:
        s = SYMBOL_MAP.get(i, i.upper())
        d = (raw.get(s) or {}).get("USD")
        if not d:
            continue
        out.append({"id": i, "symbol": s, "name": NAME_MAP.get(s, s),
                    "price": d.get("PRICE"), "mcap": d.get("MKTCAP"),
                    "vol24h": d.get("TOTALVOLUME24HTO"),
                    "chg24h": d.get("CHANGEPCT24HOUR"),
                    "chg7d": None, "chg30d": None, "ath": None, "ath_chg": None})
    return out


def crypto_markets(ids):
    return chain("crypto_markets",
                 ("CoinGecko", lambda: cg_markets(ids)),
                 ("Binance", lambda: binance_markets(ids)),
                 ("CryptoCompare", lambda: cryptocompare_markets(ids)))


def cg_history(cid, days):
    j = gj(f"{CG}/coins/{cid}/market_chart?vs_currency=usd&days={days}&interval=daily",
           headers=cg_headers())
    vols = {int(t / 86400000): v for t, v in j.get("total_volumes", [])}
    return [{"date": datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d"),
             "close": round(p, 6), "volume": vols.get(int(t / 86400000))}
            for t, p in j.get("prices", [])]


def binance_history(cid, days):
    s = SYMBOL_MAP.get(cid, cid.upper())
    j = bn_get(f"/api/v3/klines?symbol={s}USDT&interval=1d&limit={days}")
    return [{"date": datetime.fromtimestamp(k[0] / 1000, timezone.utc).strftime("%Y-%m-%d"),
             "close": round(float(k[4]), 6), "volume": float(k[7])} for k in j]


# Kraken 的老幣種 pair 命名很怪（BTC=XBT、DOGE=XDG）
KRAKEN_PAIR = {"BTC": "XBTUSD", "DOGE": "XDGUSD"}


def kraken_history(cid, days, interval=1440):
    s = SYMBOL_MAP.get(cid, cid.upper())
    pair = KRAKEN_PAIR.get(s, f"{s}USD")
    j = gj(f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval={interval}")
    if j.get("error"):
        raise ValueError(";".join(j["error"]))
    res = j.get("result", {})
    rows = next((v for k, v in res.items() if k != "last"), [])
    out = [{"date": datetime.fromtimestamp(k[0], timezone.utc).strftime("%Y-%m-%d"),
            "close": round(float(k[4]), 6), "volume": float(k[6])} for k in rows]
    return out[-days:]


def coinbase_history(cid, days):
    s = SYMBOL_MAP.get(cid, cid.upper())
    j = gj(f"https://api.exchange.coinbase.com/products/{s}-USD/candles"
           f"?granularity=86400")
    # 回傳 [time, low, high, open, close, volume]，新到舊
    rows = sorted(j, key=lambda k: k[0])
    return [{"date": datetime.fromtimestamp(k[0], timezone.utc).strftime("%Y-%m-%d"),
             "close": round(float(k[4]), 6), "volume": float(k[5])} for k in rows][-days:]


def cryptocompare_history(cid, days):
    s = SYMBOL_MAP.get(cid, cid.upper())
    j = gj(f"https://min-api.cryptocompare.com/data/v2/histoday"
           f"?fsym={s}&tsym=USD&limit={days}")
    rows = (j.get("Data") or {}).get("Data") or []
    return [{"date": datetime.fromtimestamp(d["time"], timezone.utc).strftime("%Y-%m-%d"),
             "close": round(float(d["close"]), 6), "volume": d.get("volumeto")}
            for d in rows if d.get("close")]


def crypto_history(cid, days=90):
    return chain(f"crypto_hist_{cid}",
                 ("Binance", lambda: binance_history(cid, days)),
                 ("CoinGecko", lambda: cg_history(cid, days)),
                 ("Kraken", lambda: kraken_history(cid, days)),
                 ("Coinbase", lambda: coinbase_history(cid, days)),
                 ("CryptoCompare", lambda: cryptocompare_history(cid, days)))


def binance_4h(cid, bars=42):
    """4 小時 K 線（預設近 7 天 42 根）。
    幣圈 24 小時交易，早上 8 點看報告時，隔夜的亞洲盤/歐洲盤/美國盤
    可能已經發生大事。日線看不出來，4H 才看得到。"""
    s = SYMBOL_MAP.get(cid, cid.upper())
    j = bn_get(f"/api/v3/klines?symbol={s}USDT&interval=4h&limit={bars}")
    out = []
    for k in j:
        t = datetime.fromtimestamp(k[0] / 1000, timezone.utc) + timedelta(hours=8)  # 轉台北時間
        out.append({"time": t.strftime("%m/%d %H:%M"),
                    "ts": t.isoformat(),
                    "open": float(k[1]), "high": float(k[2]),
                    "low": float(k[3]), "close": float(k[4]),
                    "volume": float(k[7]),
                    "session": ("亞洲" if 8 <= t.hour < 16 else
                                "歐洲" if 16 <= t.hour < 24 else "美國")})
    return out


def _sess(hour):
    return "亞洲" if 8 <= hour < 16 else "歐洲" if 16 <= hour < 24 else "美國"


def kraken_4h(cid, bars=42):
    s = SYMBOL_MAP.get(cid, cid.upper())
    pair = KRAKEN_PAIR.get(s, f"{s}USD")
    j = gj(f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=240")
    if j.get("error"):
        raise ValueError(";".join(j["error"]))
    rows = next((v for k, v in j.get("result", {}).items() if k != "last"), [])
    out = []
    for k in rows[-bars:]:
        t = datetime.fromtimestamp(k[0], timezone.utc) + timedelta(hours=8)
        out.append({"time": t.strftime("%m/%d %H:%M"), "ts": t.isoformat(),
                    "open": float(k[1]), "high": float(k[2]),
                    "low": float(k[3]), "close": float(k[4]),
                    "volume": float(k[6]), "session": _sess(t.hour)})
    return out


def cryptocompare_4h(cid, bars=42):
    s = SYMBOL_MAP.get(cid, cid.upper())
    j = gj(f"https://min-api.cryptocompare.com/data/v2/histohour"
           f"?fsym={s}&tsym=USD&limit={bars * 4}&aggregate=4")
    rows = (j.get("Data") or {}).get("Data") or []
    out = []
    for d in rows[-bars:]:
        if not d.get("close"):
            continue
        t = datetime.fromtimestamp(d["time"], timezone.utc) + timedelta(hours=8)
        out.append({"time": t.strftime("%m/%d %H:%M"), "ts": t.isoformat(),
                    "open": d.get("open"), "high": d.get("high"),
                    "low": d.get("low"), "close": d["close"],
                    "volume": d.get("volumeto"), "session": _sess(t.hour)})
    return out


def cg_4h(cid, bars=42):
    """CoinGecko 備援：7 天資料自動回傳約 1 小時粒度，我們降採樣成 4H"""
    j = gj(f"{CG}/coins/{cid}/market_chart?vs_currency=usd&days=7", headers=cg_headers())
    px = j.get("prices", [])
    out = []
    for i in range(0, len(px), 4):
        chunk = px[i:i + 4]
        if not chunk:
            continue
        t = datetime.fromtimestamp(chunk[0][0] / 1000, timezone.utc) + timedelta(hours=8)
        vals = [p for _, p in chunk]
        out.append({"time": t.strftime("%m/%d %H:%M"), "ts": t.isoformat(),
                    "open": vals[0], "high": max(vals), "low": min(vals),
                    "close": vals[-1], "volume": None,
                    "session": ("亞洲" if 8 <= t.hour < 16 else
                                "歐洲" if 16 <= t.hour < 24 else "美國")})
    return out[-bars:]


def crypto_4h(cid, bars=42):
    return chain(f"crypto_4h_{cid}",
                 ("Binance 4H", lambda: binance_4h(cid, bars)),
                 ("Kraken 4H", lambda: kraken_4h(cid, bars)),
                 ("CryptoCompare 4H", lambda: cryptocompare_4h(cid, bars)),
                 ("CoinGecko", lambda: cg_4h(cid, bars)))


# ═══════════════════════════════════════════════════════════
#  F4. 歷史本益比 —— 官方來源，不爬第三方網站
#      TWSE BWIBBU：一次回傳「單一個股一整個月」的每日 PE/PB/殖利率
#      TPEx：每日全上櫃股的 PE 檔案
# ═══════════════════════════════════════════════════════════
def twse_pe_month(code, d):
    """上市股：指定月份的每日 PE / PB / 殖利率。
    欄位一律用 fields 欄名對位（證交所調整過欄位序，固定索引會整排位移）。"""
    j = gj(f"https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU"
           f"?date={d:%Y%m%d}&stockNo={code}&response=json")
    f = [str(x) for x in (j.get("fields") or [])]
    ix = lambda kw, dft: next((i for i, x in enumerate(f) if kw in x), dft)
    i_dy, i_pe, i_pb = ix("殖利率", 1), ix("本益比", 3), ix("淨值比", 4)
    out = []
    for r in j.get("data") or []:
        if not isinstance(r, list) or len(r) < 5:   # 欄位不足就跳過，別噴 IndexError
            continue
        V = lambda i: num(r[i]) if 0 <= i < len(r) else None
        out.append(_val_sane({"date": roc_iso(r[0]), "dividend_yield": V(i_dy),
                              "pe": V(i_pe), "pb": V(i_pb)}))
    return [x for x in out if x["pe"] or x["pb"]]


def tpex_pe_day(d):
    """上櫃股：指定日期的全市場 PE。回傳 {code: {...}}"""
    for url in [
        f"https://www.tpex.org.tw/www/zh-tw/afterTrading/peQryDate?date={d.year - 1911}/{d.month:02d}/{d.day:02d}&id=&response=json",
        f"https://www.tpex.org.tw/www/zh-tw/afterTrading/peQryDate?date={d:%Y/%m/%d}&id=&response=json",
        f"https://www.tpex.org.tw/web/stock/aftertrading/peratio_analysis/"
        f"pera_result.php?l=zh-tw&d={d.year - 1911}/{d.month:02d}/{d.day:02d}",
    ]:
        try:
            j = gj(url, tries=1, timeout=20)
            tbl = (j.get("tables") or [{}])[0] if j.get("tables") else {}
            rows = tbl.get("data") or j.get("aaData") or []
            fields = tbl.get("fields") or []
            if fields:
                i_pe = next((i for i, f in enumerate(fields) if "本益比" in str(f)), 2)
                i_dy = next((i for i, f in enumerate(fields) if "殖利率" in str(f)), 5)
                i_pb = next((i for i, f in enumerate(fields) if "淨值比" in str(f)), 6)
            else:
                i_pe, i_dy, i_pb = 2, 5, 6
            out = {}
            for r in rows:
                # 單一列格式怪異不該讓整天的資料一起陣亡 → 逐列檢查長度
                if not isinstance(r, list) or len(r) < 4:
                    continue
                c = str(r[0]).strip()
                if c.isdigit() and len(c) == 4:
                    V = lambda i: num(r[i]) if 0 <= i < len(r) else None
                    out[c] = _val_sane({"date": f"{d:%Y-%m-%d}", "pe": V(i_pe),
                                        "dividend_yield": V(i_dy), "pb": V(i_pb)})
            if out:
                return out
        except Exception:
            continue
    return {}


def crypto_global():
    def _cg():
        j = gj(f"{CG}/global")["data"]
        return {"total_mcap_usd": j["total_market_cap"]["usd"],
                "total_vol_usd": j["total_volume"]["usd"],
                "btc_dominance": round(j["market_cap_percentage"]["btc"], 2),
                "eth_dominance": round(j["market_cap_percentage"]["eth"], 2),
                "mcap_chg24h": round(j.get("market_cap_change_percentage_24h_usd", 0), 2)}

    def _paprika():
        j = gj("https://api.coinpaprika.com/v1/global")
        return {"total_mcap_usd": j.get("market_cap_usd"),
                "total_vol_usd": j.get("volume_24h_usd"),
                "btc_dominance": j.get("bitcoin_dominance_percentage"),
                "eth_dominance": None,
                "mcap_chg24h": j.get("market_cap_change_24h")}
    r, _ = chain("crypto_global", ("CoinGecko", _cg), ("CoinPaprika", _paprika))
    return r or {}


def fear_greed(limit=30):
    def _alt():
        j = gj(f"https://api.alternative.me/fng/?limit={limit}")
        return [{"date": datetime.fromtimestamp(int(d["timestamp"]), timezone.utc)
                 .strftime("%Y-%m-%d"), "value": int(d["value"]),
                 "label": d["value_classification"]} for d in reversed(j["data"])]
    r, _ = chain("fear_greed", ("Alternative.me", _alt))
    return r or []


# ═══════════════════════════════════════════════════════════
#  F2. 幣圈衍生品與場外資金 —— 幣圈真正的籌碼面
#      資金費率 = 槓桿多空的成本，極端值常是反轉前兆
#      未平倉合約 = 場內槓桿總量，暴增後易發生連環清算
#      穩定幣市值 = 場外待進場資金
# ═══════════════════════════════════════════════════════════
def _deriv_binance(cid):
    """Binance 永續：資料最完整，但美國 IP 會被 451（GitHub Actions 就是美國 IP）"""
    s = SYMBOL_MAP.get(cid, cid.upper())
    sym = f"{s}USDT"
    rec = {"symbol": s, "exchange": "Binance"}
    p = gj(f"https://fapi.binance.com/fapi/v1/premiumIndex?symbol={sym}", tries=1)
    rec["funding_rate_pct"] = round(float(p["lastFundingRate"]) * 100, 4)
    rec["funding_annualized_pct"] = round(
        float(p["lastFundingRate"]) * 3 * 365 * 100, 1)  # 每 8 小時結算一次
    try:
        h = gj(f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={sym}&limit=8", tries=1)
        rec["funding_history"] = [
            {"time": datetime.fromtimestamp(x["fundingTime"] / 1000, TPE)
             .strftime("%m-%d %H:%M"),   # 台北時間
             "rate_pct": round(float(x["fundingRate"]) * 100, 4)} for x in h]
    except Exception as e:
        _log_fail(f"funding hist {sym}", e)
    try:
        oi = gj(f"https://fapi.binance.com/fapi/v1/openInterest?symbol={sym}", tries=1)
        rec["open_interest"] = float(oi["openInterest"])
        hist = gj("https://fapi.binance.com/futures/data/openInterestHist"
                  f"?symbol={sym}&period=1d&limit=14", tries=1)
        rec["oi_history"] = [
            {"date": datetime.fromtimestamp(x["timestamp"] / 1000, timezone.utc)
             .strftime("%Y-%m-%d"),
             "oi_usd": float(x["sumOpenInterestValue"])} for x in hist]
        if len(rec["oi_history"]) >= 8:
            a = rec["oi_history"][-1]["oi_usd"]
            b = rec["oi_history"][-8]["oi_usd"]
            rec["oi_chg_7d_pct"] = round((a - b) / b * 100, 1) if b else None
    except Exception as e:
        _log_fail(f"OI {sym}", e)
    try:
        ls = gj("https://fapi.binance.com/futures/data/globalLongShortAccountRatio"
                f"?symbol={sym}&period=1d&limit=1", tries=1)
        if ls:
            rec["long_short_ratio"] = round(float(ls[0]["longShortRatio"]), 2)
    except Exception as e:
        _log_fail(f"L/S {sym}", e)
    return rec


def _deriv_okx(cid):
    """OKX 永續備援：公開行情端點對雲端 IP 友善"""
    s = SYMBOL_MAP.get(cid, cid.upper())
    inst = f"{s}-USDT-SWAP"
    rec = {"symbol": s, "exchange": "OKX"}
    j = gj(f"https://www.okx.com/api/v5/public/funding-rate?instId={inst}", tries=1)
    fr = float(j["data"][0]["fundingRate"])
    rec["funding_rate_pct"] = round(fr * 100, 4)
    rec["funding_annualized_pct"] = round(fr * 3 * 365 * 100, 1)
    try:
        h = gj(f"https://www.okx.com/api/v5/public/funding-rate-history"
               f"?instId={inst}&limit=8", tries=1)
        rec["funding_history"] = [
            {"time": datetime.fromtimestamp(int(x["fundingTime"]) / 1000, TPE)
             .strftime("%m-%d %H:%M"),   # 台北時間
             "rate_pct": round(float(x["fundingRate"]) * 100, 4)}
            for x in reversed(h.get("data") or [])]
    except Exception as e:
        _log_fail(f"OKX funding hist {inst}", e)
    try:
        oh = gj("https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-volume"
                f"?ccy={s}&period=1D", tries=1)
        rows = sorted(oh.get("data") or [], key=lambda x: int(x[0]))
        rec["oi_history"] = [
            {"date": datetime.fromtimestamp(int(x[0]) / 1000, timezone.utc)
             .strftime("%Y-%m-%d"), "oi_usd": float(x[1])} for x in rows][-14:]
        if len(rec["oi_history"]) >= 8:
            a, b = rec["oi_history"][-1]["oi_usd"], rec["oi_history"][-8]["oi_usd"]
            rec["oi_chg_7d_pct"] = round((a - b) / b * 100, 1) if b else None
    except Exception as e:
        _log_fail(f"OKX OI {s}", e)
    try:
        ls = gj("https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio"
                f"?ccy={s}&period=1D", tries=1)
        d = ls.get("data") or []
        if d:
            # OKX 回傳新到舊，不能拿 d[-1]（那是最舊的）→ 按時間戳取最新
            latest = max(d, key=lambda x: int(x[0]))
            rec["long_short_ratio"] = round(float(latest[1]), 2)
    except Exception as e:
        _log_fail(f"OKX L/S {s}", e)
    return rec


def _deriv_gate(cid):
    """Gate.io 永續備援"""
    s = SYMBOL_MAP.get(cid, cid.upper())
    c = f"{s}_USDT"
    rec = {"symbol": s, "exchange": "Gate.io"}
    j = gj(f"https://api.gateio.ws/api/v4/futures/usdt/contracts/{c}", tries=1)
    fr = float(j.get("funding_rate") or 0)
    itv = int(j.get("funding_interval") or 28800)
    per_day = 86400 / itv if itv else 3
    rec["funding_rate_pct"] = round(fr * 100, 4)
    rec["funding_annualized_pct"] = round(fr * per_day * 365 * 100, 1)
    try:
        st = gj(f"https://api.gateio.ws/api/v4/futures/usdt/contract_stats"
                f"?contract={c}&interval=1d&limit=14", tries=1)
        rows = sorted(st, key=lambda x: x.get("time", 0))
        rec["oi_history"] = [
            {"date": datetime.fromtimestamp(x["time"], timezone.utc).strftime("%Y-%m-%d"),
             "oi_usd": float(x.get("open_interest_usd") or 0)} for x in rows]
        if len(rec["oi_history"]) >= 8:
            a, b = rec["oi_history"][-1]["oi_usd"], rec["oi_history"][-8]["oi_usd"]
            rec["oi_chg_7d_pct"] = round((a - b) / b * 100, 1) if b else None
        if rows and rows[-1].get("lsr_account"):
            rec["long_short_ratio"] = round(float(rows[-1]["lsr_account"]), 2)
    except Exception as e:
        _log_fail(f"Gate stats {c}", e)
    return rec


def crypto_derivatives(ids):
    """永續合約籌碼面：逐幣種依 Binance → OKX → Gate.io 順序嘗試。
    逐幣種備援（而非整批換來源）：某交易所剛好沒上某幣，也不會全滅。"""
    out, used = {}, set()
    for cid in ids:
        for name, fn in (("Binance", _deriv_binance),
                         ("OKX", _deriv_okx),
                         ("Gate.io", _deriv_gate)):
            try:
                rec = fn(cid)
                if rec and rec.get("funding_rate_pct") is not None:
                    out[cid] = rec
                    used.add(name)
                    break
            except Exception as e:
                _log_fail(f"crypto_derivatives/{name}/{cid}", e)
        time.sleep(0.3)
    PROVENANCE["crypto_derivatives"] = ("+".join(sorted(used)) if used
                                        else "全部來源失敗")
    return out


def stablecoin_supply():
    """穩定幣總市值 = 場外待進場資金。增加代表資金進場，萎縮代表資金撤離。"""
    def _cg():
        j = gj(f"{CG}/coins/markets?vs_currency=usd"
               "&ids=tether,usd-coin,dai,first-digital-usd,ethena-usde",
               headers=cg_headers())
        tot = sum(c.get("market_cap") or 0 for c in j)
        return {"total_usd": tot,
                "coins": [{"symbol": c["symbol"].upper(), "mcap": c.get("market_cap"),
                           "chg24h": c.get("price_change_percentage_24h")} for c in j],
                "note": "穩定幣市值擴張 = 場外資金蓄積；萎縮 = 資金離場"}
    r, _ = chain("stablecoin", ("CoinGecko", _cg))
    return r or {}


# ═══════════════════════════════════════════════════════════
#  F3. 台股市場寬度 —— 指數漲但寬度惡化 = 危險訊號
# ═══════════════════════════════════════════════════════════
def market_breadth():
    def _twse():
        j = gj("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL")
        up = dn = flat = 0
        turnover = []
        for r in j:
            c = num(r.get("Change"))
            code = str(r.get("Code", ""))
            if not code.isdigit() or len(code) != 4:
                continue
            if c is None:
                flat += 1
            elif c > 0:
                up += 1
            elif c < 0:
                dn += 1
            else:
                flat += 1
            t = num(r.get("TradeValue"))
            if t:
                turnover.append((code, str(r.get("Name", "")), t))
        total = up + dn + flat
        turnover.sort(key=lambda x: -x[2])
        tot_val = sum(t for _, _, t in turnover)
        top20 = sum(t for _, _, t in turnover[:20])
        return {
            "advancing": up, "declining": dn, "unchanged": flat, "total": total,
            "advance_decline_ratio": round(up / dn, 2) if dn else None,
            "pct_advancing": round(up / total * 100, 1) if total else None,
            "top20_turnover_share_pct": round(top20 / tot_val * 100, 1) if tot_val else None,
            "top10_by_turnover": [{"code": c, "name": n, "value_e": round(v / 1e8, 1)}
                                  for c, n, v in turnover[:10]],
            "note": "指數上漲但上漲家數 < 下跌家數 = 少數權值股撐盤，內部結構轉弱；"
                    "前 20 大成交值占比越高代表資金越集中、越不健康",
        }
    r, _ = chain("breadth", ("TWSE 全市場", _twse))
    return r or {}


# ═══════════════════════════════════════════════════════════
#  G. 總經 / 跨市場 —— yfinance → Stooq
# ═══════════════════════════════════════════════════════════
STOOQ = {"^GSPC": "^spx", "^IXIC": "^ndq", "^SOX": "^sox", "^VIX": "^vix",
         "^TNX": "10usy.b", "DX-Y.NYB": "dx.f", "TWD=X": "usdtwd",
         "GC=F": "xauusd", "CL=F": "cl.f"}


def yf_macro(tickers, days=120):
    import yfinance as yf
    out = {}
    data = yf.download(list(tickers), period=f"{days}d", interval="1d",
                       progress=False, auto_adjust=False, threads=True)
    closes = data["Close"]
    for t in tickers:
        # 單一 ticker 抓失敗（欄位缺、全 NaN）不該讓整批 macro 陣亡 → 逐檔容錯
        try:
            s = (closes[t] if len(tickers) > 1 else closes).dropna()
            h = [{"date": d.strftime("%Y-%m-%d"), "close": round(float(v), 4)}
                 for d, v in s.items() if math.isfinite(float(v))]
            if len(h) >= 2:
                out[t] = h
        except Exception as e:
            _log_fail(f"yfinance {t}", e)
    return out


def stooq_macro(tickers, days=120):
    out = {}
    for t in tickers:
        s = STOOQ.get(t)
        if not s:
            continue
        try:
            r = get(f"https://stooq.com/q/d/l/?s={s}&i=d", timeout=20)
            rows = list(csv.DictReader(io.StringIO(r.text)))
            h = [{"date": x["Date"], "close": round(float(x["Close"]), 4)}
                 for x in rows if x.get("Close") not in (None, "", "N/D")]
            if len(h) >= 2:
                out[t] = h[-days:]
        except Exception as e:
            _log_fail(f"Stooq {t}", e)
    return out


def yahoo_chart_macro(tickers, days=120):
    """第三層備援：直接打 Yahoo chart API（逐檔，容錯）"""
    out = {}
    for t in tickers:
        try:
            h = [{"date": r["date"], "close": r["close"]}
                 for r in yahoo_chart(t) if r.get("close")]
            if len(h) >= 2:
                out[t] = h[-days:]
        except Exception as e:
            _log_fail(f"YahooChart {t}", e)
        time.sleep(0.5)
    return out


# ═══════════════════════════════════════════════════════════
#  G2. 台股休市行事曆 —— 徹底解決國定假日（不只週末）
# ═══════════════════════════════════════════════════════════
def tw_holidays():
    """證交所 OpenAPI 休市行事曆 → {ISO 日期}。抓不到回空集合（由週末規則兜底）。"""
    def _twse():
        j = gj("https://openapi.twse.com.tw/v1/holidaySchedule/holidaySchedule",
               timeout=20)
        out, unparsed = set(), 0
        for r in j:
            if not isinstance(r, dict):
                continue
            raw = next((v for k, v in r.items() if "Date" in str(k) or "日期" in str(k)), None)
            if raw:
                iso = roc_iso(str(raw).strip())
                if len(iso) == 10 and iso[:2] in ("19", "20"):
                    out.add(iso)
                else:
                    unparsed += 1
        # 有回傳資料但一筆都解析不出來 = 日期格式變了 → 記入失敗清單，不要靜默退化
        if unparsed and not out:
            raise ValueError(f"行事曆日期格式無法解析（{unparsed} 筆），格式可能已變更")
        return sorted(out)
    r, _ = chain("tw_holidays", ("TWSE 休市行事曆", _twse))
    return set(r or [])


# ═══════════════════════════════════════════════════════════
#  G3. 台股基本面 —— 月營收動能 + 單季 EPS + 產業別
#      小型股的營收動能常比技術指標更早說話
# ═══════════════════════════════════════════════════════════
def _kv(r, *kws, exclude=()):
    """在 dict 裡找鍵名含所有關鍵字（且不含排除字）的值"""
    for k, v in r.items():
        ks = str(k)
        if all(w in ks for w in kws) and not any(x in ks for x in exclude):
            return v
    return None


def _fund_revenue(url, codes, out):
    """月營收彙總表（上市 t187ap05_L / 上櫃 mopsfin_t187ap05_O），鍵名關鍵字對位"""
    j = gj(url, timeout=40)
    for r in j:
        if not isinstance(r, dict):
            continue
        code = str(_kv(r, "公司代號") or _kv(r, "SecuritiesCompanyCode") or "").strip()
        if code not in codes:
            continue
        rec = out.setdefault(code, {})
        rec["industry"] = str(_kv(r, "產業別") or rec.get("industry") or "").strip()
        rec["rev_month"] = _kv(r, "資料年月") or _kv(r, "年月")
        mv = num(_kv(r, "當月營收", exclude=("去年", "累計")))
        rec["rev_m_thousand"] = mv                       # 單位：仟元
        rec["rev_m_e"] = round(mv / 1e5, 2) if mv else None   # 億元
        rec["rev_mom_pct"] = num(_kv(r, "上月比較增減"))
        rec["rev_yoy_pct"] = num(_kv(r, "去年同月增減"))
        rec["rev_ytd_yoy_pct"] = num(_kv(r, "前期比較增減") or _kv(r, "去年同期增減"))


def _fund_eps(url, codes, out):
    """綜合損益彙總表（季報），取基本每股盈餘 + 獲利能力。
    ⚠ 語意：此表數字是「年初至該季的累計值」（Q2 表＝上半年累計），非單季。
    ⚠ 2026-07 實測：上櫃版(mopsfin_t187ap14_O)的代號欄叫 SecuritiesCompanyCode、
      年度欄叫 Year——用「公司代號」硬找會整批對不上 → 多鍵名容錯。"""
    j = gj(url, timeout=40)
    for r in j:
        if not isinstance(r, dict):
            continue
        code = str(_kv(r, "公司代號") or _kv(r, "SecuritiesCompanyCode")
                   or _kv(r, "CompanyCode") or "").strip()
        if code not in codes:
            continue
        rec = out.setdefault(code, {})
        rec["eps_q"] = num(_kv(r, "基本每股盈餘"))
        year = _kv(r, "年度") or _kv(r, "Year")
        q = _kv(r, "季別") or _kv(r, "Quarter")
        rec["eps_period"] = f"{year or ''}Q{q}" if q else str(year or "")
        # 產業別可能只在其中一個資料集有 → 互補
        rec.setdefault("industry", str(_kv(r, "產業別") or "").strip() or rec.get("industry"))
        # 獲利能力：營益率 = 營業利益 / 營業收入（累計），衡量本業賺錢效率
        rev = num(_kv(r, "營業收入", exclude=("外",)))       # 排除「營業外收入及支出」
        op = num(_kv(r, "營業利益"))
        net = num(_kv(r, "稅後淨利") or _kv(r, "本期淨利"))
        if rev and rev > 0:
            if op is not None:
                rec["op_margin_pct"] = round(op / rev * 100, 2)
            if net is not None:
                rec["net_margin_pct"] = round(net / rev * 100, 2)


def fundamentals(codes_by_market):
    """回傳 {code: {industry, rev_m_e, rev_mom_pct, rev_yoy_pct, rev_ytd_yoy_pct,
    eps_q, eps_period, rev_month}}，全 best-effort。"""
    listed = {c for c, m in codes_by_market.items() if m == "上市"}
    otc = {c for c, m in codes_by_market.items() if m != "上市"}  # 上櫃與未知都試櫃買
    out = {}
    jobs = []
    if listed:
        jobs += [("月營收(上市)", lambda: _fund_revenue(
                      "https://openapi.twse.com.tw/v1/opendata/t187ap05_L", listed, out)),
                 ("EPS(上市)", lambda: _fund_eps(
                      "https://openapi.twse.com.tw/v1/opendata/t187ap14_L", listed, out))]
    if otc:
        jobs += [("月營收(上櫃)", lambda: _fund_revenue(
                      "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O", otc, out)),
                 ("EPS(上櫃)", lambda: _fund_eps(
                      "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap14_O", otc, out))]
    ok = []
    for name, fn in jobs:
        try:
            fn()
            ok.append(name)
        except Exception as e:
            _log_fail(f"fundamentals/{name}", e)
        time.sleep(0.6)
    PROVENANCE["fundamentals"] = "+".join(ok) if ok else "全部來源失敗"
    return out


# ═══════════════════════════════════════════════════════════
#  G4. 新聞頭條池 —— Google News RSS（免費、無金鑰、涵蓋台灣與國際媒體）
#      給 Claude 當「最新素材池」，與 WebSearch 互補；只收 3 天內
# ═══════════════════════════════════════════════════════════
def _gnews_rss(query, hl, gl, ceid, days=3, limit=12):
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    r = get(f"https://news.google.com/rss/search?q={query}+when:{days}d"
            f"&hl={hl}&gl={gl}&ceid={ceid}", timeout=25)
    root = ET.fromstring(r.content)
    out = []
    for item in root.iter("item"):
        t = item.findtext("title") or ""
        link = item.findtext("link") or ""
        pub = item.findtext("pubDate") or ""
        src = item.findtext("source") or ""
        try:
            dt = parsedate_to_datetime(pub).astimezone(TPE).strftime("%Y-%m-%d %H:%M")
        except Exception:
            dt = pub
        if t:
            out.append({"title": t, "source": src, "published_tpe": dt, "url": link})
    return out[:limit]


def news_headlines():
    """近 3 天新聞頭條池：台股（中文）＋ 加密與總經（英文國際外電）"""
    def _pool():
        pool = {}
        for key, q, hl, gl, ceid in [
            ("tw_market", "台股 OR 加權指數 OR 台積電", "zh-TW", "TW", "TW:zh-Hant"),
            ("crypto_en", "bitcoin OR ethereum OR crypto regulation", "en-US", "US", "US:en"),
            ("macro_en", "Federal Reserve OR CPI OR treasury yields", "en-US", "US", "US:en"),
        ]:
            try:
                pool[key] = _gnews_rss(q.replace(" ", "%20"), hl, gl, ceid)
            except Exception as e:
                _log_fail(f"gnews/{key}", e)
        return pool if any(pool.values()) else {}
    r, _ = chain("news_pool", ("Google News RSS", _pool))
    return r or {}


# ═══════════════════════════════════════════════════════════
#  H. 社群輿論 —— 全部 best-effort，抓不到就空，不影響其他資料
#     （量化情緒已有 Fear&Greed；這裡補「大家在討論什麼」）
# ═══════════════════════════════════════════════════════════
def ptt_stock_hot(pages=2):
    """PTT Stock 板最新文章標題與推文數（台股散戶情緒溫度計）"""
    def _ptt():
        out = []
        url = "https://www.ptt.cc/bbs/Stock/index.html"
        for _ in range(pages):
            r = get(url, timeout=20, cookies={"over18": "1"})
            html_txt = r.text
            for blk in html_txt.split('<div class="r-ent">')[1:]:
                try:
                    push = blk.split('<div class="nrec">')[1].split("</div>")[0]
                    push = push.split(">")[-2].split("<")[0] if "<span" in push else ""
                    t = blk.split('<div class="title">')[1]
                    if "href" not in t:
                        continue
                    href = t.split('href="')[1].split('"')[0]
                    # <a href="...">標題</a> → 以 ">" 切開後第 1 段才是標題
                    title = t.split(">")[1].split("<")[0].strip()
                    if title and not title.startswith("(本文已被刪除)"):
                        out.append({"title": title, "push": push,
                                    "url": f"https://www.ptt.cc{href}"})
                except Exception:
                    continue
            prev = [s for s in html_txt.split('<a class="btn wide" href="')
                    if "上頁" in s[:80]]
            if not prev:
                break
            url = "https://www.ptt.cc" + prev[0].split('"')[0]
            time.sleep(0.8)
        # 推文數高的排前面（「爆」= 100+）
        def score(p):
            p = str(p.get("push", ""))
            return 999 if p == "爆" else -99 if p.startswith("X") else num(p) or 0
        out.sort(key=lambda p: -score(p))
        return out[:15]
    r, _ = chain("social_ptt", ("PTT Stock", _ptt))
    return r or []


def _reddit_hot(sub, limit=12):
    j = gj(f"https://www.reddit.com/r/{sub}/hot.json?limit={limit}", timeout=20)
    out = []
    for ch in (j.get("data") or {}).get("children") or []:
        d = ch.get("data") or {}
        if d.get("stickied"):
            continue
        out.append({"sub": sub, "title": d.get("title"), "score": d.get("score"),
                    "comments": d.get("num_comments"),
                    "url": f"https://www.reddit.com{d.get('permalink', '')}"})
    return out


def reddit_crypto_hot(limit=12):
    """Reddit r/CryptoCurrency 熱門貼文（幣圈國際散戶情緒）"""
    r, _ = chain("social_reddit",
                 ("Reddit r/CryptoCurrency", lambda: _reddit_hot("CryptoCurrency", limit)))
    return r or []


def reddit_us_stocks_hot(limit=8):
    """Reddit 美股板（r/stocks + r/wallstreetbets）熱門貼文（國際股市散戶情緒）"""
    def _both():
        out = []
        for sub in ("stocks", "wallstreetbets"):
            try:
                out += _reddit_hot(sub, limit)
            except Exception as e:
                _log_fail(f"reddit/{sub}", e)
            time.sleep(0.8)
        out.sort(key=lambda p: -(p.get("score") or 0))
        return out[:12]
    r, _ = chain("social_reddit_us", ("Reddit 美股板", _both))
    return r or []


def stocktwits_trending():
    """StockTwits 趨勢標的（美股散戶正在熱議哪些股票，免費無需金鑰）"""
    def _st():
        j = gj("https://api.stocktwits.com/api/2/trending/symbols.json", timeout=20)
        return [{"symbol": s.get("symbol"), "title": s.get("title")}
                for s in (j.get("symbols") or [])][:15]
    r, _ = chain("social_stocktwits", ("StockTwits Trending", _st))
    return r or []


def mobile01_hot(limit=12):
    """Mobile01 投資與理財版最新討論串（伺服器端渲染，可直接解析標題）"""
    def _m01():
        r = get("https://www.mobile01.com/topiclist.php?f=291", timeout=25)
        out, seen = [], set()
        for blk in r.text.split('href="topicdetail.php?f=291&t=')[1:]:
            try:
                tid = blk.split('"')[0].split("&")[0]
                title = blk.split(">", 1)[1].split("<")[0].strip()
                if title and tid not in seen and len(title) > 4:
                    seen.add(tid)
                    out.append({"title": title,
                                "url": f"https://www.mobile01.com/topicdetail.php?f=291&t={tid}"})
            except Exception:
                continue
            if len(out) >= limit:
                break
        return out
    r, _ = chain("social_mobile01", ("Mobile01 投資與理財", _m01))
    return r or []


def cryptopanic_rss(limit=12):
    """CryptoPanic 熱門幣圈新聞/輿論聚合（公開 RSS，免金鑰）"""
    def _cp():
        import xml.etree.ElementTree as ET
        r = get("https://cryptopanic.com/news/rss/", timeout=25)
        root = ET.fromstring(r.content)
        out = []
        for item in root.iter("item"):
            t = (item.findtext("title") or "").strip()
            u = (item.findtext("link") or "").strip()
            if t:
                out.append({"title": t, "url": u})
            if len(out) >= limit:
                break
        return out
    r, _ = chain("social_cryptopanic", ("CryptoPanic RSS", _cp))
    return r or []


def cg_coin_sentiment(ids):
    """CoinGecko 每幣社群情緒：看多投票比例 + 社群規模（免費端點）"""
    def _cg():
        out = {}
        for cid in ids:
            try:
                j = gj(f"{CG}/coins/{cid}?localization=false&tickers=false"
                       f"&market_data=false&community_data=true&developer_data=false",
                       headers=cg_headers(), tries=1, timeout=20)
                cd = j.get("community_data") or {}
                out[cid] = {
                    "symbol": str(j.get("symbol", "")).upper(),
                    "vote_up_pct": j.get("sentiment_votes_up_percentage"),
                    "twitter_followers": cd.get("twitter_followers"),
                    "reddit_subscribers": cd.get("reddit_subscribers"),
                }
            except Exception as e:
                _log_fail(f"cg_sentiment/{cid}", e)
            time.sleep(1.5)   # 免費版限速
        return out
    r, _ = chain("social_coin_votes", ("CoinGecko 社群投票", _cg))
    return r or {}


def cg_trending():
    """CoinGecko 搜尋趨勢：散戶正在搜什麼幣（FOMO 溫度計）"""
    def _cg():
        j = gj(f"{CG}/search/trending", headers=cg_headers())
        return [{"symbol": c["item"].get("symbol"), "name": c["item"].get("name"),
                 "rank": c["item"].get("market_cap_rank")}
                for c in (j.get("coins") or [])[:10]]
    r, _ = chain("social_trending", ("CoinGecko Trending", _cg))
    return r or []


def social_sentiment(crypto_ids=None):
    return {
        # ── 台股 ──
        "ptt_stock": ptt_stock_hot(),                # PTT Stock（中文）
        "mobile01": mobile01_hot(),                  # Mobile01 投資與理財（中文）
        # 股市爆料同學會(CMoney)/Yahoo股市討論區/玩股網 為 JS 動態頁面，
        # 無公開 API → 由 Claude 分析時以 WebSearch（site: 指定）覆蓋，見 prompts/analysis.md
        # ── 幣圈 ──
        "reddit_crypto": reddit_crypto_hot(),        # Reddit 幣圈（英文）
        "cryptopanic": cryptopanic_rss(),            # CryptoPanic 輿論聚合（英文）
        "coin_sentiment": cg_coin_sentiment(crypto_ids or []),  # CoinGecko 每幣看多投票
        "trending_coins": cg_trending(),             # CoinGecko 搜尋趨勢幣
        # Kaito AI / Santiment / LunarCrush / CoinMarketCap 的 API 皆需付費或金鑰，
        # 由 Claude 以 WebSearch 抓其公開榜單與報導覆蓋，見 prompts/analysis.md
        # ── 美股 ──
        "reddit_us_stocks": reddit_us_stocks_hot(),  # Reddit 美股（英文）
        "stocktwits_trending": stocktwits_trending(),# StockTwits 熱議標的（英文）
        "note": "社群熱度是散戶情緒溫度計：極端樂觀常見於頭部、極端悲觀常見於底部。"
                "英文內容由 Claude 分析時附中文翻譯（中英對照）。",
    }


def macro(tickers_cfg, days=120):
    """總經指標：改為「逐檔合併」而非「整批擇一」。
    舊版用 chain() 全有全無：yfinance 抓到 3/9 檔就整批採用，缺 6 檔；
    新版依序用 yfinance → Stooq → Yahoo chart API 把缺的檔補齊。"""
    keys = list(tickers_cfg)
    merged, used = {}, []
    for name, fn in (("yfinance", lambda ks: yf_macro(ks, days)),
                     ("Stooq", lambda ks: stooq_macro(ks, days)),
                     ("YahooChartAPI", lambda ks: yahoo_chart_macro(ks, days))):
        missing = [t for t in keys if t not in merged]
        if not missing:
            break
        try:
            got = fn(missing) or {}
        except Exception as e:
            _log_fail(f"macro/{name}", e)
            got = {}
        if got:
            merged.update(got)
            used.append(f"{name}({len(got)})")
    PROVENANCE["macro"] = "+".join(used) if merged else "全部來源失敗"
    if not merged:
        FAILURES.append("macro: 三層來源皆失敗")
    out = {}
    for t, h in merged.items():
        last, prev = h[-1]["close"], h[-2]["close"]
        out[t] = {"label": tickers_cfg[t], "last": last,
                  "chg_pct": round((last - prev) / prev * 100, 2) if prev else None,
                  "history": h[-days:]}
    return out
