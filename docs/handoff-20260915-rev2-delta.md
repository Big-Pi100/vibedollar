# 交接·修订版 delta（2026-09-15 16:4x）— 叠加在 `session-handoff-20260915.md` 之上

> **用法**：先读 `docs/session-handoff-20260915.md`（含他人补的 §七 工具链/接线落地），
> **再读本文件** —— 它以**最新状态**为准，覆盖旧版里过时或错误的部分。**不重复旧版已有的内容。**
> 只写实测事实；未验证标 `(未验证)`；**不含任何口令/密钥值**。

---

## A. 最新状态（16:3x 实测，覆盖旧版）

| 项 | 值 |
|---|---|
| 服务 | **6/6 active** |
| `sub_catalog` | 95,217 行 · `rules_json` 100% · `structured` 100% |
| LLM 精提取 | 1,142 个"产品用到的 sub"；其余为确定性口径 |
| 全库门槛 | `min_account_age_days 201` / `min_karma 324` / `selfpromo_ratio_pct 108` / `scope 498`；`min_comment_karma` 与 `negative_karma_moderated` = **0**（细则维度确定性抽不到） |
| 触达接线 A/B/C | **已完成**（`cd7bade`；live 131/131、prepush 9/9、`app.js?v=20260915a`） |
| PG 口令 | **已轮换**（2026-09-15 16:22，新口令 32 字符，新凭据直连 PG 验证通过） |
| `db.py` | 明文兜底已移除（`4b9fe3a`）；缺 `VIBEDOLLAR_PG_DSN` 只给占位符 + 告警，**永不恢复真值** |

**旧版里已过时/错误的（以本条为准）**：
- 旧版说"触达接线未开始" → **已完成**；
- 旧版说"值只在服务器 .env / ssh / cloudflared" → **PG 口令曾在仓库**（`db.py:19`，`4b9fe3a` 已移除，git 历史仍在）；
- 旧版说"secret-scan 通过 = 无明文凭据" → **错**：只有 3 条正则（`vibedollar_[0-9a-f]{32,}` / `TEST_TOKEN=` / `BEGIN … PRIVATE KEY`），**不覆盖 DSN/`sk-`**；
- 旧版说"`/tmp` 只有 3 个文件" → 实际 **2,136 个 / 34 MB**，其中 **537 个含 DSN 明文**、360 个提到 `VIBEDOLLAR_PG_DSN`；`sk-` **0 命中**；
- 旧版说 `VIBEDOLLAR_DB_MODE` 存在 → **2026-09-06 已移除**（陈旧 drop-in 里还残留）。

---

## B. 下一步（按优先级，含可直接执行的命令）

### P0 ★ 先判定并清理 3 个隐藏 drop-in（**本轮卡在引号问题，未完成**）
**已实测存在**（都含内嵌 `Environment=`）：
```
/etc/systemd/system/mcp-server.service.d/pg.conf      8-25 建
/etc/systemd/system/v3-backend.service.d/pg.conf      9-12 建
/etc/systemd/system/internal_api.service.d/pg.conf    8-25 建
/etc/systemd/system/mcp-server.service                ← 单元文件自身
/etc/systemd/system/v3-backend.service                ← 单元文件自身
/etc/systemd/system/pool-phase.service                ← 单元文件自身
```
**为什么必须做**：creem 的同类 `pg.conf`（9-06 建）**内嵌旧口令 DSN** → 轮换后支付服务崩溃循环
（`NRestarts=8`）；删掉它 + 改用 `EnvironmentFile=/opt/vibedollar/.env` 才恢复。
**这三个内容尚未验证**（不猜）。判定用 md5 比对（**不打印值**）：

```bash
# 存成 /tmp/chk.sh → scp → bash /tmp/chk.sh（不要内联: PS 会吞引号）
for f in /etc/systemd/system/mcp-server.service.d/pg.conf \
         /etc/systemd/system/v3-backend.service.d/pg.conf \
         /etc/systemd/system/internal_api.service.d/pg.conf; do
  printf '%-56s ' "$f"; sudo grep -oE 'postgresql://[^ ]+' "$f" | md5sum
done
printf '%-56s ' '主 .env(新)'; grep -oE 'postgresql://[^ ]+' /opt/vibedollar/.env | md5sum
printf '%-56s ' '轮换前备份(旧)'; grep -oE 'postgresql://[^ ]+' /opt/vibedollar/backup/env_before_rotate_20260915_162212 | md5sum
```
**处置**（同 creem）：命中"旧值" → 该 drop-in 改为 `EnvironmentFile=/opt/vibedollar/.env`（或删除，
若主 `.env` 已加载）→ `daemon-reload` → 重启该服务 → 验证 active + 一条关键读路径 + `journalctl` 无认证错误。
**注意**：它们对应的服务**现在 active**，但"为什么 active"未验证（可能是 `.env` 胜出）→ 判定后再动。

### P1 批量替换 290 处明文 DSN（owner 已交给我，未开始）
tracked 十余处：★`scripts/ops/ops_check.py:525`（**在 systemd 清单里 → 改完必须
`check_systemd_scripts.py --update` 并同次提交**）、`scripts/ops/health_check_pg.py:6`、
`scripts/backfill_sd_json.py`、`backfill_account_kind.py`、`clean_comment_id_literal.py`、
`overage_e2e_test.py`、`run_tests.sh`、`mkt_keyword_seed.py`、`migrate_wallet_split.py`、
`lead_judge_sync.py`、`deploy/pool-phase.service:12`、`docs/archive/sqlite-legacy-20260906/migrate_sqlite_to_pg.py`；
另有 `_tools/**` 约 200 处（**建议整批归档/删除前先 `pgrep` 确认无脚本在跑**）。
口径：`os.environ["VIBEDOLLAR_PG_DSN"]`（**缺则报错，不兜底**）；shell 用 `${VIBEDOLLAR_PG_DSN:?}`。

### P2 补两条扫描规则（**必须在 P1 之后**，否则门禁全红）
`scripts/prepush_check.py` 第 9 项 + `.github/workflows/secret-scan.yml`：
① **DSN 形态**（**注释里也不许写样例** —— 本会话踩过自命中）② `sk-[A-Za-z0-9_-]{20,}`。

### P3 清 `/tmp`（轮换 + 规则补完后）
先 `mv` 到 `/tmp/_trash_$(date +%s)/`，确认服务无恙再删。

### P4 触达线剩余（唯一剩下的主线功能缺口）
- **§四.2 机制修复**：`sub_catalog_band_state(band, cursor, last_full_pass_at, done_at)` + 分带轮转 +
  巡检"某带 `done_at` 超期 → 🟡"。根因：游标卡在 2017-12 无人告警；`--after-latest`
  **结构上补不了**"门槛放宽后早存在但不达标"的 sub（实测 24,689 行 **100%** 属此类）。
- **三条数据侧待办**：合并脚本 `bans` 去重口径 / `fashionreps` 的 `min_karma` 漏抽 /
  全库 `gates` 里 `"stated"` 占位值清理。
- 小项：`sub_rule_llm` 加 `prompt_version`+`run_id`（改 prompt 会新老混杂、无法按版本审计）；
  合并脚本加"每 500 sub 一行进度"（现在中途无输出，只能靠 `structured` 计数判断）。

---

## C. 本轮新增的坑（旧版 §五 之外，按严重度）

1. **隐藏 drop-in 会带凭据并覆盖 env 文件**（creem 事故根因）→ **轮换前必须枚举
   `systemctl show -p EnvironmentFiles` + `*.service.d/*.conf`**（已写进轮换单 §0.1）。
2. **删"代码兜底"会暴露隐式依赖**：`db.py` 兜底一删，creem 缺 DSN 立刻炸 → 改兜底前先排查谁在依赖它。
3. **PowerShell 传 ssh 内层引号会被吞**：`2>/dev/null`、`$( )`、SQL 单引号、`printf '%-56s '`、
   `grep -E "a|b"` 全崩过（本轮 ≥3 次）。**唯一可靠：写成 `.sh` → scp → `bash`**。
4. **`systemctl is-active` 会说谎**：creem 崩溃循环时仍可能返回 `active`；重启后短暂 `activating`
   也**不等于**失败 → **必须配健康检查（`curl` 端口）+ `journalctl`**。
5. **psycopg2 必须走 cursor**（`c.execute` 直接报错 —— 轮换脚本首次因此误判并触发自动回滚，好在回滚路径是好的）。
6. **同一 checkout 多写者**：`cd7bade`/`402e98f`/`b9a9fb7`/`1645d81`/`a008c26`/`ef761c4`/`bd50555`
   都不是我提交的。**约定：单写者；提交前 `git diff --cached --name-only` 复核；永不 `git add -A`。**
   （本轮我的写操作就撞到"文件已被他人修改"的写保护，说明约束在生效。）

---

## D. 本次安全线已完成（细节见轮换单）

`4b9fe3a`（`db.py` 去兜底）→ **PG 口令轮换成功**（新凭据直连验证；首次执行**自动回滚**成功，
生产零悬空）→ creem 事故修复（删 9-06 的旧 drop-in + 用 drop-in 加载主 `.env`）→
`cc3552f`（`deploy/vibedollar-creem.service` **入仓** —— 原先根本没入库）→ `02a5ffa`（轮换单 §0.1 强制前置）。
备份：`backup/env_before_rotate_20260915_162212`（旧 .env）、`backup/creem_dropin_20260915_162931/`（旧 drop-in）。
