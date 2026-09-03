#!/usr/bin/env python3
"""两步召回全量迁移 (2026-09-03 — two-stage-recruit-design-20260903.md §8):
存量 active 订阅 LLM 重生成实体词表 (kw_type='entity') — 保留旧混合词不动,
新取词逻辑只读 entity。分批 + dry-run + 单订阅指定。

用法 (VPS):
  python migrate_entity_kws.py [--dry-run] [--limit N] [--sub 345]
"""
import argparse
import json
import os
import sys
import time

# 防遮蔽 (VPS 已知坑: python scripts/x.py → scripts/ 在 sys.path[0] —
# scripts/inspect.py 遮蔽标准库 → dataclass/inspect.get_annotations 崩)
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE in sys.path:
    sys.path.remove(_HERE)
    sys.path.append(_HERE)

sys.path.insert(0, '/opt/vibedollar')
os.environ.setdefault('VIBEDOLLAR_DB_MODE', 'postgres')
# load .env (DEEPSEEK key)
try:
    for line in open('/opt/vibedollar/.env'):
        line = line.strip()
        if '=' in line and not line.startswith('#'):
            k, v = line.split('=', 1)
            os.environ.setdefault(k, v)
except Exception:
    pass

from vibedollar_v2.pipeline.db import db_conn
from vibedollar_v2.pipeline import word_pool, word_initializer


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--sub', type=int, default=0, help='只迁移指定订阅')
    args = ap.parse_args()

    pg = db_conn()
    try:
        if args.sub:
            rows = pg.execute("SELECT id, product FROM product_subs WHERE id=?",
                              (args.sub,)).fetchall()
        else:
            rows = pg.execute("SELECT id, product FROM product_subs "
                              "WHERE status='active' ORDER BY id").fetchall()
    finally:
        pg.close()
    if args.limit and not args.sub:
        rows = rows[:args.limit]
    print(f'待迁移 {len(rows)} 订阅' + (' [dry-run]' if args.dry_run else ''))

    # Config (deepseek key from env) — 根 pipeline.config (与 word_initializer 同源)
    sys.path.insert(0, '/opt/vibedollar')
    from pipeline.config import Config
    cfg = Config(deepseek_key=os.environ.get('DEEPSEEK_API_KEY', ''),
                 prompt_dir='/opt/vibedollar/prompts')

    ok = fail = skip = 0
    for sid, product in rows:
        # 已有 entity 词且 active → 跳过 (幂等)
        pg = db_conn()
        try:
            pid_r = pg.execute("SELECT product_id FROM product_subs WHERE id=?",
                               (sid,)).fetchone()
        finally:
            pg.close()
        pid = pid_r[0] if pid_r and pid_r[0] else 0
        if not pid:
            print(f'  sub={sid} 无 product_id — 跳过')
            skip += 1
            continue
        existing = word_pool.get_product_kws(pid, limit=100, kw_type='entity')
        if existing and not args.dry_run:
            print(f'  sub={sid} 已有 {len(existing)} 实体词 — 跳过')
            skip += 1
            continue
        try:
            if args.dry_run:
                kws = word_initializer._gen_kws(product, cfg)
                print(f'  [dry] sub={sid} 生成 {len(kws)} 实体词: {kws[:5]}')
                ok += 1
                continue
            init = word_initializer.init_product(pid, product, cfg)
            if init.get('ok'):
                print(f'  sub={sid} 生成 {init.get("added")} 实体词 (kw_type=entity)')
                ok += 1
            else:
                print(f'  sub={sid} 失败: {init.get("reason")}')
                fail += 1
        except Exception as e:  # noqa: BLE001
            print(f'  sub={sid} 异常: {str(e)[:100]}')
            fail += 1
        time.sleep(0.3)

    print(f'\n迁移完成: 成功 {ok} / 失败 {fail} / 跳过 {skip}' +
          (' [dry-run]' if args.dry_run else ''))
    return 0 if fail == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
