# -*- coding: utf-8 -*-
"""发送巡检报告邮件（mailer 不自动读 .env，需先注入）"""
import os, sys

with open("/opt/vibedollar/.env", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k, v)

sys.path.insert(0, "/opt/vibedollar")
from mailer import send_mail

body = open("/tmp/health_report.md", encoding="utf-8").read()
print("sent:", send_mail("690861018@qq.com", "[vibedollar巡检] 2026-08-31 13:34", body))
