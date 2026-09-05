#!/usr/bin/env python3
"""B5 官网优化执行器 site_kw_optimizer.py — 半自动 + 审批 (2026-09-01)。

设计 (主文档 §五 B5 — 用户定调 09-01: 审批流程 — 不自动改生产):
  词表 (sub278 hit_count 需求词) → 检测 site 文案未覆盖词 → LLM 生成
  优化建议 (title/H1/FAQ/llms/段落 — 需求语言) → humanizer 标记 →
  输出待审建议文件 (marketing/site-kw-suggestions-{date}.json) →
  人工审阅 → --apply 应用 (deploy 由 site 原地修改 + 备份 — 生产资产
  不自动改)。

用法 (VPS):
  python scripts/site_kw_optimizer.py --gen      # 生成建议文件 (待审)
  python scripts/site_kw_optimizer.py --apply    # 应用已批准的建议
  python scripts/site_kw_optimizer.py --show     # 显示当前建议
"""
import argparse
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

SITE = os.path.join(ROOT, "site")
SUGG_DIR = os.path.join(ROOT, "marketing", "site-kw-suggestions")
TOP_N = 12  # 词表取 top N

# 待优化位置 (文件 → 要检测/建议的文案片段锚点)
TARGETS = [
    {"file": "index.html", "loc": "h1", "anchor": "<h1",
     "desc": "首页 H1",
     "usage": "首页核心标题 — SEO 权重最高 — 访客第一眼 + 搜索引擎收录 — 一句话品牌价值 (40-60 字符)"},
    {"file": "index.html", "loc": "og:description", "anchor": 'property="og:description"',
     "desc": "首页 meta 描述",
     "usage": "SEO 摘要 — 搜索结果展示片段 — 125 字符内 — 完整价值句含收益"},
    {"file": "llms.txt", "loc": "header", "anchor": "# vibedollar",
     "desc": "llms.txt 首段",
     "usage": "AI 爬虫读的站点摘要 — GEO 关键 — 事实性 + 用途 (产品做什么/给谁用) 100-200 字符"},
    {"file": "pricing.html", "loc": "h1", "anchor": "<h1",
     "desc": "定价页 H1",
     "usage": "定价页标题 — 转化导向 — 明确价值锚点"},
    {"file": "about.html", "loc": "h1", "anchor": "<h1",
     "desc": "关于页 H1",
     "usage": "品牌介绍标题 — 信任建立 — 一句话说清产品使命/差异"},
]


def _pg():
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
    from vibedollar_v2.pipeline.db import db_conn
    return db_conn()


def _kws(pid: int = 139, limit: int | None = None) -> list[dict]:
    """sub278 词表 — active + hit_count 排序。"""
    pg = _pg()
    rows = pg.execute(
        "SELECT kw, hit_count FROM product_keywords "
        "WHERE product_id=%s AND status='active' "
        "ORDER BY hit_count DESC, kw LIMIT %s", (pid, limit or TOP_N)).fetchall()
    pg.close()
    return [{"kw": r["kw"], "hit": r["hit_count"]} for r in rows]


def _read_site_text() -> str:
    """site 全部可读文本 (用于未覆盖词检测)。"""
    parts = []
    for f in ("index.html", "llms.txt", "pricing.html", "about.html"):
        p = os.path.join(SITE, f)
        if os.path.exists(p):
            txt = open(p, encoding="utf-8").read()
            txt = re.sub(r"<[^>]+>", " ", txt)
            txt = re.sub(r"\s+", " ", txt)
            parts.append(txt)
    return " ".join(parts)


def _humanizer(s: str) -> list[str]:
    issues = []
    if s.count("—") > 0:
        issues.append(f"em dash {s.count('—')} 个")
    for pat in ("In conclusion", "Furthermore", "Moreover", "In today's",
                "delve", "testament", "game-changer", "unlock"):
        if pat in s:
            issues.append(f"AI 措辞: '{pat}'")
    return issues


def _llm(kws: list[dict], uncovered: list[str], target: dict,
         prod_intro: str = "", seo: str = "", rejected: list[str] | None = None) -> str:
    """LLM 生成指定位置的优化建议 (需求语言 — 词表带命中数 + 产品介绍
    + SEO/GEO 数据 — 2026-09-01 用户指正: 写价值主张需要知道产品)。

    内联 DeepSeek 直调 (email_drafter 同通道 — 但独立实现 — 绕开
    scripts/inspect.py 遮蔽标准库 + 同目录 import 的两难)。"""
    # 防遮蔽: requests→typing→inspect — scripts/inspect.py 遮蔽 — import 前移除
    _moved = False
    if HERE in sys.path:
        sys.path.remove(HERE)
        _moved = True
    try:
        import requests
    finally:
        if _moved:
            sys.path.insert(0, HERE)
    # key (2026-09-05 P3c): 营销专用 VIBEDOLLAR_MKT_DEEPSEEK_KEY 优先 —
    # 回退产品默认 DEEPSEEK_API_KEY (兼容)
    key = os.getenv("VIBEDOLLAR_MKT_DEEPSEEK_KEY", "")
    env_path = os.path.join(ROOT, ".env")
    if not key and os.path.exists(env_path):
        for line in open(env_path, encoding="utf-8"):
            line = line.strip()
            if line.startswith("VIBEDOLLAR_MKT_DEEPSEEK_KEY="):
                key = line.split("=", 1)[1]
                break
    if not key and os.path.exists(env_path):
        for line in open(env_path, encoding="utf-8"):
            line = line.strip()
            if line.startswith("DEEPSEEK_API_KEY="):
                key = line.split("=", 1)[1]
                break
    if not key:
        key = os.getenv("DEEPSEEK_API_KEY", "")
    prompt = (
        "你是官网文案优化师。优化 vibedollar 官网文案 — 一句话价值主张"
        "风格 (不是功能列表)。\n"
        "风格: 一句话价值主张 — 像创始人跟潜在客户说话 — 口语自然 — "
        "不正式不营销腔 — 直接戳中'客户正在找你'这件事。\n"
        "硬要求 (2026-09-01 句式差异化 — 防 LLM 抄示例):\n"
        "  ① 每个位置用【独立原创句式】— 5 个位置至少 4 种不同结构 — "
        "禁止重复相同句子 (即使微调换词也算重复)\n"
        "  ② 一句话价值主张 (为什么用 vibedollar) — 禁止功能动作列表 "
        "('find X, spot Y' 句式)\n"
        "  ③ 从需求词表选 1-2 个核心词自然融入 (不堆砌)\n"
        "  ④ 长度 40-80 字符 (H1 理想 40-60)\n"
        "  ⑤ 禁止 em dash (—) / 无营销空话 / 无 AI 味措辞 (unlock, "
        "seamless, game-changer 等)\n"
        f"目标位置: {target['desc']} ({target['file']} 的 {target['loc']})\n"
        + (f"位置用途: {target.get('usage', '')}\n" if target.get('usage') else "")
        + (f"产品介绍: {prod_intro}\n" if prod_intro else "")
        + (f"SEO/GEO 现状: {seo}\n" if seo else "")
        + (f"被拒过的建议 (该位置 — 不要重复类似): {rejected}\n" if rejected else "")
        + f"需求词表 (可选植入 — 选 1-2 个最自然的): "
        + ", ".join(f"{k['kw']} ({k['hit']})" for k in kws[:8]) + "\n"
        "只输出 JSON (无其他内容/无 markdown 标记/无中文标签): "
        '{"suggested": "建议文案 (纯英文一句话)", "reason": "一句话理由 (可中文)"}')
    r = requests.post(
        "https://api.deepseek.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": "deepseek-chat", "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": ""},
        ], "max_tokens": 600, "temperature": 0.7},
        timeout=90)
    try:
        return (r.json()["choices"][0]["message"]["content"] or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _rejected_examples() -> dict:
    """拒绝反馈 (2026-09-01): 读上次建议文件的'已拒绝'条目 — 按位置 →
    下次 _gen 作为反例注入 LLM (该位置避免重复被拒风格)。"""
    import glob as _g
    fs = _g.glob("/opt/vibedollar/marketing/site-kw-suggestions/*.json")
    if not fs:
        return {}
    try:
        data = json.load(open(sorted(fs)[-1], encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for x in data:
        if x.get("status") == "已拒绝" and x.get("suggested"):
            key = f"{x.get('file')}:{x.get('loc')}"
            out.setdefault(key, []).append(x["suggested"])
    return out


def _product_intro() -> str:
    """vibedollar 产品介绍 (sub278 product 描述 — LLM 写价值主张的依据)。"""
    pg = _pg()
    r = pg.execute(
        "SELECT product FROM product_subs WHERE id=278").fetchone()
    pg.close()
    return str(r["product"][:400]) if r else ""


def _seo_geo_data() -> str:
    """SEO/GEO 数据 (2026-09-01 补 — 词级 Reddit 需求热度 — post_store
    实时统计 — 优化 LLM 知道词的市场热度 — 不依赖外部 JSON 源)。"""
    try:
        pg = _pg()
        rows = pg.execute(
            "SELECT kw, COUNT(*) AS n, COALESCE(AVG(score),0) AS avg_score "
            "FROM post_store WHERE kw IS NOT NULL AND kw != '' "
            "GROUP BY kw ORDER BY n DESC LIMIT 8").fetchall()
        pg.close()
        if not rows:
            return ""
        parts = [f"{r['kw']} (帖{r['n']}·均热{r['avg_score']:.0f})" for r in rows]
        return "Reddit 需求热度 top: " + ", ".join(parts)
    except Exception:  # noqa: BLE001
        return ""


def _filter_by_feedback(kws: list[dict]) -> list[dict]:
    """评分相关率过滤 (2026-09-01 — 与 --purify/kw_effect 同源 — 统一
    共享 helper — 不调 LLM): 评过 ≥3 次且相关率 <30% 的词剔除。"""
    import importlib.util as _iu
    _spec = _iu.spec_from_file_location("kw_effect", os.path.join(HERE, "kw_effect.py"))
    _m = _iu.module_from_spec(_spec)
    _spec.loader.exec_module(_m)
    bad = _m.low_rel_kws()
    if not bad:
        return kws
    _d = [k for k in kws if k["kw"] in bad]
    if _d:
        print(f"  ⓪ 词效过滤: 剔除 {len(_d)} 词 "
              f"({' / '.join(k['kw'] for k in _d[:4])}{'...' if len(_d) > 4 else ''})")
    return [k for k in kws if k["kw"] not in bad]


def _gen() -> str:
    """生成建议文件 (待审)。

    2026-09-01 修正 (用户指正): 输入 = hit_count 排序 + 【评分相关率过滤】
    (scoring_feedback 统计 — 评过 ≥3 次相关率 <30% 的词剔除 — 与 --purify
    同源 — 不调 LLM) — 有效词表才提交官网优化。"""
    kws = _kws()
    kws = _filter_by_feedback(kws)
    text = _read_site_text()
    uncovered = [k["kw"] for k in kws
                 if not any(w in text for w in k["kw"].split())]
    kws_str = [k["kw"] for k in kws]
    sugg = []
    for t in TARGETS:
        p = os.path.join(SITE, t["file"])
        if not os.path.exists(p):
            continue
        current = _read_target(p, t["anchor"])
        if not current:
            continue
        _prod = _product_intro()
        _seo = _seo_geo_data()
        _rej = _rejected_examples().get(f"{t['file']}:{t['loc']}", [])
        suggested = _llm(kws, uncovered, t, _prod, _seo, _rej)
        issues = _humanizer(suggested)
        # 引用词带命中数 (2026-09-01 用户要求: 展示引用统计)
        _refs = [{"kw": k["kw"], "hit": k["hit"]} for k in kws[:6]]
        _sug, _reason = "", ""
        try:
            import json as _j
            import re as _re  # 2026-09-01: 模块级只有 import re — _re 别名缺失
            _m = _re.search(r"\{.*\}", suggested or "", _re.S)
            if _m:
                _d = _j.loads(_m.group(0))
                _sug = str(_d.get("suggested") or "").strip()
                _reason = str(_d.get("reason") or "").strip()
        except Exception:  # noqa: BLE001
            _sug, _reason = "", ""
        # 清理残留 (markdown 加粗/中文前缀/首字母小写)
        if _sug:
            for _pfx in ("**建议文案**", "建议文案：", "建议文案:", "Suggestion:",
                         "Suggested text:", "Suggested:", "**"):
                if _sug.startswith(_pfx):
                    _sug = _sug[len(_pfx):].strip(" *").strip()
                    break
            _sug = _sug[0].upper() + _sug[1:] if _sug else _sug
        if _reason:
            _reason = _reason.strip(" *")
        sugg.append({
            "file": t["file"], "loc": t["loc"], "anchor": t["anchor"],
            "desc": t["desc"], "current": current,
            "suggested": _sug,
            "reason": _reason,
            "issues": issues,
            "refs": _refs, "kws": uncovered[:5],
            "status": "待审", "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
    os.makedirs(SUGG_DIR, exist_ok=True)
    fname = os.path.join(SUGG_DIR, f"site-kw-suggestions-{time.strftime('%Y%m%d')}.json")
    with open(fname, "w", encoding="utf-8") as f:
        json.dump(sugg, f, ensure_ascii=False, indent=2)
    print(f"生成建议 {len(sugg)} 条 → {fname} (待审)")
    return fname


def _read_target(path: str, anchor: str) -> str:
    """提取当前位置文案 — 2026-09-01 修复: ①meta 类型 (og:description —
    content="..." 属性) ②短文本 (h1 'Pricing' 7 字符 — 原 {10,200} 要求
    ≥10 跳过 — 放宽 {5,200})。"""
    txt = open(path, encoding="utf-8").read()
    # ① meta 类型: property="..." content="..."
    m = re.search(re.escape(anchor) + r'[^>]*content="([^"]+)"', txt)
    if m:
        return m.group(1).strip()
    # ② 元素文本 (放宽 5-200)
    m = re.search(re.escape(anchor) + r"[^>]*>([^<]{5,200})", txt)
    return m.group(1).strip() if m else ""


def _show() -> None:
    fname = _latest()
    if not fname:
        print("无建议文件 — 先 --gen")
        return
    sugg = json.load(open(fname, encoding="utf-8"))
    for s in sugg:
        print(f"[{s['status']}] {s['file']} {s['loc']}: {s['desc']}")
        print(f"  当前: {s['current'][:80]}")
        print(f"  建议: {s['suggested'][:80]}" + (f"  ⚠️{'; '.join(s['issues'])}" if s["issues"] else ""))
        print()


def _latest() -> str:
    import glob
    files = sorted(glob.glob(os.path.join(SUGG_DIR, "*.json")))
    return files[-1] if files else ""


def _apply() -> int:
    """应用建议 (人工批准后): 替换 site 文案 + 备份。生产资产 — 只改
    建议文件里 status=已批准 的条目。"""
    fname = _latest()
    if not fname:
        print("无建议文件")
        return 0
    sugg = json.load(open(fname, encoding="utf-8"))
    approved = [s for s in sugg if s["status"] == "已批准"]
    if not approved:
        print(f"无已批准建议 ({len(sugg)} 条待审 — 人工改 status='已批准' 后再 --apply)")
        return 0
    bak = os.path.join(ROOT, "marketing", "site-kw-bak")
    os.makedirs(bak, exist_ok=True)
    n = 0
    _blocked = 0
    for s in approved:
        # 2026-09-01 em dash 硬闸 (用户定调): 含 em dash 的建议拒绝应用
        # (about h1 带 em dash 上线教训) — 人工修正后重新批准
        if "—" in str(s.get("suggested") or ""):
            print(f"  ⛔ {s['file']} {s['loc']} 含 em dash — 拒绝应用 "
                  f"(人工修正建议文案后重新批准)")
            _blocked += 1
            continue
        p = os.path.join(SITE, s["file"])
        if not os.path.exists(p):
            continue
        txt = open(p, encoding="utf-8").read()
        # 备份
        with open(os.path.join(bak, s["file"]), "w", encoding="utf-8") as f:
            f.write(txt)
        # 替换 (2026-09-01 与 _read_target 同款修复: meta content= 属性 +
        # 短文本 {5,200} — og:description/pricing h1 原未找到锚点)
        _new = None
        m = re.search(re.escape(s["anchor"]) + r'[^>]*content="([^"]+)"', txt)
        if m:
            _new = txt[:m.start(1)] + s["suggested"] + txt[m.end(1):]
        else:
            m = re.search(re.escape(s["anchor"]) + r"[^>]*>([^<]{5,200})", txt)
            if m:
                _new = txt[:m.start(1)] + s["suggested"] + txt[m.end(1):]
        if _new is not None:
            with open(p, "w", encoding="utf-8") as f:
                f.write(_new)
            n += 1
            print(f"  ✅ {s['file']} {s['loc']} 已应用")
        else:
            print(f"  ⚠️ {s['file']} {s['loc']} 未找到锚点")
    print(f"应用 {n} 条 — 备份在 {bak}/ — 公网刷新即生效 (VPS 原地)")
    if n:
        _record_baseline(approved)
    return n


def _record_baseline(approved: list[dict]) -> None:
    """#27 (2026-09-01): 应用时记录基线 — metrics sitekw_applied
    (应用页面当前 bot 抓取 + 引用词 + applied_at) — 7 天回读对比用。"""
    import json as _j
    _pages = {"/": "home", "/llms.txt": "llms", "/pricing.html": "pricing",
              "/about.html": "about"}
    _crawl = {}
    _f = "/var/log/nginx/access.log"
    _bots = ("Googlebot", "GPTBot", "ClaudeBot", "PerplexityBot")
    if os.path.exists(_f):
        for _l in open(_f, errors="ignore"):
            if not any(_b in _l for _b in _bots):
                continue
            try:
                _path = _l.split('"')[1].split(" ")[1] if '"' in _l else ""
            except Exception:  # noqa: BLE001
                continue
            for _p, _k in _pages.items():
                if _path == _p:
                    _crawl[_k] = _crawl.get(_k, 0) + 1
    _refs = []
    for s in approved:
        for r in (s.get("refs") or []):
            if r.get("kw") not in _refs:
                _refs.append(r.get("kw"))
    _v = _j.dumps({"applied_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "pages_crawl": _crawl, "refs": _refs,
                   "n": len(approved)}, ensure_ascii=False)
    try:
        from marketing_db import connect as _c
        conn = _c()
        conn.execute("INSERT OR REPLACE INTO metrics (date, key, value, created_at) "
                     "VALUES (?,?,?,?)",
                     (time.strftime("%Y-%m-%d"), "sitekw_applied", _v,
                      time.strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()
        conn.close()
        print(f"  📌 基线已记录 (sitekw_applied — 页面爬虫 {_crawl} — "
              f"引用词 {len(_refs)} 个)")
    except Exception as _e:  # noqa: BLE001
        print(f"  ⚠️ 基线记录失败: {str(_e)[:60]}")


def _purify(top_n: int = 40) -> int:
    """⓪ 词表净化 — 2026-09-01 修正 (用户指正): 词有效性由评分回传
    机制承担 (vibe_submit_score irrelevant → scoring_feedback → daily
    回灌 kw 降权 — 数据驱动) — 不调 LLM 判词 (重叠)。本函数只做
    【评分统计驱动的显式剔除】: 查 scoring_feedback 按词相关率 —
    评过 ≥N 次且相关率 < 阈值 → 剔除 (removed_at — 加速淘汰)。"""
    kws = _kws(pid=139, limit=top_n)
    if not kws:
        print("无 active 词")
        return 0
    # 2026-09-01 修正 (用户指正): 不调 LLM 判词 — 复用评分回传统计
    # (scoring_feedback: kw + user_verdict — daily 回灌已降权) — 显式
    # 剔除: 评过 ≥3 次且相关率 <30% 的词 (数据说话 — 非 LLM 猜)。
    pg = _pg()
    rows = pg.execute(
        "SELECT kw, COUNT(*) AS n, "
        "SUM(CASE WHEN user_verdict='relevant' THEN 1 ELSE 0 END) AS rel "
        "FROM scoring_feedback WHERE kw IS NOT NULL AND kw != '' "
        "GROUP BY kw HAVING COUNT(*) >= 3").fetchall()
    stats = {r["kw"]: (r["rel"] or 0) / r["n"] for r in rows}
    drop = [k for k in kws if k["kw"] in stats and stats[k["kw"]] < 0.3]
    keep = [k for k in kws if k not in drop]
    pg.close()
    if not stats:
        print("⓪ 暂无评分统计 (scoring_feedback <3 次/词) — 等评分回传积累")
        return 0
    if drop:
        pg2 = _pg()
        for k in drop:
            pg2.execute(
                "UPDATE product_keywords SET removed_at=%s, status='removed' "
                "WHERE product_id=139 AND kw=%s AND status='active'",
                (time.strftime("%Y-%m-%d %H:%M:%S"), k["kw"]))
        pg2.commit()
        pg2.close()
    print(f"⓪ 净化: {len(kws)} 词 | 评过统计 {len(stats)} 词 | 相关率<30% 剔除 {len(drop)}")
    for k in drop:
        print(f"  ✗ 剔除: {k['kw']} (hit={k['hit']}, 相关率 {stats[k['kw']]:.0%})")
    return len(drop)


def main():
    # 模块级防遮蔽 (2026-09-01): scripts/inspect.py 遮蔽标准库 inspect —
    # requests 运行时 (post 内部 typing→inspect) 也会触发 — 运行期永久
    # 移除脚本目录 (本脚本只用 ROOT/vibedollar_v2 — 不需要 scripts/ in path)
    if HERE in sys.path:
        sys.path.remove(HERE)
    ap = argparse.ArgumentParser()
    ap.add_argument("--gen", action="store_true", help="生成优化建议 (待审)")
    ap.add_argument("--show", action="store_true", help="显示当前建议")
    ap.add_argument("--apply", action="store_true", help="应用已批准建议")
    ap.add_argument("--purify", action="store_true",
                    help="⓪ 词表净化 — LLM 相关性过滤 (剔除不相关词 — 2026-09-01)")
    args = ap.parse_args()
    if args.gen:
        _gen()
    elif args.purify:
        _purify()
    elif args.apply:
        _apply()
    else:
        _show()


if __name__ == "__main__":
    main()
