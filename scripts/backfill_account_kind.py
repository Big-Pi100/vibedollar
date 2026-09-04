"""account_kind 分类回填 (2026-09-04 — 显式账号类型根治口径误判).

规则 (用户定调: 3 个 qq/126 测试账号按真实客户对待, 不特殊排除):
  internal : is_marketing=1 (mkt_01..10/comp_01) 或 key LIKE 'vibedollar_b_line_%'
  test     : 显式测试 (email 含 test/vibedollar.dev/vibedollar.test/
             mr.bigpi100@qq.com/mr.bigpi@foxmail.com) 或 created_at IS NULL
             或 email 空 — 批量种子/QA/开发者账号
  customer : 其余 (真实注册语义 — 现 baixu1986/690861018/jueling100)
幂等: 只对 account_kind 仍为默认 'customer' 且满足 test/internal 规则的
行覆写; customer 保留 (规则外推皆 customer). --dry 预览.
"""
import os, sys, argparse
sys.path.insert(0, '/opt/vibedollar')
os.environ.setdefault('VIBEDOLLAR_DB_MODE', 'postgres')
os.environ.setdefault('VIBEDOLLAR_PG_DSN',
                      'postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar')
import vibedollar_v2.pipeline.db as db

DEV_EMAILS = ('mr.bigpi100@qq.com', 'mr.bigpi@foxmail.com')
TEST_DOMAINS = ('test.com', 'vibedollar.dev', 'vibedollar.test')


def classify(api_key, email, created_at, is_marketing):
    if is_marketing or str(api_key).startswith('vibedollar_b_line_'):
        return 'internal'
    e = (email or '').strip().lower()
    if (not created_at or not e
            or e in DEV_EMAILS
            or any(t in e for t in TEST_DOMAINS)
            or e.startswith('e2e_') or 'test' in e.split('@')[0]):
        return 'test'
    return 'customer'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry', action='store_true')
    args = ap.parse_args()
    c = db.db_conn()
    try:
        cols = [r[1] for r in c.execute("PRAGMA table_info(api_keys)").fetchall()]
        if 'account_kind' not in cols:
            print('❌ account_kind 列不存在 — 先部署 mcp_server (迁移) 再跑')
            return
        rows = c.execute(
            "SELECT api_key, email, created_at, is_marketing FROM api_keys "
            "ORDER BY created_at").fetchall()
        counts = {'internal': 0, 'test': 0, 'customer': 0}
        for api_key, email, created_at, is_mkt in rows:
            kind = classify(api_key, email, created_at, is_mkt)
            counts[kind] += 1
            if args.dry:
                print(f'  [dry] {str(api_key)[:30]:30} → {kind:8} '
                      f'email={str(email or "")[:28]:28} @ {str(created_at or "")[:10]}')
            else:
                c.execute(
                    "UPDATE api_keys SET account_kind=? WHERE api_key=? "
                    "AND (account_kind IS NULL OR account_kind='customer' "
                    "OR account_kind != ?)", (kind, api_key, kind))
        if not args.dry:
            c.commit()
        print(f'\n分类结果: {counts}'
              + (' (dry — 未写)' if args.dry else ' (已回填)'))
        if not args.dry:
            print('复核:')
            for x in c.execute(
                    "SELECT account_kind, COUNT(*) FROM api_keys "
                    "GROUP BY account_kind").fetchall():
                print(f'  {x[0]}: {x[1]}')
    finally:
        c.close()


if __name__ == '__main__':
    main()
