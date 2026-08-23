#!/usr/bin/env python3
"""V3 专属词表批量初始化 (2026-08-20 用户定稿 A 方案)。

背景: V3 迁移后专属词表被语义错配清洗, 每产品只剩 1-3 词 → FTS 候选少 → 日线缺口。
一次性批量初始化: LLM 基于产品描述生成 25 个目标客户搜索词 → add_kw 灌入专属词表。

用法: python -m vibedollar_v2.pipeline.word_initializer --product "..." [--dry-run]
"""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent
DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(ROOT / "data" / "mcp_store.db")))

INIT_KW_COUNT = 40   # 每产品初始词数 (2026-08-22 用户定调: 扩大长尾词匹配源)

INIT_PROMPT = """你是 Reddit 获客关键词研究员。基于产品描述, 生成目标客户会使用的搜索词/短语。

规则:
- 词是【目标客户】在 Reddit 上会搜/会说的话(痛点、求方案、口语化表达)
- 覆盖多个角度: 直接痛点 / 求方案 / 替代说法 / 相关场景 / 竞品问题
- 3-8 个词的短语优先 (Reddit 搜索效果好)
- 允许竞品名变体 (如 "X alternative" — 竞品对比帖=高购买意图)
- 禁止 "vs X" 格式 (Reddit 帖标题不写), 禁止 "self hosted"/"vps"/"linux" 等
  部署类词 (SEO 词非 Reddit 口语) — 必须是 Reddit 帖标题/正文真实会出现的短语
- 不要【你自己产品】的品牌名, 不要泛词 (如 "reddit"、"help")
- 全部小写英文

只输出 JSON 数组, 如: ["词1", "词2", ...]
"""


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def _gen_kws(product: str, cfg, n: int = INIT_KW_COUNT) -> list[str]:
    """LLM 生成 n 个初始词。失败返回 []。"""
    from pipeline.llm import call_llm
    context = f"产品: {product}\n请生成 {n} 个目标客户搜索词:"
    try:
        out = call_llm(INIT_PROMPT, context, cfg, max_tokens=1024, timeout=60)
        if isinstance(out, dict) and out.get("error"):
            return []
        # 容错 (2026-08-20): LLM 可能返回对象 {"keywords": [...]} 而非纯数组
        if isinstance(out, dict):
            for key in ("keywords", "kws", "words", "phrases"):
                if isinstance(out.get(key), list):
                    out = out[key]
                    break
            else:
                return []
        if isinstance(out, str):
            import re
            m = re.search(r"\[.*\]", out, re.S)
            out = json.loads(m.group(0)) if m else []
        if not isinstance(out, list):
            return []
        return [str(k).strip().lower() for k in out if k and str(k).strip()]
    except Exception as e:  # noqa: BLE001
        print(f"  LLM 失败: {str(e)[:80]}")
        return []


def init_product(product_id: int, product: str, cfg, dry_run: bool = False) -> dict:
    """批量初始化: 生成 n 词 → add_kw 灌入 (幂等, 已存在跳过)。"""
    from vibedollar_v2.pipeline import word_pool
    kws = _gen_kws(product, cfg)
    if not kws:
        return {"product": product[:30], "ok": False, "reason": "llm empty"}
    # 去重 + 过滤已在词表的 (用 word_pool._conn 幂等建表)
    c = word_pool._conn()
    try:
        existing = {r[0] for r in c.execute(
            "SELECT kw FROM product_keywords WHERE product_id=? AND status='active'",
            (product_id,)).fetchall()}
    finally:
        c.close()
    fresh = [k for k in dict.fromkeys(kws) if k not in existing][:INIT_KW_COUNT]
    if dry_run:
        return {"product": product[:30], "ok": True, "dry_run": True,
                "generated": len(fresh), "kws": fresh}
    added = 0
    for k in fresh:
        if word_pool.add_kw(product_id, k).get("ok"):
            added += 1
    return {"product": product[:30], "ok": True, "added": added,
            "existing": len(existing), "kws": fresh[:5]}


if __name__ == "__main__":
    import argparse
    from pipeline.config import Config
    env = {}
    env_path = ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    cfg = Config(deepseek_key=env.get("DEEPSEEK_API_KEY", ""),
                 prompt_dir=ROOT / "prompts")
    ap = argparse.ArgumentParser()
    ap.add_argument("--product", required=True)
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    r = init_product(a.pid, a.product, cfg, a.dry_run)
    print(json.dumps(r, ensure_ascii=False, indent=1)[:1000])
