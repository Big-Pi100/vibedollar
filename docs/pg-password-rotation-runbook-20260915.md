# PG 口令轮换操作单（2026-09-15，**待 owner 批准后执行**）

> 触发：`db.py` 的兜底常量明文含生产口令（== 线上 `.env`，md5 `b7c42279…`），且全树扫描确认
> **PG 明文 DSN 共 290 处**（tracked 十余处 + `_tools/**` 约 200 处 + 业务机 `/tmp` 537 个文件）；
> `sk-` 形态 **0 命中**（DeepSeek key 未落文件）。
> **结论：文件替换只能缩小暴露面，唯一真修复是轮换口令。**
> 本单**不含任何口令值**（执行时由操作者现场生成，不落入聊天/日志/提交）。

---

## 0. 前置检查（不改动任何东西）

- [ ] 确认 PG 角色名：从 DSN 看是 `vibedollar`（**未核实**：登录 `psql` 后 `\du` 确认）
- [ ] 确认哪些单元读 `.env`：`grep -l EnvironmentFile /etc/systemd/system/*.service`（预期 5 个：`mcp-server`/`v3-backend`/`internal_api`/`ops-server`/`vibedollar-creem`；`pool-phase` 另计）
- [ ] 仓库工作区干净：`git status --porcelain` 应为空（否则先归档）
- [ ] 记录当前服务基线：`systemctl is-active` 7 个 + 一条只读查询（如 `SELECT count(*) FROM sub_catalog`）

### 0.1 ⚠️ **强制前置：枚举每个服务的全部 EnvironmentFile 与 drop-in**（2026-09-15 事故换来的）

**事故**：轮换后的第一分钟，`vibedollar-creem`（支付）就 `password authentication failed` 崩溃循环 `NRestarts=8`。
根因**不是**代码兜底，而是 **2026-09-06 有人给它加了一个 drop-in**
`/etc/systemd/system/vibedollar-creem.service.d/pg.conf`，把 `VIBEDOLLAR_PG_DSN`（含旧口令）
`Environment=` **硬编码进 systemd 环境** —— 轮换只改了 `/opt/vibedollar/.env`，这个隐藏副本没跟着改。
（`db.py` 的硬编码兜底同期**掩盖了"该服务本该有自己的 DSN 来源"**，两个机制叠加才让轮换变成隐性故障。）

**所以轮换前必须做**（任何一处漏掉 = 换完就有服务起不来）：

```bash
# ① 每个单元的 EnvironmentFile（可能不止一个！creem 同时有主 .env 与自有 .env）
for u in mcp-server v3-backend internal_api ops-server vibedollar-creem pool-phase; do
  echo "== $u"; systemctl show "$u" -p EnvironmentFiles --value
done
# ② **drop-in**（隐藏副本都在这儿；目录存在本身就要看）
ls -l /etc/systemd/system/*.service.d/ 2>&1
grep -rn 'PG_DSN\|Environment=' /etc/systemd/system/*.service.d/ 2>&1
# ③ 全机搜"含 DSN 形态的文件"（排除 /proc /sys）
SCHEME='postgre'; SCHEME="${SCHEME}sql"   # 拆开写: 本文件不得出现连接串形态(扫描规则会自命中)
sudo grep -rlE "${SCHEME}://[^:[:space:]]+:[^@[:space:]]+@" /etc /opt --include='*.conf' --include='*.env' --include='*.service' 2>&1
```

**判定**：凡是出现"**显式 `Environment=` 内嵌 DSN**"的地方（而不是 `EnvironmentFile=` 引用）→
**必须在轮换前改成 `EnvironmentFile=` 或同步改值**。

> **⚠️ 2026-09-15 更正 —— 原写"`VIBEDOLLAR_DB_MODE` 2026-09-06 已移除，应一并清理"，这句是错的；照做会打坏支付。**
>
> 实测：**该变量仍是 3 个生产路径读取的活开关**，不是死配置 ——
> - `internal_api.py:214` `_connect()`：`== "postgres"` 走 `db_conn()`(PG)，**否则回落 sqlite**；
>   `:416` `!= "postgres"` 时发 `BEGIN IMMEDIATE`（SQLite 专属语法，PG 上是语法错 → 500）。
> - `creem_payment/subscriptions_store.py:29,53`：同样的 PG / 否则-sqlite 回落。
> - `scripts/reconcile_creem.py:51`：每日到期降级的 cron —— 该 cron **在命令行显式带了** `VIBEDOLLAR_DB_MODE=postgres`。
>
> 即：2026-09-06 大清理只让**主 DB 抽象**（`vibedollar_v2/pipeline/db.py`）变成恒 PG；
> **这三个消费方仍以它作"回落闸门"** —— 变量一旦缺失，它们会**静默写回 SQLite**，
> 正是当年"充值/置 tier 写进了另一张库"的架构脱节事故。
>
> **结论：保留，不要清**（P0 处置据此保留）。要真正退役，需先把这 3 处的 PG 分支**写死**并跑通相关测试，
> 再删变量 —— 那是独立的一次重构，不能顺手做。
**本单已按此修复**：删 `pg.conf`（备份 `backup/creem_dropin_20260915_162931/pg.conf`），
保留 `env.conf`（`EnvironmentFile=/opt/vibedollar/.env`）→ creem 的 DSN 只剩**一个真源**；
并把 `<repo>/deploy/vibedollar-creem.service` 补入库（原先根本没入库，提交 `cc3552f`）。

## 1. 备份（改前必做，能一步回到旧状态）

```bash
# 业务机
cp -a /opt/vibedollar/.env /opt/vibedollar/backup/env_before_rotate_$(date +%Y%m%d_%H%M%S)
md5sum /opt/vibedollar/.env            # 记录 md5（本单不留值）
# 单元文件（若里面内嵌过 DSN）
sudo tar czf /opt/vibedollar/backup/systemd_$(date +%Y%m%d_%H%M%S).tgz -C /etc/systemd/system mcp-server.service v3-backend.service internal_api.service ops-server.service vibedollar-creem.service pool-phase.service 2>/dev/null
```

## 2. 生成新口令（**不回显、不进 history**）

```bash
# 业务机上执行；方案 A：openssl（新口令只落在变量里）
NEWPW=$(openssl rand -base64 24 | tr -d '/+=' | cut -c1-24)
# 方案 B（推荐）：直接写进临时 SQL 文件，避免出现在任何命令行参数里
python3 - <<'PY'
import secrets, pathlib
pw = secrets.token_urlsafe(24)
pathlib.Path('/tmp/_rot.sql').write_text("ALTER ROLE vibedollar PASSWORD '%s';\n" % pw)
scheme = "postgre" + "sql"   # 拆开写：本文件不得出现完整连接串形态（扫描规则会自命中）
pathlib.Path('/tmp/_rot.newdsn').write_text(
    "%s://vibedollar:%s@127.0.0.1:5432/vibedollar\n" % (scheme, pw))
print("新口令已写入 /tmp/_rot.sql 与 /tmp/_rot.newdsn（勿 cat、勿提交）")
PY
```

## 3. 轮换（顺序不可换）

```bash
# ① 改 PG 侧（用超级用户；从 stdin 读，不进 history）
sudo -u postgres psql -d vibedollar -f /tmp/_rot.sql
# ② 改业务机 .env（只替换 VIBEDOLLAR_PG_DSN 那一行）
python3 - <<'PY'
import pathlib, re
env = pathlib.Path('/opt/vibedollar/.env')
new = pathlib.Path('/tmp/_rot.newdsn').read_text().strip()
t = env.read_text(encoding='utf-8')
t2 = re.sub(r'(?m)^VIBEDOLLAR_PG_DSN=.*$', 'VIBEDOLLAR_PG_DSN=' + new, t)
assert t2 != t, "没找到 VIBEDOLLAR_PG_DSN 行"
env.write_text(t2, encoding='utf-8')
print("已更新 .env（未回显口令）")
PY
# ③ 重启 5 个服务并验证
sudo systemctl restart mcp-server v3-backend internal_api ops-server vibedollar-creem
sleep 3; systemctl is-active mcp-server v3-backend internal_api ops-server vibedollar-creem
# ④ 关键读路径 + 巡检
/opt/vibedollar/venv/bin/python -c "import sys;sys.path.insert(0,'/opt/vibedollar');from vibedollar_v2.pipeline import metrics;print(metrics._conn().execute('SELECT count(*) FROM sub_catalog').fetchone()[0])"
/opt/vibedollar/venv/bin/python ops/ops_check.py > /tmp/ops_after.json && echo "ops_check rc=0"
```

**回滚（任一步失败）**：`ALTER ROLE` 改回旧口令 + `cp -a` 还原 `.env` + 重启服务。
> 旧口令在轮换后即失效，所以**回滚必须在旧口令作废前完成**（PG 只有一把；若要保险，可先用
> 一个临时角色并行验证新口令，再作废旧口令 —— 需要时我补这一版）。

## 4. 清掉 290 处明文（**在轮换之后**，否则清了也仍是已泄露状态）

```bash
# 4.1 tracked 文件（十余处）：把真值改成读环境变量
#   典型：scripts/ops/health_check_pg.py、scripts/backfill_*.py、scripts/run_tests.sh ……
#   口径：os.environ["VIBEDOLLAR_PG_DSN"]（缺则报错，不兜底）；shell: ${VIBEDOLLAR_PG_DSN:?}
#   注意：scripts/ops/ops_check.py 在 systemd/清单白名单里 → 改完必须 check_systemd_scripts --update 并同次提交
# 4.2 deploy/*.service：Environment=VIBEDOLLAR_PG_DSN=…  →  改为 EnvironmentFile=/opt/vibedollar/.env
# 4.3 _tools/**（约 200 处）：这些是未纳管临时件 → 建议**整批归档或删除**
#     （删前确认无脚本在跑：pgrep -af '_tools'）
```

## 5. 补扫描规则（**必须在 4 完成之后**，否则门禁立刻红）

- `scripts/prepush_check.py` 第 9 项 + `.github/workflows/secret-scan.yml` 各加两条：
  1. **DSN 形态**：`<scheme>://<user>:<非空口令>@<host>/<db>`（scheme 即 postgre+sql）。
     **注意：连注释/文档里也不许写完整形态的样例**，否则规则一上线就自命中 —— 本会话已踩过。
  2. **模型 key**：`sk-[A-Za-z0-9_-]{20,}`
- 加完跑：`python scripts/prepush_check.py --fast`（应 9/9，含新规则）+ 全树复扫应为 0。

## 6. 清 `/tmp`（轮换 + 规则补完后）

```bash
pgrep -af 'merge_rules_json|fetch_sub_rules|sub_catalog'   # 确认无脚本在跑
# 只删本次会话与历史探针留下的文件（2,129 个；其中 537 个含 DSN 形态）
ls /tmp | wc -l    # 删前后对比
# 保守做法：先 mv 到 /tmp/_trash_$(date +%s)/，确认服务无恙后再真正删
```

## 7. 验收（可证伪）

- [ ] 服务 7/7 `active`，关键读路径正常（`sub_catalog` 计数 > 0）
- [ ] `ops_check.py` rc=0，且 §13 漂移 0
- [ ] 全树复扫：DSN 形态 **0**、`sk-` **0**
- [ ] `prepush --fast` 全绿（含新加的两条规则）
- [ ] `deploy_python.py` 自证仍通过（说明 `.env` 被正确加载）
- [ ] 旧口令已失效：用旧 DSN 连一次应**失败**（`psql` 报认证错误）

## 8. 明确不做

- **不重写 git 历史**（`filter-repo` 风险大于收益；靠轮换作废即可）——
  代价：历史里的旧口令字符串仍在，但已无效；如未来要开源仓库，必须重写。
- 不把新口令写入任何注释、提交信息、日志或本单。
