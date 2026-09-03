#!/usr/bin/env python3
"""A1 选材器 sub_selector — 营销管线候选 → 待发邮件清单 (draft 队列)。

流程 (设计 P1 — A1; 2026-09-02 阶段3 数据源切换 — 用户定调):
  ① 数据源 = pipeline_leads (营销管线正式表 — lead_judge_sync 每日领取+
     服务端判真落库 status=new — 不再直接 MCP claim — 领取/闭合收敛到
     lead_judge_sync 唯一入口)
  ② 词效过滤 (kw_effect — 应用侧数据驱动)
  ③ 证据存活抽验 (Arctic Shift posts/ids — 死链剔除 → 本地标 closed)
  ④ 选 2 条证据 → 邮箱 (本地 subscriptions.email → 官网探测兜底) → 写
     emails 表 (status=draft — subject/body 由 A2 生成)
  ⑤ 状态机: 审视过帖标 drafted/closed (防重消费 — 对齐 MCP 一次性消费)

用法:
  python scripts/sub_selector.py [--sub N] [--limit M] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

from case_sources.material.collector import MaterialCollector  # noqa: E402  # noqa: F401 — 保留 (下游 import 兼容)

MKT_KEYS = [f"vibedollar_mkt_{i:02d}_" + "m" * 24 for i in range(1, 11)]
ARCTIC = "https://arctic-shift.photon-reddit.com/api"
ARCTIC_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "Chrome/146.0.0.0 Safari/537.36"),
    "referer": "https://arctic-shift.photon-reddit.com/download-tool",
    "meta-app": "download-tool",
}


# ── 存活抽验 (P0b 通道 — Arctic Shift posts/ids) ────────────────────
def check_alive(post_ids: list[str]) -> dict[str, bool]:
    """批量查帖存活: post_id → True(存活)/False(被删)。removed_by_category=None=存活。"""
    if not post_ids:
        return {}
    result = {pid: True for pid in post_ids}
    ids = ",".join(f"t3_{p}" for p in post_ids)
    try:
        req = urllib.request.Request(f"{ARCTIC}/posts/ids?ids={ids}", headers=ARCTIC_HEADERS)
        with urllib.request.urlopen(req, timeout=25) as r:
            data = json.loads(r.read().decode()).get("data", [])
        found = {p.get("id"): p for p in data if p.get("id")}
        for pid in post_ids:
            p = found.get(pid)
            if p is None or p.get("removed_by_category") or p.get("removed_by"):
                result[pid] = False
    except Exception as e:  # noqa: BLE001 — 抽验失败保守处理: 标记被删 (宁缺勿猜)
        print(f"  ⚠️ 存活抽验失败 ({str(e)[:50]}) — 全标不可用 (宁缺勿猜)")
        result = {pid: False for pid in post_ids}
    return result


# ── 邮箱 (官网探测 — email_screen 复用) ─────────────────────────────
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9-]+\.[a-zA-Z]{2,}")
BLOCK = {"png", "jpg", "jpeg", "gif", "webp", "svg", "example", "domain",
         "yourdomain", "email@example", "name@", "user@", "support@you",
         "you@company", "you@your", "you@email"}


def _score_int(v) -> int:
    """score 防御解析 (lead 字段可能是 str/float/None — 不崩溃 — 同 mkt_scoring)。"""
    m = re.search(r"\d+", str(v or ""))
    return int(m.group()) if m else 0


def find_email(case_url: str) -> str:
    """官网探测邮箱 (复用 email_screen 逻辑 — 无则空串 — 宁缺勿猜)。

    2.5 (2026-09-02 audit 修复): 复用 email_screen_cases._probe — 多路径
    (首页/contact/privacy/about) + 域名一致性校验 (_domain_ok 防停放/串页)
    — 原单页弱探测 (邮箱常在联系页 — 只抓首页漏掉)。LLM 兜底不在此
    (A1 每次草稿调用成本高 — 留给 email_screen --llm 批量)。"""
    if not case_url:
        return ""
    try:
        import importlib.util as _iu
        import os as _os
        _here = _os.path.dirname(_os.path.abspath(__file__))
        _spec = _iu.spec_from_file_location(
            "email_screen_cases", _os.path.join(_here, "email_screen_cases.py"))
        _es = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(_es)
        r = _es._probe(case_url, ["/", "/contact", "/contact-us", "/privacy",
                                  "/about"], use_llm=False)
        ems = r.get("emails") or []
        return ems[0] if ems else ""
    except Exception:  # noqa: BLE001
        return ""


# ── 主流程 ──────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(description="A1 选材器 — pipeline_leads → draft 队列")
    ap.add_argument("--sub", type=int, default=0, help="只处理指定 sub_id (0=全部)")
    ap.add_argument("--limit", type=int, default=20, help="每订阅处理候选数")
    ap.add_argument("--dry-run", action="store_true", help="不写库 (调试)")
    args = ap.parse_args()

    from marketing_db import insert_email, insert_decision
    from marketing_db import connect as _mk_conn

    # 2026-09-02 阶段3 (用户定调): A1 数据源 = 营销管线正式表 pipeline_leads
    # (lead_judge_sync 每日领取+服务端判真落库 status=new) — 不再直接 MCP
    # claim (领取/闭合收敛到 lead_judge_sync 唯一入口 — 防多模块闸门竞争)。
    # 本模块消费: status=new AND track='cold' 的已评候选 → 词效过滤 →
    # 存活抽验 → 选 2 证据 → 邮箱 → emails draft → 标记状态 (防重消费)。
    mk = _mk_conn()
    try:
        if args.sub:
            rows = mk.execute(
                "SELECT * FROM pipeline_leads WHERE sub_id=? AND status='new' "
                "AND track='cold' ORDER BY score DESC, id ASC LIMIT ?",
                (args.sub, args.limit)).fetchall()
        else:
            rows = mk.execute(
                "SELECT * FROM pipeline_leads WHERE status='new' "
                "AND track='cold' ORDER BY sub_id, score DESC, id ASC "
                "LIMIT ?", (args.limit * 50,)).fetchall()
    finally:
        mk.close()
    # 按 sub 分组 (同订阅的证据需同产品)
    from collections import OrderedDict
    by_sub = OrderedDict()
    for r in rows:
        by_sub.setdefault(int(r["sub_id"]), []).append(r)
    if not by_sub:
        print("pipeline_leads 无 cold 新候选 (status=new) — 先跑 lead_judge_sync 落库")
        print(f"\n共产出 0 封草稿" + (" (dry-run)" if args.dry_run else ""))
        return

    made = 0
    for sub_id, rows_sub in by_sub.items():
        product = str(rows_sub[0]["product"] or "") or \
            str(rows_sub[0]["api_key"] or "")
        print(f"=== sub {sub_id} 新候选 {len(rows_sub)} — {product[:40]}")
        # 词效过滤 (2026-09-01 — 应用侧数据驱动): 低相关率 kw 的候选剔除
        posts = [{"id": r["post_id"], "post_id": r["post_id"], "title": r["title"],
                  "body": r["body"], "subreddit": r["subreddit"], "url": r["url"],
                  "kw": r["kw"], "score": r["score"]} for r in rows_sub]
        try:
            from kw_effect import filter_posts as _kf
            _orig_ids = {p["post_id"] for p in posts if p.get("post_id")}
            posts, _drop = _kf(posts)
            if _drop:
                print(f"  ⓪ 词效过滤: 剔除 {_drop} 条 (kw 相关率 <30%)")
                # P3-3 (2026-09-03): 剔除帖不流转 — 原仅从本地列表移除 —
                # pipeline_leads 仍 status='new' → 每轮重读重滤 (计数 inflate +
                # 白跑) — 与死帖/证据不足同语义标记 closed (审视完毕不重审 —
                # 新帖由 lead_judge_sync 持续供给 — kw 恢复由新帖自然承接)
                _kept_ids = {p["post_id"] for p in posts if p.get("post_id")}
                _drop_ids = [i for i in _orig_ids if i not in _kept_ids]
                if _drop_ids and not args.dry_run:
                    _mkK = _mk_conn()
                    try:
                        _ph = ",".join("?" * len(_drop_ids))
                        _nowK = time.strftime("%Y-%m-%d %H:%M:%S")
                        _mkK.execute(
                            f"UPDATE pipeline_leads SET status='closed', "
                            f"consumer='sub_selector', claimed_at=?, "
                            f"updated_at=? WHERE sub_id=? "
                            f"AND post_id IN ({_ph}) AND status='new'",
                            [_nowK, _nowK, sub_id] + _drop_ids)
                        _mkK.commit()
                        print(f"  词效剔除帖标记 closed: {len(_drop_ids)} 条")
                    except Exception as _e3:  # noqa: BLE001
                        print(f"  ⚠️ 词效剔除标记失败: {str(_e3)[:50]}")
                    finally:
                        _mkK.close()
        except Exception as _e:  # noqa: BLE001 — 词效过滤失败不阻断
            print(f"  ⚠️ 词效过滤失败 ({str(_e)[:40]}) — 不过滤")
        # 存活抽验 (post_id = pipeline_leads 存的真实 Reddit id — 宁缺勿猜)
        pids = [p["post_id"] for p in posts if p.get("post_id")]
        posts = [p for p in posts if p.get("post_id")]
        alive = check_alive(pids) if pids else {}
        dead = [p for p in posts if not alive.get(p["post_id"], False)]
        posts = [p for p in posts if alive.get(p["post_id"], False)]
        print(f"  存活 {len(posts)}/{len(pids)}")
        # 死帖标记 (状态机: new → closed — 防重消费; 不再回传 — 领取/闭合
        # 已收敛到 lead_judge_sync — 本模块只消费本地)
        dead_ids = [p["post_id"] for p in dead]
        if dead_ids and not args.dry_run:
            mk = _mk_conn()
            try:
                ph = ",".join("?" * len(dead_ids))
                mk.execute(
                    # R-1 (2026-09-02 rereview): UPDATE 限定 sub_id — 原只按
                    # post_id — 同帖入多订阅 (多产品/多轨) 会跨轨流转偷候选
                    f"UPDATE pipeline_leads SET status='closed', "
                    f"consumer='sub_selector', updated_at=? WHERE sub_id=? "
                    f"AND post_id IN ({ph}) AND status='new'",
                    [time.strftime("%Y-%m-%d %H:%M:%S"), sub_id] + dead_ids)
                mk.commit()
                print(f"  死帖标记 closed: {len(dead_ids)} 条")
            except Exception as _e2:  # noqa: BLE001
                print(f"  ⚠️ 死帖标记失败: {str(_e2)[:50]}")
            finally:
                mk.close()
        if not posts:
            continue
        # 判真 = 服务端已评 (2026-09-01 单点化 — pipeline_leads 落库即服务端判真)
        rel = posts
        # 选 2 条证据 + 邮箱
        # 2.4: evidence ≥2 强制 — 不足跳过 (宁缺勿猜 — e2e 验收要求 ≥2)
        if len(rel) < 2:
            print(f"  存活相关不足 2 条 ({len(rel)}) — 跳过 (证据闸)")
            # 剩余不足证据 → 标记 closed (防无限重试)
            if rel and not args.dry_run:
                mk = _mk_conn()
                try:
                    ids = [p["post_id"] for p in rel]
                    ph = ",".join("?" * len(ids))
                    mk.execute(
                        f"UPDATE pipeline_leads SET status='closed', "
                        f"consumer='sub_selector', updated_at=? WHERE sub_id=? "
                        f"AND post_id IN ({ph}) AND status='new'",
                        [time.strftime("%Y-%m-%d %H:%M:%S"), sub_id] + ids)
                    mk.commit()
                finally:
                    mk.close()
            continue
        evidence = rel[:2]
        ev_list = []
        for p in evidence:
            _pid = p.get("post_id") or ""
            if not _pid:
                continue  # 无真实 id — 不入选
            ev_list.append({
                "author": f"u/{p.get('author','').lstrip('u/')}",
                "subreddit": p.get("subreddit") or "",
                "title": (p.get("title") or "")[:120],
                "post_id": _pid,
            })
        if len(ev_list) < 2:
            print("  有效证据不足 2 条 (缺真实 post_id) — 跳过")
            continue
        # 邮箱: 案例库 url → 官网探测
        from merge_case_to_sub import _load_case
        import re as _re
        # 2026-09-02 修: 分隔符 (→: — 描述 "Zernio: ..." 取产品名 —
        # 案例文件名 zernio.yaml (原 split("(") 无效 — 超长 slug 不匹配)
        _prod_name = (product.split(":")[0] or product).strip().lower()
        slug = _re.sub(r"[^a-z0-9]+", "-", _prod_name).strip("-")[:60]
        # 3.2 (2026-09-02 audit 修复): 先消费 launcher/email_screen 落库的
        # email (subscriptions.email — 探测结果不即弃) — 命中免官网重扫
        # R-3 (2026-09-02 rereview): case_name 存全文 (≤4000) 而 pipeline
        # product 截断 300 — 精确等值落空 — 改前缀匹配 (case_name 以
        # "产品名:" 开头 — product 截断含前缀 — LIKE 命中)
        email = ""
        _mk0 = _mk_conn()
        try:
            _prod_hit = (product.split(":")[0] or product).strip()[:60]
            _row = _mk0.execute(
                "SELECT email FROM subscriptions WHERE case_name LIKE ? "
                "AND email != '' LIMIT 1",
                (_prod_hit + "%",)).fetchone()
            email = (_row[0] if _row else "") or ""
        except Exception:  # noqa: BLE001 — 查库失败回退探测
            email = ""
        finally:
            _mk0.close()
        case_url = ""
        if not email:
            try:
                case = _load_case(slug)
            except OSError:  # 超长路径 — 案例不存在 (2026-09-02)
                case = {}
            case_url = (case.get("url") or "").strip()
            email = find_email(case_url) if case_url else ""
        if not email:
            print(f"  ⛔ 无官网邮箱 ({case_url or '无官网'}) — 跳过 (宁缺勿猜)")
            # 产品级缺邮箱 — 证据帖审视过但无法触达 — 标 closed (本轮
            # 审视完毕 — 防重审 — 等 email_screen 补邮箱后由新帖自然处理)
            if not args.dry_run:
                _mkC = _mk_conn()
                try:
                    _ids = [p["post_id"] for p in rel]
                    _ph = ",".join("?" * len(_ids))
                    _mkC.execute(
                        f"UPDATE pipeline_leads SET status='closed', "
                        f"consumer='sub_selector', updated_at=? WHERE sub_id=? "
                        f"AND post_id IN ({_ph}) AND status='new'",
                        [time.strftime("%Y-%m-%d %H:%M:%S"), sub_id] + _ids)
                    _mkC.commit()
                finally:
                    _mkC.close()
            continue
        # R-6 (2026-09-02 rereview): 退信黑名单排除 — 硬退地址不重新选材
        # (防周而复始退信 — 域名信誉损害) — 命中标记 closed 防重试
        try:
            from marketing_db import is_bounced
            if is_bounced(email):
                print(f"  ⛔ {email} 退信黑名单 (不可达) — 跳过 (R-6)")
                if not args.dry_run:
                    _mkB = _mk_conn()
                    try:
                        _ids = [p["post_id"] for p in rel]
                        _ph = ",".join("?" * len(_ids))
                        _mkB.execute(
                            f"UPDATE pipeline_leads SET status='closed', "
                            f"consumer='sub_selector', updated_at=? WHERE "
                            f"sub_id=? AND post_id IN ({_ph}) AND status='new'",
                            [time.strftime("%Y-%m-%d %H:%M:%S"), sub_id] + _ids)
                        _mkB.commit()
                    finally:
                        _mkB.close()
                continue
        except Exception:  # noqa: BLE001 — 黑名单检查失败不阻断 (默认放行)
            pass
        if args.dry_run:
            print(f"  [dry-run] 将写草稿: {product[:30]} → {email} "
                  f"(证据 {len(ev_list)} 条)")
            made += 1
            continue
        # P3-3 (2026-09-03): A1 草稿原子性 — emails.dedup_key 唯一索引
        # (md5 product|to_addr|证据post_id) — 崩溃窗口 (draft 已插但状态未
        # 迁移 → posts 仍 new → 重跑重产) → 冲突拦截 → 复用已有草稿 (不双产)
        try:
            eid = insert_email(
                subject="", body="", to_addr=email, product=product,
                evidence=ev_list,
                decision_log={"source": "sub_selector", "sub_id": sub_id,
                              "judge": "relevant", "alive": True})
        except Exception as _dup:
            import sqlite3 as _sq3
            if not isinstance(_dup, _sq3.IntegrityError):
                raise
            from marketing_db import email_dedup_key as _edk
            from marketing_db import get_email_by_dedup as _ged
            _exist = _ged(_edk(product, email, ev_list))
            if _exist:
                eid = int(_exist["id"])
                print(f"  ⏭️ 草稿 #{eid} 已存在 (同证据批 — 崩溃恢复) — 复用不重产")
            else:
                raise
        insert_decision("邮件选材", str(eid), "pipeline_leads+arctic", "ok",
                        f"sub={sub_id} 证据 {len(ev_list)} 条")
        print(f"  ✅ 草稿 #{eid}: {email} — 待 A2 生成正文")
        made += 1
        # 状态机: 已用证据帖 → drafted; 其余审视过 (rel 未入选/候选池)
        # → closed (对齐 MCP 一次性消费 — 不重审 — lead_judge_sync 供新帖)
        _mkU = _mk_conn()
        try:
            _use_ids = [e["post_id"] for e in ev_list]
            _ph = ",".join("?" * len(_use_ids))
            _nowU = time.strftime("%Y-%m-%d %H:%M:%S")
            # P3-3 (2026-09-03): 补 claimed_at (A1 领走时间 — 原恒空 —
            # 状态机 schema 注释称 A1/A3 领走时间但 UPDATE 不写 — 文档漂移)
            _mkU.execute(
                f"UPDATE pipeline_leads SET status='drafted', "
                f"consumer='sub_selector', claimed_at=?, updated_at=? "
                f"WHERE sub_id=? AND post_id IN ({_ph}) AND status='new'",
                [_nowU, _nowU, sub_id] + _use_ids)
            _rest = [p["post_id"] for p in rel[2:]]
            if _rest:
                _ph2 = ",".join("?" * len(_rest))
                _mkU.execute(
                    f"UPDATE pipeline_leads SET status='closed', "
                    f"consumer='sub_selector', claimed_at=?, updated_at=? "
                    f"WHERE sub_id=? AND post_id IN ({_ph2}) AND status='new'",
                    [_nowU, _nowU, sub_id] + _rest)
            _mkU.commit()
        finally:
            _mkU.close()
        # B4 自动订阅链 (2026-08-31): 官网确认✓+描述达标+邮箱可得 →
        # subscriptions (登记 — 2026-08-31 review: A1 在已有订阅上产草稿
        # — 产品已订阅 — 状态写'候选足'非'采集中' — 否则 B4 会对已订阅
        # 产品发起订阅 API (服务端去重但语义混乱)。'采集中'(真正待订阅)
        # 留给未来案例库扫描 — 见主文档 B4 段)
        _mk = _mk_conn()
        try:
            # R-3: dup 检查前缀匹配 (防同产品双行 — 精确等值对截断串落空)
            _prod_hit2 = (product.split(":")[0] or product).strip()[:60]
            _dup = _mk.execute(
                "SELECT 1 FROM subscriptions WHERE case_name LIKE ?",
                (_prod_hit2 + "%",)).fetchone()
            if not _dup:
                _mk.execute(
                    "INSERT INTO subscriptions (case_name, email, "
                    "website_status, status, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?)",
                    (product, email, "ok", "候选足",
                     time.strftime("%Y-%m-%d %H:%M:%S"),
                     time.strftime("%Y-%m-%d %H:%M:%S")))
                _mk.commit()
                print(f"  📥 订阅登记 subscriptions (候选足): {product[:30]}")
        except Exception as _e:  # noqa: BLE001
            print(f"  ⚠️ subscriptions 写入失败: {str(_e)[:50]}")
        finally:
            _mk.close()
    print(f"\n共产出 {made} 封草稿" + (" (dry-run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
