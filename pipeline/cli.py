"""命令行接口"""

import argparse
import traceback
import sys
from pathlib import Path

from pipeline.config import Config
from pipeline.loop import run_loop
from pipeline.evaluate import run_phase2
from pipeline.fabricate import fabricate_from_hypothesis, fabricate_from_product, is_synthetic


def _get_config(args) -> Config:
    work_dir = Path(__file__).parent.parent
    # 从旧 pipeline.py 读取 API key
    import re
    old_file = work_dir / "pipeline.py"
    key = ""
    if old_file.exists():
        content = old_file.read_text(encoding="utf-8")
        m = re.search(r'DEEPSEEK_KEY\s*=\s*"([^"]+)"', content)
        if m:
            key = m.group(1)

    return Config(
        deepseek_key=key,
        prompt_dir=work_dir / "prompts",
        single_post=args.single if hasattr(args, 'single') else False,
    )


def main():
    parser = argparse.ArgumentParser(description="需求发现商业机会管线")
    parser.add_argument("--single", action="store_true", help="仅跑一条帖子（测试模式）")
    parser.add_argument("--version", action="store_true", help="显示版本号")
    parser.add_argument("--hypothesis", type=str, help="入口B：一句话需求假设，如'创业者需要一个自动分析Reddit的API'")
    parser.add_argument("--product", type=str, help="入口C：产品/商业模式描述的 .md 文件路径")
    parser.add_argument("--full", action="store_true", help="合成输入也跑 Phase 2-3（默认只跑 Phase 1）")
    parser.add_argument("--resume", type=int, metavar="NEED_ID", help="从 DB 加载指定 need_id 的 NeedClue，直接跑 Phase 2-3（断点续跑）")
    parser.add_argument("--list", action="store_true", help="列出 DB 中最近的 needs（ID、置信度、角度、摘要、是否有方案）")
    parser.add_argument("--module", type=str, choices=["M1","M2","M3","M4","M5","M6","M7","M8"],
                        help="单独运行指定模块")
    parser.add_argument("--module-input", type=str, nargs="*", default=[],
                        help="模块输入参数")
    args = parser.parse_args()

    if args.version:
        from pipeline import __version__
        print(f"pipeline v{__version__}")
        return

    config = _get_config(args)

    # ── 模块路由: 单独运行指定模块 ──
    if args.module:
        _run_module(args.module, args.module_input, config)
        return

    # ── 断点续跑: 列出 needs ──
    if args.list:
        _list_needs()
        return

    # ── 断点续跑: 从 DB 加载 NeedClue 跑 Phase 2-3 ──
    if args.resume:
        _run_resume(args.resume, config)
        return

    # ── 入口 B: 假设输入 ──
    if args.hypothesis:
        _run_synthetic(args.hypothesis, config, input_type="hypothesis", run_full=args.full)
        return

    # ── 入口 C: 产品输入（.md 文件）──
    if args.product:
        product_path = Path(args.product)
        if not product_path.exists():
            print(f"❌ 错误：产品描述文件不存在: {args.product}")
            sys.exit(1)
        product_desc = product_path.read_text(encoding="utf-8").strip()
        if not product_desc:
            print(f"❌ 错误：产品描述文件为空: {args.product}")
            sys.exit(1)
        _run_synthetic(product_desc, config, input_type="product", run_full=args.full)
        return

    # ── 入口 A: 正常帖子分析 ──
    _run_posts_analysis(config)


def _list_needs():
    """列出 DB 中最近的 needs，方便用户查找 need_id 用于 --resume。

    每条显示：ID、confidence、是否有 solution（✅/❌）、angle、need 文本前 80 字符。
    """
    from pipeline.store import NeedStore

    store = NeedStore()
    needs = store.list_needs(limit=20)

    if not needs:
        print("DB 中没有 needs 记录。")
        return

    print(f"\n{'='*90}")
    print(f"📋 DB 中的 Needs (最近 {len(needs)} 条)")
    print(f"{'='*90}")
    print(f"{'ID':<6} {'Conf':>7}  {'Sol':>3}  {'Angle':<22} {'Need (前80字符)'}")
    print(f"{'─'*90}")

    for n in needs:
        need_id = n.get("id", "?")
        confidence = n.get("confidence", 0) or 0
        angle = (n.get("angle", "") or "")[:22]
        need_text = (n.get("need_text", "") or "")[:80]

        # 检查是否已有 solution
        sol = store.get_solution(need_id)
        has_sol = "✅" if sol else "❌"

        print(f"{need_id:<6} {confidence:>6.1f}%  {has_sol:>3}  {angle:<22} {need_text}")

    print(f"\n共 {len(needs)} 条记录。使用 --resume <need_id> 断点续跑 Phase 2-3。")


def _run_resume(need_id: int, config: Config):
    """断点续跑：从 DB 加载 NeedClue，打印摘要，直接跑 Phase 2-3。

    如果 need_id 不存在，打印错误信息并退出。
    """
    from pipeline.store import NeedStore

    store = NeedStore()
    clue = store.load_clue(need_id)

    if clue is None:
        print(f"❌ 错误：need_id={need_id} 不存在于 DB 中。")
        print(f"   使用 --list 查看可用的 need_id。")
        sys.exit(1)

    # 打印加载的 NeedClue 摘要
    print(f"\n{'#'*60}")
    print(f"🔄 断点续跑: need_id={need_id}")
    print(f"{'#'*60}")
    print(f"\n{'─'*40}")
    print(f"📋 已加载的 NeedClue")
    print(f"{'─'*40}")
    print(f"  需求 (need):       {clue.need}")
    print(f"  约束 (constraint): {clue.constraint}")
    print(f"  画像 (persona):    {clue.persona}")
    print(f"  角度 (angle):      {clue.angle}")
    print(f"  置信度:            {clue.confidence:.1f}%")
    audience = clue.audience_estimate
    print(f"  Reddit受众:        约 {audience} 篇相关讨论" if audience else "  Reddit受众:        无搜索结果")
    print(f"  关键词:            {', '.join(clue.keywords) if clue.keywords else '(无)'}")
    print(f"  关联用户:          {len(clue.user_ids)} 个")

    # 直接跑 Phase 2-3
    print(f"\n{'='*50}")
    print(f"🚀 Phase 2-3: 竞品调研 → 方案 → Grill")
    print(f"{'='*50}")
    try:
        card = run_phase2(clue, config)
        print(f"\n  ✅ Phase 2-3 完成")
        print(f"  方案: {card.solution[:120]}...")
        print(f"  MVP 置信度: {card.confidence:.1f}%")
        print(f"  Grill 轮次: {len(card.grill_rounds)}")
    except Exception as e:
        print(f"  ❌ Phase 2-3 failed: {e}")
        traceback.print_exc()

    print(f"\n{'='*50}")
    print(f"✅ 断点续跑完成")
    print(f"{'='*50}")


def _run_synthetic(input_text: str, config: Config, input_type: str, run_full: bool = False):
    """合成输入的完整管线流程"""
    print(f"\n{'#'*60}")
    print(f"🔧 合成输入 [{input_type}]")
    print(f"{'#'*60}")
    print(f"  输入: {input_text[:100]}")

    # Step 1: 造帖子
    if input_type == "hypothesis":
        post = fabricate_from_hypothesis(input_text, config)
    else:
        post = fabricate_from_product(input_text, config)
        need = post.get("_inferred_need", "")
        constraint = post.get("_inferred_constraint", "")
        if need:
            print(f"  🔍 反推 need: {need}")
        if constraint:
            print(f"  🔍 反推 constraint: {constraint[:100]}...")

    # 打印完整构造的帖子（标题 + 正文 + 评论内容）
    print(f"\n{'─'*50}")
    print(f"📝 构造的帖子")
    print(f"{'─'*50}")
    print(f"  标题: {post['title']}")
    print(f"  正文:\n{post['body']}")
    print(f"\n  评论 ({len(post.get('comments', []))} 条):")
    for i, c in enumerate(post.get('comments', []), 1):
        print(f"    [{i}] {c.get('author', '?')}: {c.get('text', '')}")
    print(f"{'─'*50}")

    # Step 2: Phase 1 — 根因分析
    print(f"\n{'='*50}")
    print(f"📡 Phase 1: 根因分析")
    print(f"{'='*50}")
    try:
        loop_result = run_loop(post, config)
        clue = loop_result.clue
    except Exception as e:
        print(f"  ❌ Phase 1 failed: {e}")
        traceback.print_exc()
        return

    print(f"\n  ✅ Phase 1 完成")
    print(f"  Need: {clue.need[:80]}...")
    print(f"  Constraint: {clue.constraint[:80]}...")
    print(f"  Persona: {clue.persona[:80]}...")
    print(f"  Confidence: {clue.confidence:.1f}%")

    # Phase 1 小结
    print(f"\n{'─'*40}")
    print(f"📋 Phase 1 结果")
    print(f"{'─'*40}")
    print(f"  需求 (need):       {clue.need}")
    print(f"  约束 (constraint): {clue.constraint}")
    print(f"  画像 (persona):    {clue.persona}")
    print(f"  角度 (angle):      {clue.angle}")
    print(f"  置信度:            {clue.confidence:.1f}%")
    audience = clue.audience_estimate
    print(f"  Reddit受众:        约 {audience} 篇相关讨论" if audience else "  Reddit受众:        无搜索结果")

    # Step 3: Phase 2-3 (可选)
    if run_full and clue.need and clue.constraint:
        print(f"\n{'='*50}")
        print(f"🚀 Phase 2-3: 竞品调研 → 方案 → Grill")
        print(f"{'='*50}")
        try:
            card = run_phase2(clue, config)
            print(f"\n  ✅ Phase 2-3 完成")
            print(f"  方案: {card.solution[:120]}...")
            print(f"  MVP 置信度: {card.confidence:.1f}%")
            print(f"  Grill 轮次: {len(card.grill_rounds)}")
        except Exception as e:
            print(f"  ❌ Phase 2-3 failed: {e}")
            traceback.print_exc()
    elif run_full:
        print(f"  ⚠️ Phase 1 未产出有效的 NeedClue，跳过 Phase 2-3")

    print(f"\n{'='*50}")
    print(f"✅ 合成分析完成")
    print(f"{'='*50}")


def _run_posts_analysis(config: Config):
    """入口 A: 从 posts.db 读取帖子批量分析"""
    from pipeline.persistence import load_posts, save_results, result_to_dict, summary_from_result
    from pipeline.evaluate import run_evaluation

    posts = load_posts(config)

    # 筛选未分析的帖子
    to_do = [
        p for p in posts if p.get("comments") and not p.get("grill_v3")
    ]
    print(f"待分析: {len(to_do)} / {len(posts)}")
    if not to_do:
        print("全部已分析，退出。")
        return

    # 单条或全量
    target = to_do[:1] if config.single_post else to_do

    for idx, post in enumerate(target):
        try:
            print(f"\n{'#'*60}")
            print(f"#{idx+1}  {(post.get('title') or '')[:60]}")
            print(f"{'#'*60}")

            # Phase 1: 链式推理循环
            loop_result = run_loop(post, config)

            # Phase 2: 商业评估
            result = run_evaluation(loop_result, post, config)

            # 保存结果
            post["grill_v3"] = result_to_dict(result)
            post["analysis_v3"] = summary_from_result(result)
            post["tool_feasibility"] = result.feasibility

            print(f"\n  → {result.feasibility} 阶段{result.final_phase}/5 置信度{result.final_confidence}%")

            # 每3条或最后一条保存
            if (idx + 1) % 3 == 0 or idx == len(target) - 1:
                save_results(posts, config)

        except Exception as e:
            print(f"  ❌ {e}")
            traceback.print_exc()
            continue

    # 最终保存
    save_results(posts, config)

    # 统计
    done = [p for p in posts if p.get("grill_v3")]
    high = sum(1 for p in done if p.get("tool_feasibility") == "high")
    medium = sum(1 for p in done if p.get("tool_feasibility") == "medium")
    low = sum(1 for p in done if p.get("tool_feasibility") == "low")
    print(f"\n{'='*50}")
    print(f"完成: {len(done)}  high={high}  medium={medium}  low={low}")


def _run_module(module_id: str, inputs: list[str], config: Config):
    """路由到指定模块单独运行"""
    print(f"\n{'='*50}")
    print(f"🚀 Running module: {module_id}")
    print(f"{'='*50}")
    import json

    if module_id == "M1":
        from pipeline.modules.reddit_collector import collect_reddit
        keyword = inputs[0] if inputs else ""
        posts = collect_reddit(keyword, config=config)
        print(json.dumps([{
            "title": p.title,
            "url": p.url,
            "subreddit": p.subreddit,
            "author": p.author,
            "score": p.score,
            "comments_count": p.comments_count,
            "body_length": len(p.body),
            "comments": len(p.comments),
        } for p in posts], ensure_ascii=False, indent=2))
    elif module_id == "M2":
        from pipeline.modules.keyword_expander import expand_keywords
        seed = inputs[0] if inputs else ""
        result = expand_keywords(seed, config=config)
        print(json.dumps({
            "pain_signals": result.pain_signals,
            "demand_signals": result.demand_signals,
            "intent_signals": result.intent_signals,
            "competitor_signals": result.competitor_signals,
            "broad_keywords": result.broad_keywords,
        }, ensure_ascii=False, indent=2))
    elif module_id == "M3":
        from pipeline.modules.need_inverter import analyze_need
        desc = " ".join(inputs) if inputs else ""
        clue = analyze_need(desc, config=config)
        print(json.dumps({
            "need": clue.need,
            "constraint": clue.constraint,
            "persona": clue.persona,
            "angle": clue.angle,
            "confidence": round(clue.confidence, 1),
            "keywords": clue.keywords[:10] if clue.keywords else [],
            "audience_estimate": clue.audience_estimate,
        }, ensure_ascii=False, indent=2))
    elif module_id == "M4":
        from pipeline.modules.benchmark_analyzer import analyze_benchmark
        from pipeline.store import NeedStore
        clue = NeedStore().load_clue(1)  # 需要用户指定 need_id
        if not clue:
            return {"error": "need_id required"}
        result = analyze_benchmark(clue, config)
        print(json.dumps({
            "products": [{"name": p.name, "category": p.category, "verdict": p.verdict} for p in result.products],
            "success_patterns": result.success_patterns[:3],
            "summary": result.summary,
        }, ensure_ascii=False, indent=2))
    elif module_id == "M5":
        from pipeline.modules.solution_generator import generate_solution_direction
        from pipeline.store import NeedStore
        clue = NeedStore().load_clue(1)
        if not clue:
            print('{"error": "need_id required"}')
            return
        result = generate_solution_direction(clue, config=config)
        print(json.dumps({
            "selected": result.get("selected", ""),
            "options": [{"name": o.get("name"), "core_idea": o.get("core_idea", "")[:100]} for o in result.get("options", [])],
        }, ensure_ascii=False, indent=2))
    elif module_id == "M6":
        print('{"warning": "M6 requires M5 output + clue. Use via --full pipeline."}')
    elif module_id == "M7":
        from pipeline.modules.knowledge_service import query_knowledge
        keyword = " ".join(inputs) if inputs else ""
        result = query_knowledge(product_type=keyword)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif module_id == "M8":
        from pipeline.modules.case_discoverer import discover_cases
        result = discover_cases(config=config)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        raise NotImplementedError(f"Module {module_id} not implemented yet")


if __name__ == "__main__":
    main()
