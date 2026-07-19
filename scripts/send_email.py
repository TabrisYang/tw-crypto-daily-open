#!/usr/bin/env python3
"""用 Gmail SMTP 寄出晨報：內文是摘要，附件是完整互動圖表報告。"""
import os, smtplib, json
from email.message import EmailMessage
from datetime import datetime, timedelta, timezone

import yaml

TPE = timezone(timedelta(hours=8))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RDIR = os.path.join(ROOT, "reports")


def main():
    with open(os.path.join(ROOT, "config.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    ec = cfg.get("email", {})
    if not ec.get("enabled"):
        print("email 已停用，略過")
        return

    user = os.environ.get("GMAIL_USER")
    pwd = os.environ.get("GMAIL_APP_PASSWORD")
    to = ec.get("to")
    missing = [k for k, v in (("GMAIL_USER", user), ("GMAIL_APP_PASSWORD", pwd)) if not v]
    if missing:
        raise SystemExit(f"✗ 缺少 GitHub Secret：{', '.join(missing)}"
                         "（Settings → Secrets and variables → Actions 新增）")
    if not to:
        raise SystemExit("✗ config.yaml 的 email.to 未設定")
    today = datetime.now(TPE).strftime("%Y-%m-%d")

    with open(os.path.join(RDIR, "email.html"), encoding="utf-8") as f:
        body = f.read()

    headline = ""
    ap = os.path.join(RDIR, "analysis.json")
    if os.path.exists(ap):
        try:
            headline = json.load(open(ap, encoding="utf-8")).get("headline", "")
        except Exception:
            pass

    msg = EmailMessage()
    msg["Subject"] = f"{ec.get('subject_prefix','晨報')} {today}" + (f"｜{headline}" if headline else "")
    msg["From"] = user
    msg["To"] = to
    msg.set_content("此信件為 HTML 格式，請用支援 HTML 的信箱檢視。完整圖表報告見附件。")
    msg.add_alternative(body, subtype="html")

    report = os.path.join(RDIR, f"report_{today}.html")
    if os.path.exists(report):
        with open(report, "rb") as f:
            msg.add_attachment(f.read(), maintype="text", subtype="html",
                               filename=f"report_{today}.html")

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(user, pwd)
        s.send_message(msg)
    print(f"✓ 已寄至 {to}")


if __name__ == "__main__":
    main()
