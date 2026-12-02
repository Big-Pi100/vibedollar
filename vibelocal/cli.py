"""命令行入口。

    python -m vibelocal find "帮我找正在找 Notion 替代品的团队"
    python -m vibelocal subs
    python -m vibelocal run --all
    python -m vibelocal leads --min 30
"""
import argparse
import sys

from vibelocal import __version__, store
from vibelocal.config import MIN_SCORE, settings


def _p(msg=""):
    print(msg, flush=True)


def _fmt(rows, show_reason=True):
    if not rows:
        _p("  （空）")
        return
    for r in rows:
        sub = r["subreddit"] or "?"
        if not sub.startswith("r/"):
            sub = f"r/{sub}"
        _p(f"  [{r['score']:>3}] {r['intent']:<6} {sub:<22} {r['author'] or '?'}")
        _p(f"        {r['title'][:110]}")
        _p(f"        {r['url']}")
        if show_reason and r["reason"]:
            _p(f"        → {r['reason'][:140]}")
        _p()


def cmd_add(args, conn):
    pid = store.add_sub(conn, args.product)
    _p(f"已订阅 #{pid}: {args.product}")


def cmd_subs(args, conn):
    rows = store.list_subs(conn)
    if not rows:
        _p("还没有订阅。用 find 或 add 添加。")
        return
    _p(f"{'#':>3}  {'线索':>5}  {'上次':<20} 产品")
    for r in rows:
        _p(f"{r['id']:>3}  {r['total_leads']:>5}  {r['last_run_at'] or '-':<20} {r['product']}")


def _run_one(conn, s, sub_id, product, deadline):
    _p(f"\n[{sub_id}] {product}")
    from vibelocal.pipeline import run
    stats = run(product, s, conn, sub_id=sub_id, deadline_sec=deadline)
    meta = stats.get("meta") or {}
    if stats.get("skipped"):
        _p(f"  · 跳过: {stats['skipped']}")
    else:
        _p(f"  · 新增入池 {stats['inserted']} 条（候选 {stats['posts']} → 新 {stats['fresh']}"
           f" → 过阈 {stats['kept']}），耗时 {stats.get('elapsed', '?')}s")
        if meta.get("stopped") == "rate_limited":
            _p("  · ArcticShift 限流了，本轮提前收工。稍后再跑。")
    return stats


def cmd_run(args, conn):
    s = settings(require_key=True)
    deadline = args.deadline
    if args.sub:
        row = conn.execute("SELECT id, product FROM subs WHERE id=?", (args.sub,)).fetchone()
        if not row:
            raise SystemExit(f"没有 #{args.sub} 这个订阅")
        _run_one(conn, s, row["id"], row["product"], deadline)
        return
    rows = store.list_subs(conn)
    if not rows:
        raise SystemExit("还没有订阅。先 add 一个产品。")
    for r in rows:
        _run_one(conn, s, r["id"], r["product"], deadline)


def cmd_find(args, conn):
    s = settings(require_key=True)
    sub_id = store.add_sub(conn, args.product)
    stats = _run_one(conn, s, sub_id, args.product, args.deadline)
    rows = store.leads_of(conn, sub_id=sub_id, min_score=args.min, limit=args.limit)
    _p(f"\n本次最强 {len(rows)} 条:")
    _fmt(rows)


def cmd_leads(args, conn):
    rows = store.leads_of(conn, sub_id=args.sub, min_score=args.min, limit=args.limit)
    _fmt(rows)


def build_parser():
    p = argparse.ArgumentParser(
        prog="vibelocal",
        description="在本地从公开讨论里找正在等你产品的客户（ArcticShift + 你自己的 LLM key）")
    p.add_argument("--version", action="version", version=f"vibelocal {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("find", help="一句话描述你的产品，直接跑一轮并显示线索")
    f.add_argument("product")
    f.add_argument("--min", type=int, default=MIN_SCORE, help="线索最低分")
    f.add_argument("--limit", type=int, default=30)
    f.add_argument("--deadline", type=float, default=120.0, help="检索墙钟上限（秒）")
    f.set_defaults(func=cmd_find)

    a = sub.add_parser("add", help="只订阅，不跑")
    a.add_argument("product")
    a.set_defaults(func=cmd_add)

    r = sub.add_parser("run", help="跑已有的订阅")
    r.add_argument("--sub", type=int, help="只跑某个订阅 id")
    r.add_argument("--all", action="store_true", help="跑全部（默认）")
    r.add_argument("--deadline", type=float, default=120.0)
    r.set_defaults(func=cmd_run)

    l = sub.add_parser("leads", help="看已经找到的线索")
    l.add_argument("--sub", type=int)
    l.add_argument("--min", type=int, default=MIN_SCORE)
    l.add_argument("--limit", type=int, default=50)
    l.set_defaults(func=cmd_leads)

    ss = sub.add_parser("subs", help="列出订阅")
    ss.set_defaults(func=cmd_subs)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    s = settings()
    conn = store.connect(s.db_path)
    try:
        args.func(args, conn)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
