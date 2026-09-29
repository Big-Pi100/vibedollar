> 本文由文档整理而来，覆盖到 2026-09-15。已归档的旧文档见 docs/archive/。

# 06 · 运维 Runbook（机器 / 服务 / 部署 / 巡检）

标注：【设计意图】= 文档写明的规范或设计；【实测现状】= 文档记录的实测值；⚠️ 已被推翻 = 旧结论已被后续实测否定，附现结论。出处一律 文件:行号 或 文件 §节。

---

## 1. 机器角色

【实测现状】文档实际记录了 **4 台**机器（不止「三台机器」）：境外业务机、境外运维机、国内支付/邮件机、开发机。

| 机器 | 地址 | 登录 | 家目录 | 职责 | 出处 |
|---|---|---|---|---|---|
| 业务机（生产执行机） | 43.160.214.151 | ssh vibedollar（本机 ~/.ssh/config 别名） | /opt/vibedollar/ | 业务 + 站点 + MCP + PG | access-handoff-20260915.md:15 |
| 运维机（巡检/备份/报表） | 43.160.194.26（腾讯云新加坡） | ssh vibedollar-ops；IdentityFile E:\WorkBuddy\2026-07-20-14-46-37\sg_key.pem；**root 不可用，仅 ubuntu** | /opt/vibedollar-ops/ | 巡检 + 备份 + 报表 | access-handoff-20260915.md:16；scripts/ops/README.md:74 |
| 国内支付/邮件机 | 111.230.197.4（ubuntu） | **人肉登录**：`ssh -i ~/.ssh/coevo_key ubuntu@111.230.197.4`（开发机 `C:\Users\Lenovo\.ssh\coevo_key`，**RSA**；本机 `~/.ssh/config` **没有**这台机的别名，必须带 `-i`）· **自动化（巡检链）**：运维机上 `~/.ssh/domestic_ops`（私钥不出运维机）| /opt/vibedollar-pay/ | 微信支付网关 + 邮件代理 | review-ops.md:7；§1.4；starter-reprice-runbook-20260910.md:222 |
| 开发机 | Windows，仓库 E:\vibedollar（git，分支 main） | — | — | 开发 + 部署发起 | access-handoff-20260915.md:84-87 |

- 【实测现状】业务机**没有**到运维机的 ssh 通路（设计如此：业务机不该有运维脚本）；业务机 ~/.ssh/ 只有发布用 key vibedollar_publish_ed25519，无 config，known_hosts 里也没有运维机（scripts/ops/README.md:75；access-handoff-20260915.md:20）。
- 【实测现状】SSH 偶发超时是常态 → 一律重试 3–4 次、长任务后台跑（access-handoff-20260915.md:19）。
- 【实测现状】控制台是 GBK；~/.ssh/config 里 vibedollar 与 vibedollar-ops 两个别名是本会话所有远程操作的入口（access-handoff-20260915.md:87）。

### 1.1 业务机目录与谁住在这里

| 路径 | 内容 | 出处 |
|---|---|---|
| /opt/vibedollar/ops/ops_check.py | 巡检**采集端**（运维机 SSH 进来执行；要读本地 PG / systemctl）——必须留在业务机，且**只有这一份** | scripts/ops/README.md:14 |
| /opt/vibedollar/ops/mkt_check.py | 营销巡检器 10 项，业务机 cron 每小时 | scripts/ops/README.md:15 |
| /opt/vibedollar/ops/pg_backup.sh | 业务机 cron 03:00 本地库备份 | scripts/ops/README.md:16 |
| /opt/vibedollar/scripts/ops/fetch_inbound.py | 邮件 inbound 抓取，cron 每 5 分钟 | scripts/ops/README.md:17 |
| /opt/vibedollar/scripts/ops/export_runlog.py | 运维机 backup.sh **ssh 到业务机本地执行**（导出 run_log 25h） | scripts/ops/README.md:18 |
| /opt/vibedollar/site | 线上站点目录，CI rsync 而来，**不是 git 工作区** | content-git-source-of-truth-20260911.md:10-11 |
| /opt/vibedollar/data/backups | 业务机本地 PG dump，7 天轮转 | scripts/ops/README.md:16；pg-ops28-backup-20260826.md:44 |
| ~/.cloudflared/ | cloudflared 隧道凭据（**不入 git**） | access-handoff-20260915.md:27 |
| ~/.ssh/vibedollar_publish_ed25519 | 发布专用 deploy key（与 admin/CI key 分开，权限最小化） | content-git-source-of-truth-20260911.md:41-43 |

【设计意图】业务机 scripts/ops/ 下**只放** fetch_inbound.py + export_runlog.py；不要再放 inspect.py / agent/ / backup.sh / rotate.sh（scripts/ops/README.md:30-33）。

### 1.2 ⚠️ /opt/vibedollar-ops/ 在两台机器上不是一回事

【实测现状】同名目录，职责不同；曾打算 rm -rf（以为整棵都是漂移），被 root 权限挡下（scripts/ops/README.md:103-117）。

| 机器 | 子目录 | 是什么 | 能不能动 |
|---|---|---|---|
| 业务机 | backups/ | 部署备份（deploy_site.sh 的 BACKUP_DIR，site.bak_*.tar.gz 等，554 MB / 38 个） | ❌ 保留（回滚能力） |
| 业务机 | git/ | content_publisher.py 的发布仓库检出（VIBE_PUBLISH_REPO 默认 /opt/vibedollar-ops/git/vibedollar） | ❌ 保留 |
| 业务机 | reports/ | 有人在业务机跑过巡检渲染留下的报告（漂移） | ✅ 可清 |
| 运维机 | scripts/ agent/ | 巡检 + 备份脚本与 agent（本目录归属表主体） | ✅ 它们的家 |
| 运维机 | backup/ | 从业务机拉回的备份（8.8 GB / 8 份每日快照，配额 7 天） | ❌ 保留 |
| 运维机 | reports/ | 巡检报告本地存档（留存 90 天） | 按留存策略清理 |

出处：scripts/ops/README.md:109-114。

### 1.3 运维机实况

【实测现状】目录与 crontab（scripts/ops/README.md:80-90）：

    /opt/vibedollar-ops/
    ├── scripts/    inspect.py（巡检入口）· ops_check.py（本地参考副本，实际采集跑业务机那份）· backup.sh · rotate.sh
    ├── agent/      runner.mjs（cron 入口）· stream-deepseek.mjs · AGENTS.md · SOUL.md
    ├── reports/    巡检报告本地存档
    └── .env.agent  SMTP / 路径等环境

    crontab（ubuntu）:
      5 * * * *   cd /opt/vibedollar-ops && . ./.env.agent && node agent/runner.mjs inspect
      10 * * * *  … runner.mjs backup-logs
      15 3 * * *  … runner.mjs backup-data && runner.mjs rotate

【设计意图】链路 = cron → agent/runner.mjs inspect（LLM agent 壳）→ 工具调用 python3 /opt/vibedollar-ops/scripts/inspect.py --quiet → SSH 业务机 python3 /opt/vibedollar/ops/ops_check.py（JSON）→ 渲染报告 → QQ SMTP 邮件 + reports/ 存档（scripts/ops/README.md:92-94）。

【设计意图】运维机部署走 bash deploy_to_ops.sh（一条命令：备份 + 校验 + 渲染冒烟；DRY=1 预演），**不经 CI**（scripts/ops/README.md:25-29,36-39）。

### 1.4 国内支付/邮件机

- 【实测现状】vibedollar-pay(8100) / mailproxy(8200) / nginx / payment/payments.db；.env 权限 600，含 WECHAT_MCH_ID / APP_ID / API_V3_KEY / CERT_SERIAL / PUB_KEY_ID / 证书路径 / WECHAT_NOTIFY_URL；证书文件 600（review-ops.md:7,33-34,69）。
- 【实测现状】由境外 creem_payment 以 /pay/* 反代（billing-public-copy-inventory-20260910.md:150）。
- 【实测现状】ops_check 对国内机**只做 HTTP 可达性探测**（https://pay.keyievolution.fun/），**无 ssh 系统级巡检**（scripts/ops/ops_check.py:261-266）。
- ⚠️ 已被推翻（已修）：vibedollar-pay 曾「从未 enable（重启即静默丢支付）」；2026-09-11 执行 systemctl enable，is-enabled=enabled、/healthz ok（review-status-20260911.md:11）。
- ⚠️ 已被推翻（已修）：曾有 0 字节残留 /opt/vibedollar-pay/payments.db（真实库是 payment/payments.db），已删除（review-status-20260911.md:13）。

---

## 2. 服务与端口

【实测现状】7/7 active 清单（handoff-20260915-rev2-delta.md:13）：

| 服务 | 端口 | 备注 | 出处 |
|---|---|---|---|
| mcp-server | 8769 | 日志里可观察到启动后约 3 秒才 bind（Application startup complete） | review-ops.md:6；handoff-20260915-rev2-delta.md:348-350 |
| v3-backend | 文档未标注端口 | 单线程调度主循环（pull 60s / pipeline 30min / reserve 8h / daily 24h） | post-store-comment-store-data-health-20260913.md:246-248 |
| internal_api | 8771 | cloudflared 隧道路由 /internal→8771 | review-ops.md:31 |
| vibedollar-creem | 8780 | 隧道路由 /creem→8780、/pay→8780 | review-ops.md:31 |
| ops-server | 8788 | access-handoff-20260915.md:46 | access-handoff-20260915.md:46 |
| pool-phase | — | 接力看守（C2→C6→C2'→P1→P2），2026-09-12 起纳入服务检查 | scripts/ops/ops_check.py:29-31 |
| cloudflared | 本地入口 127.0.0.1:8769 | 隧道；默认路由→8769，其余 404 | access-handoff-20260915.md:27；review-ops.md:31 |

- 【实测现状 · 2026-09-15 已补齐】ops_check 第 1 段原先**只检查 5 个**：mcp-server、v3-backend、cloudflared、vibedollar-creem、pool-phase —— **internal_api 与 ops-server 不在名单内**（漏检 = 挂了没人知道；`internal_api` 还是支付入账链上游）。已于 2026-09-15 补成 **7/7**（scripts/ops/ops_check.py:30-36）。
- 【实测现状】国内机服务：**vibedollar-pay**(8100 微信支付网关)、**mailproxy**(8200 QQ 邮件代理)、**nginx**（80/443）
  —— 三者实测均 `active + enabled`，端口全开，磁盘 15.8%，近 24h 零错误行（review-ops.md:7；2026-09-15 实测）。
- ✅ **国内机系统级巡检：已落到运维机**（2026-09-15 当晚接线完成，此前是"没人盯"的盲区）：
  - 探针 `scripts/ops/domestic_check.py` —— **在国内机本机跑**（它查的是本机服务/端口/资源），
    纯标准库（那台机没有业务机的 venv），**stdout 恰好 1 行 JSON**（与 `ops_check.py` 同契约）：
    3 个服务 active/enabled、80/443/8100/8200 监听、磁盘/内存、各服务近 24h 错误关键字行数、
    `reconcile.log` 大小与新鲜度。已装到国内机 `/opt/vibedollar-pay/scripts/`（md5 与仓库逐字节一致）。
  - **接线方式**：运维机 `inspect.py` 在**既有那条每小时链**里（`cron: runner.mjs inspect`）
   多拉一次国内机 → 解析 JSON → 报告新增「国内支付/邮件机」段，并把 `issues` 并入异常汇总
    （🔴 不可达 / 🟡 服务未 enable、端口未监听、磁盘偏高、近 24h 有错误行…）→ **随既有邮件发出**。
   即：**没有新增 cron**，复用了现成的巡检链。
  - **认证卫生**：运维机**本地生成**专用密钥 `~/.ssh/domestic_ops`（**私钥从未离开运维机**），
    公钥授权到国内机 `authorized_keys`。**没有搬用个人 `coevo_key`。**
  - 实测（2026-09-15 21:38）：`ssh_rc=0`，报告段渲染为
    `服务: vibedollar-pay✅ mailproxy✅ nginx✅` / `端口 80:open 443:open 8100:open 8200:open` /
    磁盘 15.8% / 近 24h 错误行 0、0、0 / `reconcile.log` 106KB（0.1h 前），`issues` 为空。
  - 人肉登录仍用 `ubuntu` + `~/.ssh/coevo_key`（`docs/starter-reprice-runbook-20260910.md:222`）。
- 【实测现状 · 2026-09-25 补】国内机**两把钥匙、两个用途**（此前表里只写"文档只写 ubuntu@111.230.197.4"）：
  `coevo_key`（开发机 `C:\Users\Lenovo\.ssh\coevo_key`，RSA）= **人肉登录**用；`domestic_ops`（运维机 `/home/ubuntu/.ssh/domestic_ops`）= **巡检链**用。
  2026-09-25 两把都实测可用（同一台 `VM-0-17-ubuntu`，up 49 days）。仓库内引用：`scripts/ops/inspect.py:25`（`DOM_KEY`）、`_tools/dom_reach.sh`。
- 【设计意图】部署架构 = Cloudflare 边缘（CDN + 隧道）→ 腾讯云新加坡 VPS:80 的 Nginx 服务静态站 site/；mcp.vibedollar.net 走 cloudflared 隧道（不暴露端口）（scripts/deploy.md:10-30）。

---

## 3. 部署纪律

### 3.1 主入口：python scripts/deploy_python.py <repo相对路径>
【设计意图】它会同时管住四件事：**LF 归一 + 目标路径映射（DEST_OVERRIDE）+ 清单刷新 + 重启 + 双端 md5 自证**（handoff-20260915-rev2-delta.md:364-369；access-handoff-20260915.md:85）。

- 【实测现状】路径映射举例：scripts/ops/ops_check.py 的**线上路径是** /opt/vibedollar/ops/ops_check.py，由 DEST_OVERRIDE 管这个映射（handoff-20260915-rev2-delta.md:364-366）。
- 【实测现状】P4-1 补了 DEST_OVERRIDE（_tools/pool_phase_supervisor.sh → _pool_phase_supervisor.sh）——缺它时 install 会去建 /opt/vibedollar/_tools/（不存在）并整体失败，而 systemd 执行的是线上那份（handoff-20260915-rev2-delta.md:292-293）。
- 【实测现状｜坑】按仓库相对路径**手工 scp** 会在 /opt/vibedollar/scripts/ops/ 建一个没人用的副本，**真正的巡检脚本一行没改**（handoff-20260915-rev2-delta.md:366-369）。
- 【实测现状｜坑】改被 systemd/cron 执行的脚本，若只部署到 /opt/vibedollar/scripts/ops/ 而**不是被执行的那个路径**（/opt/vibedollar/ops/），巡检会一直报 relation "industry_keywords" does not exist（pg-schema-producers-consumers-20260912.md:1029-1032）。

### 3.2 站点部署：scripts/deploy_site.sh
【设计意图】tar 备份 → 逐文件指定目标路径 scp → 上传后 md5 双端校验 → 公网冒烟；**禁止手写 scp 多文件同目录**（marketing-automation-architecture-20260901.md:219；marketing/vps-deploy-verification-checklist-20260902.md:160）。
【实测现状】一次站点部署实测：33 个文件（15 个 html + 18 个 js）**全部 md5 一致**，首页 title 冒烟通过（security-headers-hsts-csp-20260911.md:101-102）。

### 3.3 运维机部署：bash deploy_to_ops.sh
见 §1.3。

### 3.4 LF 归一（CRLF）
【实测现状｜事故】仓库在 Windows 上 core.autocrlf=true —— 14 支 *.sh 里有 **7 支工作副本是 CRLF**（index 里都是 LF）。CRLF 的 shell 脚本传上 Linux 直接炸：line 8: syntax error near unexpected token $'do\r'（scripts/ops/README.md:43-50）。
【设计意图】归一化要在开发机做（生成 LF 副本再传），传完必须核对 md5；deploy_to_ops.sh 已把归一化做进流程，且 md5 是对**归一化后的暂存版**比对（scripts/ops/README.md:52,67-68）。
【实测现状】.gitattributes 把资产类型钉成 LF（*.css/*.js/*.html/*.json/*.xml/*.txt）并把二进制显式声明为 binary（*.woff2/*.db/*.png/…）；校验器 scripts/check_asset_versions.py::md5() 改为按**仓库存储形态**哈希（读字节后 CRLF→LF 归一）（app-ui-ux-refactor-plan-20260912.md:401-405）。
【实测现状】P1 批量改写顺带对 255 个文件做了 LF 归一（原为 CRLF/LF 混合）（handoff-20260915-rev2-delta.md:80）。

### 3.5 清单同步（systemd/cron 脚本清单）
【设计意图】scripts/systemd-scripts.json 由 scripts/check_systemd_scripts.py --update 生成并提交；**清单必须与线上文件一起部署**，否则巡检 §13 报漂移（handoff-20260915-rev2-delta.md:71-72）。
【实测现状】改 scripts/ops/ops_check.py（在清单里）后必须同次跑 check_systemd_scripts.py --update 并同次提交（handoff-20260915-rev2-delta.md:71-72）。
【设计意图｜不变量】systemd ExecStart 引用的**根目录** .sh/.py **必须在清单内**（否则 §13 比不到它的内容）（handoff-20260915-rev2-delta.md:197-199）。
【设计意图｜不变量】prepush 第 11 项：_tools/ 与 scripts/ 两份 pool_phase_supervisor.sh 的 **LF 归一 md5 必须相同**；真收敛成一份时，请同一次提交删掉本检查并注明原因（handoff-20260915-rev2-delta.md:203-207；scripts/prepush_check.py:19）。

### 3.6 部署/运维的其他硬约定（细节见 08）
- 先改代码、再动文件；先部署代码再删表（handoff-20260915-rev2-delta.md:231；pg-schema-producers-consumers-20260912.md:56,865-866）。
- 复杂远端命令一律写成 .sh → scp → bash /tmp/x.sh（session-handoff-20260915.md:107-109）。
- 重启任何服务前先确认没有长事务在跑（post-store-lock-incident-and-ddl-guard-20260913.md:54-56）。
- 判「端口没起来」至少等 10–15 秒并用 journalctl 确认（handoff-20260915-rev2-delta.md:348-350）。
- 部署前先断言线上模块存在预期函数（send_lead_digest 那次网络中断致线上跑旧版、真实发出 5 封）（pg-schema-producers-consumers-20260912.md:929-934）。

### 3.7 停/起接力看守（pool-phase）：**必须 `sudo systemctl`**（2026-09-19 owner 批"修"）

【实测现状｜事故】接力看守的 systemd 服务名是 `pool-phase`（业务机，见 §2）。**编排脚本里不带 `sudo` 的 `systemctl stop/start` 会在 ubuntu 用户下静默失败**：polkit 回 `Interactive authentication required`，命令**退出码非 0 但脚本继续往下跑**（旧 `_tools/stop_relay.sh` 连退出码都不看）→ 看起来"停过了/起过了"，实际旧看守还活着 → 紧接着起一份新的就**两个看守并存**（现场发生过，靠人工才兜回单看守）。

【设计意图｜硬纪律】
- **生产停/起接力一律 `sudo -n systemctl stop|start pool-phase`**（`-n` = 非交互：没配免密就**立刻报错**，而不是卡住或静默过）。
- 每步**必须查后置条件**，不看输出就等于没做：
  - 停后 `pgrep -af '[p]ool_phase_supervisor'` 必须**为 0**；
  - 起后必须**恰好 1 个**看守 + `systemctl is-active pool-phase` = `active` + 无 `_sub_catalog_rules.lock` 残留。
  - ⚠️ `pgrep -f` 会**自匹配你自己的 `sh -c`**（2026-09-19 刚修过这个 bug）→ 模式里用 `[.]` 打断（`[p]ool_phase_supervisor`）。
- 停→起全过程用 `trap` + 看门狗保证**一定起得起来**：临时停接力跑单支脚本时，若中途出错必须保证 `start` 被执行（否则整条接力腿静默停摆，只有巡检才会发现）。
- `_tools/stop_relay.sh` / `_tools/start_relay.sh` 已按上面三条改写（`sudo -n` + 查码 + 后置条件断言 + `[.]` 防自匹配）。

【实测现状｜看守的信号处置（同一批修的第二个隐患）】旧看守是 `trap 'rules_lock_release' EXIT INT TERM` —— 处理器**只释锁、不退出**。bash 的 trapped-signal 语义是"处理器跑完**继续执行**原脚本"，所以 `systemctl stop` 发完 SIGTERM 后看守**还在跑**（继续下一段阶段/继续 sleep），systemd 只能等 `TimeoutStopSec`（默认 90s，现场实测 ~60s）再 SIGKILL（rc=137）才收得掉；这段窗口正好与"停→起"重叠 → 又一个双看守来源。现改为 **TERM → 释锁并 `exit 143`（128+15）/ INT → `exit 130`（128+2）**，`EXIT` 仍兜底清理（`rules_lock_release` 幂等），退出路径不留 `_sub_catalog_rules.lock` 残留。

【设计意图｜守卫】`python tests/test_pool_phase_supervisor_term.py`：静态断言 INT/TERM 处理器含 `exit` 与 `rules_lock_release`、旧裸写法不得残留、两份副本字节一致；动态（真跑 bash + 真发信号）把**真源里的 trap 行逐字**装进假看守 → TERM 应 rc=143 且数秒内退出、锁被清、未越过 trap；并带**差分对照**（换回旧写法则进程活过看门狗 = 证明守卫不是永远绿）。

### 3.8 破坏性数据修复：**显式开关**（2026-09-19 owner 批"改"）

【设计意图｜硬纪律】凡**删行**的数据修复脚本，破坏性动作**默认关**，必须显式开关才执行；
不带开关时**只报告**（列出受影响的表 / 行数 / 样例 + 提示开关名）。

- 现例：`scripts/fix_sub_catalog_case.py` 的**分叉合并** —— 同一个 sub 名在键表里被大小写
  漂移拆成了两行（PK 含 sub 名，直接改名会撞主键），合并 = 规范行只补空 + **删漂移行**。
  - **默认（含 `--apply`）**：**一行都不删** —— 只打印"哪些表分叉几处 / 涉及几行 / 样例"，
    并提示需要 `--merge-forks`。改名（不删行的漂移）不受影响，照旧执行。
  - `--apply --merge-forks`：才执行合并；**删之前**先把被删行**整行留档**到 `--backup-dir`
    （默认 `backup/`，文件 `case_drift_merge_<ts>.json`，可回滚）。
  - 为什么：2026-09-19 那次 `--apply` 顺手删了 **162 行**状态行；这批分叉本可以先留给人看。
  - 验收口径：**不带开关 → 前后行数一致 + 报告输出**；带开关 → 合并 + 留档文件路径。
  - 守卫：`tests/test_sub_key_case.py` T13/T14（默认零 SQL 零删除 / 带开关才 DELETE，
    且留档 SELECT 在 DELETE **之前**）。
- 同类纪律：`delivered_log` / 计费史**任何情况下不动**（见 §7 与 `core/02`）；
  手工批量 UPDATE/DELETE 一律不走 —— 只走脚本（脚本才有留档与守卫）。

---

## 4. 巡检 ops_check 各段判据与阈值

【实测现状】脚本 scripts/ops/ops_check.py 共 1308 行，输出**单行 JSON**；第 2 行起 docstring 说明「输出 JSON 单行: 全部检查结果 — 服务/调度/数据/邮件/付款/资源/成本」（ops_check.py:2-6）。
【实测现状｜缺陷】文件内注释的段号**有重复**（两个 §11、两个 §13、两个 §14）——以 OUT key 为准。

| # | 段（OUT key） | 判据 / 阈值 | 出处 |
|---|---|---|---|
| 1 | svc | systemctl is-active 5 个服务；非 active → INACTIVE(…) | ops_check.py:29-35 |
| 2 | hb | run_log 心跳，_EXPECT = {pull:600, pull_sub:900, pipeline:2700, guard:2700, daily:93600}；无记录 → 🔴；age 超预期间隔 → ⚠️；pull_sub 附 due_n（到期 active sub 数） | ops_check.py:37-78 |
| 3 | data | post_store / comment_store 计数等；rollback_kw 25h 窗口 >0 → 🔴（词搜腿退役后应恒 0） | ops_check.py:79-112 |
| 4 | mail | SMTP_HOST/USER/PASS 在 .env 存在数；MAIL_PROXY_URL；journalctl -u mcp-server 近 24h 邮件发送失败/sent=False 计数 | ops_check.py:236-254 |
| 5 | pay | https://mcp.vibedollar.net/ 与 https://pay.keyievolution.fun/；**仅 curl 000（连接失败/超时）= down**，4xx/5xx = 可达 | ops_check.py:256-266 |
| 6 | res | df -h / 、free -m | ops_check.py:268-279 |
| 6.4 | （营销管线 DB 归属） | 营销脚本写了 SQLite 而 PG 是权威 → "🔴 分裂!" | ops_check.py:281-295 |
| 6.5 | mcp | MCP 吞吐（gunicorn 触发点 / mcp_usage 计数） | ops_check.py:296-316 |
| 7.5 | crawl | nginx access.log 里 Googlebot/GPTBot 等主动抓取 | ops_check.py:317-341 |
| 7.6 | blog_perf | 每篇文章被 bot 抓取次数（GSC API 凭证受阻的自动替代） | ops_check.py:342-366 |
| 7.7 | sitekw_effect | sitekw_applied 基线 → 当前页面 bot 抓取对比，**7 天窗口**；基线距今 >7 天标注过期 | ops_check.py:367-417 |
| 7 | biz | 获客漏斗/收入/扣费/钱包；账号口径 account_kind = customer/test/internal；日期动态（原 6 处硬编码 2026-08-22 已改） | ops_check.py:418-518 |
| 7.8 | pg_conn | pg_stat_activity 计数 **>15 告警**（池 40；desc-fetch 泄漏曾占满 20） | ops_check.py:519-538 |
| 8 | seo | 爬虫视角站点可访问性；排除扫描器/探测路径（曾污染 231 假访问） | ops_check.py:539-575 |
| 9 | opt | free 达标线 = FREE_MONTHLY_CAP 30（原 800 → 永久 LOW 误报）。⚠️ **「逐订阅饿死」判据已于 2026-09-15 删除**（`opt.starv` + `inspect.py` 的「饿死订阅 N 个」一行）：那是「服务端负责把线索交付到每个订阅」的旧形态，现在 agent 端与 APP 端直接关联、**服务端收缩为仅数据供应**，该判据已失效，且历史上反复误报营销订阅 | ops_check.py:576-700 |
| 10 | integrity | 约束存在/重复/生成列：lead_pool 唯一键 = (sub_id, url_hash) 唯一索引（C5 起按 url_hash 判重）；tsv NULL > 0 = 生成列异常 | ops_check.py:713-777 |
| 11.5 | quality | 候选带 kw 率，**>50% 即健康方向** | ops_check.py:778-791 |
| 11 | backup | /opt/vibedollar/data/backups 最新 .dump：无 dump → 🔴；age > 26h → 🔴；size == 0 → 🔴；count > 8 → ⚠️ | ops_check.py:792-824 |
| 13 | site | 首页 title 非空 + 含 vibedollar + **非 Blog 前缀**；反例 "Indie Hacker Revenue"；缺 pricing.html/about.html/blog/index.html/sitemap.xml；pricing/about title 含品牌词；blog 目录页缺 b2b-leadgen-reddit-demand；sitemap 无 /blog/ → 🔴 | ops_check.py:826-876 |
| 11 | pool | **当前阶段 + 阶段内耗时**（从 `_pool_phase.log` 尾部反向分块扫最后一条「阶段N:」）。阶段1/2/3 用墙钟上限，**阶段4/5 不用**——它们是"循环到积压清零"，改看进度判据；C2 剩余>0 且近 2h 零进展 → 🔴（**只在阶段1/3**，阶段2 会误报）；**P1/P2 子任务成败比**（`/tmp/_phase_P*.out`，mtime > 25min 或 ✗>20 且 ✗>✓ → 🔴）；**轮转游标**（`pd_cursor.sweep_cur:*` 的 rounds/at/subs_last/new_last；**多久没有任何 sub 完成**超 P1 45min / P2 150min → 🔴（游标每完成一个 sub 就落盘, 所以这是「真卡住」而不是「跑得久」）；阶段4/5 缺**对应模式**游标（阶段4 要 `*:posts`／阶段5 要 `*:both`）且已 >120min → 🔴「看守可能没传 --sweep-round」）；**入库量**（文件口径 + `pg_stat_user_tables.n_tup_ins` 增量；成功取货 ≥20 次却整轮 0 入库 → 🟡 空转）；日志 > 360min 未更新 → ⚠️；附 429 行计数 | ops_check.py:863-1196 |
| 14 | store | comment_age_h > 72 🔴 / > 36 🟡；24h 零新增 🟡；lock_waiters > 0 🔴；longest_xact_s > 1800 🔴 / > 600 🟡；tsv NULL > 0 🟡；post_analyze_age_h > 26 🟡（清理/ANALYZE 可能没跑）；锚点陈旧占比 > 0.3 且 24h 无刷新打点 🟡 | ops_check.py:1197-1323 |
| 12 | ops_hygiene + ops_root | 白名单：/opt/vibedollar/ops = {ops_check.py, mkt_check.py, pg_backup.sh}；/opt/vibedollar/scripts/ops = {fetch_inbound.py, export_runlog.py}；根目录 = {_pool_phase_supervisor.sh, _start_pool_phase.sh, internal_api.py, mailer.py, launch_em.sh, launch_ss.sh, _c2_supervisor.sh, _c2_supervisor2.sh}。不变量：systemd ExecStart 引用的根目录 .sh/.py 必须在清单内；白名单外一律 extras → ⚠️；.pyc/__pycache__/.bak_/隐藏文件不算漂移；/opt/vibedollar/scripts/inspect.py 存在即报「遮蔽 stdlib inspect!」 | ops_check.py:1324-1416 |
| 13 | script_drift | 读 /opt/vibedollar/scripts/systemd-scripts.json，对每个 live 路径算 **LF 归一 md5** 比对：drift → 🔴；missing → 🟡；清单缺失 → 🟡 | ops_check.py:1417-1458 |
| 14 | catalog_c6 | 2026-09-19 起判级 = **连续 N 遍零页推进**（`no_progress_passes`，看守每遍写）**且** `last_progress_at` 与 `last_pass_done_at` **都**过窗 W（W 由看守按循环时长推得、落 `_sub_catalog_c6.rhythm`）→ 全部停滞 🟡 / 部分停滞 🟡 点名；另「整条腿停摆」阈值 = max(2×循环,24h) → 🟡；budget_hit stamp 存在且 <24h 且 stale_bands>0 → 🟡（收尾归因分 budget/all_tried；**只有** locked 戳里 `reason=upstream_refused` 的带才说“上游拒绝”，有页无新行是健康的）。bands_never_completed（passes=0）**仅信息项**；旧游标文件降级为 legacy_* | ops_check.py:2248-2421 |

### 4.1 运维机 inspect 侧附加判据
【实测现状】inspect.py 每次输出「## 运维机自身: 磁盘 x% (剩 yG/zG) | 备份 …G/N 份快照 | 最新 dump …」，并在以下情形告警（scripts/ops/README.md:119-128）：
- 磁盘 >85% → 🟡；>92% 或可用 <3G → 🔴
- 最新 PG dump 超 36h/72h 未更新 → 🟡/🔴
- 某份快照的 pg/ 里有 >1 份 dump → 🟡（**拉取未去重的回归哨兵**）
- 语料接力段新增两行：**轮转游标**（`sweep_cur:*` 的 已完成遍数 / 位置 / 上轮 sub 数 / 上轮入库条数 / 上轮结束距今）与**入库量**（P1/P2 本轮文件口径 + 全库 `n_tup_ins` 增量与每小时速率）。判据换成"轮转扫过一遍"后，这两项才是回答「还在推进吗 / 真的入库了吗」的直接信号 —— mtime 只能证明**子进程在写输出**，P1 那种"取货在跑、一条没进库"的空转在 mtime 上**一直是绿的**（ops_check.py §11 的 (D) 段）

【实测现状】2026-09-12 首次体检即抓到 🟡「快照内含 7 份 dump」（scripts/ops/README.md:128）。

---

## 5. 备份体系

【实测现状｜四层】（pg-ops28-backup-20260826.md:42-47）

| 层 | 机制 | 状态 |
|---|---|---|
| 业务机本地 | pg_dump 每日 03:00（cron 0 3 * * *）+ 7 天轮转（tail -n+8）→ data/backups/ | ✅ 既有 |
| 运维机异地 | backup.sh data 每日 3:15 → backup/data/<date>/：mcp_store.db + site + pg/（PG dumps，R28 新增） | ✅ 上线 |
| 日志异地 | backup-logs 每小时 → run_log 24h 导出 + services.log | ✅ 既有 |
| 巡检健康 | ops_check 备份健康段（新鲜度 >26h 🔴 / 大小 0 🔴 / 文件数 >8 ⚠️） | ✅ 上线 |

- 【实测现状】R28 前 PG 无异地恢复源；R28 后首次出现（vibedollar_20260826_0300.dump 18M，与业务机一致）（pg-ops28-backup-20260826.md:49-54）。
- 【实测现状｜已修】备份曾 7× 冗余：backup.sh 原来 rsync 整个 业务机:/opt/vibedollar/data/backups/ → 每天快照里又抄一份整套 → 实测 7 份 dump、8 份快照互相重叠、8.8 GB、日增 ~1.1G、可用仅 11G（约 10 天撑爆）。改为**只拉最新一份** dump，运维机自留 7 天快照 = 同样 7 天窗口，体积降 ~7 倍；旧的重叠快照按 KEEP=7 自然滚出（scripts/ops/README.md:139-144）。
- 【实测现状｜已修】巡检报告原先只增不减，实测已 516 个（4.2 MB，日增 ~24）→ rotate.sh 新增按 health-YYYYMMDD-HHMM.md 文件名判龄，**留存 90 天**，非标准命名不动（scripts/ops/README.md:145-147）。
- 【实测现状｜事故】backup.sh logs 模式曾静默失效：runlog_export.tsv 恒 0 字节（时间戳停 2026-09-06 18:10）；根因是内嵌 python -c 直连 SQLite 老库（切 PG 后只剩 4096 字节空壳）+ 调用处 > /dev/null 2>&1 吞错；修法是新增 scripts/ops/export_runlog.py 走 PG（失败非零退出码）并去掉静默重定向，实测 785,631 bytes / 11,860 行（pg-schema-producers-consumers-20260912.md:936-962）。

---

## 6. 已知盲区（文档明写）

1. 【实测现状｜成本约束】巡检 SSH 超时 90s → §14 store 只对 comment_store（10 万级）全表聚合；post_store（220 万）只用既有 count(*) 与 pg_stat_user_tables（ops_check.py:958-959）。
2. 【实测现状】§12 只**看目录里有没有多余文件、不看内容**；也**不覆盖根目录**（根目录 2026-09-15 才补）；除 ops/、scripts/ops/、根目录一层外其他目录不覆盖（ops_check.py:1101-1105,1174）。
3. 【实测现状】§13 依赖清单存在；清单缺失只报 🟡，不阻断（ops_check.py:1182-1184）。
4. 【实测现状】巡检原先只看**业务机**磁盘 → 运维机自己 74% 却无人可见（2026-09-12 才加自查）（scripts/ops/README.md:121-122）。
5. 【实测现状】运维机 backup.sh **不在 CI 的 tar 目标里**，改动需手工 scp（pg-schema-producers-consumers-20260912.md:961）。
6. 【实测现状】§14 的 bands_never_completed（从未走完一轮）**不作告警** —— 上游受限时「走完」可能长期达不到，据布尔判故障必然误报（ops_check.py:1263-1266）。
7. 【实测现状】国内支付机无 ssh 系统级巡检，只有 HTTP 可达性探测（ops_check.py:261-266）。
8. 【实测现状】section 编号重复（两个 §11/§13/§14），未见修正记录。
9. 【实测现状】pg-schema-producers-consumers-20260912.md 的表→生产者/消费者映射已知盲区：①动态拼表名（f-string）扫不到；②只读视图/手工 SQL（psql 直连）扫不到；③_srv_mcp.py（仓库根）是已停用的旧副本；④**快照以应用角色 vibedollar 视角取** → superuser 独有的表对它不可见（2026-09-12 就漏掉一张 lead_pool_bak_20260827）（pg-schema-producers-consumers-20260912.md:22）。
10. 【实测现状】opts_check 的 stdout 与 stderr 契约：stdout 必须是**恰好 1 行合法 JSON**，任何诊断信息不得混入；db.py 曾把告警打在 stdout 把契约打碎（handoff-20260915-rev2-delta.md:335-338）。

---

## 7. ⚠️ 已被推翻的运维旧结论

| 旧结论（出处） | 现结论（出处） |
|---|---|
| 「运维机部署待执行 / 备份调度未入库 / 巡检只在业务机」 | 实测巡检（runner.mjs inspect）**一直部署在新加坡运维机、每小时跑**；backup 调度全在运维机 cron；当时只是「我从未接入运维机访问链路」（pg-ops28-backup-20260826.md:29-36） |
| 运维机 scripts/ops/README 隐含「仓库版 inspect.py 与线上同步」 | 2026-09-12 前运维机那份**比仓库版旧**：还留着 C-2 词搜腿退役前的 words 心跳判据与 word_queue failed 占比计算块（数据源已移除、恒静默）；该日已把仓库版装上（scripts/ops/README.md:96-99） |
| 「仓库路径 = 线上路径，可以直接 scp」 | 必须走 deploy_python.py 的 DEST_OVERRIDE 映射；手工 scp 曾建出没人用的副本、真正脚本未改（handoff-20260915-rev2-delta.md:364-369） |
| 计数「PG 明文 DSN 共 290 处」 | 实测**301 处**（grep -oE 出现次数，含 untracked）；旧文 290 是 grep 截断前的下限（handoff-20260915-rev2-delta.md:65；pg-password-rotation-runbook-20260915.md:3-4） |
| 用 git ls-files 输出判断「哪些文件是 tracked」→ 判定 _tools/ 全是 untracked 会话残留 | 输出被截断到尾部导致开场内容全丢；实际 _tools/ **顶层有 130 个是 tracked**（handoff-20260915-rev2-delta.md:359-363） |
| 「/tmp 只有 3 个文件」 | 实测 2,088 个 / 34 MB（后为 2,128 / 37 MB），其中 549–554 个含 DSN 形态（handoff-20260915-rev2-delta.md:28,237-242） |
| 巡检第 14 段用 _sub_catalog_c6.cursor 的 mtime 判活 | ⚠️ 分带轮转上线后该文件**不再被写** → 3 小时后会**永远误报**「C6 在跑但游标停滞」；判据已改为看 sub_catalog_band_state，旧游标降级为 legacy_* 信息字段（handoff-20260915-rev2-delta.md:155-159） |
| §12 的 _ROOT_LEGACY 概念（C2 时代遗留入口长期挂黄字） | 已去掉该概念 —— 「几次之后大家就学会忽略它，比没有检查更糟」（owner 原话）；白名单外一律进 extras → ⚠️（handoff-20260915-rev2-delta.md:224-226） |
| 报告侧「业务机多余运维脚本 3 项」 | 实为 **15 项**；两处截断把规模藏小了（ops_check.py 的 _mis[:6]、inspect.py 的 _m[:3]），现两处都补总数 misplaced_n（scripts/ops/README.md:132-136；ops_check.py:1163-1165） |
| 「sshd 加固 drop-in 放 99- 前缀即可生效」 | ⚠️ sshd_config 是**首次出现的值生效**；cloud-init 写的 50-cloud-init.conf 里有 PasswordAuthentication yes，把 99- 压过；改名 10-vibedollar-hardening.conf 排到它前面才生效（review-status-20260911.md:19-21） |
| R32（2026-08-26）「已修 post_store 的 DDL 问题」 | ⚠️ 只修了 ALTER，**漏了那两条 CREATE INDEX IF NOT EXISTS**，正是 2026-09-13 停产事故的直接原因（post-store-lock-incident-and-ddl-guard-20260913.md:34-35） |
| 「4.5 小时 DELETE 是因为删除量大」 | ⚠️ 实际待删只有 8,612–9,533 行；真因是 NOT IN 带 WindowAgg 无法 hash 化，退化成 Materialize + 每外层行重扫 110 万行，代价 1,295 亿；改 NOT EXISTS 反连接后代价 71.6 万（pg-schema…data-health-20260913.md:46-79） |
| 「C6 停滞是参数契约变了」 | ⚠️ 上游返回的 422 报文实为 {"data":null,"error":"Timeout. Maybe slow down a bit"} —— **上游查询超时冒充 422**；「深游标 + 大页」组合触发，limit=20 即 200（handoff-20260915-rev2-delta.md:266-276） |
| 「巡检报的 sub_pull 心跳超时 + 摄入停滞是巡检口径误报」 | ⚠️ review 修正为**真实故障**：sub_pull_state.last_post_ids 脏数据 "'{}'" 崩 json.loads → 每个拉取成功的 sub 都在更新间隔前崩，pulled=0 持续 9h（inspection-anomaly-intake-stall-20260907.md:4-6,40-53） |
| review-ops P1-1「VIBEDOLLAR_INTERNAL_TOKEN 三处 md5 各不相同 → 下一次支付即爆」 | ⚠️ 已解决：2026-09-11 真金 ¥1 充值从国内网关 → 回调 → 境外 internal_api 入账**全程成功**（topup_applied credit_cny=1.0）；token 已非 review 时取值（review-status-20260911.md:48） |
| review-ops P1-2「PAY_TEST_TOKEN 生产非空（32 字符）+ ¥0.01 starter 实单」 | ⚠️ 已解决：生产 .env 该值实测**为空** → 服务端 _test_token_valid() 恒 False → 订阅场景带 amount_cents 一律 403（自由充值 tier=topup 走白名单 ¥1~¥1000 不受影响）；入口已封（review-status-20260911.md:49；security-api-key-rotation-20260911.md:18-20） |
| review-ops P1-3「usage_log 超额扣费双重记账」 | ⚠️ 已解决/不可复现：现行为计费 v2「每批只写 1 行 usage_log + 1 行 credit_logs」（review-status-20260911.md:50）；**2026-09-15 查库复核**：全库 890 行仅 2 组旧指纹且都在 **08-15/16**、两组 cost 合计 0（金额未虚增），**2026-09 起 0 组** —— 权威口径见 `docs/core/02-data-model.md` §3.6 |
| 「站点首页巡检用 body 文案 'Find the customers…' 判断」 | ⚠️ 该文案被 blog 页 footer 品牌行共享，首页=blog 版时**不触发**；已改为**结构性检查**（title 非空 + 含 vibedollar + 非 Blog 前缀）（ops_check.py:841-844） |
| 「CI 的首页断言 grep 英文文案」 | ⚠️ 文案被改稿删除 → 断言每次都失败 → 部署在 SSH 之前中止（CI 五天没部署的真因）；已改结构标记 + 反例（ci-blog-generator-fix-20260911.md:11-31） |
| 「check_asset_versions 报 ?v= 没 bump」 | ⚠️ 不是漏 bump：校验脚本自己在 Windows（CRLF）与 runner（LF）算出不同 md5；已改为按仓库存储形态哈希并钉死 .gitattributes（app-ui-ux-refactor-plan-20260912.md:392-405） |
| 「deploy.yml 引用不存在脚本只是语法验证失败」 | ⚠️ 守门第一版**无效**（只匹配带引号路径，漏续行裸路径）；改成扫所有裸 scripts/ token 并用 _tools/guard_falsify.py 反证（app-ui-ux-refactor-plan-20260912.md:432-439） |

---

## 8. 文档未覆盖

- 文档未覆盖：业务机各服务的 systemd unit 完整清单与各 unit 的 EnvironmentFile 全量清单（只见到「5 个单元加载主 .env」「creem 另有自己的 .env」与 P0 枚举的 4 处 drop-in）。
- 文档未覆盖：internal_api / ops-server 的心跳与运维归属（ops_check 第 1 段不检查它们；scripts/ops/README.md 归属表也未列）。
- 文档未覆盖：运维机 rotate.sh 的完整阈值清单（除报告留存 90 天、备份 KEEP=7 外）。
- 文档未覆盖：国内支付机在 2026-09 之后的运维归属与巡检状态（review-ops.md 是 2026-08-13 快照）。
- 文档未覆盖：ops_check 各段数值的历史阈值演化台账（只有零散注释里的单次变更）。

### 3.9 凭据轮换与清理（2026-09-19 实战，四条纪律）

1. **轮换前必须先准备回滚，且回滚脚本必须 `bash -n` 且非空** —— 本次实战中外层 JS 吞掉 `\$` 转义，首版回滚脚本生成成了空文件（跑起来报 `E1: unbound variable`）；靠"回滚记录文件始终完好"才发现并重建。这条纪律是**真救过场**，不是流程装饰。
2. **枚举要用字面量（并额外搜 base64 形态）全盘搜，不要只靠模式匹配** —— 本次命中恰好 4 处：`/opt/vibedollar/.env`（唯一真源）、`creem_payment/.env`（副本）、`/tmp/inspect_data.py`、`/tmp/inspect_events.py`（残留调试脚本，原 644 全局可读）。同时逐 unit 跑 `systemctl show -p EnvironmentFiles -p Environment`，确认没有 09-15 那种 drop-in 残留。
3. **轮换后必须连历史归档与副本树一起清**，否则"旧口令反查 0 命中"这条验收永远过不了 —— 本次在 `backup/**` 与 **`_stg/**`（staging 副本树）** 里都发现持 DSN 的文件：`_stg/vibedollar_v2/pipeline/db.py`(644)、`_stg/tests/test_pending_model.py`(664)、`_stg/tests/test_pull_resilience.py`(664) 已收紧为 **600**；`backup/deploy_20260915_195133/tests/test_pending_model.py`、`backup/test_pending_model.py.bak_2026091{2,5}*` 仍持上一代（已失效）DSN，**待清理/隔离**。
4. **凭据清单检查项（每次轮换后逐项过）**：① `.env`/配置文件权限必须 600；② `/tmp` 下不得有持凭据的残留脚本；③ `/home/*/.workbuddy/skills/**`（本次发现 `anysearch/.env` 为 **666 全局可写**，已收紧 600；`/root` 那份同款）；④ `backup/**` 与 `_stg/**` 等副本树；⑤ 轮换后跑一次"字面量全盘搜 → 0 命中"作为验收。
