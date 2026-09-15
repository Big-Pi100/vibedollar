"""存量钱包迁移: credit_usd → credit_cny (2026-09-10 owner 定调)。

背景: 分币种前钱包是单一美元余额; 微信充值按 7.2 折成美元。改为双钱包后,
存量美元额度按 **7.2** 折回人民币 (该汇率正是当初生成这些美元额度的除数,
即"还给用户当初付的人民币"), credit_usd 清零。

安全: 默认 **dry-run** (只打印计划); `--apply` 才写库, 且先落快照表
`api_keys_wallet_snapshot_<TS>` (可完整回滚)。

用法:
  python scripts/migrate_wallet_split.py            # dry-run
  python scripts/migrate_wallet_split.py --apply    # 执行
"""
from __future__ import annotations

import argparse
import datetime as _dt
import os
import sys

RATE = 7.2  # USD → CNY (当初微信充值的折算汇率)

# 2026-09-15 (P1 后续修正): 不内嵌口令, 但缺环境变量时读权威真源 .env
if not os.environ.get("VIBEDOLLAR_PG_DSN"):
    try:
        with open("/opt/vibedollar/.env", encoding="utf-8") as _f:
            for _ln in _f:
                if _ln.strip().startswith("VIBEDOLLAR_PG_DSN="):
                    os.environ["VIBEDOLLAR_PG_DSN"] = _ln.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    except OSError:
        pass
DSN = os.environ["VIBEDOLLAR_PG_DSN"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真正写库 (默认 dry-run)")
    ap.add_argument("--rate", type=float, default=RATE)
    args = ap.parse_args()

    import psycopg2

    conn = psycopg2.connect(DSN)
    conn.autocommit = False
    cur = conn.cursor()

    cur.execute("""SELECT api_key, email, account_kind, tier, credit_usd, credit_cny
                   FROM api_keys WHERE COALESCE(credit_usd,0) <> 0
                   ORDER BY credit_usd DESC""")
    rows = cur.fetchall()

    total_usd = sum(float(r[4] or 0) for r in rows)
    total_cny = sum(round(float(r[4] or 0) * args.rate, 6) for r in rows)
    print(f"rate = {args.rate}")
    print(f"accounts to migrate = {len(rows)} | total credit_usd = {total_usd:.4f} "
          f"-> credit_cny = {total_cny:.4f}")
    print(f"{'api_key':22} {'kind':10} {'tier':8} {'usd':>10} -> {'cny':>12} {'existing_cny':>12}")
    for key, email, kind, tier, usd, cny in rows:
        print(f"{key[:20]:22} {str(kind):10} {str(tier):8} {float(usd or 0):>10.4f} -> "
              f"{round(float(usd or 0) * args.rate, 6):>12.4f} {float(cny or 0):>12.4f}")

    if not args.apply:
        print("\nDRY-RUN — 未写库。加 --apply 执行。")
        conn.rollback()
        conn.close()
        return 0

    ts = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    snap = f"api_keys_wallet_snapshot_{ts}"
    print(f"\nAPPLY: snapshot -> {snap}")
    cur.execute(f"""CREATE TABLE {snap} AS
                    SELECT api_key, credit_usd, credit_cny, billing_currency, now() AS snap_ts
                    FROM api_keys""")
    cur.execute("""UPDATE api_keys
                   SET credit_cny = ROUND((COALESCE(credit_cny,0)
                                           + COALESCE(credit_usd,0) * %s)::numeric, 6),
                       credit_usd = 0
                   WHERE COALESCE(credit_usd,0) <> 0""", (args.rate,))
    moved = cur.rowcount
    cur.execute("SELECT COUNT(*), COALESCE(SUM(credit_usd),0), COALESCE(SUM(credit_cny),0) "
                "FROM api_keys")
    cnt, sum_usd, sum_cny = cur.fetchone()
    conn.commit()
    print(f"migrated rows = {moved}")
    print(f"after: accounts = {cnt} | sum credit_usd = {float(sum_usd):.4f} | "
          f"sum credit_cny = {float(sum_cny):.4f}")
    print(f"rollback: UPDATE api_keys a SET credit_usd = s.credit_usd, "
          f"credit_cny = s.credit_cny FROM {snap} s WHERE a.api_key = s.api_key;")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
