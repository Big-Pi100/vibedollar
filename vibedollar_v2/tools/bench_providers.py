"""v2 阶段1-步骤3: 搜索源基准评估 (vibedollar v2)

对同一组查询词, 逐个源实测: 成功率 / 耗时 / 返回量 / 相关率
目的: [review #8] 先评估再实现, 定主力与实现优先级, 避免白做 provider。
用法: PROWLO_KEY=xxx python bench_providers.py
"""
import os
import sys
import time
import json

# v2 目录下运行: pipeline 在项目根 (v1 代码复用), 用根目录
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

QUERIES = [
    "wiki software for small team",
    "photo studio booking software",
    "lawn care scheduling app",
    "dog grooming business",
]

def bench_prowlo():
    from pipeline.providers.prowlo_provider import ProwloProvider
    p = ProwloProvider()
    rows = []
    for q in QUERIES:
        t0 = time.time()
        try:
            r = p.search_posts(q, 5, "")
            dt = time.time() - t0
            rows.append({"query": q, "ok": True, "n": len(r), "t": round(dt, 1)})
        except Exception as e:
            rows.append({"query": q, "ok": False, "err": str(e)[:40], "t": round(time.time() - t0, 1)})
        time.sleep(0.5)
    return rows

def bench_anysearch():
    from pipeline.providers.anysearch_provider import AnySearchProvider
    p = AnySearchProvider()
    rows = []
    for q in QUERIES:
        t0 = time.time()
        try:
            r = p.search_posts(q, 5)
            dt = time.time() - t0
            rows.append({"query": q, "ok": True, "n": len(r), "t": round(dt, 1)})
        except Exception as e:
            rows.append({"query": q, "ok": False, "err": str(e)[:40], "t": round(time.time() - t0, 1)})
        time.sleep(0.5)
    return rows

def bench_arctic_shift():
    from pipeline.providers.arctic_shift_provider import ArcticShiftProvider
    p = ArcticShiftProvider()
    rows = []
    # 纯拉帖 (稳定路径) + 小 sub 锚点
    tests = [("selfhosted", "wiki"), ("smallbusiness", "software"), ("lawncare", "lawn"), ("dogs", "grooming")]
    for sub, kw in tests:
        t0 = time.time()
        try:
            r = p.fetch_subreddit_posts(sub, limit=20, days=90)
            dt = time.time() - t0
            rows.append({"query": f"{sub} 拉帖", "ok": True, "n": len(r), "t": round(dt, 1)})
        except Exception as e:
            rows.append({"query": f"{sub} 拉帖", "ok": False, "err": str(e)[:40], "t": round(time.time() - t0, 1)})
        time.sleep(1)
    return rows

def main():
    print(f"=== 基准评估: {len(QUERIES)} 词 × 3 源 ===")
    results = {}
    if os.getenv("PROWLO_KEY"):
        print("\n[prowlo]")
        results["prowlo"] = bench_prowlo()
        for r in results["prowlo"]:
            print(f"  {r['query'][:28]:28} {'✅' if r['ok'] else '❌'} {r.get('n', 'err')} 条 {r['t']}s")
    print("\n[anysearch]")
    results["anysearch"] = bench_anysearch()
    for r in results["anysearch"]:
        print(f"  {r['query'][:28]:28} {'✅' if r['ok'] else '❌'} {r.get('n', 'err')} 条 {r['t']}s")
    print("\n[arctic_shift 拉帖]")
    results["arctic_shift"] = bench_arctic_shift()
    for r in results["arctic_shift"]:
        print(f"  {r['query'][:28]:28} {'✅' if r['ok'] else '❌'} {r.get('n', 'err')} 条 {r['t']}s")
    # 汇总
    print("\n=== 汇总 (成功率/平均耗时/平均返回) ===")
    for name, rows in results.items():
        ok = [r for r in rows if r.get("ok")]
        avg_t = sum(r["t"] for r in ok) / len(ok) if ok else 0
        avg_n = sum(r["n"] for r in ok) / len(ok) if ok else 0
        print(f"  {name:14} 成功率 {len(ok)}/{len(rows)} | 均耗时 {avg_t:.0f}s | 均返回 {avg_n:.1f} 条")
    with open("docs/bench_providers_result.json", "w") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()
