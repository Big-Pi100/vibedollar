#!/usr/bin/env python3
"""A3 选题器 content_planner — pipeline_leads → 内容选题 (articles 表 draft)。

流程 (设计 P2-A3; 2026-09-02 阶段3 数据源切换 — 用户定调):
  ① 数据源 = pipeline_leads (营销管线正式表 — lead_judge_sync 每日领取+
     服务端判真落库 — 不再直接 MCP claim)
  ② 高分帖 (score≥90 — 需求证据 — 热度基因) + kw (词表词 — 需求语言)
  ③ A3b 治理 (2026-09-03 rereview 收口 — 用户定稿 追加证据+回 draft):
     - 产品 slug 查 site/blog/ + articles 行 — 已有文 → 滚动更新候选 (不新建)
     - 新证据 (score≥90 不在文章 evidence) ≥5 → 追加 evidence/kw + 回 draft
       + body 清空 (B2 重生成 → 审批闸 → 重发布 — SEO 新鲜度+内容深化)
     - 不足 5 → 不触发 (A3B_MIN_NEW); 每轮 A3B_BUDGET 上限
  ④ D3 内容表现接线 (R-17 2026-09-03 — 用户定稿: blog_perf → 刷新优先级):
     nginx access.log 每文章 24h 被爬数 (bot) → 滚动更新排序 — 表现好先刷
  ⑤ LLM 生成标题 (六-f 需求文风格 — 文本通道 _llm_generate_text)
  ⑥ 写 articles 表 (status=draft — evidence/kw/decision — 正文由 B2 生成)

用法:
  python scripts/content_planner.py [--dry-run] [--sub N] [--min-evidence N]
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

# A3b 滚动更新 (2026-09-03 rereview 收口 — 设计文档 A3b 规则:
# 需求文同产品不新建 — 新证据帖 ≥5 → 数据滚动更新 — SEO 新鲜度+内容深化)
A3B_MIN_NEW = 5        # 同产品新证据 (score≥90 不在文章 evidence) ≥5 触发
A3B_BUDGET = 2         # 每轮滚动更新篇数上限 (B2 重生成 token 预算)
A3B_EV_CAP = 20        # 文章 evidence 上限 (追加后截断 — 防无限膨胀)
# D3 (R-17 2026-09-03): blog_perf (每文章 24h 被爬次数) → 滚动刷新优先级 —
# 被爬多 (表现好) 的文章同产品先刷 (用户定稿: blog_perf → A3b 优先级)
D3_BOTS = ("Googlebot", "GPTBot", "ClaudeBot", "PerplexityBot", "Bingbot")
D3_NGINX_LOG = "/var/log/nginx/access.log"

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


def _existing_article(product: str) -> dict | None:
    """产品 → articles 行 (draft/published — decision.product 匹配 — A3b 滚动
    更新目标)。无行 (仅旧目录或未登记) → None。"""
    base = (product.split("(")[0] or product).strip()
    try:
        from marketing_db import connect
        conn = connect()
        rows = conn.execute(
            "SELECT * FROM articles WHERE status IN ('draft','published')"
        ).fetchall()
        conn.close()
        for r in rows:
            try:
                dl = json.loads(r["decision"] or "{}")
            except Exception:  # noqa: BLE001
                continue
            if (dl.get("product") or "").strip().lower() == base.lower():
                return dict(r)
    except Exception:  # noqa: BLE001 — db 不可达 → None (走新建/跳过)
        pass
    return None


def _slug_of_title(title: str) -> str:
    """文章标题 → site/blog slug (与 content_publisher 同构 — D3 匹配用)。"""
    return re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")


def _blog_crawl_24h(slug: str) -> int:
    """D3 (R-17): 单文章被爬次数 (nginx access.log — /blog/{slug}/ + bot —
    ops_check 同口径: logrotate 日切 → 文件≈24h)。失败返回 0 (不阻断)。"""
    if not slug or len(slug) < 5:
        return 0
    try:
        if not os.path.exists(D3_NGINX_LOG):
            return 0
        n = 0
        with open(D3_NGINX_LOG, errors="ignore") as f:
            for line in f:
                if f"/blog/{slug}/" not in line:
                    continue
                if any(b in line for b in D3_BOTS):
                    n += 1
        return n
    except Exception:  # noqa: BLE001
        return 0


def _rolling_update(sub_id: int, product: str, rows_sub: list,
                    art: dict, dry_run: bool) -> tuple[str, str]:
    """A3b (2026-09-03): 同产品已发文 → 新证据 ≥5 触发数据滚动更新 —
    追加 evidence/kw + 回 draft + body 清空 (B2 重生成→审批闸→重发布 —
    设计 A3b 规则: SEO 新鲜度 + 内容深化 — 同产品不新建第二篇)。
    返回 (状态, 说明)。"""
    # 2026-09-03 实测修: rows_sub 是 sqlite3.Row (非 dict — 无 .get) —
    # 转 dict 列表 (与新建路径 [dict(r)] 同口径)
    rows_sub = [dict(r) for r in rows_sub]
    try:
        old_ev = json.loads(art.get("evidence") or "[]")
    except Exception:  # noqa: BLE001
        old_ev = []
    old_ids = {str(e.get("post_id") or "") for e in old_ev if e.get("post_id")}
    new_ev: list[dict] = []
    seen: set[str] = set()
    for p in rows_sub:
        pid = str(p.get("post_id") or "")
        if not pid or pid in old_ids or pid in seen:
            continue
        if _score_int(p.get("score")) < 90:
            continue
        seen.add(pid)
        new_ev.append({
            "author": f"u/{str(p.get('author', '')).lstrip('u/')}",
            "subreddit": p.get("subreddit") or "",
            "title": (p.get("title") or "")[:150],
            "post_id": pid, "score": _score_int(p.get("score")),
        })
    if len(new_ev) < A3B_MIN_NEW:
        return "skipped", f"新证据 {len(new_ev)} < {A3B_MIN_NEW} 不触发"
    merged = (list(old_ev) + new_ev)[:A3B_EV_CAP]
    try:
        old_kw = json.loads(art.get("keywords") or "[]")
    except Exception:  # noqa: BLE001
        old_kw = []
    kw_new: list[str] = []
    for p in rows_sub:
        k = p.get("kw") or ""
        if isinstance(k, str) and k:
            kw_new.append(k)
    merged_kw = list(dict.fromkeys(list(old_kw) + kw_new))[:12]
    try:
        dl = json.loads(art.get("decision") or "{}")
    except Exception:  # noqa: BLE001
        dl = {}
    rc = int(dl.get("roll_count") or 0) + 1
    dl.update({"source": "content_planner", "sub_id": sub_id,
               "product": product, "rolling": True,
               "rolled_at": time.strftime("%Y-%m-%d %H:%M:%S"),
               "n_new": len(new_ev), "roll_count": rc})
    if dry_run:
        return "updated(dry)", (f"滚动 #{art['id']} 追加 {len(new_ev)} "
                                f"证据 (共 {len(merged)})")
    from marketing_db import connect
    conn = connect()
    conn.execute(
        "UPDATE articles SET evidence=?, keywords=?, status='draft', body='', "
        "decision=?, updated_at=? WHERE id=?",
        (json.dumps(merged, ensure_ascii=False),
         json.dumps(merged_kw, ensure_ascii=False),
         json.dumps(dl, ensure_ascii=False),
         time.strftime("%Y-%m-%d %H:%M:%S"), int(art["id"])))
    conn.commit()
    conn.close()
    from marketing_db import insert_decision
    insert_decision("内容滚动更新", str(art["id"]), "content_planner", "ok",
                    f"追加 {len(new_ev)} 证据 (共 {len(merged)}) → 回 draft 重生成")
    return "updated", f"#{art['id']} 追加 {len(new_ev)} 证据 → 回 draft 重生成"


def main():
    ap = argparse.ArgumentParser(description="A3 选题器 — pipeline_leads → articles draft")
    ap.add_argument("--dry-run", action="store_true", help="不写库 (调试)")
    ap.add_argument("--sub", type=int, default=0, help="只处理指定 sub_id")
    # 2026-09-01 用户定调: 证据门槛 — 判真相关候选 ≥N 条才选题 (不足跳过)
    ap.add_argument("--min-evidence", type=int, default=0,
                    help="近 7 天判真相关 (pipeline_leads relevant) 阈值 — 不足跳过 (默认 0=不检查)")
    args = ap.parse_args()

    from marketing_db import connect as _mk_conn
    from marketing_db import insert_decision

    # 证据门槛检查 (2026-09-02 阶段3: 数据源切 pipeline_leads — cold 轨
    # status=new 已评候选计数 — 不足跳过 (新文章素材不足不硬凑))
    # P3 卫生 (2026-09-03): 原 SQL 无 7 天窗口 — 全史 relevant 恒过阈值 —
    # 门槛空转 (rereview observation) — 加近 7 天窗口
    if args.min_evidence > 0:
        _mk_g = _mk_conn()
        try:
            _cut7 = time.strftime(
                "%Y-%m-%d %H:%M:%S",
                time.localtime(time.time() - 7 * 86400))
            _recent = _mk_g.execute(
                "SELECT COUNT(*) FROM pipeline_leads WHERE track='cold' "
                "AND verdict='relevant' AND created_at >= ?",
                (_cut7,)).fetchone()[0]
        finally:
            _mk_g.close()
        if _recent < args.min_evidence:
            print(f"⏭️ 证据不足: cold 轨近 7 天相关候选 {_recent} 条 < 阈值 "
                  f"{args.min_evidence} — 跳过新文章选题 (素材不足不硬凑)")
            return

    # 2026-09-02 阶段3 (用户定调): A3 数据源 = pipeline_leads (lead_judge_sync
    # 每日领取+服务端判真落库) — 不再直接 MCP claim。A3 为内容选题 (SEO 需求
    # 文 — 一产品一篇 — _blog_exists 防重) — 只读证据帖不标记状态 (与 A1
    # 邮件轨消费语义不同 — 内容文与敲门砖可共享证据)。
    mk = _mk_conn()
    try:
        if args.sub:
            # R-7: --sub 调试也按 cold (A3 新建语义一致)
            rows = mk.execute(
                "SELECT * FROM pipeline_leads WHERE sub_id=? AND track='cold' "
                "AND verdict='relevant' "
                "ORDER BY score DESC, id DESC LIMIT 30",
                (args.sub,)).fetchall()
        else:
            # R-7 (2026-09-02 rereview): 新建选题只查 cold — 原含 hot — hot
            # 轨证据 (标题产品订阅) _blog_exists 判不存在 → 新建重复文 →
            # 发布再注册订阅 → 自增殖。架构语义: 新建 = cold 素材; hot 只
            # 应走 A3b 更新 (滚动更新已发布文章 — 未实现 — 见 rereview)
            rows = mk.execute(
                "SELECT * FROM pipeline_leads WHERE track='cold' "
                "AND verdict='relevant' ORDER BY sub_id, score DESC, id DESC "
                "LIMIT 2000").fetchall()
    finally:
        mk.close()
    from collections import OrderedDict
    by_sub = OrderedDict()
    for r in rows:
        by_sub.setdefault(int(r["sub_id"]), []).append(r)
    if not by_sub:
        print("pipeline_leads 无 relevant 候选 — 先跑 lead_judge_sync 落库")
        print(f"\nA3: 新选题 0" + (" (dry-run)" if args.dry_run else ""))
        return

    made = 0
    rolled = 0
    skip_existing = 0
    # ── 分桶: 已发文 (A3b 滚动候选) vs 无文 (新建候选) ──
    rolling_cands: list = []   # (crawl, sub_id, rows_sub, product, article)
    new_cands: list = []       # (sub_id, rows_sub, product)
    no_row_skip = 0
    for sub_id, rows_sub in by_sub.items():
        product = str(rows_sub[0]["product"] or "") or ""
        art = _existing_article(product)
        if art:
            # D3 (R-17): 已发文表现 (被爬数) → 滚动刷新优先级
            crawl = _blog_crawl_24h(_slug_of_title(str(art.get("title") or "")))
            rolling_cands.append((crawl, sub_id, rows_sub, product, art))
        elif _blog_exists(product):
            no_row_skip += 1  # 已有文章但无 articles 行 — 不可滚动不新建
        else:
            new_cands.append((sub_id, rows_sub, product))
    # ── Phase 1 (A3b + D3): 滚动更新 — 表现好先刷 (A3B_BUDGET 限预算) ──
    for crawl, sub_id, rows_sub, product, art in sorted(
            rolling_cands, key=lambda x: -x[0]):
        if rolled >= A3B_BUDGET:
            skip_existing += 1
            continue
        print(f"=== sub {sub_id} 滚动候选 — {product[:40]} "
              f"(文章 #{art['id']} 24h被爬 {crawl})")
        st, note = _rolling_update(sub_id, product, rows_sub, art,
                                   args.dry_run)
        print(f"  {'🔁' if st.startswith('updated') else '⏭️'} {note}")
        if st.startswith("updated"):
            rolled += 1
        else:
            skip_existing += 1
    # ── Phase 2: 新建 (无已有文 — 原逻辑不变) ──
    for sub_id, rows_sub, product in new_cands:
        print(f"=== sub {sub_id} 候选 {len(rows_sub)} — {product[:40]}")
        # 高分帖 (score≥90 — 需求证据 — 热度基因) — 无高分取前 5
        leads = [dict(r) for r in rows_sub]
        hot = [p for p in leads if _score_int(p.get("score")) >= 90] or leads[:5]
        if not hot:
            continue
        ev_list = []
        for p in hot[:5]:
            pid = str(p.get("post_id") or "")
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
            k = p.get("kw") or ""
            if isinstance(k, str) and k:
                kws.append(k)
        kws = list(dict.fromkeys(x for x in kws if x))[:8]
        # 词效过滤 (2026-09-01 — 应用侧数据驱动): 低相关率词剔除
        try:
            from kw_effect import filter_kws as _kf
            kws, _drop = _kf(kws)
            if _drop:
                print(f"  ⓪ 词效过滤: 剔除 {_drop} 词 (相关率 <30%)")
        except Exception:  # noqa: BLE001 — 词效过滤失败不阻断
            pass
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
    print(f"\nA3: 新选题 {made} | A3b 滚动更新 {rolled} | 跳过/无触发 "
          f"{skip_existing}" + (f" | 已有文无行 {no_row_skip}" if no_row_skip else "")
          + (" (dry-run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
