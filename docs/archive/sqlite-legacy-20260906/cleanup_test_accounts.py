#!/usr/bin/env python3
"""删除 13 个测试账号（review 复检：生产库历史测试残留）。
dry-run 默认，--commit 才真正删除。"""
import sqlite3, sys

DB = "/opt/vibedollar/data/mcp_store.db"
# 测试账号匹配：@test.com / @t.com / @vibedollar.dev(开发域名) / deploy-verify / smoke / qa_ / dbg_ / re_ 前缀
TEST_PATTERNS = [
    "%@test.com", "%@t.com", "%@vibedollar.dev", "deploy-verify%", "smoke%", "qa_%", "dbg_%", "re_%",
]

def main():
    commit = "--commit" in sys.argv
    db = sqlite3.connect(DB)
    try:
        cond = " OR ".join(["email LIKE ?"] * len(TEST_PATTERNS))
        params = TEST_PATTERNS
        rows = db.execute(
            f"SELECT api_key, email, credit_usd, status FROM api_keys WHERE {cond}", params
        ).fetchall()
        print(f"匹配测试账号 {len(rows)} 个:")
        for r in rows:
            print(f"  {r[1][:32]:<34} credit={r[2]:.2f} status={r[3]}")

        # 确认真实用户（qq/gmail/其他非测试域名）保留
        real = db.execute(
            "SELECT email FROM api_keys WHERE email NOT LIKE '%@test.com' AND email NOT LIKE '%@t.com' "
            "AND email NOT LIKE '%@vibedollar.dev' "
            "AND email NOT LIKE 'deploy-verify%' AND email NOT LIKE 'smoke%' AND email NOT LIKE 'qa_%' "
            "AND email NOT LIKE 'dbg_%' AND email NOT LIKE 're_%'"
        ).fetchall()
        print(f"\n保留的非测试账号 {len(real)} 个:")
        for r in real:
            print(f"  {r[0]}")

        if not commit:
            print("\n[DRY-RUN] 未删除。确认无误加 --commit 执行。")
            return

        # 删除: 先删关联表, 再删 api_keys
        keys = [r[0] for r in rows]
        if not keys:
            print("无测试账号可删")
            return
        ph = ",".join("?" * len(keys))
        db.execute(f"DELETE FROM usage_log WHERE api_key IN ({ph})", keys)
        db.execute(f"DELETE FROM credit_logs WHERE api_key IN ({ph})", keys)
        db.execute(f"DELETE FROM email_verifications WHERE email IN (SELECT email FROM api_keys WHERE ({cond}))", params)
        db.execute(f"DELETE FROM subscriptions WHERE api_key IN ({ph})", keys)
        cur = db.execute(f"DELETE FROM api_keys WHERE ({cond})", params)
        db.commit()
        print(f"\n[COMMIT] 已删除 {cur.rowcount} 个测试账号及其关联记录")
    finally:
        db.close()

if __name__ == "__main__":
    main()
