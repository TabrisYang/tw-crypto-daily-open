#!/usr/bin/env python3
"""
一次性回補：三大法人台指期未平倉淨口數（近 15 天）。

為什麼需要這支：期交所的「歷史區間下載」端點會擋雲端主機（GitHub Actions 在美國），
但從你自己的電腦（台灣住宅網路）抓完全正常。跑一次把完整序列灌進 reports/data.json
的快取，之後每天雲端用 OpenAPI「每日一筆」自動續尾，曲線就一直是滿的。

用法（在專案根目錄）：
    python3 scripts/backfill_futures.py
    git add reports/data.json && git commit -m "回補台指期未平倉序列" && git push
"""
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sources as S

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "reports", "data.json")


def main():
    print("→ 從期交所抓取近 15 天三大法人台指期未平倉 …")
    rows = S.futures_oi()   # 主來源（區間 CSV）在本機網路應可成功
    src = S.PROVENANCE.get("futures_oi")
    if not rows:
        print("✗ 抓取失敗（連本機都失敗代表期交所端點異常，稍後再試）")
        for e in S.FAILURES[-5:]:
            print("   -", e)
        sys.exit(1)
    print(f"   來源：{src}，共 {len(rows)} 筆（{rows[0]['date']} → {rows[-1]['date']}）")
    if len(rows) < 5:
        print("⚠ 只抓到少量資料——主來源（區間 CSV）失敗、落到單日備援。詳細錯誤：")
        for e in S.FAILURES:
            if "futures" in e.lower() or "taifex" in e.lower() or "TAIFEX" in e:
                print("   -", e)
        print("   ↑ 請把以上錯誤訊息貼給 Claude 診斷。")

    if not os.path.exists(DATA):
        # data.json 過去被 .gitignore 擋住（已修正），第一次跑可能還沒被雲端 commit 下來。
        # 沒關係：先建一個只含期貨序列的殼，之後雲端會自動合併補齊其他欄位。
        print("ℹ 本地沒有 reports/data.json（等雲端下次執行就會 commit 完整版），先建立快取殼。")
        data = {}
    else:
        with open(DATA, encoding="utf-8") as f:
            data = json.load(f)

    old = (data.get("tw") or {}).get("futures_oi") or []
    by = {r["date"]: r for r in old}
    by.update({r["date"]: r for r in rows})
    merged = [by[k] for k in sorted(by)][-10:]
    data.setdefault("tw", {})["futures_oi"] = merged
    data.setdefault("provenance", {})["futures_oi"] = f"{src}（本機回補）"

    with open(DATA, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"✓ 已寫入 {len(merged)} 筆到 reports/data.json")
    print("  接著執行：git add reports/data.json && "
          "git commit -m \"回補台指期未平倉序列\" && git push")
    print("  之後每天雲端會自動在尾巴補上最新一天，不用再跑這支。")


if __name__ == "__main__":
    main()
