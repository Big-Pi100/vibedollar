#!/usr/bin/env python3
"""V3 专属词表清洗 (2026-08-19, 迁移语义错配修复)。

背景: v2 keyword_monitor 全局词迁移 → source_products 粗粒度 → active 产品词表混入
无关词 (如 ai coding 产品词表含 lawn/crypto 词) → 产品侧匹配错配。

自动处理: LLM 判定产品-词相关性 → 不相关词从该产品专属表移除 (词池保留供其他产品)
用法: python -m vibedollar_v2.pipeline.word_cleaner --dry-run / --apply
"""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(ROOT / "data" / "mcp_store.db")))

CLEAN_PROMPT = """你是营销关键词评审。判断每个搜索关键词与产品的相关性。

规则:
- 相关: 该词的搜索意图与产品直接相关（产品是这些人的解决方案，或目标客户会用这个词描述问题）
- 不相关: 与产品无关（例如产品是 AI 编码助手，但词是"lawn guy never shows up"）

只输出 JSON，格式: {{"remove": ["不相关词1", "不相关词2"], "keep": ["相关词1"]}}
每个词必须且只能出现在一个列表。词名严格原样输出。
"""


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def _call_llm(product: str, kws: list[str], cfg) -> dict:
    """LLM 判定: 返回 {"remove": [...], "keep": [...]}。"""
    from pipeline.llm import call_llm
    context = f"产品: {product}\n该产品的专属关键词表（用于在 Reddit 找目标客户）:\n" + \
              "\n".join(f"- {k}" for k in kws)
    try:
        out = call_llm(CLEAN_PROMPT, context, cfg, max_tokens=1024, timeout=30)
        if isinstance(out, dict) and out.get("error"):
            raise RuntimeError(str(out["error"]))
        if isinstance(out, str):
            import re
            m = re.search(r"\{.*\}", out, re.S)
            out = json.loads(m.group(0)) if m else {}
        if not isinstance(out, dict):
            return {"remove": [], "keep": list(kws)}
        remove = [k for k in (out.get("remove") or []) if k in kws]
        keep = [k for k in kws if k not in remove]
        return {"remove": remove, "keep": keep}
    except Exception as e:  # noqa: BLE001
        print(f"  LLM 失败: {str(e)[:80]} — 跳过该产品")
        return {"remove": [], "keep": list(kws)}


def clean_product(product_id: int, product: str, cfg, apply: bool) -> dict:
    """单个产品: LLM 判定 → remove 词从专属表移除 (词池保留)。"""
    from vibedollar_v2.pipeline import word_pool
    c = _conn()
    try:
        kws = [r[0] for r in c.execute(
            "SELECT kw FROM product_keywords WHERE product_id=? AND status='active'",
            (product_id,)).fetchall()]
    finally:
        c.close()
    if not kws:
        return {"product": product[:30], "kws": 0, "remove": []}
    verdict = _call_llm(product, kws, cfg)
    remove = verdict["remove"]
    if apply and remove:
        for kw in remove:
            word_pool.remove_kw(product_id, kw)
    return {"product": product[:30], "kws": len(kws),
            "remove": remove, "keep": len(verdict["keep"])}


def clean_all(cfg, apply: bool = False) -> dict:
    """清洗所有 active 产品专属词表。"""
    c = _conn()
    try:
        rows = c.execute(
            "SELECT DISTINCT s.product_id, p.name FROM product_subs s "
            "JOIN products p ON p.product_id = s.product_id "
            "WHERE s.status='active' AND s.product_id > 0").fetchall()
    finally:
        c.close()
    results = []
    for pid, name in rows:
        try:
            r = clean_product(pid, name, cfg, apply)
            results.append(r)
            print(f"  pid={pid} [{r['product']}] {r['kws']} 词 → 移除 {r['remove']}")
        except Exception as e:  # noqa: BLE001
            results.append({"product": str(name)[:30], "err": str(e)[:80]})
    # 清理后重算 word_queue 引用 (归零退队)
    if apply:
        from vibedollar_v2.pipeline import word_pool
        word_pool.sync_ref_counts()
    return {"products": len(results), "detail": results,
            "mode": "apply" if apply else "dry-run"}


if __name__ == "__main__":
    from pipeline.config import Config
    env = {}
    env_path = ROOT / ".env"  # .env 在仓库根 (vibedollar 根), 非上级
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    cfg = Config(deepseek_key=env.get("DEEPSEEK_API_KEY", ""),
                 prompt_dir=ROOT.parent / "prompts")
    apply = "--apply" in sys.argv
    result = clean_all(cfg, apply=apply)
    print(json.dumps(result, ensure_ascii=False, indent=1)[:1500])
