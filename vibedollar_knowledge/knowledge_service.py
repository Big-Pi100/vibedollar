"""M7: KnowledgeService — query pre-built knowledge base for similar cases"""

from pathlib import Path

import yaml


# 知识库根目录 (knowledge/cases/index.yaml + knowledge/cases/{id}.yaml)
# v2 独立项目: 本文件在 vibedollar_knowledge/ 下, knowledge 同级 (parent.parent)
KNOWLEDGE_DIR = Path(__file__).parent.parent / "knowledge"

# 模块级缓存: 避免每次查询重复读 483 个独立案例文件 (methodology.pain_points 补充匹配用)
_PAIN_POINTS_CACHE: dict[str, list[str]] = {}


def _load_pain_points(case_id: str) -> list[str]:
    """读取单个案例的痛点描述列表 (补充匹配字段, 带进程内缓存)。

    知识库 index.yaml 只含精简字段 (id/name/revenue_mrr/category/tags);
    独立案例文件 (knowledge/cases/{id}.yaml) 含 methodology.pain_points,
    是 product_type 匹配的补充来源。文件缺失/损坏返回空列表, 不抛异常。

    Args:
        case_id: 案例 id (index.yaml 中 `- id: xxx`)

    Returns:
        痛点描述字符串列表 (可能为空)
    """
    if case_id in _PAIN_POINTS_CACHE:
        return _PAIN_POINTS_CACHE[case_id]
    pain_points: list[str] = []
    case_file = KNOWLEDGE_DIR / "cases" / f"{case_id}.yaml"
    try:
        if case_file.exists():
            data = yaml.safe_load(case_file.read_text(encoding="utf-8"))
            pts = ((data or {}).get("methodology") or {}).get("pain_points") or []
            pain_points = [str(p) for p in pts if str(p).strip()]
    except Exception:  # noqa: BLE001 — 单文件损坏不影响整体查询
        pain_points = []
    _PAIN_POINTS_CACHE[case_id] = pain_points
    return pain_points


def _match_case(case: dict, query: str) -> bool:
    """多字段匹配: product_type 命中 name/category/tags/痛点描述 任一字段即算命中。

    背景: index.yaml 的 category 字段 470/483 为空 (enrich 未补), 仅靠 category/name
    命中率低; 扩展为 name + category + tags + methodology.pain_points 多字段 OR,
    任一字段含关键词即命中 (大小写不敏感)。

    Args:
        case: index.yaml 中的案例 dict (至少含 id/name/category/tags)
        query: 产品类型关键词 (为空返回 True, 即全部命中)

    Returns:
        True=命中
    """
    q = (query or "").strip().lower()
    if not q:
        return True
    if q in (case.get("name") or "").lower():
        return True
    if q in (case.get("category") or "").lower():
        return True
    for tag in (case.get("tags") or []):
        if q in str(tag).lower():
            return True
    for pt in _load_pain_points(case.get("id") or ""):
        if q in str(pt).lower():
            return True
    return False


def query_knowledge(
    product_type: str = "",
    limit: int = 5,
    min_revenue: int = 0,
) -> dict:
    """查询知识库：找类似案例、可用渠道、工具链。

    从 knowledge/cases/index.yaml 中读取案例索引，
    按 product_type 多字段过滤 (name/category/tags/痛点描述)，
    按 revenue_mrr 降序排列取 top N；min_revenue 过滤最低月收入。
    同时读取 acquisition/ 和 toolchains/ 目录中的列表。

    Args:
        product_type: 产品类型关键词（为空则返回全部）
        limit: 最大返回案例数
        min_revenue: 最低月收入过滤 ($/mo, 默认 0 不过滤)

    Returns:
        {
            "similar_cases": [{name, revenue_mrr, tagline, category}],
            "available_channels": [{name, cases}],
            "available_tools": [{name, cases}],
            "matched_count": 未截断的匹配案例数 (供调用方判断是否弱命中),
        }
    """
    knowledge_dir = KNOWLEDGE_DIR

    # 读取案例索引
    index_path = knowledge_dir / "cases" / "index.yaml"
    if not index_path.exists():
        return {"similar_cases": [], "available_channels": [], "available_tools": [], "matched_count": 0}

    index = yaml.safe_load(index_path.read_text(encoding="utf-8"))

    cases = index.get("cases", [])
    matches = [c for c in cases if _match_case(c, product_type)]

    # 最低月收入过滤 (0 = 不过滤)
    min_rev = max(0, int(min_revenue or 0))
    if min_rev > 0:
        matches = [c for c in matches if (c.get("revenue_mrr") or 0) >= min_rev]
    matched_count = len(matches)

    # 按收入排序取 top N
    matches.sort(key=lambda x: -(x.get("revenue_mrr", 0) or 0))
    top = matches[:limit]

    # 读取渠道列表
    acq_dir = knowledge_dir / "acquisition"
    channels: list[dict] = []
    if acq_dir.exists():
        for f in sorted(acq_dir.glob("*.yaml")):
            if f.name == "index.yaml":
                continue
            data = yaml.safe_load(f.read_text(encoding="utf-8"))
            channels.append({
                "name": f.stem,
                "cases": str(data.get("derived_from_cases", "") or "")[:100] if data else "",
            })

    # 读取工具链列表
    tools_dir = knowledge_dir / "toolchains"
    tools_list: list[dict] = []
    if tools_dir.exists():
        for f in sorted(tools_dir.glob("*.yaml"))[:limit]:
            if f.name == "index.yaml":
                continue
            # 读 derived_from_cases 计数 (与 channels 同逻辑; 2026-08-13 修复:
            # 此前硬编码 cases="", 用户看不到工具链被多少案例使用)
            try:
                data = yaml.safe_load(f.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 — 单个文件损坏不影响其他
                data = None
            tools_list.append({
                "name": f.stem,
                "cases": str(data.get("derived_from_cases", "") or "")[:100] if data else "",
            })

    return {
        "similar_cases": [
            {
                "name": c.get("name", ""),
                "revenue_mrr": c.get("revenue_mrr", 0),
                "tagline": c.get("tagline", ""),
                "category": c.get("category", ""),
            }
            for c in top
        ],
        "available_channels": channels[:10],
        "available_tools": tools_list[:10],
        "matched_count": matched_count,
    }
