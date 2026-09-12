"""[已退役 2026-09-12] R7 映射校验 (2026-08-25): 产品→行业映射抽检 — 候选命中率回验。

2026-09-12 (owner 定调「都清理」): `product_industries` 已从生产库清理
(唯一生产消费方帖驱动 post_driven_match 自 2026-08-28 起 `if False`),
本脚本的前置表不存在 → 直接退出码 2。原先的每周 cron 也已停掉。
需恢复: 先 scripts/industry/seed_words.py + map_products.py 重建表,
再把 cron 加回 (docs/pg-schema-producers-consumers-20260912.md §4.7)。

原理 (§五-k R7): 映射错 → 词错配 → 候选错 → 看每产品候选的行业合理性
抽检: 每个产品取 5 个候选帖 → LLM 判断帖与该产品是否相关 (0/1)
  → 相关率 < 50% 的产品标 🟠 映射可疑 (需重分类)
用法: python scripts/industry/verify_mapping.py [--sample N 产品]
"""
import json, os, re, sqlite3, sys, time, urllib.request

ROOT = "/opt/vibedollar"
sys.path.insert(0, ROOT)
sys.path.insert(0, "/opt/vibedollar/scripts/industry")
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
from vibedollar_v2.pipeline.db import db_conn


def _llm(prompt):
    api = ""
    try:
        env = open(f"{ROOT}/.env").read()
        m = re.search(r"DEEPSEEK_API_KEY=(\S+)", env)
        api = m.group(1) if m else ""
    except Exception:
        pass
    body = json.dumps({"model": "deepseek-chat", "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.1, "max_tokens": 60}).encode()
    req = urllib.request.Request("https://api.deepseek.com/chat/completions", body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {api}"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read())["choices"][0]["message"]["content"].strip()


def run(sample=10):
    c = db_conn()
    # 有映射的产品 + 候选数
    rows = c.execute("""
        SELECT p.product_id, ps.product, COUNT(DISTINCT lp.url) AS n_cand
        FROM product_industries pi
        JOIN products p ON p.product_id = pi.product_id
        LEFT JOIN product_subs ps ON ps.product_id = p.product_id
        LEFT JOIN lead_pool lp ON lp.sub_id = ps.id AND lp.status='new'
        GROUP BY p.product_id, ps.product HAVING COUNT(DISTINCT lp.url) >= 5
        ORDER BY COUNT(DISTINCT lp.url) DESC LIMIT ?""", (sample,)).fetchall()
    if not rows:
        print("无可抽检产品 (候选≥5 的映射产品)")
        c.close()
        return
    suspicious = 0
    for pid, product, n_cand in rows:
        # 取 5 个候选标题
        cands = c.execute("""
            SELECT DISTINCT lp.title FROM lead_pool lp
            WHERE lp.sub_id IN (SELECT id FROM product_subs WHERE product_id=?)
            AND lp.status='new' AND lp.title != '' LIMIT 5""", (pid,)).fetchall()
        titles = [x[0][:120] for x in cands if x[0]]
        if not titles:
            continue
        # R7 v2: 逐帖判断 (打包判断被 1 条噪声帖带偏 — 实测) + 相关率 ≥60%
        rel = 0
        for t in titles[:4]:
            try:
                resp = _llm(f"Do this Reddit post belong to the same INDUSTRY/CATEGORY as this product? "
                            f"Answer YES or NO only.\n"
                            f"Product: {product[:80]}\nPost: {t}")
                if "YES" in resp.upper():
                    rel += 1
            except Exception:
                pass
            time.sleep(0.3)
        rate = rel / max(1, min(4, len(titles)))
        flag = "✅" if rate >= 0.6 else "🟠 映射可疑"
        if rate < 0.6:
            suspicious += 1
        print(f"  {flag} #{pid} {product[:30]} | 候选 {n_cand} | 相关率 {rate:.0%} ({rel}/{min(4,len(titles))})")
    c.close()
    print(f"\n抽检完成: {suspicious} 个映射可疑 (需重分类)")


if __name__ == "__main__":
    # 2026-09-12: 前置表已清理 → 早退 (避免"跑通了但查的是不存在的表")
    try:
        sys.path.insert(0, "/opt/vibedollar")
        from vibedollar_v2.pipeline.db import db_conn as _dbc
        _c = _dbc()
        _ok = _c.execute("SELECT count(1) FROM information_schema.tables "
                         "WHERE table_name='product_industries'").fetchone()[0]
        _c.close()
    except Exception:  # noqa: BLE001 — 连不上就按不存在处理
        _ok = 0
    if not _ok:
        print("已退役: product_industries 表已于 2026-09-12 清理 —— 本脚本无可校验对象。"
              "恢复步骤见本文件 docstring。")
        sys.exit(2)
    args = sys.argv[1:]
    run(sample=int(args[args.index("--sample") + 1]) if "--sample" in args else 10)
