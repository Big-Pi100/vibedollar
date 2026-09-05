#!/usr/bin/env python3
"""A2 草稿器 email_drafter — draft 队列 (evidence/product/to) → v4.4 模板正文。

流程 (设计 P1-A2):
  ① 遍历 emails 表 status=draft 且 subject 空 (A1 产出待生成)
  ② LLM 按 v4.4 模板生成 (4T: 句1 证据开场+披露 → 证据2条 → 句2 身份+
     价值三用法 → 句3 相关 → 句4 软CTA+出口 + 署名/品牌行)
  ③ 校验: 语种 en (非 ASCII 比例) / 词数 50-125 / 证据锚定 (A6 — 证据
     帖来自 A1 抽验 — decision_log 记录)
  ④ 写回 emails (subject/body — status 保持 draft 待人工审批)

用法:
  python scripts/email_drafter.py [--id N] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
# VPS 防遮蔽 (2026-09-03 实测): scripts/inspect.py 遮蔽标准库 — A2 以
# `python scripts/email_drafter.py` 运行时 sys.path[0]=scripts → requests
# 惰性导入 typing→inspect → ImportError getattr_static。脚本目录移到
# 末尾 (同目录 marketing_db 仍可导入; 标准库先行不遮蔽 — objection_builder
# 同模式)。纯移除会让 `from marketing_db import` 失败 (实测)。
if _here in sys.path:
    sys.path.remove(_here)
    sys.path.append(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)


V4_4_PROMPT = """你是 B2B 敲门砖邮件写手。按 v4.4 模板生成一封英文邮件（收件人海外团队）。

模板结构（4T 四句 + 证据 + 署名）:
  1. Subject: ≤6 词——买家公开需求钩子
  2. 句1: 证据开场（不提"我"）——"{买家群体} are openly asking about {需求} on public Reddit threads——"（"public Reddit threads" 承担披露）
  3. 证据 2 条（可核验——无 URL）:
     - u/{author}, r/{subreddit} — "{post title}"
     - u/{author}, r/{subreddit} — "{post title}"
  4. 句2（身份交代 + 价值——介绍价值而非原理）:
     "We run vibedollar, a Reddit demand-discovery service. The leads it
      surfaces are real people describing the problem you solve — usable
      for customer interviews, finding first customers, and content."
  5. 句3: 相关性 1 句——这正是你们产品做的事
  6. 句4: 软 CTA + 低压力出口:
     "Want the recent threads from the last 30 days? Happy to send them
      over, no cost. Not relevant, just say so, no need to reply."
  7. 署名: Best,\\nhello@vibedollar.net\\nvibedollar | find the customers who are already looking for you

硬约束:
  - 全英文; 全文 50-125 词 (不含署名); Subject ≤6 词
  - 禁止: URL/链接、营销话术、AI 味措辞、重复句式、em dash (—) — 用逗号/句号代替
  - 句1 不提"我"; 披露只由 "public Reddit threads" 承担
  - 只输出邮件全文（含 Subject 行和正文——不要其他解释）"""

# D5-v2 (2026-09-03 用户定稿 — 文案对照组): 4T 骨架固定 — 受控风格变体 —
# 维度: 开场角度 (证据开场=默认 v4.4 / 痛点共鸣) × CTA (低压力出口=默认 /
# 具体邀约)。A2 按 creation_params d2_copy_weights (版本化) 加权轮换 →
# decision_log.copy_style 记档 → feedback_loop D5 按风格归因回复率 → 调权。
# (对照组 = 风格×产品矩阵 — 冷邮不重复触达 — 回复率差异归因到写法)
STYLES = {
    "evidence_low": "",  # 默认 = v4.4 原样 (证据开场 + 低压力出口)
    "evidence_call": """

风格变体 (evidence_call — 证据开场 + 具体邀约):
  - 4T 其余照旧 — 仅 句4 改为具体邀约替代软 CTA:
    "Want a quick walkthrough of the recent threads? Happy to grab 15
     minutes and show you the actual posts behind these — or if this
     isn't relevant, just say so and I won't write again."
  - 其余硬约束不变 (英文/50-125 词/无 URL/AI 味/em dash)""",
    "pain_low": """

风格变体 (pain_low — 痛点共鸣开场 + 低压力出口):
  - 句1 改为痛点共鸣开场 (提炼买家在证据帖里自己说过的话 — 不提我 —
    披露仍由 "public Reddit threads" 承担):
    "\"{买家群体} keep saying the same thing in public threads — {their
     own pain words from the evidence, condensed} —\""
  - 句4 保持默认低压力出口 — 其余 4T 照旧、硬约束不变""",
    "pain_call": """

风格变体 (pain_call — 痛点共鸣开场 + 具体邀约):
  - 句1 同 pain_low (痛点共鸣 — 证据帖原话提炼 — 不提我)
  - 句4 同 evidence_call (具体邀约替代软 CTA)
  - 其余 4T 照旧、硬约束不变""",
}


def _pick_style() -> str:
    """对照组风格分配: creation_params d2_copy_weights (JSON style→weight)
    加权随机 — 缺失/异常 → 全风格均权 (宁缺勿猜 — 不发偏)。"""
    weights = None
    try:
        import marketing_db
        c = marketing_db.connect()
        r = c.execute(
            "SELECT pvalue FROM creation_params WHERE pkey='d2_copy_weights'"
        ).fetchone()
        c.close()
        if r and r["pvalue"]:
            weights = json.loads(r["pvalue"] or "{}")
    except Exception:  # noqa: BLE001
        weights = None
    names = list(STYLES.keys())
    if not isinstance(weights, dict) or not weights:
        weights = {n: 1.0 for n in names}
    w = [max(float(weights.get(n, 0.0)), 0.01) for n in names]
    return random.choices(names, weights=w, k=1)[0]


def _get_deepseek_key() -> str:
    """DeepSeek key (env 或 .env) — 2026-09-05 (P3c key 归属分治):
    营销专用 key VIBEDOLLAR_MKT_DEEPSEEK_KEY 优先 (营销创作与产品默认 key
    隔离 — 成本独立归属); 未配置回退 DEEPSEEK_API_KEY (兼容)。"""
    def _read_env(name: str) -> str:
        v = os.getenv(name, "")
        if not v:
            env_path = os.path.join(ROOT, ".env")
            if os.path.exists(env_path):
                for line in open(env_path, encoding="utf-8"):
                    line = line.strip()
                    if line.startswith(name + "="):
                        v = line.split("=", 1)[1]
                        break
        return v
    key = _read_env("VIBEDOLLAR_MKT_DEEPSEEK_KEY") or _read_env("DEEPSEEK_API_KEY")
    if not key:
        sys.exit("ERROR: 无 DeepSeek key — A2 草稿必须 LLM (不降级; 建议配置 VIBEDOLLAR_MKT_DEEPSEEK_KEY)")
    return key


def _llm_generate_text(prompt: str, context: str, max_tokens: int = 4000) -> str:
    """DeepSeek 纯文本生成 (邮件是长文本 — call_llm 的 JSON 提取/raw 200 截断
    不适合 — 独立通道 — thinking disabled — 完整返回 content)。"""
    import requests
    key = _get_deepseek_key()
    try:
        from pipeline.config import Config
        model = Config(deepseek_key=key, prompt_dir=os.path.join(ROOT, "prompts")).llm_model
    except Exception:  # noqa: BLE001
        model = "deepseek-chat"
    r = requests.post(
        "https://api.deepseek.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": context[:20000]},
            ],
            "temperature": 0.7,
            "max_tokens": max_tokens,
            "thinking": {"type": "disabled"},
        },
        timeout=90,
    )
    if r.status_code >= 400:
        sys.exit(f"ERROR: DeepSeek HTTP {r.status_code}: {r.text[:160]} (不降级)")
    data = r.json()
    msg = data["choices"][0]["message"]
    text = msg.get("content") or msg.get("reasoning_content") or ""
    if not text:
        sys.exit("ERROR: A2 LLM 返回空 content — 不降级")
    return text


def _llm_draft(product: str, evidence: list[dict], dry_run: bool,
               style: str = "evidence_low") -> tuple[str, str]:
    """LLM 生成 → (subject, body)。style: D5-v2 对照组变体 (prompt 追加
    风格指令 — 默认 evidence_low = v4.4 原样)。"""
    if dry_run:
        return ("[dry-run] " + (evidence[0].get("title") or "")[:30], "[dry-run body]")
    prompt = V4_4_PROMPT + STYLES.get(style, STYLES.get("evidence_low", ""))
    text = _llm_generate_text(prompt, context := _build_context(product, evidence))
    # 解析 Subject (仅首行 — 防跨行) + 正文去 Subject 行
    m = re.search(r"Subject:\s*([^\n]+)", text)
    subject = m.group(1).strip()[:60] if m else (evidence[0].get("title") or "")[:40]
    body = re.sub(r"^Subject:[^\n]*\n+", "", text)
    return subject, body


def _build_context(product: str, evidence: list[dict]) -> str:
    ev_lines = "\n".join(
        f"- u/{e.get('author','').lstrip('u/')}, r/{e.get('subreddit','')} — \"{e.get('title','')}\""
        for e in evidence)
    return f"产品: {product}\n\n证据帖:\n{ev_lines}\n\n请生成邮件:"


def _validate(subject: str, body: str, product: str) -> list[str]:
    """生成后校验 (语种/词数/A6 证据锚定)。返回问题列表 (空=通过)。"""
    issues = []
    # 语种: 非 ASCII 比例 (全英文约束)
    ascii_chars = sum(1 for c in body if ord(c) < 128)
    non_ascii_ratio = 1 - ascii_chars / max(len(body), 1)
    if non_ascii_ratio > 0.02:
        issues.append(f"语种: 非英文内容比例 {non_ascii_ratio:.1%} (>2%)")
    # 词数 (正文 — 不含署名)
    core = body.split("Best,")[0]
    words = [w for w in re.split(r"\s+", core) if w.strip()]
    if not (50 <= len(words) <= 125):
        issues.append(f"词数 {len(words)} (需 50-125)")
    # Subject ≤6 词
    if len(subject.split()) > 6:
        issues.append(f"Subject {len(subject.split())} 词 (>6)")
    # A6 证据锚定: 正文应含证据帖的版块/标题线索 (LLM 不得编造证据)
    if "reddit" not in body.lower() and "public Reddit" not in body:
        issues.append("A6 锚定: 正文缺少 'Reddit' 披露线索 (句1)")
    # humanizer (2026-09-01 review 补 — 设计 A2 质量闸① — 邮件是敏感触达
    # 收件人海外团队 — 与 B2 _humanizer_check 同标准 — em dash 清零/AI tell)
    em = body.count("—")
    if em > 0:
        issues.append(f"humanizer: em dash {em} 个 (应为 0)")
    for pat in ("In conclusion", "Furthermore", "Moreover", "In today's",
                "delve", "testament", "game-changer"):
        if pat in body:
            issues.append(f"humanizer: AI 措辞 '{pat}'")
    return issues


def main():
    ap = argparse.ArgumentParser(description="A2 草稿器 — v4.4 模板生成邮件正文")
    ap.add_argument("--id", type=int, default=0, help="只生成指定 email id (0=全部待生成)")
    ap.add_argument("--dry-run", action="store_true", help="不写库 (调试)")
    args = ap.parse_args()

    from marketing_db import (list_emails, get_email, update_email_content,
                              insert_decision)

    drafts = list_emails("draft")
    todo = [e for e in drafts if not e["subject"]]
    if args.id:
        todo = [e for e in todo if e["id"] == args.id]
    if not todo:
        print("无待生成草稿 (A1 产出或已生成) ✓")
        return

    print(f"待生成 {len(todo)} 封:")
    done = 0
    for e in todo:
        try:
            evidence = json.loads(e["evidence"] or "[]")
        except Exception:  # noqa: BLE001
            evidence = []
        print(f"--- #{e['id']} {e['product'][:40]} → {e['to_addr']} (证据 {len(evidence)} 条)")
        if not evidence:
            print("  ⚠️ 无证据 — 跳过 (A6 锚定前置)")
            continue
        # D5-v2: 对照组风格分配 (加权轮换 — decision_log 记 style 归因)
        style = _pick_style()
        subject, body = _llm_draft(e["product"], evidence, args.dry_run,
                                   style=style)
        issues = _validate(subject, body, e["product"])
        if issues:
            print(f"  ⚠️ 校验: {'; '.join(issues)}")
        if args.dry_run:
            print(f"  [dry-run] Subject: {subject[:60]}")
            done += 1
            continue
        update_email_content(e["id"], subject, body,
                             decision_log={"drafter": "email_drafter",
                                           "copy_style": style,
                                           "issues": issues,
                                           "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
        insert_decision("邮件草稿", str(e["id"]), "v4.4", "ok" if not issues else "warn",
                        f"subject={subject[:50]} style={style}"
                        + (f" issues={len(issues)}" if issues else ""))
        print(f"  ✅ #{e['id']} 已生成 (style={style} 校验问题 {len(issues)})")
        done += 1
    print(f"\n生成 {done} 封" + (" (dry-run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
