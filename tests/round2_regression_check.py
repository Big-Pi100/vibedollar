"""QA Round 2 回归验证：确认强化后的 invert_product.md 是否消除了
   第1轮 ~20% 的"手动版功能描述"复发率。

验证方法：用管线架构文档作为输入，调用 fabricate_from_product() 跑 3 次（temp=0.3），
逐次检查 4 个标准。

验证标准：
  1. inferred_need 是 WHY（人类底层需求），不是 WHAT（产品功能）
  2. 帖子标题反映人的痛苦，不出现产品功能描述
  3. 帖子正文不描述"产品所自动化的活动的手动版"
  4. JSON 格式正确
"""

import sys
import re
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.config import Config
from pipeline.fabricate import fabricate_from_product


# ── WHAT 反模式词汇（inferred_need / title 不应出现） ──
NEED_WHAT_PATTERNS = [
    "need a tool to", "need a pipeline", "automatically discover",
    "automate the", "need a system that", "need a way to scan",
    "need a way to monitor", "need software to", "need an app to",
]

# ── 标题反模式：描述"手动扫 Reddit"等产品功能活动 ──
BAD_TITLE_PATTERNS = [
    "scanning reddit", "lurking reddit", "manually scanning",
    "reddit for ideas", "browsing reddit", "trawling reddit",
]

# ── 正文硬性产品概念 ──
HARD_PRODUCT_CONCEPTS = ["pipeline", "demand discovery", "reddit scanning"]

# ── 软性复发：Reddit + 系统化发现词同时出现 = 手动版功能走查 ──
DISCOVERY_VOCAB = [
    "keyword list", "spreadsheet", "sort by", "boolean operator",
    "filter through", "lurk", "scanning reddit", "manually browsing",
    "trawling", "scrape", "crawl subreddits", "scroll through reddit",
    "comb through", "sift through", "wade through",
]


def build_config() -> Config:
    """从 pipeline.py 读取 API key，temp=0.3"""
    old_file = PROJECT_ROOT / "pipeline.py"
    key = ""
    if old_file.exists():
        content = old_file.read_text(encoding="utf-8")
        m = re.search(r'DEEPSEEK_KEY\s*=\s*"([^"]+)"', content)
        if m:
            key = m.group(1)
    return Config(
        deepseek_key=key,
        prompt_dir=PROJECT_ROOT / "prompts",
        llm_temperature=0.3,
    )


def check_criterion_1_need_is_why(post: dict) -> tuple[bool, str]:
    """标准1: inferred_need 是 WHY（人类底层需求），不是 WHAT（产品功能）"""
    need = (post.get("_inferred_need") or "").strip().lower()
    if not need:
        return False, "inferred_need 为空"
    for p in NEED_WHAT_PATTERNS:
        if p in need:
            return False, f"inferred_need 退回功能描述(WHAT): 含 '{p}' — need='{need}'"
    # 额外检查：need 不应直接描述产品功能活动
    if re.search(r"(scanning|browsing|lurking|monitoring)\s+(reddit|forums|subreddits)", need):
        return False, f"inferred_need 含手动版功能描述: '{need}'"
    return True, f"OK — need='{need}'"


def check_criterion_2_title_reflects_pain(post: dict) -> tuple[bool, str]:
    """标准2: 标题反映人的痛苦，不出现产品功能描述"""
    title = (post.get("title") or "").strip()
    if not title:
        return False, "标题为空"
    title_lower = title.lower()
    for p in BAD_TITLE_PATTERNS:
        if p in title_lower:
            return False, f"标题退回功能活动描述: 含 '{p}' — title='{title}'"
    return True, f"OK — title='{title}'"


def check_criterion_3_body_no_manual_feature(post: dict) -> tuple[bool, str]:
    """标准3: 正文不描述'产品所自动化的活动的手动版'

    反模式（第1轮 Run 0 复发）：正文变成系统化 Reddit 扫描走查——
    虽没用 "reddit scanning" 字面词，但描述了该活动（关键词表/电子表格/
    排序/手动浏览 Reddit 找点子）。这是产品功能的"手动版"，仍属 WHAT。
    """
    body = post.get("body") or ""
    if not body.strip():
        return False, "正文为空"
    body_lower = body.lower()

    # 硬性产品概念检查
    for concept in HARD_PRODUCT_CONCEPTS:
        if concept in body_lower:
            return False, f"正文出现硬性产品概念 '{concept}'"

    # 软性复发：Reddit + 系统化发现词同时出现 = 手动版功能走查
    has_reddit = "reddit" in body_lower
    has_discovery = any(v in body_lower for v in DISCOVERY_VOCAB)
    if has_reddit and has_discovery:
        matched = [v for v in DISCOVERY_VOCAB if v in body_lower]
        # 取正文前200字做证据
        snippet = body[:200].replace("\n", " ")
        return False, (
            f"正文退回'手动版产品功能'走查（Reddit + 系统化发现词: {matched}）\n"
            f"  正文片段: '{snippet}...'"
        )

    return True, f"OK — 正文前100字: '{body[:100].replace(chr(10), ' ')}...'"


def check_criterion_4_json_valid(post: dict) -> tuple[bool, str]:
    """标准4: JSON 格式正确 — 结构字段齐全"""
    required_keys = ["title", "body", "comments", "_inferred_need", "_inferred_constraint"]
    missing = [k for k in required_keys if k not in post]
    if missing:
        return False, f"缺少必需字段: {missing}"

    # 评论结构检查
    comments = post.get("comments", [])
    if not isinstance(comments, list):
        return False, "comments 不是 list"
    for i, c in enumerate(comments):
        if not isinstance(c, dict):
            return False, f"comment[{i}] 不是 dict"
        if not c.get("author") or not c.get("text"):
            return False, f"comment[{i}] 缺少 author/text"

    # id 前缀检查
    if not str(post.get("id", "")).startswith("synthetic/"):
        return False, f"id 不是 synthetic/ 前缀: {post.get('id')}"

    return True, "OK — JSON 结构完整"


def run_single(i: int, config: Config, doc: str) -> dict:
    """跑一次 fabricate_from_product 并打印详情"""
    print(f"\n{'='*70}")
    print(f"Run {i}")
    print(f"{'='*70}")
    post = fabricate_from_product(doc, config)

    print(f"Title: {post.get('title')}")
    print(f"Need: {post.get('_inferred_need')}")
    print(f"Constraint: {post.get('_inferred_constraint')}")
    body = post.get("body", "")
    print(f"Body ({len(body)} chars, first 300):\n{body[:300]}")
    print(f"Comments: {len(post.get('comments', []))} 条")

    # 逐条检查
    results = {}
    results["c1_need_is_why"] = check_criterion_1_need_is_why(post)
    results["c2_title_pain"] = check_criterion_2_title_reflects_pain(post)
    results["c3_body_no_manual"] = check_criterion_3_body_no_manual_feature(post)
    results["c4_json_valid"] = check_criterion_4_json_valid(post)

    print(f"\n--- 验证结果 ---")
    all_pass = True
    for name, (passed, msg) in results.items():
        status = "PASS" if passed else "FAIL"
        print(f"  [{status}] {name}: {msg}")
        if not passed:
            all_pass = False

    return {"post": post, "results": results, "all_pass": all_pass}


def main():
    config = build_config()
    if not config.deepseek_key:
        print("ERROR: 未找到 DEEPSEEK_KEY，无法调用 LLM")
        sys.exit(1)

    doc_path = PROJECT_ROOT / "docs" / "对抗分析管线文档.md"
    doc = doc_path.read_text(encoding="utf-8")
    print(f"输入文档长度: {len(doc)} 字符")
    print(f"模型: {config.llm_model}, 温度: {config.llm_temperature}")

    all_runs = []
    for i in range(3):
        run_result = run_single(i, config, doc)
        all_runs.append(run_result)

    # 汇总
    print(f"\n{'='*70}")
    print("汇总")
    print(f"{'='*70}")
    total_pass = sum(1 for r in all_runs if r["all_pass"])
    total = len(all_runs)
    print(f"通过率: {total_pass}/{total} runs")

    for i, r in enumerate(all_runs):
        status = "ALL PASS" if r["all_pass"] else "HAS FAILURES"
        print(f"  Run {i}: {status}")
        if not r["all_pass"]:
            for name, (passed, msg) in r["results"].items():
                if not passed:
                    print(f"    FAIL — {name}: {msg}")

    # 路由判定
    print(f"\n{'='*70}")
    print("路由判定")
    print(f"{'='*70}")
    if total_pass == total:
        print("ALL PASS — 路由: NoOne（全部通过，报告成功）")
    else:
        print(f"HAS FAILURES — 路由: Engineer（{total - total_pass}/{total} 次仍有复发）")

    # 保存完整 JSON dump 供审查
    dump_path = PROJECT_ROOT / "tests" / "round2_outputs.json"
    dump = []
    for i, r in enumerate(all_runs):
        dump.append({
            "run": i,
            "all_pass": r["all_pass"],
            "results": {k: {"passed": v[0], "msg": v[1]} for k, v in r["results"].items()},
            "post": r["post"],
        })
    dump_path.write_text(json.dumps(dump, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n完整输出已保存: {dump_path}")


if __name__ == "__main__":
    main()
