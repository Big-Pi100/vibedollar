#!/usr/bin/env python3
"""本地"预推检查" —— 把 CI 会跑的检查在本地跑一遍, 红了就别 push。

为什么需要 (2026-09-12 owner 反馈): 每次 push 都会触发 GitHub Actions 并**发邮件**,
而我当天因为"没在本地跑完 CI 的检查就推"造成两次失败邮件 (资产 md5 行尾 / deploy.yml
引用了已删除脚本)。这个脚本让"红 push"在本地就被挡住。

覆盖 (与 .github/workflows/deploy.yml 的步骤一一对应):
  1. 工作流 YAML 可解析
  2. deploy.yml 引用的脚本都存在        scripts/check_deploy_refs.py
  3. 资产版本号 (?v= 与内容一致)         scripts/check_asset_versions.py
  4. CSP 不变式 (无内联 script/style)    scripts/csp_audit.py
  5. 首页完整性断言 (产品 landing 未被覆盖)
  6. UI 约定 (10 条)                     scripts/check_ui_conventions.py
  7. 部署脚本 py_compile (CI 的同一份清单)
  8. 站点生成后内容不变 (CI 用生成结果部署)
  9. 无明文凭据 (镜像 .github/workflows/secret-scan.yml)
 10. systemd/cron 脚本清单与仓库一致 (清单过期 = 巡检假 🔴)
 11. 接力看守两份副本一致 (09-13 "仓库旧副本覆盖线上真身" 事故的结构性防线)

用法:
    python scripts/prepush_check.py            # 全跑; 任一失败退出码 1
    python scripts/prepush_check.py --fast     # 跳过第 8 项 (站点生成较慢)
"""
from __future__ import annotations

import argparse
import glob
import os
import pathlib
import subprocess
import sys

# Windows 控制台是 GBK: 自己输出与被捕获的子进程输出都按 UTF-8 处理, 否则中文直接崩
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}

ROOT = pathlib.Path(__file__).resolve().parent.parent
PY = sys.executable
results: list[tuple[bool, str, str]] = []


def run(cmd: list[str], shell_cmd: str | None = None, timeout: int = 300) -> tuple[int, str]:
    r = subprocess.run(shell_cmd or cmd, cwd=str(ROOT), shell=bool(shell_cmd), env=ENV,
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout)
    return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()


def record(ok: bool, name: str, detail: str = "") -> None:
    results.append((ok, name, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail[:200]}" if detail else ""))


def c1_yaml() -> None:
    bad = []
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        rc, out = run([PY, "-c", f"import yaml;yaml.safe_load(open(r'{wf}',encoding='utf-8'))"])
        if rc != 0:
            bad.append(f"{wf.name}: {out.splitlines()[-1] if out else '?'}")
    record(not bad, "工作流 YAML 可解析", "; ".join(bad) if bad else f"{(ROOT/'.github'/'workflows')}")


def c2_refs() -> None:
    rc, out = run([PY, str(ROOT / "scripts" / "check_deploy_refs.py")])
    record(rc == 0, "deploy.yml 引用都存在", out.replace("\n", " | "))


def c3_assets() -> None:
    rc, out = run([PY, str(ROOT / "scripts" / "check_asset_versions.py")])
    record(rc == 0, "资产版本号 ?v= 一致", out.splitlines()[-1] if out else "")


def c4_csp() -> None:
    p = ROOT / "scripts" / "csp_audit.py"
    if not p.exists():
        record(False, "CSP 不变式", "缺 scripts/csp_audit.py")
        return
    rc, out = run([PY, str(p)])
    record(rc == 0, "CSP 不变式 (无内联 script/style)", out.splitlines()[-1] if out else "")


def c5_home() -> None:
    h = (ROOT / "site" / "index.html").read_text(encoding="utf-8", errors="replace")
    checks = [('data-i18n="hero.h1a"', True), ('class="pitch-h"', True),
              ("/js/i18n-home.js", True), ("Indie Hacker Revenue", False)]
    bad = [pat for pat, want in checks if (pat in h) != want]
    record(not bad, "首页完整性 (产品 landing 未被覆盖)",
           ("缺/多: " + ", ".join(bad)) if bad else "4 条断言通过")


def c6_ui() -> None:
    p = ROOT / "scripts" / "check_ui_conventions.py"
    if not p.exists():
        record(True, "UI 约定", "(跳过: 脚本不存在)")
        return
    rc, out = run([PY, str(p)])
    record(rc == 0, "UI 约定 (10 条)", out.splitlines()[-1] if out else "")


def c7_pycompile() -> None:
    files: list[str] = []
    files += [str(p) for p in (ROOT / "case_sources").glob("*.py")]
    files += [str(p) for p in (ROOT / "case_sources" / "material").glob("*.py")]
    files += [str(p) for p in (ROOT / "scripts" / "ops").glob("*.py")]
    for rel in ("scripts/backfill_sub_domain.py", "scripts/outreach_mail.py",
                "scripts/email_screen_cases.py", "scripts/gen_blog_index.py",
                "scripts/content_publisher.py", "pipeline/geo_site_generator.py"):
        p = ROOT / rel
        if p.exists():
            files.append(str(p))
    rc, out = run([PY, "-m", "py_compile"] + files)
    missing = [f for f in files if "No such file" in out and pathlib.Path(f).name in out]
    record(rc == 0 and not missing, f"py_compile ({len(files)} 个文件)",
           out.splitlines()[-1] if out else "全部通过")


def c9_secret() -> None:
    """明文凭据扫描 (镜像 .github/workflows/secret-scan.yml) —— 那条工作流**每次 push
    都跑**, 所以本地必须同款拦截: 命中即失败, 否则推到远端才红。

    2026-09-15 (P2) 由 3 条扩到 4 组 (轮换后补的洞: "扫描器通过" != "没有明文凭据"):
      ① tokens / 私钥 (既存)
      ② DSN **内嵌凭据** —— scheme 用字符类写, 规则本身不会自命中
      ③ 模型 key (sk- 前缀)
      ④ docs/ 里连"连接串形态"的样例都不许写 (只扫 docs/, 避免误伤代码里的正则在匹配)
    """
    pats = [
        (r"vibedollar_[0-9a-f]{32,}|TEST_TOKEN=[0-9a-fA-F]{16,}|BEGIN [A-Z ]*PRIVATE KEY", "tokens/私钥"),
        (r"postgre[a-z]*://[A-Za-z0-9_.\-]+:[A-Za-z0-9_.\-]{6,}@", "DSN 内嵌凭据"),
        (r"sk-[A-Za-z0-9_-]{20,}", "模型 key"),
    ]
    hits: list[str] = []
    for pat, label in pats:
        _rc, out = run(["git", "grep", "-nIE", pat, "--", "."])
        hits += [f"[{label}] {ln}" for ln in out.splitlines() if ln.strip()]
    # 文档专用: 任何连接串形态(含样例/占位)都不许出现 —— 文档只写 <scheme>:// 或变量名
    _rc, out = run(["git", "grep", "-nIE", r"postgre[a-z]*://", "--", "docs"])
    hits += [f"[docs 连接串样例] {ln}" for ln in out.splitlines() if ln.strip()]
    record(not hits, "无明文凭据 (镜像 secret-scan.yml)",
           "命中: " + " | ".join(hits[:5]) if hits else "OK: 未发现明文凭据")


def _site_diff() -> set[str]:
    rc, out = run(["git", "diff", "--numstat", "--", "site"])
    files = set()
    for ln in out.splitlines():
        parts = ln.split("\t")
        if len(parts) == 3 and parts[2].strip():
            files.add(parts[2].strip())
    return files


def c8_regen() -> None:
    """CI 用生成结果部署 → 生成后**已提交内容**必须不变。
       注意: 只关心"生成导致的"差异 —— 本地未提交的改动本来就不会被 push, 不该拦。"""
    before = _site_diff()
    gen_bad = []
    for argv, label in ((["bash", "-lc", "PYTHONPATH=. python3 pipeline/geo_site_generator.py"], "站点生成"),
                        (["bash", "-lc", "python3 scripts/gen_blog_index.py --site-dir site"], "blog 目录页")):
        rc, out = run(argv, timeout=600)
        if rc != 0:
            gen_bad.append(f"{label} 失败: {out.splitlines()[-1] if out else '?'}")
    if gen_bad:
        record(False, "站点生成", "; ".join(gen_bad))
        return
    new = sorted(_site_diff() - before)
    record(not new, "站点生成后内容不变",
           ("生成结果与仓库不同 (需把生成结果一起提交): " + ", ".join(new[:6])) if new
           else "生成结果与仓库一致 (CI 部署 = 仓库内容)")


def c10_manifest() -> None:
    """systemd 脚本清单**过期**会伪装成"线上 ≠ 仓库"。

    2026-09-14 巡检报了两处 🔴 漂移 (mcp_server.py / v3_scheduler.py), 查下来
    线上文件与 `HEAD` blob 的 LF 归一 md5 **逐字节相同** —— 真凶是清单停在
    `fe7c706`(09-13 18:40), 而两个脚本在 09-14 又改过 3 次, 我却没跑 `--update`。
    清单是"期望值"的唯一来源, 所以它必须与仓库同步, 否则防线变成噪声源。"""
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import check_systemd_scripts as css  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        record(False, "systemd 脚本清单与仓库一致", f"无法导入检查器: {exc}")
        return
    _built = css.build()
    want = {e["repo"]: e["md5"] for e in _built["entries"]}
    have = {e["repo"]: (e.get("md5") or "") for e in (css.load().get("entries") or [])}
    bad = [f"{k}: 清单 {have.get(k, '(缺)')[:8]} ≠ 仓库 {v[:8]}"
           for k, v in want.items() if have.get(k) != v]
    bad += [f"{k}: 清单里多余 (仓库已无此脚本/已改名)" for k in have if k not in want]
    # 反向漂移的期望集 (2026-09-19) 也在这份清单里, 也必须与仓库同步: 它过期会让
    # ops_check.py §15 把**刚入库的文件**报成"线上有/仓库无" (假 🟡) —— 与 09-14
    # 那次"清单停在旧提交 → 假 🔴" 是同一个坑 (清单是期望值的唯一来源)。
    _want_e = set((_built.get("expect") or {}).get("files") or [])
    _have_e = set((css.load().get("expect") or {}).get("files") or [])
    _miss, _extra = _want_e - _have_e, _have_e - _want_e
    if not _have_e:
        bad.append("清单缺 expect 段 (反向漂移检查在业务机会显式报\"未生效\")")
    elif _miss or _extra:
        bad.append("expect 段过期 (仓库有清单无 %d 条%s; 清单有仓库无 %d 条%s)"
                   % (len(_miss), (", 如 " + ", ".join(sorted(_miss)[:2])) if _miss else "",
                      len(_extra), (", 如 " + ", ".join(sorted(_extra)[:2])) if _extra else ""))
    record(not bad, "systemd 脚本清单与仓库一致 (第 10 项)",
           ("; ".join(bad[:4]) + " — 跑 python scripts/check_systemd_scripts.py --update 并提交")
           if bad else f"{len(want)} 条 md5 + {len(_want_e)} 条反向期望与仓库一致")


def c11_supervisor_mirror() -> None:
    """接力看守脚本的**两份仓库副本必须一致**（LF 归一 md5）。

    2026-09-13 事故: `/opt/vibedollar/_pool_phase_supervisor.sh` 被 systemd 直接执行,
    而仓库里 `scripts/` 那份是**陈旧的 197 行副本**(线上真身 237 行) → 有人按仓库路径
    部署, 把线上五阶段接力覆盖成三阶段, **删掉了 C6/C2' 两个阶段**(靠备份才发现)。
    真源 = `_tools/pool_phase_supervisor.sh`(清单 + `deploy_python.py` 的 `DEST_OVERRIDE` 都指它)。

    **删任何一份都不解决"以后还会不会再分叉"** → 把结构约束变成**可检查的不变量**:
    两份不一致就在这里红。若真要收敛成一份, 请**同一次提交里删掉本检查**并注明原因。
    """
    import hashlib as _hl
    a = ROOT / "_tools" / "pool_phase_supervisor.sh"
    b = ROOT / "scripts" / "pool_phase_supervisor.sh"
    name = "接力看守两份副本一致 (第 11 项)"
    if not a.exists() and not b.exists():
        record(False, name, "两份都不存在 — 真源丢了?")
        return
    if a.exists() != b.exists():
        record(False, name,
               f"只剩一份({' _tools/' if a.exists() else ' scripts/'}) — 若是有意收敛成一份, "
               f"请**同一次提交**删掉本检查并注明原因")
        return
    ma = _hl.md5(a.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    mb = _hl.md5(b.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    # 2026-09-19 (反向漂移任务): 同一类接力脚本的**两份副本**也一并守着。
    #   `scripts/` 那份是**被 git 跟踪**的清单真源 (§13 用它的 md5), `_tools/` 是
    #   开发机草稿目录 (未跟踪) —— 两个都在时必须一致, 否则就是"仓库旧副本覆盖线上
    #   真身"那类事故的温床 (实测: 线上 _c2_supervisor2.sh 被 sed 成 min-interval 2.5,
    #   而 _tools/ 那份还停在 3.6)。fresh clone 只有 scripts/ 那份 → 只提示不判红。
    _more = []
    for _n in ("c2_supervisor.sh", "c2_supervisor2.sh", "start_pool_phase.sh"):
        _ta, _tb = ROOT / "_tools" / _n, ROOT / "scripts" / _n
        if not _tb.exists():
            _more.append(f"scripts/{_n} 缺失 (清单真源丢了)")
        elif _ta.exists():
            _m1 = _hl.md5(_ta.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            _m2 = _hl.md5(_tb.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            if _m1 != _m2:
                _more.append(f"_tools/{_n}({_m1[:8]}) != scripts/{_n}({_m2[:8]})")
    _detail = "LF 归一 md5 一致" if ma == mb else (
        f"_tools/={ma[:8]} != scripts/={mb[:8]} — 真源是 _tools/(清单与 DEST_OVERRIDE 都指它); "
        f"请把 _tools/ 的内容同步到 scripts/")
    if _more:
        _detail += "; " + "; ".join(_more)
    record(ma == mb and not _more, name, _detail)


def c12_doc_cmd() -> None:
    """文档里写的 aoci 命令/flag 是否与真实二进制一致（2026-10-21 加的）。

    起因：docs/aoci-operations.md 第一节把 MCP 工具名当 CLI 命令写（`aoci maintain`），
    真实情况是 unknown command，而这个错被固化进了 skill。
    找不到 aoci 二进制时跳过（不是所有机器都装），不拦 push。
    """
    p = ROOT / "scripts" / "check_doc_commands.py"
    if not p.exists():
        record(False, "文档 CLI 命令与真实二进制一致", "缺 scripts/check_doc_commands.py")
        return
    rc, out = run([PY, str(p)])
    last = [ln for ln in (out or "").splitlines() if ln.strip()]
    record(rc == 0, "文档 CLI 命令与真实二进制一致",
           last[-1] if last else "")


def c13_aoci_aligned() -> None:
    """AOCI 认知层是否已对齐（2026-10-21 加的）。

    起因：AGENTS.md「任务收尾与认知维护」规则 6 明确要求「受 AOCI 管理对象变化时，
    达到最终稳定状态后调用一次 aoci_maintain」—— 契约一直在，但 2026-10-21 一天
    改了 19 个路径、只在被外部信号（巡检报警 / 用户质疑）触发时更新过两次，
    中间整天处于 stale。**写在 AGENTS.md 里靠自觉读不住，所以改成机器拦。**

    跳过条件（不拦 push）：仓库未接入认知层（无 .aoci/）、aoci 二进制不可用。
    这两条都是"这台机器/这个仓库没这个能力"，不是"认知没对齐"。
    """
    if not (ROOT / ".aoci").is_dir():
        record(True, "AOCI 认知层已对齐", "未接入认知层（无 .aoci/），跳过")
        return
    aoci = os.environ.get("AOCI_BIN") or "aoci"
    try:
        rc, out = run([aoci, "--repo", str(ROOT), "index", "agent", "guide",
                       "--agent", "claude"], timeout=120)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        record(True, "AOCI 认知层已对齐", "aoci 不可用，跳过（设 AOCI_BIN 可指定路径）")
        return
    stage = ""
    for ln in (out or "").splitlines():
        if "stage=" in ln:
            stage = ln.split("stage=")[1].split()[0]
            break
    if stage == "aligned":
        record(True, "AOCI 认知层已对齐", "stage=aligned")
        return
    record(False, "AOCI 认知层已对齐",
           f"stage={stage or '?(guide 跑不通)'} —— 改完受管对象后必须收口："
           f"aoci_maintain → aoci_update_entry → verify/check/guide，直到 stage=aligned。"
           f"依据 AGENTS.md「任务收尾与认知维护」规则 6/8。"
           f"确认无受管变化可改 .aoci/baseline 后重跑本项")


CHECKS = {"1": c1_yaml, "2": c2_refs, "3": c3_assets, "4": c4_csp,
          "5": c5_home, "6": c6_ui, "7": c7_pycompile, "8": c8_regen, "9": c9_secret,
          "10": c10_manifest, "11": c11_supervisor_mirror, "12": c12_doc_cmd,
          "13": c13_aoci_aligned}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fast", action="store_true", help="跳过站点生成 (第 8 项)")
    ap.add_argument("--only", help="只跑指定项, 逗号分隔 (如 --only 3,8), 用于调试")
    a = ap.parse_args()
    print("=== 本地预推检查 (等价于 CI) ===")
    if a.only:
        for k in a.only.split(","):
            k = k.strip()
            if k not in CHECKS:
                print(f"  未知检查项: {k} (可选 1-12)")
                return 2
            CHECKS[k]()
    else:
        c1_yaml(); c2_refs(); c3_assets(); c4_csp(); c5_home(); c6_ui(); c7_pycompile()
        c9_secret(); c10_manifest(); c11_supervisor_mirror(); c12_doc_cmd()
        if not a.fast:
            c8_regen()
    fails = [r for r in results if not r[0]]
    print(f"\n=== {len(results) - len(fails)}/{len(results)} 通过 ===")
    if fails:
        print("失败项 (修好再 push —— 每次 push 都会触发 CI 并发邮件):")
        for _, n, d in fails:
            print(f"  - {n}: {d[:160]}")
        return 1
    print("全部通过 — 可以 push")
    return 0


if __name__ == "__main__":
    sys.exit(main())
