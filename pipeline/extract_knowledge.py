"""从知识库案例提取商业模式、获客渠道、工具链"""
import yaml
from pathlib import Path

index = yaml.safe_load(open("knowledge/cases/index.yaml", encoding="utf-8"))
cases_dir = Path("knowledge/cases")

# 记录已警告过的坏文件，避免三个提取循环重复刷屏
_warned_bad = set()


def _load_case(cid: str) -> dict | None:
    """读取单个案例 yaml；坏文件打印警告并返回 None

    单个历史遗留坏文件（如 name 含未转义引号）不应拖垮全库提取。
    """
    path = cases_dir / f"{cid}.yaml"
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
        if not isinstance(data, dict):
            raise ValueError(f"yaml 顶层不是 dict: {type(data).__name__}")
        return data
    except Exception as e:
        if cid not in _warned_bad:
            _warned_bad.add(cid)
            print(f"  ⚠️ 跳过坏案例文件 {path}: {e}")
        return None


# ── 商业模式提取 ──
models = {}
for c in index["cases"]:
    cid = c["id"]
    data = _load_case(cid)
    if data is None:
        continue
    mt = data.get("model", {}).get("type", "").strip()
    monet = data.get("model", {}).get("monetization", "").strip()
    if not mt:
        continue
    key = {
        "SaaS subscription": "saas_subscription",
        "micro_saas": "saas_subscription",
        "saas": "saas_subscription",
        "C2C marketplace + subscription": "marketplace_subscription",
        "marketplace": "marketplace_subscription",
        "Utility app + subscription": "utility_subscription",
        "utility": "utility_subscription",
        "utility_app": "utility_subscription",
        "Freemium + subscription": "freemium_subscription",
        "Subscription (paid app with free trial)": "subscription",
        "SaaS platform + acquisition exit": "platform_acquisition",
        "platform": "platform_acquisition",
        "niche_health_tool": "subscription",
        "health_wellness": "subscription",
    }.get(mt, mt.lower().replace(" ", "_"))

    if key not in models:
        models[key] = []
    models[key].append({"id": cid, "name": c["name"], "mrr": c["revenue_mrr"], "monetization": monet})

biz_dir = Path("knowledge/business-models")
biz_index = []
for key, cases in sorted(models.items(), key=lambda x: -len(x[1])):
    total_mrr = sum(c["mrr"] for c in cases)
    biz_index.append({"id": key, "name": key.replace("_", " ").title(), "case_count": len(cases), "total_mrr": total_mrr})
    print(f"  biz: {key} ({len(cases)} cases, ${total_mrr:,} MRR)")

    lines = ["# source: auto-extracted from knowledge/cases/", f"pattern: {key}", f"derived_from_cases: {len(cases)}", "derived_from:"]
    for c in cases:
        mrr_str = f"${c['mrr']:,}" if c["mrr"] else "$0"
        lines.append(f"  - {c['id']}: \"{mrr_str} MRR, {c['monetization']}\"")
    lines.append("")
    (biz_dir / f"{key}.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")

biz_index.sort(key=lambda x: -x["total_mrr"])
lines = ["# 商业模式知识库（从案例提取）", "", "patterns:"]
for p in biz_index:
    lines.append(f"  - id: {p['id']}\n    name: \"{p['name']}\"\n    case_count: {p['case_count']}\n    total_mrr: {p['total_mrr']}\n")
(biz_dir / "index.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")

# ── 获客渠道提取 ──
acqs = {}
for c in index["cases"]:
    cid = c["id"]
    data = _load_case(cid)
    if data is None:
        continue
    primary = data.get("acquisition", {}).get("primary", [])
    growth = data.get("acquisition", {}).get("growth_loop", "")
    for ch in primary:
        key = ch.lower().replace(" ", "_").replace(",", "").replace("(", "").replace(")", "").replace("/", "_")
        key = key[:40]
        if key not in acqs:
            acqs[key] = []
        acqs[key].append({"id": cid, "name": c["name"], "mrr": c["revenue_mrr"], "growth_loop": growth})

acq_dir = Path("knowledge/acquisition")
acq_index = []
for key, cases in sorted(acqs.items(), key=lambda x: -len(x[1])):
    total_mrr = sum(c["mrr"] for c in cases)
    acq_index.append({"id": key, "name": key.replace("_", " ").title(), "case_count": len(cases), "total_mrr": total_mrr})
    print(f"  acq: {key} ({len(cases)} cases, ${total_mrr:,} MRR)")

    lines = ["# source: auto-extracted from knowledge/cases/", f"channel: {key}", f"derived_from_cases: {len(cases)}", "derived_from:"]
    for c in cases:
        mrr_str = f"${c['mrr']:,}" if c["mrr"] else "$0"
        gl = c["growth_loop"][:120] if c["growth_loop"] else ""
        lines.append(f"  - {c['id']}: \"{mrr_str} MRR | {gl}\"")
    lines.append("")
    (acq_dir / f"{key}.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")

acq_index.sort(key=lambda x: -len(x["id"]))
lines = ["# 获客渠道知识库（从案例提取）", "", "channels:"]
for p in acq_index:
    lines.append(f"  - id: {p['id']}\n    name: \"{p['name']}\"\n    case_count: {p['case_count']}\n    total_mrr: {p['total_mrr']}\n")
(acq_dir / "index.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")

# ── 工具链提取 ──
tools = {}
for c in index["cases"]:
    cid = c["id"]
    data = _load_case(cid)
    if data is None:
        continue
    build_tools = data.get("build", {}).get("tools", [])
    tech = data.get("build", {}).get("tech_stack", "")
    bt = c.get("build_time", "")
    for t in build_tools:
        key = t.lower().replace(" ", "_").replace("(", "").replace(")", "").replace(",", "").replace("/", "_")[:30]
        if key not in tools:
            tools[key] = []
        tools[key].append({"id": cid, "name": c["name"], "mrr": c["revenue_mrr"], "tech": tech, "build_time": bt})

tool_dir = Path("knowledge/toolchains")
tool_index = []
for key, cases in sorted(tools.items(), key=lambda x: -len(x[1])):
    total_mrr = sum(c["mrr"] for c in cases)
    tool_index.append({"id": key, "name": key.replace("_", " ").title(), "case_count": len(cases), "total_mrr": total_mrr})
    print(f"  tool: {key} ({len(cases)} cases, ${total_mrr:,} MRR)")

    lines = ["# source: auto-extracted from knowledge/cases/", f"tool: {key}", f"derived_from_cases: {len(cases)}", "derived_from:"]
    for c in cases:
        mrr_str = f"${c['mrr']:,}" if c["mrr"] else "$0"
        lines.append(f"  - {c['id']}: \"{mrr_str} MRR | {c['tech'] or '?'} | build: {c['build_time'] or '?'}\"")
    lines.append("")
    (tool_dir / f"{key}.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")

tool_index.sort(key=lambda x: -x["total_mrr"])
lines = ["# AI工具链知识库（从案例提取）", "", "tools:"]
for p in tool_index:
    lines.append(f"  - id: {p['id']}\n    name: \"{p['name']}\"\n    case_count: {p['case_count']}\n    total_mrr: {p['total_mrr']}\n")
(tool_dir / "index.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")

print(f"\n✅ 知识库提取完成")
print(f"  business-models: {len(biz_index)} 个模式")
print(f"  acquisition:     {len(acq_index)} 个渠道")
print(f"  toolchains:      {len(tool_index)} 个工具")
