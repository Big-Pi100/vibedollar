# 访问与凭据交接索引（2026-09-15）

> ⚠️ **原则：本文件只写「在哪、谁持有、怎么用、怎么轮换」，绝不写任何密钥值。**
> 值一律存在于：服务器 `.env` / `~/.ssh` 密钥文件 / owner 自己的控制台。
> 原因：① 进 git = 永久泄露；② `scripts/prepush_check.py` 第 9 项（镜像 `secret-scan.yml`）
> 会扫明文凭据，命中即 pre-push 失败。
> 凡标 `(未核实)` 的，是我**没有实际读取**的，接手时请自行确认。

---

## 一、主机与登录

| 用途 | 地址 | 登录方式 | 凭据位置 |
|---|---|---|---|
| **业务机**（业务/站点/MCP/DB） | `43.160.214.151` | `ssh vibedollar`（本地 `~/.ssh/config` 别名） | 本机 `~/.ssh/` 私钥（**不入仓库**） |
| **运维机**（巡检/备份/报表） | `43.160.194.26` | `ssh vibedollar-ops` | 本机 `~/.ssh/config` 指定 `IdentityFile`（仓库 `scripts/ops/README.md` 已记路径，**不入 git 值**）；`root` 不可用，仅 `ubuntu` |
| 开发机（本会话所在） | Windows，仓库 `E:\vibedollar` | — | GitHub 走 `github.com:Big-Pi100/vibedollar.git`（SSH key 在本机） |

- **SSH 偶发超时是常态**（本会话大量出现）→ 一律重试 3–4 次、长任务后台跑（见交接记忆 §五）。
- 业务机**没有**到运维机的 ssh 通路（设计如此：业务机不该有运维脚本）；运维机通过自己的 key SSH 进业务机采集。

## 二、域名 / 边缘 / 隧道

| 项 | 位置 | 说明 |
|---|---|---|
| `vibedollar.net` | **Cloudflare** 控制台（owner 账号） | NS 在 Cloudflare；根域 A → 业务机，橙云代理+CDN |
| `mcp.vibedollar.net` | Cloudflare 隧道（`cloudflared`，业务机 systemd 服务） | 隧道凭据在业务机 `~/.cloudflared/`（**不入 git**）；本地入口 `127.0.0.1:8769` |
| IndexNow key | 站点根目录（`site/` 内 key 文件） | 由 CI 步骤 `push_indexnow.py` 使用 |
| DNS 注册商 | DNSPod（owner 账号） | 仅注册商，NS 已迁 Cloudflare |

## 三、数据库

| 项 | 位置 | 说明 |
|---|---|---|
| PostgreSQL `vibedollar` | **业务机本地** | 连接串在业务机 `/opt/vibedollar/.env`（变量名 `VIBEDOLLAR_PG_DSN` 一类，`(未核实确切名)`）；`VIBEDOLLAR_DB_MODE=postgres` |
| 应用侧访问 | `vibedollar_v2/pipeline/db.py`（兼容桥，恒 PG） | **清理/写入必须用应用角色**（`metrics._conn()`），别用 `sudo -u postgres`（会静默失败，已踩） |
| 备份 | 业务机 cron 03:00 `ops/pg_backup.sh` → 运维机 `backup.sh` 拉最新一份 dump | 运维机保留 7 天滚动 |

## 四、应用密钥（**只在 .env，不入 git**）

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

## 七、本机（开发机）依赖

| 项 | 值 |
|---|---|
| 仓库 | `E:\vibedollar`（git，分支 `main`） |
| 部署工具 | `python scripts/deploy_python.py <repo相对路径>`（LF 归一 + 清单同步 + 重启 + 双端 md5 自证） |
| 无头浏览器 | `C:\Users\Lenovo\AppData\Local\ms-playwright\chromium-1208\chrome-win64\chrome.exe`，`NODE_PATH=E:\vibedollar\social-pipeline\social-image-gen\node_modules` |
| 环境注意 | 控制台是 GBK；`~/.ssh/config` 里 `vibedollar` / `vibedollar-ops` 两个别名是本会话所有远程操作的入口 |

## 八、交接前自检（建议 owner 逐项确认）

- [ ] DeepSeek key 是否需要轮换（见第六节）
- [ ] 业务机 `/tmp` 下的临时脚本（`llm_review_rules.py`、`merge_rules_json.py`、`rules_*.sh`）是否要保留/清理
- [ ] 两份交接文档（`docs/session-handoff-20260915.md`、本文件）是否只存在私有仓库
- [ ] SSH 私钥、`~/.cloudflared/`、各 `.env` 是否都有 owner 侧备份（它们是唯一副本）
