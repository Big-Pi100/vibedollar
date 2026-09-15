> 本文由文档整理而来，覆盖到 2026-09-15。已归档的旧文档见 docs/archive/。

# 07 · 安全线（凭据 / 轮换 / 扫描规则 / 残留）

标注：【设计意图】= 文档写明的规范；【实测现状】= 文档记录的实测值；⚠️ 已被推翻 = 旧结论已被后续实测否定，附现结论。

**本文不写任何密钥值**（这是文档本身的硬规则：access-handoff-20260915.md:3）。

---

## 1. 凭据真源（在哪）

| 凭据 | 位置 | 说明 | 出处 |
|---|---|---|---|
| PostgreSQL | 业务机 /opt/vibedollar/.env，变量名 **VIBEDOLLAR_PG_DSN** | 【实测现状】5 个 systemd 单元都加载该 .env（mcp-server / v3-backend / internal_api / ops-server / vibedollar-creem；pool-phase 另计），所以它是权威来源 | access-handoff-20260915.md:35；pg-password-rotation-runbook-20260915.md:14 |
| DeepSeek（LLM） | 业务机 /opt/vibedollar/.env | 模型 deepseek-chat | access-handoff-20260915.md:45 |
| 支付（Creem） | 业务机 creem_payment 服务 + /opt/vibedollar/creem_payment/.env | 另有 internal_api(8771)、ops_server(8788) | access-handoff-20260915.md:46 |
| 微信支付 | 国内机 /opt/vibedollar-pay/.env（600） | WECHAT_MCH_ID / APP_ID / API_V3_KEY / CERT_SERIAL / PUB_KEY_ID / 证书路径 / WECHAT_NOTIFY_URL | review-ops.md:69 |
| 邮件发送/收信 | 业务机营销链 .env；运维机 .env.agent（QQ SMTP） | fetch_inbound.py（业务机 cron 每 5 分钟）；notify_leads 开关 | access-handoff-20260915.md:47 |
| API key 发放（客户侧） | 业务机 DB 表 **api_keys** | account_kind IN ('test','internal') 为测试/内部账号；客户端 key 形如 vibedollar_ + hex（secret-scan 的对象） | access-handoff-20260915.md:48 |
| SSH | 本机 ~/.ssh/ 私钥（**不入仓库**） | 开发机 ~/.ssh/config 别名 vibedollar / vibedollar-ops | access-handoff-20260915.md:15-16 |
| cloudflared 隧道 | 业务机 ~/.cloudflared/（**不入 git**） | 本地入口 127.0.0.1:8769 | access-handoff-20260915.md:27 |
| 发布专用 deploy key | 业务机 /home/ubuntu/.ssh/vibedollar_publish_ed25519（600） | 与 admin / CI 的 key 分开，权限最小化；指纹 SHA256:CwfdMORkbMwazC/RzBBu2LIzhiY7Eks25CjU19Q3yoo | content-git-source-of-truth-20260911.md:41-52 |
| GitHub Actions 仓库 Secrets | **VPS_SSH_KEY**（owner 持有） | 【实测现状】本会话未读取、未改动，标 **(未核实)** | access-handoff-20260915.md:57,63 |
| Reddit | **无凭据（红线）** | 全链路走 Arctic Shift（零凭据）+ 档案；**明确不接 Reddit API** | access-handoff-20260915.md:49 |

- 【实测现状｜P3 全机确认】全机（/etc /opt /home /root /usr/local /tmp，排除 venv/backup）有效凭据**只剩** /opt/vibedollar/.env 与 /opt/vibedollar/creem_payment/.env（handoff-20260915-rev2-delta.md:249-250）。
- 【设计意图】第三方只走 Arctic Shift（arctic-shift.photon-reddit.com）：无 key，有动态限流（429 时看 X-RateLimit-Reset）；subreddits/rules 单请求会 414/422，要按 URL 切批 + 退避（access-handoff-20260915.md:55）。
- 【实测现状】Reddit 直连（www/old/api.reddit、bot/浏览器 UA、json/HTML）在两个 egress（43.160.214.151 / 43.160.194.26）**全部 403** → 只能走 Arctic（session-handoff-20260915.md:47-48）。

---

## 2. 轮换史

### 2.1 PG 口令（2026-09-15）
| 时点 | 事实 | 出处 |
|---|---|---|
| 触发 | db.py 的兜底常量明文含生产口令，且**与线上 .env 的值逐字节相同**（只比对 md5：线上 VIBEDOLLAR_PG_DSN 行与仓库默认值行的 md5 都是 b7c422794eab60185d73ece17382a0bb；自 11de71f「P1 PG 迁移」起就在 git 历史中） | access-handoff-20260915.md:66-69 |
| 暴露面 | 仓库全树 **301 处**（grep -oE 出现次数，含 untracked）；git grep（门禁口径，只扫 tracked）改写前 **69 个文件 / 82 行**，其中**真凭据 61 个文件 / 66 行**；另外业务机 /tmp 曾 537 个文件含该形态 | handoff-20260915-rev2-delta.md:63-68 |
| 【实测现状】第一步 | db.py 明文兜底移除（提交 4b9fe3a）；缺 VIBEDOLLAR_PG_DSN 只给占位符 + 告警，**永不恢复真值** | handoff-20260915-rev2-delta.md:18-19 |
| 【实测现状｜事故】轮换后第一分钟 | vibedollar-creem（支付）password authentication failed 崩溃循环 **NRestarts=8**。根因**不是**代码兜底，而是 2026-09-06 有人加的 drop-in /etc/systemd/system/vibedollar-creem.service.d/pg.conf 把 VIBEDOLLAR_PG_DSN（含旧口令）以 Environment= 硬编码进 systemd 环境；轮换只改了 /opt/vibedollar/.env | pg-password-rotation-runbook-20260915.md:20-24 |
| 【实测现状】处置 | 删 pg.conf（备份 backup/creem_dropin_20260915_162931/pg.conf），保留 env.conf（EnvironmentFile=/opt/vibedollar/.env）→ creem 的 DSN 只剩**一个真源**；并把 deploy/vibedollar-creem.service **补入库**（原先根本没入库，提交 cc3552f）；提交 02a5ffa 把该强制前置写进轮换单 §0.1 | pg-password-rotation-runbook-20260915.md:58-60；handoff-20260915-rev2-delta.md:381 |
| 【实测现状】新口令 | 32 字符；新凭据直连 PG 验证通过；首次执行**自动回滚**成功，生产零悬空 | handoff-20260915-rev2-delta.md:18,379-380 |
| 【实测现状】P0（17:0x） | 实测 3 个 drop-in（mcp-server / v3-backend / internal_api 的 pg.conf）**以及 pool-phase.service 单元文件自身**，共 **4 处**都带轮换前的旧口令；主 .env 与 creem_payment/.env 是新值。处置=只删每条 Environment=VIBEDOLLAR_PG_DSN= 行，**保留** Environment=VIBEDOLLAR_DB_MODE=postgres（主 .env 里没有这个变量；删整份 drop-in 会让服务丢掉 PG 模式） | handoff-20260915-rev2-delta.md:39-49 |
| 【实测现状】P0 验证 | 4/4 active 且 NRestarts=0；systemctl show -p Environment 中 DSN 已消失；进程 DSN 仍为新值（现在只来自 EnvironmentFile）；PG 认证失败计数 **64 → 64**（无新增）；关键读路径 sub_catalog = 95,217 不变；备份 /opt/vibedollar/backup/p0_dropins_20260915_170132/ | handoff-20260915-rev2-delta.md:51-55 |
| 【实测现状】P1 | 仓库工作树明文 DSN **301 处 → 0**；131 个 .py py_compile 全过、123 个 .sh bash -n 全过（在业务机上验，本地无可用 bash） | handoff-20260915-rev2-delta.md:63,78-79 |
| 【实测现状】P2 | 扫描规则 3 → **4 组**（见 §3） | handoff-20260915-rev2-delta.md:85-96 |
| 【实测现状】P3 | /tmp 清前 2,128 顶层文件 / 含连接串 554 / 37 MB → 清后 **2 个**（stargate.lock + sgdaemon.log）/ **0** / 176 KB | handoff-20260915-rev2-delta.md:233-242 |
| 【设计意图】明确不做 | **不重写 git 历史**（filter-repo 风险大于收益；靠轮换作废即可）—— 代价：历史里的旧口令字符串仍在，但已无效；如未来要开源仓库，必须重写 | pg-password-rotation-runbook-20260915.md:155-158 |

【设计意图】口径：python 用 os.environ["VIBEDOLLAR_PG_DSN"]（缺则报错，不兜底）；shell 用
${VIBEDOLLAR_PG_DSN:?}；测试库走 VIBEDOLLAR_TEST_DSN，未给时由主 DSN 换库名推导（handoff-20260915-rev2-delta.md:69-70）。

### 2.2 API key 轮换（2026-09-11，同日两次）
- 对象：690861018@qq.com —— **唯一一把在仓库历史里明文出现过的生效 key**（security-api-key-rotation-20260911.md:37）。
- 【实测现状】第一次（约 02:0x）：单事务内把 **13 张表** 里该账号的 api_key 全部改写为新值，**合计 13,131 行**：api_keys 1 / credit_logs 1 / subscriptions 1 / job_queue 3 / lead_pool 11,569 / product_subs 10 / delivered_log 450 / notification_log 0 / feedback_trust 1 / optimize_log 31 / optimize_events 6 / scoring_feedback 1,058 / sub_optimize_log 0（security-api-key-rotation-20260911.md:41-58）。
- 【实测现状】全库备份 /opt/vibedollar-ops/backups/pg_vibedollar_before_key_rotation_20260911_020234.dump（355 MB）+ 回滚脚本 ROLLBACK_key_rotation_20260911_020234.sql（逐表 new → old 反向 UPDATE；含新旧两把 key 明文，故 root:root 600）（security-api-key-rotation-20260911.md:39-40）。
- 【实测现状】重启 mcp-server.service（清掉进程内 5 分钟 _RATE_TIER_CACHE）（security-api-key-rotation-20260911.md:60）。
- 【实测现状】验证：新 key 调 vibe_balance → ok:true / tier:pro；旧 key → ok:false invalid API key；各表新 key 行数与改写前一致；旧 key 残留行数全部为 0（security-api-key-rotation-20260911.md:63-68）。
- 【实测现状｜事故】第一次轮换后的验证查询里用 select *（含 api_key 原始列）查 credit_logs，新 key 完整值被打印进本地会话记录/日志 → 立刻做第二次轮换（02:37），第二次全程未打印（服务端生成 → chmod 600 落文件 → scp 到主理人本机 .credentials/ → shred -u 删服务端文件）（security-api-key-rotation-20260911.md:77-91）。
- 【设计意图｜纪律】任何查询/日志/文档都不得 select 或打印 api_key 原始列，一律 left(api_key,12)||'...'；凭据只在「服务端生成 → 文件传输」这条路径上流动（security-api-key-rotation-20260911.md:89-90）。
- 【实测现状】新 key 只放在主理人本机 .credentials/owner_api_key_20260911.txt（工作区外，.gitignore 覆盖）；服务端临时文件已 shred 清理（security-api-key-rotation-20260911.md:70-71）。
- 【实测现状】本地会话缓存（~/.dsh/storages/**）里仍留着第一轮那把 key 的字符串，但它已失效，属惰性数据（security-api-key-rotation-20260911.md:91）。

### 2.3 SSH 管理私钥轮换（2026-09-11 02:44）
- 起因：review-sec.md 点名 vibedollar_ed25519（服务器侧备注 vibedollar-admin-20260807）「已接触多台机器」（security-api-key-rotation-20260911.md:95）。
- 【实测现状】影响面先摸清：境外机 authorized_keys 原有 3 把 —— vibedollar-admin-20260807（本机管理 key）、vibedollar-ops-backup、vibedollar-ci-deploy-20260830（CI 专用独立 keypair，本机存有 vibedollar_ci_deploy 私钥，备注与授权日期都对得上）（security-api-key-rotation-20260911.md:98-100）。
- 【实测现状】auth.log（覆盖 2026-09-06 → 09-11）按指纹统计：zbkjz8…（admin）**2,835 次 / 21 个来源 IP**（全部 112.46.x，主理人本地出口）；poHL3…（ops-backup）**635 次 / 单一 IP 43.160.194.26**；**CI key dmIzZ6… 0 次**（security-api-key-rotation-20260911.md:101-103）。
- 【设计意图】操作不留「把自己锁在门外」的窗口：服务端生成新 keypair（vibedollar-admin-20260911）→ 先备份 authorized_keys 再追加新公钥 → 取回新私钥直连验证 → 本机原位替换（旧私钥/公钥改名 .bak-20260807，新 key 占用 vibedollar_ed25519，ssh config 一行都不用改）→ ssh 别名验证 → 服务端按注释剔除旧公钥（改前改后都 ssh-keygen -lf 核对，4 行 → 3 行）→ 验证新 key 可登录、旧 key Permission denied、CI key 仍可登录（备用通道）（security-api-key-rotation-20260911.md:107-115）。
- 【实测现状】留档 ~/.ssh/authorized_keys.bak_20260911_024403（只含公钥，公开信息，不敏感）（security-api-key-rotation-20260911.md:117）。
- 【实测现状｜顺带发现】5 天 auth.log 里 CI key 一次登录都没有，/opt/vibedollar/site 的文件时间也停在人工部署时刻（09-11 00:30–01:35）→ CI 的 rsync 部署在这段时间没有真正执行（未触发，或更早的步骤就失败了）（security-api-key-rotation-20260911.md:120-124）。

### 2.4 其他凭据的轮换/未轮换
- 【实测现状｜未做】DeepSeek key：本会话脚本把它读出来用，**只打印了前缀 sk-5b1…（35 字符）**，完整值未出现在对话或日志；但前缀 + 长度已出现在会话记录，且 _tools/llm_review_rules.py 在业务机 /tmp 有副本（含读 .env 逻辑，不含值）。→ 建议：若这份会话记录会外传，请轮换 DeepSeek key（access-handoff-20260915.md:61-62,91）。文档未覆盖其是否已轮换。
- 【实测现状｜未核实】GitHub Actions VPS_SSH_KEY：本会话未读取、未改动 (未核实)；如怀疑泄露请轮换（access-handoff-20260915.md:63）。
- 【实测现状｜刻意不动】冻结备份表 api_keys_wallet_snapshot_20260911_002313、bak_20260910_comment_wave1、delivered_log_bak_20260903 里的旧 key 字符串；境外 data/mcp_store.db.*（2026-09-06 冻结）、国内 payments.db 历史订单里的旧 key —— 它们是时点快照，改写会破坏「快照=当时状态」的语义，旧值已无法通过鉴权，属惰性字符串（security-api-key-rotation-20260911.md:130-131）。
- 【实测现状】VIBEDOLLAR_INTERNAL_TOKEN、微信支付 v3 key / 商户私钥、Creem API key：**未在仓库出现**，只存在于服务端 .env（600 权限）；Creem/Welcome Credit 相关入口已在 2026-09-10 处理过（security-api-key-rotation-20260911.md:133）。
- 【设计意图】轮换后要改的地方：业务机 /opt/vibedollar/.env（LLM/支付/邮件）→ 重启对应服务（mcp-server / v3-backend / internal_api / vibedollar-creem）；运维机 .env.agent → 巡检 cron 自动生效；GitHub 仓库 Secrets → CI 下次跑生效（access-handoff-20260915.md:65）。
- 【设计意图】轮换后验收（可证伪）：服务 7/7 active；ops_check rc=0 且 §13 漂移 0；全树复扫 DSN 形态 0、sk- 0；prepush --fast 全绿；deploy_python.py 自证仍通过；**旧口令已失效：用旧 DSN 连一次应失败**（pg-password-rotation-runbook-20260915.md:146-153）。

---

## 3. 扫描规则（4 组）

【实测现状】scripts/prepush_check.py 第 9 项 + .github/workflows/secret-scan.yml 同步扩为 4 组（handoff-20260915-rev2-delta.md:87-96）：

1. tokens / 私钥（既存三条正则）：vibedollar_ + 32 位以上小写 hex、TEST_TOKEN= 若干 hex、BEGIN … PRIVATE KEY（access-handoff-20260915.md:74-76；security-api-key-rotation-20260911.md:138-139）。
2. **DSN 内嵌凭据**：形如 scheme + "://" + user + ":" + **不少于 6 字符的口令** + "@"（handoff-20260915-rev2-delta.md:89）。
3. **模型 key**：sk- 后接 20 个以上 [A-Za-z0-9_-]（handoff-20260915-rev2-delta.md:90）。
4. **docs/ 里连「连接串形态」的样例都不许写**（占位/脱敏也不行；只扫 docs/）（handoff-20260915-rev2-delta.md:91）。

- 【设计意图】不再自命中的做法：规则里的 scheme 写成字符类 postgre[a-z]*://，而不是连写 —— 规则定义处因此不会命中自己；文档/脚本里凡需要提到形态，一律写占位或用变量拼（SCHEME='postgre'; SCHEME="${SCHEME}sql"）（handoff-20260915-rev2-delta.md:93-95；pg-password-rotation-runbook-20260915.md:37,82）。
- 【设计意图】**没有使用任何 allowlist**（按 owner 定调：allowlist 会随文档增长而腐化）（handoff-20260915-rev2-delta.md:96）。
- 【实测现状】prepush_check.py 共 11 项（2026-09-15 时点）：1 工作流 YAML 可解析 / 2 deploy.yml 引用的脚本都存在 / 3 资产版本号 ?v= 与内容一致 / 4 CSP 不变式 / 5 首页完整性断言 / 6 UI 约定 10 条 / 7 部署脚本 py_compile / 8 站点生成后内容不变 / 9 无明文凭据 / 10 systemd+cron 脚本清单与仓库一致 / 11 接力看守两份副本一致（scripts/prepush_check.py:8-19）。
- 【实测现状】.gitignore 增加 payment/.test_token、*.test_token（另有 pem/私钥 37-38 行）（security-api-key-rotation-20260911.md:15,137）。
- 【实测现状】secret-scan.yml 是**任何 push 到 main 时** git grep 明文凭据形状，命中即 fail（security-api-key-rotation-20260911.md:138-139）；deploy.yml 有路径过滤，多数提交不会触发部署，所以本地镜像也必须覆盖 secret-scan（app-ui-ux-refactor-plan-20260912.md:464-467）。

---

## 4. 残留清单

| 项 | 现状 | 出处 |
|---|---|---|
| git 历史里的旧 PG 口令字符串 | 仍在（db.py:19 自 11de71f 起），**已轮换作废**；明确不做 filter-repo | pg-password-rotation-runbook-20260915.md:155-158；handoff-20260915-rev2-delta.md:26 |
| 业务机 /tmp 残留 | 2026-09-15 P3 已清（顶层文件 2,128 → 2；含连接串 554 → 0） | handoff-20260915-rev2-delta.md:237-242 |
| /tmp/*.new | 【实测现状｜已修】deploy_python.py 每次部署都会留下 /tmp/<basename>.new（上传中转文件，内容与仓库文件相同，会自己长回来）；P4-3 已在两条上传路径末尾加 rm -f | handoff-20260915-rev2-delta.md:171-172,252-256 |
| 未纳管的 _tools/ 会话残留 | 【实测现状】untracked 的 _tools/ 会话残留**没有删除**（不替别人删工作）；若要清，建议整目录归档而非逐个删 | handoff-20260915-rev2-delta.md:82-83 |
| 冻结备份表/历史归档里的旧 key | 刻意不动（见 §2.4） | security-api-key-rotation-20260911.md:130-131 |
| 本地会话缓存里第一轮那把 API key | 仍在 ~/.dsh/storages/**，已失效，属惰性数据 | security-api-key-rotation-20260911.md:91 |
| journalctl 里含完整 api_key 的日志 | 【实测现状】仍有 2 条：一条是 09-05 别人用 sudo psql … WHERE api_key='…'（真实客户 starter 账号），一条是 09-11 排查旧 key 的 sudo grep。两者都属**根权限可见**，而根权限本就能直读 DB（那里 key 就是明文）→ **不构成额外暴露**；可选 journalctl --vacuum-time=2d 清掉 | review-status-20260911.md:55 |
| README.md / scripts/deploy.md 里的密钥位置描述 | 【实测现状】仍未清理（低危）：README.md 2 处（vibedollar_ed25519、VPS_SSH_KEY）、scripts/deploy.md 1 处（.env/ANYSEARCH_API_KEY）；主仓库私有 → 可选清理 | review-status-20260911.md:38 |
| SSH 私钥 / ~/.cloudflared/ / 各 .env 的备份 | 【设计意图】它们是**唯一副本**；交接自检清单要求确认 owner 侧都有备份 —— 【实测现状】文档把它列为待 owner 确认项，未记录结果 | access-handoff-20260915.md:98 |
| DeepSeek key | 文档未覆盖是否已轮换 | access-handoff-20260915.md:61-62,91 |
| VPS_SSH_KEY | 文档标 (未核实) | access-handoff-20260915.md:63 |

---

## 5. ⚠️ 已被推翻的旧结论（安全线部分）

| 旧结论（出处） | 现结论（出处） |
|---|---|
| review-ops P1-1「VIBEDOLLAR_INTERNAL_TOKEN 三处 md5 各不相同（境外 mcp 56874efb… / creem bd8000ed… / 国内 pay bf4f49ab…）→ 支付入账链路将 401 失败，属『下一次支付即爆』的定时炸弹」 | ⚠️ **已解决**：2026-09-11 真金 ¥1 充值从国内网关 → 回调 → 境外 internal_api 入账**全程成功**（topup_applied credit_cny=1.0）；token 已非 review 时取值（review-status-20260911.md:48；review-ops.md:95-99） |
| review-ops P1-2「PAY_TEST_TOKEN 生产非空（长度 32）+ 存在 ¥0.01 starter 真实订单 → token 泄露则任意人可 1 分钱订阅」 | ⚠️ **已解决**：生产 .env 里该值实测**为空** → 服务端 _test_token_valid() 恒 False → 订阅场景带 amount_cents 一律 403（自由充值 tier=topup 走白名单 ¥1~¥1000，不受影响）；入口已封。历史 5 笔 ¥0.01 实单（VD465c0228…/VD2f0da02…/VD11d5927…/VD866ef8d…/VD2046a50…）不做人工追溯（review-status-20260911.md:49；security-api-key-rotation-20260911.md:18-33） |
| review-ops P1-3「usage_log 超额扣费双重记账（生产已实证：mr.bigpi100 同秒两条 1.5）」 | ⚠️ **已解决 / 不可复现**：现行为计费 v2「每批只写 1 行 usage_log + 1 行 credit_logs」，超量 E2E 三场景 33 条断言一致（review-status-20260911.md:50）；**2026-09-15 查库复核**：全库 890 行仅 2 组旧指纹且都在 **08-15/16**、两组 cost 合计 0（金额未虚增），**2026-09 起 0 组** —— 权威口径见 `docs/core/02-data-model.md` §3.6 |
| 「值只在服务器 .env / ssh / cloudflared（即『不入 git』对一切凭据成立）」 | ⚠️ **PG 口令曾在仓库**：db.py:19 的默认 DSN 兜底值，与线上 .env 逐字节相同（md5 b7c42279…）；已于 4b9fe3a 移除，但 **git 历史仍在**。**本文件那类「不入 git」的表述对 DB 不成立**这一点要知悉（handoff-20260915-rev2-delta.md:26；access-handoff-20260915.md:66-73） |
| 「secret-scan 通过 = 无明文凭据」（本次全程 9/9 通过） | ⚠️ **错**：当时只有 3 条正则（vibedollar_ + hex / TEST_TOKEN= / BEGIN … PRIVATE KEY），**不覆盖 DSN、也不覆盖 sk-**；9/9 只代表没命中那三条正则（「靠扫描器背书」的陷阱）。P2 已补到 4 组（handoff-20260915-rev2-delta.md:27,85-96；access-handoff-20260915.md:74-77） |
| access-handoff-20260915.md「VIBEDOLLAR_DB_MODE 并不存在 —— 2026-09-06 大清理已移除双后端，db.py 恒 PG」 | ⚠️ **半对半错**：2026-09-06 大清理只让**主 DB 抽象**（vibedollar_v2/pipeline/db.py）恒 PG；该变量**仍被 3 个生产路径读取**（internal_api.py:214/416、creem_payment/subscriptions_store.py:29,53、scripts/reconcile_creem.py:51），充当「PG / 否则**静默回落 SQLite**」的闸门。变量一旦缺失，它们会静默写回 SQLite —— 正是当年「充值/置 tier 写进了另一张库」的架构脱节事故（handoff-20260915-rev2-delta.md:29-31；pg-password-rotation-runbook-20260915.md:44-57） |
| 轮换单原写「VIBEDOLLAR_DB_MODE 2026-09-06 已移除，应一并清理」 | ⚠️ **这句是错的；照做会打坏支付**。现结论：**保留，不要清**；要真正退役，需先把这 3 处的 PG 分支写死并跑通相关测试，那是独立的一次重构（pg-password-rotation-runbook-20260915.md:44-57） |
| review-sec P0-3「主仓库若公开则全量泄漏」 | ⚠️ **不适用（私有）**：未认证 API 404 = 私有；残留提示——若将来转公开，需先处理 deploy.yml 里的 VPS IP、README 里的密钥文件名（review-status-20260911.md:29） |
| review-sec P0-1「公开仓库历史残留 keyievolution.fun」 | ⚠️ **已解决**：vibedollar-skill 确为公开仓库（未认证 API 200、匿名 ls-remote 成功），但 **64 个提交的全部历史**里 keyievolution / 两个 VPS IP / vibedollar_ + 32hex / 微信商户号 / 私钥标记 **0 命中**；当前树亦无 api_key= 进 URL 的用法（review-status-20260911.md:27） |
| review-sec P0-2「磁盘留存真实密钥文件」 | ⚠️ **已解决**：vibedollar.pem.LEAKED-*、vibedollar_ed25519、payment/.test_token 均已不存在；.gitignore 覆盖；SSH 私钥 2026-09-11 已轮换（review-status-20260911.md:28） |
| 「站点缺 HSTS / CSP / 反 clickjacking（review-sec P3）」 | ⚠️ **已解决**：见 §6（origin 下发 HSTS + CSP 无 unsafe-inline）（security-headers-hsts-csp-20260911.md:10-38） |
| 「源站只回 X-Content-Type-Options 与 Referrer-Policy」 | ⚠️ 同上，已扩为 5 类响应头（security-headers-hsts-csp-20260911.md:20-38） |
| 「nginx 无 HSTS，建议在 Cloudflare 侧开」 | ⚠️ 部分推进：HSTS 由 **origin 下发** + Cloudflare Always Use HTTPS 已开（2026-09-11 主理人操作）；CF 侧 HSTS 仍为**可选**加固（security-headers-hsts-csp-20260911.md:113-121；nginx-redirect-https-fix-20260911.md:65-66） |
| 「301 的 Location 用 http:// 是 Cloudflare 配置问题」 | ⚠️ 真因在源站：境外 nginx **只监听 80**，TLS 由 CF 终结后回源是 http，nginx 生成绝对 Location 时用本次请求 scheme → 返回 http://；修法是 server 块加 absolute_redirect off（nginx-redirect-https-fix-20260911.md:8-19） |

---

## 6. Web 安全线（现状）

### 6.1 响应头
【实测现状】单一真源片段 site/deploy/vibedollar-security-headers.conf，部署到 /etc/nginx/snippets/vibedollar-security-headers.conf，并在 vibedollar.nginx.conf 里 **include 5 次**（server 级 1 次 + 4 个自写 add_header 的 location 各 1 次）（security-headers-hsts-csp-20260911.md:10-16）。
【设计意图】为什么必须 include 这么多次：nginx 的 add_header **不跨层级继承** —— 只要某个 location 自己写了 add_header（本站 4 个 location 都写了 Cache-Control），上层 server 级的 add_header 就全部失效（security-headers-hsts-csp-20260911.md:14-16）。

| 头 | 值 | 出处 |
|---|---|---|
| Strict-Transport-Security | max-age=15552000（180 天，**不含** includeSubDomains / preload） | security-headers-hsts-csp-20260911.md:22 |
| X-Frame-Options | SAMEORIGIN | security-headers-hsts-csp-20260911.md:23 |
| Content-Security-Policy | 见 §6.2 | security-headers-hsts-csp-20260911.md:24 |
| X-Content-Type-Options | nosniff（原有） | security-headers-hsts-csp-20260911.md:25 |
| Referrer-Policy | no-referrer（原有） | security-headers-hsts-csp-20260911.md:26 |

【实测现状】全部头带 always（含 4xx/5xx）（security-headers-hsts-csp-20260911.md:18）。
【设计意图】未加 includeSubDomains / preload 的理由：mcp.vibedollar.net、支付相关子域独立演进，避免一次误配置把它们永久锁死（security-headers-hsts-csp-20260911.md:122-123）。

### 6.2 CSP
【实测现状】第二轮（2026-09-11 02:59 起生效）最终策略（security-headers-hsts-csp-20260911.md:30-38）：
default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; script-src 'self' https://static.cloudflareinsights.com（**无 'unsafe-inline'**）; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self' https://mcp.vibedollar.net https:; frame-src 'none'; worker-src 'none'; manifest-src 'self'; upgrade-insecure-requests

- 【实测现状】审计脚本 scripts/csp_audit.py（可复跑）扫全部 15 个 html：外部静态资源 无；form 0 个；eval/new Function/new Worker 无；内联 script 28 个可执行 + 22 个 ld+json 数据块；内联事件属性 2 个（pricing.html）；style 8 个 / style= 62 处；iframe / 外部图片 无（security-headers-hsts-csp-20260911.md:44-53）。
- 【实测现状】第二轮把 28 个可执行内联块 → **18 个外部 JS 文件**（site/js/：theme-boot.js、i18n-<页面>.js、pricing-inline1.js、app-inline1.js、upgrade-success-inline1.js）；22 个 ld+json 数据块**保留内联**（不执行、不受 script-src 管辖，外置反而破坏 SEO）（security-headers-hsts-csp-20260911.md:56-72）。
- 【实测现状｜静态审计发现不了的坑】第一轮策略下**每个页面都有一条 CSP 违规**：Cloudflare 往 HTML 响应里注入 RUM beacon（static.cloudflareinsights.com/beacon.min.js/…），被 script-src 'self' 拦掉 → CF Web Analytics 数据全丢。修法：script-src 放行该域名（connect-src 已有 https:，beacon 上报不受影响）。用 scripts/site-verify/csp_browser_check.js（无头 Chrome + CDP，依赖 npm i ws）对 8 个页面双跑，违规 **1 → 0**，JS 异常 0 → 0（security-headers-hsts-csp-20260911.md:74-91）。
- 【实测现状｜已知局限】style-src 仍带 'unsafe-inline'（8 个 <style> + 62 个 style= 属性）—— 样式注入危害远低于脚本（不能直接执行代码，但可做 UI 伪装/数据外泄），要收紧属独立任务（security-headers-hsts-csp-20260911.md:109-110）。
- 【实测现状｜产品取舍】connect-src 放行 https:，因为 App 工作台允许用户填自定义 LLM Base URL（app.html#engCustomUrl）；收紧成白名单会让该功能静默失效（security-headers-hsts-csp-20260911.md:53,111-112）。
- 【实测现状】HSTS 生效条件：TLS 由 Cloudflare 终结，源站只监听 80；浏览器看到的是 origin 的响应头（CF 透传）。实测开 Always Use HTTPS 后 http://vibedollar.net/ → 301 到 https（1 跳，路径保留），直接请求源站（80 端口 + Host 头）返回 200 而非重定向 → **不会出现 CF 提示的 ERR_TOO_MANY_REDIRECTS**（security-headers-hsts-csp-20260911.md:113-119）。
- 【实测现状】回滚备份（security-headers-hsts-csp-20260911.md:95-99）：第一轮 vhost /opt/vibedollar-ops/backups/vibedollar.nginx.bak_20260911_020040；第二轮 CSP 片段 …vibedollar-security-headers.conf.bak_20260911_025922；站点文件 …site.bak_20260911_025516.tar.gz。

### 6.3 CI 侧的 CSP 不变式
【设计意图】deploy.yml 新增一步 CSP 不变式：python scripts/csp_audit.py（该脚本按**退出码**判定 —— 可执行内联 <script> > 0 就返回 1），今后任何页面手写内联脚本都会在 CI 被拦下（ci-blog-generator-fix-20260911.md:33-34）。

### 6.4 SSH 加固
【实测现状】2026-09-11 两台机器：禁密码登录 + 禁 root 直登；验证：密钥登录正常、密码登录 Permission denied (publickey)、root 直登被拒（review-status-20260911.md:17）。
【实测现状｜坑】sshd_config 是**首次出现的值生效**；cloud-init 写的 50-cloud-init.conf 里有 PasswordAuthentication yes，所以最初放在 99- 的 drop-in 被压过 → 改名 10-vibedollar-hardening.conf 排到它前面才生效（review-status-20260911.md:19-21）。
【实测现状】剩余可选：fail2ban / ufw 限源（现在密码通道已关，爆破收益为零）（review-status-20260911.md:59）。
【实测现状】公网暴露面：服务均只监听 127.0.0.1；公网仅 22/80/443（review-ops.md:37,81）。

---

## 7. 仍未修 / 低危残留（review-status-20260911.md 口径）

| 项 | 现状 | 出处 |
|---|---|---|
| P1-3 邮箱枚举 | 仍未修（低危）：mcp_server.py:537 仍返回 already registered；改中性响应会牺牲注册 UX → 待 owner 决定 | review-status-20260911.md:32 |
| P2-1 验证码明文存储 | 仍未修（建议不做）：verification_codes.code 仍明文；TTL 10 分钟、且 DB 本就按设计存明文 API key（BYOK） | review-status-20260911.md:34 |
| P2-2 API key 明文存储 + vibe_balance 回传 key | 部分解决：vibe_balance 已不回传 key；明文存储属 BYOK 设计取舍，保持 | review-status-20260911.md:35 |
| P2-3 限速为内存态 | 设计取舍：单 worker 部署；扩容前迁 Redis（systemd --workers 1 现已锁死语义） | review-status-20260911.md:36 |
| P2-4 key 明文邮件（找回通道） | 设计取舍：找回是唯一通道；可选改一次性短时链接 | review-status-20260911.md:37 |
| P2-7 MCP 未启用 Host/Origin 校验 | 仍未开：mcp_server.py 只配 CORS 白名单，未开 FastMCP host_origin_protection；纵深防御缺口（低危） | review-status-20260911.md:40 |
| P2-8 微信订单轮询无鉴权 | 设计取舍：VD + 20 位 hex（128-bit 熵）不可枚举；仅回状态/tier | review-status-20260911.md:41 |
| P3 验证码 6 位 | 可接受：per-email 限速 + 5 次失败锁 15 分钟 | review-status-20260911.md:42 |
| P2-9 credit_logs 审计缺口 | 仍未回填：13 个 pre-v1.3 key 的 $1 初始额度无流水，余额无法从流水对账（低优先，需确认口径） | review-status-20260911.md:56 |
| P2-11 邮件 From 两端不一致 | 维持现状：境外 MAIL_FROM=vibedollar（实际由国内代理决定）vs 国内 SMTP_USER=mr.bigpi100@qq.com；功能正常 | review-status-20260911.md:58 |
| P1-6 / P1-4 / P1-5（支付） | 已解决：GET /creem/checkout 明文 key 已下线（405）；add_credit 有 MAX_CREDIT_AMOUNT_USD=200 / CNY=1000；set_tier 文档明确「只升不降」 | review-status-20260911.md:71-73 |
| P1-3（支付）残留 | internal_api.set_tier 的 period_end 仍是本地 now + 1 个月，不采用 Creem 报文里的 current_period_end（事件表已存该字段）；若将来上架年付或按比例周期需改 | review-status-20260911.md:70 |
| P2-1/2/3（支付） | **未复核**：回调时间戳新鲜度、Wechatpay-Serial 校验、轮询未核对金额 —— 三条都是纵深防御项 | review-status-20260911.md:74 |

---

## 8. 文档未覆盖

- 文档未覆盖：DeepSeek key 是否已轮换（只写「建议轮换 / 若会话记录外传请轮换」）。
- 文档未覆盖：VPS_SSH_KEY 的实际值、是否泄露、是否轮换（标 (未核实)）。
- 文档未覆盖：owner 侧对 SSH 私钥 / ~/.cloudflared/ / 各 .env 的备份是否已完成（只列为交接自检项）。
- 文档未覆盖：Cloudflare 侧 HSTS 是否最终开启（文档只写「可选加固」与配置路径）。
- 文档未覆盖：国内机（111.230.197.4）sshd 加固的逐项证据（review-status 只写「两台机器」结论）。
- 文档未覆盖：Creem webhook secret / 微信 API v3 key 的轮换周期与下次轮换计划。
