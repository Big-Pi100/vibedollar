# -*- coding: utf-8 -*-
"""巡检报告邮件发送（VPS 端执行）"""
import sys
sys.path.insert(0, '/opt/vibedollar')
import os
os.environ.setdefault('VIBEDOLLAR_HOME', '/opt/vibedollar')
from mailer import send_mail

subject = '[vibedollar巡检] 2026-08-27 20:31'
with open('/tmp/health_report.md', encoding='utf-8') as f:
    body = f.read()

try:
    result = send_mail('690861018@qq.com', subject, body)
    print('sent:', result)
except Exception as e:
    print('SEND_ERROR:', repr(e))
