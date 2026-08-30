#!/usr/bin/env python3
"""check_sub_desc_alignment.py — 订阅描述 vs 案例库描述 LLM 语义一致性校验。

官网确认规则 §三② 自动化 (2026-08-30 用户方案 check-sub-desc-alignment-plan):
遍历 mkt_01~10 active 订阅 → product vs knowledge/cases/{slug}.yaml description
→ LLM 判定 consistent/conflict/uncertain → 冲突告警清单 (人工修正)。

只读安全: 不改任何数据 (公网 MCP list + 本地 yaml + LLM 判断 — 幂等)。
用法:
  python scripts/check_sub_desc_alignment.py            # 全量 mkt_01~10
  python scripts/check_sub_desc_alignment.py --key mkt_08  # 单账号
  python scripts/check_sub_desc_alignment.py --out <path>  # 落盘报告
LLM 失败即报错退出 (Review 定调 2026-08-30: 不降级 — 无 dry-run)。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request

MCP = "https://mcp.vibedollar.net/mcp"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CASES_DIR = os.path.join(ROOT, "knowledge", "cases")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)  # pipeline / knowledge 模块可用


# ── MCP 调用 (公网 — 只读 list) ──────────────────────────────────────
def _mcp_call(key: str, method: str, params: dict):
    def _post(body, session=None):
        req = urllib.request.Request(MCP, data=json.dumps(body).encode(), method="POST")
        req.add_header("User-Agent", UA)
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json, text/event-stream")
        req.add_header("Authorization", "Bearer " + key)
        if session:
            req.add_header("Mcp-Session-Id", session)
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.headers.get("mcp-session-id") or "", r.read().decode()

    sid, _ = _post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                               "clientInfo": {"name": "check-sub-desc", "version": "1.0"}}})
    _, txt = _post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": method, "arguments": params}}, session=sid)
    m = re.search(r"data: (\{.*\})\s*$", txt, re.S)
    if not m:
        return {"raw": txt[:200]}
    msg = json.loads(m.group(1))
    res = msg.get("result", {})
    if res.get("isError"):
        return {"error": str(res.get("content"))}
    for c in res.get("content", []):
        if c.get("type") == "text":
            return json.loads(c["text"])
    return res


def list_subs(key: str) -> list[dict]:
    data = _mcp_call(key, "vibe_list_subs", {})
    return (data.get("data") or {}).get("subscriptions") or []


# ── 案例库匹配 ───────────────────────────────────────────────────────
def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return s


def _load_case(slug: str) -> dict | None:
    f = os.path.join(CASES_DIR, f"{slug}.yaml")
    if not os.path.exists(f):
        return None
    try:
        import yaml
        return yaml.safe_load(open(f, encoding="utf-8")) or {}
    except Exception:
        return {}


# ── LLM 判定 ─────────────────────────────────────────────────────────
def _llm_judge(sub_desc: str, case_desc: str, cfg) -> dict:
    """LLM 判断订阅描述与案例库描述是否描述同一产品的同一件事。

    2026-08-30 Review 定调: LLM 失败必须明确报错 — 不静默降级
    (uncertain 只作 LLM 判定的正常输出态 — 信息不足/边界 — 不是失败兜底)。
    """
    if not getattr(cfg, "deepseek_key", ""):
        sys.exit("ERROR: 无 DEEPSEEK_API_KEY — 校验必须调用 LLM (不降级)。"
                 "请在 .env 或环境变量配置。")
    try:
        from pipeline.llm import call_llm
    except ImportError as e:
        sys.exit(f"ERROR: 无法导入 pipeline.llm — 校验必须调用 LLM (不降级)。"
                 f"请确认依赖 (pip install requests) — {e}")

    prompt = (
        "你是产品定位一致性校验器。判断两个产品描述是否描述【同一个产品的同一件事/定位】。\n"
        "规则:\n"
        '  - 指同一产品且定位一致 → {"verdict": "consistent"}\n'
        '  - 同一产品但定位明显不同 (如 录屏工具 vs 演示文稿工具) → {"verdict": "conflict"}\n'
        '  - 信息不足/边界 → {"verdict": "uncertain"} (宁缺毋错)\n'
        '只输出 JSON: {"verdict": "consistent|conflict|uncertain", "reason": "一句话理由"}\n'
        "注意: 同义近义 (screen recorder vs recording app) 属于 consistent。"
    )
    context = (
        f"订阅描述 A: {sub_desc}\n\n"
        f"案例库描述 B (信息源实证): {case_desc}\n\n"
        "输出:"
    )
    try:
        resp = call_llm(prompt, context, cfg)
        if isinstance(resp, dict) and resp.get("verdict") in ("consistent", "conflict", "uncertain"):
            return resp
        sys.exit(f"ERROR: LLM 返回异常 — 校验失败不降级: {str(resp)[:200]}")
    except Exception as e:
        sys.exit(f"ERROR: LLM 调用失败 — 校验失败不降级: {str(e)[:200]}")


# ── 主流程 ───────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(description="订阅描述一致性校验 (官网确认规则 §三②)")
    ap.add_argument("--key", default="", help="账号序号 (mkt_08) 或完整 key; 空=全部 mkt_01~10")
    ap.add_argument("--out", default="", help="报告落盘路径 (默认 docs/reports/sub-desc-alignment-YYYYMMDD.md)")
    args = ap.parse_args()

    # DEEPSEEK key: 环境变量或本地 .env
    if not os.getenv("DEEPSEEK_API_KEY"):
        env_path = os.path.join(ROOT, ".env")
        if os.path.exists(env_path):
            for line in open(env_path, encoding="utf-8"):
                line = line.strip()
                if line.startswith("DEEPSEEK_API_KEY="):
                    os.environ["DEEPSEEK_API_KEY"] = line.split("=", 1)[1]

    if args.key:
        keys = [args.key if args.key.startswith("vibedollar_") else f"vibedollar_{args.key}_" + "m" * 24]
    else:
        keys = [f"vibedollar_mkt_{i:02d}_" + "m" * 24 for i in range(1, 11)]

    from pipeline.config import Config
    cfg = Config(deepseek_key=os.getenv("DEEPSEEK_API_KEY", ""), prompt_dir=os.path.join(ROOT, "prompts"))

    stats = {"consistent": 0, "conflict": 0, "nocase": 0, "uncertain": 0}
    conflicts: list[dict] = []
    rows: list[dict] = []

    for key in keys:
        try:
            subs = list_subs(key)
        except Exception as e:
            print(f"[{key[:22]}...] list 失败: {e}")
            continue
        active = [s for s in subs if s.get("status") == "active"]
        for s in active:
            sub_desc = s.get("product", "")
            name = sub_desc.split("(")[0].strip().split()[0] if sub_desc else ""
            slug = _slug(name)
            case = _load_case(slug)
            row = {"key": key[:22] + "...", "sub_id": s.get("id"), "name": name,
                   "sub_desc": sub_desc[:120], "slug": slug}
            if not case or not case.get("description"):
                row["verdict"] = "nocase"
                stats["nocase"] += 1
            else:
                judge = _llm_judge(sub_desc, case.get("description", ""), cfg)
                row["verdict"] = judge.get("verdict", "uncertain")
                row["reason"] = judge.get("reason", "")
                row["case_desc"] = case.get("description", "")[:120]
                stats[row["verdict"]] = stats.get(row["verdict"], 0) + 1
                if row["verdict"] == "conflict":
                    conflicts.append(row)
            rows.append(row)
            print(f"[{row['key']}] #{row['sub_id']} {row['name']} → {row['verdict']}"
                  + (f" — {row.get('reason','')[:60]}" if row.get("reason") else ""))

    print("\n=== 统计 ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print("\n=== 冲突清单 (需人工修正订阅描述) ===")
    if not conflicts:
        print("  无冲突 ✓")
    for c in conflicts:
        print(f"  [{c['key']}] #{c['sub_id']} {c['name']}:")
        print(f"    订阅: {c['sub_desc']}")
        print(f"    案例库: {c.get('case_desc','')}")
        print(f"    → {c.get('reason','')}")

    # 落盘
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write("# 订阅描述一致性校验报告\n\n")
            f.write(f"统计: {json.dumps(stats, ensure_ascii=False)}\n\n")
            for r in rows:
                f.write(f"- [{r['verdict']}] #{r['sub_id']} {r['name']} ({r['key']}): {r['sub_desc']}\n")
            f.write("\n## 冲突清单\n")
            for c in conflicts:
                f.write(f"- [{c['key']}] #{c['sub_id']} {c['name']}: {c['sub_desc']} vs {c.get('case_desc','')}\n")
        print(f"\n报告已落盘: {args.out}")


if __name__ == "__main__":
    main()
