#!/usr/bin/env python3
"""casebase_launcher.py — 案例库→订阅自动启动器 (2026-08-31)。

设计 (docs/marketing/casebase-launcher-design-20260831.md):
  管线冷启动根因修复 — A1 选材源 = 已有订阅候选 (鸡生蛋) — 本启动器
  从案例库选案例 → 登记 subscriptions → 触发 sub_operator 真实 B4
  订阅链 — 管线首次能自启动。

流程:
  ① 读案例库 (knowledge/cases/*.yaml)
  ② 过滤: 已订阅 (product_subs.product 含案例名) / 已登记
           (subscriptions.case_name) / 竞品 (is_competitor)
  ③ 挑选: 描述完整优先 (tagline/description 词数 — 组装 ≥20 词描述
           的前提 — 2026-08-31 review: 官网/邮箱无字段 — 探测属 A1 草稿
           阶段 — 订阅了邮箱探测不到的案例由 A1 标记待人工补)
  ④ 组装: name + tagline + description → ≤4000 字符
  ⑤ 登记: subscriptions (status=采集中 — 填补 A1 改'候选足'后的
           '采集中'无写入者 — 与 B4 语义一致)
  ⑥ 触发: sub_operator --subscribe (真实订阅链 — 竞品检查/负载分配/
           vibe_subscribe/回写)

用法 (VPS):
  python casebase_launcher.py --run --n=3    # 建 3 个订阅
  python casebase_launcher.py --dry-run      # 只看会选谁
"""
import argparse
import os
import sqlite3
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)
KB_DIR = os.path.join(ROOT, "knowledge", "cases")
if not os.path.isdir(KB_DIR):
    KB_DIR = "/opt/vibedollar/knowledge/cases"
DB = "/opt/vibedollar/marketing/marketing.db"


def _load_cases() -> list[dict]:
    """读案例库 yaml — 返回 [{name, tagline, description, is_competitor, url}]。

    2026-09-02 系统审查修复（链路 4 问——触达闸输入断）: 原实现不读 url
    字段 → _contact_ok 第一步 c.get('url') 恒空 → 恒 False → launcher 永远
    选 0 案例——冷门轨第一环停摆（#600 声称已修实际断——数据血缘审查抓到）。
    """
    import glob
    import yaml
    out = []
    for f in glob.glob(os.path.join(KB_DIR, "*.yaml")):
        try:
            doc = yaml.safe_load(open(f, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        name = str(doc.get("name") or "").strip()
        if not name:
            continue
        tagline = str(doc.get("tagline") or "").strip()
        desc = str(doc.get("description") or "").strip()
        out.append({
            "name": name,
            "tagline": tagline,
            "description": desc,
            # 2026-09-02 审查修: 读 url 字段 — _contact_ok 恒空断 (#600 回归)
            # P3 卫生 (2026-09-03): 原 dict 字面量 url 键重复两次 (同值) — 去重
            "url": str(doc.get("url") or "").strip(),
            "is_competitor": bool(doc.get("is_competitor")),
            "words": len((tagline + " " + desc).split()),
        })
    return out


def _probe_contact(c: dict) -> dict:
    """订阅前邮箱/社媒前置探测 (2026-09-02 用户指正 — 无邮箱/社媒不该订阅):
    官网抓取 → 邮箱或社媒链接 (X/LinkedIn 等) — 任一可得即通过 → 都无 →
    不订阅 (宁缺勿假 — 订阅了也产不出邮件/触达 — 白占额度)。

    3.2 (2026-09-02 audit 修复): 原实现只返回布尔 — 探测结果即弃 — A1
    每草稿重扫官网 (弱重扫)。改为返回结构化结果 {email, socials, via} —
    登记时落库 subscriptions.email + social_accounts — A1 先查库命中免重扫。
    """
    url = (c.get("url") or "").strip()
    if not url:
        return {}
    try:
        import importlib.util as _iu
        import os as _os
        _here = _os.path.dirname(_os.path.abspath(__file__))
        _spec = _iu.spec_from_file_location(
            "email_screen_cases", _os.path.join(_here, "email_screen_cases.py"))
        _es = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(_es)
        paths = ["/", "/contact", "/contact-us", "/privacy", "/about"]
        # 邮箱探测 (多路径 — 2026-09-02 修 — 与 email_screen._probe 同逻辑)
        email, via = "", ""
        r = _es._probe(url, paths, use_llm=False)
        if r.get("emails"):
            email = r["emails"][0]
            via = r.get("via", "regex")
        # 社媒探测 (无邮箱时 — 任一可得即通过 — 登记存 social_accounts)
        socials = []
        if not email:
            rs = _es._social_probe(url, paths, use_llm=False)
            socials = rs.get("social", []) or []
        if email or socials:
            return {"email": email, "via": via, "socials": socials,
                    "page": r.get("page", "/") if email else "/"}
        return {}
    except Exception as e:  # noqa: BLE001
        # P3 卫生 (2026-09-03): 原宽 except 静默 skip — 系统性探测故障
        # (网络/限流/代码) 不可见 — decisions 留痕 (rereview observation)
        try:
            import sqlite3 as _sq
            _c = _sq.connect(DB)
            _c.execute(
                "INSERT INTO decisions (action, entity_id, source, verdict, "
                "reason, created_at) VALUES (?,?,?,?,?,?)",
                ("官网探测失败", str(c.get("name"))[:120], "casebase_launcher",
                 "fail", f"{type(e).__name__}: {str(e)[:100]}",
                 time.strftime("%Y-%m-%d %H:%M:%S")))
            _c.commit()
            _c.close()
        except Exception:  # noqa: BLE001 — 留痕失败不阻断
            pass
        # 探测失败 (网络/限流) — 保守跳过 (不阻塞 launcher — 下轮再试)
        return {}


def _already_subscribed(conn, name: str) -> bool:
    """已订阅/已登记过滤 — name 出现在 product_subs.product 或
    subscriptions.case_name 前缀。"""
    import os
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
    from vibedollar_v2.pipeline.db import db_conn
    try:
        pg = db_conn()
        r = pg.execute(
            "SELECT 1 FROM product_subs WHERE product LIKE ? LIMIT 1",
            (name[:30] + "%",)).fetchone()
        pg.close()
        if r:
            return True
    except Exception:  # noqa: BLE001
        pass
    r2 = conn.execute(
        "SELECT 1 FROM subscriptions WHERE case_name LIKE ? LIMIT 1",
        (name[:20] + "%",)).fetchone()
    return bool(r2)


def _build_desc(c) -> str:
    """组装 ≥20 词描述 (≤4000 字符)。

    2026-09-01 用户定调: 用【官网提取的产品描述】— 泛案例描述 → 词表泛化
    → 候选弱信号 → A1 判真 relevant 0。官网 tagline = 产品真实定位/痛点
    语言 (fetch_product_desc — 按产品名猜域名抓 og:description) — 词表聚焦。
    官网抓取失败/过短 → 回退案例库描述 (宁缺勿猜 — <20 词由挑选层跳过)。"""
    # ① 官网定位优先 (聚焦)
    site = ""
    try:
        from vibedollar_v2.pipeline.desc_fetch import fetch_product_desc
        site = (fetch_product_desc(c["name"]) or "").strip()
    except Exception:  # noqa: BLE001
        site = ""
    if site:
        desc = site
        if c["description"]:
            desc += " " + c["description"]  # 官网定位 + 案例库细节补足
        if len(desc.split()) >= 20:
            return desc[:4000]
    # ② 回退: name: + tagline + description (name 后加 ":" — 按 ":" 截产品名)
    parts = [c["name"] + ":"]
    if c["tagline"]:
        parts.append(c["tagline"])
    if c["description"]:
        parts.append(c["description"])
    desc = " ".join(parts)
    return desc[:4000]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="真实执行 (登记+触发订阅)")
    ap.add_argument("--dry-run", action="store_true", help="只看候选不执行")
    ap.add_argument("--n", type=int, default=3, help="本次建几个订阅 (默认 3)")
    args = ap.parse_args()

    if not args.run and not args.dry_run:
        print("用法: --run 或 --dry-run")
        return

    cases = _load_cases()
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    # 过滤
    cands = []
    for c in cases:
        if c["is_competitor"]:
            continue
        if _already_subscribed(conn, c["name"]):
            continue
        cands.append(c)

    # 挑选: 描述完整优先 (词数降序 — 组装 ≥20 词前提)
    # 2026-08-31 review: <20 词案例**跳过不订阅** (宁缺勿猜 — 原实现
    # 兜底补通用话术 "Independent software product..." — 词表生成基于
    # 通用话术 → 订阅搜索跑偏全噪音 — 宁可少订阅不可假订阅)
    cands = [c for c in cands if c["words"] >= 20]
    cands.sort(key=lambda c: c["words"], reverse=True)
    # 2026-09-02 用户指正: 无邮箱/社媒不订阅 — 前置探测 (官网抓取 — 逐
    # 个探测 picks 数 — 不通过的剔除 — 不足补位下轮)
    # 3.2 (2026-09-02 audit 修复): 探测结果落库 (email/socials) — 不再即弃
    # R-15 (2026-09-02 rereview): cold 轨 = 敲门砖邮件轨 — 社媒-only (无
    # email) 案例不注册 cold 订阅 (A1 无邮箱永不出 draft → B4 永不释放 →
    # 永久占额度白领候选 — 14 cold 全退订复发路径)。社媒账号仍落
    # social_accounts (社交触达数据底座 — 待社交渠道启用)。
    picks = []
    for c in cands:
        if len(picks) >= args.n:
            break
        contact = _probe_contact(c)
        if not contact:
            print(f"  ⏭️ {c['name']}: 无邮箱/社媒 (官网探测) — 不订阅")
            continue
        if not contact.get("email"):
            print(f"  ⏭️ {c['name']}: 仅社媒无邮箱 (cold 轨需邮箱) — "
                  f"社媒 {len(contact.get('socials', []))} 个落目录不订阅")
            # 社媒账号仍落 social_accounts (社交触达数据底座)
            if contact.get("socials"):
                try:
                    _now_s = time.strftime("%Y-%m-%d %H:%M:%S")
                    for _s in contact["socials"]:
                        conn.execute(
                            "INSERT OR IGNORE INTO social_accounts "
                            "(case_name, platform, handle, url, source_page, "
                            "via, created_at) VALUES (?,?,?,?,?,?,?)",
                            (c["name"], _s.get("platform", ""),
                             _s.get("handle", ""), _s.get("url", ""), "/",
                             contact.get("via", "regex"), _now_s))
                    conn.commit()
                except Exception:  # noqa: BLE001
                    pass
            continue
        c["contact"] = contact
        picks.append(c)
    if len(picks) < args.n:
        print(f"  ⚠️ 探测后仅 {len(picks)} 个可达 (阈值 {args.n} — 下轮补)")

    print(f"案例库 {len(cases)} | 过滤后候选 {len(cands)} | 本次选 {len(picks)}")
    if args.dry_run:
        for c in picks:
            print(f"  [dry] {c['name']} ({c['words']} 词) — "
                  f"邮箱 {c['contact'].get('email') or '无'}"
                  f" | 社媒 {len(c['contact'].get('socials', []))} 个")
        conn.close()
        return

    # 登记 + 触发
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    made = 0
    for c in picks:
        desc = _build_desc(c)
        email = c["contact"].get("email", "")
        conn.execute(
            "INSERT INTO subscriptions (case_name, email, status, created_at, "
            "updated_at) VALUES (?,?,?,?,?)",
            (desc, email, "采集中", now, now))
        # 3.2: 社媒落库 social_accounts (社交触达数据底座 — 与 email_screen
        # --social 同表同格式 — case_name 用产品名对齐 — A1/社交轨直接消费)
        socials = c["contact"].get("socials", [])
        if socials:
            try:
                for s in socials:
                    conn.execute(
                        "INSERT OR IGNORE INTO social_accounts "
                        "(case_name, platform, handle, url, source_page, via, "
                        "created_at) VALUES (?,?,?,?,?,?,?)",
                        (c["name"], s.get("platform", ""), s.get("handle", ""),
                         s.get("url", ""), c["contact"].get("page", "/"),
                         c["contact"].get("via", "regex"), now))
            except Exception as _e:  # noqa: BLE001
                print(f"  ⚠️ social_accounts 写入失败: {str(_e)[:50]}")
        made += 1
        if email:
            _tag = f"邮箱 {email}"
        else:
            _tag = f"社媒 {len(socials)} 个 (无邮箱)"
        print(f"  ✅ 登记 {c['name']} (采集中 — {c['words']} 词描述 — {_tag})")
    conn.commit()
    conn.close()
    print(f"登记 {made} 条 — 触发 sub_operator 订阅链...")

    if made:
        r = subprocess.run(
            ["/opt/vibedollar/venv/bin/python",
             os.path.join(HERE, "sub_operator.py"), "--subscribe"],
            capture_output=True, text=True, timeout=540)  # 2026-09-02: 订阅链限速
        print(r.stdout[-500:] if r.stdout else r.stderr[-400:])
    print("完成")


if __name__ == "__main__":
    main()
