"""sd_json 4-key 回填 + product_en 污染归一 (scorer-context-fix 2026-09-03)。

背景: PG 迁移事故 f34470b 使 product_subs.sd_json/product_en 列默认值 = 字面
"''" → 新建订阅继承污染 → 打分无供需上下文; 另 desc_fetch 旧生成器写 2-key
({"supply","demand"}) 与 llm_scorer 需要的 4-key (supply_side/demand_side/
core_friction/demand_pain) 不匹配 → 注入恒空。

用法 (放 /opt/vibedollar 根, module 模式防 scripts/inspect 遮蔽):
  python3 -m backfill_sd_json --dry            # 计划 (无 LLM)
  python3 -m backfill_sd_json --mode active    # 仅 active: LLM 重建 4-key sd
  python3 -m backfill_sd_json --mode all       # active 同上 + inactive 归一(无 LLM)

- active: sd_json 重生成 (4-key); product_en 污染 → 清空 (英文 product 走 _product_en fallback)
- inactive: 2-key → key 改名 4-key; 污染 → 清空 (不花 LLM)
"""
import argparse
import json
import os
import sys
import time

ROOT = "/opt/vibedollar"
sys.path.insert(0, ROOT)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
os.environ.setdefault(
    "VIBEDOLLAR_PG_DSN",
    "postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar")

BAD = ("''", '""', '"', 'None', 'null', 'nan', '-')
NEED = {"supply_side", "demand_side", "core_friction", "demand_pain"}


def _clean(v):
    return (v or "").strip()


def _load_env():
    env = {}
    ep = os.path.join(ROOT, ".env")
    if os.path.exists(ep):
        for line in open(ep, encoding="utf-8").read().splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def sd_state(raw):
    v = _clean(raw)
    if not v:
        return "empty"
    if v in BAD or not v.startswith("{"):
        return "bad"
    try:
        d = json.loads(v)
    except Exception:
        return "bad"
    if isinstance(d, dict):
        if NEED <= set(d):
            return "ok4"
        if {"supply", "demand"} <= set(d):
            return "ok2"
    return "bad"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--mode", default="active", choices=["active", "all"])
    ap.add_argument("--limit", type=int, default=400)
    args = ap.parse_args()

    from vibedollar_v2.pipeline.db import db_conn
    conn = db_conn()
    rows = conn.execute(
        "SELECT id, status, product, product_en, sd_json FROM product_subs "
        "ORDER BY id LIMIT ?", (args.limit,)).fetchall()
    act = [(r[0], r[2], r[3], r[4]) for r in rows if r[1] == "active"]
    inact = [(r[0], r[2], r[3], r[4]) for r in rows if r[1] != "active"]
    print(f"总 {len(rows)} | active {len(act)} | inactive {len(inact)}")

    todo = [(sid, prod, en, sd_state(sd)) for sid, prod, en, sd in act
            if sd_state(sd) != "ok4"]
    print(f"active 需重建 sd: {len(todo)}")
    if args.dry:
        for sid, prod, en, st in todo:
            print(f"  [dry] sub={sid} state={st} | {str(prod)[:70]}")
        if args.mode == "all":
            n2 = sum(1 for _, _, _, sd in inact if sd_state(sd) == "ok2")
            nbad = sum(1 for _, _, _, sd in inact if sd_state(sd) == "bad")
            print(f"inactive: ok2→4key 改名 {n2} | bad→清空 {nbad} (dry 不执行)")
        conn.close()
        return

    env = _load_env()
    from pipeline.config import Config
    cfg = Config(deepseek_key=env.get("DEEPSEEK_API_KEY", ""),
                 prompt_dir=os.path.join(ROOT, "prompts"))
    from pipeline.modules.hypothesis_generator import analyze_supply_demand
    ok = fail = skip = 0
    t0 = time.time()
    for i, (sid, prod, en, st) in enumerate(todo, 1):
        txt = _clean(en) if _clean(en) not in BAD and _clean(en) else _clean(prod)
        if len(txt) < 10:
            skip += 1
            print(f"  ⚠ sub={sid} 输入文本过短, 跳过: {txt[:50]}")
            continue
        sd = analyze_supply_demand(txt[:1500], cfg)
        if not sd:
            fail += 1
            print(f"  ❌ sub={sid} 生成失败: {str(prod)[:40]}")
            continue
        conn.execute("UPDATE product_subs SET sd_json=? WHERE id=?",
                     (json.dumps(sd, ensure_ascii=False), sid))
        if _clean(en) in BAD:
            conn.execute("UPDATE product_subs SET product_en='' WHERE id=?",
                         (sid,))
        conn.commit()
        ok += 1
        print(f"  [{i}/{len(todo)}] ✅ sub={sid} | demand_side="
              f"{str(sd.get('demand_side'))[:70]}")
    print(f"\nactive: 成功 {ok} | 失败 {fail} | 跳过 {skip} | {time.time()-t0:.0f}s")

    if args.mode == "all":
        n2 = nb = 0
        for sid, prod, en, sd in inact:
            st = sd_state(sd)
            if st == "ok2":
                d = json.loads(sd)
                nd = {"supply_side": d.get("supply", ""),
                      "demand_side": d.get("demand", ""),
                      "core_friction": "", "demand_pain": ""}
                conn.execute("UPDATE product_subs SET sd_json=? WHERE id=?",
                             (json.dumps(nd, ensure_ascii=False), sid))
                n2 += 1
            elif st == "bad":
                conn.execute("UPDATE product_subs SET sd_json='' WHERE id=?",
                             (sid,))
                nb += 1
            if _clean(en) in BAD:
                conn.execute("UPDATE product_subs SET product_en='' WHERE id=?",
                             (sid,))
        conn.commit()
        print(f"inactive: ok2→4key {n2} | bad→清空 {nb}")
    conn.close()


if __name__ == "__main__":
    main()
