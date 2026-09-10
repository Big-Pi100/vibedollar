# 凭据清点与 API key 轮换记录 (2026-09-11)

> 起因: 上一轮把 `scripts/live_smoke_wallets.py` 的硬编码 key 改成读环境变量、把 e2e 报告里的
> key 脱敏之后,仓库**历史**里仍留着生产 key 的明文;`scripts/qa_*.json` 等审计产物里也有
> key 形状的字符串。本文做一次完整清点,并把仍在生效的那把 key 轮换掉。
> 本文只写前缀/证据,**不写完整凭据**。

## 1. 清点结果(全仓库扫 `vibedollar_<hex>` 与 token 形状)

| # | 位置 | 内容 | 是否生效 | 处置 |
|---|---|---|---|---|
| 1 | `scripts/live_smoke_wallets.py`(20f05eb 之前)、`docs/v22-sub-anchor-e2e-test-report-20260909.md`(0a8e002 之前) | 主理人生产 key `vibedollar_944c…`(690861018@qq.com, pro) | **是(轮换前)** | 已轮换,旧值失效 |
| 2 | `scripts/qa_phase1.json`、`qa_phase2.json`、`qa_ssh.json`、`qa_ssh_raw.txt` | 4 个 QA key 明文(2026-09-05 计费 QA 产物) | 否 —— 已按前缀在 PG `api_keys` 反查,4 个都查不到(账号早已不存在),只会回 "Unknown API key" | 就地脱敏为 `vibedollar_REDACTED-20260911` |
| 3 | `docs/review-pay.md`、`docs/review-sec.md` | `TEST_TOKEN=70fb1002…`(审计文档引用的支付测试 token) | 否 —— 生产 `/opt/vibedollar-pay/.env` 的 `PAY_TEST_TOKEN` 实测**为空**(功能禁用,见 §3) | 就地脱敏为 `TEST_TOKEN=<redacted-20260911>` |
| 4 | 工作区根目录 `vibedollar.pem.LEAKED-20260807`、`vibedollar_ed25519`(私钥)、`payment/.test_token` | 历史审计点名的文件 | 否 —— 实测**均已不存在**;`.gitignore` 已覆盖(pem/私钥 37-38 行) | 本次补 `.gitignore` 规则 `payment/.test_token`、`*.test_token` |
| 5 | 其余 tracked 文件里的 32+ hex | md5 校验值、测试夹具(`payment/tests/conftest.py` 的假 `API_V3_KEY`)、Reddit 图片 URL 签名 | 否 | 不动 |

顺带核对:`docs/review-ops.md` P1-2 / `review-summary.md` P0-3 点名的"生产 `PAY_TEST_TOKEN` 非空
(¥0.01 可买任意档位)" **已经不存在**: 生产 `.env` 里该值为空 → 服务端 `_test_token_valid()`
恒 False → 订阅场景带 `amount_cents` 一律 403(自由充值 `tier=topup` 走白名单 ¥1~¥1000,不受影响)。

历史遗留的 ¥0.01 实单(国内网关 `payments.db`,只读核对):

| out_trade_no | tier | amount_cents | status | tier_applied | created_at |
|---|---|---|---|---|---|
| `VD465c0228…` | starter | 1 | SUCCESS | 1 | 2026-08-11T20:15:53 |
| `VD2f0da02…` | welcome_credit | 1 | SUCCESS | 1 | 2026-08-13T00:51:31 |
| `VD11d5927…` | welcome_credit | 1 | SUCCESS | 1 | 2026-08-13T10:15:39 |
| `VD866ef8d…` | welcome_credit | 1 | SUCCESS | 1 | 2026-08-14T09:41:09 |
| `VD2046a50…` | welcome_credit | 1 | SUCCESS | 1 | 2026-08-15T17:24:24 |

这些是过去测试金额覆盖路径产生的记录,**入口已封**(token 为空),无需再动;
对应的 `starter` 订阅也已自然到期,不做人工追溯。

## 2. API key 轮换(已执行)

对象: `690861018@qq.com`(唯一一把在仓库历史里明文出现过的**生效** key)。

- 备份(全库,postgres 身份): `/opt/vibedollar-ops/backups/pg_vibedollar_before_key_rotation_20260911_020234.dump`(355 MB)
- 回滚脚本: `/opt/vibedollar-ops/backups/ROLLBACK_key_rotation_20260911_020234.sql`(逐表 `new → old`,反向 UPDATE;与全库 dump 同目录,均 `root:root 600`,因为脚本内含新旧两把 key 的明文)
- 操作: 单事务内把 **13 张表**里该账号的 `api_key` 全部改写为新值(无外键,唯一索引只涉及 `api_key` 本身与 `(api_key, …)`,新值无既有行 → 无冲突)

| 表 | 改写行数 |
|---|---|
| api_keys | 1 |
| credit_logs | 1 |
| subscriptions | 1 |
| job_queue | 3 |
| lead_pool | 11,569 |
| product_subs | 10 |
| delivered_log | 450 |
| notification_log | 0 |
| feedback_trust | 1 |
| optimize_log | 31 |
| optimize_events | 6 |
| scoring_feedback | 1,058 |
| sub_optimize_log | 0 |
| **合计** | **13,131** |

- 重启 `mcp-server.service`(清掉进程内 5 分钟 `_RATE_TIER_CACHE`,避免旧 key 的 tier 残留)
- 验证:

| 检查 | 结果 |
|---|---|
| 新 key `vibedollar_18c…` 调 `vibe_balance` | `ok:true`, `tier:pro`, `credit_cny:0.36`, `credit_usd:0`, `settlement_currency:cny(source=wallet)`, `wallets.cny.over_price_per_1k:18.0` |
| 旧 key `vibedollar_944c…` 调 `vibe_balance` | `ok:false` — `invalid API key` |
| 各表新 key 行数 | 与改写前一致(13,131) |
| 各表旧 key 残留行数 | 全部为 0 |

新 key **只**放在主理人本机的 `.credentials/owner_api_key_20260911.txt`(工作区外,`.gitignore` 覆盖,
不进仓库、不进聊天记录);服务端临时文件已 `shred` 清理。

主理人需要在两处更新: MCP 客户端配置里的 `Authorization: Bearer …`,以及本机 shell 环境变量
`VIBE_API_KEY`(live smoke 脚本用)。忘了也能找回: 站点 account 页用邮箱验证码登录可见,
或 MCP 工具 `vibe_recover_key`。

### 2.1 第二次轮换(同日 02:37)—— 为什么又换了一次

第一次轮换后的验证查询里,我用 `select *`(含 `api_key` 原始列)查了 `credit_logs`,
新 key 的完整值因此**被原样打印进了本地会话记录/日志**。发现后立刻做了第二次轮换:

- 表级备份: `/opt/vibedollar-ops/backups/pg_key_rotation2_tables_20260911_023727.dump`(189 MB)
- 回滚脚本: `/opt/vibedollar-ops/backups/ROLLBACK_key_rotation2_20260911_023727.sql`
- 同样 13 张表单事务改写 → 重启 `mcp-server` → 第一轮那把 key 报 `invalid API key`、第二轮这把可用
- 第二轮这把 key **全程没有被打印**: 服务端生成 → `chmod 600` 落文件 → `scp` 到主理人本机
  `.credentials/`(工作区外, `.gitignore` 覆盖) → `shred -u` 删掉服务端文件;
  所有校验查询一律 `left(api_key,12)||'...'`

**纪律(写进流程)**: 任何查询 / 日志 / 文档都不得 `select` 或打印 `api_key` 原始列,
一律 `left(api_key,12)||'...'`;凭据只在"服务端生成 → 文件传输"这条路径上流动。
本地会话缓存(`~/.dsh/storages/**`)里仍留着第一轮那把 key 的字符串,但它已失效,属惰性数据。

### 2.2 SSH 管理私钥轮换(2026-09-11 02:44)

`review-sec.md` 点名 `vibedollar_ed25519`(服务器侧备注 `vibedollar-admin-20260807`)"已接触多台机器"。
先摸清影响面再动手:

- 境外机 `authorized_keys` 原有 3 把: `vibedollar-admin-20260807`(本机管理 key)、
  `vibedollar-ops-backup`、`vibedollar-ci-deploy-20260830`(CI 专用独立 keypair,本机存有
  `vibedollar_ci_deploy` 私钥,备注与授权日期都对得上)。
- `auth.log`(覆盖 2026-09-06 → 09-11)按指纹统计: `zbkjz8…`(admin) 2,835 次 / 21 个来源 IP
  (全部 112.46.x,主理人本地出口);`poHL3…`(ops-backup) 635 次 / 单一 IP 43.160.194.26;
  **CI key `dmIzZ6…` 0 次**。
- 国内机只授权了 RSA 的 `coevo_key`,与这把无关;本机 `Host github.com` 未指定 IdentityFile,
  git push 也不依赖它。

操作(逐步验证,不留"把自己锁在门外"的窗口):

1. 服务端生成新 keypair(`vibedollar-admin-20260911`),先备份 `authorized_keys`,再追加新公钥
2. 取回新私钥 → 直连验证登录成功
3. 本机原位替换: 旧私钥/公钥改名 `.bak-20260807`,新 key 占用 `vibedollar_ed25519`
   (ssh config 一行都不用改)
4. `ssh vibedollar`(别名)验证成功
5. 服务端按注释剔除旧公钥(改前改后都 `ssh-keygen -lf` 核对,4 行 → 3 行)
6. 验证: 新 key 别名登录成功、旧 key 报 `Permission denied`、CI key 仍可登录(备用通道)

留档: `~/.ssh/authorized_keys.bak_20260911_024403`(只含公钥,公开信息,不敏感);
本机旧私钥 `.bak-20260807` 已失效,确认无遗留依赖后可自行删除。

**顺带发现(需要主理人看一眼 GitHub Actions)**: 5 天 auth.log 里 CI key 一次登录都没有,
`/opt/vibedollar/site` 的文件时间也停在人工部署时刻(09-11 00:30–01:35),说明 CI 的 rsync
部署在这段时间没有真正执行(未触发,或更早的步骤就失败了)。CI 的 SSH 私钥在
`secrets.VPS_SSH_KEY`,本机读不到,`gh` 也未登录、无法更新。若之后 CI 报 `Permission denied`,
把 `~/.ssh/vibedollar_ed25519`(或 CI 专用的 `vibedollar_ci_deploy`)贴进该 secret 即可。

## 3. 刻意没动的部分

| 项 | 原因 |
|---|---|
| 冻结备份表 `api_keys_wallet_snapshot_20260911_002313`、`bak_20260910_comment_wave1`、`delivered_log_bak_20260903` 里的旧 key 字符串 | 它们是时点快照,改写会破坏"快照=当时状态"的语义;旧值已无法通过鉴权,属于惰性字符串 |
| 境外 `data/mcp_store.db.*`(2026-09-06 冻结)、国内 `payments.db` 历史订单里的旧 key | 同上,均是历史归档;国内库里的订单 key 只用于重复回调判定 |
| SSH 部署私钥 `vibedollar_ed25519` | ~~待主理人定时间窗~~ → **已于 2026-09-11 02:44 轮换,见 §2.2** |
| `VIBEDOLLAR_INTERNAL_TOKEN`、微信支付 v3 key / 商户私钥、Creem API key | 未在仓库出现,只存在于服务端 `.env`(600 权限);Creem/Welcome Credit 相关入口已在 2026-09-10 处理过 |

## 4. 防复发

- `.gitignore` 增加 `payment/.test_token`、`*.test_token`
- 新增 `.github/workflows/secret-scan.yml`: 任何 push 到 main 时 `git grep` 明文凭据形状
  (`vibedollar_<32+hex>`、`TEST_TOKEN=<hex>`、`-----BEGIN … PRIVATE KEY-----`),命中即 fail
- 规则: 任何脚本/文档需要真实 key 时,一律读环境变量或写 `vibedollar_REDACTED-<日期>`

## 5. 相关文件

- 脱敏改动: `scripts/qa_phase1.json`、`scripts/qa_phase2.json`、`scripts/qa_ssh.json`、
  `scripts/qa_ssh_raw.txt`、`docs/review-pay.md`、`docs/review-sec.md`(共 17 行)
- `.gitignore`、`.github/workflows/secret-scan.yml`
