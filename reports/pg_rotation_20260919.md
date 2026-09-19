# PG 口令轮换报告 — 2026-09-19

一次性工具输出泄漏了 `vibedollar_test` 的完整 DSN。本次只轮换**应用用户 `vibedollar`**，
superuser `postgres` 未动。全程未打印任何口令（旧/新/DSN 密码段一律掩码）。

## 0. 结论摘要

| 项 | 结果 |
|---|---|
| 轮换角色 | `vibedollar`（非 superuser，rolcanlogin=t） |
| 真实凭据位置 | 2 处（1 真源 + 1 副本），全部已同步 |
| 旧口令反查 | **0 命中**（回滚记录除外） |
| 服务状态 | 6/6 active running，NRestarts=0 |
| 回滚记录 | `/root/pg_pw_rollback_20260919_183729.txt` (600) |

## 1. 枚举清单（掩码：路径 + 行号）

### 凭据真实所在（轮换前）

| 路径 | 行 | 内容（掩码） | 定性 |
|---|---|---|---|
| `/opt/vibedollar/.env` | 17 | `VIBEDOLLAR_PG_DSN=postgresql://vibedollar:****(32)@127.0.0.1:5432/vibedollar` | **唯一真源** |
| `/opt/vibedollar/creem_payment/.env` | 11 | 同上（同值） | **重复副本** |
| `/tmp/inspect_data.py` | 3 | `DSN = "postgresql://vibedollar:****(32)@…"` | 残留调试脚本，**原 644 全局可读** |
| `/tmp/inspect_events.py` | 2 | 同上 | 残留调试脚本，**原 644 全局可读** |

### 会连 PG 的 unit 与它们的 env 来源

| unit | EnvironmentFiles / Environment |
|---|---|
| `v3-backend.service` | EF=`/opt/vibedollar/.env` (drop-in 10-env-file.conf) |
| `internal_api.service` | EF=`/opt/vibedollar/.env`（unit 内联） |
| `pool-phase.service` | EF=`-/opt/vibedollar/.env`（unit 内联，可选） |
| `ops-server.service` | EF=`/opt/vibedollar/.env`（unit 内联） |
| `vibedollar-creem.service` | EF=`/opt/vibedollar/creem_payment/.env` ＋ drop-in env.conf 追加 `/opt/vibedollar/.env` |
| `mcp-server.service` | EF=`/opt/vibedollar/.env`（unit 内联） |

全部 `*.service.d/pg.conf` 只含注释 + `VIBEDOLLAR_DB_MODE=postgres`，**无 DSN**。
09-15 的修复完好：`v3-backend`/`mcp-server`/`internal_api` 的 `pg.conf:1-2` 与
`pool-phase.service:21` 都是 "removed stale Environment=VIBEDOLLAR_PG_DSN" 的留痕注释。

### 检查过、确认不是凭据位置

- `/root/.pgpass`、`/home/ubuntu/.pgpass`、`/var/lib/postgresql/.pgpass` — **不存在**
- `/opt/vibedollar/creem_payment/.env.example` — 仅占位符
- `/opt/vibedollar/backup/**` — 含**上一代**（09-15 前）`****(18)` 口令，非当前值
- `/opt/vibedollar/ops/pg_backup.sh` — 用 `sudo -u postgres pg_dump`（peer 认证），**不涉口令**
- `~/.workbuddy/skills/anysearch/.env`（ubuntu 与 root 两份）— 只有 anysearch/XPOZ 键，与 PG 无关

### 运维机 vibedollar-ops（VM-0-14-ubuntu）

- `/opt/vibedollar-ops/.env.agent` → 只有 `DEEPSEEK_API_KEY`，**无 PG 凭据**
- `/opt/vibedollar-ops/.env` → 只有 SMTP 配置，无 DSN
- `/opt/vibedollar-ops` 全树、`/root`、`/etc/cron.d`、`/var/spool/cron` — **零 PG 凭据**
- **运维机不需要轮换**（它通过 SSH/ProxyJump 到业务机，不走 PG 口令）

**枚举方法**：不依赖模式匹配，改为全盘搜索**口令字面量**（并额外搜 base64 编码形态），
覆盖 `/opt /etc /root /home /usr/local /srv /var/spool /var/www /usr/lib/systemd
/var/lib/systemd /run/systemd /tmp /var/tmp /var/log /var/lib/postgresql`。

## 2. 轮换目标用户

**`vibedollar`**（非 superuser）。依据：`vibedollar_test` 属主=`vibedollar`；
代码库所有 DSN 都用 `vibedollar`；`scripts/run_tests.sh` 由 `VIBEDOLLAR_PG_DSN` 换库名推导（角色/口令复用）。
全盘搜 `postgresql://postgres:` → **0 个文件**。故泄漏的不是 superuser，superuser 已排除，影响面最小。

## 3. 新口令存放位置（仅路径，无内容）

轮换后，全盘只有 **5 个文件**持有新口令，**全部 mode 600**：

1. `/opt/vibedollar/.env`（真源）
2. `/opt/vibedollar/creem_payment/.env`（副本）
3. `/root/pg_pw_rollback_20260919_183729.txt`（回滚记录）
4. `/tmp/inspect_data.py`（已同步 + 644→600）
5. `/tmp/inspect_events.py`（已同步 + 644→600）

口令：32 位 `[A-Za-z0-9]`（URL 安全，无需转义），在业务机本地用 `secrets` 生成，未打印。
`ALTER USER` 执行时 PG `log_statement=none`（不会进 PG 日志），`password_encryption=scram-sha-256`。

## 4. 服务状态表（轮换后）

| unit | is-active | NRestarts | 健康证据 |
|---|---|---|---|
| internal_api | active running | 0 | `/docs` 200, `/openapi.json` 200 |
| ops-server | active running | 0 | `/` → 200 HTML |
| v3-backend | active running | 0 | journal 无错 |
| vibedollar-creem | active running | 0 | `/healthz` → `{"ok":true}` |
| mcp-server | active running | 0 | `127.0.0.1:8769/mcp` → 406（端点存活，要求 Accept 头） |
| pool-phase | active running | 0 | 接力恢复推进：625→650→675 /1000 实时入库 |

PID 1967017–1967062，均起于 18:37:31–32。PG 侧 `vibedollar` 3 条活动连接。

**日志**：PG 日志仅 18:37:29 两条 `password authentication failed for user "vibedollar"`
（ALTER 与重启之间约 3 秒的预期过渡窗口），18:37:32 之后**再无**认证失败。
`journalctl` 近 6 分钟 6 个 unit **零**认证/连接错误。

## 5. 反查（旧口令）

在全部枚举位置搜索旧口令字面量（含 base64 形态）→ **命中 0**。
唯一持有旧口令的是**故意的回滚记录** `/root/pg_pw_rollback_20260919_183729.txt`（root-only，600）。

## 6. 回滚

- 记录：`/root/pg_pw_rollback_20260919_183729.txt`（600，含旧/新口令 + 回滚命令）
- 机械回滚：`sudo bash /root/pg_pw_rollback_20260919_183729.restore.sh`（700，`bash -n` 通过；
  运行时从上面的 .txt 读取旧口令，脚本自身不含字面量）
- 手工步骤：
  1. `sudo -u postgres psql -c "ALTER USER vibedollar WITH PASSWORD '<旧口令>'"`
  2. 把 `<旧口令>` 写回两个 .env 的 `VIBEDOLLAR_PG_DSN`
  3. `sudo systemctl daemon-reload`
  4. `sudo systemctl restart internal_api ops-server v3-backend vibedollar-creem mcp-server pool-phase`

轮换过程本身用 `trap … EXIT` 包住：任一步失败自动调用回滚脚本。

## 7. 没覆盖 / 不确定 / 建议跟进

1. **泄漏源头未在磁盘上找到**：本机 `.dsh` 会话库、`.workbuddy`、两侧服务器都没有当前
   32 位口令的持久副本（本机只有 09-15 前的 18 位旧值）。泄漏发生在会话记录里 —— 该值现已作废。
2. **历史归档仍含上一代明文口令**：`/opt/vibedollar/backup/**`（含 `backup/vps-drift-20260905/**`）
   与运维机备份里有几十处 `****(18)` 旧口令。该代已失效，非当前风险，但建议整体清理/加密归档。
   本机 `E:\vibedollar\backup\panorama-p0-20260905\*` 与 `.workbuddy` 记忆文件同样是旧 18 位值。
3. **两个 /tmp 调试脚本我选择同步而非删除**（不是我的文件）：已 600，但仍是未来轮换必须记得的一处。
   建议移入仓库或删除。
4. **顺带发现（与 PG 无关）**：`/home/ubuntu/.workbuddy/skills/anysearch/.env` 与
   `/root/.workbuddy/skills/anysearch/.env` 权限为 **666 全局可写**，内含 API key，建议收紧到 600。
5. **superuser 未轮换**（按设计要求）。本题场景泄漏的是应用用户，已用最小影响面方案处理。
6. **internal_api(8771) 与 mcp-server(8769) 没有免鉴权的 GET 健康路由**；存活是用
   404/406 响应 + 监听套接字 + PG 连接数证明的，而非 200。
7. **过程中我自己的工具 bug**：外层 JS 吞掉了 `\$` 转义，导致首次生成的回滚脚本为空
   （报 `E1: unbound variable`）。已发现并重建、`bash -n` 校验通过。该窗口内回滚**记录** `.txt`
   始终完好，手工回滚随时可用。
8. 掩码脚本有一次 `UnicodeDecodeError`（某行非 UTF-8 日志），仅影响该行显示，全程无口令被打印。
