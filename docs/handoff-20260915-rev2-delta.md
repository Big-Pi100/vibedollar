# 交接·修订版 delta（2026-09-15 16:4x，P0-P2 于 17:2x 更新）— 叠加在 `session-handoff-20260915.md` 之上

> **用法**：先读 `docs/session-handoff-20260915.md`（含他人补的 §七 工具链/接线落地），
> **再读本文件** —— 它以**最新状态**为准，覆盖旧版里过时或错误的部分。**不重复旧版已有的内容。**
> 只写实测事实；未验证标 `(未验证)`；**不含任何口令/密钥值**。

---

## A. 最新状态（16:3x 实测 + 17:2x P0-P2 完成，覆盖旧版）

| 项 | 值 |
|---|---|
| 服务 | **7/7 active**（`mcp-server` `v3-backend` `internal_api` `pool-phase` `vibedollar-creem` `ops-server` `cloudflared`；P0 重启 4 个后 `NRestarts` 全 0） |
| `sub_catalog` | 95,217 行 · `rules_json` 100% · `structured` 100% |
| LLM 精提取 | 1,142 个"产品用到的 sub"；其余为确定性口径 |
| 全库门槛 | `min_account_age_days 201` / `min_karma 324` / `selfpromo_ratio_pct 108` / `scope 498`；`min_comment_karma` 与 `negative_karma_moderated` = **0**（细则维度确定性抽不到） |
| 触达接线 A/B/C | **已完成**（`cd7bade`；live 131/131、prepush 9/9、`app.js?v=20260915a`） |
| PG 口令 | **已轮换**（2026-09-15 16:22，新口令 32 字符，新凭据直连 PG 验证通过） |
| `db.py` | 明文兜底已移除（`4b9fe3a`）；缺 `VIBEDOLLAR_PG_DSN` 只给占位符 + 告警，**永不恢复真值** |
| systemd 凭据面 | **0 处内嵌 DSN**（P0 清理后实测；全机 `EnvironmentFiles` + 所有 `*.service.d/*.conf` 已枚举） |
| 仓库明文 DSN | **0 处**（P1；改写前实测 **301** 处） |
| 扫描规则 | **4 组**（P2；原 3 条正则之外新增 DSN 内嵌凭据 / `sk-` / docs 连接串样例） |

**旧版里已过时/错误的（以本条为准）**：
- 旧版说"触达接线未开始" → **已完成**；
- 旧版说"值只在服务器 .env / ssh / cloudflared" → **PG 口令曾在仓库**（`db.py:19`，`4b9fe3a` 已移除，git 历史仍在）；
- 旧版说"secret-scan 通过 = 无明文凭据" → **错**：当时只有 3 条正则（`vibedollar_[0-9a-f]{32,}` / `TEST_TOKEN=` / `BEGIN … PRIVATE KEY`），**不覆盖 DSN/`sk-`**（P2 已补，见下）；
- 旧版说"`/tmp` 只有 3 个文件" → 实际 **2,088 个 / 34 MB**，其中 **549 个含 DSN 明文**、360 个提到 `VIBEDOLLAR_PG_DSN`；`sk-` **0 命中**；
- 旧版说 `VIBEDOLLAR_DB_MODE` 存在 → **半对半错**：2026-09-06 大清理只让**主 DB 抽象**（`vibedollar_v2/pipeline/db.py`）恒 PG，
  但**该变量仍被 3 个生产路径读取**（`internal_api.py:214/416`、`creem_payment/subscriptions_store.py:29,53`、`scripts/reconcile_creem.py:51`），
  充当"PG / 否则**静默回落 SQLite**"的闸门 → **所以 P0 保留它，不可当死配置清理**（详见轮换单 §0.1 的更正）。

---

## B. 下一步

### P0 ✅ 已完成（判定 + 清理 + 重启验证，2026-09-15 17:0x）

**判定结果**（md5 比对，全程不打印值）：3 个 drop-in（`mcp-server` / `v3-backend` / `internal_api` 的 `pg.conf`）
**以及** `pool-phase.service` 单元文件自身，**4 处都带轮换前的旧口令**；主 `.env` 与 `creem_payment/.env` 是新值。

**关键结论（比"删掉旧值"更重要）**：**`EnvironmentFile=` 在 exec 期应用，覆盖 drop-in 的 `Environment=`**。
实测这 4 个服务的**运行进程持有的都是新值** —— 所以这些 drop-in 是**静默**的：不会像 creem 那样立刻炸
（creem 当时**根本没有** `EnvironmentFile=`，旧值就是它唯一的来源）。这正是它危险的地方：不报错、不被发现，
直到某天 `EnvironmentFile=` 缺失或被删 —— 届时它会拿着已作废的口令静默接管，重演 creem 的崩溃循环。

**处置**：只删掉每条 `Environment=VIBEDOLLAR_PG_DSN=` 行，**保留** `Environment=VIBEDOLLAR_DB_MODE=postgres`
（主 `.env` 里**没有**这个变量；删整份 drop-in 会让服务丢掉 PG 模式）→ `systemd-analyze verify`
→ `daemon-reload` → 逐个重启 4 个服务 → 验证。

**验证**：4/4 active 且 `NRestarts=0`；`systemctl show -p Environment` 中 DSN 已消失；
进程 DSN 仍为新值（现在**只**来自 `EnvironmentFile`）；PG 认证失败计数 **64 → 64**（无新增）；
关键读路径 `sub_catalog` = 95,217 不变；本地端口与公网探测与重启前逐项一致。

备份：`/opt/vibedollar/backup/p0_dropins_20260915_170132/`（4 个原始文件，可回滚）。

**副作用说明**：`pool-phase` 重启时正在跑 `sub_catalog --scan`，重启后按游标文件幂等续跑。
该阶段当前卡在 ArcticShift **HTTP 422** 重试循环（上游接口问题，与本次改动无关）→ 见 P4。

> 复现教训：判"服务为什么 active"必须读 `/proc/<MainPID>/environ`（或等价的实测），
> **不能**只看 `systemctl show` —— 后者输出的是"合并后的 Environment= 指令"，不等于进程真实环境。

### P1 ✅ 已完成（仓库工作树：301 处 → 0）

- **计数修正**：全仓实测 **301** 处（旧文写 290 是 grep 截断前的下限）。口径说明（重要）：
  `grep -oE` 的 301 是**出现次数**、含 untracked 的 `_tools/_stage` / `_gn` / `p3work` / `out`；
  而 `git grep`（门禁口径，只扫 tracked）改写前是 **69 个文件 / 82 行**，其中**真凭据 61 个文件 / 66 行**。
  两部分都改了：tracked 侧用精确改写，untracked 侧用批量改写（后者不进 git，纯粹是清工作区）。
- **口径**（按轮换单）：python 用 `os.environ["VIBEDOLLAR_PG_DSN"]`（**缺则报错，不兜底**）；
  shell 用 `${VIBEDOLLAR_PG_DSN:?...}`；测试库走 `VIBEDOLLAR_TEST_DSN`，未给时由主 DSN **换库名推导**。
- ★`scripts/ops/ops_check.py`（在 systemd 清单里）改完**已同次跑** `check_systemd_scripts.py --update`
  → `scripts/systemd-scripts.json` 的 md5 同步更新（**清单必须与线上文件一起部署**，否则 §13 巡检报漂移）。
- `deploy/pool-phase.service` 与线上同步删行；`deploy/mcp-server.service` 注释里的样例改成不含形态的写法；
  `docs/archive/.../migrate_sqlite_to_pg.py` 与 `tests/*` 的示例改为环境变量名；
  `scripts/run_tests.sh` 的测试 DSN 改为"由主 DSN 换库名推导"（不再内置口令）。
- `vibedollar_v2/pipeline/db.py` 的"必然连不上"占位符改成**不含 userinfo** 的形态（`.invalid` 主机），
  这样它既照旧必然失败，也不会命中新扫描规则。
- **校验**：131 个 `.py` `py_compile` 全过；123 个 `.sh` `bash -n` 全过（在业务机上验，本地无可用 bash）；
  改写后全树复扫 **真凭据 = 0**。
- 注：批量改写的 255 个文件顺带做了 **LF 归一**（原为 CRLF/LF 混合；仓库部署纪律本就是"绝不带 CRLF 上线"）。
  其中 `_tools/` **顶层**有 130 个是 **tracked**（会进本次提交；`_tools/_stage` / `_gn` / `p3work` 等子目录是 untracked）。
- **未做（留待 owner 定）**：untracked 的 `_tools/` 会话残留**没有删除**（不替别人删工作）；
  若要清，建议整目录归档而非逐个删。

### P2 ✅ 已完成（扫描规则扩到 4 组）

`scripts/prepush_check.py` 第 9 项 + `.github/workflows/secret-scan.yml` 同步扩为：
1. tokens / 私钥（既存三条）；
2. **DSN 内嵌凭据**：形如 `<scheme>://<user>:<不少于 6 字符的口令>@`；
3. **模型 key**：`sk-[A-Za-z0-9_-]{20,}`；
4. **docs/ 里连"连接串形态"的样例都不许写**（占位/脱敏也不行；只扫 `docs/`）。

**不再自命中的做法**（这是上次卡住的点）：规则里的 scheme **写成字符类** `postgre[a-z]*://`，
而不是连写 —— 规则定义处因此不会命中自己；文档/脚本里凡需要提到形态，一律写 `<scheme>://…`
或用变量拼（`SCHEME='postgre'; SCHEME="${SCHEME}sql"`）。
**没有使用任何 allowlist**（按 owner 定调：allowlist 会随文档增长而腐化）。

### P4-2 ✅ 已实施：C6「游标停滞」告警（计划文档 §5.2 第 4 条「可观测」）

`scripts/ops/ops_check.py` 新增**第 14 段** `catalog_c6`（提交 `418c2d7`）：
- **① 有 `sub_catalog --scan` 在跑**（= 正处在 C6 阶段）**但游标文件 3h 未更新 → 🟡**
  "在跑但停滞，疑似上游持续超时/卡死" —— **这条最锋利，正好覆盖本次事故形态**（冻结 2 天无人知）。
- ② 无进程在跑且游标 **7 天**未推进 → 🟡（阈值放宽：接力会在 C2/C2'/P1/P2 停留，C2 单阶段可达一天）。
- 附带回读 `sub_catalog` 行数与游标日期作上下文。

**逆测通过**（不是"看着对"）：把游标 mtime 改成 4h 前 → 立即输出
`{"status":"🟡", ..., "alert":"C6 在跑但游标 4.0h 未推进（停在 2017-12-12）— 疑似上游持续超时/卡死"}`；
恢复 mtime → 回到 ✅。**逐带 `done_at` 版**待第 2 条建表后再补，但"冻结无人知"这个洞已堵上。

### ⚠️ 我在 P1 里引入过一个回归，已修（教训与交接文档 §C.2 同一模式）

- **症状**：把硬编码 DSN 兜底换成"缺则报错"之后，**cron 最小 env / 运维机 SSH 直调**的进程拿不到
  `VIBEDOLLAR_PG_DSN` → `ops/ops_check.py` 库段全空；更糟的是 `db.py` 的告警打在 **stdout**，
  把 ops_check 的"单行 JSON"契约**直接打碎**（这正是"删代码兜底会暴露隐式依赖"）。
- **修法**（提交 `d7c64d7`）：**不把口令写回代码**，而是变量缺失时读**同一份权威真源**
  `/opt/vibedollar/.env`（与 systemd `EnvironmentFile` 同源）；告警一律走 **stderr**。
  覆盖 `db.py`（所有 `db_conn()` 消费方，含 ops_check 13 处）+ `health_check_pg.py` /
  `clean_comment_id_literal.py` / `migrate_wallet_split.py`（直连 psycopg2 的三个）。
- **验证**：`env -i`（**完全无环境变量**）跑 ops_check → stdout **恰好 1 行**合法 JSON、
  库段正常（`hb` 五项齐全、`lead_sent=218`）、stderr 只有一条"已读权威真源"的提示。

### P4-3 ✅ 已实施：分带轮转 + 逐带可观测（计划文档 §5.2 第 2/3 条，提交 `52e90af`/`d81b1d4`）

**为什么做**：增量腿 `--after-latest` **结构上补不了**"门槛放宽后才达标的老 sub"
（实测 24,689 行 100% 属此类）→ 覆盖只能由全量腿按订阅数分带轮转兜住。

**表** `sub_catalog_band_state`（8 带 `50-100/100-500/500-5k/5k-10k/10k-50k/50k-100k/100k-1M/1M+`），
**判据用 `last_progress_at`（推进即刷新），不用布尔 `done`** —— 上游吞吐受限，
"走完一轮"可能长期达不到，布尔会永远 NULL 然后被巡检当故障（owner 提醒）；
`last_pass_done_at` 只在真的走到带末端时写，供人看。

**轮转策略（定死，不再含糊）**：
- **谁推** = 接力 C6 阶段；**推几带** = 每次认领 **1 带**；
- **顺序** = `last_progress_at` 最旧优先（NULL 视为最旧 → **没碰过的带先跑**，这正是补覆盖要的）；
- **撞 422 / 没走完不算完成** → cursor 已持久化，该带下轮被再次选中续跑，**不会饿死其它带**；
- **阶段退出** = 各带 `last_progress_at` 都在 6h 内（`bands_stale_n`）。

**用法**：`sub_catalog --scan --band auto`（认领最旧带）/ `--band <name>` / `--band-list`（看状态表）。
游标从"文件"搬进"表"；旧的 `_sub_catalog_c6.cursor` 值**已迁移**进 `500-5k` 带（没丢 2 天进度），
该文件此后仅作历史留档。

**效果（上线 ~7 分钟实测）**：

| | 死守 500-5k（旧） | 分带轮转（新） |
|---|---|---|
| `sub_catalog` 增速 | **+4 行 / 5 分钟** | **+754 行 / ~7 分钟**（95,330 → 96,084） |

原因很直白：**低订阅带此前是空白**（从来没扫过），每页都是新行；而 500-5k 那一带已接近扫尽、
且受"深游标"限制。轮转把上游的有限额度花在**真正的缺口**上。

**ops_check 第 14 段随之升级**（全局 + 逐带）：
- 全局 = "所有分带里最新一次推进"距今多久（在跑且 >3h → 🟡；未运行且 >7d → 🟡）；
- 逐带 = 某带 24h 未推进 → 🟡，并在 alert 里点名（如 `5/8 个分带 24h 未推进 (5k-10k(从未) …)`）。

> **⚠️ 这里我自己又引入并修掉了一个假阳性**（`d81b1d4`）：分带轮转上线后
> `_sub_catalog_c6.cursor` **不再被写**，而第 14 段原来正是拿"它的 mtime"判活 →
> **3 小时后会永远误报"C6 在跑但游标停滞"**。已把判据改成看带表，旧游标文件降级为
> `legacy_*` 信息字段。**教训同 §C.2b：换了数据源，必须回头检查所有消费者。**
> （这也是把它写进文档的原因 —— 判据与实现分离时，最容易留下这种"观测设施自己坏了"的洞。）

**顺带消除一个陈旧副本陷阱**：`scripts/pool_phase_supervisor.sh` 是**陈旧的 197 行副本**
（线上真身 237 行），而 2026-09-13 的事故正是"用仓库旧副本覆盖线上五阶段真身"。
现已与权威副本 `_tools/pool_phase_supervisor.sh` **逐行同步**（仅多 5 行指向说明），
并在 `docs/sub-catalog-capacity-pull-plan-20260911.md` §4.4.2 更正了路径指引。

**P4-3 追加（2026-09-15 18:2x）**

- **阶段2 加墙钟预算** `C6_MAX_SECONDS`（默认 4h）：单带可能跑很久（blank 带每页都有新行，
  或深带被上游拖慢）→ 无上限时"8 带轮完"会把 P1/P2 饿死（阶段1 吃过同样的亏，见 `WAIT_C2_MAX_ROUNDS`）。
  到点记日志并转下一阶段（不丢状态：带游标已持久化）。
- **根因修掉 `/tmp/*.new`**：`deploy_python.py` 的两条上传路径（代码文件 / 清单）
  末尾都加 `rm -f` —— 之前"清完 /tmp 又会自己长回来"的那个尾巴，现在部署后 `/tmp` 保持干净。
- **§5.2 第 1 条落实**：业务机月度 cron（`sub_catalog --after-latest` 那行）的注释已写明
  "**只捕新建 sub，补覆盖只能靠分带轮转**"（带备份 `/tmp/_cron_backup_*.txt`）；本文件与 delta 亦已写明。
- **逐带"从未走完"作为信息项**（`bands_never_completed`）：**不作告警** —— 按 owner 提醒，
  上游受限时"走完一整轮"可能长期达不到，据布尔判故障必然误报。

**轮转 13 分钟实测**：`sub_catalog` **95,330 → 97,707（+2,377 行）**，
轮转顺序 `50-100` → `100-500` → `5k-10k`，
`bands_stale_24h` 由 6 个降到 **4 个**（轮转正在按设计清掉"从没喂过"的带）。
对照：死守 `500-5k` 时是 **+4 行 / 5 分钟**。

**P4-4（2026-09-15 18:3x，提交 `fb84778`）—— 按 owner 三条决定落实**

1. **`C6_MAX_SECONDS` 的"截断"必须可见**（owner 指出的 C.2 同类风险：预算若只是把
   "静默饿死"换成"静默截断"，等于又造一次看不见的降级）：
   - supervisor 到点落 stamp `/opt/vibedollar/_sub_catalog_c6.budget_hit`
     （内容含 elapsed/max/stale_bands/catalog），**正常完成时删除该 stamp**；
   - 日志措辞与"完成"**显式区分**：`阶段2 因**时间预算到点提前结束(非完成)**`；
   - 巡检第 14 段读它 → `budget_hit_age_h` / `budget_hit_detail`，
     24h 内且仍有带未喂到 → 🟡（**与逐带告警并列**，不互相覆盖）。
   **逆测通过**：植入假 stamp → alert 出现"阶段2 上次因**时间预算**提前结束(非完成) — 0.0h 前;
   仍有 3 个带未喂到"；删除 → 复原。

2. **§12 扩到根目录**（09-13 事故的盲区：`_pool_phase_supervisor.sh` 被 systemd 直接执行却
   从未入库，而 §12 只看 `ops/` 与 `scripts/ops/` 两个目录 → 根目录完全没覆盖）：
   - **不变量**：systemd `ExecStart` 引用的根目录 `.sh/.py` **必须在清单内**
     （否则 §13 比不到它的内容）；
   - **点名**：根目录白名单外的脚本（`extras`）与 C2 时代遗留入口（`legacy`）。
   - 实测：`not_in_manifest=[]` / `extras=[]` / `legacy=[_c2_run.sh, _c2_supervisor.sh, _c2_supervisor2.sh]`
     —— **不产生噪声**，只堵新盲区。

3. **prepush 新增第 11 项：接力看守两份仓库副本必须一致**（owner：删哪一份都不解决"以后还会不会再分叉"，
   要把它变成**可检查的不变量**）。断言 `_tools/` 与 `scripts/` 两份
   `pool_phase_supervisor.sh` 的 **LF 归一 md5 相同**；不一致就在这里红。
   为此两份副本改为**逐字节相同**（原先靠 5 行 NOTE 头区分指向，现改为由本检查 + 文档承载指向信息）。
   **真收敛成一份时，请同一次提交删掉本检查并注明原因**（这句已写进检查的 docstring）。

> **§5.2 第 3 条"走完一轮"：不追**（owner 决定）。上游受限下"走完一整轮"很可能长期达不到
> （实测深游标小页也只有 +4 行/5 分钟）；追它就得去调 `--pages`/调度窗口，等于**跟上游斗**，
> 收益只是把 `bands_stale_24h` 的表观数字变好看。现有姿态更稳：
> **轮转持续循环 + 只有"长期零推进"才告警**，让它自愈（6 → 4 → **3** 已在自愈）。

**P4-5（2026-09-15 18:4x）—— 三个 `_c2_*` 根目录脚本：查证引用后分类处置**

按 owner 决定："**先验引用，再归档或白名单；不要直接删，也不要先加白名单**"。查证（cron / systemd /
接力主脚本 / 启动器 / sweeper / 全机）后，两支分开走：

| 文件 | 查证结果 | 处置 |
|---|---|---|
| `_c2_supervisor.sh`、`_c2_supervisor2.sh` | **有活引用**：`_pool_phase_supervisor.sh` 的 `c2_alive()`（第 70-74 行）按**精确命令行**识别它们。理由（该函数自己的注释）：这个 nohup 看守会在 429 冷却后自己起下一轮，**认不出就会在冷却间隙误判"没人跑"而并跑第二个回填 → 双倍请求**（上游正在限流） | **加白名单**，注释里写明**用途 + 调用方** |
| `_c2_run.sh` | **零引用**（仅其自身头部写着"启动: bash …"） | **归档**到 `backup/legacy_c2_20260915/`（非删除），md5 `71715c43…` 前后一致，附 `MD5SUMS.txt` 写明原因 |

同时**去掉了 `_ROOT_LEGACY` 这个概念** —— 它只会让巡检里长期挂着一条黄字，
"几次之后大家就学会忽略它，比没有检查更糟"（owner 原话）。现在白名单外的**一律进
`extras` → ⚠️**：状态本身就是信号。若 `_c2_run.sh` 哪天又出现，§12 会立刻 ⚠️。

> 一个过程细节值得一提：我的归档守卫第一次**拦住了自己** —— 因为我把"已归档 `_c2_run.sh`"
> 写进了 `ops_check.py` 的注释，于是"全机 grep 引用"命中了那条注释。
> 这恰好说明**守卫本身有效**（它不区分"代码引用"与"我自己的记录"）；把守卫改成排除检查器自身后，
> 才走完归档。**先改代码、再动文件**的顺序也是被这个守卫逼出来的（否则它永远拦着自己）。

### P3 ✅ 已清 `/tmp`（2026-09-15 18:0x，按 "mv → 观察 → 删"）

**数字留档（前后对比）**：

| 指标 | 清前 | 清后 |
|---|---|---|
| `/tmp` 顶层文件 | **2,128** | **2**（`stargate.lock` + `sgdaemon.log`，均系统/厂商在用，保留） |
| 顶层目录 | 67 | **14**（全是 `systemd-private-*` / `snap-private-tmp` / `.X11-unix` 等系统目录） |
| 含连接串文件 | **554** | **0** |
| 占用 | **37 MB** | **176 KB** |

做法：先全部 `mv` 到 `/tmp/_trash_<ts>/`（**跳过 3 个被进程打开的文件 + 10 个 10 分钟内改动过的**，
以及 `*.lock`/`*.sock`），观察服务无恙后再 `rm -rf` 该目录；第二轮把 `h####`（小时快照）、
`v2*`/`kwlog*`/`*_stage` 等残留子目录一并移入。**删除前设了健康闸门**（7/7 active + 端口探测通过）才执行。
被删的两处大块是 P4 诊断也不需要的历史快照。

**顺带完成的确认**（owner 要求）：全机（`/etc /opt /home /root /usr/local /tmp`，排除 venv/backup）
有效凭据**只剩** `/opt/vibedollar/.env` 与 `/opt/vibedollar/creem_payment/.env` —— 正是那两份真源。

> **小尾巴（收尾时才发现）**：`scripts/deploy_python.py` 每次部署都会在业务机留下
> `/tmp/<basename>.new`（本轮是 `db.py.new`）—— 它是**上传中转文件**，内容与仓库文件相同。
> 部署本身没问题，但**它会自己长回来**：清理 `/tmp` 之后只要再部署一次就会出现。
> 已知即可；要根治就在 deploy 脚本的远端命令末尾加一句 `rm -f /tmp/<name>.new`。
> （本轮已清掉，`/tmp` 复归 **2 个文件 / 0 含连接串 / 172 KB**。）

### P4 触达线剩余（唯一剩下的主线功能缺口）

- **§四.2 机制修复**：`sub_catalog_band_state(band, cursor, last_full_pass_at, done_at)` + 分带轮转 +
  巡检"某带 `done_at` 超期 → 🟡"。根因：游标卡在 2017-12 无人告警；`--after-latest`
  **结构上补不了**"门槛放宽后早存在但不达标"的 sub（实测 24,689 行 **100%** 属此类）。
- **⚠️ 本次新发现（17:2x 实测，非本次改动引起）：C6 阶段已空转 2 天，根因已定位**
  - **现象**：`scripts/sub_catalog --scan --min 500 --max 5000 --pages 400` 停在游标 `1512266899`（2017-12-03），
    日志反复 `C6 轮次 N 未到末尾 (目录 95217 → 95217)`；游标文件 mtime 停在 **09-13 18:59**，已空转 **56 轮**。
  - **不是**"参数契约变了"（我一度这么判断）：上游返回的 422 报文其实是
    `{"data":null,"error":"Timeout. Maybe slow down a bit"}` —— **上游查询超时冒充 422**。
  - **可复现的触发条件**（业务机直连实测，同参数只改一处）：

    | 请求 | 结果 |
    |---|---|
    | `after=1512266899&limit=100`（脚本当前形态） | **422 Timeout** |
    | 同参数但 `limit=20` | **200 ✓** |
    | 不带 `after`（浅游标） | 200 ✓ |

    即"**深游标 + 大页**"这一组合让上游查询超时；页小就没事。
  - **建议修法（未改，留 owner 定）**：把 `page_limit` 降到 20–25（或对连续 422 的页自动降页重试），
    代价是页数变多、总时长变长，`--pages 400` 需相应放大。
  - **一个易误导点**：日志里那条 URL 被 `url[:90]` **截断**，正好停在 `&limit=100`，
    看起来像"少了 sort_type/sort 参数"——实际发送的是完整 URL（脚本第 244-245 行确实带了）。
  - 与 §四.2 的关系：分带轮转解决"哪一带该扫"，但**不解决"这一带的某一页永远超时"** →
    建议先修本条，再上分带。

**P4-1 已实施并原位重测（2026-09-15 17:5x，提交 `bb5f1cf` + `70dd995`）**

改了什么：
- `scripts/sub_catalog.py`：`page_limit` 默认 **100 → 25**；新增 `DEGRADE_LADDER = (10, 5)`，
  失败时**先沿阶梯降页、再退避**（顺序是关键：这是"页太大"不是真限流，退避 120s 纯白等，缩页立刻能过）；
  锁定到能过的档位后本轮后续沿用，不再每页重撞。
- `_get()`：**打印上游 body**；URL 不再截到 90 字符。
- `_tools/pool_phase_supervisor.sh`：`--pages 400 → 1600`（单页小 4 倍，保持单轮覆盖量）。
- `scripts/deploy_python.py`：补 `DEST_OVERRIDE`（`_tools/pool_phase_supervisor.sh → _pool_phase_supervisor.sh`）——
  缺它时 `install` 会去建 `/opt/vibedollar/_tools/`（不存在）并整体失败，而 systemd 执行的是线上那份。

**重测结果（这就是"原地重测"要的答案）**：
- **游标解冻**：`1512266899`(12-03) 自 09-13 之后**整整 2 天零推进**；修复后连续推进
  `1512464609`(12-05) → `1512509503`(12-06) → `1513005875`(12-11) → `1513021962`(12-12)。
- 目录 **95,217 → 95,330** 行（同期新增 113 行真实 sub）。
- 阶梯实测两条路径都跑到过：`25→10`（成功）与 `25→10→5`（成功），降页后立即入库。

**但吞吐仍低（约 +4 行 / 5 分钟）—— 现在的瓶颈是上游，不再是代码**：
深游标下上游对大页一律超时，只能用 10/5 的小页 → 页数暴涨；同一游标实测**带 `max_subscribers` 比不带更贵**
（带 → limit 25 就 422；不带 → limit 50 还能过）。所以：
- 本次修复的定性价值 = **"从完全冻结变成每轮都有推进"**；量化吞吐受上游能力限制，不是代码能解决的。
- **分带轮转解决不了吞吐**（同一上游、同样得用小页）；它解决的是**覆盖**（`--after-latest` 结构上补不了的老 sub）。
- 下一步优先级应是 **§5.2 第 4 条「可观测」**（`done_at` 超期 → 🟡）：这次"冻结 2 天无人知"代价最大，
  **吞吐可以慢慢磨，静默不行**。
- ✅ **三条数据侧待办 + 两个小项：2026-09-15 全部完成**（提交 `6f92982` + `5d475e5`）。
  实测数字（都比当初记的大）：同 code 多 `applies_to` 的 sub **225** 个（其中**策略真矛盾 49**，文档原记 14）；
  `gates` 含字面量 `stated` 的 sub **60** 个（原记 40+）；合并脚本要跑的是**全量 95,217 行**
  （不只 `sub_rule_llm` 那 8,505 条）。
  - `bans`：改为**按 code 收敛 + 具体优先**（`post`/`comment` > `both` > `unknown`，同具体度取最严）。
    预览实测 r/SaaS 的 `no_selfpromo` 由"两条矛盾"变为**一条 `post:conditional`** —— 满足验收 §三.2。
  - `min_karma`：`sub_rules.py` 加 `N/M karma` 比值正则（原三条都要求**单数字紧邻 karma**，
    `10/10 karma` → **静默漏抽**）。5 用例本地验证含两个否定对照。
  - `stated`：移进 `structured.gates_stated[]`（收 **code** 不収字段名 —— 我第一版写错，
    会让消费侧**静默丢信息**，是**预览实测**抓到的）。消费侧 `rules_view` 同步为**两种写法都认**。
  - `sub_rule_llm`：加 `prompt_version`/`run_id`；**存量留空 = 版本未知**（不做虚假追溯）。
  - 合并脚本：每 500 行一条进度（含速率/ETA）。
  - 另：两个 `_tools/` 下**未入 git** 的一次性脚本已提升为 tracked 的
    `scripts/llm_review_sub_rules.py` / `scripts/merge_sub_rules.py`。

---

## C. 本轮新增的坑（旧版 §五 之外，按严重度）

1. **隐藏 drop-in 会带凭据**（creem 事故根因）→ **轮换前必须枚举
   `systemctl show -p EnvironmentFiles` + `*.service.d/*.conf`**（已写进轮换单 §0.1）。
   **补充（P0 实测）**：`EnvironmentFile=` **会覆盖**同名的 drop-in `Environment=`，
   所以这类残留**不会立刻炸**、只会静默潜伏 —— 反而更难发现，别因为"服务还活着"就放过。
2. **删"代码兜底"会暴露隐式依赖**：`db.py` 兜底一删，creem 缺 DSN 立刻炸 → 改兜底前先排查谁在依赖它。
   **本轮我自己又踩了一次（同一模式）**：把"缺则报错"铺到 cron 脚本上之后，**cron 最小 env**
   与**运维机 SSH 直调**的进程立刻失败 —— 它们过去**正是靠兜底活着的**（脚本注释里
   "cron 最小 env 下也能跑"就是这个意思）。这一面要拆成**两条独立**的硬约定：

   - **2a. "不兜底" ≠ "不许读真源文件"**：正解是"变量缺失时读**同一份权威真源 `.env`**
     （与 systemd `EnvironmentFile` 同源）"，**不是**"缺变量就报错" —— 后者会把过去靠兜底活着的
     路径直接打死，制造**新的静默失败**。
     > "不兜底"指的是**不把口令写进代码**，不是"不许它去读真源文件"。

     **已知局限（标一下；当前拓扑够用，但要知道边界）**：现实现只读**主** `.env`。
     若将来某个服务的 DSN **只**存在于它自己的 `EnvironmentFile`（creem 就是
     `creem_payment/.env`），这里会取不到 → 届时应改成"**先试该单元自己的 env 文件，再回落主 `.env`**"。
     当前不踩到，是因为实测两份 `.env` 的 DSN **同值（同 md5）**，且各单元普遍已加载主 `.env`。
   - **2b. stdout 是数据契约 → 告警一律走 stderr**：`ops_check.py` 的单行 JSON 被 `db.py`
     一句 `print`（stdout）打碎 —— 这与"静默降级"是**对称的另一半**：
     一个是**悄悄少做事**，一个是**悄悄多输出**。
     **凡 stdout 会被程序当数据消费，就不得混入任何诊断信息。**
3. **PowerShell 传 ssh 内层引号会被吞**：`2>/dev/null`、`$( )`、SQL 单引号、`printf '%-56s '`、
   `grep -E "a|b"` 全崩过（本轮 ≥3 次）。**唯一可靠：写成 `.sh` → scp → `bash`**。
   **另**：TS 里拼 shell 脚本时，`${...}` 会被模板串当插值、`\1`/`\s` 会被转义吃掉 ——
   用 `String.raw` 且**别在脚本里写 `${...}`**（本轮因此崩了两次）。
4. **`systemctl is-active` 会说谎**：creem 崩溃循环时仍可能返回 `active`；重启后短暂 `activating`
   也**不等于**失败 → **必须配健康检查（`curl` 端口）+ `journalctl`**。
5. **psycopg2 必须走 cursor**（`c.execute` 直接报错 —— 轮换脚本首次因此误判并触发自动回滚，好在回滚路径是好的）。
6. **同一 checkout 多写者**：`cd7bade`/`402e98f`/`b9a9fb7`/`1645d81`/`a008c26`/`ef761c4`/`bd50555`
   都不是我提交的。**约定：单写者；提交前 `git diff --cached --name-only` 复核；永不 `git add -A`。**
7. **重启后的"端口没起来"要先等再判**：uvicorn/FastAPI **约 3 秒**才 bind（日志 `Application startup complete`）。
   P0 重启 `mcp-server` 后 1 秒内探测到 `000` + 公网 `502`，一度误判为事故，
   实际 3 秒后自愈、与基线逐项一致。**判"起不来"至少等 10–15 秒并用 `journalctl` 确认，别用单次 curl 下结论。**
8. **探测函数的 `|| echo 000` 会把"连不上"加倍**：`curl -w '%{http_code}'` 自己就会输出 `000`，
   再加兜底就变成 `000000`，于是 `!= "000"` 的判活条件被绕过（本轮就被绕过一次 → 误报）。
   **兜底要判空、不要叠加。**
9. **"二进制文件"多半只是编码**：`rg` 按 BOM 自动识别 **UTF-16**，但按 UTF-8 读会全是 `\x00`。
   批量改写脚本若不带编码判断，会**静默漏掉**这些文件里的凭据（本轮 `_tools/p3work/ops_check_head.py`
   就是一个 UTF-16LE 副本）→ 收尾必须用 `rg` 复扫，别只信自己的改写脚本。
10. **Python `write_text` 在 Windows 会把 LF 变成 CRLF**：批量改写脚本时 255 个文件被顺带换了行尾。
    要么显式 `newline=""` 保原样，要么改完统一做 LF 归一（仓库本来就有"绝不带 CRLF 上线"的纪律）。
11. **长输出会被截断到"尾部"——别拿它做集合判断**：本轮用 `git ls-files` 的输出判断"哪些文件是 tracked"，
    输出被截断到尾部 → 开头的 `_tools/` 全丢 → 误判成"untracked 会话残留"，
    进而低估了提交面（真实是 130 个 `_tools/` 文件 tracked，不是 0）。**要判断全集，落盘到文件再读，或直接用
    `git grep`（它本身就以 tracked 为界）。** 这次靠 `git status` 里冒出 50 个"` M` `_tools/*.sh`"
    才发现 —— 收尾时"改完的文件居然没出现在 `git status`"就是信号。
12. **仓库路径 != 线上路径，别手工 scp**：`scripts/ops/ops_check.py` 的**线上路径是**
    `/opt/vibedollar/ops/ops_check.py`（`scripts/deploy_python.py` 的 `DEST_OVERRIDE` 管这个映射）。
    本轮按仓库相对路径手工 scp，结果**在 `/opt/vibedollar/scripts/ops/` 建了个没人用的副本，
    真正的巡检脚本一行没改** —— 直到复扫发现"刚部署完怎么还有真凭据"才暴露。
    **改被 systemd/cron 执行的脚本，一律走 `python scripts/deploy_python.py <repo相对路径>`**，
    它同时管住 LF 归一、目标路径映射、清单刷新与双端 md5 自证。
13. **别用 PowerShell 管道算 md5/md5 比对**：`git show ... | Out-String | Set-Content -Encoding utf8` 会**加 BOM**，
    算出来的 md5 与真实文件对不上 —— 本轮因此误报了一次"sub_catalog.py 线上漂移"（实际漂移 0/9）。
    算 md5 一律用 `scripts/check_systemd_scripts.py` / `deploy_python.py --check-only` 这类现成工具，
    或 `python -c` 直接读字节。

---

## D. 本次安全线已完成（细节见轮换单）

`4b9fe3a`（`db.py` 去兜底）→ **PG 口令轮换成功**（新凭据直连验证；首次执行**自动回滚**成功，
生产零悬空）→ creem 事故修复（删 9-06 的旧 drop-in + 用 drop-in 加载主 `.env`）→
`cc3552f`（`deploy/vibedollar-creem.service` **入仓** —— 原先根本没入库）→ `02a5ffa`（轮换单 §0.1 强制前置）→
**P0**（4 处内嵌旧口令清除 + 重启验证）→ **P1**（仓库 301 处明文 DSN → 0，含 `ops_check.py` 清单同步）→
**P2**（扫描规则 3 → 4 组，且不再自命中）。

备份：`backup/env_before_rotate_20260915_162212`（旧 .env）、`backup/creem_dropin_20260915_162931/`（旧 drop-in）、
`/opt/vibedollar/backup/p0_dropins_20260915_170132/`（P0 的 4 个原始单元/drop-in）。

---

## E. 文档整理（2026-09-15 晚，本次会话）

**动机**：`docs/` 多次迭代后口径混乱 —— 旧文档与现行结论混放，"已作废的定价""已修复的 token 不一致"仍被当权威读。

**做了什么**
1. **分类 + 归档**（`f61627e`，用 `git mv`，历史可追溯）：119 份 tracked 文档 → `docs/archive/202608/`（118）+ `docs/archive/marketing-old/`（1）。**归档而非删除**。
2. **归纳为 8 份核心文档** `docs/core/01..08`（唯一"现行口径"来源），并新增 `docs/README.md` 作总索引。
3. **`docs/README.md` §三 登记 11 条"已被推翻的结论"** —— 归档文档的旧结论必须在此留痕（**归档 ≠ 免责**）。
4. **引用边界**：有 **28 份文档被代码按路径引用**（`.py`/`.sh`/`.js` 的注释/docstring）→ 移动或改名 = 断链。**动文档前先 grep 引用。**

**新增纪律**
- 核心文档**不得出现连接串形态**（`postgre` + `://`）—— 已由 prepush 第 9 项的扫描规则组 ④ 覆盖。
- 归档文档若含被推翻的结论，**必须在 `docs/README.md` §三 登记一行**。
- 正文写完后要**读码复核**：子代理只读文档，曾把"`cleanup_expired` 改分批"记为「建议/未落地」，实际**已落地**（`CLEANUP_BATCH=20000` + `NOT EXISTS`）—— 已更正。

## F. 门禁现状更正（务必知道）

- **全量 `prepush_check.py` 在本机必失败 1 项，且不是仓库问题**：第 8 项"站点生成"用 `bash -lc` 包装，
  而本机 `bash` 解析到 **WSL**，沙箱下报 `Bash/Service/CreateInstance/E_ACCESS_DENIED`。
  同一条命令改用原生 `python pipeline/geo_site_generator.py` **退出 0、正常产出 4 页**（已实测）。
  → 本机能给的最强本地证据是 **`python scripts/prepush_check.py --fast` = 10/10**；
  第 8 项只能靠 CI（真 Linux bash）或手工原生 python 覆盖。**别把全量失败误判成"自己改坏了东西"。**
- **`site/` 会"假脏"**：跑一次生成器后 `git status` 报 `M site/robots.txt`、`M site/sitemap.xml`，
  但 `git diff --exit-code -- site/` **返回 0**（内容其实一致，只是行尾归一后的 stat 缓存）。
  用 `git checkout -- site/` 清掉即可，**不要当真实改动提交**。

