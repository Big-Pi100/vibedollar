"""[已退役 2026-09-12 · 可作重建入口] 行业词优化 (R35 阶段 3 P1-①②): 低效词淘汰 + 缺口 LLM 生成。

2026-09-12 (owner 定调「都清理」): 行业词表已从生产库清理 (唯一消费方帖驱动
2026-08-28 起 `if False`; 每日 --retire 此前已停调)。需恢复时先跑 seed_words /
map_products 重建表, 再跑本脚本。见 docs/pg-schema-producers-consumers-20260912.md §4.7。

每日调度: retire_ineffective() — hit_count=0 且存在>7 天 → retired
每周调度: generate_for_gaps() — 候选缺失行业 → LLM 生成新词

用法: python optimize_industry_words.py [--retire] [--generate] [--dry-run]
"""
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT))
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

from vibedollar_v2.pipeline.db import db_conn  # noqa: E402

RETIRE_DAYS = 7          # hit_count=0 且存在 N 天 → retired
MIN_GEN_INTERVAL = 7 * 86400  # 生成间隔 (7 天)


def retire_ineffective(dry_run=False) -> int:
    """低效词淘汰: hit_count=0 + 存在 >7 天 + active → retired。

    安全设计: 只处理从未命中任何帖 (hit_count=0) 且给足机会 (7 天)
    的词 — 不误伤有命中记录的词 (P0-② 降权只减 hit_count 不归零
    有效命中词)。retired 不删除 (可追溯 — 匹配查询跳过)。
    """
    c = db_conn()
    cutoff = time.strftime("%Y-%m-%d %H:%M:%S",
                           time.localtime(time.time() - RETIRE_DAYS * 86400))
    rows = c.execute("""
        SELECT industry_id, kw, created_at FROM industry_keywords
        WHERE status='active' AND hit_count=0 AND created_at < %s
        ORDER BY industry_id LIMIT 200""", (cutoff,)).fetchall()
    if dry_run:
        print(f"[dry] 待淘汰 {len(rows)} 词")
        return len(rows)
    n = 0
    for iid, kw, _ in rows:
        c.execute("UPDATE industry_keywords SET status='retired' WHERE industry_id=%s AND kw=%s",
                  (iid, kw))
        n += 1
    c.commit()
    print(f"淘汰 {n} 个低效词 (hit_count=0 且 >{RETIRE_DAYS} 天)")
    c.close()
    return n


def _llm(prompt: str) -> str:
    api = ""
    try:
        env = open(_ROOT / ".env").read()
        m = re.search(r"DEEPSEEK_API_KEY=(\S+)", env)
        api = m.group(1) if m else ""
    except Exception:
        pass
    body = json.dumps({"model": "deepseek-chat",
                       "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.2, "max_tokens": 300}).encode()
    req = urllib.request.Request("https://api.deepseek.com/chat/completions", body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {api}"})
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            return json.loads(r.read())["choices"][0]["message"]["content"]
    except Exception:
        return ""


def _fts_hit(kw: str) -> int:
    """fts 命中测试 (帖库存量 — 验证词有效性)。"""
    try:
        from vibedollar_v2.pipeline.db import db_conn
        c = db_conn()
        r = c.execute("""
            SELECT COUNT(*) FROM post_store p
            WHERE p.tsv @@ websearch_to_tsquery('english', %s) LIMIT 1
        """, (kw,)).fetchone()
        c.close()
        return r[0] if r else 0
    except Exception:
        return 0


def generate_for_gaps(dry_run=False) -> int:
    """缺口行业生成: 候选产出低的活跃行业 → LLM 生成新词 → 验证入池。

    每周调度 (MIN_GEN_INTERVAL 控制)。数据驱动: 候选长期低产的行业
    是"词不足"信号 (新行业 seed 词少 — toys 25 词/education 24 词)。
    """
    c = db_conn()
    # 词数 < 40 的活跃行业 (词覆盖不足 — 生成扩充)
    gaps = c.execute("""
        SELECT i.industry_id, i.name, COUNT(k.kw) AS n FROM industries i
        JOIN industry_keywords k ON k.industry_id = i.industry_id
            AND k.status='active'
        GROUP BY i.industry_id, i.name HAVING COUNT(k.kw) < 40
        ORDER BY COUNT(k.kw) LIMIT 3""").fetchall()
    if not gaps:
        print("无缺口行业 (词数均 >= 40)")
        c.close()
        return 0
    added = 0
    for iid, name, n in gaps:
        if dry_run:
            print(f"[dry] {name}: {n} 词 → 待生成扩充")
            continue
        prompt = (f"List 60 short keyword phrases that Reddit users would type when "
                  f"looking for a tool related to: {name.replace('-', ' ')}. "
                  f"Use natural Reddit phrasing, lowercase, 2-4 words each, one per line.")
        out = _llm(prompt)
        if not out:
            continue
        words = [w.strip().lower() for w in out.splitlines() if len(w.strip()) >= 3]
        for kw in words[:40]:
            hit = _fts_hit(kw)
            if hit > 0:
                try:
                    c.execute("""INSERT INTO industry_keywords (industry_id, kw, source, hit_count, status)
                        VALUES (%s,%s,'generated',%s,'active')
                        ON CONFLICT DO NOTHING""", (iid, kw, hit))
                    added += 1
                except Exception:
                    pass
        c.commit()
        print(f"{name}: +{added} 新词 (seed {n} → 累计)")
    c.close()
    return added


if __name__ == "__main__":
    dry = "--dry-run" in sys.argv
    if "--retire" in sys.argv:
        retire_ineffective(dry_run=dry)
    if "--generate" in sys.argv:
        generate_for_gaps(dry_run=dry)
    if len(sys.argv) == 1 or "--dry-run" in sys.argv and len(sys.argv) == 2:
        retire_ineffective(dry_run=True)
        print("用法: --retire 淘汰低效词 | --generate 缺口生成 | --dry-run 预演")
