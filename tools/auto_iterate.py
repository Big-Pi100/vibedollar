#!/usr/bin/env python3
"""【废弃 · P3 2026-08-21】signal_lexicon 自迭代 — V3 纯 LLM 评分, 规则库无消费方。仅保留历史, 不接生产调度。信号词库 LLM 蒸馏自迭代脚本 (P2: 离线, 不动生产词库)。

流程:
  ① 用固定测试集 + 当前词库跑公式评估 (vs LLM ground truth)
  ② 一致率 ≥95%? → 毕业, 输出报告
  ③ 取漏判/误报样本 → LLM 生成补丁 (add/remove/adjust_weight)
  ④ 补丁应用到词库副本 → 副本评估
  ⑤ 提升才合并到正式副本文件 (candidate), 否则回滚 → 循环
  ⑥ K 轮无提升 → 停

安全设计:
  - 补丁 re.compile 校验
  - 副本评估提升才合并, 否则自动回滚
  - 每轮最多 K 个补丁 + N 轮无提升强制停
  - 只操作 data/lexicon_candidate.json (正式 signal_lexicon.py 不动)

用法:
  python tools/auto_iterate.py --testset data/test_set.json --rounds 20
  (需 DEEPSEEK_API_KEY; 在 VPS 上跑, 日志实时 /tmp/auto_iterate.log)
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.config import Config  # noqa: E402
from pipeline.llm import call_llm  # noqa: E402

# ── 常量 ──
TARGET_ACC = 0.95          # 目标一致率
MAX_PATCHES_PER_ROUND = 3  # 每轮最多补丁数
MAX_NO_IMPROVE_ROUNDS = 3  # 连续无提升轮数上限
SIGNAL_THRESHOLD = 20      # 公式信号阈值 (与运行时一致)

# 补丁 prompt — LLM 从差异样本提炼精确 pattern / 权重调整
PATCH_PROMPT = """你是正则表达式专家 + 客户调研分析师。

现有信号词库有 6 类信号, 每类有若干正则 pattern 和权重:
pain_point(痛点抱怨) / solution_request(找方案) / alternatives(找替代) /
money(钱相关) / optimization(优化) / advice_request(求建议)

下面是「漏判」和「误报」样本 (公式判断 vs 人类/LLM 判断差异):

## 漏判样本 (公式没识别出信号, 实际有需求)
{miss_samples}

## 误报样本 (公式识别出信号, 实际没有)
{fp_samples}

请输出补丁 JSON (只输出 JSON, 不要其他文字):
{{
  "add": [{{"category": "solution_request", "pattern": "\\\\bkeep(ing)? track of\\\\b", "reason": "..."}}],
  "remove": [{{"category": "advice_request", "pattern": "how do you deal", "reason": "..."}}],
  "adjust_weight": [{{"category": "advice_request", "new_weight": 15, "reason": "..."}}]
}}

要求:
- add 的 pattern 必须精确匹配买家句式 (词边界 \\\\b), 不匹配闲聊
- remove 的 pattern 必须与样本中的误报精确对应
- adjust_weight 只调权重, 幅度 ±10 以内
- 每类最多给 2 个建议, 总共不超过 {max_patches} 个
- 没有把握的不要给 (宁缺毋滥)"""


def load_testset(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    return d["items"]


def load_candidate_lexicon(path: Path) -> dict:
    """加载词库副本 (JSON 结构: {categories: [{id, label_cn, weight, patterns: [...]}]})。
    不存在则从 signal_lexicon.SIGNAL_CATEGORIES 生成初始副本。"""
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    # 从生产词库生成初始副本
    from pipeline.signal_lexicon import SIGNAL_CATEGORIES
    return {"categories": [
        {"id": c["id"], "label_cn": c["label_cn"], "weight": c["weight"],
         "patterns": list(c["patterns"])}
        for c in SIGNAL_CATEGORIES
    ]}


def eval_item_formula(item: dict, lexicon: dict) -> int:
    """用给定词库对测试集条目跑公式打分 (0-100)。"""
    text = item.get("text_full", "")
    # 评论带 post_title 上下文? 不 — 公式只看文本本身 (与运行时一致)
    hits = []
    for cat in lexicon["categories"]:
        for pat in cat["patterns"]:
            try:
                if re.search(pat, text, re.IGNORECASE):
                    hits.append(cat["id"])
                    break  # 每类只计一次 (与运行时 match_signals 一致)
            except re.error:
                continue
    weight = 0
    wmap = {c["id"]: c["weight"] for c in lexicon["categories"]}
    for tag in dict.fromkeys(hits):
        weight += wmap.get(tag, 0)
    if not hits:
        weight = min(weight, 15)
    return min(100, max(0, weight))


def calc_accuracy(items: list[dict], lexicon: dict) -> dict:
    """两维度一致率 + 差异样本。"""
    n = len(items)
    agree_sig = miss_sig = fp_sig = 0
    miss_sig_samples, fp_sig_samples = [], []
    for item in items:
        f_score = eval_item_formula(item, lexicon)
        f_sig = f_score >= SIGNAL_THRESHOLD
        l_sig = item.get("llm_is_signal", False)
        if f_sig == l_sig:
            agree_sig += 1
        elif f_sig:
            fp_sig += 1
            fp_sig_samples.append({"text": item["text_full"][:150],
                                   "formula": f_score, "llm": item.get("llm_score"),
                                   "llm_reason": item.get("llm_reason", "")})
        else:
            miss_sig += 1
            miss_sig_samples.append({"text": item["text_full"][:150],
                                     "formula": f_score, "llm": item.get("llm_score"),
                                     "llm_reason": item.get("llm_reason", "")})
    return {
        "n": n,
        "acc_signal": agree_sig / n,
        "miss": miss_sig, "fp": fp_sig,
        "miss_samples": miss_sig_samples[:6],
        "fp_samples": fp_sig_samples[:6],
    }


def gen_patches(acc: dict, config: Config) -> dict | None:
    """LLM 生成补丁。"""
    miss_txt = "\n".join(
        f"[{s['llm']}分] {s['text'][:100]} | LLM理由: {s['llm_reason'][:50]}"
        for s in acc["miss_samples"][:6]) or "(无漏判)"
    fp_txt = "\n".join(
        f"[公式{s['formula']}分] {s['text'][:100]} | LLM理由: {s['llm_reason'][:50]}"
        for s in acc["fp_samples"][:6]) or "(无误报)"
    prompt = PATCH_PROMPT.format(miss_samples=miss_txt, fp_samples=fp_txt,
                                 max_patches=MAX_PATCHES_PER_ROUND)
    # v2.1: 完整 prompt 作 system; 重试 2 次 (LLM 偶发超时/结构异常 → 一次失败即弃的 bug)
    result = None
    for attempt in range(3):
        result = call_llm(prompt, prompt, config, timeout=45)
        if isinstance(result, dict) and (result.get("add") or result.get("remove")
                                         or result.get("adjust_weight")):
            break
        print(f"  ⚠️ LLM 补丁第 {attempt+1} 次无有效结构, 重试...")
        time.sleep(2)
    if not isinstance(result, dict):
        return None
    # 规范化: 只保留结构合法的补丁
    patch = {
        "add": [p for p in result.get("add", []) if isinstance(p, dict)
                and p.get("category") and p.get("pattern")],
        "remove": [p for p in result.get("remove", []) if isinstance(p, dict)
                   and p.get("category") and p.get("pattern")],
        "adjust_weight": [p for p in result.get("adjust_weight", [])
                          if isinstance(p, dict) and p.get("category")
                          and isinstance(p.get("new_weight"), (int, float))],
    }
    return patch if (patch["add"] or patch["remove"] or patch["adjust_weight"]) else None


def apply_patch(lexicon: dict, patch: dict) -> dict:
    """补丁应用到词库副本 (深拷贝, 不原地改)。"""
    import copy
    new = copy.deepcopy(lexicon)
    cat_map = {c["id"]: c for c in new["categories"]}
    # add
    for p in patch.get("add", []):
        cat = cat_map.get(p["category"])
        if not cat:
            continue
        try:
            re.compile(p["pattern"])
        except re.error:
            continue
        if p["pattern"] not in cat["patterns"]:
            cat["patterns"].append(p["pattern"])
    # remove
    for p in patch.get("remove", []):
        cat = cat_map.get(p["category"])
        if not cat:
            continue
        if p["pattern"] in cat["patterns"]:
            cat["patterns"].remove(p["pattern"])
    # adjust_weight
    for p in patch.get("adjust_weight", []):
        cat = cat_map.get(p["category"])
        if not cat:
            continue
        w = int(p["new_weight"])
        if 1 <= w <= 100:
            cat["weight"] = w
    return new


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--testset", default="data/test_set.json")
    ap.add_argument("--lexicon", default="data/lexicon_candidate.json")
    ap.add_argument("--rounds", type=int, default=20, help="最大迭代轮数")
    ap.add_argument("--llm-timeout", type=int, default=45)
    ap.add_argument("--pool", action="store_true",
                    help="在线模式: 读 eval_pool 未训练样本 (judged 且 trained=0), "
                         "新增 ≥--pool-min 条才重训, 训练后标记 trained=1")
    ap.add_argument("--pool-min", type=int, default=200,
                    help="触发重训的 eval_pool 新增样本数下限 (默认 200)")
    args = ap.parse_args()

    key = os.getenv("DEEPSEEK_API_KEY", "")
    if not key:
        print("❌ 需要 DEEPSEEK_API_KEY 环境变量")
        sys.exit(1)
    cfg = Config(deepseek_key=key, prompt_dir=ROOT / "prompts")

    test_path = ROOT / args.testset
    if not test_path.exists():
        print(f"❌ 测试集不存在: {test_path} — 先跑 tools/build_testset.py")
        sys.exit(1)
    items = load_testset(test_path)
    lex_path = ROOT / args.lexicon
    lexicon = load_candidate_lexicon(lex_path)

    # ── 在线模式: 合并 eval_pool 未训练样本 (v2.2) ──
    if args.pool:
        import sqlite3 as _sq
        pool_db = ROOT / "data" / "mcp_store.db"
        conn = _sq.connect(str(pool_db), timeout=10)
        pool_items = conn.execute(
            "SELECT product, type, post_title, text_full, llm_relevant, "
            "llm_is_signal, llm_score, llm_reason FROM eval_pool "
            "WHERE llm_relevant IS NOT NULL AND trained=0 ORDER BY id"
        ).fetchall()
        conn.close()
        print(f"① 在线模式: eval_pool 未训练 {len(pool_items)} 条 (触发下限 {args.pool_min})")
        if len(pool_items) < args.pool_min:
            print(f"   ⚠️ 新增样本不足 ({len(pool_items)} < {args.pool_min}), 跳过本次重训")
            print("   (eval_pool 会随线上查询持续增长, 下次达标再训)")
            return
        # 转成测试集条目格式 (与种子集混合)
        pool_items_norm = []
        for prod, rtype, post_title, text_full, rel, sig, score, reason in pool_items:
            pool_items_norm.append({
                "type": rtype, "product": prod or "",
                "text_full": text_full or "",
                "llm_relevant": bool(rel), "llm_is_signal": bool(sig),
                "llm_score": score or 0, "llm_reason": reason or "",
            })
        items = items + pool_items_norm
        print(f"   种子 {len(items)-len(pool_items_norm)} + 在线 {len(pool_items_norm)} = {len(items)} 条")

    print(f"① 测试集 {len(items)} 条 | 词库 {len(lexicon['categories'])} 类")

    no_improve = 0
    exit_reason = "轮数上限"
    for rnd in range(1, args.rounds + 1):
        acc = calc_accuracy(items, lexicon)
        print(f"\n═══ 轮次 {rnd} ═══ 信号一致率 {acc['acc_signal']*100:.1f}% "
              f"(漏判 {acc['miss']} / 误报 {acc['fp']})")
        if acc["acc_signal"] >= TARGET_ACC:
            print(f"✅ 毕业: 一致率 {acc['acc_signal']*100:.1f}% ≥ {TARGET_ACC*100:.0f}%")
            exit_reason = f"达标毕业 ({acc['acc_signal']*100:.1f}%)"
            break
        # 生成补丁
        patch = gen_patches(acc, cfg)
        if not patch:
            print("  LLM 无补丁建议, 提前结束")
            exit_reason = "LLM 无补丁建议 (可能已收敛到词库表达力上限)"
            break
        total = (len(patch["add"]) + len(patch["remove"]) + len(patch["adjust_weight"]))
        print(f"  补丁: add={len(patch['add'])} remove={len(patch['remove'])} "
              f"weight={len(patch['adjust_weight'])}")
        # 应用副本 → 验证
        new_lex = apply_patch(lexicon, patch)
        new_acc = calc_accuracy(items, new_lex)
        print(f"  应用后一致率: {new_acc['acc_signal']*100:.1f}% "
              f"(原 {acc['acc_signal']*100:.1f}%)")
        if new_acc["acc_signal"] > acc["acc_signal"]:
            lexicon = new_lex
            lex_path.write_text(json.dumps(lexicon, ensure_ascii=False, indent=2),
                                encoding="utf-8")
            # v2.2: 每轮 checkpoint 快照 (回看中间轮次, 人工审阅用)
            snap = lex_path.with_name(f"{lex_path.stem}_round{rnd}.json")
            snap.write_text(json.dumps(lexicon, ensure_ascii=False, indent=2),
                            encoding="utf-8")
            print(f"  ✅ 提升, 已写入 {lex_path} (checkpoint: {snap.name})")
            no_improve = 0
        else:
            no_improve += 1
            print(f"  ⚠️ 未提升 (回滚), 连续 {no_improve} 轮无进展")
            if no_improve >= MAX_NO_IMPROVE_ROUNDS:
                print("  ⛔ 连续无提升达上限, 停止")
                exit_reason = f"连续 {no_improve} 轮无提升 (补丁均未改善一致率)"
                break
        time.sleep(1)

    # v2.2: 退出总结 (人工审阅输入: 差异分布 + 各类命中变化)
    final_acc = calc_accuracy(items, lexicon)
    print(f"\n🏁 退出原因: {exit_reason}")
    # v2.2: 在线模式训练成功后标记 eval_pool 样本 trained=1 (防重复训练)
    if args.pool and final_acc["acc_signal"] >= TARGET_ACC:
        import sqlite3 as _sq2
        conn = _sq2.connect(str(ROOT / "data" / "mcp_store.db"), timeout=10)
        conn.execute("UPDATE eval_pool SET trained=1 WHERE llm_relevant IS NOT NULL AND trained=0")
        conn.commit()
        conn.close()
        print("   ✅ 已标记 eval_pool 样本 trained=1 (下次重训只看新增)")
    print(f"   最终一致率: {final_acc['acc_signal']*100:.1f}% "
          f"(漏判 {final_acc['miss']} / 误报 {final_acc['fp']} / 共 {final_acc['n']})")
    # 各类命中分布 (当前词库)
    print("   各类信号命中率 (当前词库):")
    import re as _re
    n = len(items)
    for cat in lexicon["categories"]:
        hits = sum(1 for it in items
                   if any(_re.search(p, it.get("text_full", ""), _re.I)
                          for p in cat["patterns"]))
        print(f"     {cat['id']:18} {cat['weight']:>3} 分 | 命中 {hits}/{n} ({hits/n*100:.0f}%)")
    print(f"   词库副本: {lex_path} (未合并生产, 需人工审阅)")
    print(f"   checkpoint: {lex_path.parent}/lexicon_candidate_round*.json (每轮快照)")


if __name__ == "__main__":
    main()
