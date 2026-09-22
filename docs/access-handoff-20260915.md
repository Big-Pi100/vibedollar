# 访问与凭据交接索引（2026-09-15）

> ⚠️ **原则：本文件只写「在哪、谁持有、怎么用、怎么轮换」，绝不写任何密钥值。**
> 值一律存在于：服务器 `.env` / 开发机 ssh 私钥文件 / owner 自己的控制台（⚠️ **运维机那把私钥不在 `~/.ssh/` 下**，见第一节 ⚠️）。
> 原因：① 进 git = 永久泄露；② `scripts/prepush_check.py` 第 9 项（镜像 `secret-scan.yml`）
> 会扫明文凭据，命中即 pre-push 失败。
> 凡标 `(未核实)` 的，是我**没有实际读取**的，接手时请自行确认。
>
> **修订记录（2026-09-15 晚）**：
> ① 第一节私钥路径**写全**（旧版只写"`~/.ssh/config` 指定 `IdentityFile`"，读起来像 key 在 `~/.ssh/` 下 —— 实际不在）；
> ② 第三节 PG 口径**更正**（旧版写「`VIBEDOLLAR_DB_MODE` 并不存在」→ **已被推翻**，它是活开关、绝不可删，登记在 `docs/README.md` §三）；
> ③ 第六节第 5 项由"待轮换"改为"**已闭环**"，并补 `/tmp` 清理前后数字；
> ④ 第八节自检清单勾掉已完成项。**两处旧结论已废，与本版冲突时以本版为准。**

---

## 一、主机与登录

| 用途 | 地址 | 登录方式 | 凭据位置 |
|---|---|---|---|
| **业务机**（业务/站点/MCP/DB） | `43.160.214.151` | `ssh vibedollar`（本地 `~/.ssh/config` 别名） | 本机 `~/.ssh/` 私钥（**不入仓库**） |
| **运维机**（巡检/备份/报表） | `43.160.194.26` | `ssh vibedollar-ops` | 开发机 `E:\WorkBuddy\2026-07-20-14-46-37\sg_key.pem`（**不在 `~/.ssh/` 下**；`~/.ssh/config` 的 `Host vibedollar-ops` 用**绝对路径** `IdentityFile` 指向它，**不入仓库**）；`root` 不可用，仅 `ubuntu` —— 详见下方 ⚠️ |
| 开发机（本会话所在） | Windows，仓库 `E:\vibedollar` | — | GitHub 走 `github.com:Big-Pi100/vibedollar.git`（SSH key 在本机） |

- **SSH 偶发超时是常态**（本会话大量出现）→ 一律重试 3–4 次、长任务后台跑（见交接记忆 §五）。
- 业务机**没有**到运维机的 ssh 通路（设计如此：业务机不该有运维脚本）；运维机通过自己的 key SSH 进业务机采集。

> ### ⚠️ 运维机私钥（2026-09-15 实测复核，**旧版写得不清楚**）
>
> **旧版只写"本机 `~/.ssh/config` 指定 `IdentityFile`"，读起来像 key 在 `~/.ssh/` 下 —— 不是。**
> 它躺在**另一个会话的工作目录**里：`E:\WorkBuddy\2026-07-20-14-46-37\sg_key.pem`（1,674 B，2026-07-24）。
> 全路径另见 `scripts/ops/README.md` §SSH 通路表、`docs/core/06-ops-runbook.md` §1 主机表。
>
> **已核实的四个事实**（不是"看着像"）：
> 1. 本地 `ssh-keygen -l` 指纹 = `SHA256:JW3pqiGHtmoJJjoZwdcRBXqWhami7dOCGTTDbcTxB+A`（RSA 2048，无注释）；
> 2. 运维机 `~/.ssh/authorized_keys` **只有一条**，指纹与上面**逐位一致** → 文档描述的就是当前生效的那把；
> 3. `ssh -o BatchMode=yes vibedollar-ops whoami` → `ubuntu`（**无交互口令**，且确实只有 `ubuntu`，`root` 不通）；
> 4. 该目录**不是 git 仓库**（`E:\WorkBuddy` 整个树都不是），所以没有 git 泄露面。
>
> **恢复路径**：这把 key 在腾讯云侧的名字是 **`skey-aosze4hp`**（`skey-` 前缀 = 腾讯云 SSH 密钥对）
> → owner 的腾讯云控制台 →「SSH 密钥」可查 / 重置 / 重新绑定。**这是目前唯一记录的恢复来源。**
>
> **⚠️ 待办（风险）**：`E:\WorkBuddy\2026-07-20-14-46-37\` 是**另一个会话的工作目录**，同目录还堆着
> 100+ 个旧 reddit 代理 / WireGuard / nginx / 调试脚本，看起来是个清理候选 ——
> **清掉那个目录 = 清掉这份私钥**。清之前请先把 `sg_key.pem` 复制到 `~/.ssh/`
> （并同步改 `~/.ssh/config` 的 `IdentityFile` 为 `C:\Users\Lenovo\.ssh\sg_key.pem`），或至少交一份到 owner 侧备份。

## 二、域名 / 边缘 / 隧道

| 项 | 位置 | 说明 |
|---|---|---|
| `vibedollar.net` | **Cloudflare 隧道**（2026-09-23 起，原来是 A → 业务机） | NS 在 Cloudflare；根域现在是**隧道 CNAME**（`cloudflared tunnel route dns vibedollar-mcp vibedollar.net --overwrite-dns` 创建），本地入口 `127.0.0.1:80`（nginx）。`www.vibedollar.net` 是它的 CNAME，同样走隧道（ingress 里单独一条 `www` 规则）。
**为什么改**：2026-09-22 22:54 起站点间歇 522 —— CF 边缘到源站 80 的入站被丢（直连 IP:80 4/4 成功、经 CF 只有 30~70%，失败请求在源站日志零痕迹）。机器侧已排除（`INPUT ACCEPT`、无 CF 网段封禁、`ListenOverflows=0`、fd 充足），轻量服务器云防火墙也确认 80/443 全放通 → 只剩机房外那一层。隧道是**出站**连接，直接绕开整条入站路径。
**回滚**：Cloudflare 控制台把根域改回 `A 43.160.214.151`（已代理）并删除该隧道 CNAME 记录即可；本机配置备份在业务机 `~/.cloudflared/config.yml.pre-site-<时间戳>`。 |
| `mcp.vibedollar.net` | Cloudflare 隧道（`cloudflared`，业务机 systemd 服务） | 隧道凭据在业务机 `~/.cloudflared/`（**不入 git**）；本地入口 `127.0.0.1:8769` |
| IndexNow key | 站点根目录（`site/` 内 key 文件） | 由 CI 步骤 `push_indexnow.py` 使用 |
| DNS 注册商 | DNSPod（owner 账号） | 仅注册商，NS 已迁 Cloudflare |

## 三、数据库

| 项 | 位置 | 说明 |
|---|---|---|
| PostgreSQL `vibedollar` | **业务机本地** | 连接串在业务机 `/opt/vibedollar/.env`，变量名 **`VIBEDOLLAR_PG_DSN`**（2026-09-15 复核实测；多个 systemd 单元以 `EnvironmentFile=` 加载该 `.env`，所以它是权威来源；`db.py` 在环境里没有该变量时会**回读这个文件**，见 `db.py:39-59`）。⚠️ **`VIBEDOLLAR_DB_MODE` 是活配置，绝不能当死配置清理** —— 它仍是 3 处生产路径「`postgres` → PG / 否则**静默回落 SQLite**」的闸门：`internal_api.py:214` 与 `:416`、`creem_payment/subscriptions_store.py:29` 与 `:53`、`scripts/reconcile_creem.py:51`（另 `deploy/pool-phase.service:11` 显式设它，约 60 个脚本 `setdefault` 它）。⚠️ **systemd 陷阱**：`EnvironmentFile=` **覆盖** drop-in 的 `Environment=` —— drop-in 里写死的旧 DSN 在 `EnvironmentFile` 消失前**完全无声**（2026-09-15 已清，见 `docs/pg-password-rotation-runbook-20260915.md` §0.1） |
| 应用侧访问 | `vibedollar_v2/pipeline/db.py`（兼容桥，恒 PG） | **清理/写入必须用应用角色**（`metrics._conn()`），别用 `sudo -u postgres`（会静默失败，已踩） |
| 备份 | 业务机 cron 03:00 `ops/pg_backup.sh` → 运维机 `backup.sh` 拉最新一份 dump | 运维机保留 7 天滚动 |

- **口令轮换状态（2026-09-15 16:22，已完成）**：新口令 32 字符，**新凭据直连 PG 验证通过**（`sub_catalog` 行数核对无误）。
  旧口令**已作废**。仓库侧：`db.py` 的明文兜底已移除（`4b9fe3a`，缺变量只给占位符 + **stderr** 告警，永不恢复真值）；
  全仓明文 DSN **301 处 → 0**（P1）；systemd 内嵌 DSN **0 处**（P0，含 `*.service.d/*.conf` 全枚举）。
  ⚠️ **git 历史里旧口令仍在**（只轮换、**不重写历史**）→ 这正是"轮换"承担了泄露处置的原因；旧值现已无效，不必恐慌，但**别再启用**。

## 四、应用密钥（**只在 .env，不入 git**）

> ⚠️ **例外（2026-09-15 复核发现，同日已处置）**：PostgreSQL 口令**曾**明文写在仓库
> `vibedollar_v2/pipeline/db.py` 的默认 DSN 兜底值里（自 `11de71f` 起就在 git 历史中；
> `4b9fe3a` 已从工作树移除，**git 历史里仍在**，靠 2026-09-15 16:22 的轮换作废）—— 见第六节第 5 项。

| 用途 | 位置 | 备注 |
|---|---|---|
| **DeepSeek（LLM）** | 业务机 `/opt/vibedollar/.env` | 本会话用它跑 rules 精提取（模型 `deepseek-chat`）。⚠️ **见第六节：建议轮换** |
| 支付（Creem） | 业务机 `creem_payment` 服务 + `.env` | 另有 `internal_api`（8771）、`ops_server`（8788） |
| 邮件发送/收信 | 业务机营销链 `.env`；运维机 `.env.agent`（QQ SMTP，报表用） | `fetch_inbound.py`（业务机 cron 每 5 分钟）、`notify_leads` 开关（只服务"候选积压"提醒） |
| API key 发放（客户侧） | 业务机 DB `api_keys` 表 | 测试/内部账号：`account_kind IN ('test','internal')`；客户端 key 形如 `vibedollar_<hex>`（**secret-scan 的对象**） |
| **Reddit** | **无凭据（红线）** | 全链路走 Arctic Shift（零凭据）+ 档案；**明确不接 Reddit API** |

## 五、第三方（零凭据）

| 服务 | 用途 | 备注 |
|---|---|---|
| Arctic Shift (`arctic-shift.photon-reddit.com`) | 帖/评论/子版/rules 全部数据源 | 无 key；有动态限流（429 时看 `X-RateLimit-Reset`）；**subreddits/rules 单请求会 414/422，要按 URL 切批 + 退避** |
| Cloudflare / DNSPod | 见第二节 | owner 控制台 |
| GitHub Actions | 站点 CI（`site/**` 等路径触发） | 仓库 Secrets：`VPS_SSH_KEY`（**owner 持有**） |

## 六、⚠️ 需要轮换 / 复盘的项（本会话产生）

1. **DeepSeek key**：本会话我的脚本把它读出来用，**只打印了前缀 `sk-5b1…`（35 字符）**，完整值**未**出现在对话或日志里。但**前缀 + 长度已出现在会话记录**，且 `_tools/llm_review_rules.py` 在业务机 `/tmp` 有副本（含读 .env 逻辑，不含值）。
   → 建议：**若这份会话记录会外传，请轮换 DeepSeek key**；否则至少确认业务机 `/tmp/llm_review_rules.py` 等临时文件在不需要时删除。
2. **GitHub Actions `VPS_SSH_KEY`**：本会话未读取、未改动 `(未核实)`；如怀疑泄露请轮换。
3. **本会话公开过的非密钥信息**（可接受，但知悉一下）：两个主机 IP、运维机 ssh 别名、DB 名、服务端口（8769/8771/8788/8780）、测试账号 `account_kind`、业务机文件路径、`fashionreps/SaaS` 等公开 sub 名。
4. **轮换后要改的地方**：业务机 `/opt/vibedollar/.env`（LLM/支付/邮件）→ 重启对应服务（`mcp-server`/`v3-backend`/`internal_api`/`vibedollar-creem`）；运维机 `.env.agent` → 巡检 cron 自动生效；GitHub 仓库 Secrets → CI 下次跑生效。
5. **✅ PostgreSQL 口令（2026-09-15 复核发现 → 同日已闭环；本节留档供复盘）**：口令**曾**明文写在仓库
   —— `vibedollar_v2/pipeline/db.py:19` 的默认 DSN 兜底值（自 `11de71f`「P1 PG 迁移」起就在 git 历史中），
   且实测**与线上 `.env` 的值逐字节相同**（当年只比对 md5，未读取明文）：线上那条 `VIBEDOLLAR_PG_DSN` 行与
   仓库默认值行的 md5 都是 `b7c422794eab60185d73ece17382a0bb`。
   风险面不止仓库：业务机 `/tmp` 里 **554 个**文件含 `<scheme>://user:pass@` 形态（其中 360 个提到
   `VIBEDOLLAR_PG_DSN`），等于同一口令散落在 2,128 个临时文件堆里。
   **处置（全部已落地，2026-09-15）**：
   - **轮换 PG 口令**（16:22；改 PG 角色 + 业务机 `.env`）—— 旧口令随之作废，**这才是真修复**；
   - `db.py` 默认值改为「读不到就占位报错」，**不再兜底真口令**（`4b9fe3a`）→ 连带暴露了 cron /
     运维机 SSH 直调这类「过去靠兜底活着」的隐式依赖，已改为回读权威 `/opt/vibedollar/.env`（`d7c64d7`）；
   - 全仓明文 DSN **301 处 → 0**（P1）；systemd 内嵌旧口令 **4 处 → 0**（P0）——
     其中 `vibedollar-creem` 的 09-06 drop-in 曾把支付服务打成崩溃循环（`NRestarts=8`），
     完整时间线见 `docs/pg-password-rotation-runbook-20260915.md`；
   - 业务机 `/tmp` 已清（**2,128 → 2** 个顶层文件、**554 → 0** 个含连接串、**37 MB → 176 KB**，
     18:0x，"mv → 观察 → 删"，健康闸门 7/7 active 通过后才删）。
   - **不重写 git 历史**（`filter-repo` 风险 > 收益）→ 所以第四节的「密钥不入 git」**对该口令的历史不成立**，知悉即可。
   → 附：`scripts/prepush_check.py` 第 9 项（镜像 `.github/workflows/secret-scan.yml`，两者都跑 `git grep` **全树**）
   的规则 **已从 3 条扩到 4 组**（2026-09-15）：①tokens / 私钥（原有三条 `vibedollar_[0-9a-f]{32,}` /
   `TEST_TOKEN=[0-9a-fA-F]{16,}` / `BEGIN … PRIVATE KEY`）②**DSN 内嵌凭据** ③**模型 key `sk-`** ④`docs/` 里
   连连接串**形态**都不许出现（`.py`/`.sh` 注释也算）。**没有用任何 allowlist**（按 owner 定调：会随文档增长而腐化）。
   教训留档：扩规则之前，「9/9 全绿」**并不代表**没有明文凭据，只代表没命中那三条正则 —— 别拿扫描器给自己背书。
6. **Reddit**：仍然零凭据（红线），本次复核未发现任何 Reddit 凭据；第三方只走 Arctic Shift。

## 七、本机（开发机）依赖

| 项 | 值 |
|---|---|
| 仓库 | `E:\vibedollar`（git，分支 `main`） |
| 部署工具 | `python scripts/deploy_python.py <repo相对路径>`（LF 归一 + 清单同步 + 重启 + 双端 md5 自证） |
| 无头浏览器 | `C:\Users\Lenovo\AppData\Local\ms-playwright\chromium-1208\chrome-win64\chrome.exe`，`NODE_PATH=E:\vibedollar\social-pipeline\social-image-gen\node_modules` |
| 环境注意 | 控制台是 GBK；`~/.ssh/config` 里 `vibedollar` / `vibedollar-ops` 两个别名是本会话所有远程操作的入口 |

## 八、交接前自检（建议 owner 逐项确认）

- [ ] DeepSeek key 是否需要轮换（见第六节第 1 项）
- [x] 业务机 `/tmp` 是否清理：**已清**（2026-09-15 18:0x；2,128 → 2 个顶层文件、554 → 0 含连接串、37 MB → 176 KB）。
      ⚠️ 小尾巴：`scripts/deploy_python.py` 每次部署会在业务机留 `/tmp/<basename>.new`（上传中转），**会自己长回来**，见到不必惊
- [x] `vibedollar_v2/pipeline/db.py` 的默认 DSN 兜底是否改成「读不到 `VIBEDOLLAR_PG_DSN` 就报错」：**已做**（`4b9fe3a` + `d7c64d7` 回归修复）
- [x] PG 口令是否轮换：**已做**（2026-09-15 16:22；见第三节）
- [ ] 两份交接文档（`docs/session-handoff-20260915.md`、本文件）是否只存在私有仓库
- [ ] **运维机私钥 `sg_key.pem` 是否有 owner 侧备份 / 是否已从 `E:\WorkBuddy\2026-07-20-14-46-37\` 挪进 `~/.ssh/`**
      （见第一节 ⚠️；那个目录像清理候选，而它**目前是这份私钥的唯一副本**）
- [ ] `~/.cloudflared/`、各 `.env` 是否都有 owner 侧备份（它们同样是唯一副本）
