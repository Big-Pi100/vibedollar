# ops 脚本归属规则（2026-09-12 owner 定调）

> **运维脚本只待在运维机**：`/opt/vibedollar-ops/`（业务机是 `/opt/vibedollar/`）。
> 业务机只保留"被 cron 调用"或"被巡检 SSH 采集"的那几个文件。
> 违反这条会在巡检报告里显示为 `ops_hygiene ⚠️`（见下）。

## 归属表

| 文件 | 跑在哪 | 说明 |
|---|---|---|
| `inspect.py` | **运维机** `/opt/vibedollar-ops/scripts/inspect.py` | SSH 到业务机跑 `ops_check.py` → 渲染报告 → QQ SMTP 邮件 + 本地存档。**业务机不得有副本**（历史事故：三份副本，其中 `scripts/inspect.py` 遮蔽标准库 `inspect`，`python scripts/xxx.py` 直接崩） |
| `agent/`（`AGENTS.md` / `runner.mjs` / `stream-deepseek.mjs`） | **运维机** | 运维 agent 规则与 LLM 报告渲染；文件里引用的路径就是 `/opt/vibedollar-ops/…` |
| `backup.sh` / `rotate.sh` | **运维机** | 运维机 SSH 到业务机拉备份 + 本地 7 天轮转（`BASE=/opt/vibedollar-ops/backup`） |
| `ops_check.py` | **业务机** `/opt/vibedollar/ops/ops_check.py` | **巡检的采集端**：运维机 SSH 进来执行（要读本地 PG/`systemctl`）—— 所以它必须留在业务机，且**只有这一份** |
| `store_alerts.py` | **业务机** `/opt/vibedollar/ops/store_alerts.py` | **语料保留/清理的判定口径**（纯函数，零 IO）：死元组比例 / 水位·政策天花板 / 清理删除量趋势 / 抽样超窗未清。与 `ops_check.py` **同目录**（它 import 它）；阈值有 `tests/test_store_alerts.py` 逆测守着（2026-09-17 owner "同意" 新增） |
| `mkt_check.py` | **业务机** `/opt/vibedollar/ops/mkt_check.py` | 营销巡检器 10 项，业务机 cron 每小时 |
| `pg_backup.sh` | **业务机** `/opt/vibedollar/ops/pg_backup.sh` | 业务机 cron 03:00 本地库备份（运维机的 `backup.sh` 随后拉走） |
| `fetch_inbound.py` | **业务机** `/opt/vibedollar/scripts/ops/fetch_inbound.py` | 邮件 inbound 抓取，业务机 cron 每 5 分钟 |
| `export_runlog.py` | **业务机** `/opt/vibedollar/scripts/ops/export_runlog.py` | 运维机 `backup.sh` **ssh 到业务机本地执行**（导出 run_log 25h → 运维机 `backup/logs/<date>/runlog_export.tsv`）。**别看它像运维脚本就清掉** —— 清了会断运维机的日志备份链（2026-09-14 差点误删） |

## 部署规则

- **源**：本仓库 `scripts/ops/*`（唯一真源）。
- **运维机**：整个 `scripts/ops/`（`inspect.py` + `agent/` + `backup.sh` + `rotate.sh`）
  → 部署到 `/opt/vibedollar-ops/scripts/`（`agent/AGENTS.md` 里写的调用路径）。
  **一条命令**（在运维机上跑，会备份 + 校验 + 渲染冒烟）：
  ```bash
  bash deploy_to_ops.sh            # 源 = 本脚本所在目录
  DRY=1 bash deploy_to_ops.sh      # 先看它要做什么
  ```
- **业务机**：**只**部署 `ops_check.py` + `store_alerts.py` → `/opt/vibedollar/ops/`
  （巡检 SSH 调用的确切路径，改路径会直接让巡检收不到数据；后者是前者的判定模块，
  **必须同目录**）；`mkt_check.py` / `pg_backup.sh` 按上表路径；
  `scripts/ops/` 下**只放 `fetch_inbound.py` + `export_runlog.py`**。
  **不要再往业务机 `scripts/ops/` 放 `inspect.py` / `agent/` / `backup.sh` / `rotate.sh`**。
  用 `python scripts/deploy_python.py scripts/ops/ops_check.py scripts/ops/store_alerts.py`
  部署（它按本表 + `deploy_python.DEST_OVERRIDE` 的路径映射落到 `/opt/vibedollar/ops/`，并自动刷清单）。
- **CI 侧（2026-09-14 修）**：`.github/workflows/deploy.yml` 原来把**整个 `scripts/ops`** 打进
  业务机部署包 → 每次站点部署都在业务机造出一整套多余副本（实测 15 项），巡检 §12 报归属 ⚠️。
  现改为**只列 `scripts/ops/fetch_inbound.py` + `scripts/ops/export_runlog.py`**；
  运维机那套仍走 `deploy_to_ops.sh`（不经 CI）。
- 自检：`ops_check.py` 的 `ops_hygiene` 块会列出业务机上的多余文件；巡检报告里出现
  `⚠️` 就说明有人又放错了。

### 漂移检查：正向 §13（内容）+ **反向漂移** §15（存在性）—— 2026-09-19 owner 定调

**两条缺一不可**。只做正向时，"线上有、仓库无"是**盲区**：实测业务机上躺着三个
从未入库的 provider 文件（`vibedollar_v2/pipeline/providers/{anysearch,kevsosmooth,
prowlo}_provider.py`）—— 线上跑的是没进版本库的代码，能长期潜伏；而回滚时按仓库
旧版覆盖，就会把线上真身弄丢（2026-09-13 `_pool_phase_supervisor.sh` 事故：C6/C2'
两个阶段被"仓库旧副本"覆盖掉，靠备份才发现）。

| 检查 | 方向 | 判据 | 数据源 | 跑在哪 |
|---|---|---|---|---|
| §13 `script_drift` | 正向 | 期望脚本**内容 md5** 不一致 / 缺失 | `scripts/systemd-scripts.json` 的 `entries` | `ops_check.py`（业务机） |
| §15 `reverse_drift` | **反向** | 线上有 / 仓库无 / **不在白名单** | 同一份清单的 `expect` 段 | `ops_check.py`（业务机） |
| `deploy_python.py --check-only` | 正向 | 范围里每个文件的 LF 归一 md5 | 仓库工作区 | 开发机（ssh 业务机） |

- **期望集（`expect`）**：`{dirs: [vibedollar_v2, scripts, ops], files: [<live 相对路径>…]}`，
  由 `python scripts/check_systemd_scripts.py --update` 从**仓库**生成。范围与"仓库路径 →
  线上路径"的映射**复用 `deploy_python.py` 的 `REVERSE_*` / `DEST_OVERRIDE`（单一真源）** ——
  所以 `scripts/ops/ops_check.py` 在期望集里是 `ops/ops_check.py`，
  `_tools/pool_phase_supervisor.sh` 是 `_pool_phase_supervisor.sh`。
- **`deploy_python.py` 会自动刷清单**：只要部署的文件落在反向范围里（`vibedollar_v2/**`、
  `scripts/**`、根目录脚本）就 `--update` 并一起下发 —— 否则新入库的文件会被 §15 报成
  "线上有/仓库无"的**假 🟡**（和 §13 那次"清单停在旧提交"的假 🔴 同一个坑）。
  `scripts/prepush_check.py` 第 10 项也把 `expect` 段一起盯着。
- **白名单（允许"线上有、仓库无"）出现在 `ops_check.py` 的 `REVERSE_ALLOW_GLOBS` /
  `REVERSE_ALLOW_EXACT`，每条都带原因**：
  `backup/`、`logs/`、`*.log`、`*.bak` / `*.bak_*`、`*.pyc` / `__pycache__/`、
  `_sub_*`（接力状态/stamp/lock，如 `_sub_catalog_c6.{cursor,locked,budget_hit}`）、
  `*.cursor`/`*.lock*`/`*.stamp`/`*.budget_hit`/`*.good`、`.env`、
  `vibedollar_v2/data/*`（历史 SQLite 测试库）。
  另外 17 条**代码**文件被显式登记（`scripts/ops_check.py` 陈旧副本、`scripts/gen_queue.py`、
  `vibedollar_v2/pipeline/{monitor,mtr,ps_r13,ps_r13b,word_cleaner,migrate_sqlite_to_pg}.py` …）
  —— 共同点是"**零引用** + 仓库里已有取代者，或已按 `efc0717` 归档"；owner 口径是**不删线上文件**，
  所以只登记。⚠️ 若哪天有人把它们重新用起来，应当**收进仓库**，而不是继续留在白名单里
  （进了白名单，反向检查就再也不会为它们报 🟡）。
- **判级**：非白名单的野文件 → 🟡（报告里列前 8 条 + 总数）；清单缺 `expect` 段时**显式报
  "未生效"**（不许静默跳过 —— 那等于这条检查从没上线而报告还是绿的）。
- 判级与白名单是纯函数（`reverse_drift_judge` / `reverse_drift_allowed`），
  `tests/test_reverse_drift.py` 守着，含**逆测**：合成野文件必须报警、白名单项必须不报警。

```bash
# 业务机（开发机跑）：部署采集端 + 清单，并自证双端 md5
python scripts/deploy_python.py scripts/ops/ops_check.py scripts/ops/store_alerts.py
#   （deploy_python 会自动 --update 清单 —— 含 expect 段 —— 并一起下发）

# 只看这一段（巡检每小时跑的就是它；jq 不在就直接看 JSON 里的 reverse_drift）
ssh vibedollar "/opt/vibedollar/venv/bin/python /opt/vibedollar/ops/ops_check.py" \
  | python -c "import json,sys; print(json.dumps(json.load(sys.stdin)['reverse_drift'], ensure_ascii=False, indent=1))"
```

### 运维机同步（2026-09-18 补 —— 唯一没有 CI 的机器，实测漏同步过一次）

运维机 `/opt/vibedollar-ops/` **不在任何 CI 流水线里**（`.github/workflows/deploy.yml` 只发业务机），
所以运维侧文件**必须手工/脚本同步**。漏同步的实测后果（2026-09-18）：运维机 `inspect.py`
还是旧渲染，巡检报告里**看不到** `scope_placed` / `scope_dirty` 与阶段6 的 rules 腿新指标
—— 数据其实一直采着（业务机 `ops_check.py` 早就吐这四个数），只是**没人渲染**。约定：

- **HOST 固定业务机**：`inspect.py` 只 SSH 业务机（`ssh vibedollar`）跑
  `/opt/vibedollar/ops/ops_check.py`；运维机本地那份 `ops_check.py` 只是**参考副本**，
  但它在 `deploy_to_ops.sh` 的 `FILES` 清单里，所以**一起同步**（两份别分叉）。
- **一条链（从开发机）**：

```bash
# ① 开发机: 两份文件 LF 归一 (仓库工作区可能是 CRLF), 落到临时目录
python - <<PY
import pathlib; d = pathlib.Path("/tmp/ops_stage"); d.mkdir(exist_ok=True)
for n in ("inspect.py", "ops_check.py"):
    (d/n).write_bytes((pathlib.Path("scripts/ops")/n).read_bytes().replace(b"\r\n", b"\n"))
PY
md5sum /tmp/ops_stage/*.py                     # ② 记下本地 LF md5
scp /tmp/ops_stage/{inspect.py,ops_check.py} vibedollar-ops:/tmp/ops_stage/
ssh vibedollar-ops "md5sum /tmp/ops_stage/*.py" # ③ 双端一致才继续
# ④ 在运维机上跑它自带的部署 (备份 + 归一 + md5 + py_compile + 渲染冒烟)
ssh vibedollar-ops "bash /opt/vibedollar-ops/scripts/deploy_to_ops.sh /tmp/ops_stage"
```

- **判据只有 md5**：运维机 `/opt/vibedollar-ops/scripts/` 的 md5 必须等于本地 LF 归一 md5；
  `deploy_to_ops.sh` 的 ④ 段已自动比对（对**归一化后的暂存版**），⑤ 段真跑一次渲染冒烟
  （`send_mail` 被打桩，**不发信**）。
- **验证渲染（与 cron 同一入口）**：
  `ssh vibedollar-ops "cd /opt/vibedollar-ops && . ./.env.agent && python3 scripts/inspect.py --quiet"`
  —— 输出里必须有 `rules 补齐腿 (阶段6):` 与 `scope 复核 (fail-closed):` 两行。
- 业务机侧被 systemd/接力调用的脚本（`scripts/merge_sub_rules.py` 等）**走 `deploy_python.py`**，
  不在这条链里。

### 行尾规则（2026-09-12 实测事故）

仓库在 Windows 上 `core.autocrlf=true` —— 14 支 `*.sh` 里有 **7 支工作副本是 CRLF**
（index 里都是 LF）。CRLF 的 shell 脚本传上 Linux 直接炸：

```
line 8: syntax error near unexpected token `$'do\r''
```

规则：**归一化要在开发机做（生成 LF 副本再传），传完必须核对 md5**。

```bash
# ① 开发机: 生成 LF 副本 (WSL / git-bash 里跑)
sed 's/\r$//' scripts/ops/rotate.sh > /tmp/rotate.lf.sh && bash -n /tmp/rotate.lf.sh
# ② 传 + 核对 md5 (本地 LF 副本 vs 远端)
scp /tmp/rotate.lf.sh vibedollar-ops:/tmp/rotate.sh
ssh vibedollar-ops 'md5sum /tmp/rotate.sh'   # 必须与本地 md5 一致, 再 install
```

⚠️ **别在 ssh 命令行里带反斜杠模式**（2026-09-12 实测被咬）：从 PowerShell 传
`ssh host 'sed -i "s/\r$//" f'` 时，反斜杠被吞成 `s/r$//` → **把每行末尾的 `r` 删掉**
（`cd /opt/vibedollar` 静默变成 `cd /opt/vibedolla`）。远端 `bash -n` 只报"目录不存在"，
看着像路径问题，其实是文件被改坏。**md5 双端一致才是唯一可靠判据**。

`deploy_to_ops.sh` 已把这套做进流程（②阶段在暂存目录里归一化，且 md5 是对**归一化后的
暂存版**比对，并打印"源里哪些文件是 CRLF"，让仓库卫生问题保持可见）。

## 访问现状（2026-09-12 实测）

| 从哪 | 到运维机 43.160.194.26 | 说明 |
|---|---|---|
| 开发机（本会话） | ✅ **`ssh vibedollar-ops`** | 已写入 `~/.ssh/config`：`Host vibedollar-ops` / `HostName 43.160.194.26` / `User ubuntu` / `IdentityFile E:\WorkBuddy\2026-07-20-14-46-37\sg_key.pem`（owner 提供的密钥；`root` 不可用） |
| 业务机 214.151 | ❌ 无路 | 业务机 `~/.ssh/` 只有 `vibedollar_publish_ed25519`（发布用），无 config、known_hosts 里也没有运维机 —— 设计上也**不需要**（业务机不该有运维脚本） |

## 运维机实况（2026-09-12 实测）

```
/opt/vibedollar-ops/
├── scripts/    inspect.py（巡检入口）· ops_check.py（本地参考副本，实际采集跑业务机那份）· backup.sh · rotate.sh
├── agent/      runner.mjs（cron 入口）· stream-deepseek.mjs · AGENTS.md · SOUL.md
├── reports/    巡检报告本地存档
└── .env.agent  SMTP / 路径等环境

crontab（ubuntu）:
  5 * * * *   cd /opt/vibedollar-ops && . ./.env.agent && node agent/runner.mjs inspect
  10 * * * *  … runner.mjs backup-logs
  15 3 * * *  … runner.mjs backup-data && runner.mjs rotate
```

链路：cron → `agent/runner.mjs inspect`（LLM agent 壳）→ 工具调用
`python3 /opt/vibedollar-ops/scripts/inspect.py --quiet` → SSH 业务机
`python3 /opt/vibedollar/ops/ops_check.py`（JSON）→ 渲染报告 → QQ SMTP 邮件 + `reports/` 存档。

> 2026-09-12：把仓库版 `inspect.py`（含新增的「语料接力」段、归属检查、`ratio` 悬空读取修复）
> 装到运维机（旧版备份 `inspect.py.bak_<时间戳>`）。注意运维机那份**比仓库版旧**：
> 它还留着 C-2「词搜腿退役」前的 `words` 心跳判据与 `word_queue failed 占比` 计算块
> （数据源已移除，恒静默）—— 部署仓库版等于把它同步到 C-2 之后的状态。



## `/opt/vibedollar-ops/` 在两台机器上不是一回事（2026-09-12 差点误删的教训）

同名目录，职责不同 —— **清理前先确认是哪台机器**：

| 机器 | 子目录 | 是什么 | 能不能动 |
|---|---|---|---|
| **业务机** `/opt/vibedollar-ops/` | `backups/` | **部署备份**（`deploy_site.sh` 的 `BACKUP_DIR`，site.bak_*.tar.gz 等，554 MB / 38 个） | ❌ 保留（回滚能力） |
| | `git/` | `content_publisher.py` 的**发布仓库检出**（`VIBE_PUBLISH_REPO` 默认 `/opt/vibedollar-ops/git/vibedollar`） | ❌ 保留 |
| | `reports/` | 有人在业务机跑过巡检渲染留下的报告（漂移） | ✅ 可清（2026-09-12 已移走留档） |
| **运维机** `/opt/vibedollar-ops/` | `scripts/` `agent/` | 巡检 + 备份脚本与 agent（**本目录归属表的主体**） | ✅ 这里才是它们的家 |
| | `backup/` | 从业务机拉回的备份（8.8 GB / 8 份每日快照，配额 7 天） | ❌ 保留（运维机的备份役） |
| | `reports/` | 巡检报告本地存档（留存 90 天，见历史） | 按留存策略清理 |

⚠️ 教训：曾打算 `rm -rf /opt/vibedollar-ops`（以为整棵都是漂移），被 root 权限挡下；
一查才发现 `backups/` 是部署脚本的备份目标 —— **同名目录 ≠ 同一职责，先 grep 引用再删**。

## 运维机磁盘（2026-09-12 新增自查）

巡检原先只看业务机磁盘 → 运维机自己 74% 却无人可见。现在 `inspect.py` 每次输出
`## 运维机自身: 磁盘 x% (剩 yG/zG) | 备份 …G/N 份快照 | 最新 dump …`，并在

- 磁盘 `>85%` → 🟡；`>92%` 或可用 `<3G` → 🔴
- 最新 PG dump 超 `36h/72h` 未更新 → 🟡/🔴
- 某份快照的 `pg/` 里有 `>1` 份 dump → 🟡（**拉取未去重的回归哨兵**）

时告警。2026-09-12 首次体检即抓到 🟡「快照内含 7 份 dump」—— 见历史。

## 相关历史

- 2026-09-18：**运维机同步闭环**。运维机 `inspect.py` 停在旧渲染（看不到 `scope_placed` /
  `scope_dirty` / 阶段6 的 rules 腿新指标），根因是**运维机不走 CI**、也没有一条写下来的同步链。
  按上面「运维机同步」一节操作：本地 LF 归一 → `scp vibedollar-ops:/tmp/ops_stage` →
  运维机 `deploy_to_ops.sh`（备份 + md5 + py_compile + 渲染冒烟）→ 双端 md5 自证 →
  用 cron 同一入口 `inspect.py --quiet` 验渲染（报告里出现 `rules 补齐腿 (阶段6):` 与
  `scope 复核 (fail-closed):` 两行）。
- 2026-09-14：**归属漂移根治**（owner："先把业务机多余运维脚本 3 项清理"）。查下来那"3 项"
  其实是 **15 项** —— 两处截断把规模藏小了（`ops_check.py` 的 `_mis[:6]`、`inspect.py` 的
  `_m[:3]`，都只列明细不带总数，现两处都补上总数）。根因是 **CI 整目录下发 `scripts/ops`**
  （见"部署规则"）。修法四件套：① 业务机 15 项移出 → `/opt/vibedollar/backup/legacy_ops_<ts>/`
  （md5 双端核对，不删除）② CI 收窄到 2 个文件 ③ 两处截断补总数 ④ 白名单补
  `export_runlog.py` —— 它曾被误判为多余，而它其实是运维机 `backup.sh` **在业务机执行**的
  （清了会断日志备份链）。
- 2026-09-12：**备份 7× 冗余修复**。`backup.sh` 原来 `rsync` 整个
  `业务机:/opt/vibedollar/data/backups/`（业务机自己的 7 天滚动集）→ 每天快照里又抄一份
  整套 → `backup/data/20260912/pg/` 实测 7 份 dump、8 份快照互相重叠、8.8 GB、日增 ~1.1G、
  可用仅 11G（约 10 天撑爆）。改为**只拉最新一份** dump：运维机自留 7 天快照 = 同样 7 天
  窗口，体积降 ~7 倍；旧的重叠快照按 `KEEP=7` 自然滚出（未来 7 天净回收 ~5.5G），
  **无需人工删**。
- 2026-09-12：**巡检报告留存 90 天**（`rotate.sh` 新增，按 `health-YYYYMMDD-HHMM.md`
  文件名判龄，非标准命名不动）。原先只增不减，实测已 516 个（4.2 MB —— 是整洁问题不是
  磁盘问题，日增 ~24 个）。
- 2026-09-12：运维机清理：`dbg*.mjs` ×12、`scripts/inspect.py.bak_*` 6 → 2（留最新两个），
  备份 tar `~/ops_junk_20260912_134112.tar.gz`（可回滚）。
- 2026-09-12：业务机清理（3 份 `inspect.py` 副本 + 6 个无人引用的僵尸 + 重复副本 + `.bak` 垃圾），
  备份在 `/opt/vibedollar/backup/ops_cleanup*_20260912_*.tar.gz`；顺带消除了
  `scripts/inspect.py` 对标准库 `inspect` 的遮蔽（此前害得 `python scripts/xxx.py` 必崩）。
- 2026-09-12：`ops_check.py` 曾出现"业务机 `ops/` 与 `scripts/ops/` 两份不同源"（差 19 行），
  巡检跑的是 `ops/` 那份 → 我修在 `scripts/ops/` 的完整性检查没进巡检。现规定业务机只留一份。
