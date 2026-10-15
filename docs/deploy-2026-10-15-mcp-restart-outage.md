# mcp_server.py 部署记录 + 发现「重启 95 秒停机 & 部署脚本假绿」

> 日期：2026-10-15 18:38–18:40　｜　指令：owner「部署」
> 部署物：`vibedollar_v2/mcp_server.py` + `vibedollar_v2/pipeline/product_match.py`（词表体检 / 零命中词上报）
> 方式：`scripts/deploy_python.py`（正式路线：LF 归一 → 上传 → 备份 → 安装 → 刷清单 → 重启 → 自证）

---

## 一、部署 ✅ 成功

| 项 | 值 |
|:--|:--|
| 备份 | `/opt/vibedollar/backup/deploy_20261015_183809/` |
| `mcp_server.py` | 线上 = 仓库 = `a3431865dc274b80f4ca0190da78c755`（+105,117 B） |
| `pipeline/product_match.py` | 线上 = 仓库 = `22fc19a8c802799217f53b900d619bc5` |
| 清单刷新 | 自动（`mcp_server.py` 在 `systemd-scripts.json` 内），已同步到业务机 |
| 漂移自证 | **69 条：漂移 0 / 不可执行 0 / 缺失 0** ✅ |
| 服务 | `mcp-server` `v3-backend` `cloudflared` = **active** ✅ |

**新代码上线核验**（用部署后的代码真实调用）：

```
keyword_health 可用: True
KW_PLAYBOOK 键  : ['bad_examples','good_examples','good_examples_short',
                   'proven_styles','rules','templates','why']
sub 461 → 0.70s  keywords_weak  零命中 11/31  corpus=≥2000
sub 278 → 0.91s  ok             零命中 0/19   corpus=≥2000
```
挂载点 3 处（`vibe_keyword_add_batch` / `vibe_keywords` / `vibe_sub_health`），
MCP 端点 `initialize` **HTTP 200 / 3.5ms**。
（461 已从 24 词涨到 31 词 → 11/31 = 35.5% → `keywords_weak`，判级跟着真实数据走 ✅）

---

## 二、🔴 但这次重启造成了 **95 秒 MCP 停机**

### 2.1 时间线（一手日志）

```
18:38:25  systemd: Stopping mcp-server.service ...
18:38:25  python: INFO: Shutting down
18:38:25  python: INFO: Waiting for connections to close. (CTRL+C to force quit)
18:38:26  python: ERROR: ASGI callable returned without completing response.
18:38:26  python: INFO: Waiting for application shutdown.      ← 此刻起已不可用
   ……（89 秒静默）……
18:39:55  systemd: State 'stop-sigterm' timed out. Killing.
18:39:55  systemd: Killing process 183783 (python) with signal SIGKILL
18:39:55  systemd: Failed with result 'timeout'.
18:39:55  systemd: Started mcp-server.service
18:40:00  python: Application startup complete. Uvicorn running on 127.0.0.1:8769
```

**⇒ 18:38:26 → 18:40:00 ≈ 94 秒不可用。**

### 2.2 ⚠️ 我一度写「有真实用户请求失败」——**该结论是错的（已更正）**

> **更正记录（2026-10-15，owner 质疑后核实）**
> 本节初版标题是「**真实用户请求确实失败了**」。**这个结论不成立**，两处错：

**错误 1：把 Cloudflare 边缘 IP 当成了客户端 IP**
初版依据是 `cloudflared` 日志里的 `dest=https://mcp.vibedollar.net/mcp`，我据此写了"来自公网的真实请求"。但同一行里的
`ip=198.41.200.63 / 198.41.192.227 / 198.41.200.73`，**`198.41.128.0/17` 是 Cloudflare 自己的 anycast 段** ——
这个字段是 **CF 边缘节点地址，不是客户端地址**。⇒ **该日志根本无法证明来源**，`dest=` 只能说明"这个 URL 被访问过"。

**错误 2：数错了**
不是「**10 条**请求」，而是 **5 个请求 / 10 行日志**（cloudflared 每个失败请求打 2 行：`event=1` 报错 + `event=0` 报 dest）。

**停机窗口的真实请求（逐项对账后）**：

| dest | 次数 |
|:--|--:|
| `/mcp` | 3（含 1 次 `unexpected EOF`） |
| `/favicon.ico` | 1 |
| `/favicon.ico?v=2.0` | 1 |

**「有没有真实用户」——查业务层，答案是没有**：

| 事实 | 证据 |
|:--|:--|
| **最近 7 天无任何新用户注册** | `product_subs` 近 7 天唯一新增 = **id=461**（2026-10-15 17:11:37），其 key `vibedollar_cfbd8771…` **是 owner 自己的测试账号**（09-11 就在用，共 4 个产品） |
| 全部 34 个 api_key 均可追溯为我方 | `mkt_01..10` / `b_line` / `comp_01` / `e2e_v3_test` 是 cron 与测试；另有 20 个是 2026-09-24 11:29:42 **同一秒**批量写入的种子数据 |
| 24h 内 95 次 `400 Bad Request` | **94 次集中在 18:48–18:53** —— 是**我的部署探针 payload bug**（见 §5.3），不是用户 |
| 18:48:51–18:49:39 每 **2 秒** 1 次请求 | `for i in $(seq 1 30); do … sleep 2` —— **我的探针循环**，即所谓"18:50 高峰 112 次"的来源 |

**⇒ 本次停机期间没有真实用户请求失败。** 影响面是「**服务对外不可用 94 秒**」，不是「打挂了别人的请求」。
（`/favicon.ico?v=2.0` 这种形态像浏览器/带 UI 的客户端，7 天内仅此 2 次、且都在停机窗口才被记录，
**无法溯源**，不排除是 owner 自己或扫描器 —— 不做推断。）

### 2.3 ⚠️ 顺带暴露：一个可观测性缺口（新发现）

排查中确认了两件**此前不知道**的事：

1. **我们分不清"谁在请求"**。经 `cloudflared` 转发的请求，在 mcp-server 的 uvicorn access log 里源 IP **一律是 `127.0.0.1`**
   （隧道从本地回环转发），与本地 curl / 探针**完全无法区分**。⇒ 将来有真实用户时，**用户和海量扫描器在同一张表里**。
   **建议**：让 mcp-server 记录 `CF-Connecting-IP`（cloudflared 会带真实客户端 IP）—— 不改这个，等于没有访问分析。

2. **域名已经被外部扫描器盯上**。mcp-server access log 里有**明确的 A2A / MCP 端点扫描**：
   ```
   POST /.well-known/agent.json/  |  /.well-known/agent.json/mcp  |  /sse/  |  /sse/mcp  |  /sse/v1/message%3Asend
   ```
   自 **2026-10-09** 起断续出现（10-09/10/12/13/14/15 多批），全部返回 404/302 —— **无害，但说明域名已进入扫描器名单**。
   另有 `GET / HTTP/1.1 404` **41 次/24h**（含整点后 5 分钟附近的规律性请求，形态待查）。

### 2.4 根因（现状事实，非推测部分已标注）

- `systemctl show` → **`TimeoutStopUSec = 1min 30s`**（90s），`KillMode=control-group`。
  老进程没在这个窗口内自行退出 → 被 SIGKILL。
- uvicorn 已进入 `Waiting for application shutdown`，说明它**不打算再服务**，
  但**进程迟迟不退**（`Waiting for connections to close` —— 存在未关闭的 keep-alive /
  streamable-HTTP 连接；该 unit 同时承载"订阅后台"循环，也可能参与了排空）。
- ⚠️ **是否为每次重启的常态，尚未复测**（复测要再造一次 ~95s 停机，须 owner 同意）。

### 2.5 🔴 更值得修的一条：部署脚本给了**假绿**

`deploy_python.py` 在 `systemctl restart` 之后做"端口真的在听"检查（脚本自注 §3.27 事故：
`is-active` 只说明进程在、不代表在服务）。**但这次它误报了**：

```
   重启: mcp-server v3-backend (rc=0)
   状态: active active
   ✅ mcp-server 端口 8769 在听          ← 假绿
```

原因：**旧进程一直持有 `127.0.0.1:8769` 直到 18:39:55**，所以 `ss -ltn | grep :8769`
在 18:38:2x 立刻就命中 → 检查通过。**而此刻服务实际已经不可用**（cloudflared 正在
`connection refused`）。脚本随后打印「✅ 部署完成」，把一次约 95 秒的线上中断盖住了。

> 这与脚本自己写的教训是同一类（"`is-active` 只说明进程在"）——
> 只是这次换成了"端口在听 ≠ 服务可用"。**= 典型的假绿**。

### 2.6 建议（待 owner 拍板，未改任何代码）

| # | 方案 | 说明 |
|:-:|:--|:--|
| **A** | **部署脚本加"真在服务"探针** | 重启改为：① 等 `systemctl show -p NRestarts/ActiveEnterTimestamp` 确认是**新实例** ② 再打一次 **`initialize` 握手**（HTTP 200 + serverInfo）才算成功；顺带记录停机时长并在 >30s 时告警 |
| **B** | **缩短停机窗口** | ① 给 unit 加 `TimeoutStopSec=15`（现在 90s 干等）② 或先 `systemctl kill -s SIGKILL` 再 start（跳过排空）③ 或给 uvicorn 加优雅停机钩子主动关闭长连接 |
| **C** | **降低暴露面** | MCP 是**对外服务**，重启必然中断；考虑"不停机部署"（起新端口 → 切 cloudflared ingress → 停旧进程） |
| **D** | 复测确认常态 | 择低峰期再重启一次，量出停机分布（供 A/B 定阈值） |

**优先级建议**：**A + B①** 立刻做（都小、且直接消除"假绿"和"90 秒干等"）；C 作为中期目标；D 用于校准。

---

## 三、本轮新增的一处环境事实（供以后用）

**`deploy_python.py --check-only` 在本机（Windows）会失败**：

```
读取线上失败: bash: -c: line 1: unexpected EOF while looking for matching `"'
```

**根因**：`check_only()` 把所有文件拼成**一条** ssh 命令，实测**长度阈在 8KB 附近**：

| 文件数 | 命令长度 | 结果 |
|--:|--:|:--|
| 30 | 7,684 | ✅ rc=0 |
| **40** | **10,152** | ❌ `unexpected EOF` |
| 47（`vibedollar_v2` 全量） | 11,816 | ❌ |

- 与"引号转义"**无关**（已用最小用例证伪：`echo "A"` / 含 `tr -d "\r"` 的片段都正常）。
- **只影响 `--check-only` 全范围**；**部署路径不受影响**（它用的是短命令 + scp，本轮已跑通）。
- 绕过方式：`--scope` 给**逗号分隔的具体文件**（本轮就是用它拿到比对结果的）。

> 建议（小）：`check_only()` 改为**先 `cat` 一份清单再在远端循环**，或分批（每批 ≤20 个文件）。

---

## 四、纪律提醒（部署脚本自己提的）

```
⚠️  vibedollar_v2/mcp_server.py 有未提交改动 —— 线上会领先仓库, **请部署后立刻提交**
⚠️  vibedollar_v2/pipeline/product_match.py 有未提交改动 —— 同上
   清单刷新 (mcp_server.py 在清单内) — **记得和代码同一次提交**
```

**⇒ 仓库现在有一批未提交改动，其中 `scripts/systemd-scripts.json` 必须与代码同一次提交**
（否则下次巡检 §13 报假 🔴）。本会话累计未提交：`ops/pg_backup.sh`、`scripts/ops/{domestic_check,inspect,ops_check,store_alerts}.py`、
`scripts/systemd-scripts.json`、`tests/*`、`vibedollar_v2/{mcp_server.py,pipeline/product_match.py}`。

---

## 五、A + B① 已实施并验证（owner「同意你的建议」，18:44–18:56）

### 5.1 B① `TimeoutStopSec=15` ✅

| 项 | 值 |
|:--|:--|
| 仓库副本 | `deploy/mcp-server.service`（顺带**与线上对齐** —— 线上多 `Environment=VIBEDOLLAR_DB=…`，仓库副本早已漂移） |
| 生产 | 备份 `/etc/systemd/system/mcp-server.service.bak_20261015_184745` → 安装 → `daemon-reload` |
| 生效核验 | `TimeoutStopUSec = 15s`（原 `1min 30s`）；**MainPID 未变、服务 active = 零停机生效** |
| 未受影响 | `ExecStart` / `Environment` / drop-in `pg.conf` 均完好；diff 只有注释 + 那一行 |

**效果实测（两次真实重启）**：

| 次 | 停机 | 说明 |
|:--|--:|:--|
| 18:38（改前） | **95s** | SIGTERM → 90s 超时 → SIGKILL |
| 18:48（改后） | **8s** | 无 `Killing` 行 → 干净退出（当时无长连接） |
| 18:54（改后） | **3s** | 同秒停、3 秒 ready |

**⇒ 关键认知修正**：90s 卡顿**不是每次都会发生** —— 取决于当时有无未关闭的长连接。
`18:48:34 Waiting for application shutdown → 18:48:40 Started`（6s）与 `18:54:44 → 18:54:44`（同秒）
都说明"无长连接时它其实退得很快"。`TimeoutStopSec=15` 的价值是**把最坏情况封顶在 15s**
（而不是"每次都省 90s"）。

### 5.2 A 部署脚本「真在服务」探针 ✅

`scripts/deploy_python.py` 现在**三证齐全**才算就绪：

```
   ✅ mcp-server 端口 8769 **真在服务** (MCP initialize 200 + serverInfo, 远端 0s)
   ✅ v3-backend (无 --port, 按 is-active 判)
   ✅ mcp-server 新实例 (MainPID 171723 → 175177)
   ✅ v3-backend 新实例 (MainPID 171683 → 175171)
   停机时长: 约 0s (远端重启 0s + 真就绪探测 0s; **不含** SSH 往返)
```

① 端口在听 ② **MainPID 变了**（新实例证明）③ MCP `initialize` **200 + 响应含 serverInfo**。

### 5.3 过程中我自己踩的 3 个坑（都已修 + 加守卫）

| # | 坑 | 症状 | 修法 |
|:-:|:--|:--|:--|
| 1 | 探针 payload **手写拼接漏了一个引号**（`"capabilities":{},clientInfo`） | 远端 JSON 非法 → curl 恒返 **400** → 把"服务 8 秒就绪"**误报成未就绪** | 改 `json.dumps` 生成；守卫 **1aj.j/1aj.k**（真 `json.loads` 一遍） |
| 2 | 探针超时用 `exit 3` | `run_remote` 对非零 rc **重试 3 次** → 一次 60s 超时被放大成 **229s** | 无论成败都 `exit 0`，只用 stdout 标记；守卫 **1aj.h** |
| 3 | 停机时长**在本机计时** | 同一台机真停 **3 秒**，本机却报 **41 秒**（把 SSH 往返算进去了）→ 每次部署都误报 🟡 = 噪声 | 计时改**远端** `date +%s`；守卫 **1aj.f/1aj.g** |

> 坑 3 尤其值得记：**一个每次都会响的告警等于没告警** —— 和之前
> 「单日删除量>50 万每天必响」「水位 52.9% 每天必 🟡」是同一个毛病。

### 5.4 顺带修：`--check-only` 的 8KB 上限 ✅

`check_only()` 改为**分批**（每批 20 个文件）。修复后实测默认全范围：

```
比对 100 个文件: 一致 100 / 漂移 0 / 线上缺失 0
```
（修复前 47 个文件的 `vibedollar_v2` 全量直接 `unexpected EOF`。）

### 5.5 验证

- `tests/test_doc_contract_guards.py` **ALL PASS（689 项）** —— 其中 1aj 段从 4 条扩到 **13 条**，
  并**按原意重写**（原 1aj.b/1aj.c 钉的是 `LISTEN_OK`，而那个机制正是本次被推翻的假绿来源）
- `test_keyword_health` 33/33 · `test_store_alerts` 49/49 · `test_pool_phase_flags` 58/0/3
- 端到端：真实部署两轮全绿（探针识别正确、停机计时正确、漂移 0）
- `/opt` 两次重启后均 `active`；握手 **HTTP 200 / 2.6–4.1 ms**

### 5.6 仍未做

- **方案 C（不停机部署）**：起新端口 → 切 cloudflared ingress → 停旧进程。这是**根治**，
  能让部署**零中断**；当前 A+B① 只是把中断从 ~95s 压到 ≤15s+启动。
- 进程**主动**响应 SIGTERM（uvicorn 现在会等长连接，这是 90s 卡顿的根因之一）。

---

## 六、方案 C 已实施：**MCP 部署零中断**（owner「做」，19:02–19:13）

### 6.1 实现路线（比原提案更干净）

原提案是"新端口 → 切 cloudflared ingress → 停旧"。调研后换成了**更好的路**：

| | 原提案（切 cloudflared） | **实际实现（SO_REUSEPORT 保活实例）** |
|:--|:--|:--|
| 端口 | 蓝绿两个端口 | **同端口**（SO_REUSEPORT） |
| cloudflared | **每次部署都要重启**（~1s 瞬断） | **完全不动** |
| 端口切换媒介 | 改 config.yml + 重启 cloudflared | 不需要 |
| 停机 | ~1s（cloudflared 重连） | **0** |

**为什么原提案不够好**：cloudflared 是本地 config、没有热重载 ⇒ 每次部署都要重启它 ⇒ 仍有 ~1s 瞬断，
而且"零中断"名不副实。SO_REUSEPORT 让两个实例**同时绑 8769**，内核按连接哈希分流 ⇒ 真零中断。

### 6.2 三个关键技术事实（都已实测，不是推测）

1. **mcp-server 是纯 HTTP 服务，无后台写入循环** ⇒ **两实例并存安全**。
   源码 `main()` 明写「V2 job_queue 后台停用, 由独立 v3-backend 服务接管」；`while True` 那个是
   `_admission()` 的 async 准入限流轮询，不是后台任务。
2. **`uvicorn --fd` 不能用**：其实现写死 `socket.fromfd(fd, AF_UNIX, SOCK_STREAM)` —— **只支持 unix socket**。
   正路是 `uvicorn.Server(cfg).run(sockets=[sock])`：uvicorn 分支 `if sockets is not None:` 会
   **直接用传入的 socket**（`loop.create_server(..., sock=sock)`），自己不 bind。
3. **SO_REUSEPORT 在生产内核可用**（实测两个 socket 同绑 127.0.0.1 成功）；`systemd-run 255` 可用。

### 6.3 部署流程（`deploy_python.py` 自动）

```
① 读 unit 的 ExecStart（**不另抄一份** —— 抄必漂移）→ 用 systemd-run 起"保活实例"(transient unit, 同端口)
② 等保活实例真握手 (MCP initialize 200 + serverInfo)
③ systemctl restart 主 unit            ← 旧的停/新的起，全程保活实例在服务
④ 等主 unit 真就绪 (三证齐全 + 新 PID∈端口属主)
⑤ 停保活实例 (--collect 自动回收)
```

**保活实例起不来就自动回退**普通重启（有停机，但绝不比改动前差）—— 实测回退路径：
`OSError: [Errno 98] Address already in use`（因为当时老进程还没设 SO_REUSEPORT）→ 检测到 → `reset-failed` → 正常回退。

### 6.4 🔴 加了第 4 条就绪判据，专防这一路的**新假绿**

有了保活实例，**只打握手会假绿** —— 新实例 `bind` 失败也照样 200（是保活实例答的）。
所以追加：**新 MainPID 必须出现在 `ss -ltnp` 的端口属主里**。

```
   ✅ mcp-server 新实例 (MainPID 181921 → 184340)
   ✅ mcp-server 确在监听 127.0.0.1:8769 (属主含 184340)
```

### 6.5 实测效果：**公网零中断**

| 口径 | 18:38（改前） | 19:11（蓝绿） |
|:--|--:|--:|
| **cloudflared `connection refused`** | **8 行日志 / 4 个请求**（来源不可溯源，见 §2.2） | **0 行** |
| cloudflared 侧告警 | 有 | **无** |
| 停机时长 | 约 95s | **对外 ≈0**（主 unit 重启 0.2s，保活实例顶着） |

保活实例已自动回收（`systemctl list-units 'mcp-keepsv*'` → 0 条）；8769 属主回到只剩主实例。

### 6.6 顺带修的两处度量缺陷

| 缺陷 | 现象 | 修法 |
|:--|:--|:--|
| 本机计时 | 真停 **3 秒**报成 **41 秒**（含 SSH 往返）⇒ 每次部署误报 🟡 | 计时挪到**远端** |
| 秒级取整 | 真停 **2 秒**报成 **0 秒**（19:09:01→19:09:01） | 改 `date +%s%3N` **毫秒** |

### 6.7 验证

- `tests/test_doc_contract_guards.py` **ALL PASS** —— 1aj 段再扩（新增 1aj.n/n2/o/p/q/r/s/t）
- `test_keyword_health` 33/33 · `test_store_alerts` 49/49 · `test_pool_phase_flags` 58/0/3
- 两次真实部署实测：**先测回退路径**（老进程无 SO_REUSEPORT → 自动回退，正常完成），
  **再测蓝绿路径**（保活实例接管，`connection refused` = **0**）
- 纪律写进 `docs/core/08-incidents-conventions.md` **§3.43**

### 6.8 生产改动清单（都已备份）

| 对象 | 改动 | 备份 |
|:--|:--|:--|
| `/etc/systemd/system/mcp-server.service` | `TimeoutStopSec=15` + ExecStart 加 `--reuse-port` | `.bak_20261015_184745`、`.bak_reuseport_20261015_190654` |
| `vibedollar_v2/mcp_server.py` | `--reuse-port`（SO_REUSEPORT 绑定 + sockets 传参） | `backup/deploy_*/` |
| `scripts/deploy_python.py` | 保活实例 + 第 4 条判据 + 自动回退 + 远端毫秒计时 + 分批 check-only | 本地工具，不入生产 |

> ⚠️ **迁移注意（只此一次）**：SO_REUSEPORT 要求**同端口所有 socket 都设了它**。
> 所以第一次必须让老进程先带上 `--reuse-port`（本次是一次普通重启），之后每次部署才走零中断路径。
> 若将来有人把 `--reuse-port` 从 unit 里去掉，蓝绿会自动降级为普通重启（脚本有回退，不会报假成功）。


