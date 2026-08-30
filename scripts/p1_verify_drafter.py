#!/usr/bin/env python3
"""VPS A2 验证: 生成 + 查看结果。"""
import sys
sys.path.insert(0, "/opt/vibedollar/scripts")
sys.path.insert(0, "/opt/vibedollar")

import subprocess
r = subprocess.run(["python3", "scripts/email_drafter.py", "--id", "1"],
                   capture_output=True, text=True, cwd="/opt/vibedollar", timeout=120)
print("=== 运行输出 ===")
print(r.stdout[-800:] or r.stderr[-500:])

from marketing_db import get_email
e = get_email(1)
if not e or not e["subject"]:
    print("\n❌ 未生成")
    sys.exit(1)
print("\n=== 生成的邮件 ===")
print("Subject:", e["subject"])
print("---")
print(e["body"][:1000])
print("---")
print("decision_log:", e["decision_log"][:250])
