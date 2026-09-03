#!/usr/bin/env python3
"""objection_kb_builder — 销售障碍客服知识库构建器 (P4 内部话术库)。

流程 (docs/marketing/objection-kb-design-20260831.md 架构节):
  入料 4 端:
    ① Arctic Shift posts/search — 障碍词命中 (banned/deleted/price/
       expensive/refund/limit/cannot/blocked/no api/steep/overpriced...)
       + 定向 subreddit (SaaS/indiehackers/Entrepreneur/marketing...)
    ② comments/tree — 每候选帖评论 (社区解决方案)
    ③ inbound_mail (PG — fetch_inbound 捕获) — LLM 判障碍 → source=inbound
    ④ (预留) comp_01/sub278 词表 — 后续接入
  LLM 提炼: 判障碍 + 分类 (7 类) + 提炼 {障碍, 社区共识方案, 证据 URL}
  落表: objection_kb (objection_hash 去重 — source 标记)

红线: 独立 Arctic Shift 采集 (不消费主程序候选池/不直连主库业务表 —
inbound_mail 是营销自有数据 — followup_sender 同源)。接口漂移明确报错不降级。

用法 (VPS cron 周跑):
  python objection_kb_builder.py [--limit N] [--subr SUB,RED] [--dry-run]
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
# 防遮蔽 (VPS 已知坑 — scripts/inspect.py 遮蔽标准库)
if _HERE in sys.path:
    sys.path.remove(_HERE)
    sys.path.append(_HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

OBSTACLE_WORDS = (
    "banned,deleted,price,expensive,refund,limit,cannot,blocked,"
    "no api,steep,overpriced,stopped working,broke,support,"
    "unsubscribed,canceled,cancelled,restricted,suspended"
).split(",")

DEFAULT_SUBREDDITS = ("SaaS", "indiehackers", "Entrepreneur", "marketing",
                      "smallbusiness", "startups", "sales")

CATEGORIES = ("封号", "联系障碍", "定价", "功能", "信任", "迁移", "数据")

JUDGE_PROMPT = """你是销售障碍判定器。判断以下 Reddit 帖子/回复是否包含对某类
工具或做法的【真实抱怨/疑虑/阻碍】（如被 ban、联系不到人、定价贵、功能缺失、
数据问题、迁移困难等）。
输出 JSON: {"objection": true|false, "category": "封号|联系障碍|定价|功能|
信任|迁移|数据", "reason": "一句话"}" — objection/reason 一律输出英文 (社区
讨论是英文 — 防跨语言匹配失效 — 2026-08-31 实测教训)"""

DRAFT_PROMPT = """你是客服知识库提炼器。从 Reddit 帖子及评论中提炼【销售障碍 + 社区解决方案】。

输入: 帖子标题/正文 + 评论列表
输出 JSON:
{"objection": "障碍一句话 (社区原话提炼)", "solution": "社区共识解决方案
(有可行方案则提炼——无则空字符串)", "evidence_urls": ["证据帖 URL"],
"category": "封号|联系障碍|定价|功能|信任|迁移|数据"}
要求: objection 用社区原话风格 (不加工成营销话术) — solution 用社区实际
讨论的方案 (不编造) — 无方案就空 — objection/solution 一律输出英文
(2026-08-31 实测: 中文提炼致客服匹配跨语言失效 — 强制英文)"""

VALIDATE_PROMPT = """你是销售障碍知识库质检员。判断【方案】是否真正回应了【障碍】——
即方案针对的是同一条问题且给出可操作做法。

障碍: {objection}
方案: {solution}

判定: 方案直接回应障碍 → true; 方案跑题/答非所问/与障碍讨论的不是同一问题
→ false (如障碍是"预约被乱塞", 方案却讲"招聘销售" — 即 false)。
只输出 JSON: {{"relevant": true|false}}"""


def _llm_json(prompt: str, ctx: str, max_tokens: int = 400) -> dict:
    from email_drafter import _llm_generate_text
    text = _llm_generate_text(prompt, ctx, max_tokens=max_tokens)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        sys.exit(f"ERROR: LLM 未返回 JSON: {text[:120]} (不降级)")
    return json.loads(m.group())


def _solution_relevant(obj: str, sol: str) -> bool:
    """方案相关性质量门 (2026-09-03 — 用户指正: 方案与障碍牛头不对马嘴):
    LLM 判定方案是否直接回应障碍 — 跑题/答非所问 → False (方案留空待补,
    宁缺勿猜 — 不把跑题建议当方案入库)。失败时保守保留原方案 (不误删)。"""
    if not sol:
        return False
    try:
        from email_drafter import _llm_generate_text
        text = _llm_generate_text(
            VALIDATE_PROMPT.format(objection=obj[:500], solution=sol[:1000]),
            "", max_tokens=60)
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return True  # 无 JSON — 保守保留
        return bool(json.loads(m.group()).get("relevant", True))
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ 方案校验失败: {str(e)[:60]} — 保留原方案")
        return True


_RATE_FAILS = 0          # 连续限流计数 (全局限流熔断 — 2026-08-31)
_RATE_MAX = 5            # 连续 5 次 422/429 → 熔断 (暂停 120s 后继续)
_RATE_BREAK = 120


def _as_get(path: str, params: dict, retries: int = 3) -> dict | None:
    """Arctic Shift 请求 — 422/429 退避重试 + 全局限流熔断 (2026-08-31)。

    晚间高峰 Arctic Shift 422 密集 — 原 15/20/25s×3 次×多词多 sub 累积
    死等 (30min+ 空转 — exit 124)。优化:
      ① 连续限流计数 — 连续 5 次 422/429 → 熔断暂停 120s (给限流恢复窗口)
      ② 熔断恢复后仍限流 → 返回 None 跳过 (不无限重试 — 批量继续)
    结构性错误 (其他 4xx/5xx) 同样 None — 计 skipped。"""
    global _RATE_FAILS
    import requests
    H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 Chrome/126.0 Safari/537.36"}
    url = f"https://arctic-shift.photon-reddit.com/api/{path}"
    for i in range(retries):
        try:
            r = requests.get(url, headers=H, timeout=20, params=params)
            if r.status_code == 200:
                _RATE_FAILS = 0  # 成功 — 重置熔断计数
                return r.json()
            if r.status_code in (422, 429):
                _RATE_FAILS += 1
                if _RATE_FAILS >= _RATE_MAX:
                    print(f"  🔥 连续限流 {_RATE_FAILS} 次 — 熔断暂停 {_RATE_BREAK}s")
                    time.sleep(_RATE_BREAK)
                    _RATE_FAILS = 0  # 熔断后重置 — 给恢复窗口
                    continue  # 熔断后重试本次
                if i < retries - 1:
                    time.sleep(5 * (i + 1) + 5)  # 10s/15s/20s (比原稍快)
                    continue
            print(f"  ⚠️ Arctic Shift {path} HTTP {r.status_code} — 跳过")
            return None
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ Arctic Shift {path} 请求异常: {str(e)[:50]} — 跳过")
            return None
    print(f"  ⚠️ Arctic Shift {path} 重试耗尽 — 跳过")
    return None


def _search_posts(subreddits, days=90, limit=30) -> list[dict]:
    """Arctic Shift posts/search — 障碍词命中 + 定向 sub。"""
    out = []
    import datetime
    after = (datetime.datetime.utcnow()
             - datetime.timedelta(days=days)).strftime("%Y-%m-%d")
    for sub in subreddits:
        for w in OBSTACLE_WORDS[:6]:  # 每 sub 前 6 词 — 控制量
            try:
                print(f"  [搜索] r/{sub} 词 '{w}' ...", flush=True)
                d = _as_get("posts/search", {
                    "subreddit": sub, "after": after, "limit": min(limit, 100),
                    "query": w, "fields": "id,title,selftext,url,subreddit,created_utc",
                })
                if d is None:
                    continue
                for p in (d.get("data") or []):
                    out.append({
                        "id": p.get("id"), "title": p.get("title", ""),
                        "body": (p.get("selftext") or "")[:2000],
                        "url": p.get("url", ""), "sub": p.get("subreddit", ""),
                    })
            except SystemExit:
                raise
            except Exception:  # noqa: BLE001
                continue
    return out


def _fetch_comments(post_id: str, limit: int = 50) -> list[dict]:
    d = _as_get("comments/tree", {"link_id": f"t3_{post_id}", "limit": limit})
    out = []
    if d is None:
        return out
    for item in (d.get("data") or []):
        c = item.get("data") or {}
        body = c.get("body")
        if body and c.get("kind") != "more":
            out.append({"body": body[:1500], "author": c.get("author", "")})
    return out


def _fetch_inbound(conn, mk) -> list[dict]:
    """inbound_mail (PG) — 回复中疑似障碍 (source=inbound 高置信)。

    2026-08-31 review + 2026-09-03 (rereview 2.7 收口): B3 (followup_sender)
    与 builder 共享 processed 字段 — B3 每轮处理落草稿后即置 processed=1 →
    builder (周跑) `WHERE processed=0` 恒空 → 缺口 A 障碍丢失 (饿死)。
    方案 (2026-09-03 定稿): 不碰 PG processed — builder 独立消费回复流:
      ① 去掉 processed 谓词 (B3 已处理/未处理都扫 — 幂等靠 source_id)
      ② objection_kb.source_id 记录已入料 — 查询排除 (含 B3 补料行 — 防重)
      ③ is_bounce 排除 (退信非障碍 — 2.3 闭环后 hygiene)
      ④ 90 天窗口 (周跑有界 — 旧回复障碍时效低)
    """
    cutoff = time.strftime("%Y-%m-%d %H:%M:%S",
                           time.localtime(time.time() - 90 * 86400))
    rows = conn.execute(
        "SELECT id, sender, subject, body FROM inbound_mail "
        "WHERE subject ILIKE 'Re:%' AND COALESCE(is_bounce,0)=0 "
        "AND created_at >= ? ORDER BY id", (cutoff,)).fetchall()
    if not rows:
        return []
    done = {r["source_id"] for r in mk.execute(
        "SELECT source_id FROM objection_kb WHERE source='inbound' AND source_id != ''"
    ).fetchall()}
    return [dict(r) for r in rows if str(r["id"]) not in done]


def _obj_hash(obj: str) -> str:
    """去重键: md5(空白归一 objection.lower()) — 仅 objection (防分类漂移)。"""
    norm = re.sub(r"\s+", " ", obj.strip().lower())
    return hashlib.md5(norm.encode("utf-8")).hexdigest()


def _fetch_comp(mk, args) -> list[dict]:
    """comp 端入料 (2026-09-03 收口 — 设计 3+1 端 comp_01):
    2026-09-03 (v2 — 消费先行定稿): 数据源 = pipeline_leads track='comp'
    (judge_sync 每日领 comp 轨落库 — 本地正式表 — comp 豁免) — 原读
    fetch_competitor_leads JSON (与 judge_sync 双领冲突 → 文件恒缺 —
    根因修正: comp 数据已由 judge_sync 落库 — 弃 JSON/弃 fetch 脚本)。
    每帖 LLM 判"对竞品工具的抱怨/缺陷" (F5Bot/Syften 被封/漏线索/定价 —
    vibedollar 潜在客户痛点) → objection_kb source='comp' (A4 素材 —
    objection_kb_export.competitor 消费)。
    审视过的行标 closed (consumer=objection_kb_builder — 防每周重读重滤 —
    与 A1 审视语义一致 — objection 落表由 hash 去重)。"""
    try:
        from marketing_db import connect as _mk_c
    except Exception:  # noqa: BLE001
        _mk_c = None
    conn = mk if mk is not None else (_mk_c() if _mk_c else None)
    if conn is None:
        print("  ⏭️ comp 端: marketing.db 不可用 (跳过)")
        return []
    # 已入料 URL 集 (source='comp' — evidence_urls 内含) — 防重复入料
    ingested: set[str] = set()
    try:
        for r in conn.execute(
                "SELECT evidence_urls FROM objection_kb WHERE source='comp'").fetchall():
            try:
                for u in json.loads(r["evidence_urls"] or "[]"):
                    if isinstance(u, str) and u:
                        ingested.add(u.rstrip("/"))
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001 — 读失败按空 (hash 去重兜底)
        pass
    try:
        rows = conn.execute(
            "SELECT id, post_id, url, title, body, subreddit, product "
            "FROM pipeline_leads WHERE track='comp' AND status='new' "
            "ORDER BY id DESC LIMIT ?",
            (int(getattr(args, "comp_limit", 12) * 4),)).fetchall()
    except Exception as e:  # noqa: BLE001
        print(f"  ⏭️ comp 端查询失败: {str(e)[:60]} (跳过)")
        return []
    n_checked = n_obj = 0
    out = []
    examined: list[int] = []
    for r in rows:
        if len(out) >= getattr(args, "comp_limit", 12):
            break
        url = str(r["url"] or "")
        pid = str(r["post_id"] or "")
        if not url or url.rstrip("/") in ingested:
            continue
        examined.append(int(r["id"]))
        title = str(r["title"] or "")
        body = str(r["body"] or "")[:800]
        if not (title or body):
            continue
        comp = str(r["product"] or "")
        n_checked += 1
        ctx = (f"主题: {title}\n正文: {body[:800]}"
               + (f"\n(竞品工具背景: 讨论对象 {comp})" if comp else ""))
        try:
            j = _llm_json(JUDGE_PROMPT, ctx, max_tokens=150)
            if not j.get("objection"):
                continue
            rr = _llm_json(DRAFT_PROMPT, ctx, max_tokens=300)
        except SystemExit:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ comp 提炼失败: {str(e)[:60]}")
            continue
        n_obj += 1
        out.append({
            "category": rr.get("category") or j.get("category") or "功能",
            "objection": (rr.get("objection") or "")[:500],
            "solution": (rr.get("solution") or "")[:1000],
            "evidence_urls": rr.get("evidence_urls") or [url],
            "source_sub": str(r["subreddit"] or ""),
            "source": "comp",
            "source_id": "",
        })
    # 审视过的行标 closed (非 dry — 防每周重读重滤 — objection 已 hash 去重)
    if examined and not getattr(args, "dry_run", False):
        try:
            ph = ",".join("?" * len(examined))
            _now = time.strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                f"UPDATE pipeline_leads SET status='closed', "
                f"consumer='objection_kb_builder', claimed_at=?, "
                f"updated_at=? WHERE id IN ({ph}) AND status='new'",
                [_now, _now] + examined)
            conn.commit()
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ comp 行标记失败: {str(e)[:60]}")
    print(f"  comp 端: 检查 {n_checked} 帖 → 抱怨 {n_obj} 条")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="objection_kb_builder")
    ap.add_argument("--limit", type=int, default=30, help="每 sub 每词帖数上限")
    ap.add_argument("--subr", default=",".join(DEFAULT_SUBREDDITS),
                    help="定向 subreddit (逗号分隔)")
    ap.add_argument("--dry-run", action="store_true", help="不写库")
    ap.add_argument("--comp-limit", type=int, default=12,
                    help="comp 端每轮处理帖数上限")
    ap.add_argument("--comp-only", action="store_true",
                    help="只跑 comp 端 (pipeline_leads comp — 验证/专注)")
    ap.add_argument("--audit", action="store_true",
                    help="存量审计: 对 verified=0 且有方案的条目做方案相关性校验 — "
                         "跑题的清空方案留空待补 (2026-09-03)")
    args = ap.parse_args()

    from vibedollar_v2.pipeline.db import db_conn  # PG (inbound)
    from marketing_db import connect as _mk, init_db

    init_db()
    mk = _mk()

    if args.audit:
        # 存量审计模式 — 只读 marketing.db — 不采集不入新料
        rows = mk.execute(
            "SELECT id, objection, solution FROM objection_kb "
            "WHERE verified=0 AND solution != '' ORDER BY id").fetchall()
        print(f"audit: {len(rows)} 条待核 (verified=0 且有方案)")
        cleared = 0
        for r in rows:
            ok = _solution_relevant(r["objection"], r["solution"])
            print(f"  #{r['id']} relevant={ok} | {str(r['objection'])[:60]}")
            if not ok and not args.dry_run:
                mk.execute(
                    "UPDATE objection_kb SET solution='' WHERE id=?",
                    (r["id"],))
                cleared += 1
        if not args.dry_run:
            mk.commit()
        mk.close()
        print(f"audit 完成: 清空 {cleared} 条跑题方案" +
              (" [dry-run]" if args.dry_run else ""))
        return

    pg = db_conn()
    made = skipped = 0

    # ① 障碍帖 (Arctic Shift 独立采集) — comp-only 跳过 (专注 comp 验证)
    subs = []
    posts = []
    if not args.comp_only:
        subs = [s.strip() for s in args.subr.split(",") if s.strip()]
        posts = _search_posts(subs, limit=args.limit)
        print(f"① 障碍帖 {len(posts)} 条 (subs: {len(subs)})")

    # ② 评论 + ③ LLM 提炼
    candidates = []
    for p in posts[:12]:  # 首跑控制 12 帖 (LLM 成本)
        if not p.get("id"):
            continue
        comments = _fetch_comments(p["id"])
        ctx = (f"标题: {p.get('title','')}\n正文: {p.get('body','')[:800]}\n"
               f"评论 ({len(comments)}):\n" +
               "\n".join(f"- {c['body'][:200]}" for c in comments[:8]))
        try:
            j = _llm_json(JUDGE_PROMPT, ctx, max_tokens=150)
            if not j.get("objection"):
                skipped += 1
                continue
            r = _llm_json(DRAFT_PROMPT, ctx, max_tokens=300)
        except SystemExit:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ 提炼失败 {p['id']}: {str(e)[:60]}")
            continue
        candidates.append({
            "category": r.get("category") or j.get("category") or "功能",
            "objection": (r.get("objection") or "")[:500],
            "solution": (r.get("solution") or "")[:1000],
            "evidence_urls": r.get("evidence_urls") or [p.get("url", "")],
            "source_sub": p.get("sub", ""),
            "source": "community",
        })

    # ④ comp 端入料 (comp_01 竞品抱怨 — source='comp' — 2026-09-03 v2:
    # 数据源 pipeline_leads track='comp' — judge_sync 每日落库 — 弃 JSON)
    candidates += _fetch_comp(mk, args)

    # ⑤ inbound 筛选 (source=inbound — 高置信) — comp-only 跳过
    if not args.comp_only:
        for m in _fetch_inbound(pg, mk):
            ctx = f"主题: {m['subject']}\n回复:\n{m['body'][:1000]}"
            try:
                j = _llm_json(JUDGE_PROMPT, ctx, max_tokens=150)
                if not j.get("objection"):
                    continue
                r = _llm_json(DRAFT_PROMPT, ctx, max_tokens=300)
            except Exception as e:  # noqa: BLE001
                print(f"  ⚠️ inbound #{m['id']} 提炼失败: {str(e)[:60]}")
                continue
            candidates.append({
                "category": r.get("category") or j.get("category") or "功能",
                "objection": (r.get("objection") or "")[:500],
                "solution": (r.get("solution") or "")[:1000],
                "evidence_urls": r.get("evidence_urls") or [],
                "source_sub": "inbound",
                "source": "inbound",
                "source_id": str(m["id"]),
            })

    # ⑥ 落表 (hash 去重 + 方案相关性质量门 — 跑题方案留空待补)
    for c in candidates:
        if not c["objection"]:
            continue
        # 质量门: 方案必须回应障碍 (2026-09-03 — 用户指正牛头不对马嘴)
        if c.get("solution"):
            if not _solution_relevant(c["objection"], c["solution"]):
                c["solution"] = ""
        h = _obj_hash(c["objection"])
        dup = mk.execute("SELECT 1 FROM objection_kb WHERE objection_hash=?",
                         (h,)).fetchone()
        if dup:
            skipped += 1
            continue
        if args.dry_run:
            print(f"  [dry-run] {c['category']} | {c['objection'][:50]}"
                  + (f" | 方案: {c['solution'][:40]}" if c.get('solution') else " | 方案: (空 — 待补)"))
            made += 1
            continue
        mk.execute(
            "INSERT INTO objection_kb (category, objection, objection_hash, "
            "solution, evidence_urls, source_sub, source_id, source, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (c["category"], c["objection"], h, c["solution"],
             json.dumps(c["evidence_urls"], ensure_ascii=False),
             c["source_sub"], c.get("source_id", ""), c["source"],
             time.strftime("%Y-%m-%d %H:%M:%S")))
        made += 1
    mk.commit()
    mk.close()
    pg.close()
    print(f"\n入库 {made} 条 (跳过 {skipped})" + (" [dry-run]" if args.dry_run else ""))


if __name__ == "__main__":
    main()
