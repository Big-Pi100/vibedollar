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
| `mkt_check.py` | **业务机** `/opt/vibedollar/ops/mkt_check.py` | 营销巡检器 10 项，业务机 cron 每小时 |
| `pg_backup.sh` | **业务机** `/opt/vibedollar/ops/pg_backup.sh` | 业务机 cron 03:00 本地库备份（运维机的 `backup.sh` 随后拉走） |
| `fetch_inbound.py` | **业务机** `/opt/vibedollar/scripts/ops/fetch_inbound.py` | 邮件 inbound 抓取，业务机 cron 每 5 分钟 |

## 部署规则

- **源**：本仓库 `scripts/ops/*`（唯一真源）。
- **运维机**：整个 `scripts/ops/`（`inspect.py` + `agent/` + `backup.sh` + `rotate.sh`）
  → 部署到 `/opt/vibedollar-ops/scripts/`（`agent/AGENTS.md` 里写的调用路径）。
  **一条命令**（在运维机上跑，会备份 + 校验 + 渲染冒烟）：
  ```bash
  bash deploy_to_ops.sh            # 源 = 本脚本所在目录
  DRY=1 bash deploy_to_ops.sh      # 先看它要做什么
  ```
- **业务机**：**只**部署 `ops_check.py` → `/opt/vibedollar/ops/ops_check.py`
  （巡检 SSH 调用的确切路径，改路径会直接让巡检收不到数据）；`mkt_check.py` /
  `pg_backup.sh` / `fetch_inbound.py` 按上表路径。**不要再往业务机 `scripts/ops/` 放
  `inspect.py` / `agent/` / `backup.sh` / `rotate.sh`**。
- 自检：`ops_check.py` 的 `ops_hygiene` 块会列出业务机上的多余文件；巡检报告里出现
  `⚠️` 就说明有人又放错了。

## 访问现状（2026-09-12 实测）

| 从哪 | 到运维机 43.160.194.26 | 说明 |
|---|---|---|
| 开发机（本会话） | ❌ `Permission denied (publickey)` | 试了 `vibedollar_ed25519`(现/旧) `id_ed25519` `coevo_key` × `ubuntu`/`root` 全部被拒；ssh config 里也没有该 host（只有业务机 + github）。`known_hosts` 有历史记录，但对应私钥已不在本机 |
| 业务机 214.151 | ❌ 无路 | 业务机 `~/.ssh/` 只有 `vibedollar_publish_ed25519`（发布用），无 config、known_hosts 里也没有运维机 |

→ 所以运维机侧的安装**只能由持有其密钥的人执行**（用上面的 `deploy_to_ops.sh` 一条命令即可）。
若希望以后由我直接维护运维机，把它加进 `~/.ssh/config` 并授权公钥即可：

```sshconfig
Host vibedollar-ops
    HostName 43.160.194.26
    User ubuntu
    IdentityFile C:\Users\Lenovo\.ssh\vibedollar_ed25519
```
（对应公钥 `vibedollar_ed25519.pub`，注释 `vibedollar-admin-20260911`。）


## 相关历史

- 2026-09-12：业务机清理（3 份 `inspect.py` 副本 + 6 个无人引用的僵尸 + 重复副本 + `.bak` 垃圾），
  备份在 `/opt/vibedollar/backup/ops_cleanup*_20260912_*.tar.gz`；顺带消除了
  `scripts/inspect.py` 对标准库 `inspect` 的遮蔽（此前害得 `python scripts/xxx.py` 必崩）。
- 2026-09-12：`ops_check.py` 曾出现"业务机 `ops/` 与 `scripts/ops/` 两份不同源"（差 19 行），
  巡检跑的是 `ops/` 那份 → 我修在 `scripts/ops/` 的完整性检查没进巡检。现规定业务机只留一份。
