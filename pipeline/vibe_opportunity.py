"""
VibeCoding 商业机会分析管线
入口：新产品描述 → 特征提取 → 搜索匹配 → 方案生成

与主管线（pipeline/cli.py）的区别：
- 搜索源不同：WebSearch定向搜 + iTunes API + 知识库
- 核心逻辑：匹配已知成功pattern而不是从Reddit发现需求
- 输出：商业方案 + 构建路径 + 收入预测区间
"""

import argparse
import json
import sys
import time
import re
from pathlib import Path

import requests

WORK_DIR = Path(__file__).parent.parent
PROMPT_DIR = WORK_DIR / "prompts"
CASES_DIR = WORK_DIR / "knowledge" / "cases"

sys.path.insert(0, str(WORK_DIR))
from pipeline.config import Config
from pipeline.llm import call_llm, load_prompt


def _get_key() -> str:
    old_file = WORK_DIR / "pipeline.py"
    if old_file.exists():
        m = re.search(r'DEEPSEEK_KEY\s*=\s*"([^"]+)"', old_file.read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    return ""


def _load_cases() -> list[dict]:
    """加载 knowledge/cases/ 目录下所有案例yaml（简化为dict，不依赖yaml库）"""
    cases = []
    index_path = CASES_DIR / "index.yaml"
    if not index_path.exists():
        return cases
    text = index_path.read_text(encoding="utf-8")
    # 简单解析：提取 id 和 revenue_mrr
    # 简单按 - id: 分割解析
    entries = text.split("\n  - id:")
    for entry in entries[1:]:  # 跳过开头（header部分）
        case = {}
        lines = entry.split("\n")
        # 第一行是id值（" snag\n" → "snag"）
        first = lines[0].strip()
        if first:
            case["id"] = first
        for line in lines[1:]:
            line = line.strip()
            if not line:
                continue
            if line.startswith("revenue_mrr:"):
                try: case["revenue_mrr"] = int(line.split(":", 1)[1].strip())
                except: pass
            elif line.startswith("category:"):
                case["category"] = line.split(":", 1)[1].strip().strip('"')
            elif line.startswith("tags:"):
                bracket = line[line.find("["):line.find("]")+1] if "[" in line else ""
                case["tags"] = [t.strip().strip('"').strip("'") for t in bracket.strip("[]").split(",") if t.strip()]
            elif line.startswith("build_time:"):
                case["build_time"] = line.split(":", 1)[1].strip().strip('"')
            elif line.startswith("founder_name:"):
                case["founder"] = line.split(":", 1)[1].strip().strip('"')
            elif line.startswith("status:"):
                case["status"] = line.split(":", 1)[1].strip()
        if case.get("id"):
            cases.append(case)
    return cases


def _load_case_detail(case_id: str) -> dict:
    """加载单个案例的完整YAML内容（返回原始文本）"""
    path = CASES_DIR / f"{case_id}.yaml"
    if not path.exists():
        return {}
    try:
        text = path.read_text(encoding="utf-8")
        # 简单解析关键字段
        detail = {"id": case_id, "raw": text}
        for line in text.split("\n"):
            line = line.strip()
            if line.startswith("revenue_mrr:"):
                try: detail["revenue_mrr"] = int(line.split(":", 1)[1].strip())
                except: pass
            elif line.startswith("tagline:"):
                detail["tagline"] = line.split(":", 1)[1].strip().strip('"')
            elif line.startswith("description:"):
                detail["description"] = line.split(":", 1)[1].strip().strip('"')[:200]
            elif line.startswith("  core_insight:"):
                detail["insight"] = line.split(":", 1)[1].strip().strip('"')
            elif line.startswith("  core_insight") and ":" in line:
                detail["insight"] = line.split(":", 1)[1].strip().strip('"').strip("'")
            elif line.startswith("  build_pipeline:"):
                detail["has_build_pipeline"] = True
            elif line.startswith("  distribution:"):
                detail["distribution"] = line.split(":", 1)[1].strip().strip('"')
            elif line.startswith("  primary:"):
                val = line.split(":", 1)[1].strip().strip("[]").strip('"')
                if val:
                    detail.setdefault("acquisition", []).append(val)
        return detail
    except:
        return {}


def _load_knowledge_text(kb_name: str) -> str:
    """从 knowledge/{kb_name}/ 加载知识库数据文本(含案例名和收入)"""
    kb_dir = WORK_DIR / "knowledge" / kb_name
    if not kb_dir.exists():
        return ""
    parts = [f"=== {kb_name} ==="]
    for f in sorted(kb_dir.glob("*.yaml")):
        if f.name == "index.yaml":
            continue
        text = f.read_text(encoding="utf-8").strip()
        lines = text.split("\n")
        name = f.stem
        # 提取 derived_from 案例行
        cases = [l.strip()[2:] for l in lines if l.strip().startswith("- ")]
        if cases:
            case_str = "; ".join(cases[:3])
            load_str = lines[1] if len(lines) > 1 else ""  # pattern or channel or tool line
            parts.append(f"- {name} ({len(cases)} cases): {case_str}")
        else:
            parts.append(f"- {name}")
    return "\n".join(parts) + "\n"


def phase0_extract(desc: str, config: Config) -> dict:
    """Phase 0: 特征提取"""
    print(f"\n{'='*50}")
    print(f"🔍 Phase 0: 特征提取")
    print(f"{'='*50}")
    
    prompt = load_prompt("vibe_extract.md", config)
    result = call_llm(prompt, f"Product description:\n{desc}", config)
    
    for k, v in result.items():
        print(f"  {k}: {str(v)[:80]}")
    
    return result


def phase1_search(features: dict, config: Config) -> dict:
    """Phase 1: 多维搜索——知识库匹配 + App Store搜索"""
    print(f"\n{'='*50}")
    print(f"🔎 Phase 1: 多维搜索")
    print(f"{'='*50}")
    
    results = {"cases": [], "app_store": [], "search_queries": []}
    
    # 1. 知识库匹配
    print(f"\n  📚 知识库匹配...")
    all_cases = _load_cases()
    category = features.get("category", "")
    tags = []
    
    matched = []
    for c in all_cases:
        score = 0
        if c.get("category") == category:
            score += 2
        c_tags = c.get("tags", []) or []
        if isinstance(c_tags, list) and c_tags:
            shared = [t for t in c_tags if t in [
                "marketplace", "utility", "saas", "subscription",
                "ios", "web", "solo_founder"
            ]]
            score += len(shared) * 0.5
        if score > 0:
            matched.append((score, c))
    
    matched.sort(key=lambda x: -x[0])
    results["cases"] = [{"id": c["id"], "revenue_mrr": c.get("revenue_mrr", 0),
                         "category": c.get("category", ""), "match_score": round(s, 1)}
                        for s, c in matched[:5]]
    
    if results["cases"]:
        print(f"    ✅ 找到 {len(results['cases'])} 个相似案例")
        for c in results["cases"]:
            print(f"      {c['id']}: {c['revenue_mrr']}$ MRR (score: {c['match_score']})")
    else:
        print(f"    ⚠️ 知识库中未找到匹配案例")
    
    # 2. App Store搜索
    product_name = features.get("product_name", "")
    core_problem = features.get("core_problem", "")
    search_terms = [product_name, core_problem[:60]]
    
    print(f"\n  📱 App Store 搜索...")
    for term in search_terms:
        if not term:
            continue
        try:
            url = "https://itunes.apple.com/search"
            params = {"term": term, "entity": "software", "limit": 5, "country": "US"}
            r = requests.get(url, params=params, timeout=15)
            data = r.json()
            apps = data.get("results", [])
            if apps:
                for app in apps[:3]:
                    app_info = {
                        "name": app.get("trackName", ""),
                        "seller": app.get("sellerName", ""),
                        "price": app.get("formattedPrice", "Free"),
                        "rating": app.get("averageUserRating", 0),
                        "url": app.get("trackViewUrl", ""),
                    }
                    if app_info["name"] not in [a["name"] for a in results["app_store"]]:
                        results["app_store"].append(app_info)
                        print(f"      {app_info['name']} | {app_info['seller']} | ★{app_info['rating']}")
        except Exception as e:
            print(f"      ⚠️ App Store search failed: {e}")
    
    # 3. 生成搜索词（供手动执行WebSearch）
    print(f"\n  🔗 建议搜索词（供定向搜索）：")
    search_queries = []
    if product_name:
        for domain in ["starterstory.com", "producthunt.com", "indiehackers.com"]:
            q = f"{product_name} {domain}"
            search_queries.append({"query": product_name, "domain": domain, "url": q})
            print(f"      {domain}: \"{product_name}\"")
    if core_problem:
        short = core_problem[:40]
        for domain in ["starterstory.com", "producthunt.com"]:
            q = f"{short} {domain}"
            search_queries.append({"query": short, "domain": domain, "url": q})
            print(f"      {domain}: \"{short}...\"")
    results["search_queries"] = search_queries
    
    return results


def phase2_solution(features: dict, search_results: dict, config: Config) -> dict:
    """Phase 2-3: 案例匹配 + 方案生成"""
    print(f"\n{'='*50}")
    print(f"💡 Phase 2-3: 案例匹配 + 方案生成")
    print(f"{'='*50}")
    
    # 构建上下文
    ctx_parts = []
    
    # Product features
    ctx_parts.append("=== Product Features ===")
    for k, v in features.items():
        ctx_parts.append(f"{k}: {v}")
    
    # Similar cases (load full detail)
    ctx_parts.append("\n=== Similar Cases from Knowledge Base ===")
    for c in search_results.get("cases", []):
        detail = _load_case_detail(c["id"])
        if detail:
            ctx_parts.append(f"\n--- Case: {c['id']} (match: {c.get('match_score', 0)}) ---")
            if detail.get("tagline"):
                ctx_parts.append(f"Tagline: {detail['tagline']}")
            if detail.get("revenue_mrr"):
                ctx_parts.append(f"MRR: ${detail['revenue_mrr']}")
            if detail.get("description"):
                ctx_parts.append(f"Description: {detail['description']}")
            if detail.get("insight"):
                ctx_parts.append(f"Key Insight: {detail['insight']}")
            if detail.get("distribution"):
                ctx_parts.append(f"Distribution: {detail['distribution']}")
            if detail.get("acquisition"):
                ctx_parts.append(f"Acquisition: {', '.join(detail['acquisition'])}")
        else:
            ctx_parts.append(f"\n- {c['id']}: ${c.get('revenue_mrr', 0)} MRR ({c.get('category', '?')})")
    
    # App Store results
    ctx_parts.append("\n=== App Store Competitors ===")
    for app in search_results.get("app_store", []):
        ctx_parts.append(f"- {app['name']} by {app['seller']} | {app['price']} | ★{app['rating']}")
    
    if not search_results.get("app_store"):
        ctx_parts.append("(none found)")
    
    # 搜索词
    ctx_parts.append("\n=== Suggested Search Terms ===")
    for sq in search_results.get("search_queries", []):
        ctx_parts.append(f"- {sq['domain']}: \"{sq['query']}\"")
    
    # 知识库参考
    biz_models = _load_knowledge_text("business-models")
    if biz_models:
        ctx_parts.append(f"\n{biz_models}")
    acq_kb = _load_knowledge_text("acquisition")
    if acq_kb:
        ctx_parts.append(f"\n{acq_kb}")
    tools_kb = _load_knowledge_text("toolchains")
    if tools_kb:
        ctx_parts.append(f"\n{tools_kb}")
    
    context = "\n".join(ctx_parts)
    
    print(f"  Context built: {len(context)} chars")
    print(f"  Similar cases: {len(search_results.get('cases', []))}")
    print(f"  App Store apps: {len(search_results.get('app_store', []))}")
    
    # Call LLM
    prompt = load_prompt("vibe_solution.md", config)
    result = call_llm(prompt, context, config)
    
    print(f"\n  {'='*40}")
    print(f"  📋 方案摘要")
    print(f"  {'='*40}")
    
    bm = result.get("business_model", {})
    print(f"  商业模式: {bm.get('type', '?')}")
    print(f"  定价: {bm.get('pricing', '?')[:60]}")
    
    bp = result.get("build_path", {})
    print(f"  技术栈: {', '.join(bp.get('tech_stack', ['?']))}")
    print(f"  预估时间: {bp.get('estimated_time', '?')}")
    
    acq = result.get("acquisition", {})
    print(f"  获客渠道: {acq.get('primary_channel', '?')[:60]}")
    print(f"  冷启动: {acq.get('cold_start', '?')[:60]}")
    
    rev = result.get("revenue_estimate", {})
    m3 = rev.get("month_3", {})
    print(f"  第3月收入预测: ${m3.get('conservative', 0)}-${m3.get('optimistic', 0)}")
    
    return result


def phase4_grill(features: dict, search_results: dict, solution: dict, config: Config) -> dict:
    """Phase 4: Grill验证"""
    print(f"\n{'='*50}")
    print(f"🔥 Phase 4: Grill验证")
    print(f"{'='*50}")
    
    # Build context
    ctx_parts = []
    ctx_parts.append("=== Product Features ===")
    for k, v in features.items():
        ctx_parts.append(f"{k}: {v}")
    
    ctx_parts.append("\n=== Similar Cases ===")
    for c in search_results.get("cases", []):
        detail = _load_case_detail(c["id"])
        if detail and detail.get("revenue_mrr"):
            ctx_parts.append(f"- {c['id']}: ${detail.get('revenue_mrr', 0)} MRR")
    
    ctx_parts.append("\n=== Proposed Solution ===")
    bm = solution.get("business_model", {})
    bp = solution.get("build_path", {})
    acq = solution.get("acquisition", {})
    ctx_parts.append(f"Business Model: {bm.get('type', '?')} | {bm.get('pricing', '?')}")
    ctx_parts.append(f"Build: {', '.join(bp.get('tech_stack', ['?']))} | {bp.get('estimated_time', '?')}")
    ctx_parts.append(f"Acquisition: {acq.get('primary_channel', '?')}")
    
    context = "\n".join(ctx_parts)
    print(f"  Context built: {len(context)} chars")
    
    prompt = load_prompt("vibe_grill.md", config)
    result = call_llm(prompt, context, config)
    
    verdict = result.get("verdict", "?")
    score_b = result.get("build_viability", {}).get("score", 0)
    score_m = result.get("market_viability", {}).get("score", 0)
    score_mon = result.get("monetization_viability", {}).get("score", 0)
    score_a = result.get("acquisition_viability", {}).get("score", 0)
    
    print(f"\n  {'='*40}")
    print(f"  📊 Grill 结果")
    print(f"  {'='*40}")
    print(f"  裁决: {'✅' if verdict == 'viable' else '⚠️' if verdict == 'needs_work' else '❌'} {verdict}")
    print(f"  构建可行性: {score_b}/100")
    print(f"  市场可行性: {score_m}/100")
    print(f"  变现可行性: {score_mon}/100")
    print(f"  获客可行性: {score_a}/100")
    
    fixes = result.get("top_fixes", [])
    if fixes:
        print(f"  Top 3需修复项:")
        for i, f in enumerate(fixes, 1):
            print(f"    {i}. {f[:80]}")
    
    risk = result.get("biggest_risk", "")
    if risk:
        print(f"  最大风险: {risk[:80]}")
    
    return result


def main():
    parser = argparse.ArgumentParser(description="VibeCoding 商业机会分析管线")
    parser.add_argument("--desc", type=str, help="产品描述文本")
    parser.add_argument("--desc-file", type=str, help="产品描述文件的路径 (.md)")
    parser.add_argument("--full", action="store_true", help="完整分析（含Phase 2-4方案生成+Grill验证）")
    args = parser.parse_args()
    
    # 读取输入
    if args.desc:
        desc = args.desc
    elif args.desc_file:
        desc = Path(args.desc_file).read_text(encoding="utf-8").strip()
    else:
        print("请输入产品描述（或 --desc-file 指定文件）：")
        desc = sys.stdin.read().strip()
    
    if not desc:
        print("❌ 产品描述不能为空")
        sys.exit(1)
    
    # Config
    config = Config(
        deepseek_key=_get_key(),
        prompt_dir=PROMPT_DIR,
    )
    
    print(f"\n{'#'*60}")
    print(f"🚀 VibeCoding 商业机会分析")
    print(f"{'#'*60}")
    print(f"  输入: {desc[:100]}...")
    
    # Phase 0
    features = phase0_extract(desc, config)
    
    # Phase 1
    search_results = phase1_search(features, config)
    
    # Phase 2-4 (optional)
    if args.full:
        solution = phase2_solution(features, search_results, config)
        
        # Phase 4: Grill
        grill = phase4_grill(features, search_results, solution, config)
        
        print(f"\n{'='*50}")
        print(f"✅ 完整分析完成")
        print(f"{'='*50}")
        print(f"  商业模式: {solution.get('business_model', {}).get('type', '?')}")
        rev = solution.get("revenue_estimate", {})
        m3 = rev.get("month_3", {})
        m6 = rev.get("month_6", {})
        print(f"  第3月收入预测: ${m3.get('conservative', 0)}-${m3.get('optimistic', 0)}")
        print(f"  第6月收入预测: ${m6.get('conservative', 0)}-${m6.get('optimistic', 0)}")
        print(f"  Grill裁决: {grill.get('verdict', '?')}")
        print(f"  最大风险: {grill.get('biggest_risk', '?')[:80]}")
    else:
        print(f"\n{'='*50}")
        print(f"✅ 分析完成")
        print(f"{'='*50}")
        if search_results.get("cases"):
            print(f"  知识库命中: {len(search_results['cases'])} 个案例")
        if search_results.get("app_store"):
            print(f"  App Store: {len(search_results['app_store'])} 个相关App")
        print(f"  建议搜索: {len(search_results.get('search_queries', []))} 个定向搜索词")
        print(f"\n  运行 --full 进入 Phase 2-4（方案生成+Grill验证）")


if __name__ == "__main__":
    main()
