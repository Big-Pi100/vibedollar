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
if not os.environ.get("VIBEDOLLAR_PG_DSN"):
    raise SystemExit("缺少 VIBEDOLLAR_PG_DSN（不兜底）— 由 /opt/vibedollar/.env 提供")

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
    # 2026-09-2x (owner 审计 "供需为什么空了"): 定向重建 —— 只给指定订阅花 LLM。
    #   起因: 全库 active 缺口径的有 50 个(含营销自用 44), 一次全跑既慢又贵;
    #   而"先修自己的几个"是最常见的需求 (例: --ids 366,367,371,397,398)。
    ap.add_argument("--ids", default="",
                    help="只处理这些订阅 id (逗号分隔); 空 = 不限制")
    args = ap.parse_args()

    from vibedollar_v2.pipeline.db import db_conn
    conn = db_conn()
    rows = conn.execute(
        "SELECT id, status, product, product_en, sd_json FROM product_subs "
        "ORDER BY id LIMIT ?", (args.limit,)).fetchall()
    want = {int(x) for x in str(args.ids or "").replace(" ", "").split(",") if x.strip()}
    if want:
        rows = [r for r in rows if int(r[0]) in want]
        print(f"[--ids] 限定 {sorted(want)} → 命中 {len(rows)} 条")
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

    # 2026-09-2x (owner 要求: agent 端配置默认语言, 以防语言漂移): 本生成器**只会英文**
    #   (prompt 固定), 所以对目标语言不是 en 的订阅必须**跳过并点名** —— 否则就会像线上那样
    #   造出同账号一个订阅英文、另一个中文的漂移。中文口径请让 agent 用 vibe_sd_update 写。
    from vibedollar_v2.pipeline import product_match as _pm_lang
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
        _lg = _pm_lang.resolve_lang(conn, sid)
        if _lg["lang"] != "en":
            skip += 1
            print("  ⚠ sub=%s 目标语言 %s (来源 %s) 不是 en —— 本生成器只会英文, 跳过"
                  " (防语言漂移; 该订阅请由 agent 用 vibe_sd_update 生成)"
                  % (sid, _lg["lang"], _lg["lang_source"]))
            continue
        sd = analyze_supply_demand(txt[:1500], cfg)
        if not sd:
            fail += 1
            print(f"  ❌ sub={sid} 生成失败: {str(prod)[:40]}")
            continue
        conn.execute("UPDATE product_subs SET sd_json=? WHERE id=?",
                     (json.dumps(sd, ensure_ascii=False), sid))
        # 记下这份口径的语言 (= 后续写入的目标语言), 让数据自描述
        conn.execute("UPDATE product_subs SET lang='en' WHERE id=?", (sid,))
        if _clean(en) in BAD:
            conn.execute("UPDATE product_subs SET product_en='' WHERE id=?",
                         (sid,))
        conn.commit()
        ok += 1
        print(f"  [{i}/{len(todo)}] ✅ sub={sid} | demand_side="
              f"{str(sd.get('demand_side'))[:70]}")
    print(f"\nactive: 成功 {ok} | 失败 {fail} | 跳过 {skip} | {time.time()-t0:.0f}s")

    need_rebuild: list[int] = []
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
                # 2026-09-2x (owner 审计): 这一步**把脏值清成空**, 而 09-05 之后生成已停用 →
                #   清完就再没人补 (线上实测: 09-10 备份里这批还是 3 字符的 "''", 今天是空)。
                #   清脏值本身没错 (读守卫之外的第二道), 错在**清完不留痕**: 现在把 id 记进
                #   _sd_needs_rebuild.txt, 运维/agent 可据此定向重建 (--ids)。
                conn.execute("UPDATE product_subs SET sd_json='' WHERE id=?",
                             (sid,))
                nb += 1
                need_rebuild.append(sid)
            if _clean(en) in BAD:
                conn.execute("UPDATE product_subs SET product_en='' WHERE id=?",
                             (sid,))
        conn.commit()
        print(f"inactive: ok2→4key {n2} | bad→清空 {nb}")
        if need_rebuild:
            # 清空**必须留痕** —— 否则这批订阅从此与"从未生成"无法区分 (本次事故的成因)
            try:
                with open("/opt/vibedollar/_sd_needs_rebuild.txt", "a", encoding="utf-8") as f:
                    f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                        ",".join(str(x) for x in need_rebuild)))
            except Exception as e:  # noqa: BLE001
                print("  ⚠️ 待重建清单写盘失败:", repr(e)[:80])
            print("  被清空的订阅 (待重建): %s" % ",".join(str(x) for x in need_rebuild))
            print("  定向重建: python3 -m backfill_sd_json --mode active --ids %s"
                  % ",".join(str(x) for x in need_rebuild))
    conn.close()


if __name__ == "__main__":
    main()
