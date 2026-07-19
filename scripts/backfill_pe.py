#!/usr/bin/env python3
"""
歷史本益比回補（一次性執行，之後每天自動累加）

為什麼要這個：
  「本益比 24 倍」是貴還是便宜？沒有歷史脈絡就沒有意義。
  要看它在自己過去 3 年的分布裡站在第幾百分位。
  第 90 百分位 = 比過去 3 年 90% 的時間都貴。

為什麼不爬 Goodinfo / Wantgoo / HiStock：
  它們的使用條款明文禁止自動化擷取，而且反爬蟲會封 IP。
  證交所與櫃買中心官方就有這份資料，免費、合法、穩定。

用法：
  python scripts/backfill_pe.py            # 回補 3 年
  python scripts/backfill_pe.py --years 5  # 回補 5 年

上市股很快（每檔每月一次請求）。
上櫃股較慢（官方只提供「每日全市場」檔案，得逐日抓），3 年約 15–25 分鐘。
跑完會存成 reports/pe_history.json 並 commit，之後就不用再跑了。
"""
import os
import sys
import json
import time
import argparse
from datetime import datetime, timedelta

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sources as S

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "reports", "pe_history.json")


def months_back(n):
    d = datetime.now(S.TPE).replace(day=1)
    out = []
    for _ in range(n):
        out.append(d)
        d = (d - timedelta(days=1)).replace(day=1)
    return out


def days_back(n):
    d = datetime.now(S.TPE)
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out


def load_existing():
    if os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def merge(hist, code, rows):
    """以日期為 key 去重合併"""
    cur = {r["date"]: r for r in hist.get(code, [])}
    for r in rows:
        if r.get("pe") or r.get("pb"):
            cur[r["date"]] = r
    hist[code] = sorted(cur.values(), key=lambda r: r["date"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=float, default=3)
    args = ap.parse_args()

    with open(os.path.join(ROOT, "config.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    codes = [str(s["code"]) for s in cfg["taiwan_stocks"]]

    print("查詢市場別 …")
    meta = S.resolve_stocks(codes)
    listed = [c for c in codes if meta[c]["market"] == "上市"]
    otc = [c for c in codes if meta[c]["market"] == "上櫃"]
    label = lambda c: meta[c]["name"] + "(" + c + ")"
    print("  上市 %d 檔：%s" % (len(listed), "、".join(label(c) for c in listed)))
    print("  上櫃 %d 檔：%s" % (len(otc), "、".join(label(c) for c in otc)))

    hist = load_existing()
    n_months = int(args.years * 12)

    # ── 上市：每檔每月一次請求（快）────────────────
    if listed:
        print(f"\n回補上市股（{n_months} 個月）…")
        for c in listed:
            got = 0
            for d in months_back(n_months):
                try:
                    rows = S.twse_pe_month(c, d)
                    merge(hist, c, rows)
                    got += len(rows)
                except Exception as e:
                    print(f"    {c} {d:%Y-%m} 失敗：{type(e).__name__}", file=sys.stderr)
                time.sleep(0.8)
            print(f"  {meta[c]['name']}({c})  {got} 筆")

    # ── 上櫃：官方只有「每日全市場」檔案（慢）──────
    if otc:
        n_days = int(args.years * 245)   # 一年約 245 個交易日
        print(f"\n回補上櫃股（逐日抓 {n_days} 天，這段比較久，請耐心等）…")
        want = set(otc)
        done = 0
        for i, d in enumerate(days_back(n_days)):
            try:
                day = S.tpex_pe_day(d)
                for c in want:
                    if c in day:
                        merge(hist, c, [day[c]])
                if day:
                    done += 1
            except Exception:
                pass
            if (i + 1) % 50 == 0:
                print(f"  已處理 {i+1}/{n_days} 天（成功 {done} 天）…")
                # 邊跑邊存，中途斷線也不會全白做
                with open(OUT, "w", encoding="utf-8") as f:
                    json.dump(hist, f, ensure_ascii=False)
            time.sleep(0.6)
        for c in otc:
            print(f"  {meta[c]['name']}({c})  {len(hist.get(c, []))} 筆")

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False)

    print(f"\n✓ 已輸出 {OUT}（{os.path.getsize(OUT)/1024:.0f} KB）")
    print("\n各標的本益比歷史分布：")
    print("  %-16s%6s%8s%8s%8s%8s%8s" % ("標的", "筆數", "最低", "中位", "最高", "目前", "百分位"))
    for c in codes:
        rows = [r for r in hist.get(c, []) if r.get("pe")]
        if not rows:
            print("  %-16s%6s" % (label(c), "無資料"))
            continue
        pes = sorted(r["pe"] for r in rows)
        cur = rows[-1]["pe"]
        rank = sum(1 for x in pes if x < cur) / len(pes) * 100
        print("  %-16s%6d%8.1f%8.1f%8.1f%8.1f%7.0f%%" % (
            label(c), len(pes), pes[0], pes[len(pes) // 2], pes[-1], cur, rank))

    print("\n記得把 reports/pe_history.json commit 進 repo，之後每天會自動累加一筆。")


if __name__ == "__main__":
    main()
