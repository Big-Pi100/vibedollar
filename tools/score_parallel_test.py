#!/usr/bin/env python3
"""并发打分本地实测 (2026-08-17): 验证 单条×并行 vs 批打分 的延迟/质量/限流。"""
import os
import sys
import time
from pathlib import Path

ROOT = Path("e:/vibedollar")
sys.path.insert(0, str(ROOT))  # 只加根路径 — vibedollar_v2/pipeline 会遮蔽根 pipeline (无 config.py)

# 加载 .env
for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

from pipeline.config import Config
from pipeline.llm_scorer import batch_score, SCORE_CONCURRENCY

cfg = Config(deepseek_key=os.getenv("DEEPSEEK_API_KEY", ""),
             prompt_dir=ROOT / "prompts")

# 30 条真实感测试数据 (来自之前 PH 测试的产品与帖子)
PRODUCT = "AI construction takeoff and cost estimation software for contractors"
POSTS = [
    "what construction estimating software do you prefer? We've been using excel and it's a nightmare for takeoffs",
    "Looking for a better way to do concrete estimates - spreadsheet keeps breaking",
    "Why does nobody read the docs? Our team wiki is a mess",
    "Does Oura hate people who want to do QS? I just want all my health data in one place",
    "Built a platform where users can interact with 3D models in the browser",
    "AI agents are eating my API budget alive. How are you guys tracking usage?",
    "alarm not sounding :( my sleep cycle alarm failed again this morning",
    "wake up feeling refreshed? I've tried every smart alarm app",
    "I have an idea for a wearable alarm clock that forces you to get up",
    "How to Track API Usage if sending Requests via URL not Client",
    "What is a good way to validate your startup idea? I will not promote",
    "Do you actively research customer pain points?",
    "Solve problems people have HOW do I find them?",
    "Just launched my side project - a reddit monitoring tool for indie hackers",
    "Now that we can actually FaceTime our AI companions, what do you think?",
    "expo-callkit-telecom: modern CallKit + Core-Telecom integration for iOS",
    "Underground utility estimating spreadsheet recommendations anyone?",
    "concrete estimators - what are you using these days?",
    "How do I bring all my health data together from wearables and labs?",
    "Do y'all actually understand your blood test results? I sure don't",
    "textbook diagrams are hard for students - anyone using 3D visualizations?",
    "I created a 3d solar system, tried to make it look as realistic as possible",
    "Billing is Mysterious - why can't I see what I'm paying for?",
    "scaling my SaaS - need to find customers on reddit, any tools?",
    "customer discovery as indie hacker - where do you start?",
    "We need a Boardy for distribution - tracking mentions is manual hell",
    "What tools are people using to track Reddit mentions?",
    "about to pull the trigger on a reddit monitoring setup - worth it?",
    "Anyone else using Reddit for lead gen? How's it going?",
    "what construction estimating software do you prefer? comparing options",
]

items = [{"id": i, "text": POSTS[i]} for i in range(len(POSTS))]
print(f"输入: {len(items)} 条 | 并发: {SCORE_CONCURRENCY}")

t0 = time.time()
scores = batch_score(items, PRODUCT, cfg)
dt = time.time() - t0

ok = len(scores)
print(f"打分完成: {ok}/{len(items)} 条 @ {dt:.1f}s")

if scores:
    by_score = sorted(scores.items(), key=lambda x: -x[1]["score"])
    print(f"\n均分: {sum(s['score'] for _, s in scores.items())/ok:.0f} | >=20: {sum(1 for _, s in scores.items() if s['score']>=20)}/{ok}")
    print("\nTop 5:")
    for i, s in by_score[:5]:
        print(f"  [{s['score']:3}] {items[i]['text'][:50]}")
    print("\n低分示例 (应为无关):")
    for i, s in by_score[-3:]:
        print(f"  [{s['score']:3}] {items[i]['text'][:50]}")

print(f"\n结论: 30 条并行打分 {dt:.1f}s (旧批打分 130-190s) → 提速 {130/max(dt,0.1):.0f}x")
