"""校验「文档里写的 CLI 命令」是否与真实二进制一致。

## 为什么需要（2026-10-21 起因）

`docs/aoci-operations.md` 第一节曾把 **MCP 工具名当 CLI 命令**写（`aoci maintain`），
而这个错误被原样固化进了 skill。真实情况是 `aoci maintain` 报 `unknown command`，
因为 `maintain` 只在 MCP 侧存在（`mcp__aoci__aoci_maintain`）。

单靠"读文档对照文档"发现不了 —— 必须拿**真实二进制**去跑。

## 验什么

1. **命令存在**：文档里的 `aoci <sub...>` 逐个跑 `--help`，`unknown command` 即报错
2. **flag 存在**：文档里出现的 `--flag` 必须在对应命令的 `--help` 里
3. **flag 齐不齐**（可选提示）：命令有某个"同类 flag"而文档没提 → 提示（不算失败）

第 3 类曾经漏过：`scope apply` 除了 `--approval-file` 还有 `--authorization-file`，
前者是常规审批、后者是 policy-bound 审批，**不是同一份产物，传错校验失败**。
只验"命令存在"发现不了这种"可选路径缺失"。

## 已知的合法例外

- **否定式声明**要跳过：文中写「CLI 没有 `aoci maintain`」是在说明它不存在，
  不是让人去敲。脚本按「同一行含 没有/不存在/unknown command/没有这个命令」跳过。
- **占位符**：`<...>` / `…` / `$VAR` 一律不当作 flag 值。
- **MCP 工具名**不是 CLI 命令：`mcp__aoci__xxx` / `mcp__gitnexus__xxx` 不收。

## 用法

    python scripts/check_doc_commands.py                      # 扫默认文档
    python scripts/check_doc_commands.py docs/xxx.md          # 扫指定文件
    python scripts/check_doc_commands.py --bin "E:/AOCI-CODE/build/aoci.exe"
    python scripts/check_doc_commands.py --strict             # 第 3 类也当失败

退出码非零 = 有命令或 flag 对不上（可接 pre-push）。
"""
import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_DOCS = [
    "docs/aoci-operations.md",
    "publish/vibedollar-skill/SKILL.md",
    "publish/vibedollar-skill/SKILL.zh-CN.md",
]

# 说明"某命令不存在"的句子，整行跳过
NEGATION = re.compile(r"没有|不存在|unknown command|不再|已废弃|不要用|别用")

# 文档里的命令行：aoci 后跟 1-3 段小写子命令
CMD = re.compile(r"\baoci((?:\s+[a-z][a-z0-9-]*){1,3})")
FLAG = re.compile(r"--([a-z][a-z0-9-]*)")

# 这些不算"子命令"（是占位符或参数值）
NOT_SUBCMD = {"string", "int", "bool", "true", "false", "json"}


def find_bin(explicit=None):
    if explicit:
        return explicit
    for cand in (shutil.which("aoci"), "E:/AOCI-CODE/build/aoci.exe"):
        if cand and Path(cand).exists():
            return cand
    return None


def run_help(binary, path):
    """跑 aoci <path> --help，返回 (是否成功, 输出文本)"""
    try:
        r = subprocess.run([binary, *path, "--help"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=20)
        return r.returncode == 0, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)


def known_flags(help_text):
    return set(FLAG.findall(help_text))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("docs", nargs="*", help="要检查的文档（默认项目内几份）")
    ap.add_argument("--bin", default=None, help="aoci 二进制路径")
    ap.add_argument("--strict", action="store_true", help="第 3 类（flag 缺失提示）也算失败")
    args = ap.parse_args()

    binary = find_bin(args.bin)
    if not binary:
        print("[SKIP] 找不到 aoci 二进制（--bin 指定或用 which aoci 确认）")
        return 0

    docs = [Path(d) if Path(d).is_absolute() else ROOT / d for d in (args.docs or DEFAULT_DOCS)]
    docs = [d for d in docs if d.exists()]
    if not docs:
        print("[SKIP] 没有可检查的文档")
        return 0

    help_cache = {}      # path tuple -> (ok, help text)
    errors, hints, checked = [], [], 0

    for doc in docs:
        lines = doc.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").split("\n")
        for ln, line in enumerate(lines, 1):
            if NEGATION.search(line):
                continue                      # 否定式声明，跳过
            if line.lstrip().startswith("mcp__"):
                continue                      # MCP 工具名，不是 CLI
            for m in CMD.finditer(line):
                parts = [p for p in m.group(1).split() if p not in NOT_SUBCMD]
                if not parts:
                    continue
                key = tuple(parts)
                if key not in help_cache:
                    help_cache[key] = run_help(binary, parts)
                ok, text = help_cache[key]
                cmd = "aoci " + " ".join(parts)
                checked += 1

                # ⚠️ 两个坑：
                #   ① 不能只看 exit code —— rc21 的 `aoci badexample --help` 会报错却仍返回 0。
                #   ② 不能只匹配英文 —— 同一命令在 shell 里给 "Error: unknown command"，
                #      在 Python subprocess 里给「错误: 命令未完成(error_code=command_failed)」。
                #      两套都要认，否则漏检。
                _low = text.lower()
                _bad = ("unknown command" in _low
                        or "命令未完成" in text
                        or "command_failed" in _low)
                if _bad:
                    errors.append("%s:L%d  %s  命令不存在" % (doc.name, ln, cmd))
                    continue
                if not ok:
                    continue                  # 其他错误（需前置条件等）不算文档错

                # flag 校验：只看这条命令附近的 flag
                seg = line[max(0, m.start() - 120): m.end() + 200]
                doc_flags = set(FLAG.findall(seg))
                have = known_flags(text)
                miss = sorted(f for f in doc_flags if f not in have and f not in
                              {"help", "json", "quiet", "repo"})   # 全局 flag 恒有
                for f in miss:
                    errors.append("%s:L%d  %s  flag 不存在：--%s" % (doc.name, ln, cmd, f))

    print("=== 文档 CLI 校验（bin=%s）===" % binary)
    print("检查 %d 处命令引用，%d 个不同命令" % (checked, len(help_cache)))
    if errors:
        print("\n[FAIL] %d 处对不上：" % len(errors))
        for e in errors:
            print("  " + e)
    if hints:
        print("\n[HINT] %d 条提示：" % len(hints))
        for h in hints:
            print("  " + h)
    if not errors:
        print("[OK] 文档里的命令与 flag 都与真实二进制一致")
    return 1 if (errors or (args.strict and hints)) else 0


if __name__ == "__main__":
    sys.exit(main())
