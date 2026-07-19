#!/usr/bin/env python3
"""
幫你找出 Telegram chat id，並順便測試 bot 通不通。

用法：
  python3 scripts/get_telegram_chatid.py <你的BOT_TOKEN>

事前：先在 Telegram 裡對你的 bot 送一則訊息（隨便打「hi」），
      否則 Telegram 不會給我們任何對話紀錄。
"""
import re
import sys
import requests


def clean(t):
    """把貼上時常見的髒東西清掉：前後空白、引號、換行、不小心複製到的說明文字"""
    t = (t or "").strip().strip('"').strip("'").strip()
    # 從一堆文字裡把 token 撈出來（BotFather 的訊息常被整段複製）
    m = re.search(r"\d{6,12}:[A-Za-z0-9_-]{30,}", t)
    return m.group(0) if m else t


def main():
    if len(sys.argv) >= 2:
        token = clean(sys.argv[1])
    else:
        print("請貼上 BotFather 給你的 bot token（貼上後按 Enter）：")
        print("（整段訊息直接貼也可以，我會自己把 token 找出來）\n> ", end="")
        token = clean(sys.stdin.readline())

    if not token:
        print("\n✗ 沒有輸入任何內容。")
        sys.exit(1)

    if not re.fullmatch(r"\d{6,12}:[A-Za-z0-9_-]{30,}", token):
        print(f"\n✗ 這串看起來不像 Telegram bot token：\n    {token[:60]}")
        print("\n  正確格式長這樣（數字 + 冒號 + 一長串英數字）：")
        print("    <10 位數字>:<35 個左右的英文數字混合>")
        print("\n  找不到的話，去 Telegram 對 @BotFather 傳 /mybots，")
        print("  選你的 bot → API Token，就會再顯示一次。")
        sys.exit(1)

    # 先確認 token 有效
    me = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=20)
    if not me.ok:
        print(f"\n✗ Telegram 說這個 token 無效（{me.status_code}）。")
        print(f"    你輸入的是：{token[:12]}...{token[-6:]}（共 {len(token)} 字元）")
        print("\n  去 Telegram 對 @BotFather 傳 /mybots → 選你的 bot → API Token，")
        print("  重新複製一次完整字串。")
        sys.exit(1)
    bot = me.json()["result"]
    print(f"✓ Bot 有效：@{bot['username']}（{bot.get('first_name')}）\n")

    r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20)
    updates = r.json().get("result", [])
    chats = {}
    for u in updates:
        msg = u.get("message") or u.get("channel_post") or {}
        c = msg.get("chat")
        if c:
            chats[c["id"]] = c

    if not chats:
        print("✗ 找不到任何對話。")
        print("\n請先做這件事：")
        print(f"  1. 在 Telegram 搜尋 @{bot['username']}")
        print("  2. 按 START，然後隨便傳一則訊息（打「hi」就好）")
        print("  3. 再跑一次這個指令")
        sys.exit(1)

    print("找到以下對話：\n")
    for cid, c in chats.items():
        name = c.get("title") or f"{c.get('first_name', '')} {c.get('last_name', '')}".strip()
        print(f"  CHAT_ID = {cid}")
        print(f"  對象     = {name}（{c.get('type')}）\n")

    first = list(chats)[0]
    print("─" * 52)
    print("把這個值填進 GitHub Secret「TELEGRAM_CHAT_ID」：\n")
    print(f"    {first}\n")
    print("─" * 52)

    # 送一則測試訊息確認整條路都通
    t = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": first,
                            "text": "✅ 設定成功！每日財經晨報會從這裡推送給你。",
                            "parse_mode": "HTML"}, timeout=20)
    if t.ok:
        print("\n✓ 已送出測試訊息，去 Telegram 看看收到了沒。")
    else:
        print(f"\n⚠ 測試訊息送不出去：{t.text[:200]}")


if __name__ == "__main__":
    main()
