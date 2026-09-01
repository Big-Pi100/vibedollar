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
     "desc": "首页 H1 (核心需求词覆盖)"},
    {"file": "index.html", "loc": "og:description", "anchor": 'property="og:description"',
     "desc": "首页 meta 描述 (SEO 摘要)"},
    {"file": "llms.txt", "loc": "header", "anchor": "# vibedollar",
     "desc": "llms.txt 首段 (AI 摘要)"},
    {"file": "pricing.html", "loc": "h1", "anchor": "<h1",
     "desc": "定价页 H1"},
    {"file": "about.html", "loc": "h1", "anchor": "<h1",
     "desc": "关于页 H1"},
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


def _llm(kws: list[dict], uncovered: list[str], target: dict) -> str:
    """LLM 生成指定位置的优化建议 (需求语言 — 词表带命中数 — LLM 数据
    驱动优先高命中词 — 2026-09-01 用户要求)。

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
    key = ""
    env_path = os.path.join(ROOT, ".env")
    if os.path.exists(env_path):
        for line in open(env_path, encoding="utf-8"):
            line = line.strip()
            if line.startswith("DEEPSEEK_API_KEY="):
                key = line.split("=", 1)[1]
    if not key:
        key = os.getenv("DEEPSEEK_API_KEY", "")
    prompt = (
        "你是官网文案优化师。用【Reddit 真实需求语言】(给定词表 — 潜在"
        "客户在论坛上说的话) 优化官网文案。\n"
        "要求: ①植入需求词但要自然 (非关键词堆砌) ②不写营销空话 ③禁止"
        "em dash (—) ④输出纯文案 (无 HTML 标签)\n"
        f"目标位置: {target['desc']} ({target['file']} 的 {target['loc']})\n"
        f"需求词表 (词: 候选帖命中数 — 优先用高命中词): "
        + ", ".join(f"{k['kw']} ({k['hit']})" for k in kws[:8]) + "\n"
        f"当前文案未覆盖的需求词: {', '.join(uncovered[:5]) or '无'}\n"
        "输出: 建议文案 (80-160 字符英文) + 一句话理由 (用 | 分隔)")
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


def _gen() -> str:
    """生成建议文件 (待审)。"""
    kws = _kws()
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
        suggested = _llm(kws, uncovered, t)
        issues = _humanizer(suggested)
        # 引用词带命中数 (2026-09-01 用户要求: 展示引用统计)
        _refs = [{"kw": k["kw"], "hit": k["hit"]} for k in kws[:6]]
        sugg.append({
            "file": t["file"], "loc": t["loc"], "anchor": t["anchor"],
            "desc": t["desc"], "current": current,
            "suggested": suggested.split("|")[0].strip(),
            "reason": (suggested.split("|")[1].strip() if "|" in suggested else ""),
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
    txt = open(path, encoding="utf-8").read()
    m = re.search(re.escape(anchor) + r"[^>]*>([^<]{10,200})", txt)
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
    for s in approved:
        p = os.path.join(SITE, s["file"])
        if not os.path.exists(p):
            continue
        txt = open(p, encoding="utf-8").read()
        # 备份
        with open(os.path.join(bak, s["file"]), "w", encoding="utf-8") as f:
            f.write(txt)
        # 替换 anchor 后的首个文案片段
        m = re.search(re.escape(s["anchor"]) + r"[^>]*>([^<]{10,200})", txt)
        if m:
            new = txt[:m.start(1)] + s["suggested"] + txt[m.end(1):]
            with open(p, "w", encoding="utf-8") as f:
                f.write(new)
            n += 1
            print(f"  ✅ {s['file']} {s['loc']} 已应用")
        else:
            print(f"  ⚠️ {s['file']} {s['loc']} 未找到锚点")
    print(f"应用 {n} 条 — 备份在 {bak}/ — 公网刷新即生效 (VPS 原地)")
    return n


def _purify(top_n: int = 40) -> int:
    """⓪ 词表净化 (2026-09-01 用户定调): hit_count 客观频次含噪音 —
    LLM 相关性过滤 — 命中但判与产品不相关 → 剔除 (removed_at) —
    B5/A3/A1 共用有效词表 (入口净化)。"""
    kws = _kws(pid=139, limit=top_n)
    if not kws:
        print("无 active 词")
        return 0
    import requests
    _moved = False
    if HERE in sys.path:
        sys.path.remove(HERE)
        _moved = True
    try:
        import requests
    finally:
        if _moved:
            sys.path.insert(0, HERE)
    key = ""
    env_path = os.path.join(ROOT, ".env")
    if os.path.exists(env_path):
        for line in open(env_path, encoding="utf-8"):
            line = line.strip()
            if line.startswith("DEEPSEEK_API_KEY="):
                key = line.split("=", 1)[1]
    if not key:
        key = os.getenv("DEEPSEEK_API_KEY", "")
    prompt = (
        "你是 Reddit 营销词表净化器。产品: vibedollar — 从 Reddit 帖子找"
        "潜在客户线索的 SaaS 工具 (客户用产品描述订阅 — 自动匹配 Reddit 上"
        "正在找类似产品的人)。\n"
        "判断每个关键词是否与该产品【直接相关】(是潜在客户搜索/表达需求的"
        "话 — 与 Reddit 客户开发/线索挖掘/需求信号相关)。\n"
        "不相关 = 泛行业词/与产品无关/歧义词。\n"
        '只输出 JSON 数组: [{"kw": "...", "verdict": "keep|drop", "reason": "简短"}]'
    )
    lines = "\n".join(f"- {k['kw']} (hit={k['hit']})" for k in kws)
    r = requests.post(
        "https://api.deepseek.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": "deepseek-chat", "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": lines},
        ], "max_tokens": 1200, "temperature": 0.2},
        timeout=120)
    verdicts = {}
    try:
        import json as _json
        import re as _re
        data = r.json()["choices"][0]["message"]["content"] or ""
        data = data.strip()
        # 容错: 去掉 ```json / ``` 代码块包裹 (LLM 偶发 markdown 返回)
        m = _re.search(r"\[.*\]", data, _re.S)
        if m:
            data = m.group(0)
        try:
            arr = _json.loads(data) if data.startswith("[") else []
            for j in arr:
                if isinstance(j, dict) and j.get("kw"):
                    verdicts[str(j["kw"])] = j.get("verdict")
        except Exception:  # noqa: BLE001
            # 2026-09-01: 整段失败 → 逐行容错 (LLM 偶发尾行非法/引号未闭)
            for _line in data.splitlines():
                _s = _line.strip()
                if not _s.startswith("{"):
                    continue
                try:
                    j = _json.loads(_s.rstrip(","))
                    if isinstance(j, dict) and j.get("kw"):
                        verdicts[str(j["kw"])] = j.get("verdict")
                except Exception:  # noqa: BLE001
                    continue
    except Exception as _e:  # noqa: BLE001
        print(f"  ⚠️ 解析异常: {str(_e)[:80]} (data前80: {str(data)[:80]})")
    if not verdicts:
        print("LLM 判定解析失败 — 未净化")
        return 0
    drop = [k for k in kws if verdicts.get(k["kw"]) == "drop"]
    keep = [k for k in kws if verdicts.get(k["kw"]) != "drop"]
    if drop:
        pg = _pg()
        for k in drop:
            pg.execute(
                "UPDATE product_keywords SET removed_at=%s, status='removed' "
                "WHERE product_id=139 AND kw=%s AND status='active'",
                (time.strftime("%Y-%m-%d %H:%M:%S"), k["kw"]))
        pg.commit()
        pg.close()
    print(f"⓪ 净化: {len(kws)} 词 → 保留 {len(keep)} / 剔除 {len(drop)}")
    for k in drop:
        print(f"  ✗ 剔除: {k['kw']} (hit={k['hit']})")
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
