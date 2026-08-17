"""
串行假设验证管线 v3
H1→验证→置信度更新 → H2→验证→置信度更新 → H3(grill×3)→验证→置信度更新 → H4→验证→置信度更新 → H5→验证→置信度更新
失败随时KILL
"""
import json, os, re, requests, time, traceback, subprocess, sys
from pathlib import Path

WORK_DIR = Path(__file__).parent
DATA_FILE = WORK_DIR / "data" / "raw_complaints.json"
# v1.5 安全修复: key 从代码移入环境变量 (DEEPSEEK_API_KEY), 不在源码硬编码
DEEPSEEK_KEY = os.getenv("DEEPSEEK_API_KEY", "")
SKILL_DIR = Path.home() / ".workbuddy" / "skills" / "anysearch"

def safe_int(v, d=0):
    if v is None: return d
    if isinstance(v, int): return v
    if isinstance(v, float): return int(v * 100 if v < 1 else v)
    try: return int(float(str(v).replace("%","")))
    except: return d

def safe_str(v, d=""):
    if v is None: return d
    if isinstance(v, bool): return str(v).lower()
    return str(v)

def anysearch(query, n=6):
    try:
        r = subprocess.run([sys.executable, str(SKILL_DIR/"scripts"/"anysearch_cli.py"),
            "search", query, "--max_results", str(n)], capture_output=True, text=True, timeout=30)
        return r.stdout[:3000] if r.returncode == 0 else ""
    except: return ""

def fetch_url(url):
    """尝试抓取URL页面的完整内容"""
    try:
        h = {"User-Agent": "Mozilla/5.0"}
        r = requests.get(url, headers=h, timeout=15)
        # 智能编码处理
        if r.encoding and r.encoding.lower() != 'utf-8':
            try:
                r.encoding = r.apparent_encoding or 'utf-8'
            except:
                r.encoding = 'utf-8'
        txt = r.text[:5000]
        # 检测Cloudflare/防火墙拦截
        block_signals = ['Access denied', 'Cloudflare', 'Error 1009', 'Please enable cookies',
                         'banned the country', 'blocked your IP', '请启用 cookies']
        if any(sig in txt for sig in block_signals) and 'Attention Required' in txt:
            return f"[被防火墙拦截: {url} 的服务器禁止了您的IP地区访问]"
        txt = re.sub(r'<script[^>]*>.*?</script>', '', txt, flags=re.DOTALL)
        txt = re.sub(r'<style[^>]*>.*?</style>', '', txt, flags=re.DOTALL)
        txt = re.sub(r'<[^>]+>', ' ', txt)
        txt = re.sub(r'\s+', ' ', txt).strip()
        return txt[:3000] if len(txt) > 100 else f"[页面内容过短或无内容: {txt[:200]}]"
    except: pass
    return ""

def detect_lang(text):
    """检测帖子语言，返回'en'或'zh'"""
    cn = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
    en = sum(1 for c in text if c.isalpha())
    total = cn + en
    if total == 0: return "en"
    return "zh" if (cn / total) > 0.2 else "en"

def call_llm(p, c, mt=65536):
    for a in range(3):
        try:
            r = requests.post("https://api.deepseek.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {DEEPSEEK_KEY}"},
                json={"model": "deepseek-chat", "messages": [
                    {"role": "system", "content": p},
                    {"role": "user", "content": c[:64000]}
                ], "temperature": 0.3, "max_tokens": mt}, timeout=300)
            t = r.json()["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", t, re.DOTALL)
            return json.loads(m.group()) if m else {"raw": t[:200]}
        except Exception as e:
            if a < 2: time.sleep(5)
            else: return {"error": str(e)}

def build_ctx(post):
    t = post.get("title",""); b = post.get("body",""); cs = post.get("comments") or []
    if "--- Comments ---" in b: b = b.split("--- Comments ---")[0].strip()
    b = re.sub(r"^- ?Subreddit:.*?Comments:\s*\d+\s*", "", b).strip()
    # 全部评论，超30条时分段
    ct_lines = []
    for c in cs:
        text = (c.get('text') or '').strip()
        if text:
            ct_lines.append(f"- [{c['author']}] {text}")
    if len(ct_lines) > 30:
        chunks = []
        for i in range(0, len(ct_lines), 30):
            seg = ct_lines[i:i+30]
            chunks.append(f"--- 评论区 第{i//30+1}/{(len(ct_lines)-1)//30+1}段 ---\n" + "\n".join(seg))
        ct = "\n\n".join(chunks)
    else:
        ct = "\n".join(ct_lines)
    s = max(post.get("score",0), post.get("likes",0))
    return f"标题: {t}\n热度: {s} | 评论数: {len(cs)}\n正文: {b}\n\n全部评论区 ({len(cs)} 条):\n{ct}"

# ─── 各步骤 Prompt（从 prompts/ 目录加载） ───
PROMPT_DIR = WORK_DIR / "prompts"
def _load(name):
    return (PROMPT_DIR / name).read_text(encoding="utf-8")

PRIOR_P = _load("prior.md")
FAILURE_ANALYSIS_P = _load("failure_analysis.md")
GRILL_P = {1: _load("grill_1.md"), 2: _load("grill_2.md"), 3: _load("grill_3.md")}
REVISE_P = _load("revise.md")
HYP_P = _load("hypotheses.md")
VERIFY_P = _load("verify.md")
UPDATE_P = _load("update.md")
H3_FINAL_P = _load("h3_final.md")
def run():
    with open(DATA_FILE, encoding="utf-8") as f:
        db = json.load(f)
    to_do = [c for c in db["complaints"] if c.get("comments") and not c.get("grill_v3")]
    print(f"待分析: {len(to_do)}/{len(db['complaints'])}")
    if not to_do: return

    for idx, post in enumerate(to_do[:1]):
        try:
            ctx = build_ctx(post)
            print(f"\n{'='*50}\n[{idx+1}] {(post.get('title') or '')[:50]}")
            
            conf = 0  # 当前置信度
            hypotheses = []
            results = {"prior": None, "steps": []}
            
            # Step 0: 先验
            prior = call_llm(PRIOR_P, ctx, 1024)
            conf = safe_int(prior.get("prior", 10))
            results["prior"] = prior
            print(f"  先验: {conf}% — {prior.get('class','')}")
            
            # 从H1到H5串行验证
            hyp_ids = ["H1", "H2", "H3", "H4", "H5"]
            for hi, hid in enumerate(hyp_ids):
                print(f"\n  ▶ 验证 {hid}")

                if hid == "H3":
                    # H2.5: 失败原因分析 + 成功范式（基于H2的搜索结果）
                    h2_step = results["steps"][-1] if results["steps"] else {}
                    h2_search = h2_step.get("search_result", "")
                    if h2_search:
                        print(f"  ▶ H2.5 失败分析（基于H2搜索结果）")
                        fa = call_llm(FAILURE_ANALYSIS_P, "帖子:\n" + ctx + "\n\nH2搜索结果:\n" + h2_search[:1500], 2048)
                        failure_reasons = fa.get("failure_reasons", [])
                        success_patterns = fa.get("success_patterns", [])
                        design_principles = fa.get("design_principles", [])
                        print(f"    H2.5失败分析: {len(failure_reasons)}个原因, {len(success_patterns)}个成功范式")
                        for sp in success_patterns[:2]:
                            print(f"      类比 {sp.get('industry','')}: {sp.get('what_worked','')[:40]}")
                        # 把失败分析注入H3的上下文

                        h3_inject = "\n\nH2失败原因: " + json.dumps(failure_reasons, ensure_ascii=False) + "\n成功范式: " + json.dumps(success_patterns, ensure_ascii=False) + "\n设计原则: " + json.dumps(design_principles, ensure_ascii=False)
                        h3_ctx = ctx + h3_inject
                    else:
                        h3_ctx = ctx
                        failure_reasons, success_patterns, design_principles = [], [], []
                    
                    # H3: 基于失败分析生成假设
                    if not hypotheses:
                        h0 = call_llm(HYP_P, h3_ctx, 2048)
                        hypotheses = h0.get("hypotheses", [])
                    # 将失败分析保存起来以便后续使用
                    h3_failure_analysis = {"failure_reasons": failure_reasons, "success_patterns": success_patterns, "design_principles": design_principles}
                    
                    # grill×3迭代H3（分层追问）
                    grill_rounds = []
                    current = {"hypotheses": hypotheses}
                    for gi in range(1, 4):
                        # 注入前一轮内容，避免重复
                        prev_context = ""
                        if grill_rounds:
                            prev_qs = [q.get('question','')[:80] for gr in grill_rounds for q in gr.get('questions',[])]
                            prev_rev = grill_rounds[-1].get('revised',{}).get('what_changed','')[:80]
                            prev_context = f"\n\n前一轮追问（不要重复）:\n" + "\n".join(f"  - {q}" for q in prev_qs[:5])
                            if prev_rev:
                                prev_context += f"\n前一轮修正: {prev_rev}"
                        g = call_llm(GRILL_P[gi], f"帖子:\n{ctx}\n\n假设:\n{json.dumps(current, ensure_ascii=False)}{prev_context}", 2048)
                        qs = g.get("questions", [])
                        print(f"    H3-grill R{gi}({'技术' if gi==1 else '行为' if gi==2 else '市场'}): {len(qs)}问")
                        for q in qs:
                            print(f"      ❓ {q.get('question','')}")
                        rv = call_llm(REVISE_P, f"帖子:\n{ctx}\n\n假设:\n{json.dumps(current, ensure_ascii=False)}\n\ngrill:\n{json.dumps(g, ensure_ascii=False)}\n{prev_context}", 2048)
                        grill_rounds.append({"round": gi, "layer": "技术" if gi==1 else "行为" if gi==2 else "市场", "questions": qs, "revised": rv})
                        current = rv
                        if gi < 3: time.sleep(0.3)
                    
                    hypotheses = current.get("hypotheses", hypotheses)
                    
                    # H3最终确认
                    h3f = call_llm(H3_FINAL_P, json.dumps(current, ensure_ascii=False), 1024)
                    print(f"    方案: {h3f.get('solution','')}")
                    print(f"    类比: {h3f.get('analogy','')}")
                    print(f"    24h验证: {h3f.get('zero_cost_verify','')}")
                    
                    # 保存grill过程数据
                    grill_process = {"rounds": grill_rounds, "final_solution": h3f}
                    
                    # 验证H3
                    lang = detect_lang(ctx)
                    verify_prompt = VERIFY_P.replace("LANG_HERE", lang)
                    v = call_llm(verify_prompt, f"假设:\nH3: {h3f.get('solution','')}\n\n帖子:\n{ctx}", 2048)
                else:
                    # H1/H2/H4/H5: 生成+验证
                    if not hypotheses:
                        h0 = call_llm(HYP_P, ctx, 2048)
                        hypotheses = h0.get("hypotheses", [])
                    h = next((x for x in hypotheses if x.get("id") == hid), {})
                    lang = detect_lang(ctx)
                    verify_prompt = VERIFY_P.replace("LANG_HERE", lang)
                    v = call_llm(verify_prompt, f"假设:\n{hid}: {h.get('content','')}\n\n帖子:\n{ctx}", 2048)

                # 执行搜索
                keywords = v.get("search_keywords", [])
                product_detail = ""
                if keywords and v.get("can_automate"):
                    q = " ".join(keywords[:3])
                    print(f"    搜索: {q}")
                    sr = anysearch(q)
                    print(f"    结果: {sr[:150]}...")
                    # 如果搜到产品URL，抓取完整页面信息
                    url_matches = re.findall(r'https?://[^\s\)]+', sr)
                    blocked_urls = []
                    for url in url_matches[:2]:
                        detail = fetch_url(url)
                        if detail and len(detail) > 200:
                            if "被防火墙拦截" in detail or "被拦截" in detail:
                                print(f"    ⚠️ 页面被防火墙拦截: {url[:60]}")
                                blocked_urls.append(url)
                            else:
                                print(f"    📄 抓取到产品页面: {url[:60]}")
                            product_detail += f"\n--- 来自 {url} ---\n{detail[:2000]}"
                    # 被拦截的页面标记到搜索摘要中，LLM 看到后降级置信度
                    if blocked_urls:
                        sr += "\n\n[注意: 以下URL被防火墙拦截，仅凭搜索摘要判断，内容未经确认: " + "; ".join(blocked_urls) + "]"
                else:
                    sr = ""

                # 合并搜索结果
                full_search = sr
                if product_detail:
                    full_search += "\n\n" + product_detail

                # 更新置信度（贝叶斯乘法）
                upd = call_llm(UPDATE_P, f"当前置信度: {conf}%\n假设:{hid}\n验证计划:{json.dumps(v, ensure_ascii=False)}\n搜索结果:{full_search[:2000]}", 1024)
                passed = upd.get("passed", False)
                factor = float(upd.get("bayes_factor", 1.0))
                conf_before = conf
                conf = int(conf * factor)
                conf = max(1, min(100, conf))  # 最低1%，最高100%
                
                step = {
                    "hypothesis": hid,
                    "verification": v,
                    "search_result": sr[:2000],
                    "product_detail": product_detail[:3000] if product_detail else "",
                    "update": upd,
                    "passed": passed,
                    "confidence_before": conf_before,
                    "confidence_after": conf
                }
                if hid == "H3":
                    step["failure_analysis"] = h3_failure_analysis
                    step["grill_process"] = grill_process
                results["steps"].append(step)
                print(f"    {'✅' if passed else '❌'} 置信度: {conf_before}% × {factor} → {conf}%")
                print(f"    {upd.get('evidence','')}")
                if product_detail:
                    print(f"    📄 产品详情已保存: {len(product_detail)}字")

                # H2失败 → 自动KILL，后续假设没有意义
                if hid == "H2" and not passed:
                    print(f"    🛑 H2验证失败——现有方案不足不成立，后续验证无意义，自动KILL")
                    break

                # 检查KILL
                if not passed and safe_str(upd.get("kill","false")).lower() == "true":
                    print(f"    🛑 {hid}验证失败，KILL")
                    break
                if upd.get("next"):
                    print(f"    下一步: {upd.get('next','')[:40]}")

                if hid == "H2" and passed:
                    # H2通过 → 生成完整假设并进入H3
                    pass
                time.sleep(0.3)

            # 汇总
            final_conf = conf
            phase = 5 if final_conf >= 80 else (4 if final_conf >= 60 else (3 if final_conf >= 40 else (2 if final_conf >= 20 else (1 if final_conf >= 10 else 0))))
            feasibility = "high" if phase >= 4 else ("medium" if phase >= 2 else "low")
            results["final_confidence"] = final_conf
            results["final_phase"] = phase
            
            # === 各步详细输出（无截断） ===
            print(f"\n{'='*50}")
            print(f"📋 验证过程: {(post.get('title') or '')[:50]}")
            print(f"{'='*50}")
            print(f"【先验】{prior.get('class','?')} → {conf}%")
            print(f"  理由: {prior.get('rationale','')}")
            
            for s in results["steps"]:
                hid = s["hypothesis"]
                mark = "✅" if s["passed"] else "❌"
                cb = s["confidence_before"]
                ca = s["confidence_after"]
                v = s["verification"]
                
                print(f"\n{mark} {hid}  {cb}% → {ca}%")
                print(f"  方法: {v.get('method','')}")
                kw = " ".join(v.get("search_keywords", []))
                if kw: print(f"  搜索词: {kw}")
                print(f"  证据: {s['update'].get('evidence','')}")
                print(f"  下一步: {s['update'].get('next','')}")
                
                # 产品详情（如抓到）
                pd = s.get("product_detail","")
                if pd:
                    print(f"  产品详情({len(pd)}字):")
                    print(f"    {pd[:500]}")
                    if len(pd) > 500:
                        print(f"    ...(剩余{len(pd)-500}字已存入数据文件)")
                
                # H3专属：失败分析 + grill迭代
                if hid == "H3":
                    fa = s.get("failure_analysis", {})
                    if fa.get("failure_reasons"):
                        print(f"  失败分析:")
                        for fr in fa["failure_reasons"]:
                            print(f"    • {fr}")
                        print(f"  成功范式:")
                        for sp in fa.get("success_patterns",[]):
                            print(f"    • {sp.get('industry','')}: {sp.get('what_worked','')}")
                            print(f"      为什么有效: {sp.get('why','')}")
                        print(f"  设计原则:")
                        for dp in fa.get("design_principles",[]):
                            print(f"    • {dp}")
                    # Grill迭代
                    gd = s.get("grill_process", {})
                    if gd:
                        for gi in gd.get("rounds", []):
                            print(f"  Grill R{gi['round']}:")
                            for q in gi.get("questions", []):
                                print(f"    ❓ {q.get('question','')}")
                            if gi.get("revised"):
                                print(f"    修正: {gi['revised'].get('what_changed','')}")
                    if gd.get("final_solution"):
                        fs = gd["final_solution"]
                        print(f"  最终方案: {fs.get('solution','')}")
                        print(f"  类比: {fs.get('analogy','')}")
                        print(f"  24h验证: {fs.get('zero_cost_verify','')}")
            
            print(f"\n  最终: {feasibility} | 阶段{phase}/5 | 置信度{final_conf}%")
            print(f"{'='*50}")

            post["grill_v3"] = results
            post["analysis_v3"] = {
                "prior": prior,
                "hypotheses": hypotheses,
                "final_confidence": f"{final_conf}%",
                "final_phase": f"{phase}/5",
                "steps_completed": len(results["steps"])
            }
            post["tool_feasibility"] = feasibility
            print(f"  → {post['tool_feasibility']} 阶段{phase}/5 置信度{final_conf}%")

            if (idx + 1) % 3 == 0:
                with open(DATA_FILE, "w", encoding="utf-8") as f:
                    json.dump(db, f, ensure_ascii=False, indent=2)

        except Exception as e:
            print(f"  ❌ {e}")
            traceback.print_exc()
            continue

    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
    done = [c for c in db["complaints"] if c.get("grill_v3")]
    h = sum(1 for c in done if c.get("tool_feasibility") == "high")
    m = sum(1 for c in done if c.get("tool_feasibility") == "medium")
    l = sum(1 for c in done if c.get("tool_feasibility") == "low")
    print(f"\n完成: {len(done)}  high={h}  medium={m}  low={l}")

if __name__ == "__main__":
    run()
