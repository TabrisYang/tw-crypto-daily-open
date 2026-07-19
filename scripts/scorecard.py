#!/usr/bin/env python3
"""
預測記分卡 —— 讓這份報告為自己說過的話負責。

一份不追蹤命中率的分析報告，跟星座運勢沒有本質差別。

流程：
  1. 每天分析完，把當天的預測存進 reports/predictions/YYYY-MM-DD.json
  2. 隔天抓到新價格後，回頭比對昨天（及更早）的預測對不對
  3. 累積命中率、各標的表現、情境機率校準度 → 寫進 reports/scorecard.json
  4. 報告最上方顯示，Claude 分析時也會讀到（知道自己哪裡常錯）

判定規則（避免自我感覺良好）：
  偏多 → 隔日收盤上漲          算對
  偏空 → 隔日收盤下跌          算對
  中性 → 隔日漲跌幅在 ±0.5% 內  算對（不然中性永遠不會錯，沒意義）
"""
import os
import json
import glob
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RDIR = os.path.join(ROOT, "reports")
PDIR = os.path.join(RDIR, "predictions")
NEUTRAL_BAND = 0.5   # 中性判定的容許區間 (%)

# GitHub Actions 的 runner 時區是 UTC，排程在 00:00 UTC（= 台北 08:00）。
# 用 naive 的 datetime.now() 拿到的 UTC 日期在台北早上會差一天，跟 fetch_data /
# render_report 用的台北日期對不上 → 預測檔名錯亂。整份專案一律用台北時間。
TPE = timezone(timedelta(hours=8))


def load(p, d=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return d


def _d(obj, key):
    """analysis.json 是模型產出的，某欄位可能是 null / 型別不對 → 一律正規化成 dict"""
    v = obj.get(key) if isinstance(obj, dict) else None
    return v if isinstance(v, dict) else {}


def _l(obj, key):
    v = obj.get(key) if isinstance(obj, dict) else None
    return v if isinstance(v, list) else []


def save_predictions(analysis, data, today):
    """把今天的預測釘在牆上，之後無法賴帳"""
    os.makedirs(PDIR, exist_ok=True)
    tw = _d(data, "tw")
    stocks = _d(tw, "stocks")
    cmk = {c["id"]: c for c in _l(_d(data, "crypto"), "markets")
           if isinstance(c, dict) and c.get("id")}

    preds = {"date": today, "regime": _d(analysis, "market_regime").get("label"),
             "regime_confidence": _d(analysis, "market_regime").get("confidence"),
             "scenarios": _d(analysis, "scenarios"), "items": []}

    # 台股預測只在「今天有開盤」的日子記錄。
    # 六日台股本來就沒開盤：若照樣記錄，隔天批改時價格根本沒動，
    # 「中性」全對、「偏多/偏空」全錯 —— 統計就被垃圾樣本污染了。
    tw_open = data.get("tw_market_open_today")
    if tw_open is None:   # 舊版 data.json 沒有這個欄位 → 用星期幾判斷
        tw_open = datetime.now(TPE).weekday() < 5

    if tw_open:
        for s in _l(_d(analysis, "taiwan"), "stocks"):
            if not isinstance(s, dict):
                continue
            code = str(s.get("code"))
            h = _l(stocks.get(code) if isinstance(stocks.get(code), dict) else {}, "history")
            if not h or h[-1].get("close") is None:
                continue
            rng = s.get("expected_range") if isinstance(s.get("expected_range"), dict) else {}
            preds["items"].append({
                "kind": "tw", "id": code,
                "name": stocks[code].get("name", code),
                "market": stocks[code].get("market"),
                "signal": s.get("signal"),
                "price_at_call": h[-1]["close"],
                # 預測區間（下一交易日收盤的預期範圍）——之後會驗證有沒有涵蓋實際值
                "range_low": rng.get("low"), "range_high": rng.get("high"),
                # 記下「當時最後一根 K 棒的日期」。批改時必須出現更新的 K 棒
                # 才算市場真的走過一天（跳過週末與國定假日）。
                "as_of": h[-1].get("date"),
            })
    else:
        print("  台股今日休市 → 不記錄台股預測（加密貨幣照常）")

    for c in _l(_d(analysis, "crypto"), "coins"):
        if not isinstance(c, dict):
            continue
        cid = c.get("id")
        m = cmk.get(cid)
        if not m or m.get("price") is None:
            continue
        rng = c.get("expected_range") if isinstance(c.get("expected_range"), dict) else {}
        preds["items"].append({
            "kind": "crypto", "id": cid, "name": m.get("symbol", cid),
            "signal": c.get("signal"), "price_at_call": m.get("price"),
            "range_low": rng.get("low"), "range_high": rng.get("high"),
        })

    idx = _l(tw, "index")
    if idx and idx[-1].get("close") is not None:
        preds["index_at_call"] = idx[-1]["close"]

    with open(os.path.join(PDIR, f"{today}.json"), "w", encoding="utf-8") as f:
        json.dump(preds, f, ensure_ascii=False, indent=1)
    return preds


def _price_now(kind, pid, data, as_of=None):
    if kind == "tw":
        st = _d(_d(_d(data, "tw"), "stocks"), pid)
        h = _l(st, "history")
        if not h:
            return None
        last = h[-1]
        # 交易日檢查：預測當時的最後一根 K 棒之後，必須出現「更新日期」的 K 棒
        # 才能批改。否則（週末、國定假日、資料沿用快取）先擱置，等真正開盤再算。
        if as_of and str(last.get("date") or "") <= str(as_of):
            return None
        return last.get("close")
    for c in _l(_d(data, "crypto"), "markets"):
        if isinstance(c, dict) and c.get("id") == pid:
            return c.get("price")
    return None


def _verdict(signal, chg):
    if chg is None or not signal:
        return None
    if signal == "偏多":
        return chg > 0
    if signal == "偏空":
        return chg < 0
    if signal == "中性":
        return abs(chg) <= NEUTRAL_BAND
    return None


def grade(data, today):
    """回頭批改所有還沒批改、且已經有隔日價格的預測"""
    files = sorted(glob.glob(os.path.join(PDIR, "*.json")))
    graded = []

    for fp in files:
        p = load(fp)
        if not isinstance(p, dict) or not p or p.get("date") == today:
            continue
        changed = False

        # ── 一次性資料清洗：舊版程式在週末也記錄了台股預測，
        #    價格根本沒動就被批改（中性全對、多空全錯），污染統計。
        #    凡「預測日期是週六/週日」的檔案，其台股項目一律移除（幣照常）。
        #    統計每次都從檔案重算，清掉之後歷史命中率就乾淨了。
        try:
            wd = datetime.strptime(str(p.get("date")), "%Y-%m-%d").weekday()
        except ValueError:
            wd = None
        if wd is not None and wd >= 5:
            kept = [it for it in _l(p, "items")
                    if not (isinstance(it, dict) and it.get("kind") == "tw")]
            if len(kept) != len(_l(p, "items")):
                p["items"] = kept
                p["note"] = "週末檔：台股預測已清除（舊版程式誤記，防止污染命中率統計）"
                changed = True

        for it in _l(p, "items"):
            if not isinstance(it, dict) or "correct" in it:   # 壞資料 / 已批改過
                continue
            # 舊檔沒有 as_of → 用預測日期兜底：同樣要等「更新日期的 K 棒」出現才批改
            as_of = it.get("as_of") or (p.get("date") if it.get("kind") == "tw" else None)
            now = _price_now(it.get("kind"), it.get("id"), data, as_of)
            if now is None or not it.get("price_at_call"):
                continue
            chg = (now - it["price_at_call"]) / it["price_at_call"] * 100
            it["price_later"] = round(now, 4)
            it["chg_pct"] = round(chg, 2)
            it["correct"] = _verdict(it.get("signal"), chg)
            # 區間驗證：預測時給的「明日預期區間」有沒有涵蓋實際價格
            lo, hi = it.get("range_low"), it.get("range_high")
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and hi > lo:
                it["range_hit"] = lo <= now <= hi
                it["range_width_pct"] = round((hi - lo) / it["price_at_call"] * 100, 2)
            changed = True
        if changed:
            with open(fp, "w", encoding="utf-8") as f:
                json.dump(p, f, ensure_ascii=False, indent=1)
        graded.append(p)

    # ── 統計 ──────────────────────────────────────────
    def _items(p):
        return [it for it in _l(p, "items")
                if isinstance(it, dict) and it.get("correct") is not None]

    def _key(it):
        nm = it.get("name") or it.get("id") or "—"
        return f"{nm}({it.get('id')})" if it.get("kind") == "tw" else str(nm)

    all_items = [it for p in graded for it in _items(p)]
    if not all_items:
        return {"status": "尚未累積足夠樣本", "n": 0,
                "note": "第一次執行時沒有歷史預測可比對，跑幾天之後這裡就會出現命中率。"}

    def rate(items):
        if not items:
            return None
        return round(sum(1 for i in items if i["correct"]) / len(items) * 100, 1)

    by_signal = {}
    for sig in ("偏多", "偏空", "中性"):
        sub = [i for i in all_items if i.get("signal") == sig]
        if sub:
            by_signal[sig] = {"n": len(sub), "hit_rate": rate(sub)}

    by_item = {}
    for it in all_items:
        b = by_item.setdefault(_key(it), {"n": 0, "hit": 0, "avg_chg": []})
        b["n"] += 1
        b["hit"] += 1 if it["correct"] else 0
        b["avg_chg"].append(it.get("chg_pct") or 0)
    for k, b in by_item.items():
        b["hit_rate"] = round(b["hit"] / b["n"] * 100, 1)
        b["avg_chg"] = round(sum(b["avg_chg"]) / len(b["avg_chg"]), 2)
        del b["hit"]

    tw_items = [i for i in all_items if i.get("kind") == "tw"]
    cr_items = [i for i in all_items if i.get("kind") == "crypto"]

    # ── 基準對照：命中率要贏過「無腦策略」才有價值 ──────────
    # 無腦全押偏多的命中率 = 上漲樣本占比；全押偏空 = 下跌樣本占比。
    # 報告命中率若沒有明顯高於兩者的最大值，代表方向判斷沒有超額資訊。
    def _base(items):
        if not items:
            return None
        up = sum(1 for i in items if (i.get("chg_pct") or 0) > 0)
        dn = sum(1 for i in items if (i.get("chg_pct") or 0) < 0)
        return {"always_long": round(up / len(items) * 100, 1),
                "always_short": round(dn / len(items) * 100, 1)}
    baselines = {"all": _base(all_items), "tw": _base(tw_items),
                 "crypto": _base(cr_items)}

    # ── 區間預測驗證 ───────────────────────────────────────
    rng_items = [i for i in all_items if isinstance(i.get("range_hit"), bool)]
    range_stats = None
    if rng_items:
        widths = [i["range_width_pct"] for i in rng_items
                  if isinstance(i.get("range_width_pct"), (int, float))]
        range_stats = {
            "n": len(rng_items),
            "hit_rate": round(sum(1 for i in rng_items if i["range_hit"])
                              / len(rng_items) * 100, 1),
            "avg_width_pct": round(sum(widths) / len(widths), 2) if widths else None,
            "note": "區間命中率高但平均寬度也大 = 用超寬區間灌水，沒有預測價值；"
                    "理想是寬度貼近 1–1.5 倍 ATR 且命中率 ≥70%。",
        }

    # 最近 10 個交易日的滾動命中率（看是不是最近開始失準）
    recent = [it for p in graded[-10:] for it in _items(p)]

    # 表現最差的標的 —— 誠實揭露，不藏
    worst = sorted([(k, v) for k, v in by_item.items() if v["n"] >= 3],
                   key=lambda x: x[1]["hit_rate"])[:3]
    best = sorted([(k, v) for k, v in by_item.items() if v["n"] >= 3],
                  key=lambda x: -x[1]["hit_rate"])[:3]

    # ── 自我修正：把「檢討」變成隔天必須遵守的「調整指令」──
    # 這些規則會寫進 scorecard.json，Claude 分析的 prompt 要求它必須讀取並照做，
    # 並在 self_correction 欄位交代今天實際做了哪些調整 → 形成閉環。
    adjustments = []
    for sig, v in by_signal.items():
        if v["n"] >= 8 and v["hit_rate"] is not None and v["hit_rate"] < 45:
            adjustments.append(
                f"「{sig}」訊號過去 {v['n']} 次僅命中 {v['hit_rate']}%，"
                f"今天要提高給出「{sig}」的門檻：除非有多重獨立證據，否則改給中性並說明原因。")
    for k, v in by_item.items():
        if v["n"] >= 3 and v["hit_rate"] <= 34:
            adjustments.append(
                f"{k} 已連續看錯（{v['n']} 次僅命中 {v['hit_rate']}%），"
                f"今天對它的判斷信心必須調降，且要明確指出過去為什麼看錯（動能誤判？消息面滯後？）。")
    ov = rate(all_items)
    rc = rate(recent)
    if ov is not None and rc is not None and len(recent) >= 8 and rc < ov - 15:
        adjustments.append(
            f"近期命中率（{rc}%）明顯低於整體（{ov}%），市場狀態可能已改變，"
            f"今天優先檢查 market_regime 判斷是否過時。")
    # 基準對照：連無腦策略都贏不了，代表方向判斷沒有超額資訊
    ba = baselines.get("all") or {}
    best_base = max(ba.get("always_long") or 0, ba.get("always_short") or 0)
    if ov is not None and len(all_items) >= 15 and ov <= best_base:
        adjustments.append(
            f"整體命中率（{ov}%）沒有贏過無腦基準（全押單邊可達 {best_base}%），"
            f"代表目前的方向判斷沒有超額資訊——今天所有 signal 都要更保守，"
            f"並優先檢討是不是在逆勢猜反轉。")
    # 區間校準
    if range_stats and range_stats["n"] >= 10:
        if range_stats["hit_rate"] < 60:
            adjustments.append(
                f"預測區間命中率僅 {range_stats['hit_rate']}%，區間給得太窄或方向偏誤，"
                f"今天請以 1.5×ATR 為半徑重新校準 expected_range。")
        elif (range_stats.get("avg_width_pct") or 0) > 8:
            adjustments.append(
                f"預測區間平均寬度 {range_stats['avg_width_pct']}% 過寬（灌水嫌疑），"
                f"今天請收斂到約 1–1.5×ATR，寧可命中率降一點也要有資訊量。")

    sc = {
        "status": "運作中",
        "days_tracked": len(graded),
        "n": len(all_items),
        "overall_hit_rate": rate(all_items),
        "recent10_hit_rate": rate(recent),
        "tw_hit_rate": rate(tw_items),
        "crypto_hit_rate": rate(cr_items),
        "by_signal": by_signal,
        "by_item": by_item,
        "baselines": baselines,            # 無腦全多/全空的基準命中率（要贏它才有價值）
        "range_stats": range_stats,        # 預測區間的命中率與平均寬度
        "auto_adjustments": adjustments,   # 今天分析「必須」執行的修正指令
        "best": [{"name": k, **v} for k, v in best],
        "worst": [{"name": k, **v} for k, v in worst],
        "baseline_note": "隨機猜的期望命中率約 40–50%（三選一但中性難中）。低於 50% 代表這份報告的方向判斷沒有價值，"
                         "應該調整 prompt 或直接忽略 signal 欄位、只看事實與數據。",
    }

    # 昨天的情境機率 → 給今天的 Claude 對照（防止機率每天無腦照抄）
    if graded:
        last_p = graded[-1]
        if isinstance(last_p.get("scenarios"), dict):
            sc["yesterday_scenarios"] = {"date": last_p.get("date"),
                                         **last_p["scenarios"]}

    # 昨天的預測 vs 今天結果 —— 報告最上方要顯示的「昨日回顧」
    y = [p for p in graded if _items(p)]
    if y:
        last = y[-1]
        sc["last_review"] = {
            "date": last.get("date"),
            "regime": last.get("regime"),
            "hit_rate": rate(_items(last)),
            "items": [{"name": _key(i), "signal": i.get("signal"),
                       "chg_pct": i.get("chg_pct"), "correct": i.get("correct")}
                      for i in _items(last)],
        }
    return sc


def main():
    os.makedirs(RDIR, exist_ok=True)
    data = load(os.path.join(RDIR, "data.json"))
    an = load(os.path.join(RDIR, "analysis.json"))
    if not isinstance(data, dict) or not data:
        print("找不到 data.json"); return
    today = datetime.now(TPE).strftime("%Y-%m-%d")

    # 先批改舊預測（用今天的新價格）
    sc = grade(data, today)
    with open(os.path.join(RDIR, "scorecard.json"), "w", encoding="utf-8") as f:
        json.dump(sc, f, ensure_ascii=False, indent=1)

    # 再存今天的新預測（如果分析已經產出；workflow 第一次呼叫時 analysis.json 還不存在）
    if isinstance(an, dict) and an:
        save_predictions(an, data, today)
        print(f"✓ 已記錄 {today} 的預測")

    if sc.get("n"):
        print(f"✓ 記分卡：追蹤 {sc['days_tracked']} 天 / {sc['n']} 筆預測，"
              f"總命中率 {sc['overall_hit_rate']}%（近 10 日 {sc['recent10_hit_rate']}%）")
        for w in sc.get("worst", []):
            print(f"  ✗ 最常看錯：{w['name']} {w['hit_rate']}% ({w['n']} 次)")
    else:
        print("✓ 記分卡：尚無歷史預測可比對（第一天正常）")


if __name__ == "__main__":
    main()
