"""候选帖相关性审计 (2026-08-27): 全量营销订阅 — 候选帖 vs 产品相关性评估。

背景: PlayHub 案例发现候选帖（获客/社媒）与产品（多人游戏）错配。
本脚本对全部营销订阅抽高分候选帖 → LLM 判断与产品相关性 →
量化错配规模（哪些订阅错配严重）。

用法: python scripts/industry/candidate_relevance_audit.py [--limit N]
输出: JSON 行 (订阅/产品/类别/相关分/主题/判定)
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


def _llm(prompt: str) -> str:
    api = ""
    try:
        env = open(_ROOT / ".env").read()
        m = re.search(r"DEEPSEEK_API_KEY=(\S+)", env)
        api = m.group(1) if m else ""
    except Exception:
        pass
    body = json.dumps({
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1, "max_tokens": 120}).encode()
    req = urllib.request.Request("https://api.deepseek.com/chat/completions", body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {api}"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                return json.loads(r.read())["choices"][0]["message"]["content"]
        except Exception as e:
            if attempt == 2:
                return ""
            time.sleep(2)
    return ""


def _parse_llm(out: str) -> dict:
    try:
        m = re.search(r"\{.*\}", out, re.S)
        if m:
            return json.loads(m.group(0))
    except Exception:
        pass
    return {}


def load_categories(path: Path) -> dict:
    """从产品清单文档提取 产品名 → 中文类别。"""
    cats = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\|\s*([^|]+)\s*\|\s*([^|]+)\s*\|\s*[^|]+\s*\|\s*([^|]+)\s*\|", line)
            if m:
                cats[m.group(1).strip()] = m.group(3).strip()
    return cats


def audit(limit: int = 80) -> None:
    cats = load_categories(_ROOT / "docs" / "marketing" / "product-list-outreach-20260823.md")
    c = db_conn()
    subs = c.execute("""
        SELECT s.id, s.product FROM product_subs s
        WHERE s.api_key LIKE 'vibedollar_mkt_%' AND s.status='active'
        ORDER BY s.id""").fetchall()
    print(f"审计订阅: {len(subs)} | 类别表: {len(cats)}")

    results = []
    for sid, product in subs:
        title = (product or "").strip()
        cat = cats.get(title, "")
        # 高分候选标题 5 条
        rows = c.execute("""
            SELECT lp.title FROM lead_pool lp
            WHERE lp.sub_id=%s AND lp.status IN ('new','sent')
            ORDER BY lp.score DESC LIMIT 5""", (sid,)).fetchall()
        titles = [(r[0] or "")[:100] for r in rows]
        if not titles:
            results.append({"sub_id": sid, "product": product, "category": cat,
                            "score": None, "theme": "无候选", "verdict": "no-candidates"})
            print(f"  sub{sid} {str(product)[:24]:26} → 无候选")
            continue
        prompt = f"""你是产品-候选帖相关性评估器。给定产品定位和该产品监控到的候选帖标题，
判断这些候选帖是否与产品相关（相关 = 帖作者是该产品的潜在客户）。

产品: {product}（类别: {cat or '未知'}）
候选帖标题:
{chr(10).join(f"{i+1}. {t}" for i, t in enumerate(titles))}

输出 JSON（只输出 JSON）:
{{"score": 0-100, "theme": "候选主题归纳(10字内)", "verdict": "related|mixed|unrelated"}}
score>=70=related（候选就是目标客户）; 40-69=mixed（部分相关）; <40=unrelated（错配噪音）。"""
        out = _llm(prompt)
        parsed = _parse_llm(out)
        score = parsed.get("score")
        theme = parsed.get("theme", "")
        verdict = parsed.get("verdict", "unknown")
        results.append({"sub_id": sid, "product": product, "category": cat,
                        "score": score, "theme": theme, "verdict": verdict})
        flag = "🔴" if (score is not None and score < 40) else ("🟡" if (score is not None and score < 70) else "✅")
        print(f"  {flag} sub{sid} {str(product)[:22]:24} 分={score} {verdict:9} 主题={theme}")

    # 汇总
    with_score = [r for r in results if r["score"] is not None]
    if with_score:
        avg = sum(r["score"] for r in with_score) / len(with_score)
        bad = [r for r in with_score if r["score"] < 40]
        mid = [r for r in with_score if 40 <= r["score"] < 70]
        good = [r for r in with_score if r["score"] >= 70]
        print(f"\n=== 汇总 ===")
        print(f"平均相关分: {avg:.0f} | 严重错配(<40): {len(bad)} | 部分相关(40-69): {len(mid)} | 相关(>=70): {len(good)}")
        print(f"\n严重错配清单 (<40):")
        for r in sorted(bad, key=lambda x: x["score"]):
            print(f"  sub{r['sub_id']} {str(r['product'])[:24]:26} 分={r['score']} 类别={r['category']} 主题={r['theme']}")

    # 存档
    # R35 P2-①: 输出到 reports/ (生产可写 — docs 目录生产不存在)
    _rep = _ROOT / "reports"
    _rep.mkdir(exist_ok=True)
    out_path = _rep / "candidate-relevance-audit-result.json"
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n结果存档: {out_path}")
    c.close()


if __name__ == "__main__":
    audit()
