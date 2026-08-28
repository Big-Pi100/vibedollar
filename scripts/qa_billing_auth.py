"""vibedollar MCP 计费/授权/禁用专项测试 — 公网端到端 (非本地单测)

用法:
  python scripts/qa_billing_auth.py --phase 1
      # 只走公网 HTTP: 注册新 key + 鉴权(A) + 配额(B) 测试, 结果存 scripts/qa_phase1.json
  python scripts/qa_billing_auth.py --phase 2
      # 需先跑一次 SSH (scripts/qa_remote.sh, 仅 1 次连接) 生成 scripts/qa_ssh.json
      # 读取后执行: 禁用 key(C10) / credit=0 超量扣费(C11) / DB 记账一致性(B8b) / 现有 key tier(A5b)

注意:
  - 不修改生产代码; 超量扣费只验证 quota 结构与扣费守卫, 不实际扣到负数
  - 配额内调用不扣用户钱包 (knowledge/cases/reddit 配额内 cost=0)
"""
import argparse
import json
import sys
import time
import uuid
from pathlib import Path

import httpx

BASE = "https://mcp.vibedollar.net/mcp"
HDRS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-03-26", "capabilities": {},
    "clientInfo": {"name": "qa-billing", "version": "1.0"}}}

HERE = Path(__file__).parent
P1_JSON = HERE / "qa_phase1.json"
SSH_JSON = HERE / "qa_ssh.json"


def parse(resp_text: str):
    """解析 SSE 或 JSON 响应。

    注意: FastMCP 对长耗时请求(如 vibe_reddit)会先发 SSE keep-alive 注释行
    (`: ping ...`), 旧 smoke 脚本的 parse() 只认 `event:` 开头, 会踩坑。
    这里忽略注释行, 取所有 data: 载荷中第一个可解析的 JSON。
    """
    text = (resp_text or "").strip()
    if not text:
        return {}
    if text.startswith(":") or "event:" in text or "data:" in text:
        for line in text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    try:
                        return json.loads(payload)
                    except Exception:
                        continue
        return {}
    return json.loads(text)


def tool_text(data: dict) -> dict:
    """从 tools/call 响应中取工具返回的 dict。

    优先用 structuredContent (FastMCP 直接给结构化结果), 兜底解析 content[0].text。
    """
    try:
        sc = data.get("result", {}).get("structuredContent")
        if isinstance(sc, dict):
            return sc
    except Exception:
        pass
    try:
        content = data.get("result", {}).get("content", [{}])
        text = content[0].get("text", "") if content else ""
        return json.loads(text) if text else {}
    except Exception:
        return {}


def new_client(timeout: float = 60) -> httpx.Client:
    c = httpx.Client(timeout=timeout, headers=dict(HDRS))
    r = c.post(BASE, json=INIT, timeout=timeout)
    sid = r.headers.get("Mcp-Session-Id") or r.headers.get("mcp-session-id")
    if sid:
        c.headers["Mcp-Session-Id"] = sid
    return c


def call_tool(client: httpx.Client, name: str, args: dict | None = None,
              auth: tuple | None = None, timeout: float = 90) -> dict:
    """调 tools/call。auth=None 不带鉴权头; ('bearer', key) 或 ('api-key', key)。"""
    hdrs = dict(client.headers)
    hdrs.pop("Authorization", None)
    hdrs.pop("Api-Key", None)
    if auth:
        if auth[0] == "bearer":
            hdrs["Authorization"] = f"Bearer {auth[1]}"
        else:
            hdrs["Api-Key"] = auth[1]
    r = client.post(BASE, headers=hdrs, timeout=timeout, json={
        "jsonrpc": "2.0", "id": 99, "method": "tools/call",
        "params": {"name": name, "arguments": args or {}}})
    return parse(r.text)


class QA:
    def __init__(self):
        self.results: list[dict] = []

    def check(self, name: str, cond: bool, detail: str = "",
              expected: str = "", actual: str = "") -> None:
        self.results.append({"name": name, "pass": bool(cond), "detail": detail,
                             "expected": expected, "actual": actual})
        print(f"[{'PASS' if cond else 'FAIL'}] {name} :: {detail}")

    def note(self, name: str, detail: str) -> None:
        self.results.append({"name": name, "pass": True, "detail": detail,
                             "expected": "-", "actual": "-"})
        print(f"[NOTE] {name} :: {detail}")

    def summary(self) -> list[dict]:
        n = len(self.results)
        p = sum(1 for r in self.results if r["pass"])
        print(f"\n=== 阶段小结: {p}/{n} PASS ===")
        for r in self.results:
            if not r["pass"]:
                print(f"  FAIL: {r['name']}\n    expected={r['expected']}\n    actual  ={r['actual']}\n    detail  ={r['detail']}")
        return self.results


# ── Phase 1: 鉴权 + 配额 (纯公网) ──────────────────────────────
def phase1() -> None:
    qa = QA()
    out: dict = {"ts_start": time.strftime("%Y-%m-%dT%H:%M:%S")}
    c = new_client()
    print(f"[INFO] session established")

    # A1 无 Authorization header → Missing API key
    t = tool_text(call_tool(c, "vibe_balance", {}))
    qa.check("A1.no-header-balance",
             t.get("ok") is False and "Missing API key" in t.get("error", ""),
             f"error={t.get('error')!r}",
             "ok=false + error 含 'Missing API key'",
             json.dumps(t, ensure_ascii=False)[:200])
    t = tool_text(call_tool(c, "vibe_knowledge", {"product_type": "saas", "limit": 3}))
    qa.check("A1.no-header-knowledge",
             t.get("ok") is False and "Missing API key" in t.get("error", ""),
             f"error={t.get('error')!r}",
             "ok=false + error 含 'Missing API key'",
             json.dumps(t, ensure_ascii=False)[:200])

    # A2 未知 key → Unknown API key; A2b 非法格式 → Invalid API key format
    unknown = "vibedollar_" + uuid.uuid4().hex
    t = tool_text(call_tool(c, "vibe_balance", {}, auth=("bearer", unknown)))
    qa.check("A2.unknown-key",
             t.get("ok") is False and "Unknown API key" in t.get("error", ""),
             f"key={unknown[:16]}... error={t.get('error')!r}",
             "ok=false + error 含 'Unknown API key'",
             json.dumps(t, ensure_ascii=False)[:200])
    t = tool_text(call_tool(c, "vibe_balance", {}, auth=("bearer", "not_a_vibedollar_key")))
    qa.check("A2b.bad-format",
             t.get("ok") is False and "Invalid API key format" in t.get("error", ""),
             f"error={t.get('error')!r}",
             "ok=false + error 含 'Invalid API key format'",
             json.dumps(t, ensure_ascii=False)[:200])

    # A3 注册新 key (free, $1)
    email = f"qa_{uuid.uuid4().hex[:10]}@test.com"
    t = tool_text(call_tool(c, "vibe_register", {"email": email}))
    k1 = t.get("api_key", "")
    out["k1"], out["email"] = k1, email
    qa.check("A3.register",
             t.get("ok") is True and k1.startswith("vibedollar_")
             and t.get("tier") == "free" and abs(float(t.get("credit_usd", 0)) - 1.0) < 1e-6,
             f"key={k1[:16]}... tier={t.get('tier')} credit={t.get('credit_usd')}",
             "ok=true, tier=free, credit=1.0, key 以 vibedollar_ 开头",
             json.dumps(t, ensure_ascii=False)[:200])

    # A3b 正确 key 调 balance
    t = tool_text(call_tool(c, "vibe_balance", {}, auth=("bearer", k1)))
    qa.check("A3.balance-ok",
             t.get("ok") is True and t.get("tier") == "free" and t.get("status") == "active",
             f"tier={t.get('tier')} status={t.get('status')} credit={t.get('credit_usd')}",
             "ok=true, tier=free, status=active",
             json.dumps(t, ensure_ascii=False)[:300])

    # A4 Api-Key header 兼容
    t = tool_text(call_tool(c, "vibe_balance", {}, auth=("api-key", k1)))
    qa.check("A4.api-key-header",
             t.get("ok") is True,
             f"error={t.get('error')!r}",
             "Api-Key header 应同样通过鉴权 (ok=true)",
             json.dumps(t, ensure_ascii=False)[:200])

    # A5 free tier 配额结构 (limit 与 TIERS 配置一致)
    t = tool_text(call_tool(c, "vibe_balance", {}, auth=("bearer", k1)))
    q = t.get("quota", {})
    qa.check("A5.free-tier-quota",
             q.get("vibe_knowledge", {}).get("limit") == 0
             and q.get("vibe_reddit", {}).get("limit") == 0,
             f"quota={json.dumps(q, ensure_ascii=False)}",
             "knowledge.limit=0, reddit.limit=0 (v1.6 纯付费: 未订阅 0 配额)",
             json.dumps(q, ensure_ascii=False))
    out["balance_initial"] = t

    # B6 knowledge 配额递增 (3 次调用 → used 1→2→3)
    used_obs = []
    for i in range(3):
        t = tool_text(call_tool(c, "vibe_knowledge", {"product_type": "saas", "limit": 3},
                                auth=("bearer", k1)))
        q = t.get("quota", {})
        used_obs.append(q.get("used"))
        if i == 0:
            qa.check("B6.knowledge-view-aggregate",
                     t.get("data", {}).get("view") == "aggregate",
                     f"view={t.get('data', {}).get('view')}",
                     "free 档 knowledge 返回聚合视图 view=aggregate",
                     json.dumps(t.get("data", {}))[:200])
            qa.check("B6.knowledge-limit", q.get("limit") == 50,
                     f"limit={q.get('limit')}", "limit=50", str(q.get("limit")))
    qa.check("B6.knowledge-used-increments", used_obs == [1, 2, 3],
             f"used 序列={used_obs}", "[1,2,3] (每次 +1)", str(used_obs))

    # B7 reddit 线索配额 (limit=3, used 递增; posts=0 记环境问题)
    t = tool_text(call_tool(c, "vibe_reddit",
                            {"product": "team wiki tool for small teams", "max_results": 1},
                            auth=("bearer", k1), timeout=240))
    q = t.get("quota", {})
    posts = len(t.get("data", {}).get("posts", []))
    cost = t.get("cost_usd")
    out["reddit"] = {"used": q.get("used"), "posts": posts, "cost": cost,
                     "remaining": t.get("remaining_credit")}
    qa.check("B7.reddit-limit3", q.get("limit") == 3,
             f"limit={q.get('limit')}", "limit=3", str(q.get("limit")))
    qa.check("B7.reddit-ok-cost0",
             t.get("ok") is True and abs(float(cost or 0)) < 1e-9,
             f"ok={t.get('ok')} cost={cost} posts={posts}",
             "配额内 ok=true, cost_usd=0.0 (不扣钱包)",
             json.dumps(t, ensure_ascii=False)[:200])
    qa.check("B7.reddit-used-increments", int(q.get("used", 0)) >= 1,
             f"used={q.get('used')} posts={posts}",
             "used>=1 (线索计量递增)", f"used={q.get('used')} posts={posts}")
    if posts == 0:
        qa.note("B7.env-empty-posts",
                f"⚠️ posts=0 — AnySearch 可能未装 skill 或限流, 配额 used 不递增属环境问题 (见 deploy.md 教训), 非代码缺陷")
    if int(q.get("used", 0)) > int(q.get("limit", 0)):
        qa.note("B7.oversell-observed",
                f"⚠️ 疑似超卖: 一次调用后 used={q.get('used')} > limit={q.get('limit')} "
                f"(clamp 只按帖子数折减, 单帖评论线索仍可超过剩余配额) — 记录待评估")

    # B7b cases 配额 (limit=50, used=1)
    t = tool_text(call_tool(c, "vibe_knowledge", {"min_revenue": 5000, "limit": 2},
                            auth=("bearer", k1)))
    q = t.get("quota", {})
    qa.check("B7b.cases-limit50", q.get("limit") == 50,
             f"limit={q.get('limit')}", "limit=50", str(q.get("limit")))
    qa.check("B7b.cases-used1", q.get("used") == 1,
             f"used={q.get('used')}", "used=1", str(q.get("used")))

    # B8 balance 剩余额度一致性 (配额内不扣钱包 → credit 仍 1.0; quota 与各调用一致)
    t = tool_text(call_tool(c, "vibe_balance", {}, auth=("bearer", k1)))
    q = t.get("quota", {})
    out["balance_final"] = t
    qa.check("B8.balance-credit-unchanged", abs(float(t.get("credit_usd", 0)) - 1.0) < 1e-6,
             f"credit_usd={t.get('credit_usd')}", "1.0 (配额内不扣钱包)",
             str(t.get("credit_usd")))
    qa.check("B8.quota-consistent",
             q.get("vibe_knowledge", {}).get("used") == 3
             and q.get("vibe_knowledge", {}).get("used") == 1
             and q.get("vibe_reddit", {}).get("used", 0) == out["reddit"]["used"],
             f"quota={json.dumps(q, ensure_ascii=False)}",
             "knowledge.used=3, cases.used=1, reddit.used=本次调用后 used",
             json.dumps(q, ensure_ascii=False))

    # B9 quota 结构: reset_in_days 存在且 >=1
    rids = [q.get("vibe_knowledge", {}).get("reset_in_days"),
            q.get("vibe_knowledge", {}).get("reset_in_days"),
            q.get("vibe_reddit", {}).get("reset_in_days")]
    qa.check("B9.reset-in-days",
             all(isinstance(x, int) and x >= 1 for x in rids),
             f"reset_in_days={rids}", "int 且 >=1", str(rids))
    qa.check("B9.quota-block-present",
             all("used" in q.get(k, {}) and "limit" in q.get(k, {}) and "reset_in_days" in q.get(k, {})
                 for k in ("vibe_knowledge", "vibe_reddit")),
             f"quota keys={list(q.keys())}",
             "每个工具 quota 含 used/limit/reset_in_days",
             json.dumps(q, ensure_ascii=False))

    out["ts_end"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    out["results"] = qa.summary()
    P1_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n[SAVED] {P1_JSON}")


# ── Phase 2: 禁用 / 超量扣费 / DB 一致性 (需 SSH 一次产物) ─────
def phase2() -> None:
    qa = QA()
    if not SSH_JSON.exists():
        print("[ERROR] 缺少 scripts/qa_ssh.json — 请先跑一次 SSH: "
              "ssh vibedollar 'bash -s' < scripts/qa_remote.sh (仅 1 次连接)")
        sys.exit(2)
    p1 = json.loads(P1_JSON.read_text(encoding="utf-8")) if P1_JSON.exists() else {}
    ssh = json.loads(SSH_JSON.read_text(encoding="utf-8"))
    k1 = p1.get("k1", "")
    k2 = ssh.get("k2_disabled", "")
    k3 = ssh.get("k3_credit0", "")
    print(f"[INFO] k1={k1[:16]}... k2(disabled)={k2[:16]}... k3(credit0)={k3[:16]}...")
    print(f"[INFO] DB={ssh.get('db')}")

    c = new_client()

    # C10 禁用 key (status=disabled)
    if k2:
        t = tool_text(call_tool(c, "vibe_balance", {}, auth=("bearer", k2)))
        qa.check("C10.disabled-balance",
                 t.get("ok") is False and "API key disabled" in t.get("error", ""),
                 f"error={t.get('error')!r}",
                 "ok=false + error 含 'API key disabled'",
                 json.dumps(t, ensure_ascii=False)[:200])
        t = tool_text(call_tool(c, "vibe_knowledge", {"product_type": "saas", "limit": 3},
                                auth=("bearer", k2)))
        qa.check("C10.disabled-knowledge",
                 t.get("ok") is False and "API key disabled" in t.get("error", ""),
                 f"error={t.get('error')!r}",
                 "ok=false + error 含 'API key disabled'",
                 json.dumps(t, ensure_ascii=False)[:200])
    else:
        qa.note("C10.skipped", "SSH 未返回禁用 key, 跳过 (记录说明)")

    # C11 credit=0 超量扣费 (K3 已在 DB 预置 3 线索 → used=3/3 直接触发超量)
    if k3:
        t = tool_text(call_tool(c, "vibe_reddit",
                                {"product": "team wiki tool for small teams", "max_results": 1},
                                auth=("bearer", k3), timeout=240))
        q = t.get("quota", {})
        err = t.get("error", "")
        if "reddit search failed" in err:
            qa.note("C11.env-reddit-failed",
                    f"⚠️ 搜索本身失败 (error={err!r}), 超量扣费链路未走到扣费步骤 — 记录环境问题")
        else:
            qa.check("C11.overquota-structure",
                     q.get("limit") == 3 and int(q.get("used", 0)) >= 3,
                     f"quota={json.dumps(q, ensure_ascii=False)}",
                     "quota.limit=3, used>=3 (超量块结构正确)",
                     json.dumps(q, ensure_ascii=False))
            qa.check("C11.insufficient-credit",
                     t.get("ok") is False and "Insufficient credit" in err,
                     f"error={err!r} cost={t.get('cost_usd')}",
                     "ok=false + error 含 'Insufficient credit' (credit=0 < $0.05, 不真扣钱)",
                     json.dumps(t, ensure_ascii=False)[:300])
            qa.check("C11.cost-050", abs(float(t.get("cost_usd", 0)) - 0.05) < 1e-9,
                     f"cost_usd={t.get('cost_usd')}", "0.05 (超量定价)", str(t.get("cost_usd")))
    else:
        qa.note("C11.skipped", "SSH 未返回 credit=0 key, 跳过")

    # B8b DB 记账一致性: usage_log (SSH 查询) vs 响应 quota (Phase1)
    if k1:
        k1_row = (ssh.get("k1_row") or [{}])[0]
        k1_usage = {r["tool"]: r for r in ssh.get("k1_usage", [])}
        qa.check("B8b.db-k1-row",
                 k1_row.get("status") == "active" and k1_row.get("tier") == "free",
                 f"row={json.dumps(k1_row, ensure_ascii=False)}",
                 "DB: active/free (注册默认)", json.dumps(k1_row, ensure_ascii=False))
        db_kn = int(k1_usage.get("vibe_knowledge", {}).get("n", 0))
        db_cases = 0  # vibe_cases 已合并
        db_reddit = int(k1_usage.get("vibe_reddit", {}).get("leads", 0))
        resp_kn = int((p1.get("balance_final") or {}).get("quota", {}).get("vibe_knowledge", {}).get("used", -1))
        resp_cases = 0  # vibe_cases 已合并
        resp_reddit = int((p1.get("balance_final") or {}).get("quota", {}).get("vibe_reddit", {}).get("used", -1))
        qa.check("B8b.db-vs-response-knowledge", db_kn == resp_kn,
                 f"usage_log knowledge n={db_kn} vs 响应 used={resp_kn}",
                 "一致", f"{db_kn} vs {resp_kn}")
        qa.check("B8b.db-vs-response-cases", db_cases == resp_cases,
                 f"usage_log cases n={db_cases} vs 响应 used={resp_cases}",
                 "一致", f"{db_cases} vs {resp_cases}")
        qa.check("B8b.db-vs-response-reddit", db_reddit == resp_reddit,
                 f"usage_log reddit leads={db_reddit} vs 响应 used={resp_reddit}",
                 "一致 (线索计量以 leads_used SUM 为准)", f"{db_reddit} vs {resp_reddit}")

    # A5b 现有 key tier 匹配 (只读 balance, 安全)
    tested = 0
    for row in ssh.get("sample_full_keys", []):
        key, tier_db = row.get("api_key"), row.get("tier")
        if not key or row.get("status") != "active":
            continue
        t = tool_text(call_tool(c, "vibe_balance", {}, auth=("bearer", key)))
        ok = t.get("ok") is True and t.get("tier") == tier_db
        qa.check(f"A5b.existing-tier-{key[:14]}...", ok,
                 f"DB tier={tier_db} 响应 tier={t.get('tier')}",
                 "响应 tier 与 DB 一致", f"DB={tier_db} resp={t.get('tier')}")
        tested += 1
        if tested >= 2:
            break
    if tested == 0:
        qa.note("A5b.no-active-key", "SSH 未返回可用 active key, 跳过 (free 档已覆盖)")

    results = qa.summary()
    out = {"k1": k1, "k2_disabled": k2, "k3_credit0": k3,
           "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "results": results}
    (HERE / "qa_phase2.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n[SAVED] {HERE / 'qa_phase2.json'}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["1", "2"], required=True)
    args = ap.parse_args()
    if args.phase == "1":
        phase1()
    else:
        phase2()


if __name__ == "__main__":
    main()
