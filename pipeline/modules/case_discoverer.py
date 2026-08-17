"""M8: CaseDiscoverer — search for new vibecoding success cases"""

import json
from pathlib import Path

import yaml


def _parse_revenue(revenue_str: str) -> int:
    """将收入字符串解析为整数（美元/月）。

    支持格式: $65K/mo, $1.2M/mo, $50000, 等。

    Args:
        revenue_str: 收入字符串

    Returns:
        解析后的整数收入
    """
    r = revenue_str.replace("$", "").replace("/mo", "").replace(",", "").strip()
    if r.endswith("M"):
        try:
            return int(float(r[:-1]) * 1000000)
        except (ValueError, TypeError):
            return 0
    if r.endswith("K"):
        try:
            return int(float(r[:-1]) * 1000)
        except (ValueError, TypeError):
            return 0
    try:
        return int(float(r))
    except (ValueError, TypeError):
        return 0


def discover_cases(
    min_revenue: int = 5000,
    max_results: int = 5,
    config: object = None,  # noqa: ARG001 — kept for consistent module signature
) -> list[dict]:
    """发现新的 vibecoding 成功案例。

    从 data/starter_story_businesses.json 中筛选未收录到知识库的候选案例，
    按收入过滤并排序。

    Args:
        min_revenue: 最低月收入过滤
        max_results: 最大返回结果数
        config: 配置（保留以保持模块签名一致性）

    Returns:
        [{name, revenue_mrr, tagline, pattern, confidence, source_url, source}]
        每条带 source="candidate" 标记 (与知识库 source="knowledge" / 搜索 source="search" 区分)。
    """
    data_file = Path(__file__).parent.parent.parent / "data" / "starter_story_businesses.json"
    if not data_file.exists():
        return [{"error": "data file not found"}]

    data = json.loads(data_file.read_text(encoding="utf-8"))

    # 读取已收录到知识库的案例 ID 集合
    kb_dir = Path(__file__).parent.parent.parent / "knowledge" / "cases"
    kb_index = kb_dir / "index.yaml"
    existing_ids: set[str] = set()
    if kb_index.exists():
        idx = yaml.safe_load(kb_index.read_text(encoding="utf-8"))
        for c in idx.get("cases", []):
            cid = c.get("id", "")
            if cid:
                existing_ids.add(cid)

    candidates: list[dict] = []
    for d in data:
        title: str = d.get("title", "")
        name = title.split(":")[0].strip().replace("&amp;", "&")
        # 生成与知识库中一致的 ID
        safe_id = name.lower().replace(" ", "_").replace("-", "_").replace("&", "and")
        safe_id = "".join(c for c in safe_id if c.isalnum() or c == "_")
        if safe_id in existing_ids:
            continue
        rev = _parse_revenue(d.get("revenue", ""))
        if rev >= min_revenue:
            candidates.append({
                "name": name,
                "revenue_mrr": rev,
                "tagline": (d.get("built_with", "") or "")[:100],
                "pattern": (d.get("growth", "") or "")[:100],
                "confidence": "medium" if rev >= 10000 else "low",
                "source_url": f"https://starterstory.com/businesses/{d.get('slug', '')}",
                "source": "candidate",
            })

    candidates.sort(key=lambda x: -x["revenue_mrr"])
    return candidates[:max_results]
