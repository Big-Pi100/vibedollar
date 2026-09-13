import json
import sys

sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline import sub_safety as ss  # noqa: E402

print("body_availability:")
print(json.dumps(ss.body_availability(), ensure_ascii=False, indent=2))

c = ss._conn()
try:
    checks = [
        ("lead_pool_total", "SELECT count(*) FROM lead_pool"),
        ("lead_pool_with_comment_id",
         "SELECT count(*) FROM lead_pool WHERE coalesce(comment_id,'') <> ''"),
        ("lead_pool_post_level",
         "SELECT count(*) FROM lead_pool WHERE coalesce(comment_id,'') = ''"),
        ("l2_checked", "SELECT count(*) FROM lead_pool WHERE thread_checked_at IS NOT NULL"),
        ("l2_removed_true", "SELECT count(*) FROM lead_pool WHERE thread_removed = true"),
        ("l2_dup", "SELECT count(*) FROM lead_pool WHERE thread_dup_hit IS NOT NULL"),
        ("sub_safety_rows", "SELECT count(*) FROM sub_safety"),
    ]
    for label, q in checks:
        print(f"  {label} =", c.execute(q).fetchone()[0])
    print("  -- 评论级线索的父评论是否在 comment_store --")
    r = c.execute("SELECT count(*), count(p.comment_id) FROM comment_store p "
                  "WHERE p.comment_id IN (SELECT comment_id FROM lead_pool "
                  "WHERE coalesce(comment_id,'') <> '')").fetchone()
    print("   (lead comment_ids in store, hit) =", list(r))
finally:
    c.close()
