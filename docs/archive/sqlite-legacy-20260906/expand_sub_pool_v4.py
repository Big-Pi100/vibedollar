"""扩池 v4 (2026-08-25): LLM 生成长尾 sub → 批量 ensure_sub (目标 500)。

每行业 LLM 生成 8-12 个代表 sub → 去重 → 入池
"""
import json, os, re, sqlite3, sys, time, urllib.request
sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline import sub_pull

ROOT = "/opt/vibedollar"
# 行业 (核心 60 + 扩展 40 — 从 seed_words/map 模块取)
sys.path.insert(0, "/opt/vibedollar/scripts/industry")
from seed_words import INDUSTRIES


def _llm(prompt):
    api = ""
    try:
        env = open(f"{ROOT}/.env").read()
        m = re.search(r"DEEPSEEK_API_KEY=(\S+)", env)
        api = m.group(1) if m else ""
    except Exception:
        pass
    body = json.dumps({"model": "deepseek-chat", "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.5, "max_tokens": 800}).encode()
    req = urllib.request.Request("https://api.deepseek.com/chat/completions", body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {api}"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read())["choices"][0]["message"]["content"]


def gen_subs(industry, prompt_words):
    """LLM 生成行业代表 sub 清单。"""
    prompt = (f"List 12 active subreddits where indie founders/small business owners "
              f"discuss: {prompt_words}. Include adjacent/related communities "
              f"(clients of such tools, hobbyists, practitioners). "
              f"Return ONLY subreddit names, one per line, no r/ prefix, no explanation.")
    try:
        text = _llm(prompt)
        subs = [s.strip().lower() for s in text.splitlines() if s.strip() and "/" not in s]
        return subs[:10]
    except Exception:
        return []


def main(limit=300):
    c = sqlite3.connect(f"{ROOT}/data/mcp_store.db")
    existing = {r[0].lower() for r in c.execute("SELECT sub FROM sub_pull_state")}
    c.close()
    added = 0
    tried = 0
    for name, words in INDUSTRIES.items():
        subs = gen_subs(name, words)
        tried += len(subs)
        for s in subs:
            if s in existing:
                continue
            r = sub_pull.ensure_sub(s)
            if r.get("created"):
                existing.add(s)
                added += 1
        print(f"  {name}: +{len([s for s in subs if s in existing])} 新")
        time.sleep(0.5)
        if added >= limit:
            break
    print(f"扩池 v4: 新增 {added} (尝试 {tried})")

if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 300)
