#!/usr/bin/env python3
"""A1 选材器 sub_selector — 营销订阅候选 → 待发邮件清单 (draft 队列)。

流程 (设计 P1 — A1):
  ① 遍历 mkt_01~10 active 订阅 (vibe_list_subs — 公网 MCP)
  ② 领候选 (vibe_leads — 含 body/heat/kw)
  ③ 证据存活抽验 (Arctic Shift posts/ids — P0b 通道 — removed_by_category
     None=存活 — 死链剔除)
  ④ LLM 判真需求 (agent 判定 — 是否产品潜在客户 — 非 vibe_leads score)
  ⑤ 选 2 条证据 → 邮箱 (官网探测 — email_screen 复用) → 写 emails 表
     (status=draft — subject/body 由 A2 生成)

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

from case_sources.material.collector import MaterialCollector  # noqa: E402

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


# ── LLM 判真需求 (agent 判定 — 非 vibe_leads score) ─────────────────
def _llm_judge_real_demand(product: str, posts: list[dict], dry_run: bool) -> list[dict]:
    """判断候选帖是否该产品潜在客户 (真需求 — 有采用/购买意图)。"""
    if dry_run:
        return [{**p, "judge": "dry-run"} for p in posts]
    import os as _os
    import sys as _sys_mod
    # VPS 防遮蔽: scripts/inspect.py 遮蔽标准库 (merge_case_to_sub 同款)
    _here_dir = _os.path.dirname(_os.path.abspath(__file__))
    _moved = False
    if _here_dir in _sys_mod.path:
        _sys_mod.path.remove(_here_dir)
        _moved = True
    try:
        from pipeline.config import Config
        from pipeline.llm import call_llm
    finally:
        if _moved:
            _sys_mod.path.append(_here_dir)
    key = _os.getenv("DEEPSEEK_API_KEY", "")
    if not key:
        env_path = _os.path.join(ROOT, ".env")
        if _os.path.exists(env_path):
            for line in open(env_path, encoding="utf-8"):
                line = line.strip()
                if line.startswith("DEEPSEEK_API_KEY="):
                    key = line.split("=", 1)[1]
    if not key:
        sys.exit("ERROR: 无 DEEPSEEK_API_KEY — A1 判真需求必须 LLM (不降级)")
    cfg = Config(deepseek_key=key, prompt_dir=_os.path.join(ROOT, "prompts"))
    prompt = (
        "你是产品需求信号判定器。判断每个 Reddit 帖子是否为【该产品】的"
        "真需求信号 (帖主正在寻找/抱怨/询问与产品直接相关的问题 — "
        "2026-09-01 校准: 放宽到与 P1b 服务端评分对齐 — 帖主在问建议/"
        "求推荐/抱怨痛点也计 relevant — 不要求明确'购买意图' — "
        "Reddit 用户多是在咨询而非下单)。\n"
        "非真需求 = 成功故事/广告/招聘/与产品无关/泛泛行业讨论。\n"
        '只输出 JSON 数组: [{"id": "<post_id>", "verdict": "relevant|irrelevant", '
        '"reason": "简短英文理由"}]'
    )
    lines = [f"产品: {product}\n"]
    for p in posts:
        lines.append(f"[id={p.get('id')}] title: {p.get('title')}\n"
                     f"subreddit: {p.get('subreddit')}\n"
                     f"body: {(p.get('body') or p.get('selftext') or '')[:800]}\n---")
    resp = call_llm(prompt, "\n".join(lines), cfg)
    judged = {}
    if isinstance(resp, list):
        for j in resp:
            if isinstance(j, dict) and j.get("id"):
                judged[str(j.get("id"))] = j
    elif isinstance(resp, dict):
        for j in (resp.get("results") or resp.get("data") or []):
            if isinstance(j, dict) and j.get("id"):
                judged[str(j.get("id"))] = j
    out = []
    for p in posts:
        j = judged.get(str(p.get("id")))
        p["judge"] = (j or {}).get("verdict", "irrelevant")
        p["judge_reason"] = (j or {}).get("reason", "")
        out.append(p)
    return out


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
    ap = argparse.ArgumentParser(description="A1 选材器 — 候选→证据→draft 队列")
    ap.add_argument("--sub", type=int, default=0, help="只处理指定 sub_id (0=全部)")
    ap.add_argument("--limit", type=int, default=20, help="每订阅领候选数")
    ap.add_argument("--dry-run", action="store_true", help="不写库 (调试)")
    args = ap.parse_args()

    from marketing_db import insert_email, insert_decision

    mc = MaterialCollector(api_keys=MKT_KEYS)
    made = 0
    # 2026-09-01: 轨道过滤 — hot (mkt_09~10) 跳过 (SEO 内容轨 — 不发
    # 邮件 — 仅供证据给 A3b — 不走邮件选材判真)
    COLD_KEYS = MKT_KEYS[:8]  # mkt_01~08 敲门砖轨
    for key in COLD_KEYS:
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
            # 领候选
            try:
                r = mc.claim_leads(sub_id, limit=args.limit, key=key)
            except Exception as e:  # noqa: BLE001
                print(f"  ⚠️ 领候选失败: {str(e)[:60]}")
                continue
            posts = (r.get("posts") if isinstance(r, dict) else None) or \
                    (r if isinstance(r, list) else [])
            if not posts:
                print("  候选 0 — 跳过")
                continue
            # 词效过滤 (2026-09-01 — 应用侧数据驱动): 低相关率 kw 的候选剔除
            from kw_effect import filter_posts as _kf
            posts, _drop = _kf(posts)
            if _drop:
                print(f"  ⓪ 词效过滤: 剔除 {_drop} 条 (kw 相关率 <30%)")
            # 存活抽验 (post_id 从 url 提取 — lead.id 是内部 id 非 Reddit id —
            # content_planner 同款修复 — 2026-08-31;
            # review 加固: 无 url 无真实 post_id → 宁缺勿猜跳过 — post_id
            # 字段 fallback 可能仍是内部 id 重蹈误判)
            pids = []
            for p in posts:
                _u = str(p.get("url") or p.get("permalink") or "")
                _m = re.search(r"/comments/([a-z0-9]+)", _u)
                p["_post_id"] = _m.group(1) if _m else ""
                if p["_post_id"]:
                    pids.append(p["_post_id"])
            posts = [p for p in posts if p.get("_post_id")]  # 无真实 id → 跳过
            alive = check_alive(pids)
            dead = [p for p in posts if not alive.get(p["_post_id"], False)]
            posts = [p for p in posts if alive.get(p["_post_id"], False)]
            print(f"  存活 {len(posts)}/{len(pids)}")
            # 评分回传 (2026-08-31 方案A — claim 后必须 submit_score 闭合状态:
            # 存活死帖也回传 irrelevant — 防 pending 堆积 — 状态全闭合)
            if not args.dry_run:
                _all_scores = [{
                    "id": p.get("id") or p.get("post_id"),
                    "verdict": "irrelevant",
                    "score": 0,
                    "reason": "A1 存活抽验: 帖不存在/已删 (Arctic Shift)",
                } for p in dead if (p.get("id") or p.get("post_id"))]
                if _all_scores:
                    try:
                        mc.submit_score(_all_scores, key=key)
                        print(f"  死帖回传 {len(_all_scores)} 条 (irrelevant)")
                    except Exception as e:  # noqa: BLE001
                        print(f"  ⚠️ 死帖回传失败: {str(e)[:50]}")
            # 存活帖闭合 (2026-09-02 审查 HIGH 修复): 存活帖也回传 relevant
            # — 否则 claim 的 sent 永不闭合 → 服务端批次闸锁定 → 下轮领 0
            # (审查实证: include_pending=False + 存活不回传 = sent 堆积根因)
            if not args.dry_run and posts:
                _ok_scores = [{
                    "id": p.get("id") or p.get("post_id"),
                    "verdict": "relevant",
                    "score": 0,
                    "reason": "A1 服务端已评候选确认 (状态闭合 — 防 sent 堆积)",
                } for p in posts]
                try:
                    mc.submit_score(_ok_scores, key=key)
                    print(f"  存活回传 {len(_ok_scores)} 条 (relevant 闭合)")
                except Exception as e:  # noqa: BLE001
                    print(f"  ⚠️ 存活回传失败: {str(e)[:50]}")
            if not posts:
                continue
            # 判真 = 服务端已评 (2026-09-01 用户定调 — 复用 vibe_submit_score
            # 机制: posts 池 = 服务端判'真需求信号'的相关候选 — 不再应用侧
            # LLM 判真 (删 _llm_judge_real_demand) — 消除两套 LLM 不一致 +
            # call_llm 数组坑 100% 全拒 (audit_321 实证: 5/5 误杀 — 含预算已批
            # 采购信号) — 无需判真后回传 (posts 已评闭合 — claim 不产生 pending)
            rel = posts
            print(f"  服务端已评候选 {len(posts)} (复用评分 — 不再应用侧判真)")
            # 选 2 条证据 + 邮箱
            # 2.4 (2026-09-02 audit 修复): evidence ≥2 强制 — 不足跳过
            # (宁缺勿猜 — e2e 验收要求 ≥2 — 1 条存活帖不产草稿)
            if len(rel) < 2:
                print(f"  存活相关不足 2 条 ({len(rel)}) — 跳过 (证据闸)")
                continue
            evidence = rel[:2]
            ev_list = []
            for p in evidence:
                # 2.4 (2026-09-02 audit 修复): post_id 用 url 提取的真实
                # Reddit id (/comments/{id}) — 原内部 id 优先 — B2 抽验
                # 100% 误判死链风险
                _u = str(p.get("url") or p.get("permalink") or "")
                _m = re.search(r"/comments/([a-z0-9]+)", _u)
                _pid = _m.group(1) if _m else str(p.get("post_id") or "")
                if not _pid:
                    continue  # 无真实 id — 不入选
                ev_list.append({
                    "author": f"u/{p.get('author','').lstrip('u/')}",
                    "subreddit": p.get("subreddit") or "",
                    "title": (p.get("title") or "")[:120],
                    "post_id": _pid,
                })
            if len(ev_list) < 2:
                print(f"  有效证据不足 2 条 (缺真实 post_id) — 跳过")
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
            # (弱重扫: 每次草稿全页抓取 — 慢且限流风险) — 未命中才兜底探测
            email = ""
            from marketing_db import connect as _mk_conn  # 3.2: 落库 email 消费
            _mk0 = _mk_conn()
            try:
                _row = _mk0.execute(
                    "SELECT email FROM subscriptions WHERE case_name=? "
                    "AND email != '' LIMIT 1", (product,)).fetchone()
                email = (_row[0] if _row else "") or ""
            except Exception:  # noqa: BLE001 — 查库失败回退探测
                email = ""
            finally:
                _mk0.close()
            if not email:
                try:
                    case = _load_case(slug)
                except OSError:  # 超长路径 — 案例不存在 (2026-09-02)
                    case = {}
                case_url = (case.get("url") or "").strip()
                email = find_email(case_url) if case_url else ""
            if not email:
                print(f"  ⛔ 无官网邮箱 ({case_url or '无官网'}) — 跳过 (宁缺勿猜)")
                continue
            if args.dry_run:
                print(f"  [dry-run] 将写草稿: {product[:30]} → {email} (证据 {len(ev_list)} 条)")
                made += 1
                continue
            eid = insert_email(
                subject="", body="", to_addr=email, product=product,
                evidence=ev_list,
                decision_log={"source": "sub_selector", "sub_id": sub_id,
                              "judge": "relevant", "alive": True})
            insert_decision("邮件选材", str(eid), "vibe_leads+arctic", "ok",
                            f"sub={sub_id} 证据 {len(ev_list)} 条")
            print(f"  ✅ 草稿 #{eid}: {email} — 待 A2 生成正文")
            made += 1
            # B4 自动订阅链 (2026-08-31): 官网确认✓+描述达标+邮箱可得 →
            # subscriptions (登记 — 2026-08-31 review: A1 在已有订阅上产草稿
            # — 产品已订阅 — 状态写'候选足'非'采集中' — 否则 B4 会对已订阅
            # 产品发起订阅 API (服务端去重但语义混乱)。'采集中'(真正待订阅)
            # 留给未来案例库扫描 — 见主文档 B4 段)
            from marketing_db import connect as _mk_conn
            _mk = _mk_conn()
            try:
                _dup = _mk.execute(
                    "SELECT 1 FROM subscriptions WHERE case_name=?",
                    (product,)).fetchone()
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
