#!/usr/bin/env python3
"""A3 选题器 content_planner — 订阅候选 → 内容选题 (articles 表 draft)。

流程 (设计 P2-A3):
  ① 遍历 mkt_01~10 active 订阅 → claim_leads (评分后相关候选)
  ② 高分帖 (score≥90 — 需求证据 — 热度基因) + kw (词表词 — 需求语言)
  ③ A3b 治理: 产品 slug 查 site/blog/ — 已有需求文 → 更新标注 (不新建);
     新产品 → 新建选题 (需求文一产品一篇)
  ④ LLM 生成标题 (六-f 需求文风格 — 文本通道 _llm_generate_text)
  ⑤ 写 articles 表 (status=draft — evidence/kw/decision — 正文由 B2 生成)

用法:
  python scripts/content_planner.py [--dry-run] [--sub N]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
# VPS 防遮蔽 (scripts/inspect.py — 标准库优先)
if _here in sys.path:
    sys.path.remove(_here)
    sys.path.append(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

MKT_KEYS = [f"vibedollar_mkt_{i:02d}_" + "m" * 24 for i in range(1, 11)]
BLOG_DIR = os.path.join(ROOT, "site", "blog")

TITLE_PROMPT = """你是内容选题器。为【产品垂直需求文】生成标题——"《X 在 Reddit 上被需要》"
风格的 SEO 长尾文章 (六-f: 真实需求信号 + 热度二次创作)。

规则:
  - 英文标题 (站点面向海外)
  - 含产品领域 + 需求主题 (SEO 长尾命中)
  - ≤12 词 — 有信息量不标题党
  - 只输出标题文本 — 不要其他

输入: 产品描述 + 需求证据帖标题 (真实 Reddit 需求)"""


def _gen_title(product: str, evidence_titles: list[str], kws: list[str],
               dry_run: bool) -> str:
    if dry_run:
        return f"[dry-run] {product.split('(')[0].strip()[:30]} Reddit demand"
    from email_drafter import _llm_generate_text, _get_deepseek_key
    _get_deepseek_key()
    ctx = (f"产品: {product}\n\n需求证据帖 (真实 Reddit 帖):\n"
           + "\n".join(f"- {t[:120]}" for t in evidence_titles[:5])
           + f"\n词表词 (需求语言 — 标题尽量含): {', '.join(kws[:8]) or '—'}"
           + "\n\n请生成标题:")
    text = _llm_generate_text(TITLE_PROMPT, ctx, max_tokens=120)
    title = text.strip().strip('"').strip("'").split("\n")[0][:120]
    return title


def _score_int(v) -> int:
    """score 防御解析 (lead 字段可能是 str/float/None — 不崩溃 — review)。"""
    m = re.search(r"\d+", str(v or ""))
    return int(m.group()) if m else 0


def _blog_exists(product: str) -> bool:
    """A3b 治理: 产品 → 是否已有需求文 (一产品一篇 — 不重复)。
    2026-08-31 review: 目录查重只匹配旧命名 ({slug}-reddit-demand) — B2 自动
    生成 slug 是标题 slug (无产品名) → 需补 articles 表 decision.product 查重。"""
    base = (product.split("(")[0] or product).strip()
    slug = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")
    if not slug:
        return False
    # ① 目录查重 (旧命名 {slug}-reddit-demand / 含 slug)
    if os.path.isdir(BLOG_DIR):
        for d in os.listdir(BLOG_DIR):
            if d.startswith(f"{slug}-") and ("demand" in d or slug in d):
                return True
    # ② articles 表查重 (B2 自动产物 — decision JSON 存 product — 标题 slug 目录)
    try:
        from marketing_db import connect
        conn = connect()
        rows = conn.execute(
            "SELECT decision FROM articles WHERE status IN ('draft','published')"
        ).fetchall()
        conn.close()
        for r in rows:
            try:
                dl = json.loads(r["decision"] or "{}")
            except Exception:  # noqa: BLE001
                continue
            if (dl.get("product") or "").strip().lower() == base.lower():
                return True
    except Exception:  # noqa: BLE001 — db 不可达时退回目录查重
        pass
    return False


def main():
    ap = argparse.ArgumentParser(description="A3 选题器 — 候选→选题→articles draft")
    ap.add_argument("--dry-run", action="store_true", help="不写库 (调试)")
    ap.add_argument("--sub", type=int, default=0, help="只处理指定 sub_id")
    # 2026-09-01 用户定调: 证据门槛 — 判真相关候选 ≥N 条才选题 (不足跳过)
    ap.add_argument("--min-evidence", type=int, default=0,
                    help="近 7 天判真相关 (scoring_feedback relevant) 阈值 — 不足跳过 (默认 0=不检查)")
    args = ap.parse_args()

    # 证据门槛检查 (2026-09-01 修正2 — 用户指正: A3 是新内容创作器):
    # A3 新文章创作素材 = 【cold 订阅候选】(mkt_01~08 各订阅需求信号 —
    # lead_pool new) — hot (mkt_09~10) 是已发布文章的 A3b 更新专用 —
    # 不拦新创作 — cold 候选 < 阈值 → 跳过 (新文章素材不足不硬凑)
    if args.min_evidence > 0:
        _recent = 0
        try:
            os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
            import sys as _sys2
            _sys2.path.insert(0, "/opt/vibedollar")
            from vibedollar_v2.pipeline.db import db_conn as _db
            _pg = _db()
            _recent = _pg.execute(
                "SELECT COUNT(*) FROM lead_pool lp JOIN product_subs ps "
                "ON lp.sub_id = ps.id WHERE lp.status='new' AND "
                "(ps.api_key LIKE 'vibedollar_mkt_01%' OR ps.api_key LIKE "
                "'vibedollar_mkt_02%' OR ps.api_key LIKE 'vibedollar_mkt_03%' "
                "OR ps.api_key LIKE 'vibedollar_mkt_04%' OR ps.api_key LIKE "
                "'vibedollar_mkt_05%' OR ps.api_key LIKE 'vibedollar_mkt_06%' "
                "OR ps.api_key LIKE 'vibedollar_mkt_07%' OR ps.api_key LIKE "
                "'vibedollar_mkt_08%')").fetchone()[0]
            _pg.close()
        except Exception:  # noqa: BLE001
            pass
        if _recent < args.min_evidence:
            print(f"⏭️ 证据不足: cold 轨候选 {_recent} 条 < 阈值 "
                  f"{args.min_evidence} — 跳过新文章选题 (素材不足不硬凑)")
            return

    from case_sources.material.collector import MaterialCollector
    from marketing_db import insert_decision

    mc = MaterialCollector(api_keys=MKT_KEYS)
    made = 0
    skip_existing = 0
    for key in MKT_KEYS:
        try:
            subs = mc.list_subscriptions(key)
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ {key[:18]}... 订阅列表失败: {str(e)[:50]}")
            continue
        for s in subs:
            if s.get("status") != "active":
                continue
            sub_id = s.get("id")
            if args.sub and sub_id != args.sub:
                continue
            product = s.get("product", "")
            print(f"=== sub {sub_id} ({key[:14]}...) {product[:40]}")
            # A3b 治理: 已有需求文 → 更新标注 (不新建)
            if _blog_exists(product):
                print(f"  ⏭️ site/blog 已有该产品需求文 — 不新建 (A3b 一产品一篇)")
                skip_existing += 1
                continue
            try:
                r = mc.claim_leads(sub_id, limit=15, key=key, include_pending=True)
            except Exception as e:  # noqa: BLE001
                print(f"  ⚠️ 领候选失败: {str(e)[:60]}")
                continue
            posts = (r.get("posts") if isinstance(r, dict) else None) or []
            pending = (r.get("pending") if isinstance(r, dict) else []) or []
            leads = posts + pending
            if not leads:
                print("  候选 0 — 跳过")
                continue
            # 评分回传闭合 (2026-09-02 系统审查 1.2 修复 — 同 A1): claim 后
            # 必须 submit_score 闭合 — 否则 sent 堆积 → 服务端批次闸锁定 →
            # 下轮领 0 (审查实证: A3 claim 后从不回传 = 同 A1 断点)
            if not args.dry_run:
                _scores = [{
                    "id": p.get("id") or p.get("post_id"),
                    "verdict": "relevant",
                    "score": _score_int(p.get("score")),
                    "reason": "A3 内容选题确认 (状态闭合 — 防 sent 堆积)",
                } for p in leads if (p.get("id") or p.get("post_id"))]
                if _scores:
                    try:
                        mc.submit_score(_scores, key=key)
                        print(f"  评分回传 {len(_scores)} 条 (relevant 闭合)")
                    except Exception as e:  # noqa: BLE001
                        print(f"  ⚠️ 评分回传失败: {str(e)[:50]}")
            # 高分帖 (score≥90 — 需求证据 — 热度基因) — 无 score 字段时取全部
            hot = [p for p in leads if _score_int(p.get("score")) >= 90] or leads[:5]
            if not hot:
                continue
            ev_list = []
            for p in hot[:5]:
                # post_id 必须从 url 提取 (Reddit 真实 post id — lead.id 是内部 id —
                # 抽验 posts/ids 需要 t3_ 真实 id — 2026-08-31 修复)
                pid = ""
                url = p.get("url") or ""
                m = re.search(r"/comments/([a-z0-9]+)", url)
                if m:
                    pid = m.group(1)
                if not pid:
                    continue  # 无真实 post_id — 无法抽验 — 不入选 (宁缺勿猜)
                ev_list.append({
                    "author": f"u/{p.get('author','').lstrip('u/')}",
                    "subreddit": p.get("subreddit") or "",
                    "title": (p.get("title") or "")[:150],
                    "post_id": pid,
                    "score": _score_int(p.get("score")),
                })
            if not ev_list:
                print("  无可用证据 (缺真实 post_id) — 跳过")
                continue
            ev_titles = [e["title"] for e in ev_list]
            # 词表词 (lead 自带 kw — 需求语言)
            kws = []
            for p in leads:
                k = p.get("kw") or p.get("keywords")
                if isinstance(k, list):
                    kws.extend(str(x) for x in k)
                elif isinstance(k, str) and k:
                    kws.append(k)
            kws = list(dict.fromkeys(kws))[:8]
            # 词效过滤 (2026-09-01 — 应用侧数据驱动): 低相关率词剔除
            from kw_effect import filter_kws as _kf
            kws, _drop = _kf(kws)
            if _drop:
                print(f"  ⓪ 词效过滤: 剔除 {_drop} 词 (相关率 <30%)")
            title = _gen_title(product, ev_titles, kws, args.dry_run)
            if args.dry_run:
                print(f"  [dry-run] 选题: {title}")
                made += 1
                continue
            from marketing_db import connect
            conn = connect()
            cur = conn.execute(
                "INSERT INTO articles (title, evidence, keywords, status, decision, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (title, json.dumps(ev_list, ensure_ascii=False),
                 json.dumps(kws, ensure_ascii=False), "draft",
                 json.dumps({"source": "content_planner", "sub_id": sub_id,
                             "product": product}, ensure_ascii=False),
                 time.strftime("%Y-%m-%d %H:%M:%S"),
                 time.strftime("%Y-%m-%d %H:%M:%S")))
            conn.commit()
            aid = int(cur.lastrowid)
            conn.close()
            insert_decision("内容选题", str(aid), "content_planner", "ok",
                            f"sub={sub_id} 证据 {len(ev_list)} 条 词表 {len(kws)}")
            print(f"  ✅ 选题 #{aid}: {title}")
            made += 1
    print(f"\nA3: 新选题 {made} / 已有跳过 {skip_existing}" + (" (dry-run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
