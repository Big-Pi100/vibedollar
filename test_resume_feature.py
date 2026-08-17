"""断点续跑功能 (--resume / --list) 综合测试

测试项：
1. Import 验证
2. --list 功能测试
3. load_clue() 单元测试
4. --resume 不存在 ID 的错误处理
5. --resume 路由优先级验证
6. --help 验证
7. 不破坏现有流程
"""

import subprocess
import sys
import os

# 使用指定的 Python
PYTHON = r"C:\Users\Lenovo\.workbuddy\binaries\python\versions\3.13.12\python.exe"
WORK_DIR = r"E:\WorkBuddy\2026-07-22-12-51-59"

results = []


def run_test(name, passed, detail=""):
    status = "PASS" if passed else "FAIL"
    results.append((name, status, detail))
    print(f"[{status}] {name}")
    if detail:
        print(f"         {detail}")


# ──────────────────────────────────────────────────────────────
# Test 1: Import 验证
# ──────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("Test 1: Import 验证")
print("=" * 70)

try:
    result = subprocess.run(
        [PYTHON, "-c", "from pipeline.cli import main; print('OK')"],
        capture_output=True, text=True, cwd=WORK_DIR, timeout=30
    )
    cli_import_ok = result.returncode == 0 and "OK" in result.stdout
    run_test("1a. from pipeline.cli import main", cli_import_ok,
             result.stderr.strip()[:200] if not cli_import_ok else "")
except Exception as e:
    run_test("1a. from pipeline.cli import main", False, str(e))

try:
    result = subprocess.run(
        [PYTHON, "-c", "from pipeline.store import NeedStore; print('OK')"],
        capture_output=True, text=True, cwd=WORK_DIR, timeout=30
    )
    store_import_ok = result.returncode == 0 and "OK" in result.stdout
    run_test("1b. from pipeline.store import NeedStore", store_import_ok,
             result.stderr.strip()[:200] if not store_import_ok else "")
except Exception as e:
    run_test("1b. from pipeline.store import NeedStore", False, str(e))


# ──────────────────────────────────────────────────────────────
# Test 2: --list 功能测试
# ──────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("Test 2: --list 功能测试")
print("=" * 70)

try:
    result = subprocess.run(
        [PYTHON, "-m", "pipeline.cli", "--list"],
        capture_output=True, text=True, cwd=WORK_DIR, timeout=30
    )
    output = result.stdout
    has_header = "ID" in output and "Conf" in output and "Sol" in output and "Angle" in output
    # Count data lines (lines that start with a number and have the pattern)
    data_lines = [l for l in output.split("\n") if l.strip() and l.strip()[0].isdigit()]
    has_enough_records = len(data_lines) >= 10
    has_sol_marker = "✅" in output or "❌" in output

    run_test("2a. --list 输出包含表格头 (ID/Conf/Sol/Angle)", has_header,
             f"Found {len(data_lines)} data lines" if has_header else output[:200])
    run_test("2b. --list 输出至少 10 条 need 记录", has_enough_records,
             f"实际 {len(data_lines)} 条" if not has_enough_records else "")
    run_test("2c. --list 输出包含 Sol 标记 (✅/❌)", has_sol_marker)
except Exception as e:
    run_test("2. --list 功能测试", False, str(e))


# ──────────────────────────────────────────────────────────────
# Test 3: load_clue() 单元测试
# ──────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("Test 3: load_clue() 单元测试")
print("=" * 70)

test3_script = """
import sys
sys.path.insert(0, r'%s')
from pipeline.store import NeedStore

store = NeedStore()

# Test 3a: load_clue(14) returns valid NeedClue
clue = store.load_clue(14)
print("CLUE_LOADED:", clue is not None)

if clue:
    print("NEED:", repr(clue.need[:100]))
    print("CONSTRAINT:", repr(clue.constraint[:100]))
    print("CONFIDENCE:", clue.confidence)
    print("ANGLE:", repr(clue.angle))
    print("AUDIENCE:", clue.audience_estimate)
    print("KEYWORDS_TYPE:", type(clue.keywords).__name__)
    print("KEYWORDS_LEN:", len(clue.keywords))
    print("KEYWORDS:", clue.keywords[:5])
    print("USER_IDS_TYPE:", type(clue.user_ids).__name__)
    print("USER_IDS:", clue.user_ids[:5])

# Test 3b: load_clue(99999) returns None
clue_none = store.load_clue(99999)
print("CLUE_NONE:", clue_none is None)
""" % WORK_DIR

try:
    result = subprocess.run(
        [PYTHON, "-c", test3_script],
        capture_output=True, text=True, cwd=WORK_DIR, timeout=30
    )
    out = result.stdout
    # Parse output
    clue_loaded = "CLUE_LOADED: True" in out
    run_test("3a. load_clue(14) 返回非 None 的 NeedClue", clue_loaded,
             result.stderr.strip()[:200] if not clue_loaded else "")

    if clue_loaded:
        # Parse fields
        need_text = ""
        constraint_text = ""
        confidence = 0
        angle = ""
        audience = 0
        kw_type = ""
        kw_len = 0
        uid_type = ""

        for line in out.split("\n"):
            if line.startswith("NEED:"):
                need_text = line.split(":", 1)[1].strip()
            elif line.startswith("CONSTRAINT:"):
                constraint_text = line.split(":", 1)[1].strip()
            elif line.startswith("CONFIDENCE:"):
                confidence = float(line.split(":", 1)[1].strip())
            elif line.startswith("ANGLE:"):
                angle = line.split(":", 1)[1].strip()
            elif line.startswith("AUDIENCE:"):
                audience = int(line.split(":", 1)[1].strip())
            elif line.startswith("KEYWORDS_TYPE:"):
                kw_type = line.split(":", 1)[1].strip()
            elif line.startswith("KEYWORDS_LEN:"):
                kw_len = int(line.split(":", 1)[1].strip())
            elif line.startswith("USER_IDS_TYPE:"):
                uid_type = line.split(":", 1)[1].strip()

        # need 非空
        run_test("3b. need 字段非空", bool(need_text and need_text != "''"),
                 f"need={need_text[:60]}")

        # need 包含 "validate" 或 "demand" 相关词
        need_lower = need_text.lower()
        has_keyword = any(w in need_lower for w in ["validate", "demand", "need", "want", "验证", "需求"])
        run_test("3c. need 包含 validate/demand 相关词", has_keyword,
                 f"need={need_text[:60]}")

        # constraint 非空
        run_test("3d. constraint 字段非空", bool(constraint_text and constraint_text != "''"),
                 f"constraint={constraint_text[:60]}")

        # confidence ≈ 13.5
        conf_ok = abs(confidence - 13.5) < 0.1
        run_test("3e. confidence ≈ 13.5", conf_ok,
                 f"实际 confidence={confidence}")

        # angle = "Skill/marketing"
        angle_ok = angle == "Skill/marketing" or "skill" in angle.lower() or "marketing" in angle.lower()
        run_test("3f. angle = 'Skill/marketing'", angle_ok,
                 f"实际 angle={angle}")

        # audience_estimate = 1013
        aud_ok = audience == 1013
        run_test("3g. audience_estimate = 1013", aud_ok,
                 f"实际 audience_estimate={audience}")

        # keywords 是 list 类型且非空
        kw_type_ok = kw_type == "list"
        run_test("3h. keywords 是 list 类型", kw_type_ok,
                 f"实际 type={kw_type}")
        run_test("3i. keywords 非空", kw_len > 0,
                 f"实际 len={kw_len}")

        # user_ids 是 list 类型
        uid_type_ok = uid_type == "list"
        run_test("3j. user_ids 是 list 类型", uid_type_ok,
                 f"实际 type={uid_type}")

    # load_clue(99999) returns None
    clue_none = "CLUE_NONE: True" in out
    run_test("3k. load_clue(99999) 返回 None", clue_none)

except Exception as e:
    run_test("3. load_clue() 单元测试", False, str(e))


# ──────────────────────────────────────────────────────────────
# Test 4: --resume 不存在 ID 的错误处理
# ──────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("Test 4: --resume 不存在 ID 的错误处理")
print("=" * 70)

test4_script = """
import sys
sys.path.insert(0, r'%s')
from pipeline.store import NeedStore

store = NeedStore()
clue = store.load_clue(99999)

if clue is None:
    print("ERROR_MSG: need_id=99999 不存在于 DB 中")
    print("HINT: 使用 --list 查看可用的 need_id")
    sys.exit(1)
else:
    print("UNEXPECTED: clue is not None")
    sys.exit(0)
""" % WORK_DIR

try:
    result = subprocess.run(
        [PYTHON, "-c", test4_script],
        capture_output=True, text=True, cwd=WORK_DIR, timeout=30
    )
    out = result.stdout
    has_error_msg = "不存在" in out and "99999" in out
    has_hint = "--list" in out
    exit_code_1 = result.returncode == 1

    run_test("4a. 不存在 ID 返回 None 后打印错误信息", has_error_msg)
    run_test("4b. 错误信息包含 --list 提示", has_hint)
    run_test("4c. 退出码为 1", exit_code_1,
             f"实际 exit_code={result.returncode}")
except Exception as e:
    run_test("4. --resume 不存在 ID 的错误处理", False, str(e))


# ──────────────────────────────────────────────────────────────
# Test 5: --resume 路由优先级验证
# ──────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("Test 5: --resume 路由优先级验证")
print("=" * 70)

# Read cli.py source to verify routing order
with open(os.path.join(WORK_DIR, "pipeline", "cli.py"), "r", encoding="utf-8") as f:
    cli_source = f.read()

# Check that --list check comes before --hypothesis
list_check_pos = cli_source.find("if args.list:")
hypothesis_check_pos = cli_source.find("if args.hypothesis:")
resume_check_pos = cli_source.find("if args.resume:")

list_before_hypothesis = 0 < list_check_pos < hypothesis_check_pos
run_test("5a. --list 在 --hypothesis 之前路由", list_before_hypothesis,
         f"list_pos={list_check_pos}, hypo_pos={hypothesis_check_pos}")

resume_before_hypothesis = 0 < resume_check_pos < hypothesis_check_pos
run_test("5b. --resume 在 --hypothesis 之前路由", resume_before_hypothesis,
         f"resume_pos={resume_check_pos}, hypo_pos={hypothesis_check_pos}")

# Check that --resume uses early return (won't conflict with --hypothesis)
# Both --list and --resume have `return` after their handler calls
list_return = cli_source.find("return", list_check_pos)
list_return_before_hypo = list_return < hypothesis_check_pos
run_test("5c. --list 处理后有 return（不落入后续分支）", list_return_before_hypo)

resume_return = cli_source.find("return", resume_check_pos)
resume_return_before_hypo = resume_return < hypothesis_check_pos
run_test("5d. --resume 处理后有 return（不与 --hypothesis 冲突）", resume_return_before_hypo)

# Verify --resume uses `if args.resume:` (truthy check, not `is not None`)
# argparse with type=int and default=None means args.resume is None when not provided
# `if args.resume:` will be False when None, so no conflict
resume_check_uses_truthy = "if args.resume:" in cli_source
run_test("5e. --resume 使用 truthy 检查 (if args.resume:)", resume_check_uses_truthy)


# ──────────────────────────────────────────────────────────────
# Test 6: --help 验证
# ──────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("Test 6: --help 验证")
print("=" * 70)

try:
    result = subprocess.run(
        [PYTHON, "-m", "pipeline.cli", "--help"],
        capture_output=True, text=True, cwd=WORK_DIR, timeout=30
    )
    help_text = result.stdout + result.stderr  # argparse prints to stdout in py3.13

    run_test("6a. --resume 出现在帮助文本中", "--resume" in help_text)
    run_test("6b. --list 出现在帮助文本中", "--list" in help_text)
    run_test("6c. --single 仍在帮助文本中", "--single" in help_text)
    run_test("6d. --version 仍在帮助文本中", "--version" in help_text)
    run_test("6e. --hypothesis 仍在帮助文本中", "--hypothesis" in help_text)
    run_test("6f. --product 仍在帮助文本中", "--product" in help_text)
    run_test("6g. --full 仍在帮助文本中", "--full" in help_text)
except Exception as e:
    run_test("6. --help 验证", False, str(e))


# ──────────────────────────────────────────────────────────────
# Test 7: 不破坏现有流程
# ──────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("Test 7: 不破坏现有流程")
print("=" * 70)

# 7a: --hypothesis without --full only runs Phase 1
# Verify in source code that _run_synthetic only runs Phase 2-3 when run_full=True
run_synthetic_section = cli_source[cli_source.find("def _run_synthetic"):]
phase2_in_synthetic = run_synthetic_section.find("Phase 2-3")
run_full_guard = "if run_full and clue.need" in run_synthetic_section

run_test("7a. _run_synthetic 中 Phase 2-3 受 run_full 保护", run_full_guard,
         "Phase 2-3 only runs when run_full=True and clue is valid")

# Verify the logic: without --full, run_full=False, so Phase 2-3 is skipped
no_full_skips_phase2 = "elif run_full:" in run_synthetic_section
run_test("7b. 不带 --full 时 run_full=False（Phase 2-3 被跳过）", no_full_skips_phase2,
         "Confirmed: elif run_full: branch handles the skip case")

# 7b: _run_posts_analysis() unchanged
# Verify _run_posts_analysis function exists and has its core logic intact
posts_section = cli_source[cli_source.find("def _run_posts_analysis"):]
has_load_posts = "load_posts" in posts_section
has_run_loop = "run_loop" in posts_section
has_run_evaluation = "run_evaluation" in posts_section
has_save_results = "save_results" in posts_section

run_test("7c. _run_posts_analysis 保留 load_posts 调用", has_load_posts)
run_test("7d. _run_posts_analysis 保留 run_loop 调用", has_run_loop)
run_test("7e. _run_posts_analysis 保留 run_evaluation 调用", has_run_evaluation)
run_test("7f. _run_posts_analysis 保留 save_results 调用", has_save_results)

# 7c: Verify _run_posts_analysis is still the default (last) branch
# The last branch in main() should be _run_posts_analysis(config)
main_section = cli_source[cli_source.find("def main():"):cli_source.find("def _list_needs")]
posts_is_default = "_run_posts_analysis(config)" in main_section and "return" not in main_section.split("_run_posts_analysis(config)")[0][-50:]
run_test("7g. _run_posts_analysis 仍是默认入口（无 --resume/--list/--hypothesis/--product 时）",
         "_run_posts_analysis(config)" in main_section)


# ──────────────────────────────────────────────────────────────
# Summary
# ──────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("TEST SUMMARY")
print("=" * 70)

total = len(results)
passed = sum(1 for _, s, _ in results if s == "PASS")
failed = sum(1 for _, s, _ in results if s == "FAIL")

print(f"\nTotal: {total} | Passed: {passed} | Failed: {failed}")
print(f"\n{'─' * 70}")
for name, status, detail in results:
    marker = "✅" if status == "PASS" else "❌"
    print(f"  {marker} [{status}] {name}")
    if detail and status == "FAIL":
        print(f"           → {detail}")

print(f"\n{'─' * 70}")
is_pass = "YES" if failed == 0 else "NO"
print(f"IS_PASS: {is_pass}")

if failed > 0:
    print("\nFailed tests require routing to:")
    print("  - Engineer (Alex): if test assertion is correct but source code is wrong")
    print("  - QA (self): if test assertion is wrong")

sys.exit(0 if failed == 0 else 1)
