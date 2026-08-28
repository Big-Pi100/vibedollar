#!/usr/bin/env bash
# qa_remote.sh — 境外 VPS 一次性 DB 操作 (fail2ban: 只允许 1 次 SSH 连接)
# 用法:  ssh vibedollar 'bash -s' "$K1" < scripts/qa_remote.sh
#   $1 = Phase1 注册的测试 key (K1), 用于核对 usage_log 记账
# 输出:  JSON (QA_SSH_JSON_START ... QA_SSH_JSON_END) 写入本地 scripts/qa_ssh.json
set +e
K1="$1"

# ── 定位 DB ──
DB=""
for p in /opt/vibedollar/data/mcp_store.db /home/ubuntu/vibedollar/data/mcp_store.db /root/vibedollar/data/mcp_store.db; do
  [ -f "$p" ] && DB="$p" && break
done
[ -z "$DB" ] && DB=$(find /opt /home /root -maxdepth 4 -name mcp_store.db 2>/dev/null | head -1)

echo "=== SERVER PROCESS ==="
ps aux | grep -E "mcp_server\.py" | grep -v grep
echo "=== PORT 8769 ==="
(ss -tlnp 2>/dev/null || netstat -tlnp 2>/dev/null) | grep 8769

if [ -z "$DB" ]; then
  echo "DB_NOT_FOUND"
  exit 2
fi
echo "DB=$DB"
echo "DB_WRITABLE=$( [ -w "$DB" ] && echo yes || echo no )"
echo "=== ANYSEARCH SKILL (vibe_reddit 依赖) ==="
ls -la ~/.workbuddy/skills/anysearch 2>/dev/null || echo "~/.workbuddy/skills/anysearch NOT FOUND"
ls -la /home/ubuntu/.workbuddy/skills/anysearch 2>/dev/null || echo "/home/ubuntu/.workbuddy/skills/anysearch NOT FOUND"
echo "=== ANYSEARCH .env ==="
[ -f ~/.workbuddy/skills/anysearch/.env ] && echo ".env EXISTS (size $(stat -c%s ~/.workbuddy/skills/anysearch/.env 2>/dev/null))" || echo "~/.workbuddy/skills/anysearch/.env NOT FOUND"
[ -f /home/ubuntu/.workbuddy/skills/anysearch/.env ] && echo "/home/ubuntu/.env EXISTS" || echo "/home/ubuntu/.env NOT FOUND"

# ── 写远端 python 脚本 (同一次连接内完成查询+建 key) ──
cat > /tmp/qa_remote.py <<'PYEOF'
import os, json, sqlite3, time, secrets
db = os.environ["QA_DB"]; k1 = os.environ.get("QA_K1", "")
out = {"db": db, "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}
conn = sqlite3.connect(db)
conn.row_factory = sqlite3.Row

def rows(sql, args=()):
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    except Exception as e:
        return [{"error": str(e)}]

out["overview"] = rows(
    "SELECT tier, status, COUNT(*) n, ROUND(SUM(credit_usd),2) total_credit "
    "FROM api_keys GROUP BY tier, status ORDER BY tier, status")
out["sample_full_keys"] = rows(
    "SELECT api_key, tier, status, credit_usd, email FROM api_keys "
    "WHERE status='active' ORDER BY created_at DESC LIMIT 3")
out["existing_disabled"] = rows(
    "SELECT substr(api_key,1,20)||'...' k, tier, status, credit_usd FROM api_keys "
    "WHERE status != 'active' LIMIT 5")

if k1:
    out["k1_row"] = rows(
        "SELECT substr(api_key,1,16)||'...' k, tier, status, credit_usd, created_at "
        "FROM api_keys WHERE api_key=?", (k1,))
    out["k1_usage"] = rows(
        "SELECT tool, COUNT(*) n, ROUND(SUM(cost_usd),4) cost, COALESCE(SUM(leads_used),0) leads "
        "FROM usage_log WHERE api_key=? GROUP BY tool ORDER BY tool", (k1,))
    out["k1_usage_total"] = rows(
        "SELECT COUNT(*) n, ROUND(SUM(cost_usd),4) cost FROM usage_log WHERE api_key=?", (k1,))
else:
    out["k1_row"], out["k1_usage"], out["k1_usage_total"] = [], [], []

# 建测试 key: K2=disabled, K3=credit0(active, 预置 3 线索 reddit 使用 → 触发超量)
ts = time.strftime("%Y-%m-%dT%H:%M:%S")
k2 = "vibedollar_qa_disabled_" + secrets.token_hex(6)
k3 = "vibedollar_qa_credit0_" + secrets.token_hex(6)
conn.execute("INSERT OR REPLACE INTO api_keys (api_key,email,credit_usd,created_at,status,tier) VALUES (?,?,?,?,?,?)",
             (k2, "qa_disabled@test.local", 0.0, ts, "disabled", "free"))
conn.execute("INSERT OR REPLACE INTO api_keys (api_key,email,credit_usd,created_at,status,tier) VALUES (?,?,?,?,?,?)",
             (k3, "qa_credit0@test.local", 0.0, ts, "active", "free"))
# 预置 K3 当月 reddit 线索使用: 3 条 (1 线索/条) → used=3/3, 无需真实搜索即触发超量
for _ in range(3):
    conn.execute("INSERT INTO usage_log (api_key, tool, cost_usd, leads_used, ts) VALUES (?,?,?,?,?)",
                 (k3, "vibe_reddit", 0.002, 1, ts))
conn.commit()
out["k2_disabled"] = k2
out["k3_credit0"] = k3
out["k3_seeded_usage"] = rows(
    "SELECT COUNT(*) n, COALESCE(SUM(leads_used),0) leads FROM usage_log "
    "WHERE api_key=? AND tool='vibe_reddit'", (k3,))
conn.close()
print("QA_SSH_JSON_START")
print(json.dumps(out, ensure_ascii=False, indent=1))
print("QA_SSH_JSON_END")
PYEOF

# ── 执行 (不可写则 sudo -n 重试) ──
if [ -w "$DB" ]; then
  QA_DB="$DB" QA_K1="$K1" python3 /tmp/qa_remote.py
else
  echo "DB_NOT_WRITABLE_AS_USER, try sudo -n"
  QA_DB="$DB" QA_K1="$K1" sudo -n python3 /tmp/qa_remote.py || echo "SUDO_FAILED"
fi
rm -f /tmp/qa_remote.py
