#!/usr/bin/env python3
"""资产版本号校验 —— 防"JS/CSS 内容变了但页面的 ?v= 没改"。

为什么需要它（2026-09-11 实测两次踩坑）:
  Cloudflare / 浏览器对 `/js/app.js?v=20260910b` 这类 URL 有缓存条目。文件内容改了、URL 没变,
  边缘会继续发旧文件 —— 表现是"补丁明明部署了却没生效"，排查成本极高。

规则:
  1. 页面上每个 `/js/*.js`、`/css/*.css` 引用都带 `?v=<版本>`
  2. 文件内容的 md5 必须与 `site/asset-versions.json` 里记录的一致；
     若不一致, 则**该引用必须换一个新的 `?v=`**（否则判定失败）
  3. 引用的文件必须存在（防 404 引用）
  4. 同一个文件在不同页面用了不同 `?v=` → 告警（不一致）

用法:
    python scripts/check_asset_versions.py            # 校验（CI 用；失败退出码 1）
    python scripts/check_asset_versions.py --update   # 刷新清单（改完 JS/CSS 并 bump ?v= 后跑）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
MANIFEST = ROOT / "scripts" / "asset-versions.json"   # 不放 site/ 下: 没必要给公网看
REF = re.compile(r"""(?:src|href)\s*=\s*(?:"|')([^"'?]+)\?v=([^"'&]+)""", re.I)


def html_files() -> list[pathlib.Path]:
    return sorted(list(SITE.glob("*.html")) + list(SITE.glob("blog/**/*.html")))


def md5(p: pathlib.Path) -> str:
    """资产内容 md5 —— **按仓库存储形态算**（CRLF→LF 归一后再哈希）。

    2026-09-12 CI 失败根因：开发机 `core.autocrlf=true`，工作副本是 CRLF；GitHub runner
    默认不做行尾转换，检出的是 LF。`--update` 若直接哈希工作副本，清单里记的就是 CRLF 的
    md5 → CI 一比对就报"内容变了但 ?v= 没变"（连没改过的 page-about.css / mcp-client.js
    都被判失败）。index 里存的本来就是 LF，所以这里按 LF 归一，两端一致。
    """
    raw = p.read_bytes()
    if b"\r\n" in raw:
        raw = raw.replace(b"\r\n", b"\n")
    return hashlib.md5(raw).hexdigest()


def collect() -> tuple[dict[str, dict], list[str]]:
    """返回 {相对路径: {"md5":…, "versions":[…]}} 与告警列表。"""
    found: dict[str, set[str]] = {}
    warns: list[str] = []
    for page in html_files():
        text = page.read_text(encoding="utf-8", errors="replace")
        for ref, ver in REF.findall(text):
            if not re.search(r"\.(js|css)$", ref, re.I):
                continue
            # 归一化: 去掉开头的 / 或 ./，相对路径按页面目录解析
            clean = ref.lstrip("/")
            if ref.startswith("/"):
                rel = clean
            else:
                rel = (page.parent.relative_to(SITE) / clean).as_posix().replace("./", "")
            found.setdefault(rel, set()).add(ver)
    out: dict[str, dict] = {}
    for rel, versions in sorted(found.items()):
        f = SITE / rel
        if not f.exists():
            warns.append(f"引用不存在: {rel} (被 {len(versions)} 个版本号引用)")
            continue
        if len(versions) > 1:
            warns.append(f"同一文件版本号不一致: {rel} → {sorted(versions)}")
        out[rel] = {"md5": md5(f), "versions": sorted(versions)}
    return out, warns


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true", help="把当前状态写进清单")
    ap.add_argument("--force", action="store_true",
                    help="--update 时允许「内容变了但 ?v= 没变」(默认拒绝)")
    args = ap.parse_args()

    current, warns = collect()
    for w in warns:
        print(f"  [WARN] {w}")

    if args.update:
        # 2026-09-22 (owner 批准): **--update 只记账, 不替你 bump**。
        #   事故 (同日两次): 改了 site/js/app.js 内容却只跑 --update —— 页面引用还是旧
        #   版本号, 却没被拦住 (因为 --update 直接把现状写进清单) → 守卫 11/11 通过,
        #   而用户拿到的是**缓存的旧文件** (表现: "补丁明明部署了却没生效")。
        #   最危险的状态恰是"内容变了 + 引用没变", 必须在这里拒绝, 而不是洗白。
        old_state: dict = {}
        if MANIFEST.exists():
            try:
                old_state = json.loads(MANIFEST.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 — 清单坏了 → 当首次生成
                old_state = {}
        stale = [rel for rel, info in sorted(current.items())
                 if (old_state.get(rel) or {}).get("md5")
                 and old_state[rel]["md5"] != info["md5"]
                 and info["versions"] == [old_state[rel].get("v")]]
        if stale and not args.force:
            print("[REFUSE] 以下资产**内容变了但 ?v= 没变** —— 拒绝刷新清单。")
            print("         先在引用它的页面里 bump ?v= (如 20260922c → 20260922d), 再跑 --update:")
            for rel in stale:
                print(f"  - {rel} (仍是 ?v={old_state[rel]['v']})")
            print("         确实要保留旧版本号 (例如回滚到与清单同一份内容) → 加 --force")
            return 3
        MANIFEST.write_text(
            json.dumps({k: {"md5": v["md5"], "v": v["versions"][-1]} for k, v in current.items()},
                       ensure_ascii=False, indent=1, sort_keys=True) + "\n",
            encoding="utf-8")
        print(f"清单已刷新: {MANIFEST.relative_to(ROOT)} ({len(current)} 个资产)")
        return 0

    if not MANIFEST.exists():
        print(f"[ERROR] 缺少清单 {MANIFEST.relative_to(ROOT)} — 先跑 --update 生成")
        return 2
    old = json.loads(MANIFEST.read_text(encoding="utf-8"))

    bad: list[str] = []
    for rel, info in sorted(current.items()):
        prev = old.get(rel)
        if prev is None:
            bad.append(f"新资产未登记: {rel} (跑 --update)")
            continue
        if prev["md5"] != info["md5"]:
            if info["versions"] == [prev["v"]]:
                bad.append(f"内容变了但 ?v= 没变: {rel} "
                           f"(仍是 ?v={prev['v']}；请 bump 引用它的页面里的版本号，再跑 --update)")
            # 内容变了且版本号已换 → 正常
        elif prev["v"] not in info["versions"]:
            # 2026-09-2x 加固: 内容没变但**清单与页面的版本号对不上** = 清单没跟上一次
            # 发布（历史上就是这么漏的: 页面 bump 到 c、清单还记 b）。此时"内容变了但
            # ?v= 没变"那条判据会被绕过 —— 因为比的是清单里的旧值，而客户端缓存的其实
            # 是 c 那份**旧内容**，重新部署 c 的**新内容**时所有老客户端都拿不到。
            bad.append(f"清单版本号与页面不一致: {rel} "
                       f"(清单 {prev['v']} / 页面 {sorted(info['versions'])}) — 跑 --update")
    for rel in old:
        if rel not in current:
            bad.append(f"清单里的资产已不再被引用: {rel} (跑 --update 清理)")

    print(f"资产 {len(current)} 个；清单 {MANIFEST.relative_to(ROOT)}")
    if bad:
        print("\n[FAIL] 资产版本号校验未通过:")
        for b in bad:
            print("  - " + b)
        print("\n修法: 把引用该文件的页面里的 ?v= 改成新值（如 20260911i），"
              "然后 python scripts/check_asset_versions.py --update")
        return 1
    print("[OK] 所有 JS/CSS 引用与内容一致（内容变更都伴随了 ?v= 更新）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
