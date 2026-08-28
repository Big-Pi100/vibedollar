"""P5 抽检评分 (2026-08-25): PG 候选 15% 抽检 → LLM 评分 → 反馈。

与 V3.1 一致: 用户评分主 + 系统抽检 15% 复核 (非全量预打分)
评分 → lead_pool.score 更新 + scoring_feedback 写入 (词降权反馈)
用法: python scripts/pg_spotcheck_score.py [--limit N] [--dry-run]
"""
import os, sys, time
sys.path.insert(0, "/opt/vibedollar")
os.environ["VIBEDOLLAR_DB_MODE"] = "postgres"
from vibedollar_v2.pipeline.db import db_conn

RATE = 0.15  # 抽检 15%


def run(limit=500, dry=False):
    c = db_conn()
    # 抽检候选 (帖驱动生成 — reason LIKE industry%)
    rows = c.execute("""
        SELECT lp.id, lp.sub_id, lp.title, lp.subreddit, lp.url, lp.score,
               ps.product, ps.sd_json
        FROM lead_pool lp JOIN product_subs ps ON ps.id = lp.sub_id
        WHERE lp.status='new' AND lp.reason LIKE 'industry%%'
        ORDER BY random() LIMIT %s
    """, (int(limit * RATE),)).fetchall()
    if not rows:
        print("无抽检候选")
        c.close()
        return
    print(f"抽检: {len(rows)} 候选 (15%)")
    # 批量 LLM 评分
    sys.path.insert(0, "/opt/vibedollar")
    from pipeline.llm_scorer import batch_score
    from pipeline.config import Config
    env = {}
    for line in open("/opt/vibedollar/.env"):
        if "=" in line and not line.startswith("#"):
            k, _, v = line.strip().partition("=")
            env[k] = v
    cfg = Config(deepseek_key=env.get("DEEPSEEK_API_KEY", ""), prompt_dir="/opt/vibedollar/prompts")
    scored = 0
    t0 = time.time()
    for lid, sid, title, subreddit, url, cur_score, product, sd_json in rows:
        if dry:
            print(f"  [dry] #{lid} {title[:40]}")
            scored += 1
            continue
        try:
            res = batch_score([{"id": lid, "text": f"{title} (r/{subreddit})"}],
                              product, cfg, supply_demand=None)
            item = res.get(lid, {}) if isinstance(res, dict) else {}
            score = int(item.get("score", 0) or 0) if isinstance(item, dict) else 0
            reason = (item.get("reason", "") or "")[:200] if isinstance(item, dict) else ""
            c.execute("UPDATE lead_pool SET score=?, reason=? WHERE id=?",
                      (score, reason or f"spot:{score}", lid))
            # 反馈 (词降权用)
            try:
                c.execute("""INSERT INTO scoring_feedback
                    (api_key, sub_id, url, score, reason, created_at, consumed)
                    VALUES (%s,%s,%s,%s,%s,%s,0) ON CONFLICT DO NOTHING""",
                          ("spotcheck", sid, url, score, reason,
                           time.strftime("%Y-%m-%d %H:%M:%S")))
            except Exception:
                pass
            scored += 1
        except Exception as e:
            print(f"  ❌ #{lid}: {str(e)[:50]}")
        c.commit()
    c.close()
    print(f"抽检评分完成: {scored} 个, {time.time()-t0:.0f}s (dry={dry})")


if __name__ == "__main__":
    args = sys.argv[1:]
    run(limit=int(args[args.index("--limit") + 1]) if "--limit" in args else 500,
        dry="--dry-run" in args)
