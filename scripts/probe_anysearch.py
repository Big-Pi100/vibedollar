#!/usr/bin/env python3
"""直测 AnySearch CLI: 返回条数/reddit 链接/错误信息"""
from pathlib import Path
import subprocess, sys, re

skill = Path.home() / ".workbuddy" / "skills" / "anysearch"
cli = str(skill / "scripts" / "anysearch_cli.py")

print("=== AnySearch CLI 直测 ===")
for query in ["wiki software", "confluence alternative", "team documentation"]:
    r = subprocess.run(
        [sys.executable, cli, "search", query,
         "--domain", "social_media",
         "--sub_domain", "social_media.social_media",
         "--sdp", f"type=reddit_post,keyword={query}",
         "--max_results", "10"],
        capture_output=True, text=True, timeout=30,
    )
    blocks = len(re.findall(r"^### \d+\.", r.stdout, re.M))
    print(f"[{query}] rc={r.returncode} blocks={blocks} reddit_links={r.stdout.count('reddit.com')} len={len(r.stdout)}")
    if r.returncode != 0:
        print(f"  stderr: {(r.stderr or '')[:200]}")
    if r.stdout:
        # 打印第一个 block 前 3 行看格式
        first = r.stdout.split("\n\n")[0][:200].replace("\n", " | ")
        print(f"  首块: {first}")
