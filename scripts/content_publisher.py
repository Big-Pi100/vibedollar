#!/usr/bin/env python3
"""B2 发布器 content_publisher — articles draft → 六-f 全文 → 部署 site/blog。

流程 (设计 P2-B2):
  ① articles 表 status=draft 且有 title 无 body (A3 选题产出)
  ② 六-f 全文生成 (LLM 长文 — 痛点共鸣→误区→共识→验证→CTA — A6 锚定:
     证据帖真实引用)
  ③ humanizer 检查 (em dash 计数 + 简单 AI tell — 报告不硬拦)
  ④ 六-b 抽验 (evidence post_id → Arctic Shift 存活复查 — 被删拦截)
  ⑤ 生成全文 → status='draft' 停 (内容审批闸 2026-08-31 — 不自动发布)
  ⑥ 审批 (控制台 content_approve) → --publish {id} → 生成 HTML +
     gen_blog_index + gen_sitemap + push_indexnow → status='published'

⚠️ 内容审批闸 (2026-08-31 用户指正): 原流程生成→校验→直发公网无审批
   对比邮件链 draft→approved→sent 有闸 — 内容上公网反而无闸 (首页事故
   教训的反面)。改: 默认生成后停 draft (校验照跑 — 不部署) → 控制台
   「内容待审批」队列 → content_approve 触发 --publish (部署链) →
   published; content_reject → rejected (decisions 留痕)。

⚠️ 部署红线 (2026-08-31 首页覆盖事故教训): site/ 部署一律走
   scripts/deploy_site.sh (逐文件指定目标 + tar 备份 + md5 校验 + 公网冒烟)
   — 禁止手写 scp 多文件到同一目录 (blog/index.html 误传 site/ 覆盖首页事故)
   — content_publisher 在 VPS 原地生成 site/blog/ (无 scp — 不碰 index.html 根)

用法:
  python scripts/content_publisher.py [--id N] [--dry-run]   # 生成停 draft
  python scripts/content_publisher.py --publish {id}          # 审批后发布
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
if _here in sys.path:
    sys.path.remove(_here)
    sys.path.append(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

ARTICLE_PROMPT = """你是 SEO 需求文作者。按六-f 方法 (真实需求信号 + 热度二次创作) 写一篇
【产品垂直需求文】——英文 (站点面向海外)。

结构 (六-f 骨架):
  1. 开头痛点共鸣: 引用真实 Reddit 需求 (证据帖 — 不编造)
  2. 误区: 常见错误做法 (基于需求帖痛点)
  3. 共识: 社区验证的好做法 (需求帖反映)
  4. 验证: 数据/信号 (N 个帖在问 — 真实计数)
  5. CTA: vibedollar 软植入 ("We see these requests keep appearing" —
     product = 观察的来源 — 非硬广告)

硬约束:
  - 全英文; 800-1200 词; 禁止使用 em dash (—) — 用逗号/句号代替
  - 【必须】引用至少 2 个给定证据帖 — 用 "r/{subreddit} 的 u/{author}" 形式
    (无 URL — 可核验 — 不引用 = 不合格)
  - 不编造数据/引用; 不写营销空话; 无 AI 味措辞
  - 输出纯 HTML 正文 (h2 分节 + p 段落 — 不含 <html>/<head>)"""


def _gen_article(product: str, title: str, evidence: list[dict],
                 kws: list[str], dry_run: bool) -> str:
    if dry_run:
        return f"<h2>dry-run article</h2><p>{title}</p>"
    from email_drafter import _llm_generate_text, _get_deepseek_key
    _get_deepseek_key()
    ev_lines = "\n".join(
        f"- r/{e.get('subreddit','')} u/{e.get('author','').lstrip('u/')} — \"{e.get('title','')}\""
        for e in evidence[:5])
    ctx = (f"产品: {product}\n标题: {title}\n\n需求证据帖:\n{ev_lines}\n"
           f"\n词表词 (需求语言): {', '.join(kws[:8]) or '—'}\n\n请写文章 (HTML 正文):")
    return _llm_generate_text(ARTICLE_PROMPT, ctx, max_tokens=6000)


def _humanizer_check(body: str) -> list[str]:
    """humanizer 检查 (em dash 计数 + 简单 AI tell — 报告不硬拦)。"""
    issues = []
    em = body.count("—")
    if em > 0:
        issues.append(f"em dash {em} 个 (应为 0)")
    for pat in ("In conclusion", "Furthermore", "Moreover", "In today's",
                "delve", "testament", "game-changer"):
        if pat in body:
            issues.append(f"AI 措辞: '{pat}'")
    return issues


def _a6_anchor_check(body: str, evidence: list[dict]) -> list[str]:
    """A6 数据锚定校验: 正文必须包含【真实证据帖】的 subreddit (≥2)。

    2026-08-31 修复: LLM 会编造伪引用 (r/ProductHunters u/ — 编造标题) —
    校验必须匹配 evidence 里的真实 subreddit — 不是任意 r/ 就算。
    """
    issues = []
    matched = 0
    for e in evidence:
        sub = (e.get("subreddit") or "").strip()
        if sub and f"r/{sub}" in body:
            matched += 1
    if matched < 2:
        issues.append(f"A6 锚定: 真实证据引用仅 {matched}/2 "
                      f"({'/'.join(str(e.get('subreddit')) for e in evidence[:2])})")
    return issues


def _a6_patch(body: str, evidence: list[dict]) -> tuple[str, list[str]]:
    """A6 锚定保底: 真实证据引用不足 → 插入真实证据块 (不编造 — 必然锚定)。
    2026-08-31 review: need 按【真实匹配缺口】算 — 任意 r/ 伪引用不计入
    (LLM 编造 ≥2 伪引用时旧逻辑 need≤0 不插且吞掉 A6 失败 — 文章带伪引用
    发布 — 已修)。"""
    matched = 0
    for e in evidence:
        sub = (e.get("subreddit") or "").strip()
        if sub and f"r/{sub}" in body:
            matched += 1
    need = 2 - matched
    if need <= 0:
        return body, []
    # 补插【未引用】的证据 (review 修复: 旧逻辑 evidence[:need] 可能重复插
    # 已引用条 — 覆盖缺失条仍没补上 — 且返回 [] 掩盖真实缺口)
    missing = [e for e in evidence
               if (e.get("subreddit") or "").strip()
               and f"r/{e['subreddit']}" not in body]
    if not missing:
        return body, _a6_anchor_check(body, evidence)  # 无可用未引用证据 — 诚实报告
    lines = ["<p>People keep asking about this on Reddit:</p><ul>"]
    for e in missing[:need]:
        lines.append(f'<li>r/{e.get("subreddit")} u/{e.get("author","").lstrip("u/")} '
                     f'&mdash; &ldquo;{(e.get("title") or "")[:100]}&rdquo;</li>')
    lines.append("</ul>")
    patch = "\n".join(lines)
    m = re.search(r"(<p>.*?</p>)", body)
    if m:
        body = body.replace(m.group(1), m.group(1) + "\n" + patch, 1)
    else:
        body = patch + "\n" + body
    return body, _a6_anchor_check(body, evidence)  # 补插后复查 — 达标返回 []


def _kw_anchor_check(body: str, kws: list[str]) -> list[str]:
    """A6 词表锚定 (设计 A6 ②): 正文命中 ≥2 词表词 (需求语言 — 防凭空造词)。
    2026-08-31 review 补: 此前只实现证据锚定 (①) — 词表锚定未落地。"""
    if not kws:
        return []  # 无词表 (A3 词表缺失) — 不拦发布 (记录于 decision)
    hits = [k for k in kws if k and k.lower() in body.lower()]
    if len(hits) < 2:
        return [f"A6 词表锚定: 正文词表词命中 {len(hits)}/2 ({', '.join(str(k) for k in kws[:4])})"]
    return []


def _verify_alive(evidence: list[dict]) -> tuple[list[dict], list[dict]]:
    """六-b 抽验: 证据帖存活复查 (Arctic Shift — P0b 通道)。"""
    from sub_selector import check_alive
    pids = [e.get("post_id") for e in evidence if e.get("post_id")]
    if not pids:
        return evidence, []
    alive_map = check_alive(pids)
    ok = [e for e in evidence if alive_map.get(e.get("post_id"), False)]
    dead = [e for e in evidence if not alive_map.get(e.get("post_id"), False)]
    return ok, dead


def _html(title: str, desc: str, body: str, slug: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} | vibedollar</title>
<meta name="description" content="{desc[:150]}">
<link rel="canonical" href="https://vibedollar.net/blog/{slug}/">
<meta property="og:type" content="article">
<meta property="og:url" content="https://vibedollar.net/blog/{slug}/">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc[:150]}">
<meta name="twitter:card" content="summary">
<meta name="twitter:title" content="{title}">
<meta name="twitter:description" content="{desc[:150]}">
</head>
<body>
<article>
<h1>{title}</h1>
{body}
</article>
</body>
</html>
"""


def _publish_article(aid: int, _here: str, ROOT: str, py_exec: str,
                      insert_decision, connect) -> int:
    """内容审批闸 — 审批后发布: 生成 HTML + 索引管线 → published。
    2026-08-31: 控制台 content_approve 触发 — 正文已在 draft 阶段生成
    并过校验 — 此处只部署 (不重生成)。"""
    from marketing_db import connect as _c
    conn = _c()
    r = conn.execute(
        "SELECT * FROM articles WHERE id=? AND status='draft' AND body != ''",
        (aid,)).fetchone()
    conn.close()
    if not r:
        print(f"⛔ 文章 #{aid} 不存在/无正文/非 draft — 拒绝发布")
        return 0
    r = dict(r)
    title, body = r["title"], r["body"]
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60]
    html = _html(title, "Real Reddit demand signals for this product.", body, slug)
    out_dir = os.path.join(ROOT, "site", "blog", slug)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    # 内链注册 (2026-09-01 用户定调 — 文章生命周期自动化①): 发布后自动
    # 加 llms.txt Blog 区 + 首页 footer — 权重传递 (手动补内链是最后一次)
    _register_internal_links(ROOT, slug, title)
    # hot 轨道登记 (2026-09-01 用户定调补 — 已发布文章产品登记 hot 订阅 —
    # mkt_09~10 — 持续供证据给 A3b 滚动更新 — SEO blog 素材)
    _register_hot_subscription(title, slug)
    # 索引管线 (gen_blog_index → gen_sitemap → IndexNow)
    # P3 卫生 (2026-09-03): 原只捕异常不看 returncode — 脚本静默失败仍标 ✅
    # (blog 索引缺篇) — 检查 rc + decisions 留痕 (rereview observation)
    idx_fail: list[str] = []
    for script, name in (("gen_blog_index.py", "blog 索引"),
                         ("gen_sitemap.py", "sitemap"),
                         ("push_indexnow.py", "IndexNow")):
        try:
            p = os.path.join(_here, script)
            rr = subprocess.run([py_exec, p], cwd=ROOT, timeout=120,
                                capture_output=True, text=True)
            if rr.returncode == 0:
                print(f"  ✅ {name} 更新")
            else:
                idx_fail.append(name)
                print(f"  ⚠️ {name} 失败 rc={rr.returncode}: "
                      f"{(rr.stderr or rr.stdout or '')[:80]}")
        except Exception as e:  # noqa: BLE001
            idx_fail.append(name)
            print(f"  ⚠️ {name} 异常: {str(e)[:60]}")
    conn = _c()
    conn.execute("UPDATE articles SET status='published', updated_at=? WHERE id=?",
                 (time.strftime("%Y-%m-%d %H:%M:%S"), aid))
    conn.commit()
    conn.close()
    # 入库 git (2026-09-11 用户定调: git 成为 blog 真源)
    # 服务器上的发布是"直接写站点目录", 而 CI 部署是从 git 出发 —— 如果文章只存在于
    # 服务器, 下一次 CI 部署/任何 rsync 就把它抹掉(2026-08-31 首页覆盖事故同类)。
    # 这一步把本次发布涉及的文件提交并推送; 失败只告警不阻断(文章已经上线)。
    git_ok, git_note = _git_sync_publish(ROOT, slug, aid, title)
    insert_decision("内容发布", str(aid), "content_publisher", "published",
                    f"slug={slug} 审批后发布"
                    + (f" | ⚠️ 索引失败: {','.join(idx_fail)}" if idx_fail else "")
                    + f" | git: {git_note}")
    print(f"✅ #{aid} 已发布: https://vibedollar.net/blog/{slug}/")
    print(f"   git: {git_note}")
    return 1


# 发布后同步进 git 的路径 (相对站点根) —— 与本函数上方实际写的文件一一对应
_PUBLISH_GIT_PATHS = ("site/blog", "site/sitemap.xml", "site/llms.txt", "site/index.html")


def _git_sync_publish(ROOT: str, slug: str, aid: int, title: str) -> tuple[bool, str]:
    """把本次发布的产物提交进 git 仓库并推送 (git 成为 blog 真源)。

    - 仓库路径: VIBE_PUBLISH_REPO, 默认 /opt/vibedollar-ops/git/vibedollar
      (服务器上的站点目录 **不是** git 工作区 —— CI 是 rsync 过来的, 所以单独维护一个克隆)
    - 远端需要一把有写权限的 deploy key (见 docs/content-git-source-of-truth-20260911.md)
    - 任何失败都只返回 False + 原因, 不影响发布本身
    - 设 VIBE_PUBLISH_GIT=0 可临时关闭
    """
    if os.environ.get("VIBE_PUBLISH_GIT", "1") == "0":
        return False, "已按 VIBE_PUBLISH_GIT=0 跳过"
    repo = os.environ.get("VIBE_PUBLISH_REPO", "/opt/vibedollar-ops/git/vibedollar")
    if not os.path.isdir(os.path.join(repo, ".git")):
        return False, f"未找到 git 克隆 {repo} (跳过; 文章已在站点上)"

    def _run(args: list[str], timeout: int = 120) -> tuple[int, str]:
        try:
            rr = subprocess.run(["git"] + args, cwd=repo, timeout=timeout,
                                capture_output=True, text=True)
            return rr.returncode, (rr.stderr or rr.stdout or "").strip()
        except Exception as e:  # noqa: BLE001
            return 1, str(e)[:200]

    # 1) 与远端对齐 (克隆只用于发布, 直接对齐远端最省心)
    rc, out = _run(["fetch", "origin"], 180)
    if rc != 0:
        return False, f"git fetch 失败: {out[:120]}"
    _run(["reset", "--hard", "origin/main"])

    # 2) 把本次发布实际改动的文件从站点目录同步进克隆
    import shutil
    copied = 0
    for rel in _PUBLISH_GIT_PATHS:
        src = os.path.join(ROOT, rel)
        dst = os.path.join(repo, rel)
        if not os.path.exists(src):
            continue
        if os.path.isdir(src):
            shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(src, dst)
            copied += 1
        else:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            copied += 1
    if not copied:
        return False, "站点上没有可同步的文件 (跳过)"

    rc, out = _run(["add", "-A"] + list(_PUBLISH_GIT_PATHS))
    if rc != 0:
        return False, f"git add 失败: {out[:120]}"
    rc, out = _run(["status", "--porcelain"])
    if not out.strip():
        return True, "无差异 (已在 git 中)"
    msg = f"content: publish {slug} (article #{aid})"
    rc, out = _run(["commit", "-m", msg])
    if rc != 0:
        return False, f"git commit 失败: {out[:120]}"
    rc, out = _run(["push", "origin", "HEAD:main"], 180)
    if rc != 0:
        return False, (f"git push 失败(文章已上线, 但没进 git): {out[:140]} "
                       "— 检查 deploy key 是否有写权限")
    return True, f"已提交并推送 ({msg})"


def _register_internal_links(ROOT: str, slug: str, title: str) -> None:
    """文章发布后自动注册内链 (2026-09-01):
      ① llms.txt Blog 区加条目 (AI 爬虫发现 — GEO)
      ② 首页 footer 加最新文章链接 (权重传递 — 每次发布覆盖为最新)
    blog/index 由 gen_blog_index 自动扫描 (已有)。"""
    try:
        # ① llms.txt
        p_llms = os.path.join(ROOT, "site", "llms.txt")
        if os.path.exists(p_llms):
            txt = open(p_llms, encoding="utf-8").read()
            if f"/blog/{slug}/" not in txt:
                line = (f"- [{title}](https://vibedollar.net/blog/{slug}/): "
                        f"Reddit demand signals and real conversations.")
                if "## Blog" in txt:
                    txt = txt.replace("## Blog", f"## Blog\n{line}", 1)
                else:
                    txt += f"\n## Blog\n{line}\n"
                open(p_llms, "w", encoding="utf-8").write(txt)
                print(f"  ✅ llms.txt +{slug}")
        # ② 首页 footer 最新文章
        p_idx = os.path.join(ROOT, "site", "index.html")
        if os.path.exists(p_idx):
            txt = open(p_idx, encoding="utf-8").read()
            if f"/blog/{slug}/" not in txt:
                # 替换 footer 的"最新文章"行 (无则插版权行前)
                pat = re.compile(r'<p><a href="/blog/[^"]*/">[^<]*</a> '
                                 r'&middot; <a href="/blog/">Blog</a>')
                rep = (f'<p><a href="/blog/{slug}/">{title}</a> '
                       '&middot; <a href="/blog/">Blog</a>')
                if pat.search(txt):
                    txt = pat.sub(rep, txt, count=1)
                else:
                    txt = txt.replace(
                        '© 2026 vibedollar.',
                        f'Latest: <a href="/blog/{slug}/">{title}</a> — '
                        '© 2026 vibedollar.', 1)
                open(p_idx, "w", encoding="utf-8").write(txt)
                print(f"  ✅ index footer +{slug}")
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ 内链注册失败: {str(e)[:60]}")


def _register_hot_subscription(title: str, slug: str) -> None:
    """hot 轨道登记 (2026-09-01): 文章发布 → 产品登记 hot 订阅 (mkt_09~10)
    — 持续产生该主题候选 → A3b 需求文滚动更新证据 — 不发邮件。"""
    try:
        # 复用 sub_operator 的 HOT_KEYS (避免重复定义)
        import importlib.util as _iu
        _spec = _iu.spec_from_file_location(
            "sub_operator", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                         "sub_operator.py"))
        _so = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(_so)
        _key = _so.HOT_KEYS[0]  # mkt_09
        from case_sources.material.collector import MaterialCollector
        _mc = MaterialCollector(api_keys=[_key])
        # 产品描述 = 文章主题 (≥20 词 — vibe_subscribe 要求 — 2026-09-01
        # 修: 原 15 词被拒 — 加定位/目标/用途)
        _prod = (f"{title}. Topic research feed collecting real Reddit "
                 "conversations about this subject for ongoing SEO content "
                 "updates and demand evidence.")
        _sub_id = _mc.subscribe(_prod, key=_key)
        if _sub_id:
            # 2026-09-01 修: 脚本目录已移出 (防遮蔽) — marketing_db 同目录 —
            # importlib 从文件加载 (原 from marketing_db import 失败)
            import importlib.util as _iu2
            _mk = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "marketing_db.py")
            _spec2 = _iu2.spec_from_file_location("marketing_db", _mk)
            _mdb = _iu2.module_from_spec(_spec2)
            _spec2.loader.exec_module(_mdb)
            _conn = _mdb.connect()
            _conn.execute(
                "INSERT OR IGNORE INTO subscriptions "
                "(case_name, sub_id, status, created_at, updated_at) "
                "VALUES (?,?,?,?,?)",
                (f"hot_{slug}", int(_sub_id), "候选足",
                 time.strftime("%Y-%m-%d %H:%M:%S"),
                 time.strftime("%Y-%m-%d %H:%M:%S")))
            _conn.commit()
            _conn.close()
            print(f"  🔥 hot 订阅登记: {slug} → sub {_sub_id} (mkt_09)")
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠️ hot 登记失败: {str(e)[:60]}")


def main():
    ap = argparse.ArgumentParser(description="B2 发布器 — articles→site/blog")
    ap.add_argument("--id", type=int, default=0, help="只处理指定 article id")
    ap.add_argument("--dry-run", action="store_true", help="生成不部署")
    ap.add_argument("--publish", type=int, default=0,
                    help="内容审批闸 — 审批后发布 (控制台 content_approve 触发)")
    args = ap.parse_args()

    from marketing_db import connect, insert_decision

    # ── 内容审批闸: --publish 发布已审批文章 (2026-08-31) ──
    if args.publish:
        # 2026-08-31 review: 退出码供 ops_server content_approve 判定
        # (原返回 1 被丢弃 — 恒 0 — 控制台靠 stdout 字符串匹配脆弱)
        sys.exit(0 if _publish_article(args.publish, _here, ROOT,
                                       sys.executable,
                                       insert_decision, connect) else 1)

    conn = connect()
    # R-4 (2026-09-02 rereview): 只处理 title-only 草稿 (body 空) — 原查
    # status='draft' AND title!='' 无 body 过滤 — C1 每日重生成覆盖已生成
    # 正文的待审稿 (审批对象漂移: 审 A 发 B + ~6000 token/篇/日 浪费)
    rows = conn.execute(
        "SELECT * FROM articles WHERE status='draft' AND title != '' "
        "AND (body='' OR body IS NULL) ORDER BY id").fetchall()
    conn.close()
    rows = [dict(r) for r in rows]
    if args.id:
        rows = [r for r in rows if r["id"] == args.id]
    if not rows:
        print("无待发布文章 (A3 选题产出) ✓")
        return

    print(f"待发布 {len(rows)} 篇:")
    published = 0
    for r in rows:
        aid = r["id"]
        title = r["title"]
        product = (r.get("decision") or "")
        print(f"--- #{aid} {title[:60]}")
        try:
            evidence = json.loads(r["evidence"] or "[]")
            kws = json.loads(r["keywords"] or "[]")
            dl = json.loads(r["decision"] or "{}")
        except Exception:  # noqa: BLE001
            evidence, kws, dl = [], [], {}
        # 六-b 抽验 (存活复查)
        ev_ok, ev_dead = _verify_alive(evidence)
        if ev_dead:
            print(f"  ⛔ 证据帖被删 {len(ev_dead)} 条 — 拦截发布 (A6 锚定失败)")
            insert_decision("内容发布", str(aid), "content_publisher", "blocked",
                            f"证据帖被删 {len(ev_dead)}")
            continue
        # 六-f 全文生成 (A6 锚定: 引用不足 → 重试一次 → 保底插入真实证据)
        body = _gen_article(dl.get("product") or product, title, ev_ok, kws, args.dry_run)
        a6_issues = _a6_anchor_check(body, ev_ok)
        if a6_issues and not args.dry_run:
            print(f"  🔄 A6 锚定失败 ({a6_issues[0]}) — 重试一次")
            body = _gen_article(dl.get("product") or product, title, ev_ok, kws, dry_run=False)
            a6_issues = _a6_anchor_check(body, ev_ok)
        if a6_issues and not args.dry_run:
            print(f"  📎 A6 保底: 自动插入真实证据引用块")
            body, a6_issues = _a6_patch(body, ev_ok)
        issues = _humanizer_check(body) + a6_issues + _kw_anchor_check(body, kws)
        if issues:
            print(f"  ⚠️ 质量: {'; '.join(issues)}")
        if args.dry_run:
            print(f"  [dry-run] 正文 {len(body)} 字符")
            published += 1
            continue
        # 内容审批闸: 写 body → 停 draft (不部署 — 待控制台审批)
        conn = connect()
        conn.execute("UPDATE articles SET body=?, status='draft', updated_at=? WHERE id=?",
                     (body, time.strftime("%Y-%m-%d %H:%M:%S"), aid))
        conn.commit()
        conn.close()
        insert_decision("内容发布", str(aid), "content_publisher", "draft",
                        f"全文已生成待审批 issues={len(issues)}")
        print(f"  ⏸ #{aid} 全文已生成 (draft 待审批 — 控制台 content_approve)")
        published += 1
    print(f"\nB2: 发布 {published} 篇" + (" (dry-run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
