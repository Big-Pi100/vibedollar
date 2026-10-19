"""skill 文档里的工具调用检查（2026-10-20，源自缺陷报告附录 A）。

## 为什么需要

工具面精简成「一个工具 + 分发参数」后，文档里的示例调用出现了三类错：
1. **位置参数吃到调度参数** —— 最危险：`vibe_outreach(delivered_id)` 里的 id 被当成 `what`，
   不报错，静默走错分支。
2. **未知参数名** —— MCP 参数校验会拦，但 agent 拿到的是 tool error，不知道该怎么调。
3. **工具不存在** —— unknown tool。

2026-10-19 的 40 处就是这么漏的（当时只检查了工具名存在性，没检查参数名和调位）。

## 判据

用 AST 取 `mcp_server.py` 里 21 个工具的真实形参集合，再扫 md 里的 `vibe_x(...)`。

用法：
    python scripts/check_skill_doc_calls.py            # 检查
    python scripts/check_skill_doc_calls.py --strict   # 有问题的行也打印原始文本

退出码非零 = 有问题（可接 pre-push / CI）。
"""
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "vibedollar_v2" / "mcp_server.py"
SKILL = ROOT / "publish" / "vibedollar-skill"

# 分发参数：合并后它们成了「第一个位置参数」，位置传参一旦错位不报错、只走错分支
DISPATCH = {"what", "action", "status", "format", "mode", "set_currency", "kind", "order"}


def real_sigs():
    """{工具名: [形参名...]}（去掉 headers）"""
    tree = ast.parse(SERVER.read_text(encoding="utf-8"))
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name.startswith("vibe_"):
            out[node.name] = [a.arg for a in node.args.args if a.arg != "headers"]
    return out


def targets():
    files = [SKILL / "SKILL.md", SKILL / "SKILL.zh-CN.md",
             SKILL / "README.md", SKILL / "README.zh-CN.md"]
    for d in ("references", "scripts"):
        files.extend(sorted((SKILL / d).glob("*.md")))
    return [f for f in files if f.exists()]


def main():
    strict = "--strict" in sys.argv
    sigs = real_sigs()
    problems = 0

    for f in targets():
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            # 只匹配单层括号的调用写法（文档里的示例都是这种）
            for m in re.finditer(r"(vibe_[a-z0-9_]+)\(([^()]*)\)", line):
                name, args = m.group(1), m.group(2)
                parts = [p.strip() for p in args.split(",") if p.strip()]
                if not parts:
                    continue
                msgs = []
                if name not in sigs:
                    msgs.append("工具不存在")
                else:
                    ps = sigs[name]
                    # ① 首个参数是位置形式，且该工具首形参是调度参数
                    if "=" not in parts[0] and ps and ps[0] in DISPATCH:
                        msgs.append("位置参数吃到 %s" % ps[0])
                    # ② 未知参数名
                    for p in parts:
                        if "=" in p:
                            k = p.split("=")[0].strip().strip("`").rstrip(":")
                            k = re.sub(r"（.*", "", k)
                            if k and re.fullmatch(r"[a-z_][a-z0-9_]*", k) and k not in ps:
                                msgs.append("未知参数 %s" % k)
                if msgs:
                    problems += 1
                    rel = f.relative_to(SKILL)
                    print("%s:L%d  %s -> %s" % (rel, i, name, "; ".join(msgs)))
                    if strict:
                        print("        %s" % line.strip()[:150])

    print()
    if problems:
        print("[FAIL] %d 处问题" % problems)
        return 1
    print("[OK] 文档里的工具调用与真实签名一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
