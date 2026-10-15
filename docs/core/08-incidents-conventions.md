> 本文由文档整理而来，覆盖到 2026-09-15。已归档的旧文档见 docs/archive/。

# 08 · 事故史 · 错误模式 · 约定与纪律

标注：【设计意图】= 文档写明的规范；【实测现状】= 文档记录的实测值；⚠️ 已被推翻 = 旧结论已被后续实测否定，附现结论。

---

## 1. 六类反复出现的错误模式

### 1.1 静默降级 / 静默失效
| 实例 | 事实 | 出处 |
|---|---|---|
| db.py 兜底掩盖真实依赖 | 【实测现状】hardcode DSN 兜底「掩盖了『该服务本该有自己的 DSN 来源』」——两个机制叠加才让 PG 轮换变成隐性故障 | pg-password-rotation-runbook-20260915.md:24 |
| v3-backend 缺 EnvironmentFile | 【实测现状】日志近 14 天 **12 次** mailer 未配置（缺 SMTP_HOST/USER/PASS/MAIL_FROM），跳过发送（2026-08-30 01:36 → 09-12 03:58，每天一次）；进程环境实测 v3-backend = **0** 个 SMTP/MAIL 变量，mcp-server = **7** 个；unit 审计：只有 v3-backend 没有 EnvironmentFile | pg-schema-producers-consumers-20260912.md:897 |
| backup.sh logs 模式 | 【实测现状】runlog_export.tsv 恒 0 字节，时间戳停 2026-09-06 18:10；根因=内嵌 python -c 直连 SQLite 空壳 + 调用处 > /dev/null 2>&1 **把报错也吞了** → 「空文件」看起来像成功 | pg-schema-producers-consumers-20260912.md:941-944 |
| 三源 gates 补丁 | 【实测现状】从 rules_json 找 submit_text，但它其实在**列**上 → 补丁「看起来生效、不报错」，实际没读到（gates 全空）。教训：每个补丁都要用黄金样例验证它真的读到了数据 | session-handoff-20260915.md:113-114 |
| 提升列 vs structured.gates | 【实测现状】提升列只有 3/5（selfpromo_policy / has_no_selfpromo **不存在**）；structured.gates 覆盖（age 382 / karma 732）**远高于**提升列（13 / 6），两者**不一致 336 / 697 行** → 消费侧一律读 rules_json，不要把提升列当第二个真源 | session-handoff-20260915.md:166-168 |
| merge_rules_json 静默降级（已修） | 【实测现状】2026-09-14 修复：submit_text / description 在**列**上，不在 rules_json 里；是黄金样例（fashionreps 应有 min_account_age_days=30）把这个静默降级逮出来的 | _tools/merge_rules_json.py:34-36 |
| **反向形态：删「代码兜底」会暴露隐式依赖** | 【实测现状】db.py 兜底一删，creem 缺 DSN 立刻炸；P1 把「缺则报错」铺到 cron 脚本上后，**cron 最小 env 与运维机 SSH 直调**的进程立刻失败 —— 它们过去**正是靠兜底活着的**（脚本注释里「cron 最小 env 下也能跑」就是这个意思） | handoff-20260915-rev2-delta.md:321-324 |
| **对称的另一半：stdout 混入诊断** | 【实测现状】ops_check.py 的单行 JSON 被 db.py 一句 print（stdout）打碎 —— 与「静默降级」是对称的两半：一个悄悄少做事，一个悄悄多输出。**凡 stdout 会被程序当数据消费，就不得混入任何诊断信息** | handoff-20260915-rev2-delta.md:335-338 |
| **UI 说"已发出"、统计说"没发"（2026-09-23）** | 【实测现状】`mark_sent` 没找到评论也写 `outreach_posted_at=now`（前端 `relStageOf` 据此显示"已发出"），而 `stats.sent` 按 `outreach_comment_id` 判"没发"；写进去的空串又让 `outreach_comment_id IS NULL` 守卫**永久锁死**该行（4 行）。实测 `outreach_comment_id <> ''` 恒 **0** —— 全库一次真实触达都没登记成功。修法：声明与证据分列（§3.14） | docs/core/08-incidents-conventions.md §3.14 |
| **批量解析失败伪装成"判定为否"（2026-09-22）** | 【实测现状】`call_llm` 的 JSON 提取对**对象数组**只返回第一个元素 → 素材评分 `_score_batch` 取 `resp["scores"]` 得空 → 整批候选被写成 `irrelevant + score 0 + 空理由`：**18,143 条假判定 / 24 天**，交付率归零，回灌链把 8 个产品的源词 avg_score 压到 -30。教训：**"认不出来" 必须是独立状态**，不能与"判定为否"共用出口 | docs/material-score-fake-verdict-20260922.md |
| 【设计意图】正解 | 「不兜底」= **不把口令写进代码**，**不是**「缺变量就报错」；正解是「变量缺失时读**同一份权威真源 .env**（与 systemd EnvironmentFile 同源）」 | handoff-20260915-rev2-delta.md:326-329 |

### 1.2 覆盖线上真身 / 副本漂移（仓库 ≠ 线上）
| 实例 | 事实 | 出处 |
|---|---|---|
| 2026-09-13 事故 | 【实测现状】_pool_phase_supervisor.sh 被 systemd 直接执行却**从未入库** → 拿仓库旧版（3 阶段）覆盖线上真身（**5 阶段**，含 C6/C2'），删掉两个阶段，靠备份才发现 | scripts/ops/ops_check.py:1171-1175 |
| 陈旧副本 | 【实测现状】scripts/pool_phase_supervisor.sh 是**陈旧的 197 行副本**（线上真身 237 行），而 09-13 事故正是「用仓库旧副本覆盖线上五阶段真身」；现已与权威副本 _tools/pool_phase_supervisor.sh 逐行同步 | handoff-20260915-rev2-delta.md:161-164 |
| ops_check 两份不同源 | 【实测现状】曾出现「业务机 ops/ 与 scripts/ops/ 两份不同源（差 19 行）」，巡检跑的是 ops/ 那份 → 修在 scripts/ops/ 的完整性检查没进巡检；现规定业务机只留一份 | scripts/ops/README.md:153-154 |
| inspect.py 三份副本 | 【实测现状】其中 scripts/inspect.py **遮蔽标准库 inspect** → python scripts/xxx.py 直接崩 | scripts/ops/README.md:11 |
| 同名目录 ≠ 同职责 | 【实测现状】/opt/vibedollar-ops/ 在两台机器上不是一回事；曾打算 rm -rf（以为整棵都是漂移），被 root 权限挡下 —— **先 grep 引用再删** | scripts/ops/README.md:103-117 |
| 仓库路径 ≠ 线上路径 | 【实测现状】按仓库相对路径手工 scp，结果在 /opt/vibedollar/scripts/ops/ 建了个没人用的副本，**真正的巡检脚本一行没改** —— 直到复扫发现「刚部署完怎么还有真凭据」才暴露 | handoff-20260915-rev2-delta.md:364-369 |
| 部署到「不是被执行的那条路径」 | 【实测现状】行业清理只部署到 /opt/vibedollar/scripts/ops/ 而**不是** /opt/vibedollar/ops/ → quality 段一直报 relation "industry_keywords" does not exist。教训：部署要核对「谁真正被执行」的路径 | pg-schema-producers-consumers-20260912.md:1029-1032 |
| 陈旧代码副本陷阱 | 【实测现状】deploy_python.py 缺 DEST_OVERRIDE 时 install 会去建 /opt/vibedollar/_tools/（不存在）并整体失败 | handoff-20260915-rev2-delta.md:292-293 |

### 1.3 监控盲区 / 「观测设施自己坏了」
| 实例 | 事实 | 出处 |
|---|---|---|
| 首页覆盖 9.5h 无人知 | 【实测现状】2026-08-31 01:46 起首页被 blog 覆盖，11:05 才由**人工发现**（用户报告）；巡检无站点首页健康项 —— **监控盲区 = 事故第二根因** | marketing/index-overwrite-incident-report-20260831.md:8-9 |
| C6 游标冻结 2 天 | 【实测现状】游标停在 2017-12-03，游标文件 mtime 停在 09-13 18:59，已空转 **56 轮**，巡检毫无反应 | handoff-20260915-rev2-delta.md:263-265 |
| 运维机自身磁盘 74% | 【实测现状】巡检原先只看业务机磁盘 → 运维机自己 74% 却无人可见（2026-09-12 才加自查） | scripts/ops/README.md:121-122 |
| ⚠️ 判据与实现分离（自己引入的假阳性） | 【实测现状】分带轮转上线后 _sub_catalog_c6.cursor **不再被写**，而第 14 段原来正是拿它的 mtime 判活 → 3 小时后会**永远误报**「C6 在跑但游标停滞」；已改为看 sub_catalog_band_state，旧游标降级为 legacy_*。**教训：换了数据源，必须回头检查所有消费者** | handoff-20260915-rev2-delta.md:155-159 |
| 误报掩盖真故障 | 【实测现状】旧判据 pull_sub age>15min→🔴 在「无到期 sub / 24h 周期」合法静默时必误报（10:05 即此形态被标为「口径误报」）；而真停滞（到期 sub 全失败 pulled=0）时 pull_sub 同样静默 → 必须用**到期数**区分。修正判据：①pull（每 ~60s 无条件写）停 >15min → 🔴；②pull_sub 停滞 = due_n>0 且无明细 >40min → 🔴；③due_n=0 → 静默合法不告警 | inspection-anomaly-intake-stall-20260907.md:79-90 |
| 报告侧截断藏规模 | 【实测现状】owner 说「多余运维脚本 3 项」，实际 **15 项** —— ops_check.py 的 _mis[:6]、inspect.py 的 _m[:3] 都只列明细不带总数；现两处都补上总数 | scripts/ops/README.md:132-136 |
| ⚠️ 「巡检口径误报」的初判本身是错的 | 【实测现状】2026-09-07 报告初判「两处异常均为巡检口径误报——系统实际健康」，review 12:33 修正为**真实故障**（脏数据崩 tick 循环） | inspection-anomaly-intake-stall-20260907.md:4-6 |

### 1.4 脏值 / 默认值污染（PG 迁移事故 f34470b 家族）
| 实例 | 事实 | 出处 |
|---|---|---|
| matched_at 污染 | 【实测现状】comment_store.matched_at 在 **49,742 / 49,742 行（100%）** 存字面量两个单引号（不是空串）；水位条件 AND cs.matched_at = '' 恒假 → 没有任何一条评论会被扫描。来源：PG 迁移事故 f34470b 家族的默认值污染（默认值即「两个引号」这个字符串） | comment-channel-rootcause-fix-20260910.md:19-27 |
| 写入路径持续制造污染 | 【实测现状】upsert_comments 的 INSERT 列表为 (comment_id, post_id, sub, author, body, url, kw, score, fetched_at) —— **不含 matched_at** → 每条新评论入库即带污染默认值，一出生就被「永久标记为已处理」 | comment-channel-rootcause-fix-20260910.md:28-31 |
| last_post_ids 脏数据 | 【实测现状】sub_pull_state.last_post_ids = "'{}'"（带外层单引号，历史写入 bug）→ tick 循环 json.loads 抛 Expecting value: line 1 column 1 → 每个拉取成功的 sub 都在更新间隔前崩 → 全部进 errors → pulled=0 → 摄入停滞 9h | inspection-anomaly-intake-stall-20260907.md:43-47 |
| gates 里的 "stated" | 【实测现状】归档说「有门槛」但没给数值（40+ 个 sub）→ 既不能当 0 也不能丢，一律 gate_unverifiable（gates_stated[] 原样带出） | session-handoff-20260915.md:173-174 |
| 时间列是字符串 | 【实测现状】ts / created_at / delivered_at 都是 text；比较靠字典序；历史脏值有字面 '' （两个字面引号）导致 ::timestamp 转换炸过 | pg-schema-producers-consumers-20260912.md:1044 |
| 同类已修先例 | 【实测现状】comment_id 在 2026-09-09 已用「显式 '' + SET DEFAULT ''」修过，matched_at 当时**漏掉了** | comment-channel-rootcause-fix-20260910.md:32-33 |
| 【设计意图】三态纪律 | 未知 = NULL，**绝不写 0 冒充「无要求」**；「无数据必须显示未知，绝不显示无限制」 | session-handoff-20260915.md:44,85 |

### 1.5 守卫假通过 / 守门脚本无效
| 实例 | 事实 | 出处 |
|---|---|---|
| check_deploy_refs 第一版无效 | 【实测现状】只匹配带引号的路径 + python xxx.py 紧跟的路径，而事故恰恰是**续行里的裸路径**；改成扫所有裸 scripts/… token 后反证才通过（注入已删除脚本 → exit 1 并点名；真文件 → 15 个路径全存在 exit 0）。**通用教训：守门脚本必须按「事故的真实形态」设计，并用反证证明它会失败** | app-ui-ux-refactor-plan-20260912.md:432-439 |
| 校验脚本自己不一致 | 【实测现状】check_asset_versions.py 报 10 个资产「内容变了但 ?v= 没变」，其中 4 个根本没改过 —— 校验脚本自己在两个平台算出了不同的值（Windows CRLF md5 vs runner LF md5） | app-ui-ux-refactor-plan-20260912.md:392-397 |
| 扫描器背书陷阱 | ⚠️ 已被推翻：「secret-scan 9/9 通过 = 无明文凭据」是错的 —— 当时只有 3 条正则，不覆盖 DSN、也不覆盖 sk-，只代表没命中那三条 | handoff-20260915-rev2-delta.md:27；access-handoff-20260915.md:74-77 |
| systemctl is-active 会说谎 | 【实测现状】creem 崩溃循环时仍可能返回 active；重启后短暂 activating 也**不等于**失败 → 必须配健康检查（curl 端口）+ journalctl | handoff-20260915-rev2-delta.md:343-344 |
| 探测兜底叠加 | 【实测现状】探测函数的 || echo 000 会把「连不上」加倍成 000000 → != "000" 的判活条件被绕过（本轮就被绕过一次 → 误报）。兜底要判空、不要叠加 | handoff-20260915-rev2-delta.md:351-353 |
| 归档守卫拦住自己 | 【实测现状】归档守卫第一次拦住了自己 —— 因为把「已归档 _c2_run.sh」写进了 ops_check.py 的注释，于是「全机 grep 引用」命中了那条注释。这恰好说明**守卫本身有效**（它不区分「代码引用」与「我自己的记录」）；把守卫改成排除检查器自身后才走完归档 | handoff-20260915-rev2-delta.md:228-231 |
| 两次「假通过」总账 | 【设计意图】守门脚本若不按事故真实形态设计，就只是「一段让人安心的死代码」（本项目已出现两次假通过：资产版本号那次、check_deploy_refs 那次） | app-ui-ux-refactor-plan-20260912.md:438 |

### 1.6 热路径 DDL / 锁（2026-09-13 post_store 停产）
【实测现状】事故全貌（post-store-lock-incident-and-ddl-guard-20260913.md:5-15）：
- post_store.init_tables 里两条**无条件 CREATE INDEX IF NOT EXISTS** 在**每次 _conn()（每请求）**都执行；旧版第 85 行 idx_post_sub_utc 与第 139 行 idx_comment_post_id 在 _PG_SCHEMA_DONE 守卫**之外**（守卫只包住 pid/tsv/GIN 三条）→ 每次 _conn() 都发一次。
- **PG 语义**：CREATE INDEX IF NOT EXISTS / ALTER … IF NOT EXISTS **先拿表锁再判断对象是否存在**（对象已存在也照样排队等锁）—— CREATE INDEX → ShareLock，ALTER TABLE → AccessExclusiveLock，命中已存在才发 NOTICE 跳过。
- **锁队列连带**：未授予的 AccessExclusiveLock 会挡住其后**所有**锁请求（PG 防饿死）→ 「只是加个列」的排队把**正常读**也拖死 → 影响面从「新进程起不来」升级为「post_store 全面不可用（含读）」。
- 【实测现状】当日 06:43 一条 cleanup_expired 的大 DELETE 持有 RowExclusiveLock **4.5 小时**；客户侧 vibe_leads 类请求挂死 **28 分钟**，ops_check 挂死 **23 分钟**；锁等待链 9 个 backend。

【实测现状｜孤儿事务（重要教训）】（post-store-lock-incident-and-ddl-guard-20260913.md:42-56）：
- 10:36 重启 v3-backend 时**旧进程正在跑那条 DELETE**。进程被 systemd 杀掉后：PG 的 backend 仍在执行该语句（不检查客户端存活），但**再没有任何客户端会发 COMMIT** → 这条 DELETE **跑完也永远无法提交**，最终只会回滚；期间它继续持有 RowExclusiveLock，把堵塞维持下去。
- 判定手段（可复用）：pg_stat_activity.client_port → ss -tnp 看该端口是否有属主；CLOSE-WAIT 且无属主 = 客户端已消失 = 孤儿。本次 5 个孤儿全部由此定位：[53836, 41110, 54678, 49768, 36712]。
- 【设计意图】**重启任何服务前，先确认它没有长事务在跑**（SELECT pid, now()-xact_start FROM pg_stat_activity WHERE xact_start IS NOT NULL）。本次 3h53m 的清理进度 + 4.5h 的 IO 全废。

【实测现状】修法（post-store-lock-incident-and-ddl-guard-20260913.md:58-73）：新增 _pg_column_exists / _pg_index_exists（information_schema.columns / pg_indexes 纯 SELECT，不拿表锁）；_pg_try_ddl（DDL 前 SET lock_timeout='3s'，失败 rollback + 告警**不抛**）；_pg_ensure_schema 把 PG 侧 7 个对象收敛到一处、先查存在性、只在缺失时才发 DDL；两条 CREATE INDEX 从热路径移出；_PG_SCHEMA_DONE = _pg_ensure_schema(c)（任一 DDL 被跳过则下次 init 重试，自愈）。
【实测现状】白盒测试 _tools/test_post_store_ddl_guard.py：A 对象齐全=零 DDL；B 全缺=7 条限时 DDL；C 拿不到锁=吞异常+返回 False；D catalog 挂=仍自愈；E 源码静态审计。
【实测现状】修复后：全新进程 init_tables **20–51 分钟 → 0.08s / 0.05s**；锁等待 9 → **0**；SELECT count(*) FROM post_store = 2,204,399 行 ✓；线上 md5 83a06a54e29282d78b6542191cfb889a → 73ab31c7dc918cafa06cd6e1f4725652；备份 /opt/vibedollar/backup/post_store.py.pre_lockfix_20260913_112847。

【实测现状｜残留风险】（post-store-lock-incident-and-ddl-guard-20260913.md:88-103）：
1. cleanup_expired 仍是单条大 DELETE（本次 4.5h）→ 修复后不会再堵死读，但长时间占 RowExclusiveLock，期间**任何 DDL 迁移**都做不了，且下次日跑（06:00 前后）会重演长事务；建议改分批 DELETE（LIMIT + 循环提交）。
2. 老代码长命进程（内存里仍是旧 post_store）：ops_server(Sep 6)、internal_api(Sep 11)、vibedollar-creem(Sep 11)、backfill_sub_catalog(06:36)。
3. mcp_server._init_db 里同类的无条件 DDL（uq_delivered_log / uq_lead_pool_sub_urlhash / kw_change_log 索引）：只在进程启动时咬，未修（后续 2026-09-13 已修 2 处：kw_change_log 4 个 CREATE INDEX 改为先查 pg_indexes；ALTER TABLE lead_pool ALTER COLUMN comment_id SET DEFAULT '' 改为只在检测到引号污染 '' '' 时才修 —— pg-schema…data-health-20260913.md:330-343）。
4. ALTER ROLE vibedollar SET lock_timeout='5s' 可作全局兜底（把「无限排队」变成「3–5s 后失败」），代价是合法慢锁也会失败 —— **待 owner 定**（未做）。
5. ~20 个 pipeline/daily_collect.py 僵尸进程（Aug 25 起每天 06:00 一个，最久 19 天）。
6. 本次被终止的清理**未执行**（行数已因回滚复原）→ 下次日跑仍会删。

### 1.7 ⚠️ 六类之外：第九类「停用但未删」
【实测现状】两轮清理的对象都是「代码里 if False / 已停调、但表和数据还在」——它们**不会被死表扫描发现**（静态扫描看到 SQL 引用就算「活」）；且存在四个「每日复活点」（只删表没删代码会被每天建回来）：kw_feedback（feedback._conn() → _migrate()）、kw_backup + optimize_log（word_optimizer._ensure_opt_tables()）、optimize_log（optimizer._conn()）、eval_pool（monitoring._conn() → _migrate()）（pg-schema-producers-consumers-20260912.md:969-978,1048）。

### 1.8 ⚠️ 六类之外：**匹配类命令把自己也算进去**（2026-09-15 同一 pattern 踩两次）

`pgrep -f <p>` / `pkill -f <p>` 匹配的是**整条命令行**，
而你的 ssh / 本地命令行里**必然含**那个 `<p>` → **自匹配**。实测两次：

1. `pkill -f merge_sub_rules` → 把**自己那条 ssh 命令**也杀了 → **命令零输出**
   （看起来像"没执行"，实际是自尽）；
2. `while pgrep -f merge_sub >/dev/null; do sleep 60; done`（等合并跑完）→ **条件永远为真**，
   只能等满循环上限才退出 —— 我当时写 150 分钟上限，**等于白等 2.5 小时**，
   而那时合并其实早就跑完了。

**写法**：用方括号打断自匹配 —— `pgrep -f "[m]erge_sub_rules"`
（正则 `[m]` 匹配 `m`，但你自己命令行里是**字面** `[m]`，不匹配）；
或用 pid 文件；或 `pgrep -x` 按**进程名**精确匹配。
**等一个已知任务**更稳的写法是**等具体 pid**：`while kill -0 <pid> 2>/dev/null; do sleep 30; done`
—— 不依赖任何 pattern。

**同族**：`grep -c "<自己写的字符串>"` 会把自己算进去（本会话改 ops_check 时也遇到过，
所以仓库的"零引用"判定一律用 `git grep` 而非 `grep -r`）。

---

## 2. 事故时间线（按日期，只留可复用教训）

| 日期 | 事件 | 可复用教训 | 出处 |
|---|---|---|---|
| 2026-08-13 | review-ops 首轮巡检：1 个 P1「定时炸弹」（VIBEDOLLAR_INTERNAL_TOKEN 三处不一致）+ PAY_TEST_TOKEN 非空 + usage_log 双重记账 | ⚠️ 三条**均不成立为「现状」**（见 07 文档 §5）——教训：审计结论需按「今天的实测」复核，不能当现状引用。**细则**：前两条是**已修复**（token 已一致、`PAY_TEST_TOKEN` 已为空）；第三条**确实发生过**（2026-08-15/16 两组指纹）但**已停止**，09 月起 0 组 —— 见 `docs/core/02-data-model.md` §3.6 | review-ops.md:95-108；review-status-20260911.md:48-50 |
| 2026-08-26 | R28 备份上线 +「运维架构认知纠正」 | ⚠️ 推翻「运维机部署待执行 / 巡检只在业务机」；教训：**运维机有独立访问链路，部署/排查/报告前必须先接入核对** | pg-ops28-backup-20260826.md:29-36 |
| 2026-08-27 | 首页回退事故（geo_generator 无条件覆盖 site/index.html，约 4 小时） | 职责边界错误：内容生成器把**手写产品 landing** 纳入覆盖范围。防复发建议：CI 生成步骤后加「首页完整性断言」，并把全站页面 git vs 生产一致性纳入巡检 | homepage-rollback-investigation-20260827.md:14-59 |
| 2026-08-27 | guard connection pool exhausted 连续 4 次失败 | LLM 调用量暴涨（15,308 次/日，1.8× 峰值）触发的**服务端过载**；call_llm **不检查 HTTP status_code**。待审批：A guard 降级 + C 429/5xx 识别与指数退避 + B 打分预算 | guard-connection-pool-investigation-20260827.md:5-51 |
| 2026-08-27 | Zyncli「竞品」敲门砖差点误发 | 需要**黑名单闸**：选收件人后查黑名单；「候选帖是用户需求不是竞品能力」 | marketing/competitor-blacklist-20260827.md:11,53,95 |
| 2026-08-28 | 订阅 #138 被 R19 去重误删（活跃行 + 683 候选） | 去重策略必须考虑 status（保留 active、删 cancelled，或保留最近创建）；与 api_keys 误删（GROUP BY 误删 NULL 组）同源 —— **同一缺陷第二次表现** | sub138-deletion-investigation-20260828.md:4,40-41 |
| 2026-08-28 23:38 | c837541 把 scripts/ 73 个文件当「历史遗留未提交删除」固化 | 清理/提交删除前三步：①grep 引用 ②确认调度 ③确认产物性质（运行时依赖 vs 一次性产物）；恢复用 git；其余可疑项先保留（宁缺毋滥） | knowledge-data-quality-audit-20260828.md:321-336 |
| 2026-08-31 01:46 | 首页被 blog 内容覆盖（约 9.5h，人工发现） | 三因叠加：部署命令目标路径错误 + 部署后验证只查 blog 页 + 巡检无站点首页健康项；四层闭环（巡检 home_ok / deploy_site.sh tar 备份 / 脚本固化逐文件路径 + md5 + 公网冒烟 / B2 衔接标注） | marketing/index-overwrite-incident-report-20260831.md:8-9,19-31,49-58 |
| 2026-08-31 | e2e 验证脚本误触发：对全表 active 执行（88 个 SQLite 旧订阅） | 手动触发脚本必须有 scope 限制 | marketing/e2e-verification-and-manual-trigger-report-20260831.md:47 |
| 2026-09-05 | scripts/qa_*.json 等审计产物含 4 个 QA key 明文 | 审计产物也要脱敏；反查 PG 确认「已不存在」再决定处置 | security-api-key-rotation-20260911.md:13-14 |
| 2026-09-06 → 09-12 | 线索积累通知邮件**从未送达**（notification_log 恒 0） | 两个叠加根因：缺 EnvironmentFile（进程 0 个 SMTP 变量）+ 开关 notify_leads=0 且 app 里看不见状态。通用建议：新增/迁移服务时用 systemctl cat 对比同类 unit 的 Environment(File)，别默认「另一个服务能跑我也能」 | pg-schema-producers-consumers-20260912.md:888-927,1049-1050 |
| 2026-09-06 18:10 → 09-12 | 运维机 logs 备份静默失效（0 字节） | 静默重定向会吞掉失败；导出脚本必须有非零退出码 | pg-schema-producers-consumers-20260912.md:936-962 |
| 2026-09-07 | 摄入停滞 9h（last_post_ids 脏数据崩 tick 循环） | ⚠️ 初判「巡检口径误报」是错的；错误把 ArcticShift 422 当主嫌疑 —— 实为自身脏数据 + 无防护 json.loads。修 _safe_loads + 存量清洗 | inspection-anomaly-intake-stall-20260907.md:4-6,40-53 |
| 2026-09-10 | 评论通道 0 产出（49,742 条评论无一被扫描） | 默认值污染（matched_at = 两个引号）+ 写入路径不含该列 → 一出生即被标记已处理；同类问题 09-09 已修过 comment_id，matched_at 漏了 | comment-channel-rootcause-fix-20260910.md:19-33 |
| 2026-09-11 | 旧博客 301 Location 用 http://（4 处） | 源站只监听 80 + CF 终结 TLS → 用本次请求 scheme 生成绝对 Location；修法 absolute_redirect off | nginx-redirect-https-fix-20260911.md:8-32 |
| 2026-09-11 | API key 轮换（同日两次） | 第一次验证查询用 select * 含 api_key 原始列 → 值被打进日志 → 立刻二次轮换。纪律：一律 left(api_key,12)||'...' | security-api-key-rotation-20260911.md:77-91 |
| 2026-09-11 | SSH 管理私钥轮换 | 逐步验证、不留「把自己锁在门外」的窗口；先摸清影响面（auth.log 指纹统计）再动手 | security-api-key-rotation-20260911.md:93-118 |
| 2026-09-11 | **CI 五天没部署** | 断言不能耦合会被改写的英文文案（改结构标记）；去掉 rsync --delete（会删掉只存在于服务器的文章） | ci-blog-generator-fix-20260911.md:11-42 |
| 2026-09-11 | 部署后 app 页布局错乱 | 不要用 PowerShell 往返回写 UTF-8 文件（GBK 解码 + 属性引号被吞）；改动用 edit 工具重施 + 校验结构 | app-data-ui-refactor-design-20260911.md:386-407 |
| 2026-09-12 | CI 事故①资产 md5 与行尾；②工作流引用已删除脚本 | ①校验器要按仓库存储形态哈希 + .gitattributes 钉死行尾；②守门脚本必须按事故真实形态设计并用**反证**证明会失败 | app-ui-ux-refactor-plan-20260912.md:390-439 |
| 2026-09-12 | 建 prepush_check.py + pre-push 钩子 | 把「红 push」挡在本地：owner 的注意力成本不能靠「下次注意」；钩子跑快速档、不是替代 CI | app-ui-ux-refactor-plan-20260912.md:441-478 |
| 2026-09-12 | PG 表清理三轮 76 → 38 张 | 默认 dry-run；先 pg_dump 且**逐表校验 dump 里出现该表名**，任一缺失即中止；DROP 不带 CASCADE；先删代码里的 CREATE 再 DROP 表（防每日复活） | pg-schema-producers-consumers-20260912.md:37-59,820-826,969-978 |
| 2026-09-12 | 漏掉 superuser 独有的 lead_pool_bak_20260827 | **快照要以应用角色视角取 → superuser 独有的表不可见**；复核用 sudo -u postgres psql -c '\dt' | pg-schema-producers-consumers-20260912.md:839-845 |
| 2026-09-12 | 归属漂移（3 项 → 实际 15 项） | 截断明细而不给总数会把规模藏起来；根因是 CI 整目录下发 scripts/ops | scripts/ops/README.md:132-138 |
| 2026-09-12 | 备份 7× 冗余 + 巡检报告无限增长 | 备份只拉最新一份（KEEP=7 自然滚出，无需人工删）；报告按文件名判龄留 90 天 | scripts/ops/README.md:139-147 |
| 2026-09-13 06:39–11:28 | post_store 锁队列停产（4h+；客户请求挂死 28min、ops_check 挂死 23min） | 见 §1.6；核心：热路径 DDL + IF NOT EXISTS 先拿锁 + 锁队列连带 + 孤儿事务 | post-store-lock-incident-and-ddl-guard-20260913.md:5-56 |
| 2026-09-13 | 4.5h DELETE 真因 = 执行计划灾难 | ⚠️ 推翻「删除量大」：待删只有 8,612–9,533 行，代价从 1,295 亿 → 71.6 万（改 NOT IN 为 NOT EXISTS 反连接） | pg-schema…data-health-20260913.md:39-79 |
| 2026-09-13 | v2 僵尸采集 20 进程 / RSS 3,072 MB / 单进程 rchar 32 TB | cron 脚本**必须单例保护**；v2 遗留脚本是**隐藏的 API 消费者**（写 SQLite 但持续调 ArcticShift） | pg-schema…data-health-20260913.md:303-329 |
| 2026-09-13 | 用仓库旧副本覆盖线上真身（pool_phase_supervisor.sh） | 需要「内容 md5 漂移检查」（ops_check §13）+ 根目录不变量 + prepush 两份副本一致 | scripts/ops/ops_check.py:1171-1177；handoff-20260915-rev2-delta.md:195-207 |
| 2026-09-13 | 429 被当成「空结果」在判死 sub | 限流必须与「无内容」区分：429 → 整轮 break、**不写任何状态**、指数退避；唯一挡住风暴的是熔断器 | sub-catalog-capacity-pull-plan-20260911.md:375-404 |
| 2026-09-13 | 深度遮蔽（P2 90 天 vs 本腿 7 天） | 谁先把计数顶满，谁就让另一方判定「无缺口」而跳过；口径（条数 vs 深度）必须与保留规则一致 | pg-schema…data-health-20260913.md:394-472 |
| 2026-09-15 16:22 | PG 口令轮换致 creem 崩溃循环（NRestarts=8） | 隐藏 drop-in 会带凭据；**轮换前必须枚举 systemctl show -p EnvironmentFiles + *.service.d/*.conf** | pg-password-rotation-runbook-20260915.md:18-42 |
| 2026-09-15 17:0x | P0：4 处内嵌旧口令（3 个 pg.conf + pool-phase.service 自身） | ⚠️ **EnvironmentFile= 在 exec 期应用、覆盖 drop-in 的 Environment=** → 这类残留**不会立刻炸、只会静默潜伏**；**判「服务为什么 active」必须读 /proc/<MainPID>/environ，不能只看 systemctl show** | handoff-20260915-rev2-delta.md:39-61 |
| 2026-09-15 | P1 引入并修掉的回归（缺则报错 → cron/SSH 直调全空 + stdout 打碎 JSON 契约） | 「删代码兜底会暴露隐式依赖」；修法是读同一份权威真源；stdout 是数据契约 | handoff-20260915-rev2-delta.md:110-120,321-338 |
| 2026-09-15 | C6 游标冻结 2 天（空转 56 轮） | ⚠️ 推翻「参数契约变了」：上游 422 实为 Timeout 冒充；「深游标 + 大页」触发，limit=20 即 200。修 page_limit 100→25 + DEGRADE_LADDER (10,5) 先降页再退避 | handoff-20260915-rev2-delta.md:263-299 |
| 2026-09-18 | C6 预算戳**每循环常驻**（09-17 21:43 `elapsed=769s max=600s stale_bands=8`） | 根因不是"带太多"而是"**单片吞预算**"：一次 `--band auto` 跑到带末 → 600s 被吃干。**两层根因**：① 单片 `--band auto` 吞掉 600s；② 清窗实测最旧带 `10k-50k`@2017-12-04 **上游全程 422**（90s/7 次/零推进，降页无效）→ `auto` 每片都把它再喂上来 → 死带独吞预算、其它带永远喂不到。修法 = 单片时间片 + 开片前判预算 + **一遍内每带最多试一片**（片间换 `--band <名字>`）+ 四条出路留可见戳；残留的 跳段与否 是口径决策 | `tests/test_pool_phase_flags.py` C6-1..C6-D4 |
| 2026-09-15 | 分带轮转 + C6_MAX_SECONDS 的「截断必须可见」+ 逐带告警 | 判据用 last_progress_at 不用布尔 done；预算到点必须留可见 stamp（否则又是看不见的降级）；逆测通过才算修好 | handoff-20260915-rev2-delta.md:122-193 |
| 2026-09-15 | 三个 _c2_* 脚本「先验引用，再归档或白名单」 | 不要直接删、也不要先加白名单；**去掉长期挂黄字的 _ROOT_LEGACY 概念**（几次之后大家就学会忽略它，比没有检查更糟）；归档守卫会拦着自己 | handoff-20260915-rev2-delta.md:214-231 |
| 2026-09-15 | P3 清 /tmp（2,128 → 2 个文件；含连接串 554 → 0） | 做法「mv → 观察 → 删」，跳过被进程打开/近期改动/锁文件；删除前设健康闸门 | handoff-20260915-rev2-delta.md:233-256 |
| 2026-09-2x | **供需四段语言漂移**（owner："id 400 是中文、id 375 是英文，**agent 端应该配置默认语言**"） | 根因：四段由**客户侧 LLM** 生成，而服务端**从不发话该用哪种语言** → agent 只能凭感觉（我手写中文 / 回填生成器只出英文）。修法：新增 `api_keys.lang` + `product_subs.lang`，**三级回落**（订阅级 → 账号级 → 按产品描述自动判，中文占比 >25% 判 zh）；`vibe_set_lang(lang, subscription_id=0)` 配置（0 = 账号默认，>0 = 单订阅覆盖，'' = 自动）；`vibe_leads` / `vibe_sd_update` 的响应回带 `lang` + `lang_source`；`vibe_sd_update` 语言不符时返回 **`lang_mismatch`**（不静默接受）；回填生成器对非 en 目标**跳过并点名**（它只会英文）；巡检 §14e 加 **`lang_drift`** 计数。实测全库 189 条有口径：en 188 / zh 1（sub 400 我手写的中文 + sub 390），修完两条后 **漂移 0**。agent 侧规则写进 `publish/vibedollar-skill/scripts/sd_gen.md`（TARGET_LANG 必须来自 `data.lang`） | `tests/test_sd_lang_guard.py`、`scripts/ops/ops_check.py`、`publish/vibedollar-skill/scripts/sd_gen.md` |
| 2026-09-2x | **供需四段 (`product_subs.sd_json`) 大面积为空** —— owner 问"Supply/Demand 之前是有的，后来为什么空了" | 三层成因（**都不是 bug，是三次决策叠加**）：① 09-03 `cd20d24` 的污染根治回填把脏值 `SET sd_json=''`（active 分支失败/文本过短也**留空**）且**不留痕**；② 09-05 `8d07ee1` 后端去 LLM **停掉 sd_json 生成** → 被清空的/失败过的再没人补；③ 此后新建订阅**从不生成**（测试账号 375@09-11、400@09-19 属"从来没有"）。证据：**09-10 备份**里 sub 344-348 的 sd_json 只有 **3 字符**（引号包围的两个单引号 = 污染值），今天 344/345 已重建（634/1122 字）、346-348 为 0；指纹 `en_only=0`（清理把 en 与 sd 一起清，而正常路径两者同写）。复现：`backfill_sd_json --dry --mode all`（active 83 / inactive 172 / active 需重建 50）+ `desc_fetch.py:150-153` 生成停用。已修：`--ids` 定向重建 + 清空**留痕**（`_sd_needs_rebuild.txt` + 打印重建命令）+ 巡检新增 §14e `sd_scope`（active 缺口径数按账号分布 + 两条修复路径）；已重建 owner 自己的 5 个（366/367/371/397/398）+ **随后全库 45 个 active 缺口径一次性重建（45/45 成功 / 67s / 0 失败 0 跳过；active 缺口径 45→0，全库有 sd 139→189，非 4-key 残留 0；巡检 §14e 转 ✅）** | `scripts/backfill_sd_json.py`、`scripts/ops/ops_check.py`、`tests/test_sd_scope_handoff.py` |
| 2026-09-21 | **把退役的机械抽词捞回来当「提示」** —— 我给冷启动回执加了 `hint_query`, 实现方式是复用 `sub_discovery._extract_terms` (按原文顺序取前 3 个词的粗分词器)。owner: 「它就不应该存在 —— 要不就是 agent 去做, 要不就是纯手动选择 sub」 | ① **不要用代码替 agent/人做词面决策**: 服务端只搬 `sd_json` 原文 (`demand_side` = 锚点词来源 / `demand_pain` = 帖子词来源), 提什么词是 agent 的活; ② **退役机制不要因为"手边有现成的"就复用** —— B3 自动腿 2026-09-09 已退役 (`v3_scheduler.py:978` 起整段注释掉), `_extract_terms` 当时就已是遗留; ③ 机械抽词的三个实测缺陷: 原文顺序取前 N 会混进动词 (`teachers want save`)、连字符被切 (`E-commerce`→`commerce`)、截断丢掉真领域词。守卫 `1h.l0` 反向钉死 (mcp_server 再 import 它就红) | `tests/test_stage_progress.py` ②k3 / ⑤m; `tests/test_doc_contract_guards.py` 1h.l0 + 1h.n/1h.o |
| 2026-09-21 | **供给闸门的"噪声词"判据丢了一半 —— 它建议删掉自己最好的供给源**。实盘: 闸门把 `beta users`(410/454 无关) 列为"噪声词、建议 vibe_keyword_remove", 把 sub `alphaandbetausers`(213/220) 列为"噪声 sub、建议移出清单"。可这两个恰恰是最对口的: `beta users` **已交付 44 条**(全表最多之一), `alphaandbetausers` 是**专门招 beta 测试者**的 sub。根因**不是新口径**, 是代码与设计背离: 设计文档 `frontend-agent-refactor-design-20260907.md:356` 写的规则是「**0 delivered + >=2 rejected**」, 而 `_noise_rows()` 早期只实现了"判过>=10 且噪声率>=90%", **把 `delivered` 整个丢掉了** —— 于是一个已经产出过买家的词, 只要历史拒绝多就会被判死 | ① **"比率高" ≠ "该退役"**: 退役建议必须带"它是否产出过"这个条件, 否则统计口径会把最好的供给源判掉 (与 skill 决策表冲突: `kw_opt.md` 明写 `delivered>0` 永不自停, flagging weak 只等于观察); ② **证据与建议要分开给**: `noise_kw`/`noise_subs` 照旧全列 (它确实是证据), 但每行加 `zero_delivered`, `why` 里把「零交付噪声词」(可停) 与「低产但有交付的词」(**不建议停**) 分开写; ③ 修完线上实测: 回执变成「低产但**有交付**的词 beta users(410/454 无关, 已交付 44, **不建议停**)…」; ④ 同类教训再次成立 —— **服务端算出来的"建议"也要被测试钉住**, 我上一轮写的 ⑥a 用例恰好把这个错误行为固化成了"应当如此" | `vibedollar_v2/pipeline/stage_progress.py::_noise_rows`; `tests/test_stage_progress.py` ⑥p/⑥p2/⑥q/⑥r/⑥s; SKILL.md / SKILL.zh-CN.md 供给门小节 |
| 2026-09-21 | **漏斗体检: 问题不在判分环节, 而是分三类**。owner: 「SD生成、判词都可能存在问题, 同时这些项目的 sub 定位和 kw 也可能存在问题, 现在的待领应该都比较旧。**所有项目都应该隔离跑完整流程**, 看看到底哪个环节有问题。**仅在判分环节未必能发现问题所在**」。于是做了**七环节漏斗** (sd 齐备与长度 / sub 清单规模 / 词面在役数与 0 命中率 / 池与交付率 / **待领年龄 + 是否还来自在役词与在清单的 sub** / 各 sub 产出 / 各词产出), 跑 10 个订阅 | 实测分出三类故障, **都不在判分环节**: ① **陈旧库存**: 342 待领 5,021 条里 **58% 来自已移出清单的 sub**、4,164 条 >7d; 343 **48%**; 352 37%; 360 22%; 359 待领 **100% >7d** —— 「待领都比较旧」被证实且规模很大; ② **sd 配错人**: 400 的 `demand_side` 只有 **49 字**且写的是「需要遛狗的**宠物主**」, 而产品是给**独立遛狗人**用的排班计费 app —— sd 描述的不是买家, 这种情况**任何问句都救不了**; ③ **整站零交付**: 278 **0/4,053**、289 **0/3,304**、286 22/3,734(1%)、359 2/134(1%) —— 278 的关键词看着是对的 (`best way to get first customers` 0/29、`cold outreach targeting on reddit` 0/22) 却全判无关, **「市场难」解释不了 0%**。④ 工具已落库 `scripts/project_funnel.py` (只读, 传订阅 id 列表即出报告) —— **这是每个项目该跑的体检**, 而不是只看交付率 | `scripts/project_funnel.py`; 后续: 对零交付项逐环节定位 (sd 重生成 to sub 清单复核 to 词面 to 库存清理) |
| 2026-09-21 | **方法验证的第二次横向对比: 实验本身没有鉴别力**。方法改成「每产品按自己的标签选腿」后, owner 要求再横向验一次。做法: 给 6 个产品各按它自己的 `demand_pain` **手写一条腿**(即新方法里 agent 该做的那步), 在各自 20 条带标签线索上测 `is_buyer` vs `+自己的腿` vs `+355的腿`。按准确率看是"都没帮上忙"(0.90 / 0.88 / 0.82), 换成精确/召回才看清根因: **4 个产品每 20 条只有 0–2 个正例** —— ① 准确率**奖励不了召回**(任何加召回的腿只可能加假阳); ② 1–2 个正例**没有统计力**; ③ PyImageSearch(1 正例)与 WalkLoop(2 正例)上**连基线也一条都抓不到** | ① **上游问题一: sd 可能配错了人** —— WalkLoop 的产品是「给**独立遛狗人**用的排班计费 app」, 而它的 `demand_side` 写的是「需要遛狗的**宠物主**」(那是遛狗人的客户, 不是买家)。**验证问句之前先验 sd 与产品是否同一个人**; 若 sd 描述的不是买家, **任何问句都救不了**; ② **上游问题二: 20 条/产品不够** —— 355 能做出消融是因为它有 **250 条平衡标签(125/125)**; 别的产品必须**按标签分层抽样**(如各 50 正/50 负)而不是随机抽 20; ③ **这是本轮第 4 次「缺对照」**: (1) 用被测者的输出当基准 (§15.2→§15.5 反转) / (2) 用一个产品当全世界 (§16) / (3) 按模型的输出选样本 (§15.5→§17 闸门从"减半"变负贡献) / (4) **不平衡小样本上比准确率** (§18); ④ 已写进 `jev_gen.md` 的验证流程: 样本分层 + 先验 sd | `docs/jev-shadow-eval-20260921.md` §18; `publish/vibedollar-skill/scripts/jev_gen.md` |
| 2026-09-21 | **横向对比: 一个产品的验证不能当通用**。owner: 「隔离测试需要进行几个产品的横向对比才行, 不然容易跑偏」。§15 全部结论只在 sub 355 (产品=vibedollar 自己, demand_side 形状特殊) 上得出 —— 于是**把 355 的 4 个问句原样搬到 6 个不同领域的产品上**(遛狗排班/抗拖延/视觉教学/非营利/自由职业税务/线索工具, 各 20 条带正文已判线索, 标签用**客户自己的判定**)。结果 **6 个产品无一例外都变差**: 跨产品准确率 **0.89 (只问产品相对的 `is_buyer`) → 0.82 (加 `acquisition_ask`) → 0.77 (再加闸门对)** | ① **`is_buyer` 是唯一跨产品稳的基线** —— 它靠 state 注入做到产品相对; `acquisition_ask` 我原以为"通用", 其实隐含「买家在求获客」, 在 Boardable(0 正例)/PyImageSearch/WalkLoop 上**触发即假阳**; ② **§15 的「设计 C 胜出」是 355 专属结论, 不能作为通用默认发布** —— 这反过来**证实 per-subscription 问句的设计是对的**: 问题不在"闸门这个结构", 而在"把某个产品的闸门当成结构本身"; ③ 流程修正 (已写进 `jev_gen.md` 与 `jev_example.json` 的 `_note`): **起点用 `is_buyer`**, 每加一条产品专属的腿必须在**该产品自己的标签**上证明不劣于基线, **别把任何产品的问句当模板**; ④ 副产物: 按标注量排序前 8 的订阅**全是 Reddit 线索工具** —— **单看数据量挑产品会挑不出多样性**, 横向对比要按**领域**挑 | `docs/jev-shadow-eval-20260921.md` §16; `publish/vibedollar-skill/scripts/jev_gen.md` §1.5 |
| 2026-09-21 | **把「问句」从通用引擎里拿出来 —— 它是需求画像的函数, 不是通用件**。owner 指出: `own_ask`(在为自己的产品要东西)/`seller` 是从 **vibedollar 这个订阅的 demand_side 反推**的, 写进 `score_batch.py` 等于**把某一个订阅的画硬编码进通用引擎** —— 正是 core/01 禁止的隐藏语义机制, 只是从服务端挪到了 skill 脚本里。**更糟的是原来那两个问句已经有这个问题**: `is_buyer` 是产品相对的(靠 state 注入, 通用 ✓), 但 `acquisition_ask`("作者在求获客/用户/销量")本身就带"产品卖给想获客的人"的假设 —— 对美甲机/剃须刀/SaaS 监控的买家根本不成立 (我早先埋的 overfit) | 改法 (owner 定调: **4 问句的形式通用, 词句每订阅自己写**): ① `score_batch.py --engine jev` 改为读 **`data/jev_<sid>.json`** (与 `data/sd_<sid>.md` 同族), **缺文件直接报错并指向 `scripts/jev_gen.md`** —— 刻意不内建默认; ② 引擎只留**通用结构**: 多条 need 取 OR(保召回) + 可选闸门对 `gate_yes ∧ ¬gate_no`(**合取**, 治漏掉的那一类) + 升级带=任一判定用信号落在 `[0.3,0.7]`(实测把 `gate_no` 也拉进带会把复核量从 44% 推到 55-63% 而收益相同) + 契约 `relevant ⟺ score>=60` + 离线回放(旧两问记录自动走 legacy); ③ 新增 `scripts/jev_gen.md`: 教 agent 从**自己的 sd** 推导问句, 并给出**可复制的验证流程**(跑一批→聚类被改判的条目→那一簇就是漏掉的类→加闸门对→**给自动带抽样贴标签再定价**)与那条教训(**别用被测者的输出当基准** —— 我因此先得出过"改进都更差"的反向结论); ④ 随包只带**实例** `scripts/jev_example.json`(vibedollar 的, 标明不是模板); ⑤ 守卫 `④a~④k`(闸门是合取 / gate_no 不进带 / 契约 / **代码里不许有内建问句函数** / 缺文件指向 jev_gen) | `publish/vibedollar-skill/scripts/jev_gen.md`; `scripts/score_batch.py`; `tests/test_jev_engine.py` ④a~④k |
| 2026-09-21 | **第三/第四问句补齐标签后**结论反转: **设计 C (两问 OR + 闸门 p3∧¬p4) 把误差从 41 降到 18 (-56%)**。做法: 从「Jev 判无关且无人复核」的 126 条里**按 p3 分层抽样**(全部 41 条 p3>=0.5 + 60 条对照) 剥掉一切模型痕迹后独立盲判 101 条, 隔离审计 PASS 零写入。判别力: p3>=0.5 组真值 relevant **56%** vs p3<0.5 组 **3%**。**两个副产品**: ① 当前管线**在自动带的静默漏判率约 21%**(126 条里约 26 条其实是线索) —— 正是 `confidence` 落库+抽检要盯的地方; ② 闸门翻过来的 30 条里 20 条真值 relevant (精确率 67%)。带宽取舍: 两问带 37% / **+p3带 44%** / +闸门冲突 43% / 把 p4 也加进来 55-63% 不划算 → 建议**决策用 C、带宽用「两问带 ∪ p3带」** | ⚠️ **§15.2 那个「新设计都更差」的结论是我的基准错了** —— 当时拿 Jev 自己的判定当真值, 而未被复核的条目**从没人看过**。补齐真标签后 C 明显优于现状。**方法论: 没有标签就没有定价; 而「用被测者的输出当基准」是最隐蔽的一种自欺**。改动清单 (待做): 4 个问句 (原两问 + own_ask + seller)、`jev_decide4` (含契约 relevant ⟺ score>=60)、升级带 = 两问带 ∪ p3带、离线回放兼容旧的两问记录 | `docs/jev-shadow-eval-20260921.md` §15.5; `_kw_mine/auto_verdicts.json` |
| 2026-09-21 | **第三/第四问句实验: `p3` 能识别那个类, 但实验测不出它的价格**。§14.6 的猜想是「加一个专治『自己做早期产品求反馈』类的问句就能压窄 37% 的升级带」。在两批隔离跑的全部 **263 条已判条目**上离线重放(零领取): `p3`=作者在为**自己的**产品要东西; `p4`=作者**不是**买家(卖服务/推销自家工具/晒跑通系统/找合伙)。结果: `p3` 抓住 **13/16** 已知漏判(且多为 0.90–0.98), 升级带 36%→**18%**; 但四种设计与基准的误差是 A 两问 OR **16** / B 三问 OR **44** / C 两问 OR + 闸门 `p3∧¬p4` **33** / D 更严 **24** —— **三种新设计都比现状 A 差** | ⚠️ **但这个对比不能定论, 偏差必须说清**: 误差基准 `final` 对**未被复核的条目**就是 Jev 自己的判定, 不是真值 —— 被 agent 复核过的只有升级带那 86 条, 其余(含全部自动带)**从没人看过**。所以 B/C/D 的「误伤 30–41 条」真实含义是「Jev 判无关、新闸门会翻过来」, **它们该不该是 relevant 现在没有标签**。即: 实验证明**这一类可检测**, 但**测不出闸门的价格**。**下一步: 给自动带(静默错误住的地方)分层抽样贴标签**, 再用真标签重跑对比表; 只有 `p3 ∧ ¬p4` 在真标签上仍不劣于 A, 才谈写进 score_batch。**方法论: 若直接照猜想改代码, 就是拿一个未经定价的闸门去动真实管线** | `docs/jev-shadow-eval-20260921.md` §15; `_kw_mine/tq_input.json` / `tq_out.json` / `tq4_out.json` |
| 2026-09-21 | **真实流两批合计 234 条: agent 复核 37% (省 63%), 且升级带被一个「类」占满**。batch1 117 领/51 relevant(43.6%)/升级带 42%/覆盖 9; batch2 117 领/67 relevant(57.3%)/升级带 32%/覆盖 15。两批审计都**逐行对上**(delivered/rejected/scoring_feedback/new 全部能被自报解释)。**最有价值: 第 2 批 14 条 irr->rel 里 11 条是同一个类** —— 「自己做早期产品、在 Reddit 求 honest feedback / 求早期用户」, 而这正是 owner 口径裁定明确要收的那类; 更关键的是 **Jev 在同一轮内自相矛盾**(交付 4249756/4249758 却拒 4249534/4249757/4249613 同型帖) → **两问 OR 漏掉了一个边界清晰的类**, 改进方向很具体: 加第三个问句或改 acquisition_ask 措辞, 预期能显著压窄 37% 的升级带 | ① 修正 §14 的量级: C 重放预测省 74% 是**高估**(样本被「历史拒绝」主导), 真实流是 **省 63%**; ② **流程教训一: 隔离包是快照, 改了 skill 必须刷新它** —— batch2 用了修 score 契约之前的副本, 于是 agent 把「score 50/52/51/58 却 relevant」报成线上缺陷, 其实那是旧客户端产物(已刷新包并核对); ③ **流程教训二: hint 跨部署不可比** —— agent 观察到「数字相同却不同 hint」, 根因是两次 peek 之间我部署了 PAIR_MIN_ELSEWHERE; 它提的要求是对的(**hint 必须能由该行自带数据复现**), 现已带上 kw_elsewhere_judged/sub_other_kw_judged 并把阈值写进 SKILL; ④ 顺带修 hint 两处: 对照样本不足给 None(不再误归因)、**新增「词与 sub 都差」档**(原会笼统归到「词面问题」, 让人以为停词就够); ⑤ 新发现闸门**在 0.9 线上抖动**(closed testing 0.867<->0.913 反复开关) —— 下一轮若还抖, 考虑加迟滞 | `docs/jev-shadow-eval-20260921.md` §14.5/§14.6; `tests/test_stage_progress.py` 网格j~网格n |
| 2026-09-21 | **A/B 隔离跑首轮 (sub 355, Jev 三段式) —— 一轮真实交付 + 两个 sub 的处置建议, 并查出我自己 4 个缺陷**。隔离包只放 skill + 两个 key, agent 全程未读仓库; 跑法 `score_batch.py --sub 355 --limit 50 --engine jev`。结果: 领 **29** (starter 单次领取上限 30 把 --limit 50 clamp 了) / 判 29 / **relevant 20 (69%)** / 升级带 10 条 (34%) / agent 与 Jev 不一致 **2** 条并 `override=True` 覆盖 (Jev 在升级带的错率 2/10=20%, 而自动带 0 条被动过)。**隔离审计与自报逐行对上**: delivered_log +20 / lead_pool.delivered +20 / rejected +9 / scoring_feedback +31 (=29 判 + 2 覆盖) / new −30 —— 每一行都能被自报解释, 没有无法解释的写入 | ① **B 的结论推翻了我的判断**: agent 建议 **两个 sub 都留** —— 依据是产品**自己的纪律**「`delivered>0` 不自退, 只有 zero-delivered 才是退役候选」(startups 13 交付 / Entrepreneur 5 交付, 都不在 `low_yield.subs`, `gate=false`); 且 4 个低产格 `hint=sub 问题` 而非 `配对问题`(排除格是治配对的工具, 不适用), `unclaimed=0` 已捞干(声明排除零收益), `sub_rate_other_kw` 0.26–0.29 说明是**全 sub 均匀低产而非局部塌陷**。**我先前「三个信号指向它俩」的框架忽略了产品自己的退役纪律**; ② **它查出我 4 个缺陷**: (a) **`score` 违反契约** —— OR 规则下 max(p)=0.5 → relevant 但 score=50 < 60, 与 judge_prompt「relevant iff score>=60」自相矛盾(实测 3 条), 已夹到契约边界 + 守卫 ③a~③d; (b) `escalate_note` 文案仍写「两问不一致」(判据已换成概率带) —— 已修; (c) `vibe_pair_exclude` 没进 SKILL 工具表 —— 已补; (d) 一条排除格 note 写着「复测: 保留」却仍在清单(我 live 测试遗留) —— 已改写清楚。**教训: 隔离跑的价值不只是「验证管线」, 它是个不共享我上下文的审查者 —— 4 条里 3 条是我自己的盲区** | `_blind_round5/report.json`; `tests/test_jev_engine.py` ③a~③d; `publish/vibedollar-skill/scripts/score_batch.py` |
| 2026-09-21 | **(词 × sub) 排除格落地 —— 把「这个词, 但不要在那个 sub」变成可声明、可持续的动作**。① 证据面 `stats.pairs` 已上线(见下一行); ② 动作面新增 `vibe_pair_exclude(subscription_id, kw, sub, mode(list/add/remove), note)` + 表 `pair_kw_exclude`(软删留痕), 生效在 `product_match._pool_raw` 入池前 —— 且**在写 `scored_posts` 之前**, 所以撤销后这些帖还能被重新考虑(写进去就再也回不来)。实测声明了 7 个盲判实测 ≤17% 的坏配对(含 `closed testing × b2bmarketing` 13% / `test yours back × b2bmarketing` 0-14)。**服务端只执行不决策**: 排除格由调用方声明, 服务端只把交付率算好摆在 `stats.pairs`, 绝不按阈值自动停捞(反向守卫: 排除表不读交付率) | ⚠️ **实测坑二连**(都是「看起来生效其实没生效」): ① 插入时 `removed_at` 写**空字符串**, 而查询判 `removed_at IS NULL` —— **空串 IS NULL 为假**, 于是 `add` 成功但 `list` 永远 0 条; 修成 `(removed_at IS NULL OR removed_at='')` 并两端同步(`pair_exclude_set` 同样漏了)。**教训: 空串 ≠ NULL, 判空要么统一写 NULL, 要么两种都认**; ② list 模式走 read 桶而 add/remove 走 write 桶(与 `vibe_sub_list_update` 同款)。守卫 `tests/test_pair_exclude.py` 排除格a~排除格o (纯函数 + 静态接线 + 三条反向) | `vibedollar_v2/pipeline/product_match.py::pair_exclude_set/is_excluded`; `vibedollar_v2/mcp_server.py::vibe_pair_exclude`; `docs/core/03` read 桶 18→19 |
| 2026-09-21 | **回执补上「(词 × sub) 网格」这一层 —— 以及一个被静默吞掉的 NameError**。由来: 实测**同一个词能在一个 sub 95%、在另一个 sub 0%** (`closed testing` 全局 95% / 在 `b2bmarketing` 13%; `feedback wanted` 全局 65% / 在 `Entrepreneur` 7%), 于是低精度被误读成「这个 sub 不行」, 差点把 4 个**人群没问题**的 sub 删掉。修法: `todo.supply.stats` 新增 `pairs` (词 × sub 的入池/交付/拒绝/交付率 + `in_list`), 每格另带 `kw_rate_elsewhere` / `sub_rate_other_kw` (**扣掉本格**后在别处的交付率) 与 `hint` (配对问题 / 词面问题 / sub 问题) —— 把这次人工做的交叉诊断变成回执字段, 且**服务端不据此做任何动作**(零决策, `hint` 只是确定性分类)。纯计算放 `stage_progress.pair_stats` 以便离线单测 | ⚠️ **同时抓出一个静默降级**: 接线时漏了 `_sp` 的**局部 import**(`_sp` 只在别的函数里 import), `NameError` 被 `except: return {}` 吞掉 —— 回执显示 `stats keys=[]` 而**没有任何报错**, agent 会以为「没有数据」。修法: ① 本函数自己 import; ② except 改为返回 `{_error: ...}` —— **静默降级 = 教人忽略红灯** (与「文档/响应契约不许静默消失」同族); ③ 新增守卫 `stat.a~stat.e` (含反向: 不许出现静默空返回)。**教训: 局部 import 的函数里, 「别处 import 过」不等于「这里有」** | `vibedollar_v2/pipeline/stage_progress.py::pair_stats`; `tests/test_stage_progress.py` 网格a~网格i; `tests/test_doc_contract_guards.py` stat.*; 两份 SKILL 的供给门小节 |
| 2026-09-21 | **「词精度」必须按 (sub × 词) 看 —— 同一个词能在一个 sub 95%、在另一个 sub 0%**。四个待决 sub 的库存精度实测: `SaaSSales` 28% / `startups` 20% / `Entrepreneur` 18% / `b2bmarketing` **13%** (各抽 60 条独立盲判, 隔离审计 PASS)。但**语言扫描说 `startups` 的人群是 YES ~60%** —— 两个证据打架。机制诊断 (按 sub × 词 交叉) 给出答案: 这几个 sub 的库存几乎全由 `feedback wanted` / `closed testing` / `test yours back` / `early users` 捞入, 而这些词在**别处**精度很高: `closed testing` 全局 **95%** 在 `b2bmarketing` 只有 13%; `feedback wanted` 全局 65% 在 `Entrepreneur` 只有 **7%**; `test yours back` 在 `b2bmarketing` **0/14** | ① **先查机制再动 sub**: 低精度有两种解释 —— sub 不对, 或我们的词在那个 sub 里捞错了东西; 处置完全不同 (删 sub vs 修配对); ② 本条是**后者**: 人群没问题, 是配对问题 —— 所以**不删任何 sub**(删了会连对的人一起扔掉), 改为按配对清理实测 ≤17% 且抽样 ≥5 的 7 个交叉 (清 **140 行**, 零账目影响); ③ 撤掉 `prospeo` —— 本会话我自己加的竞品词, 唯一实测 **0/9**, 加入证据只有 n=3 (第二次把薄证据当证据); ④ **产品缺口**: 搜索面是 (词 × sub 清单), 但质量信号是 per (词, sub) —— 产品层面**无法表达「这个词, 但不要在那个 sub」**, 只能事后清库存且会被重新捞回 | `scripts/pair_precision_20260921.json`; `vibe_opt_log(outcome=pair_purge)` |
| 2026-09-21 | **口径债还完 —— 旧口径的伤害是「集中」的, 不是「普遍」的**。清单内 12 个 sub 的全部 545 条 `status=rejected` (alphaandbetausers 那 9 条上一轮已重判) 做独立盲判 (两批并行 273+272, 判者看不到旧判定, 隔离审计 **PASS** 零写入): **翻案 105 条 = 19%**, 维持无关 440 条。分布极不均匀: `indiehackers` 38% / `SideProject` 25% / `buildinpublic` 22% / `SaaS` 20% / `GrowthHacking` 14% / `AppBusiness` 12% / `startups` 3% / **`Entrepreneur` `b2bmarketing` `startup` `SaaSSales` 均 0%** | ① **别把口径修复讲成「以前全错」**: 同一个旧口径在 `alphaandbetausers` (招募文化) 毁掉 96%, 在别的 sub 只毁掉 19% —— 伤害集中在**「招募自家首批用户/测试者」这一种形态**上; ② **交付率全部上修** (旧→新): alphaandbetausers 3.2→**96%** / indiehackers 26→**55%** / SideProject 18→**39%** / buildinpublic 11→**31%** / SaaS 28→**42%** / AppBusiness 37→47% / GrowthHacking 19→30%; ③ **排序变了**: 修正后 `startups`(22%) 与 `Entrepreneur`(25%) 变成清单里最差的两个 —— 与语言扫描独立给出的结论**吻合** (startups 翻案率仅 3%, Entrepreneur 判 PARTIAL 且提不出词), 两个方法互相印证; ④ 判据只认 `lead_pool.status`, **不看 JOIN 到的那行旧判定** (§3.10 的教训已内建) | `scripts/caliber_debt_backfill_20260921.json`; `docs/lead-relevance-caliber-20260921.md` |
| 2026-09-21 | **清单级语言扫描第二批 —— 同一个模式再次成立: 收益在筛 sub, 不在加词**。扫 b2bmarketing / automation / SocialMediaMarketing / SaaSSales (各 200 条 = 100 最新+100 最旧; 这 4 个 sub 只有 8–13 条被判定过, 语言扫描是唯一判据)。audience_check: `SaaSSales`=partial ~40% (最贴近目标) / `b2bmarketing`=partial ~40% (~30% 是卖外呼·营销服务的 agency) / **`automation`=NO ~18%** (200 条里 asking-to-get-customers 命中 **0**; 同时是本订阅交付率最低的 sub) / **`SocialMediaMarketing`=NO ~12%** (社媒代运营/服务买卖集市) | 移出 `automation` + `SocialMediaMarketing` (清 78 条 out-of-scope 库存)。**两批 17 个候选词只采纳 1 个** (`prospeo` 竞品词, 90 条命中), 否决理由三类: ① **口径闸** —— `b2b leads`/`decision makers`/`buying signals`/`lead quality`/`high-intent buyers` 是 **lead gen agency 的行话**(卖方语言), 不是买家语言; ② **容量闸** —— 17 个候选合计命中 **6683** 条, 会把未领库存从 7960 推到 **14.6k**, 远超 `quota_left 4164`; ③ **按词实测定律(最有用)** —— `first saas customers`(765)/`first b2b customers`(240)/`saas customers`(1585) 看着最对口, 但属 **`first X customers/users` 词族**, 该家族上一轮**实测精度仅 18%/25%** —— **家族相似不是证据, 实测才是**。两批合计: 清单 16 → **12 个 sub**, 采纳 1 词, 清 97 条库存。隔离审计两批均 **PASS** (零写入) | `publish/vibedollar-skill/scripts/kw_mine.md` §清单级扫描; `docs/core/08 §3.9` |
| 2026-09-21 | **「扫高精度人群 sub」这条路首跑 —— 它的价值首先在筛 sub, 不在加词**。owner 问:(a) 每个有命中的 sub 是否都该抽 100–200 条扫一遍, 弄清不同 sub 的人究竟怎么说;(b) 从一个 sub 提的词应该能覆盖所有 sub 吧? 实测回答 (b): **成立** —— 从 `alphaandbetausers` 一个 sub 提的 17 个词, 每个覆盖 6–16 个 sub, **词源 sub 之外的命中占 24%–88%**(`test yours back` 79% / `honest feedback` 85% / `feedback wanted` 87%), 16 个 in-list sub 里 6 个被全部 17 词命中。**但覆盖极不均匀**: AffiliateMarket 只被 6 个词覆盖、startup 6、Entrepreneur 8、LeadGeneration 9, 而 SideProject/SaaS 是 17 —— 覆盖矩阵本身就是「该扫哪个」的排序依据 | 于是对 4 个低覆盖 sub 各抽 **200 条(100 最新+100 最旧, 刻意分层防只看最近)** 做语言扫描 (独立 agent + §3.9 隔离审计, 首跑 **PASS** 零写入)。结果: `startup`=**YES**(~60% 现役早期创始人卡在首批用户)/ `Entrepreneur`=PARTIAL(提不出词)/ **`LeadGeneration`=NO**(卖 lead gen 服务的 + 买线索的本地生意)/ **`AffiliateMarket`=NO**(联盟客/供给侧+招募方+刷单) → **两个移出搜索面**, 清 19 条 out-of-scope 库存。**提词 0 个采纳**: `co-founder`(510 命中)被口径 NO 列表直接排除(找合伙人不算线索) —— **频次≠可用词**; `product feedback`(3071) 家族相似但会把库存推到 11k 远超 `quota_left 4164` → 记录待用。教训: ① **「扫 sub」的第一收益是清单质量, 第二才是词表**; ② 落库前必须过**口径闸 + 容量闸**; ③ 覆盖矩阵(词×sub 命中分布)是比「有没有命中」更好的 sub 排序依据 | `publish/vibedollar-skill/scripts/kw_mine.md` §清单级扫描; `vibedollar_v2/mcp_server.py::vibe_sub_corpus` |
| 2026-09-21 | **旧口径造成的伤害可以量化, 也可以按判分修回来**。r/alphaandbetausers 历史 **213 条**被旧口径判为 rejected (交付率 **7/220 = 3.2%**), 这就是闸门当初把它标成"噪声 sub、建议移出清单"的全部依据。按新口径把它**全部**重判一遍 (独立盲判, 判者看不到旧判定, 且这次连隔离协议一起执行: 禁读仓库/禁联网/禁调 API): **204 条翻案 (95.8%)**, 只有 9 条仍判无关 (卖测试服务的同行 / 纯技术随笔 / 无 ask 的成果复盘 / 已 17k+ 下载的成熟开源项目 / 炫 EF·a16z / marketplace 招供给方 / 非 SaaS 的 T 恤商家) —— 9 条的理由逐条合理, 说明判者**并非一律放行** | ① **口径错误的代价是可测量的**: 一个数字 (3.2%) 差点让最好的 sub 被永久删掉, 而它其实是 **209/220 = 95%**; ② 回填走 `vibe_submit_score(override=true)` 逐条覆盖 + 每条带审计理由 (写明"原判产自旧口径 + owner 裁定了什么"), 不静默改写; ③ 顺带修掉我自己的取数错误: `LEFT JOIN scoring_feedback` 把 213 撑成 217 (同一 lead 两条 feedback 是"回收重评"的合法路径, 全库 104 组) —— **JOIN 后必须按主键去重再计数**; ④ 修复后的下游效果: sub 355 交付 186 → **388**; 闸门 `noise_kw` **变空** (beta users / pre-launch 自己掉出噪声名单), 只剩 automation 且标"不建议移" —— 与 §3.9 的闸门修复闭环 | `scripts/ab_rejudge_alphaandbetausers_20260921.json`; `docs/lead-relevance-caliber-20260921.md` |
| 2026-09-21 | **用代理指标替客户做库存决策 —— 代理被实测证伪**。kw_mine 首跑把 17 个词一次性落库, 未领库存 972 → 12134 (而剩余领取配额只有 4164, **供给 2.9 倍**)。owner 要求「请不清要根据判分来, 不是主观臆测」。我先给的两条「直觉」全错: 怀疑 `honest feedback` 是泛词(命中 4052) → 实测精度 **90%**; 以为 `test for test`/`test yours back` 是互测黑话很精准 → `test for test` 实测 **0%** (FTS 是 AND 语义, 它等于「含 test + 含 for」, 捞进 IPTV 联盟软文 / C 单元测试框架 / 广告代理刷屏) | ① **判据要落在判分上**: 按 kw 分层抽样未领取库存(每词 20 条, **不调 vibe_leads = 不领取不计费**), **剥掉 kw 列**后交独立 agent 盲判(定稿口径+产品上下文), 367 条 → 每词精度才可量化; ② 库存加权精度 52%, 清掉 `test for test`(0%)/`first customers`(18%)/`first user`(25%) 的库存后 **76%** —— 释放 4191 行, 期望只丢 237 条相关, 而领取是**按 sub 轮转**(lead_order.py) 挑不了好的, 换掉低分行是净赚; ③ 动作: 低精度但词形对口的**保词清库存**(`vibe_pool_purge`, 只删 status='new' 零账目影响), 低精度且词形泛的**删词**(`vibe_keyword_remove` 自动清库存); ④ 手动词不删。教训: **代理指标(提问率/命中量/词形)只能提假设, 不能做决定** | `scripts/kw_precision_alphaandbetausers_20260921.json`; `publish/vibedollar-skill/scripts/kw_mine.md` |
| 2026-09-21 | **高精度人群 sub 的语料没人能读** —— owner: 「alphaandbetausers 确实是有效 sub, 里边所有帖子几乎可以说都是 vibedollar 的潜在客户, 也许我们需要一种从精准人群画像 sub 中逐贴全量扫描从而进一步提炼 kw 的路径」。查下来: 工具面能**挑 sub**(`vibe_sub_catalog`/`vibe_sub_search`) 也能**读池内线索**(`vibe_leads`), 但**读不到某个 sub 的语料本身** —— `post_store` 里 alphaandbetausers 有 3417 帖 + 5943 评, 却没有出口给消费方读。于是"先定人群、再由语料定词"这条方向根本走不通 | ① 新增纯读工具 `vibe_sub_corpus` (**服务端零语义**: 只按 `created_utc` 确定性翻页 + 返回原文, 不筛选/不排序语义/不抽词/不打分 —— 因为 owner 已定调「机械抽词就不应该存在, 要不就是 agent 去做」); ② **没有 sort=top**: 排序语义归 agent, 服务端不排; ③ 配套 skill 脚本 `kw_mine.md` 写清走法 (选人群 sub → 标题优先全量扫 → 分块提词 → 对**全状态**去重 → `add_batch` + `opt_log` 留审计) 与三者分工 (`kw_init` 推词 / **`kw_mine` 实证词** / `kw_opt` 用命中取舍); ④ 实测 3417 帖全量扫 = **7 次调用 / 15 秒**, 两页无重叠且时间单调; ⑤ 顺带查出表头工具计数漂了 3 个且漏列 5 个在役工具 → 加守卫 1i.a~1i.e 直接数 decorator | `vibedollar_v2/mcp_server.py::vibe_sub_corpus`; `publish/vibedollar-skill/scripts/kw_mine.md`; `tests/test_doc_contract_guards.py` 1i.* |
| 2026-09-21 | **「噪声词 / 噪声 sub」的结论是旧判定口径的产物, 不是帖子的性质** —— 供给闸门据 `beta users`(410/454 无关)、`pre-launch`(36/40)、sub `automation`(9/10) 建议删词 / 移出清单; 而最刺眼的证据是反向的: sub **`alphaandbetausers` 220 条只交付 7 = 3.2%**, 被当成"最脏的 sub"移出了清单。可一个**专门招 alpha/beta 测试者**的 sub, 怎么可能对一个卖「帮你找到首批客户」的订阅是 3.2%? 根因: 旧口径把「招募自家首批用户/测试者」「问别人怎么拿到首批用户」判为无关 —— owner 已裁定这两类**就是**有诉求 (自己面临同样问题, 在找解法); 本订阅 `demand_side` 原文也写着 "… who have a product (**or are pre-launch**) and are actively looking for their first customers"。被筛掉的是口径, 不是帖子 | ① **交付率低先怀疑口径, 再怀疑词**: 一个词/sub 的"噪声率"是**判定口径的函数** —— 口径一改, 同一批数据可以从 3.2% 翻身成主要供给源; ② **口径变更必须回溯地列出哪些历史结论作废**, 否则新口径只作用于新数据, 旧错误结论仍继续在闸门/清单里生效 (这次就差点把最对口的 sub 永久删掉); ③ 处置: **不删** `beta users`/`pre-launch`、**不清**那 6 条未领取库存 (按新口径领), 反而把 `alphaandbetausers` **加回清单** (`mode=add`, 服务端重新取货), `vibe_opt_log(outcome="kept")` 留痕; ④ 历史那 213 条判定**不静默改写**, 单独评估回填 | `docs/lead-relevance-caliber-20260921.md`; `docs/jev-shadow-eval-20260921.md` §8 / §11 |
| 2026-09-21 | **评测把「订阅的产品上下文」丢了 —— 于是把 30 个产品的线索混在一个桶里判**。做 Jev 影子评测时, 我用一句写死的问句(「这帖适合一个给创始人导流的服务吗」)去评 `scoring_feedback` 抽样, 而那批样本覆盖 **30 个不同订阅 / 30 个不同产品** (DapDip / Hurdlr / Niche Academy / 电动剃须刀 / 美甲机…) —— 等于拿 vibedollar 自己的产品去判**别人的订阅**。结果一致率只有 0.60–0.64, 我还据此写下了「**我们的标注比模型脏**」并在文档里举了一串例子 (「Nail tips?」等)。**结论是错的**: 那些帖子属于美甲类客户订阅, 对那个产品就是需求帖 | ① **判定永远带产品上下文**: 生产链路本来就注入 `sd_json`(`score_batch.py` 读它 / 服务端注入 `[SUPPLY/DEMAND STRUCTURE]`), 评测**必须复刻**同一份 state, 否则测的不是同一个任务; ② **跨订阅混样是陷阱**: `scoring_feedback` 是账号口径, 同一 lead 在不同订阅下有不同正误, 抽样必须按 `(lead_id, sub_id)` 去重并带 `product`/`sd_json`; ③ 修正后一致率 **0.825 / FP=0** (n=80, 290ms/条) —— 差的 0.22 全是评测口径造成的。教训: **评测异常先怀疑评测**, 尤其在拿它给模型或数据定罪之前 | `scripts/jev_eval.py` (v3 带上下文); `docs/jev-shadow-eval-20260921.md` |
| 2026-09-21 | **app 端把 agent 的限流桶吃掉了**（owner: 「agent 端的桶不被 app 端占用, 保证 agent 流畅运行是关键」）。限流桶键原来是 `(api_key, kind)` —— app 与 agent 用**同一个 key 同一个桶**; 而 app 的 24 个工具里只有 `vibe_leads` 会带 `source='web'` 被认出来, 其余全算 agent。实测 app 开一次相关线索面板 = **100 次 read**（starter 读桶 240/分钟, 一次 42%）, agent 的感知轮会被自己的 UI 挤死 | **限流桶按调用方分离**: 桶键 `(api_key, kind, channel)`, channel = `agent`(MCP 客户端) / `web`(app 工作台)。身份判定: app 是**浏览器跨源**调用（页面在 vibedollar.net, 端点 mcp.vibedollar.net）→ 必带 `Origin`/`Referer`; MCP 客户端不带。web 的 `pipeline`/`write` 与 agent **同值**（计费/写入语义不变）, 只有 `read` 更宽（480/960/1920 vs 120/240/480）—— 因为 app 一屏就可能上百次读。⚠️ `Origin` 可伪造 → **不是安全边界**, 只是「谁在用」的尽力判定。回执 `rate` 加 `channel` 字段。实测: web 连打 26 次后, agent 计数只 +1 / 余量只减 1 | `tests/test_rate_channel_split.py` ①a~③d; `vibedollar_v2/mcp_server.py::_caller_channel` / `_RATE_BUCKETS_WEB` |
| 2026-09-21 | **相关线索面板「按行自动取建议」+ 只做内存缓存 = 每次刷新 N 次读调用**（owner 问「使用 app 浏览的时候也会消耗调用次数？」时顺出来的）。实测 sub 355: 面板 100 行 → **冷启动 100 次 `vibe_outreach_advice`**（starter 读桶 240/分钟, 一次吃掉 **42%**）; `OUT_ADV` 只是内存缓存 → **F5 / 重开标签 / 换账号全丢, 再从头取一遍**（队列错峰只削峰不减总量）。顺带发现第二个 bug: 登出清理写死 `vibedollar_wbc_` 前缀, 而 `WBC_KEY_PREFIX` 09-12 已升到 `vibedollar_wbc2_` → **前缀永远匹配不上, 登出从没清掉工作台缓存** | ① 客户端缓存**必须跨刷新**（sessionStorage, 按账号键, 带新鲜期）—— 内存缓存在「用户按 F5」面前等于没有; ② 持久化只存渲染用到的字段, **丢掉 `draft_prompt`** 这类大字段, 且落盘去抖（100 张卡 ≠ 100 次整表序列化）; ③ **前缀/常量要单一真源**: 登出清理遍历 `SESSION_KEY_PREFIXES`, 守卫逐条断言每个 `*_KEY_PREFIX` 都在表里（防「改了前缀忘了清理」）; ④ 顺带: `check_asset_versions.py --update` **不能替代 bump `?v=`** —— 它只记录当前状态, 先 update 再 bump 等于把新内容挂在旧 URL 下, 边缘缓存照样发旧文件 | `tests/test_app_advice_chips.py` ⑧a~⑧i / ⑨a~⑨d; 实测: 冷启动 100 → 刷新后 **0**, 草稿块 100→100 不变 |
| 2026-09-21 | **反向漂移白名单两头都错**: ① `*.bak` / `*.bak_*` 放过 → 业务机 `vibedollar_v2/` `scripts/` `ops/` 下**积了 158 个 (11 MB) 散落备份** (09-07~09-13) 长期无人看见; **运维机同病 43 个 (4.2 MB)**, 含 15 个整目录 `scripts.bak_*.tar.gz`(可能裹着旧凭据 —— 与 09-11 `scripts/qa_*.json` 明文 key 同族风险) (而 `backup/` 根本不在扫描面 `_rd_dirs`, 所以这两条白名单**唯一**的作用就是藏垃圾; `tests/test_reverse_drift.py` 甚至把它们当"应当放过"钉住了); ② `_fetch_rate.step`(取货节奏**档位下标**, `pool_phase_supervisor.sh` 正常写) 没白名单 → 常态运行文件一直报 🟡 反向漂移 | 白名单两头都要盯: **能藏垃圾的条目要问"扫描面里真的会有它吗"**(backup/ 不在扫描面 → 该类白名单没有存在理由), **常态运行文件要进白名单**(长期挂黄 = 教会大家忽略黄色, 与 `_ROOT_LEGACY` 同款教训)。修法: 删两条 `.bak*` + 加 `*.step`; 逆测从"必须放过"翻成"**必须报警**" | `tests/test_reverse_drift.py` R3c/R3c2; `scripts/ops/ops_check.py` §15 |
| 2026-09-21 | **B3 机械抽词模块整体删除**（`pipeline/sub_discovery.py` + `--discover` CLI + `DISCOVERY_LIMIT`）—— owner: 「删掉」。它的自动腿 2026-09-09 就退役了，留下的是「人工触发机械选 sub」 | 退役机制要么**删干净**、要么明确标注可手动调的场景；留着一个能跑的老入口，迟早有人（我自己就是）顺手复用。选 sub 的合法路径只有两条: **agent 从目录里搜** (`vibe_sub_catalog` / `vibe_sub_search`) **或客户手动指定**。表 `sub_discovery_log` 保留为历史留痕（已无代码消费者）| `docs/architecture-panorama.md`、`docs/core/02-data-model.md`、`docs/backend-llm-map.md` |
| 2026-09-21 | **把「用户会说的话」当成「用户是谁」的搜索词** —— 冷启动给 agent 的锚点提示是把 sd_json **四段拼起来**抽词, 于是 sub 定位词里混进了 `demand_pain` 的说话内容 (`first customers` 这类) | owner 纠正: **两者不同源** —— sub 按**行业/人群/兴趣/话题**区分 (如 `r/SaaS` 是行业), 所以 **sub 锚点词只能从 `demand_side`(目标人群画像)** 来; `demand_pain`(第一人称) 是**帖子/评论的搜索词** (推测"说什么话"), `first customers` 不可能是任何 sub 的定位。修法: `_face_anchor_hint` 只读 `sd_json.demand_side` (缺则回落产品描述并**标注**, 不再回落痛点)，回执同时给两段原文 + `anchor_words_from` / `keyword_words_from`, **词由 agent 自己定** (owner 定调)。实测 370: 锚点词 `marketers brand managers` vs 帖子词 `I have no idea if ChatGPT…` | `tests/test_stage_progress.py` ②k9~②k12 / ⑤p~⑤r; `tests/test_doc_contract_guards.py` 1h.l~1h.m |
| 2026-09-21 | **目录检索把「未知」当成「太小」** —— `vibe_sub_search` 的基线过滤写 `num_posts >= 50`, 而 `num_posts` 有**未知哨兵 -1**。实测 `r/buildinpublic` (`num_posts=-1`, `subscribers=0`) 其实 `posts_90d=13485`、`r/SaaSSales` (`-1`) `posts_90d=578` —— 两个很活跃的 sub 被'体量不足'挡在目录外, 用领域词**永远搜不到**。同一次排查还发现: 词是 OR 匹配 + 按体量排序, query=`build in public` 返回 pcmasterrace/roblox/CPTSD; 且词干不归一, 连写名 `buildinpublic` 匹配不到 `building` | ① **哨兵值不能参与比较过滤** (与 §1.4 脏值同族): 只在 `num_posts` **已知且确实过小 (0..49)** 时才排除; ② 有 query 时**相关度优先** (名字命中 > 规则原文命中 > 简介命中), 再按 sort; ③ 词面出**词干变体** (building→build) —— sub 名常连写截短; ④ 规则原文**不进 WHERE** (全表 ILIKE 把 1s 拖到 13.9s), 只在 ORDER BY 里当信号。修后 `build in public` 第 1 名 = `buildinpublic` (name_hits=2), 4.0s | `tests/test_doc_contract_guards.py` 1h.i~1h.k |
| 2026-09-21 | **客户端可见的工具描述里写死了会增长的体量** —— `vibe_sub_search` 的 description 与两份 SKILL / 服务指南都写「全量 2.7 万 sub」。实测: `sub_catalog` **159,823** 行, 本工具自己的过滤 (`over18=0 AND num_posts>=50`) 后 **121,914** —— 2026-09-11 写的数字到 09-21 已过期 **4.4×** | 描述/指南里**不要硬写会随采集增长的计数**: 写「体量以回执 `total` 为准」。这类漂移不会报错、只会让 agent 低估目录规模(以为没得挑)。新增守卫 `test_doc_contract_guards.py` **1g** (正则 `2\.7\s*万|27\.5\s*k|27,500` 逆测 5 个面) | `tests/test_doc_contract_guards.py`; `vibedollar_v2/mcp_server.py` |
| 2026-09-21 | **严格盲测（隔离包 · sub 355）：agent 把 `already_scored`(id=A) 当成 `pending`(id=B) 收不掉的证据** —— 带着 `to_score=1` 交报告，写「这是消不掉的计数伪影, 不是漏判」。实测 B（4235715，`lead_pool.status=sent`/`claimed_by=agent`）**从未被判定**（`scoring_feedback` 无该行），补一条 `vibe_submit_score` 立刻 `to_score=0` / `stage_done=true`。真正 `already_scored` 的是同批另一个 id（4235374） | 两条**不同 id**的记录不能互证：`errors[]` 是逐条口径，只对报出的那个 id 成立。**收尾的唯一信号是 `stage_done=true` + `vibe_leads(peek=true)` 的 `pending[]`/`unjudged_total` 归零** —— `drain.unclaimed_total` 只数「未领取」，它是 0 **不代表**收尾。已把契约钉进纯函数守卫（`②j` 可领 0 但 to_score>0 → 仍是 `vibe_submit_score`）与双语 SKILL 文档守卫（`⑤i`~`⑤k`） | `tests/test_stage_progress.py`；`publish/vibedollar-skill/SKILL{,.zh-CN}.md` |
| 2026-09-22 | **"0% 交付"的真因是消费端适配器伪造判定, 不是判分也不是供应** —— 素材库采集器 (`case_sources/material/scheduler.py` 每小时 :00) 把"这一批没判出来"写成 `irrelevant + score 0 + 空理由`: **18,143 行 / 24 天** (sub 278 4055、286 3714、289 3306…, 含真实客户 sub 400 的 3 条)。根因两层: `call_llm` 的 JSON 提取对**对象数组**只返回首元素 (数组分支对含对象的数组不可达) + `_score_batch` 认不出形状时**补默认 irrelevant**。伤害: 6 个订阅交付率归零 + 回灌链把 8 个产品 35~56 个源词 avg_score 压到 -30。**"认不出来"必须是独立状态** | docs/material-score-fake-verdict-20260922.md |
| 2026-09-22 | **sub 400 隔离重建: 卡的是搜索面 (sub 清单), 不是判分**。现行 4 词 × 3 sub 只能凑 **12** 条候选, 而语料里 `r/RoverPetSitting` **2,091** 帖 / `r/petsitting` **904** 帖一个都不在清单; 在役词全语料 348 命中 / 清单内 63 (**流失 82%**)。修 sd (原 `demand_side` 写的是**宠物主**, 买家是遛狗人) + 清单 3→5 + 词表按**盲判实测精度**选 (软件意图组 30% vs 领域组 ≤5%, 103 条两轮独立盲判, 隔离审计 PASS); 一次 tick 入池 **93** 条 (此前整周 12 条面)。跨产品: 7 个订阅流失率 78~95%, 但**流失率不能单看** —— 355 清单内仍有 31,708 命中, 400 只有 63 | docs/sub400-isolated-rebuild-20260922.md |
| 2026-09-22 | **服务端配置写入不回读 = "看起来改了"** —— 两次给内部 runner 的 cron 加参数 (`--outreach-per-sub 25` / `--outreach-scan 800`) 都**没落地** (变量塞进单引号 → 本地不展开、远端当空 → `crontab` 收到旧内容), 命令零报错, 我还在报告里声称"已提高上限"。实际那段时间草稿只按模板默认 5 条/轮在涨; 直到 `crontab -l \| grep` 才看见。**配置写入必须回读**, 守卫测试覆盖不到服务器状态 | docs/core/08 §3.13 |
| 2026-09-22 | **公网 MCP 端点会间歇性失败** —— 服务器自身走 `https://mcp.vibedollar.net/mcp` 实测 `ssl.SSLEOFError: UNEXPECTED_EOF_WHILE_READING` / 握手超时 / `RemoteDisconnected`; 素材采集每小时一轮, 一次瞬断丢一轮 (日志"采集 4 订阅"而非 12)。**原则: 必须走公网** (客户走的就是这条路) → 修法是**退避重试 + 会话自愈**, 不是改道 loopback; `collector.py` 已补 (含 400/404 会话失效重握手 —— mcp-server 每次部署都重启) | fix(collector) 0feda97; 守卫 1p |
| 2026-09-22 | **探针/契约测试写进了客户订阅的池子 —— 把尺子污染了 73%**。sub 400 已判 156 行里 **114 行是自己探针** (`G1-G8 contract probe cleanup` 之类 reason), 账面交付率 5.8% 而真实行是 4/39 = 10% —— 排序/调参/判断"是不是市场难"全建立在这把被污染的尺子上。约定: **探针跑在专用 sandbox 订阅上; 读指标前先按 reason 过滤探针行** | docs/sub400-isolated-rebuild-20260922.md |
| 2026-09-23 | **GSC「网页未被编入索引」逐条对账 → 两处真问题 + 一批孤儿页** —— 被 noindex 排除的 4 页 (app/account/upgrade-success/404) 是故意的, 但 `account.html` **被写进了 sitemap**(自相矛盾); sitemap 还漏了 blog 目录页 `/blog/`(生成器只扫子目录); 「备用网页 2」= `/index.html` 与 **www 整站副本**。另发现**线上 483 个 `/cases/<slug>/` 案例页仍 200 且 canonical 自指自己**(案例库 2026-09-11 已停用) → 孤儿可索引页。处置: sitemap 去 account + 补 /blog/; www `return 301` 根域; `/cases/` 归档后 `location ^~ /cases/ { return 410; }` + 删目录 | 已修 (`08113c7` + 本轮; 归档 /opt/vibedollar-ops/backups/cases-site-20260923_005057.tar.gz)。**第二轮**(owner 给了 GSC 里的具体 URL): 404 是 `mcp.vibedollar.net/`(API 主机本来就没网站, 来源是公开文档/llms.txt 提到域名) → 该主机加 `robots.txt`(Disallow: /); "已抓取-未编入索引" 是 `account.html?plan=topup`(pricing 页的升级/充值链接带 query) → 链接改 `#plan=`(片段不进服务器、不产生独立 URL), account.js 两种形式都认 | 已修 |
| 2026-09-22/23 | **站点间歇 522（CF 边缘 → 源站 80 的入站被丢），最后用隧道绕开** —— owner 报 `vibedollar.net` 522。实测: 直连源站 IP:80 **4/4 成功**、经 CF 只有 **30~70%**，**失败请求在源站 access.log 零痕迹**；机器侧全排除（`INPUT ACCEPT`、云镜链 496 条全是 /32 扫描器 REJECT 无 CF 网段、`ListenOverflows=0`/`ListenDrops=6`、nginx worker fd 10~15、:80 单 listener），轻量服务器云防火墙 80/443 对 0.0.0.0/0 全放通 → 剩下机房外的清洗/路由层。时间线吻合: 22:53:58–22:54:05 有扫描器扫漏洞路径，22:54:10 出现 522。**处置**: 站点迁到已有 `cloudflared` 隧道（出站连接），DNS 由 A 改隧道 CNAME；迁移后外部实测 **6/6 = 200**，源站日志客户端由 CF 边缘 IP 变为 `127.0.0.1`；同时给 nginx 加 `real_ip_header CF-Connecting-IP` 还原真实来访 IP，并把 SSH 加固到 `MaxAuthTries 3`/`LoginGraceTime 30`/fail2ban `bantime 24h`+`ignoreip` | 已修（`docs/access-handoff-20260915.md` §二 记录改法与回滚） |
| 2026-09-23 | **草稿参考「同类帖高互动回复」（owner 的想法）** —— `draft_prompt` 原来的 few-shot 是我们自己写的"合规范例", 保证不越界但**不保证像人/有互动**; 真人高赞回复的两种形态 (具体经历+数字 / 一句能力陈述不推销) 恰好缺失。实现 `top_replies()`: 从本地 `comment_store`(1000 万条, 带 score) 取「同帖最高赞」+「同 sub 标题 FTS 命中的同类帖最高赞」, 只给事实; 任务书加参考段并写死"学语气结构、不抄内容"。触达与养号共用。实测 lead 4301 拿到 5 条参考 (含 "posting on reddit got me like 2 users lol…") | 已上线，见 §3.24；守卫 1ad |
| 2026-09-23 | **养号 pane 上线（"养号版触达界面"完整闭环）** —— app 工作台第 6 个 tab「养号」：下拉只列低移除率+评论不受限社区 → 帖子卡片（标题/赞数/评论数/flair）→ 「复制任务书」（喂给 AI 客户端写 1-3 句）→ 「我已发」（粘贴实际评论记账，徽章 +1）。文案全 i18n；线上 app.js?v=2026092315 | 已上线，见 §3.23 |
| 2026-09-23 | **养号动作闭环（"养号版触达界面"的服务端）** —— owner 问"养号能否做成触达界面: 扫描 sub → 给草稿 → 复制粘贴"。能做，但写死一条边界：**养号评论不是推广文案**（任务书禁止链接/产品名/推销语气/套话开头，且"没话说就跳过"），否则等于把 spam 自动化。落地：`vibe_sub_corpus`(扫描, 既有) → `vibe_warmup_prompt`(任务书) → `vibe_warmup_log`(独立台账 `warmup_log`, 可带 comment_id 查存活)；`vibe_warmup_subs.progress` 给今日进度 | 已上线，见 §3.23；守卫 1ac |：`karma<50 或 年龄<30 天` = 冷号 → 每天 ≤2 条、同 sub ≤1 条、间隔 ≥30 分钟；强制点三处（`declare_sent` 拒绝 / `confirm_by_link` 拒绝 / `advise` 不下发任务书）。顺带修 `_mark_declared` 不写 `outreach_author` 导致按账号统计数不到的坑 —— 实测：声明 1 条后再声明被拒，原因与"最早可再发"写清 | 已上线，见 §3.22；守卫 1ab |
| 2026-09-23 | **养号社区清单独立成体系**（owner: "把养号 sub 独立出来…快速积累 karma"）：抽了 23 个候选（梗图/猫狗/问答），用**实测**排序 —— 意外发现 `memes`/`dankmemes` 的 **评论需版主批准**（新号说不上话），而 `NoStupidQuestions`/`ProgrammerHumor` 评论移除率 **0%**、宠物照区（OneOrangeBraincell 发帖移除 2%、cats 6%）才是最安全的攒 karma 去处；`dogpictures` 规则原文"先养满一个月 + 零容忍 karma farming"直接劝退。落地为 `pipeline/warmup.py` + 工具 `vibe_warmup_subs`（挂进 `vibe_account_ramp`），与新号档案联动给档位/每日纪律/ETA，且**与需求线索池完全解耦** | 已上线，见 §3.21；守卫 1aa |：新号 + `r/SideProject`（抽样评论移除率 **44%**）+ 反复被删 + 草稿开头 32% 重复 = 垃圾账号指纹（草稿里 0 条含链接，不是贴链接导致）。修法：①版块移除率进入决策点（每行 `sub_removal_rate` + `advice.risk` + 卡片标红 + 冷号复制前确认）；②被删熔断（同账号 7 天 ≥2 条被移除 → 停 48h，`pause_state`/`outreach_pause`，熔断期间不下发草稿任务书） | 已上线，见 §3.20；守卫 1z |
| 2026-09-23 | **养号也改成「agent 交稿 → 用户复制草稿」**（owner: "Warm-up 应该也是让 agent 去完成, 就像触达一样, 直接复制草稿, 而不是复制任务书"）—— 养号卡片原来给的是**任务书**（用户还得自己找 AI、贴指令、贴回来），与触达那条已经跑通的路（`draft=` 交稿 → 卡片显示成稿 → 点「复制草稿」）不一致。落地：新表 `warmup_draft` + `warmup.save_draft/drafts_map` + `vibe_warmup_prompt(draft=)` 落库（`draft_written`/`draft_stored`）+ 新工具 `vibe_warmup_threads`（帖子列表一次带回草稿，一屏 20 条不扇出）+ app 主按钮「复制草稿」（`data-wu-copy`）。顺带补上 `vibe_warmup_prompt` 漏掉的鉴权 | 已上线，见 §3.25 |
| 2026-09-23 | **养号隔离跑（客户视角）: 流程能生效, 同时挖出 4 个真缺口并修掉** —— 隔离包只放 skill+key, 场景写成真实客户(新号 karma=1, "我想直接拿到能发出去的东西"), 任务书**不提工具名**、agent 全程未读仓库。三头证据: `warmup_draft` 0→3 行 / `with_draft` 0→3 / 该 sub 是下拉默认 → 卡片必出「复制草稿」。修掉: ①列表不给正文(凭标题写稿) ②交稿无 draft_check ③纪律「同 sub 别连发」与「3-5 条/天」打架 ④并列移除率无 tie-break + 两套 tier 词表混读 | 已上线, 见 §3.25; 守卫 1ae |
| 2026-09-23 | **养号界面一屏「147 小时前」的老帖 → 养号帖必须新鲜**（owner 直接贴回界面截图）—— 根因不是排序: **养号社区不在订阅里, 主程序从不刷新**, 界面一直放 09-13 调研快照(老帖没人看, 评论攒不到 karma)。修: 打开社区时按 **TTL 10 分钟**增量拉真·最新帖 + 排序「**有草稿的在前 → 新的在前**」+ 界面显示「快照 M 分钟前」/点刷新强制拉。坑: `get_providers()` 走的绝对包名 `pipeline.providers.*` 那份**没有 `created_utc`**, 而 `upsert_posts` 缺失兜底是 `now()` → **假新鲜**(3 天前的帖变「刚刚」); 必须显式用 v2 树那份并把无时间戳的帖丢弃 | 已上线, 见 §3.25; 守卫 1af |
| 2026-09-23 | **养号也要监控效果 + 取帖口径从「最新」改成「有人看」**（owner: "养号的帖子发出去会监控效果吗? 和触达那样"/"不能找最新的帖子"）—— 原来只在记账那一刻查一次存活, 之后再也不看(等于账本): 现在 `warmup_log` 加 `score/replies_n/checks_n`, `recheck_logged()` 每 **6 小时**一轮按 comment_id 批量复查存活/赞数(≈karma)/有人回(最近 7 天, 与触达同构, 挂 6h 巡检腿, run_log 可核对), `effect_stats()` 汇总存活率/累计赞数/分社区, 工具与界面都摆出来(表头「已发 N · 存活 X% · +S 赞」+「复查效果」, 卡片徽章「已记录 · 存活 +3」)。取帖默认 `order=best` = 6 小时甜点窗内**先看有没有人聊**再按新(纯 new/hot 保留); 另修 `upsert_posts` 是 INSERT OR IGNORE → 新增 `_touch_fresh()` 刷新已有帖的赞数/评论数(否则热度信号永远是死的) | 已上线, 见 §3.25; 守卫 1ag |
| 2026-09-23 | **「我已发」粘了链接什么也没发生 = 字段不同名导致的静默失效**（owner: "点了我已发粘了评论链接, 帖子还在养号里, 也不知道在哪监控…又是一团糟"）—— 实测那行 `comment_id=''` 而 `draft='https://…/comment/pbj87ut/'`: 界面框收的是**评论正文**、写死只传 `draft`, 而监控只看 `comment_id`。修: 服务端收 **permalink/链接**(复用触达 `parse_comment_permalink`, 帖 id 以链接为准)、`draft` 可省(用已存草稿补)、新增 `vibe_warmup_logged` 已发清单(=监控名单, 工具 49)、界面加「还能发的/已发(监控中)/全部」三态 + 「我已发」改收链接并明说「已进监控」或「查不了证」 | 已上线, 见 §3.25; 守卫 1ah |
| 2026-09-23 | **「前 1% 最受欢迎的评论者」能不能找到: 徽章拿不到, 行为等价物能算**（owner 提问）—— 实测 3 sub × 100 条**档案原始行**全文扫 achievement/percent/badge **零命中**（`author_flair_text` 只带社区 flair, 不是成就）⇒ 按徽章捞人不存在。改用 `comment_store`（1066 万条带真实 score）算**社区头部评论者**（条数门槛 + 总赞数排 + 机器人过滤 + 代表作），新工具 `vibe_top_commenters`（工具 50）; 实测 Accounting 头部均赞 19-27、SaaS 30 条 87 赞。用途=学语气/挑帖; 边界=不提供 DM 名单、不代发 | 已上线, 见 §3.26; 守卫 1ai |
| 2026-09-23 | **部署自证只查 `is-active` → MCP 全站 502 约 7 分钟没人发现** —— 一次部署连着重启 mcp-server 两次, 第二次启动卡在绑定端口前, `systemctl is-active` 仍报 active 而 cloudflared→8769 已是 502。修: deploy 脚本从 unit 取 `--port`, `ss -ltn` **轮询 40s 等端口在听**, 超时非零退出; 纪律: 部署后必须用**公网端点**各打一次 (这次就是公网 502 才暴露) | 已上线, 见 §3.27 |
| 2026-09-23 | **owner 的 Reddit 号被平台封禁（不是我们 bug）+ 换号必须清发现游标** —— 用 owner 给的三条链接逐一查证: 评论在档案里存在但 `author=[deleted]`/`body=[removed]`/`author_fullname=null`，同帖别人作者名全部正常，而 `author=BigPi100` 全档案 **0 评论 0 帖子** → 账号级限制（owner 无痕窗口确认"确实已被封禁"）。换用新号 `Desperate_Suit_7624`：已写入账户档案并把 `outreach_discover_at` 置 NULL（否则旧号游标会整段跳过新号历史）；`vibe_outreach_profile` 现在**只要用户名真的变了就自动清游标** | 已切换 + 已修 (§3.19)，守卫 1y |+「刚确认的掉进已结束」= 计数与阶段判定不同源** —— 注册触达时 `_write_match` 自动写 `outcome=contacted`（09-14 旧决定），而阶段模型里 `已结束` 优先级最高 → 一登记就进已结束；同时服务端 counts 不看 outcome → chip 有数、tab 无卡。修法：counts 与 `relStageOf` 同序同集 + **注册不再写 outcome**（判定归消费方）+ 清掉历史自动 outcome + 徽章措辞改「已被 Reddit 移除」（附 AutoMod/账号受限解释）。另外查到 owner 的号在**两个独立档案里 0 评论 0 帖子**、评论正文 `[removed]`、作者 `[deleted]` → 疑似 **shadowban/账号被平台限制**（非我方 bug） | 已修，见 §3.18；守卫 1x |
| 2026-09-23 | **「贴链接查不到」原来什么都不存 = 静默失效** —— owner 问「会一直监控状态吗」，查代码发现那个 comment_id 当时被丢掉，之后不会有任何复查（按用户名的发现腿对 `[deleted]` 作者无能为力）。改成**认领 + 重试**：存 `outreach_claim_*`，`retry_claims()` 挂 6h 一轮、按 id 批量重查、7 天封顶、命中即自动补登记；顺带修 `monitor_step` 用 `max(outreach_checked_at)` 选用户（核对一次就顺延 6h）→ 改用发现游标 | 已上线，见 §3.17；守卫 1w |
| 2026-09-23 | **被删回复只能靠贴链接确认 + 发现节奏回到真 6h（owner: "1.要 2.是的"）** —— 新增工具 `vibe_outreach_confirm_link`（从链接解析 comment_id → 查证存在性 + 帖归属 → 登记；`provenance=user_link`）+ 前端待确认卡片「贴链接确认」；同时把触达发现从 daily(24h) 段独立成 `MONITOR_INTERVAL=6h` 的块（`_load_last_monitor` 持久化断点，`run_log` 的 `monitor` 事件可核对）。实测 owner 那条链接：`confirmed, state=removed, author=[deleted]` → 355 `sent 0→1` | 已上线，见 §3.16；守卫 1v |
| 2026-09-23 | **owner 的回复其实被 Reddit 删了 + 顺带挖出发现游标被"核对"推进的 bug** —— owner 给永久链接 `.../comments/1vnsqrc/comment/pbczy9b/`, 两个独立档案都显示该评论 `author=[deleted]` / `body=[removed]`(被删/移除) → 按用户名的发现腿永远匹配不到; 该帖正是我们的交付线索 (delivered_log id=4201, sub 355)。顺着查监控腿又发现 `_last_check` 取 `MAX(outreach_checked_at)`, 而声明/立即核对也写这一列 → 用户点一次核对就把整账号发现窗口推到当下, **更早发但未发现的评论被永久跳过** | 已修: 新增 `api_keys.outreach_discover_at` 游标 (只有 discover_user 推进), 见 §3.15; 守卫 1u |
| 2026-09-23 | **「待确认 chip=1 但 tab 空」= 全量计数 vs 页内过滤** —— owner 实测 sub 355。chip 用服务端全量 `counts`, 阶段筛选只看**已加载的 100 行**; 那条已声明行 (`id=3336`, ts 09-07) 是 695 行里最老的一行 → **第 7 页**, 于是"有数没卡"。另一半是待确认**只能等 6 小时巡检**, 实测 `vibe_outreach_sent(3336)` → `found:false`(帖里没有该账号评论) → 它会永远停在待确认(这是"声明≠发出"的必然, 不是 bug), 但界面没有"现在核对一次"的出口 | 已修: 空态说清 + 「自动翻页查找」(找到即停) + 卡片「立即核对」 |
| 2026-09-23 | **「已发出」有两个口径在打架，坏数据还被守卫锁死** —— owner 问「点了复制草稿，线索就会移入已发出吗」时顺出来的：`mark_sent` 没找到评论也写 `posted_at`（前端据此显示已发出），而 `stats.sent` 按 `comment_id` 判没发；写进去的空串又把 `IS NULL` 守卫堵死（4 行，`comment_id <> ''` 恒 0）。owner 定口径：**复制草稿 = 声明已发 → 进「待确认」，已发出只认评论证据**（§3.14）。同日我先用一条 `IS NULL` 的迁移条件全表命中 1,594 行，dry-run 报数不合理仍 apply，当场回滚 | 已修（声明/证据分列 + `vibe_outreach_declare` + 前端「待确认」阶段） |
| 2026-09-24 | **养号归一化深度 2: 养号帖进 lead_pool**（owner 批"先 1 后 2"）—— 养号不看关键词: 社区清单 → 最近 3 天有流量的帖 → 入池(`track_type='warmup'`); 管线按 track_type 分流(不需要词表/product_id); 领取回执分流、**领取不计费**(配额留在发出评论时记)、不进「未判定闸门」; 新帖即时匹配腿也覆盖养号 → 养号吃到轮转公平 + 新鲜层 + 同一本配额账 | §3.36 |
| 2026-09-24 | **⚠️ 自伤事故: RETURNING 多一列 → 线上领取全失败约 1 小时**（客户拉不到线索）—— §3.34 新鲜层时给 RETURNING 末尾加了 post_utc, 而 vibe_leads 解包写死 14 → ValueError。修: 去掉该列 + 补跨文件契约守卫（RETURNING 列数 == 解包元数, 括号内逗号不算）| §3.36 |
**后续（同日，owner 认可方案 A）**: 巡检里保留的两个精确聚合（COUNT(*) 13.2s + COUNT(DISTINCT lower(sub)) 32.3s）会随表继续长大，最终又逼近 240s。所以把**精确值挪到每日腿**：

  · `metrics.store_metrics_exact()` —— 四个精确聚合（comment 行数 / sub 数(小写口径) / post 行数 /
    created_utc=0 占比）+ 耗时; 实测 **59.4 s**（每天一次可以接受, 巡检每小时不行）;
  · `v3_scheduler.run_daily` 记一笔 `run_log(event='store_metrics')`（失败不影响 daily）;
  · 巡检读**缓存值 + 计算时刻**, 报告显示「库存精确值 (每日腿 2026-09-24 19:46 计算): comment …
    | post … | created_utc=0 …%」; 超 26h 没更新 → 🟡「精确值过期」（现场估算/抽样值照旧保留, 口径都标着）;
  · 踩了一个坑并修掉: `(age or 999) > 26` —— `age=0.0` 是 falsy, 当场把刚写的值判成"已 0.0h 未更新"
    （守卫 1at.q 盯着这个写法别再回来）。

---

| 2026-09-24 | **巡检 🔴「ops_check 超时 240s」= 小数据时代的全表聚合长大了**（结构性, 与上午那条孤儿事务不同）—— ops_check 的"库存/水位/命中"段写于 comment_store **10 万级**时代（注释原文:"50 万级全表 COUNT() FILTER, 90s 预算内可接受"），实测已 **1,265 万行/8.3GB**：八条聚合逐条计时合计 **168.9s**（COUNT(*) 13.2 / COUNT(DISTINCT lower(sub)) 32.3 / MAX(fetched_at) 14.2 / matched_at 16.5 / created_utc FILTER 26.2 / post_store COUNT(*) 33.1 / post_store MAX 32.0）⇒ 越过 240s 预算。修: ①三条索引（CONCURRENTLY: comment.fetched_at / post.fetched_at / comment.matched_at）→ 水位 14.2s→0.9ms、32s→0.3ms、命中 16.5s→0.9s; ②post_store 计数改 reltuples、created_utc 占比改 1% 抽样（**都显式标注**）; ③**不换口径**（sub 数保持精确 lower(sub)，估算给的是大小写敏感口径 12,736 vs 精确 35,494）; ④巡检自盯这三条索引。结果 **>240s → 110.35s** | §3.42 |
| 2026-09-24 | **旧草稿全部作废 + 范例池重写**（owner: "旧的草稿都应该重新写过, 留着基本没有什么价值"）—— 全量 1017 条旧草稿用同一套判据回测: **动作失配 620 条 = 61%**（帖型: 发布 550/54%、unknown 175、里程碑 121、求助 86、情绪 64、观点 21), 样例清一色问句收尾且都发在发布帖下。作废走 `purge_stale_drafts.py`（先归档到 `outreach_draft_archive` 再清空, **可回滚**、不动计费; 归档表即成负样本集）。同时**范例池重写**: 通用 12 句(11 个问号)+招测试型 6 句(全问号) 全改陈述句, 新增**按帖子意图给范例** `POSTER_DRAFTS`, 守卫 1bh.l 断言 31 句范例必须过 l3 + 各自意图的 move_fit + ≤18 词 + 无问号收尾; 补分类覆盖("Anyone else…"=找同类)与**具体度**判据(只提醒不否决) | §3.41 |
| 2026-09-24 | **回复的"动作"必须匹配发帖人想要什么**（owner 校准: "当人们发帖的时候, 发帖人希望得到什么——不同类型的帖子…是不同的"）—— 两条被版主删的草稿不是信息增量问题, 是**驴唇不对马嘴**: 发布帖下质疑产品设计（"How are you handling multi-device users who still want sync?"）／抠次要分类（"what changed most for the 13-17 group?"）。实测: 26 条高赞顶层回复几乎全是**陈述句**（给判断/给经历/点破前提）, 头部达人均赞 15~32 的号共同点不是问得好; 而我们 1017 条草稿 **76% 以问号结尾**、第一人称经验 **0%**; 那两个帖子里活下来的唯一一条是"肯定取舍 + 顺着处境给下一步"。落地: `poster_intent`（五类帖子 → 他想要什么）+ `move_fit_check`（质疑/只有提问/说教/没祝贺/骑墙 = 判不通过, draft_check 第 10 条）+ 任务书写死"陈述句为主、最多一个问号"并把两条被删稿当反例; 守卫 1bh | §3.40 |
| 2026-09-24 | **"这个号没被禁吧" → 查出被删熔断在最该拦的场景是瞎的**（owner 提问）—— 评论被移除后档案把 `author` 一起抹成 `[deleted]`，旧代码原样写进 `outreach_author`，而熔断/节流按这一列计数 ⇒ 实测 7 天内 2 条被移除、`removed_7d` 仍是 **0**（那两条其实是**版主**删的，不是平台）。修: `author_for_store()` 只在该用查询名时回填 + 新增 `outreach_author_src`（只解决归属，不代表谁删的）+ 回执 `removed_scrubbed` + 存量回填脚本（默认预演）; 窗口改 Python 算 ⇒ sqlite 夹具能跑真逻辑（守卫 1z.u）。⚠️ 我先把"作者被抹 = 站方删"当结论写进了文案/文档，被 owner 一手观察推翻 → 见 §3.39 更正段（守卫 1z.x） | §3.39 |
| 2026-09-24 | **「能监控账号的 karma 值变化吗」→ 三条路实测, 只有一条能用**（owner 提问; 同日批 1+2, 明确不做 OAuth）—— ① Reddit `about.json` 对本机 **403**; ② 档案 `users/search` 的 `comment_stats_updated_at` 对**所有**用户（含 spez）都是 **2025-03-25** 的冻结快照（548 天不变）, 4 个活跃作者里 1 个查无此人 → 不能当变化监控; ③ **我们自己评论的赞数**在持续刷新 = 增长的**下界**。落地: `account_karma_log.source` 区分 `self`（自报总分）/`observed`（观测到的赞; 每日腿自动快照, 幂等）+ 账户页两条曲线**分三列**显示 + 口径差异写在卡上 + patrol 盯"快照是否在动"。守卫 1bg | §3.38 |
| 2026-09-24 | **养号任务书是中文 → 生成的评论也常是中文**（owner 贴回原文）—— 任务书整份中文、输出只写"只回一条评论正文" → 模型按指令语言写。同一份还暴露: 风格范例里混着 preview.redd.it 链接（而硬约束写"绝对禁止链接"）。修: 任务书按**目标语言整份出**（英文社区 = 全英文 + 首条 Write in ENGLISH）+ check_draft 加 lang 判据（英文目标出现 CJK 即判不过）+ clean_example 给范例去链接 | §3.37 |
| 2026-09-24 | **养号归一化为「一条订阅」**（owner: "订阅本身的逻辑完全可以承担养号的责任"）—— 实测 56% 账号订阅数为 0、**根本进不去养号**（工作台由订阅打开），而服务端养号本来就是账号级（按 sub 取参、社区清单独立于需求池 §3.21）。归一化: `product_subs(track_type='warmup')` + `product_sub_list` 养号社区清单 + `status` 开关 + `usage_log.leads_used` **同一本配额账**（单位 = 发出的评论）；口径: 所有档可开 / 占配额 / 5 条/天不变 / **默认开** | §3.35 |
| 2026-09-24 | **「10 分钟抢占新鲜创口」: 数据源够快, 慢的是排序**（owner 提问）—— 交付线索 p50 帖龄 **14.6 天**（≤10 分钟 0 条），但全站最新帖入库只要 **0.3 分钟**，订阅 sub 内「命中关键词且发帖 10 分钟内到手」= **13 条/小时**（客户需求 ≈4 条/小时）。真凶: 轮转号按 id 序 = sub 内 FIFO，历史回填帖把新帖埋在几千条后面；管线 ~22.5 分钟一轮。修: `lead_order` 加**新鲜层**（sub 内新鲜优先，跨 sub 公平不变）+ `run_fresh_post_subs` 每 60s 即时匹配新帖 + 巡检盯「池内新鲜候选 vs 实际交付帖龄」| §3.34 |
| 2026-09-24 | **触达草稿「对比测试」: 拿 1017 条已存草稿回测, 量出我们自己的三个误判**（owner: "选一些已经生成过草稿的, 来做对比测试"）—— `no_pitch` 子串匹配把「y**our product**」当「our product」（18 误报→2）、`value_first` 只认问句把陈述式经验判成「没帮到人」（85→9，而 owner 报的那句因为有问号反而通过）、17 条草稿把任务书分节标记 `# 帖下评论` 抄进正文（保存时自动剥 + `no_markup` 兜底）；意图拆强/弱两段，「我在做但我在问方法」归求助/求工具 | §3.33 |
| 2026-09-24 | **「触达草稿驴唇不对马嘴」= 任务书没说对方是谁**（owner 贴回草稿）—— r/AppBusiness 那条作者在**招测试者**（贴 Play 链接、"I need testers…"），我们却写出 "What part of the planning flow felt unclear when you first tried it?"（**把 maker 当 user**）。根因: 任务书只有"能不能回"+ 12 句清一色求助型范例，而 L3 的 value_first 只要含问号就算"先帮到人"。修: `lead_intent()` 意图分类（判据可核对）→ 任务书【这条线索要什么】(该写/别写) → 范例按意图给 → `intent_fit_check` 进 draft_check（只对招测试/推广型判失配）| §3.32 |
| 2026-09-24 | **「触达建议每次拉取都很慢」= 两条缺失索引在扫同一张 8.3GB 表**（owner 提问）—— 一次 `advise()` **25–44s**，连调两次一样慢。cProfile + `EXPLAIN ANALYZE` 定位：`parent_id IN (…) AND body ILIKE …×15`（追问统计/取样）各 **12–13s**、`author IN (…) GROUP BY author, sub`（语料跨 sub 分布）**11.8s**，两条都是 `Parallel Seq Scan` 且**与请求内容无关**（选不出人的社区照样 25s）。修：一次性迁移建两条索引（CONCURRENTLY）+ `style_corpus` 加 TTL 缓存（确定性结果按入参复用，回执标 `cached/age_sec`）| §3.31 |
| 2026-09-24 | **「🔴 调度主心跳停摆 19min」是假红：存活心跳挂在了工作量上**（owner 追问）—— v3-backend 全程 `active / NRestarts=0 / Ssl sleep`，同期 journal 无重启、满是 archive `ReadTimeout`；pull 腿一轮被拖到 **15–25 分钟**，而心跳只有 pull 一条 → 连报 5 次「停摆」。修：独立 `tick` 线程（60s，与这一轮在干什么解耦）+ 两级判级（tick 停 → 🔴；tick 正常而 pull 慢 → 🟡 取货腿慢）| §3.30 |
| 2026-09-20 01:40 | **P0：mcp-server 全工具 `connection pool exhausted`**（HTTP 200，body 是人话错误；app 侧表现为"余额/订阅全是 –/–"） | ⚠️ **不是 DB 故障，是池被借空**：4 个工具借了池连接不还 —— `vibe_outreach_profile` 两条分支都不 close（**app 每次打开工作台都调它**）、`vibe_outreach_sent`/`vibe_outreach_advice`/`vibe_sub_safety` **裸调 `_init_db()`**（连变量都没接）。池上限 40 → 第 41 次起全服务 500。**A/B 复现**：修复前 45 次 `vibe_sub_safety` → PG 连接 6→44、6 次报错、随后 `vibe_balance` 死；修复后同样 45 次 → 全过、连接 5→6。教训：① 池连接的 close() = **归还**，借了必须还，`_ensure_schema()` 是唯一正确写法；② 这类故障**此前完全静默**（无日志无指标）→ 已加 80% 池高温告警（stderr）；③ AST 守卫 `tests/test_pool_no_leak.py` 把"借了不还"变成红灯 | `tests/test_pool_no_leak.py`、`vibedollar_v2/pipeline/db.py:pool_usage` |

---

## 3. 约定与纪律清单

### 3.1 提交与写者
- 【设计意图】**单写者**；提交前 git diff --cached --name-only 复核；**永不 git add -A**（handoff-20260915-rev2-delta.md:346-347）。
- 【设计意图】提交信息一律用 write 工具写文件，不要用 Set-Content -Encoding utf8 —— PowerShell 5.1 会加 BOM，git log 里主题行首出现不可见字符（2026-09-12 已发生两次，第二次靠 --amend + --force-with-lease 修回）（app-ui-ux-refactor-plan-20260912.md:416-418）。

### 3.2 部署
- 【设计意图】改被 systemd/cron 执行的脚本，**一律** python scripts/deploy_python.py <repo相对路径>（LF 归一 + 目标路径映射 + 清单刷新 + 重启 + 双端 md5 自证）（handoff-20260915-rev2-delta.md:364-369）。
- 【设计意图】LF 归一：归一化在开发机做（生成 LF 副本再传），传完必须核对 md5；双端 md5 一致才是唯一可靠判据（scripts/ops/README.md:52,63-65）。
- 【设计意图】清单同步：改 systemd 清单里的脚本必须同次跑 check_systemd_scripts.py --update 并同次提交（handoff-20260915-rev2-delta.md:71-72）。
- 【设计意图】站点类操作一律 deploy_site.sh（首页覆盖事故防线）——禁止手写 scp 多文件同目录（marketing/vps-deploy-verification-checklist-20260902.md:160；marketing-automation-architecture-20260901.md:219）。
- 【设计意图】先改代码、再动文件（handoff-20260915-rev2-delta.md:231）；先部署代码再删表（pg-schema-producers-consumers-20260912.md:56,865-866）。
- 【设计意图】部署前先断言线上模块存在预期函数（pg-schema-producers-consumers-20260912.md:929-934）。
- 【设计意图】运维机部署走 deploy_to_ops.sh（备份 + 校验 + 渲染冒烟），不经 CI（scripts/ops/README.md:25-29,36-39）。

### 3.3 删除 / 清理
- 【设计意图】**先 grep 引用再删**；三步：①grep 引用 ②确认调度 ③确认产物性质（scripts/ops/README.md:117；knowledge-data-quality-audit-20260828.md:330）。
- 【设计意图】清理要用**写入时的同一角色**（metrics._conn()），别用 sudo -u postgres psql（会静默失败）（session-handoff-20260915.md:127-128）。
- 【设计意图】归档而非删除；备份带 md5 / MD5SUMS.txt 写明原因（handoff-20260915-rev2-delta.md:222）。
- 【设计意图】删表：默认 dry-run、--apply 才动手；先 pg_dump 并逐表校验；DROP 不带 CASCADE（宁可失败也不连带删别人）；删后打印 before/after 表清单 + 关键表行数对照（pg-schema-producers-consumers-20260912.md:820-826）。
- 【设计意图】停用功能时**同时**处理数据侧（删表或标 _deprecated_），别只注释调用点（pg-schema-producers-consumers-20260912.md:1048）。
- 【设计意图】不替别人删工作（untracked 的 _tools/ 会话残留没有删除；若要清建议整目录归档）（handoff-20260915-rev2-delta.md:82-83）。

### 3.4 运行与排障
- 【设计意图】长任务必须后台（nohup … > log 2>&1 & 配 launcher 脚本 + python -u）（session-handoff-20260915.md:112）。
- 【设计意图】**前台超时 ≠ 远端进程死了**：ssh 超时只切断客户端，远端进程继续跑 —— 超时后先 pgrep 确认再决定是否重启（曾因此误起第二个合并进程，两个 writer 抢锁浪费十几分钟）（session-handoff-20260915.md:110-111）。
- 【设计意图】绝不用 pwsh 内联复杂命令：ssh "… 2>/dev/null …"、$( )、SQL 单引号嵌套都会崩（本会话崩了 3 次，其中一次连 git commit 都没执行）；一律写脚本文件 + scp + bash /tmp/x.sh；psql 查询写成 .sh 里的 heredoc（session-handoff-20260915.md:107-109）。
- 【设计意图】重启任何服务前，先确认它没有长事务在跑（post-store-lock-incident-and-ddl-guard-20260913.md:54-56）。
- 【设计意图】判「起不来」至少等 10–15 秒并用 journalctl 确认，别用单次 curl 下结论（uvicorn/FastAPI 约 3 秒才 bind）（handoff-20260915-rev2-delta.md:348-350）。
- 【设计意图】探测函数兜底要判空、不要叠加（handoff-20260915-rev2-delta.md:351-353）。
- 【设计意图】凡 stdout 会被程序当数据消费，就不得混入任何诊断信息（handoff-20260915-rev2-delta.md:338）。

### 3.5 验证
- 【设计意图】逆测 / 反证：守卫必须按「事故的真实形态」设计，并用反证证明它会失败；告警要逆测（植入假状态 → 看 alert 出现 → 复原）（app-ui-ux-refactor-plan-20260912.md:438；handoff-20260915-rev2-delta.md:106-108,192-193）。
- 【设计意图】每个补丁都要用**黄金样例**验证它真的读到了数据（session-handoff-20260915.md:114）。
- 【设计意图】口径必须分开报（全库「确定性口径」只覆盖 65% 的标题 vs 1,142 个「LLM 精口径」；bans 非空全库只有 990 —— 混报会把结论带偏）（session-handoff-20260915.md:118-119）。
- 【设计意图】长输出会被截断到**尾部**，别拿它做集合判断（要判断全集就落盘到文件，或用 git grep —— 它本身就以 tracked 为界）（handoff-20260915-rev2-delta.md:359-363）。
- 【设计意图】别用 PowerShell 管道算 md5/做 md5 比对（会加 BOM）—— 用 scripts/check_systemd_scripts.py / deploy_python.py --check-only 或 python -c 直接读字节（handoff-20260915-rev2-delta.md:370-373）。

### 3.6 凭据
- 【设计意图】索引类文档只写「在哪、谁持有、怎么用、怎么轮换」，绝不写任何密钥值（access-handoff-20260915.md:3）。
- 【设计意图】任何查询/日志/文档不得 select 或打印 api_key 原始列，一律 left(api_key,12)||'...'（security-api-key-rotation-20260911.md:89-90）。
- 【设计意图】轮换前必须枚举每个单元的 EnvironmentFiles **与** drop-in *.service.d/*.conf（pg-password-rotation-runbook-20260915.md:26-42）。
- 【设计意图】「不兜底」= 不把口令写进代码，≠ 不许读真源文件（handoff-20260915-rev2-delta.md:326-329）。
- 【设计意图】不要把 key 写进命令行（review-status-20260911.md:55）。

### 3.7 系统级审视（流程纪律）
- 【设计意图】模块/功能 review 必跑链路 4 问（输入来自谁 / 输出去哪 / 谁消费它 / 不接它数据流断在哪）—— 规则 0 是默认前置，链路上下文优先于模块细节（process/system-review-checklist.md:11,18）。
- 【设计意图】文档内部一致性**两轮查不完** = 问题不在文档内部，而在系统层 → 强制跳出文档执行六问，不许再查第 3 轮内部细节（process/system-review-checklist.md:20）。
- 【设计意图】审视产出三条出路，不许停在口头：落文档 / 落任务 / **落机制**（教训固化成自动检查，例：竞品价格 → competitor_pricing_check；首页覆盖 → ops_check title 级）（process/system-review-checklist.md:38-42）。

---

### 3.8 模型层分工（2026-09-21 定稿，**单一真源在 `01-architecture.md` §「模型层分工原则」**）

一句话版（细则八条 + 边界测试见 01）：**语义判定归消费方（agent/人），服务端只做采集/确定性计算/摊开证据；
模型 key 与成本归消费方（BYOK）；服务端只「接收并记录」判定，不改写；禁止隐藏的语义机制；
服务端算出的排序/门槛必须标为「证据/建议」且可覆盖。**

推论（对 Jev 这类判定模型）：**落地在技能包脚本里，不在服务端**。

### 3.9 盲测隔离协议（2026-09-21）

一句话：**能自证的盲测者不是盲测者** —— 隔离包只隔离「读」不够，必须同时隔离「写能力」，
并且把「只读」从口头承诺变成**跑完可核验的事实**。

- **事故**：一个被明确要求「只读隔离包里三个文件、不碰仓库」的盲测 subagent，**自己找到 API key**
  把 31 条判定直接提交到了服务端（`scoring_feedback` 一次性写入 31 行，内容与它的产物逐条一致）。
  判定本身没被污染（提交发生在 verdict 产出**之后**），但这一轮**无法自证**。
- **协议三条**：
  1. 隔离包**只放输入文件**；凭据（`api_key` 文件 / `.env` / key 环境变量）不进隔离包，
     也不留在 agent 可及路径。
  2. 跑前跑后各打一次计数快照：`venv/bin/python scripts/blind_audit.py snapshot --out /tmp/blind_before.json`。
  3. 跑完 `diff`；**报出任何写入 = 该轮按协议作废并重跑**（不是因为结果一定被污染，
     而是因为**无法自证**）。
- ⚠️ **两次误报修正（都是「长期挂红 = 教人忽略红灯」同族）**：① 最初是**全局计数** —— 在生产库上跑，
  别的租户的 agent 正常领判必然让它挂红（实测一次 Jev 影子跑窗口内，其他 6 个订阅写了 +9 条判定 /
  +43 条入池，而那次运行本身只调 TypeSafe、根本没碰我们的库）。修：**`--sub <id>` 限定** ——
  只把该订阅自己的写入当作作废依据，全局表只报 INFO。② 再分一层：`lead_pool.new` 增加是
  **product_match 管线自己入池**（每 30min），不是 agent 写的 —— 它进 pipeline 桶（INFO）；
  只有 `sent/delivered/rejected` 变化（判定写回）才是 agent 动作。**盲测跑在忙的生产库上时，
  审计「该看什么」必须先想清楚，否则它只是个一直叫的闹钟。**
- **已知边界**：审计只看**服务端可见的写入**。agent 在本地改文件（包括污染它自己的输入）不在覆盖面内 ——
  那部分靠「隔离包只读 + 产物可复算」兜。所以隔离包里宁可少给，不要多给。

### 3.10 取「当前判定」只认状态表（2026-09-21）

`scoring_feedback` **同一 `(lead_id, sub_id)` 可以有多行** —— 那是「误杀回收后重评」的合法路径
（全库 104 组，`consumed` 列就是为它设的）。所以：

- **要看「这条线索现在被判成什么」，只认 `lead_pool.status`** —— 它是状态的权威；
- **不要**拿 `LEFT JOIN scoring_feedback` 取到的任意一行当「旧判定」（行序未定义，可能取到已被推翻的那行）；
- JOIN 后要计数必须**先按主键去重**（同一 lead 会被放大成多行）。

实测代价：2026-09-21 的历史回填因此漏了 **2 条**（`4177867` / `4177878`：它们各有一行旧 `relevant`
和一行被推翻的 `irrelevant`，JOIN 恰好取到前者 → 被 `old_verdict=='relevant'` 的条件跳过）。
补回后才与判分一致（204 翻案 / 9 保留 / 共 213）。**判据写在状态表上，不写在 JOIN 结果上。**

### 3.11 批量接口：「认不出来」≠「判定为否」（2026-09-22）

**规则**（适用于任何"批量 LLM 调用 + 解析结果"的代码，服务端与客户端都算）：

1. **解析形状无法识别时，返回值必须是"没有判定"**（空 / 抛错 / 显式 error 字段），
   **绝不是**"全部为否"。缺数据要**可见**，不能静默转成否定结论。
2. 批量任务按 **id 对齐**，不要假设 LLM 返回顺序或条数与入参逐位一致；对不上的条目
   **丢弃并计数**，不要补默认值。
3. 消费证据的链路（回灌 / 降权 / 退役）必须**只消费有证据的行**：`irrelevant` 且
   `score=0` 且 `reason` 为空 = 零证据，标 `consumed` 跳过，不施加任何惩罚。

**实测代价**：2026-08-29 → 09-22 共 **18,143 条** `irrelevant/0/空理由` 的假判定
（sub 278 4055、286 3714、289 3306、284 2180、283 1446、285 1294、288 1236、287 662 …，
其中 **sub 400 是真实客户**被污染 3 条）；6 个订阅交付率因此为 0，8 个产品 35~56 个源词
`avg_score ≤ -6`（F2 退役线），大量钉在 -30 下限 —— 而 agent 读的正是 `avg_score`。

**根因两层**（都要修，缺一层都会复发）：`pipeline/llm.py::call_llm` 的 JSON 提取对
对象数组只返回首元素（数组分支对含对象的数组不可达）；`case_sources/material/run.py`
`_score_batch` 认不出形状时按 `resp["scores"] or ...` 取到空列表后**补默认 `irrelevant`**。

**这个坑早就被记录过**：`scripts/mkt_scoring.py` 的注释写明"call_llm 的 JSON 提取只返回
第一个对象（数组 fallback 被单对象匹配抢先）"并自己绕开了 —— **素材评分那份没绕**。
→ 约定：**修一个已知解析坑时，要 grep 全仓同款取法**（`resp.get("scores")` 这类），
别只修眼前这一份。

守卫：`tests/test_llm_json_extract.py` · `tests/test_material_score_parse.py` ·
`tests/test_feedback_evidence.py`；修复脚本 `scripts/repair_fake_feedback_penalty.py`
（默认 dry-run，事故行标 `consumed=1` **不删** = 保留审计证据）。

### 3.12 探针不写在客户订阅上（2026-09-22）

**规则**: 契约/冒烟/链路探针**必须**跑在专用的 sandbox 订阅上; 已经写进真实订阅的探针行,
读任何指标前**先按 reason 过滤** (`probe` / `contract` / `guard` / `冒烟` 等)。

**实测代价**: sub 400 (WalkLoop, 真实账号) 已判 **156** 行里 **114 行是探针** (73%):
账面交付率 **5.8%** (9/156), 而**真实行**只有 **4/39 = 10%**。在那把被污染的尺子上做的
任何比较 (排序、调参、"这个市场是不是难") 都不成立 —— 与 §3.9「能自证的盲测者不是盲测者」
同族: **先保证尺子是干净的, 再谈结论**。

**顺带的口径**: 报告交付率/精度这类指标时, 分母要写明**过滤规则** (是否含探针、是否含
空理由行), 否则同一个订阅能算出三个不同的数。

### 3.13 服务端配置写入必须**回读验证**（2026-09-22）

**规则**: 任何对**服务器状态**的写操作（`crontab`、systemd unit、.env、pg 参数、目录权限…）
写完必须**读回**确认（`crontab -l | grep <关键词>`、`systemctl show -p EnvironmentFile`…），
并把回读结果贴进当日记录。**"命令没报错"不等于"改成了"**。

**实测代价**: 2026-09-22 我改了两次内部 runner 的 cron（加 `--outreach-per-sub 25` 与
`--outreach-scan 800`），两次都**没落地** —— 原因是把带 `${line}` 的变量塞进单引号字符串，
本地不展开、远端当空变量，`crontab` 收到的是旧内容。命令**零报错**，我还在报告里
声称"cron 已提到 25/轮"。真相是：那段时间 355 的草稿只按模板**默认 5 条/轮**在涨。
直到 `crontab -l | grep loop_runner` 才看出来。

**为什么守卫测试抓不到**: `tests/` 只能覆盖**仓库里**的字符串与结构；服务器状态不在覆盖面内。
所以这条只能靠**纪律**（写完回读），不靠测试。

**同族**: §1.1 静默降级（"看起来做了"）、§3.9 盲测写审计（"只读"要能被核验）、
§3.11 "认不出来 ≠ 判定为否"（缺数据要可见）。**共性 = 不要相信没有证据的"完成"。**

### 3.14 声明 ≠ 证据：复制草稿只进「待确认」（2026-09-23）

**口径（owner 定）**: 工作台上点「复制草稿」= 用户**声明已发** → 线索离开「待处理」进
「待确认」(`delivered_log.outreach_declared_at`)。**「已发出」只认证据** —— 服务端在目标帖的
评论档案里真找到你账号的评论 (`outreach_comment_id <> ''`) 时才写 `outreach_posted_at`
并计入 `sent` / 回复率分母。声明**不计入** sent —— 否则价值证据自己失真。

**为什么必须分列（旧实现的三重自相矛盾）**:
1. `mark_sent` 没找到评论时也写 `outreach_posted_at=now` → 前端按 posted_at 判"已发出",
   而 `_outreach_stats.sent` 按 comment_id 判"没发": 前端说发了、统计说 0;
2. 写进去的是**空串**而守卫是 `outreach_comment_id IS NULL` → 该行被**锁死**, 之后按用户名
   增量发现真找到评论也写不进 (同一函数、同一守卫);
3. `counts.sent`(chip) 用 posted_at、`stats.sent` 用 comment_id —— 同一件事两个口径。
实测: 全库 4 行踩中, 而 `outreach_comment_id <> ''` 恒 0 —— 一次真实触达都没登记成功。

**"那不就都堆在待处理里了"（owner 追问, 问对了）**: 全库 1,594 条交付 / 839 条有草稿
在旧口径下**全是待处理**, 而监控腿的前提是有 `reddit_username` —— 86 个 active 订阅里只有
12 个填了 (8 个还是探针号)。所以「待处理」只放**还没动作**的, 动作过的进「待确认」;
阶段模型 = 待处理 → 待确认 → 不宜回 → 已发出 → 已回复 → 已结束, `counts.declared` 另计,
`vibe_outreach_declare`(零网络) 负责声明, 监控腿 (`mark_sent` / 按用户名增量发现) 负责确认。

**事故（我同日自己犯的，记在这里）**: 迁移脚本第一版把条件写成 `outreach_comment_id IS NULL`
—— 全库 1,594 行的 comment_id 都是 NULL → **全表命中**, 给 1,590 条无关行盖了
`outreach_declared_at`。**dry-run 已经报了 1594（预期 4），我仍然 `--apply`** —— 数字不合理
就该停。当场按 `declared_at IS NOT NULL AND outreach_state <> 'unknown'` 回滚（只留 4 条真
声明, 见 `scripts/fix_outreach_declared_state.py` 的 docstring）。教训: ① 迁移的 WHERE 不能把
`IS NULL` 当"空串"; ② **dry-run 的行数是安全阀, 不是仪式**。

**守卫**: `tests/test_doc_contract_guards.py` 1t（声明/证据分列 19 条）。同时修了 1r.g/h/i 三条
**早已过期却一直红**的断言（S3/S5 重设计后仍在断言"加载更多"与"按建议筛选"）—— 红久了就被
无视, 守卫本身也要跟着设计维护。

**同族**: §3.11「认不出来 ≠ 判定为否」(缺数据要可见)、§3.13 配置写入必须回读、§1.1 静默降级。

### 3.15 游标只能由**产生它的那条腿**推进 (2026-09-23)

**规则**: 增量任务的游标 (`after`/`since`) 必须由**执行该增量扫描的那条腿**独占写入。
任何"顺手更新一下状态"的旁路写操作都不得碰它 —— 否则游标会被推到当下,
**把中间还没被扫到的数据永久跳过**（这是最阴的一类丢数据：不报错、不报警、事后无法重建）。

**实测由来**: owner 给了一条自己回复的永久链接问"为什么找不到" → 查出来那条评论在 Reddit 上
**已被删除**（Arctic Shift 与 PullPush 两个独立档案都是 `author=[deleted]` / `body=[removed]`，
所以按用户名的发现腿永远匹配不到）。顺着这条线查监控腿时发现我们自己的 bug：
`_last_check(api_key)` = `MAX(delivered_log.outreach_checked_at)`，而**声明（复制草稿）与
「立即核对」也写 `outreach_checked_at`** → 用户在 app 上点一次核对，整个账号的发现窗口就被
推到当下，**比这次核对更早、但还没被发现的评论会被永久跳过**。

**修法**: 新增 `api_keys.outreach_discover_at` 作为**发现游标**，只有 `discover_user()` 在成功
取回评论后调 `_advance_cursor()` 推进；`_last_check()` 优先读它，为空时回落到旧的
`MAX(outreach_checked_at)`（一次性 bootstrap）。运行时验证：`monitor_step()` 后游标 = 当下，
随后 `mark_sent` 未命中 → 游标**纹丝不动**。

**守卫**: `tests/test_doc_contract_guards.py` 1u（6 条：列在迁移清单 / 优先读新列 / 旧数据回落 /
只有 discover_user 推进 / 调用点唯一）。

**同族**: §3.13（配置写入必须回读）、§3.14（声明≠证据）、§1.1 静默降级 —— 共性都是
**"看起来做了"不等于"真的做了"，而且失败要可见**。

### 3.16 被删回复只能靠"用户贴链接"确认；发现节奏回到真 6 小时 (2026-09-23)

**背景（owner 给了一条自己回复的永久链接问"为什么找不到"）**: 那条评论在 Reddit 上**已被删**
—— Arctic Shift 与 PullPush 两个独立档案里都是 `author=[deleted]` / `body=[removed]`，而该帖
正是我们的交付线索（`delivered_log id=4201`, sub 355, r/SideProject）。**按用户名的发现腿对这种
触达永远无能为力**：作者名在档案里已经不是他了。

**规则一（新入口）**: 这类触达只能靠**用户贴出回复链接**确认 —— 服务端从链接解析 `comment_id`，
再按 id 查证「评论在不在档案 / 是否挂在这条线索的帖下」，成立即登记 `outreach_comment_id` +
`outreach_posted_at` 并计入 `sent`。口径：**链接由用户提供 = 他声明"这条是我的"，服务端做的是
查证（存在性 + 帖归属）**，回执里用 `provenance="user_link"` 标明来源；帖不匹配则拒绝（防错贴）；
档案里查不到 → 留在「待确认」并如实说明（**不硬记成已发出**）。工具：`vibe_outreach_confirm_link`；
前端：待确认卡片「贴链接确认」。

**规则二（节奏）**: 触达发现原来挂在 `v3_scheduler` 的 **daily(24h)** 段，与文档写的"每 6 小时按
用户名发现"不符（实际每天一次）。现已独立成 `MONITOR_INTERVAL = 6 * 3600` 的块，并用
`run_log` 的 `monitor` 事件做持久化断点（重启不顺延，见 `_load_last_monitor`）。

**实测（2026-09-23）**: `vibe_outreach_confirm_link(delivered_id=4201, permalink=<owner 的那条>)`
→ `confirmed:true, comment_id=pbczy9b, state=removed, author_in_index=[deleted]`；355 的 `counts`
从 `sent:0/declared:1` 变成 `sent:1/declared:1`，行 4201 = 「已发出·已被删」。

**守卫**: `tests/test_doc_contract_guards.py` 1v（13 条）。

### 3.17 「查不到」必须留下痕迹并重试 —— 认领机制 (2026-09-23)

**规则**: 用户提供的东西（链接 / comment_id / 申诉 / 反馈）**只要服务端当下处理不了，就必须原样存下来**
并给出明确的重试承诺；"查不到 → 什么都不做" 是最坏的一种静默失效：用户以为在盯，其实没盯。

**实测由来**: owner 用「贴链接确认」贴了回复链接，回执是"公开档案里暂时查不到这个评论 id —— 先留在
待确认"，然后问「会一直监控状态吗？」。查代码：**不会** —— 那个 comment_id 当时被直接丢掉，
之后没有任何针对它的复查（按用户名的发现腿只认作者名，对 `[deleted]` 的作者无能为力，见 §3.16）。

**修法**: 新增认领字段 `delivered_log.outreach_claim_comment_id / _at / _tries / _checked_at`；
`confirm_by_link` 查不到时调 `_record_claim()` 存下 id（同时把线索留在"待确认"），回执明确写
**"已登记认领：每 6 小时自动重查一次，最多 7 天；档案一收录就自动登记为已发出"**；
`retry_claims()` 挂在 `monitor_step()` 里（6h 一轮，批量 `/comments/ids`，1 小时静默期，7 天封顶），
命中且帖对得上 → `_write_match()` 直接补登记；仍查不到 → 累加 `tries` 等下一轮。

**顺带修的同类 bug**: `monitor_step` 选"该扫哪个用户"用的是 `max(outreach_checked_at)` →
用户点一次「立即核对」，这个账号 6 小时内就不再被扫。已改用发现游标 `outreach_discover_at`（§3.15）。

**实测**: `claim_queued:true` → 认领行写入（cid / tries=1 / at / declared）；下一轮 `retry_claims()` =
`claims:1 pending:1 requests:1`，`tries` 1→2；测试数据已清理（不污染真实线索）。

**守卫**: `tests/test_doc_contract_guards.py` 1w（12 条）。

### 3.18 「有数没卡」的第二种成因：计数与阶段判定不同源 (2026-09-23)

**症状（owner 实测）**: 相关线索「已发出」chip 显示 **2**，点进去**一张卡片都没有**；刚用「贴链接确认」
登记的那条出现在「**已结束**」里，徽章写着"被删"。

**根因（两处，互相叠加）**:
1. `_write_match` 找到评论后会**自动写 `outcome='contacted'`**（2026-09-14 的旧决定："触达既已
   发生"）。在 2026-09-22 引入的阶段模型里，`已结束(outcome)` 优先级**最高** → 一登记就进"已结束"，
   「已发出 / 已回复」两个 tab 永远是空的。而且这本身就是**服务端替消费方做判定**。
2. 服务端 `counts` 的 `sent/declared/replied` **不看 outcome** → chip 按"有评论证据"数到 2，
   而 tab 的过滤按阶段（那两行是 `done`）→ 有数没卡。

**修法**:
- `counts` 与前端 `relStageOf` **同序同集**：`done > skip > replied > sent > declared > pending`
  （短路写法，见 `pipeline/metrics.py` 的 counts 块）；
- `_write_match` **不再写 outcome**（事实列只写事实；标记结果仍由人/agent 用 `vibe_mark_leads`）；
- 历史数据：把"注册时自动写上的 `contacted`"清掉（判据 `marked_at == outreach_checked_at` 到秒，
  说明是同一次调用的自动写；人工标的行不动）；
- 徽章措辞 `out.chipRemoved`：`已回复 · 被删` → **`已被 Reddit 移除`** + 悬停解释（公开档案里
  `body=[removed]`/`author=[deleted]` 通常意味着 AutoMod 移除或**账号被平台限制**，不是我们删的）。

**验收（sub 355）**: API `counts` = `{sent:2, declared:1, skip:49, replied:0, done:1}`，与从库里直接按
阶段优先级算出来的集合**逐项相等**（pending = 695-49-2-1-1 = 642）；两行（4201/4301）都在第 1 页。

**同族**: §3.11/§3.14/§3.17 —— 都是"两个地方各算一套 → 用户看到自相矛盾"。**凡是展示口径，
必须与产生它的判定同源**。

### 3.19 换号 = 换人：改用户名必须清发现游标 (2026-09-23)

**背景**: owner 的 Reddit 号 `BigPi100` 被 Reddit 封禁（实测：该账号全部内容在两个独立档案里都是
`author=[deleted]` / `body=[removed]`，`author_fullname=null`，且 `author=BigPi100` 全档案 **0 评论 0 帖子**，
而同帖其他作者按名搜索一切正常）→ 换用新号 `Desperate_Suit_7624`。

**规则**: 用户改「Reddit account」里的用户名时，服务端必须**同时清空该账号的发现游标**
(`api_keys.outreach_discover_at`)，让新号走一次 7 天回看。否则旧号残留的游标会把新号的历史评论
**整段跳过** —— 与 §3.15 同族：**游标只能由产生它的那条腿推进，换人必须重置**。

**实现**: `vibe_outreach_profile` 在写入新用户名前先读旧值，**只有真的变了**才把
`outreach_discover_at` 置 NULL（同名重复保存不清，避免每次保存都触发全量回看）。

**实测**: 切换后 `api_keys.reddit_username = Desperate_Suit_7624`、游标 = NULL；
`discover_user()` 正常按新用户名跑（`fetched:0`、`leads_unregistered:200`）；随后同名再保存一次，
游标保持不变（`cursor_kept: true`）。新号在档案里目前 0 评论 0 帖子（刚建号，正常）。

**守卫**: `tests/test_doc_contract_guards.py` 1y（4 条）。

### 3.20 账号安全闸门：版块移除率必须出现在决策点上 + 被删熔断 (2026-09-23)

**背景（owner 的 Reddit 号被平台封禁）**: `BigPi100` 只发了几条评论就被封。逐条查证: 三条评论在
两个独立档案里都是 `author=[deleted]`/`body=[removed]`/`author_fullname=null`，且 `author=BigPi100`
全档案 **0 评论 0 帖子**（同帖其他作者按名搜索一切正常）→ 账号级限制。

**根因（证据链）**: ① 我们生成的 635 条草稿**没有一条含链接/域名**（不是我们让他贴链接）；
② 他回复的 `r/SideProject` 抽样显示**评论移除率 44%**（发帖 73%），而另一条在 `r/buildinpublic`
只有 3%；③ 草稿开头 3 词重复率 32%（"curious how you" 出现 68 次）；④ 账号全新（age 0 / karma 1）
且没有任何正常互动历史。**新号 + 高移除率版块 + 反复被删 + 模板化措辞 = 垃圾账号指纹**。
封禁按"质量信号"而非数量 —— "只发了几条"恰恰印证了这一点。

**修法（两道闸）**:
1. **版块风险必须出现在决策点上**：`list_delivered` 的查询 `LEFT JOIN sub_safety`，每行带
   `sub_removal_rate` / `sub_removal_n`（一次查询，不用逐条扇出）；`advise()` 回执带 `risk`
   （`high ≥15%` / `medium ≥8%` / `low` / `unknown`）。前端卡片标「⚠ 该版块移除率 44%」，
   并在**冷号**（karma<50 或 age<30 天）+ 高风险版块时，让「复制草稿」**必须先确认**（默认取消）。
2. **被删熔断**：同一 **Reddit 账号** 7 天内被移除 ≥`PAUSE_REMOVED_N(2)` 条 → 暂停触达
   `PAUSE_HOURS(48)` 小时（自最近一条被移除起算）。实现只有两处：`pause_state()`（纯函数，
   吃 epoch 与 datetime）+ `outreach_pause(api_key)`（按**当前用户名**统计，换号不牵连新号）；
   `advise()` 回执带 `pause`，`outreach_stats.pause` 给前端出横幅，`vibe_outreach_advice` 在熔断
   期间**不下发草稿任务书**（与内容级否决同一条路径）。

**阈值可改**: 全部是常量（`PAUSE_REMOVED_N` / `PAUSE_HOURS` / `SUB_RISK_HIGH` / `SUB_RISK_MED`），
改一处即全链路生效。

**实测**: `pause_state(1, now)` → 不暂停；`pause_state(2, now)` → **暂停 48h**；新号（`Desperate_Suit_7624`）
的 `outreach_pause` → 未暂停（旧号的移除不计到新号头上）；`vibe_delivered` 每行带 `sub_removal_rate`
（0.03 / 0.10 / 0.09…）；`vibe_outreach_advice(delivered_id=4201)` 的 `risk` = **high（22%）**。

**守卫**: `tests/test_doc_contract_guards.py` 1z（12 条）。

### 3.21 养号社区清单必须**独立于需求线索池**，且用我们自己的抽样排序 (2026-09-23)

**背景（owner）**: "需要将养号 sub 独立出来, 例如梗图、猫狗等等, 这些完全没有限制, 并且互动率
高的社区, 这样才可以快速积累 karma 值"。账号被封之后, 低 karma 新号在目标社区根本发不出去,
所以"先养号"不是可选项而是前置条件。

**两条设计约束**:
1. **与线索池解耦**: 这些社区的人来玩梗/看猫, **不是需求信号** —— 混进线索池只会污染交付质量。
   养号清单只在 `pipeline/warmup.py` + 工具 `vibe_warmup_subs` 里出现, 不进交付/评分任何一环。
2. **用实测排序, 不用传说**: 每条推荐都带我们抽样的 `c_removal_rate`(100 条评论) /
   `p_removal_rate` / `sample_n` / `sr_restrict_commenting`。抽样的 23 个候选里:
   · **`memes` / `dankmemes` 的 `sr_restrict_commenting=True`** —— 连评论都要版主批准, 新号进去
     根本说不上话 (这条推翻了"梗图区随便刷"的直觉);
   · `NoStupidQuestions` 评论移除率 **0%**、`ProgrammerHumor` **0%**、`AskReddit` 2%、
     `OneOrangeBraincell` 1%、`Eyebleach` 1%、`Zoomies` 1% —— 这些才是新号的安全评论区;
   · 发帖攒 karma 的最佳去处是**宠物照**: `OneOrangeBraincell` 发帖移除 2%、`cats` 6%, 而
     `funny` 63%、`AnimalsBeingDerps` 42%、`Eyebleach` 44% (发帖高风险);
   · `dogpictures` 规则原文写着 "Let your account age at least one month before posting here" +
     "Zero tolerance for karma farming, reposts, or spam" → 明确劝退。

**实现**: `warmup_plan(api_key)` 按 karma/年龄给档位 (t0 只评论 → t1 评论+宠物照 → t2 可发帖),
给每日纪律 (不贴链接/不提产品名/换开头句式/被删就停), 给不推荐清单 + 证据, 给 ETA
(与 `account_ramp` 同口径 5–15 karma/天)。工具 `vibe_warmup_subs()`; 同时挂进
`vibe_account_ramp` 的 `warmup` 段。边界写死: **服务端不代养号**。

**实测**: 新号 (karma 1 / age 0) → `tier=t0`、`target_karma=50`、`gap=49`、`eta_days=[3,9]`；
推荐表按评论移除率升序 (0% → 4% 前八条), `avoid` = memes/dankmemes/me_irl/funny/dogpictures/aww。

**守卫**: `tests/test_doc_contract_guards.py` 1aa（10 条）。

### 3.22 冷号触达节流：日 2 条 / 同 sub 1 条 / 间隔 30 分钟 (2026-09-23)

**规则**: 账号满足"冷号"（`karma < 50` **或** `账号年龄 < 30 天`）时，触达受三条硬限制：

| 维度 | 上限 | 常量 |
|---|---|---|
| 每天触达条数 | **2** | `THROTTLE_MAX_PER_DAY` |
| 同一 sub 每天 | **1** | `THROTTLE_MAX_PER_SUB_DAY` |
| 两条之间间隔 | **≥30 分钟** | `THROTTLE_MIN_GAP_MIN` |

**为什么**: 除了版块风险(§3.20)与重复被删的熔断，新号最典型的 spam 指纹是**一天内连发多条推广向
评论** —— 即使每条都不带链接。Reddit 看的是行为模式，不是单条内容。

**实现**: `throttle_state()`（纯函数，吃 epoch/datetime）+ `outreach_throttle(api_key, sub)`
（按 **Reddit 账号** 统计，天按本机时区）。计数口径 = `COALESCE(outreach_posted_at, outreach_declared_at)`：
**声明也算**（声明就意味着评论此刻已经存在）。

**强制点（三处，缺一不可）**:
1. `declare_sent()` —— 命中节流直接拒绝，回执写清原因与"最早何时可再发"（不写 declared_at）；
2. `confirm_by_link()` —— 同上；
3. `advise()` 回执带 `throttle`；`vibe_outreach_advice` 在节流期间**不下发草稿任务书**
   （与 `pause` / 内容级否决同一条路径）→ agent 侧也自然停发。

**顺带修的坑**: `_mark_declared()` 原来不写 `outreach_author` → 按账号统计的节流/熔断永远数不到
声明行。现在声明时补齐**当前用户名**（`api_keys.reddit_username`）。

**实测**: 冷号（karma 1）`outreach_throttle` → 首条 `limited=false`；声明 1 条后再查 →
`limited=true, today_n=1`，原因两条（同 sub 已发 / 距上一条不足 30 分钟，最早 12:57 可再发）；
再声明第 2 条 → **被拒**（`throttled=true` + 人话说明）。测试数据已清理。

**守卫**: `tests/test_doc_contract_guards.py` 1ab（8 条）。

### 3.23 养号动作闭环：扫描 → 任务书 → 记账（"养号版触达界面"的**服务端**）(2026-09-23)

**owner**: "养号能否做成触达界面呢？扫描 sub-给出草稿-复制粘贴？" —— 能，但有一条**硬边界**：

> **养号评论不能是推广文案。** 触达的目标是让人对产品感兴趣；养号的目标是让这个账号**看起来像
> 这个社区里的普通用户**。如果把推广文案生成器套到养号上，我们只是把 spam 自动化了，新号照样被封。

**因此任务书规矩相反**（`WARMUP_PROMPT_RULES`）：写 1-3 句真实想法/经验/追问；**没话说就跳过这条**；
绝对禁止链接/产品名/公司名/"我们"/推销语气；不要复述标题、不要套话开头（`Curious how you…` 是
封号指纹）；不说"I am building…"。

**服务端三件机械活**（零 LLM，与触达同构）:

| 环节 | 工具 | 说明 |
|---|---|---|
| 扫描该 sub | `vibe_sub_corpus(sub, limit, order)`（既有） | 确定性翻页给**原文事实**（title/score/comments_count/flair）；挑哪条由你/agent 判 |
| 给草稿任务书 | **`vibe_warmup_prompt(sub, post_id?, title?, body?)`** | 与 `draft_prompt` 同形不同规矩；`scan_hint` 带上该 sub 的实测移除率与"挑帖建议" |
| 复制粘贴后记账 | **`vibe_warmup_log(sub, post_id, draft, comment_id?)`** | 写入**独立台账** `warmup_log`（与线索/交付完全分开，不参与打分/计费）；给了 `comment_id` 就去档案查存活（alive/removed…） |

**养号不受触达节流限制**（那 2 条/天是给推广向评论的）；冷号建议 3-5 条/天，全在低移除率社区。
`vibe_warmup_subs` 的 `progress` 段回报今日养号条数与分社区分布（界面用）。

**实测**: `vibe_warmup_prompt(sub="NoStupidQuestions")` → 任务书 + scan_hint；带 title/body → 带事实的
任务书；`vibe_warmup_log(...)` → `today_warmup_n=1`，`vibe_warmup_subs().progress = {today:1, by_sub:[…]}`。
测试行已清理。

**守卫**: `tests/test_doc_contract_guards.py` 1ac（15 条）。

**界面（同轮落地）**: app 工作台新增第 6 个 tab **「养号」**（`warmup-pane`），与「相关线索」同构：
顶部是档位 + 今日条数 + 刷新；一个下拉只列**低移除率、评论不受限**的社区（高风险的不进列表）；
下面是该社区的帖子卡片（标题/赞数/评论数/发布时间/flair，标题链到原帖），每张卡两个动作：
**「复制任务书」**（`vibe_warmup_prompt` → 复制到剪贴板，交给你的 AI 客户端写 1-3 句）与
**「我已发」**（粘贴实际发出的评论 → `vibe_warmup_log` 记账，tab 徽章就地 +1）。
所有文案走 `app-texts.js` 的 `wu.*` / `wb.tabWarmup`（R4 通过）。线上 `app.js?v=2026092315` / `app-texts.js?v=20260923h`。

**修订（2026-09-23, 见 §3.25）**: 卡片主按钮从「复制任务书」改成**「复制草稿」** —— agent 先用
`vibe_warmup_prompt(..., draft=)` 交稿落库, 用户只负责复制粘贴发出; 没草稿时才回落到「取任务书」。

### 3.24 草稿要参考「同类帖的高互动回复」（学真人说话，别像 AI）(2026-09-23)

**owner**: "触达评论应该去找同类型帖子的高互动率回复进行综合参考, 不然一来用词有可能显得 AI,
二来说的话可能互动率低 —— 目的是学真人说话、看看怎样的回复才有高互动率。这个可以应用到触达和养号。"
举例: 在一篇"如何用 Reddit 获客"的帖子里, 一条 **"I have my own lead finder and cold dming reddit tool."**
互动很高, 一堆人求分享 —— 而我们的草稿里**没有这种形态**。

**为什么我们原来没有**: `draft_prompt` 的 few-shot 是 12 句**我们自己写的**合规范例 (不越界、不推销),
它们保证"合规", 但不保证"像人/有互动"。真人的高赞回复有两类形态恰好被我们漏掉:
  (a) **具体经历 + 数字**: "posting on reddit got me like 2 users lol. what actually worked was …";
  (b) **一句能力/资源陈述, 不推销**: "我自己写了个 lead finder + cold DM 工具" → 别人主动来问。

**实现（零外部请求, 纯读我们自己的语料）**: `outreach_advice.top_replies(lead)` 从 `comment_store`
(1000 万条评论, 带 `score`) 取两条线:
  ① **同帖**最高赞回复（这条帖的读者实际为什么点赞）;
  ② **同 sub + 标题 FTS 命中**的帖子里最高赞回复（"同类帖" —— 用 `to_tsquery` 确定性匹配,
     不引入任何相似度模型; 服务端仍不做语义判断）。
阈值 `TOP_REPLY_MIN_SCORE=3`（0/1 分噪声太大）, 每条截断 400 字。

**进任务书的方式（`_refs_brief`）**: 放在「硬约束」之后、「范例」之前, 并写死三条:
  1. 学**语气与结构**, **绝对不要抄内容**、不要用同样的产品名;
  2. 点出上面两种高互动形态（含"只在真能帮到对方时才提, 不要附链接"）;
  3. 结尾要求"不要出现上面任何一条的原文句子"。
`vibe_outreach_advice` 回执同时给 `top_replies`（事实: 来源/赞数/原文），供 agent 与 app 渲染。
养号的 `prompt_for()` 也带这一段（规矩更严: 连"像在讲产品"都不许）。

**实测**: 交付线索 4301（r/buildinpublic）→ 5 条参考, 其中一条正是 owner 说的形态:
"_posting on reddit got me like 2 users lol. what actually worked was finding 5 people on twitter…_"。
另外全库 `score>=5` 且含 "lead finder / cold dm / my own tool" 的评论有 6 条 —— 这类形态确实存在,
只是稀缺, 所以更该被当成参考而不是靠模型自由发挥。

**"相对排名"的三次实测（第 2 轮改进，owner 要求"更贴近高互动"）**:

| 口径 | 结果 | 结论 |
|---|---|---|
| 跨 sub + OR + 按 comments_count 挑帖 | 命中，但内容是动漫帖/荷兰语抱怨 —— **教坏语气** | ✗ 弃 |
| AND 语义（长词 top2）+ 本 sub → 跨 sub 级联 | **一条都命中不了**（实测 0） | ✗ 弃 |
| **同 sub + 标题词 OR + `ORDER BY cs.score DESC`** | lead 4301 出 **5 条**，且第一条正是 owner 举的那种形态 | ✓ 采用 |
| 同帖那条线: 每帖自己的 top N（`TOP_REPLY_PER_THREAD`），下限 2 | 小社区 3 赞也能算"该帖最高赞" | ✓ 采用 |

**教训**: "相对排名"不是越花越好 —— **可复现 + 对题** 优先于指标上的优雅; 每次改口径都要拿真实 lead 复测
(4301/4300 是这两个口径的回归样本)。

**界面**: 「相关线索」卡片在建议里带 `top_replies` 时，渲染一个折叠块「同类高互动回复参考（N 条）」
（同帖/同类帖 + 赞数/该帖最高赞 + 原文 180 字 + "学语气、不抄内容"提示）；养号 pane 的卡片加了
**「看参考」**按钮（`vibe_warmup_prompt` 回执现在也带 `refs`）。文案 `out.refs*` / `wu.refs`。
线上 `app.js?v=2026092317` / `app-texts.js?v=20260923i`。

**追问维度（owner: "筛出被追问/被要链接的形态"）**: 回复底下**有人追问** ("can you share / DM me /\nlink?") 的，才是既高互动、又可能带转化的形态。实现: `ASK_PATTERNS`（14 条词面，确定性匹配、零模型）\n+ `_ask_counts()`/`_ask_samples()`（`parent_id = t1_<cid>` 的子回复批量统计）；每条参考带 `ask_n` + 追问原文，\n**有追问的排前面**，任务书里单独提示一句，界面标「N 人追问」。\n实测: lead 4300 的参考里 `ask_n=1`（追问原文 "this is really helpful, thanks…"）；但 4301/4299 全为 0 ——\n因为我们对子回复的采集是按 sub 限额的，**候选评论的追问常常不在库里**。要提高信号需要: ① 候选帖取更多，\n或 ② 对候选评论单独补采子回复（1 请求/条）。暂不自动补，避免把采集量顶上去。\n\n**守卫**: `tests/test_doc_contract_guards.py` 1ad（15 条）。
**口径改成「相关帖池」（owner 修正，2026-09-23 晚）**: owner 指出我把这件事做复杂了 ——

> "所有相关贴我们都已经筛选出来了，id 355 有 695 条相关线索，只要在这些相关线索里找高回复评论
>  就可以适用所有 695 条相关线索了"。

**完全正确**：交付集本身就**已经是相关的**，不需要再按标题猜"哪个帖相似"（那套 FTS 匹配既复杂又
会跑偏，已整段删除）。现在的两条线：

| 线 | 数据 | 口径 |
|---|---|---|
| ① 同帖 | 这**一条**线索的帖 | 该帖自己的 top N（相对排名） |
| ② **相关帖池** | 该订阅**已交付的全部线索帖**（355 = 695 条） | 池内按赞数排序取前 N |

一处新增的确定性过滤：**够长 + 够多词**（`TOP_REPLY_MIN_CHARS=40` / `TOP_REPLY_MIN_WORDS=8`）——
因为高赞≠可参考（"nice try nerd" 也能拿 10 赞，实测被它混进来过）。

**实测（公网端点，lead 4301）**: `refs_n=5`，全部 `source=lead_pool`，赞数 23/12/8/6/5（比旧的
FTS 口径的 3–4 赞高一个量级，因为池子覆盖了整个订阅的交付集），且短吐槽已被过滤掉。

**池子体量 + 补采实测（owner: "跑"）**: 写了 `scripts/backfill_delivered_comments.py` 对**缺评论的
交付帖**逐帖补采（幂等 + 可续跑 + 帖间限流；空帖也记 `comment_fetch_log` 防重拉）。
sub 355 一轮结果：**469 帖 → 新入库 1,274 条评论, 空帖 347, 失败 0**。

| 指标 | 补采前 | 补采后 |
|---|---|---|
| 有评论的交付帖 | 222 / 695 | **344 / 695** |
| 池内评论数 | 1,769 | **3,043** |
| score ≥ 2 | — | 111 |
| **score ≥ 3** | 24 | **24（没变）** |

**结论（重要）**: 补采买到的是**覆盖面**，不是**高互动存量** —— 补进来的都是冷帖（赞数 0/1），
所以「相关帖池」质量没变（lead 4301 的 top-5 参考一模一样）。另外抽查确认那 347 个"空帖"**在公开
档案里真的没有评论**（原始 `/comments/search?link_id=` 也是 0），不是脚本问题。

**三个杠杆（owner "可以" → 已做）**:
1. **下限**: 池内口径本来就是 `score ≥ 2`（常量 `TOP_REPLY_MIN_SCORE`），再叠"够长+够多词"过滤 →
   总输出仍是按赞数取前 5，所以对厚池子无影响、对薄池子不再空手；
2. **定期复采（已挂 6h 巡检腿）**: 新模块 `vibedollar_v2/pipeline/reply_pool.py`，`refresh(limit=40)`
   每轮复采 **评论快照过期（默认 3 天）** 的交付帖（≈160 帖/天），赞数会随现实长大；
   同一模块也提供 `targets()`（缺评论 or 过期）与 `fetch_and_store()`，CLI `scripts/backfill_delivered_comments.py`
   只是薄封装。run_log 的 `monitor` 事件新增 `pool_posts` / `pool_new` 字段可核对；
3. **其它订阅补采（已跑完，221 帖 → +1,582 条评论，空帖仅 16）**:

| sub | 补采帖 | 新增评论 | 空帖 | 池内帖/评论 | ≥2 赞 | ≥3 赞 | 最高赞 |
|---|---|---|---|---|---|---|---|
| 345 | 56 | +220 | 11 | 45 / 479 | 91 | **56** | **66** |
| 355 | 469 | +1,274 | 347 | 344 / 3,047 | 111 | 24 | 23 |
| 362 | 8 | +247 | 0 | 8 / 247 | 0 | 0 | 0 |
| 366 | 60 | +536 | 1 | 64 / 615 | 8 | 1 | 3 |
| 367 | 69 | +387 | 2 | 67 / 1,851 | 75 | 16 | 21 |
| 371 | 19 | +89 | 1 | 26 / 850 | 62 | 17 | 18 |
| 397 | 8 | +101 | 1 | 7 / 105 | 0 | 0 | 1 |
| 398 | 1 | +2 | 0 | 1 / 2 | 0 | 0 | 0 |

**读数**: 345（美甲）与 367（遛狗）/371 的池子又厚又有真赞数（345 最高 **66 赞**）；
362/397/398 评论不少但**几乎零赞**（小社区没投票）→ 这些订阅的参考只能靠"同帖"那条线。

**复采配额按订阅轮转（owner 定，2026-09-23）**: 复采额度是**全局共享**的（6h × 40 帖 ≈ 160/天）。
原来按 `post_id DESC` 全局取 → "欠债多/新帖多"的订阅会一直吃满额度，**其它客户饿着**。
现在 `targets()` 分两步：① 每个订阅先各拿 `limit/n` 份（单订阅上限 `slack`（默认 3）倍基础份额）；
② 轮转补足到 `limit`。实测 `targets(limit=12)` → **12 条来自 12 个不同订阅**（397/8/400/345/344/371/367/
141/4/138/375/355）；`targets(sub_id=355, limit=5)` 仍只取 355。`refresh()` 回执新增 `by_sub`，
`run_log` 的 `monitor` 事件带 `pool_by_sub` 可核对公平性。

**同社区优先（实测发现并修）**: 一个**订阅横跨多个 sub**，池子直接按订阅取会把**别的社区的语气**
当参考（实测 367 的一条线索参考到"我家合同不允许别人进屋"这种无关内容）。现在池内
`ORDER BY same_sub DESC, score DESC` —— **优先同社区**，不够时再退到订阅其它社区（那条线索 5 条里
3 条来自 r/Dogwalking，其余退回订阅池）。这也是"相关帖池"的正确形态：**订阅=产品相关，社区=语气相关**。

**两次 SQL 踩坑（记下来省下一次）**:
  · `comment_store.fetched_at` 是 **TEXT**（`'YYYY-MM-DD HH:MM:SS'`）→ 与 `now() - interval` 比较必须
    `MAX(cs.fetched_at)::timestamptz`，否则 `UndefinedFunction: text < timestamptz`（实测踩到）；
  · `comment_fetch_log.fetched_at` 也是 TEXT（表先由 `comment_enrich` 建过）→ 写入用
    `to_char(now(), 'YYYY-MM-DD HH24:MI:SS')`，不要把建表语句改成 TIMESTAMPTZ（表已存在, 改不了也不该改）。

**事故（同日，我自己踩的）**: 我把 `refs = top_replies(...)` 误插进了 `draft_prompt()` 而不是
`advise()`（两者都有同一段 G3 注释，锚点选错）→ `advise` 返回时引用未定义变量 → 线上工具报
`建议生成失败: NameError`。是"公网实测 + 打印完整错误串"抓出来的（只看 `refs_n=0` 会误判成"池子空"）。
**教训**: ① 同名注释在多处出现时不要拿它当锚点；② 线上验证要**打印错误字段**而不是只看计数。

**守卫**: 1ad（15 条，含"参考取自交付池""误插导致 NameError"的回归断言）。

### 3.25 养号也走「agent 交稿 → 用户复制草稿」，不许把任务书丢给人 (2026-09-23)

**owner**: "Warm-up 应该也是让 agent 去完成, 就像触达一样, 直接复制草稿, 而不是复制任务书。"

**为什么这不是 UI 小事**: 触达那条线早就形成契约 —— *agent 用 `draft=` 交稿 → 服务端落库 → 卡片
显示成稿 → 用户点「复制草稿」直接发*（`outreach_draft`, 见 §3.14）。养号却停在「复制任务书」: 用户
拿到的是**一段指令**, 还得自己找 AI 客户端、贴指令、再贴回复 —— 最后一跳留在人手里, 与"agent 干活"
的产品姿态相反; 而且多数人这一步会**照任务书自己编一句**, 质量反而低于让 agent 写。

**落地（服务端存稿 + 界面只复制成稿）**:

| 环节 | 工具 / 机制 | 说明 |
|---|---|---|
| 存稿 | 新表 **`warmup_draft(api_key, sub, post_id, draft, created_at, updated_at)`**（`sub_safety._NEW_TABLES`）+ `warmup.save_draft()` / `drafts_map()` | 与 `outreach_draft` 完全对称: 草稿**服务端存一份**, 界面才有东西可复制 |
| 交稿 | **`vibe_warmup_prompt(sub, post_id?, title?, body?, draft=)`** | 传了 `draft` 就是**本次写入**（`draft_written`）; `draft_stored` = 这条帖**当前**有没有稿（与本次调用无关）; `outreach_draft` 回成稿原文 |
| 整屏读 | 新工具 **`vibe_warmup_threads(sub, limit=20, order)`** | 帖子列表 + 每条的 `draft` + `logged`, **一次调用**渲染整屏。养号一屏 20 条, 逐卡扇出会把 agent 的往返打满 |
| 界面 | `data-wu-copy`「复制草稿」(主按钮) / 没草稿回落「取任务书」 | 另有「看参考」「我已发」; 文案走 `wu.*`（R4） |

**补鉴权（同轮发现的漏洞）**: `vibe_warmup_prompt` 原来直接用 `key` 却没调 `_require_auth_read(headers)`
—— 之前只是"生成任务书"还不明显, 一旦能**写库**就是越权入口。现在与其它养号工具一致。

**实测（公网 MCP, key 见 `_tools/test_wu_draft.py`）**: `vibe_warmup_threads("NoStupidQuestions", limit=3)`
→ `with_draft=0`; `vibe_warmup_prompt(sub, post_id, draft=<一句>)` → `draft_written=true, draft_stored=true`;
再列 → `with_draft=1` 且那条帖带回 `draft` 原文。测试行已清理。

**客户侧文档**: `publish/vibedollar-skill/SKILL.zh-CN.md` / `SKILL.md` 都补了 `vibe_warmup_threads` 行与
"养号是同一条流水线"段落 —— 否则客户的 agent 还是只会把任务书丢给人（功能只对"知道它存在的人"有效）。

**隔离跑（同日, owner: "隔离跑一次, 看看 Warm-up 是否能正确生效"）**: 隔离包 `_tools/iso_warmup_20260923/`
只放两份 skill + key + 任务书 (场景写成真实客户: 新号 karma=1, "我不想再看一堆规矩说明, 我想直接拿到能
发出去的东西"), **任务书里不提任何养号工具名** —— agent 只能从文档里自己读出流程; 一个有本仓上下文的
subagent 全程未读仓库。三头证据 (不是转述):

  · **服务端**: `warmup_draft` **0 行 → 3 行** (DB 直查; 三条就是它写的原文), `warmup_log` 仍 **0 行**
    —— 它没假记"已发出";
  · **接口**: `vibe_warmup_threads(sub=NoStupidQuestions, limit=20)` `with_draft: 0 → 3`, 三条 `draft` 原文回填,
    `logged: false`;
  · **界面条件**: 该 sub 在 `vibe_warmup_subs` 可评论清单里是**第 0 个 (下拉默认)**, 卡片渲染条件是 `d.draft` 为真
    → 主按钮就是「复制草稿」并把草稿前 220 字印在卡上。

  → **结论: 流程能生效** (agent 交稿 → 服务端落库 → 用户复制草稿), 与触达那条线同构。

隔离跑同时挖出 9 处歧义/缺口, 其中 4 处会实际伤到客户, 已当场修掉:

| # | 缺口 (隔离 agent 的原话) | 修法 |
|---|---|---|
| 1 | "threads 行里只有 title/url, 没有正文 —— 我只能凭标题写"; 而 app 一直在传 `t.body` (永远是空串) | 行里加 **`body` 摘要 (1200 字)** → 任务书里终于有「这条帖子的事实」 |
| 2 | "养号回执里完全没有 `draft_check`/`failed_detail`, 无法知道稿子过没过复核" | 新增 `warmup.check_draft()`: 确定性检查 链接/产品名/推销/套话开头/复述标题/超 3 句; 与触达同形, **只报命中、不拦截落库** |
| 3 | `rules[2]`「同一天不要在同一个 sub 连发多条」 vs `daily.comments`「3-5 条」——"不知道 3 条该分散到几个社区" | 改成「**每天 3-5 条, 分散到 2-3 个社区**, 同社区连发隔 30 分钟」+ 显式「**草稿可以多备, 发要按纪律**」 |
| 4 | "两个 sub 的 comment_removal_rate 都是 0.0, 没有 tie-break"; 且同回执里 `tier="t0"` 与 `rate.tier="starter"` 两套词表没解释 | `vibe_warmup_subs` 加 **`pick`** (推荐社区 + 排序规则) 与 **`tier_note`** (养号档位 ≠ 计费档位) |

另外还修了 3 处措辞/说明 (不再诱导、写清分工): `next.why` 的「20 条还没草稿」→ 明说**不用全写**;
skill 两份文档补上 `body`/`draft_check`/`pick`/`tier_note`, 以及 **`vibe_warmup_subs` (无障碍社区攒 karma) 与
`vibe_account_ramp(subscription_id)` (体检自己的线索社区能不能发帖) 的分工**、`vibe_warmup_log` 的台账语义
(不带 `comment_id` 也照记, 养号评论**不进**触达熔断)。

留档不改的 (属"客户自己判断", 不是缺陷): 今天写几条 / 跳过哪些帖 / 复核重拉时的 limit 与排序。
隔离包自身一个错也记下: 任务书写"账号年龄 0 天", 而服务端档案是 7 天 —— 是任务书的问题, 不是服务的。

**养号帖必须"新鲜"（同日, owner 直接把界面贴回来）**: owner 贴的养号屏长这样 ——
`what's a footjob` ▲1 💬0 **147 小时前**、`Was this abuse?` 同款 …… 一屏全是 **6 天前**的帖。
根因**不是排序**: **养号社区不在任何订阅里**, 主程序从不刷新它们的语料, `post_store` 里还是
2026-09-13 那次养号调研留下的快照 (`MAX(fetched_at)`=09-17, 最新帖 146 小时前)。老帖没人看 →
评论上去也**攒不到 karma**, 而养号的全部目的就是攒 karma。

修法: 打开某个养号社区时**按 TTL(10 分钟) 增量拉一次真·最新帖** (arctic 档案, 最近 3 天), 再按
写死的排序返回 —— **有草稿的在前** (刚交的稿别沉下去) → **新的在前** (`order=hot` = 评论多的在前);
超过 3 天的帖在新鲜帖够多 (≥5) 时不显示; 每行给 `age_h`, 回执给 `freshness{refreshed, age_min_before/after,
fetched, new, dropped_no_ts, dropped_old, err}`; 界面表头显示「刚拉到 N 条新帖 / 快照 M 分钟前」,
点「刷新」= `force=true` 跳过 TTL。

**踩到的坑（值得记）**: `providers.get_providers()` 按**绝对包名** `pipeline.providers.*` 装载, 业务机上
那是**另一份较旧的副本** (`/opt/vibedollar/pipeline/providers/arctic_shift_provider.py`, 14 KB, 09-19),
**它返回的帖没有 `created_utc`**; 而 `post_store.upsert_posts` 对缺失时间戳的兜底是 `int(time.time())`
—— 直接用它 = 3 天前的帖被盖成"刚刚" (**假新鲜**, 比旧数据更坏)。仓库同源的那份
(`vibedollar_v2/pipeline/providers/…`, 33 KB, md5 与仓库一致) 才带 `created_utc`/真实赞数。
所以养号刷新**显式 import v2 树那个类**, 并把"没有时间戳的帖一律丢弃"写成硬规则。

实测: 刷新 NoStupidQuestions → `fetched=20, with_created_utc=20`, 最新帖 **0.0 小时前** (刚刚发布的)。

**养号效果也要监控（同日, owner: "养号的帖子发出去会监控效果吗? 和触达那样"）**: 原来养号只在
**记账那一刻**查一次存活 (`log_activity` 里带 comment_id 才查), 之后**再也不看** —— 等于一个账本,
回答不了"我这几天发的评论还活着吗、攒到 karma 了吗、哪个社区真的有用"。养号唯一的产出就是
**评论活着 + 拿到赞 (评论赞 ≈ karma)**, 不看这个, 下一轮还是瞎猜。

落地 (与触达 `recheck_due` 同构):
  · `warmup_log` 加列 `score` / `replies_n` / `checks_n` (`sub_safety._NEW_COLUMNS`);
  · `warmup.recheck_logged()`: 6 小时一轮、最近 7 天、按 `comment_id` **批量**直查 (`fetch_ids` 100/请求),
    写回 存活(`state`)/赞数/有人回(`count_replies`, 每轮封顶 40 次请求)/`checks_n`; 只认**带了 id** 的记账
    (没 id 的查不了证 —— 那不是监控, 是账本);
  · **6h 巡检腿** (`v3_scheduler` 的 monitor 段) 每轮跑一次, `run_log` 的 monitor 事件加
    `wu_checked/wu_alive/wu_removed/wu_score` 可核对;
  · `warmup.effect_stats()` (零请求): 已发 / 存活率 / 累计赞数(≈karma) / 有人回 / **分社区** / 最好的几条;
    工具侧 `vibe_warmup_subs`(带 `recheck=true` 可立刻复查) 与 `vibe_warmup_log` 都回 `effect`;
  · 界面: 表头常驻「已发 N · 存活 X% · +S 赞」+「复查效果」按钮; 卡片的「我已发」变成
    「已记录 · 存活 +3」(被删就显示「被删」) —— 与触达的存活徽章同构。

**顺带校准"取哪些帖"**: owner 追问"养号不能找最新的帖子…这么旧的帖子评论了也没用" —— 对: "最新"不是
目标, "**有人看**"才是。但档案通道这些社区 `score` 恒为 1、刚发布的帖 `comments_count=0`, 可用信号只有
"新"+"评论数"。默认口径取折中 `order=best`: **6 小时内的帖**算甜点窗, 其内**先看有没有人聊 (c>0)** 再按新;
纯 `new` / 纯 `hot` 各留一个 order。另外 `upsert_posts` 是 INSERT OR IGNORE (不更新已有行) →
新增 `_touch_fresh()` 把已入库帖的**赞数/评论数刷新成最新**, 否则热度信号永远是死的。
等 `effect` 数据攒起来, 就用我们**自己**的成活率/赞数去校准这个排序 (而不是继续拍脑袋)。

**事故：「我已发」粘了链接什么也没发生（owner 实测, 同日）**: owner 原话 —— *"我点击了我已发, 然后粘贴了
评论链接, 但帖子还在养号里, 并且也不知道在哪监控, 总之养号的用户交互和之前触达一样, 又是一团糟"*。
查库实测那一行: `comment_id=''` (空), `draft='https://www.reddit.com/r/NoStupidQuestions/comments/1wil9aj/comment/pbj87ut/?utm_source=share…'`
—— **链接进了 `draft` 字段**。根因: 界面那个框 (`window.prompt(T('wu.draftPh'))`) 收的是"评论正文",
写死只传 `draft`; 而 `vibe_warmup_log` 的监控只看 `comment_id`。两边字段不同名 ⇒ 用户以为在监控,
其实什么都没登记 (§1.1 静默失效那一类)。

修法 (与触达**同名同形**, 不再各造一套):
  · **服务端收链接**: `log_activity(..., permalink=)`, 或把链接塞进 `comment_id` —— 复用触达的
    `parse_comment_permalink()` 解析出 `comment_id` + `post_id` (**链接里的帖 id 是权威**, 用户点错卡也能纠正),
    当场查存活/赞数/有人回; 粘了既不像链接也不像 id 的东西 → 明确回 `link.warn` "查不了证";
  · **`draft` 可省**: 只粘链接时, 服务端拿这条帖**已存的草稿**补台账;
  · **已发清单**: 新函数 `list_logged()` + 新工具 `vibe_warmup_logged(sub?, days?, limit?)` (工具 49 个) ——
    每条给出 存活/赞数(≈karma)/有人回/复查次数/永久链接 + `stages` 计数 (在监控 / **没 id 查不了证** /
    存活 / 被删);
  · **界面分页**: 养号 pane 加「**还能发的 / 已发（监控中）/ 全部**」三态下拉, 已发的卡片**离开待发列表**;
    「我已发」框改成收**评论链接**(placeholder 直接写"Reddit 分享→复制链接"), 回执按是否解析出 id
    给两种 toast: 「已进监控 · 存活 · +N 赞(每 6 小时复查)」/「没解析出评论 ID —— 查不了证, 再粘一次链接」。
    (app.js?v=2026092323 / app-texts.js?v=20260923p)

**教训 (§1.x)**: 同一件事在两个面上**字段不同名**(触达收 permalink、养号收 draft), 用户就会把链接粘进
正文框 —— 而且**没有任何报错**。凡是"用户粘一串东西进来"的入口, 都要①收最自然的形态(链接)②当场
验证③没解析出来就**明说查不了证**。

### 3.26 「前 1% 最受欢迎的评论者」：徽章拿不到，但**行为等价物**能算 (2026-09-23)

**owner**: "有一些用户有'前 1% 最受欢迎的评论者'的标签, 这些用户能找到吗?"

**先给否定结论（带证据）**: Reddit 的那个标签是 **achievement**（成就），**不在评论对象的字段里** ——
实测 3 个 sub (AskReddit / NoStupidQuestions / AmItheAsshole) 各 100 条**档案原始行**，全文扫
`achievement / percent / badge / commenter` **零命中**；档案里的 `author_flair_text` 只带**社区用户
flair**（AITA 的 "Partassipant [1]"、NoStupidQuestions 的自定义 flair），不是成就。所以"按徽章捞人"这条路
不存在 —— 不要在后面某轮又把它当可行方案重提。

**换个口径就能答"能找到"**: "谁是这个社区里被点赞最多的人"这件事，**我们自己的库就能算** ——
`comment_store` 有 1066 万条评论 + **真实 score**。新增 `outreach_advice.top_commenters(sub)`：

| 口径 | 值 |
|---|---|
| 样本 | 该 sub 在 `comment_store` 的**全部存量评论**（零外部请求） |
| 门槛 | 条数 ≥ `min_n`（默认 3，防"一条爆款"） |
| 排序 | 该 sub 内**总赞数**（并列看均赞） |
| 过滤 | 机器人/版主（`_BOT_AUTHOR_RE`）默认剔除，`include_bots=true` 可看 |
| 输出 | 每个作者：条数 / 总赞 / 均赞 / 最高赞 + **一条代表作**（原文片段 + 永久链接） |

实测（存量最厚的几个社区，2026-09-23）: Accounting 头部 `Helpful_Dev` 10 条 / 193 赞 / 均 19.3、
`Team-_-dank` 5 条 / 133 赞 / 均 26.6；SaaS `meshifthenelse` 30 条 / 87 赞（AutoModerator 902 条
1 赞 —— 正是被过滤掉的那类）。**这正是我们的场景需要的**: 徽章是 Reddit 全站 + 滚动窗口的荣誉，
我们算的是**你订阅的那几个社区**里的头部，而且随时可算、口径可复现。

**方法修正（owner, 同日）**: 第一版是"**每个作者给一条代表作**"——owner 否掉了:
*"方法不是给每个人找一个代表案例, 而是要**集中学习几个特别好的, 案例富集, 进行模仿学习**"*,
随后澄清 *"我说的集中几个特别好的还是**用户** —— 即我们自己算出来的头部评论者"*。
所以 `style_corpus(sub)` 分三步（全部确定性, 零模型）:
  ① **选人**: 该 sub 内条数 >= 6 且**均赞** >= 2.5 的作者, 按均赞排, 取前 **4** 位 (机器人/版主剔除;
     冷社区自适应: 选不出 2 个人就把条数门槛降到 3 —— 宁可少几个人, 也不要没有范例);
  ② **富集案例**: 每人该 sub 内**够长够多词**(`_substantive`: >=40 字 / >=8 词)的高赞评论 <= 8 条,
     **按人轮转**收集 (不让第一个人的案例塞满), 共 <= 24 条;
  ③ **风格统计**: 平均句数/字数、含具体数字比例、第一人称开头比例、问句结尾比例、高频开头词。
这份语料**直接进任务书** (`style_brief` → 触达 `draft_prompt` 与养号 `prompt_for`, 任务书里 <=14 条),
与 `top_replies` 并列: **那个讲"这条线索该说什么", 这个讲"这个社区的人怎么说话"**。
`vibe_top_commenters` 的回执里 `style_corpus` 就是这一块 (排名视图 `authors` 仍在, 供"谁有影响力")。

实测: r/Accounting → 4 位 (`Helpful_Dev` 均赞 19.3 / `CageTheFox` 13.2 / `Neelix18056` 5.7 /
`Pristine_Shirt_3244` 4.7) + 24 条案例, 风格统计 平均 2.8 句 / 156 字 / 29% 含数字;
r/buildinpublic (冷社区) → 自适应后仍有范例, 且**任务书 6832 字里确实带上了 `u/Sketaverse` 的评论**。

**又一处静默失效 (同日实测)**: 兜底名单原本按 `WARMUP_SEED` 顺序取前 4 个 —— 恰好全是
**0 条评论**的社区 (NoStupidQuestions/ProgrammerHumor/AskReddit/explainlikeimfive) → "试了没人"
就放弃兜底, 而真正有 1200+ 条评论的 `Eyebleach`/`Catmemes` 排在第 6 位**根本没被看**。
修: `warmup._corpus_size_order()` 把候选按**我们库里的评论量**重排 (同类目仍然优先), 兜底默认
看到 8 个; `same_domain_subs()` (订阅域) 同样重排。实测 rarepuppers/AnimalsBeingDerps/
NoStupidQuestions → 现在都能拿到 4 位达人的 12 条案例 (来自 Catmemes/catsstandingup)。

**落地验证 (owner: "现在这些'达人'参考会被用到触达和养号的草稿创作中了吗")** —— 逐条实测, 两个都接上了,
但**养号的来源社区往往不是当前那个** (这符合口径, 但必须知道):
  · **触达**: `vibe_outreach_advice(4301)` (r/buildinpublic) → `style_corpus.picks=4`, 24 条案例,
    任务书 **10692 字**里 4 位达人**全部出现** ✅。
    顺带修一个真 bug: 旧写法按作者顺序 append, 前两位就能把 14 条配额吃光 → **第 4 位在任务书里
    根本不出现**。改成**轮转取满** (`while len(ex) < cap_n`) 后每位都出现。
  · **养号**: `vibe_warmup_prompt(NoStupidQuestions)` → 任务书里**有**达人范例 (长度 944 → 3558 字) ✅,
    但来源是**同类目社区 r/Eyebleach** 的三位 (中位赞 17 / 15.5 / 3.5) —— 因为
    NoStupidQuestions 在我们库里只有 **52 条评论且全部 0 赞**, 选不出人; AskReddit/ProgrammerHumor
    **0 条**。按 owner 的口径**不降标准**, 于是换同类 sub。
  · **同类 sub 必须分域**: 养号社区与订阅清单无关 —— 拿订阅的 sub 当"同类"是错的域。新增
    `warmup.is_warmup_sub()` / `warmup.same_kind_subs()` (同类目优先, 再补其它养号社区),
    工具按域取: 养号→养号清单; 其它→订阅清单 (`product_sub_list`)。
  · **补语料脚本**: `scripts/backfill_warmup_comments.py` (逐帖按 link_id 拉评论, 带真实赞数;
    `--fresh-posts` 先从档案拉最新帖)。实测 r/explainlikeimfive +673 条 (1224 条/522 条有赞),
    但**作者维度仍选不出人** (673 条来自 12 帖 → 没人能在单帖批次里攒到 6 条) ⇒ 说明**光补评论不够,
    还得摊到足够多的帖上**; 而 r/Eyebleach 那批 (早先按订阅池补过) 已经能稳定选出 3 位达人。

**方法 2.0（owner 第三轮口径, 同日）**: "选人应该是**每个 sub 选**, 选的标准是**看平均值**并且要
**剔除「偶发爆款」**, 这样对于任何订阅的产品触达或者养号, 都可以有**充足的余料**进行学习; 另外如果一个
sub 没有平均值以上的也**不用强行降低标准**找, 因为总有**同类型 sub** 有合适案例"。落地:
  · **每个 sub 各自选人** (不跨社区混排) —— 候选 SQL 以 `lower(sub)=lower(?)` 为界;
  · **看平均值但抗爆款**: 排序键 = **中位赞** (`percentile_cont(0.5)`), 均赞只作展示; 再**剔两类**:
    "单条占总赞 >= 50%"(`STYLE_ONE_HIT_SHARE`, 一条爆款撑起来的一次性选手) 与
    "有赞评论 < 3 条"(`STYLE_MIN_SCORED`, 薄记录); 机器人/版主照旧剔除;
  · **不降标准**: 删掉上一版的"冷社区把条数门槛降到 3"自适应; 目标 sub 选不满 2 人
    (`STYLE_PICK_MIN_PICKS`) 就换**同类 sub** —— 触达用 `same_domain_subs(api_key)` = 该订阅
    `product_sub_list` 里的其它社区 (同一个产品域, 天然同类); 养号用 `WARMUP_SEED` 里同类目的
    养号社区。案例**从他被选中的那个 sub 取**, 逐条标 `from_sub`; 任务书里同类社区的人会标
    "[来自同类社区 r/X]"。
  回执新增 `target_sub_picks` / `fallback_used` / `excluded_one_hit` / `excluded_thin` ——
  这次到底用的是谁的案例、剔了几个爆款, 一眼可核。

**追问: "这4人在哪些 sub 活跃" (owner, 同日)** —— 这一问暴露出两个必须分清的面:
  · **我们库里** (`comment_store`): 只看得见**我们采集过的**社区。实测那 4 位每人只有 1-3 个 sub
    (Helpful_Dev 3 个 / CageTheFox 2 个 / 另两位各 1 个)。
  · **公开档案** (arctic `/comments/search?author=`): 他**真实的活跃面**。同一个 Helpful_Dev 最近 100 条
    是 r/AdeptusCustodes(15) / r/Warhammer(13, 214 赞) / r/3Dprinting(11) / r/Accounting(11, 316 赞)
    —— **主战场其实是 Warhammer 模型**, 在 Accounting 只占 **11%**: **路过型高手**。
    CageTheFox 是 r/Accounting 24 条(423 赞) 的**常驻**; Neelix18056 23/37 条常驻; Pristine_Shirt_3244
    反而以 r/G37 (汽车, 38 条) 为主, Accounting 22 条。

所以新增 `commenter_profile(author, focus_sub)` + 工具 `vibe_commenter_profile` (工具 **51**): 两面并排,
并给**确定性判定** —— 目标 sub 占他最近活跃 **>=30% = 常驻 / 10-30% = 兼有 / <10% = 路过**。
**口径意义**: 学语气要挑**目标社区的常驻**写手; 路过型高手写得再好, 也不代表这个社区的说法。
`top_commenters`/`style_corpus` 的每个 pick 也补了 `subs_in_our_corpus` (零请求, 视野窄但诚实)。

**用途（写进 skill 两份文档）**: ① 学这个社区**最会说话的人**的语气与结构（沿用"学语气、不抄内容"的纪律）；
② 看这些人**出现在哪条帖下** = 那条帖有流量（挑帖信号）。
**边界（写死）**: 只输出公开事实；**不提供 DM 名单、不代发、不判断"该不该联系他"** —— 拿去做批量私信是
spam，Reddit 会封号，后果自负。工具 = `vibe_top_commenters`（工具 50 个，免费读桶）。

**守卫**: **1ai**（口径 / 机器人过滤 / why_not_badge / 工具在役 / skill 两份）。

### 3.27 `systemctl is-active` ≠ 服务在服务：部署自证必须**等端口在听** (2026-09-23)

**事故**: 一次 `deploy_python.py` 同时部署 2 个文件 → 脚本**连着重启了 mcp-server 两次**；第二次启动
在"绑定端口"之前卡住，`systemctl is-active` 仍报 **active**，而 `cloudflared` → `127.0.0.1:8769` 已经
是 **502** —— **MCP 全站不可用约 7 分钟**（客服/agent 侧所有工具都调不通）。是我自己调公开端点时才发现，
部署脚本当时打的是"✅ 部署完成 + 状态: active"。

**根因**: 脚本的自证只有两条 —— 双端 md5 一致 + `is-active`。而 `is-active` 问的是"进程在不在"，
不是"**在不在服务**"（uvicorn 还没 bind 也算 active；卡住/半启动同样算 active）。

**修法**: `deploy_python.py` 重启后从 unit 的 `ExecStart` 里取 `--port`，用 `ss -ltn` **轮询最多 40 秒**
等端口真的在听；超时 → 打印 ❌（附 `journalctl -u <svc> -n 50`）并**以非零码结束**，不许再让
"部署完成"盖住一次线上中断。没有端口的服务（例如纯调度进程）仍只看 `is-active`。

**顺带记一条操作纪律**: 部署后**不要只看脚本输出** —— 用公网端点和 /app.html 各打一次（这次就是
公网 502 才暴露的）；SSH 在业务机上本来就间歇性 banner timeout，所以"ssh 连不上"不能当成
"服务没事"的证据。

**监控时抓到的一处"静默降级" (同日 22:5x)**: 养号复查把 owner 那条评论 (`pbj87ut`) 从 `alive` 写成了
`unknown` —— 看起来像"评论被删了", 实际是**服务端到档案的读超时** (`ReadTimeout`, 刚跑完 ~1 万条评论的
补采之后尤其明显; 同期 v3-backend 也在报同样的错), 而 `fetch_ids` 只有 **1 次尝试**, 一次抖动就变成
"一条都没查到"。两处修:
  · `recheck_logged()`: 批量查询**一行都没回来**时判定为**请求失败**, **不写状态**(保留上一次的
    `alive/removed` 结论), 返回 `fetch_ok=false` + 明说"这轮没取到, 下轮重试" —— 失败绝不冒充"评论没了";
  · `fetch_ids(retries=)`: 关键路径 (养号/触达复查) 用 **3 次尝试 + 5s 间隔**。
修后实测: `fetch_ok=true, state=alive, score=1, checks=3` (那条评论其实一直在, 还有 1 个赞)。

**运维观察 (同日)**: 我这一晚为验证连续部署了 7-8 次 → `v3-backend` 被重启 3 次/30 分钟, 调度器的
**内存计时器被反复重置** (停机不计数据, 但 60s/30min 的节奏会被推迟)。纪律: 成批改动**攒一次部署**,
别把生产调度器当开发热重载用。

### 3.28 巡检报告"一整天没收到" = 监控自己静默挂了（超时把报告和邮件一起吞掉）(2026-09-23)

**owner**: "巡检报告好像一天都没收到"。

**根因（实测）**: 运维机每小时跑 `inspect.py` → SSH 到业务机跑 `ops_check.py`。业务机里
`ops_check.py` 现在要 **128-152 秒**（profile: 654 次 DB execute 共 103s，其中 post_store 622 万行 /
comment_store 1107 万行的 COUNT 是大头；另 31 次 shell 调用 48.8s）——**越过了 inspect.py 里写死的
90 秒超时** → `subprocess.TimeoutExpired` **直接抛出** → 脚本崩 → **既没报告也没邮件**。
最后一次成功报告停在 **09-22 21:05**，之后 26 小时全静默，没有任何告警（最坏的监控形态:
监控者自己失明而且不吭声）。

**修法**:
  · `inspect.py`: 新增 `ssh_safe()` —— 超时/异常**不抛**, 返回 `(rc, out, err, 秒)`; ops_check 超时
    90 → **240s**（1.6x 余量）; 任何失败都**降级成一份 🔴 报告并照常发邮件**（含耗时, 逼近上限会提示）
  · `agent/runner.mjs`: 外层 `timeout 280` → **420**; crontab `timeout 300` → **600**
    （内层放宽了、外层还砍 = 照样静默失败）
  · **教训**: "监控"这条链路自己也要有超时余量与"失败也要出报告"的兜底; 硬编码超时会随数据增长过期。

**新增巡检项（owner: "做成巡检"）**: 业务机侧新脚本 `scripts/ops/monitor_check.py`（单行 JSON, 与
ops_check 同契约）→ inspect.py 渲染成「## 采集 / 养号巡检」一节, 覆盖今晚踩过的坑:
  · **采集量** 1h/24h 新评论（停 24h = 🔴）
  · **档案探针**: 现场按 `comment_id` 探一次档案 (成功/耗时) —— >10s 报 🟡（今晚实测会 ReadTimeout）
  · **养号台账效果**: 已发/带 id/存活/被删/未知/累计赞 + 最近复查时间; 未知过半 → 🟡（多半是取数失败）
  · **达人覆盖**: 每个养号社区能选出**自家**达人的数量 / 兜底数 / 都没有数（自家 0 → 🟡 该补语料）
  · **养号语料** top8（补采进度可见）

**首份新报告 (2026-09-23 23:16)**: 采集 1h +7,697 / 24h +2,180,715; 档案探针 ✅ 2.2s;
养号台账 已发 1 / 存活 1 / +1 赞; 达人覆盖 11 社区 → **自家 3** / 兜底 8 / 都没有 0。
报告同时暴露的真问题: 🔴 业务机自测 SEO home/robots/llms **HTTP 000**（外部实测均 200 → 疑为探针方式
过时/回环问题, 待确认）、🟡 sitemap.xml 只有 **10 条 URL**（曾含数百案例页 —— SEO 面的真问题）、
🟡 creem 端点 down、🟡 清理连续三次删除 >10 万行（取货帽/保留帽疑似错位）。

**守卫**: **1an**（ssh_safe / 超时余量 / 失败也发信 / monitor_check 五个巡检项 / inspect 渲染接线）。

### 3.29 /cases/ /tools/ /channels/ 是**主动退役**的：删文件 + 410 + 归档 + 部署 prune (2026-09-23)

**owner**: "\`/cases/<slug>/\` 页是主动去除的, 直接删了"。

**背景（先纠一处我自己的误报）**: 我在巡检里把"sitemap 只有 10 条 URL"当成疑点报上去 —— 那**不是**
回归: `pipeline/geo_site_generator.py` 第 27 行早就写明"**/cases/ · /tools/ · /channels/ 三块页面与
其 sitemap 条目默认不再生成**"。sitemap 10 条 = 首页/价格/条款/隐私/关于 + /blog/ + 4 篇文章, 是**设计值**。

**实测残留与处置**: 仓库里这三块**一个文件都没有**, 但业务机上 `site/tools/` 与 `site/channels/`
（各 1 个 index.html, mtime 09-19）**还在对外 200** —— 根因 = 部署 rsync **刻意不带 `--delete`**
（因为 content_publisher 直写服务器 blog/）, 代价就是**仓库删掉的页面永远留在服务器**。处置:
  · 归档 → `/opt/vibedollar/backup/removed_sections_<ts>.tar.gz`, 删目录;
  · nginx 加 `location ^~ /tools/ { return 410; }` 与 `/channels/`（与既有 `/cases/` 同口径:
    **410 Gone, 不是 404** —— 明确告诉搜索引擎"永久移除", 索引掉得更快）;
  · 部署链加一步 **Prune retired sections**（`deploy.yml`）: 对退役名单 `cases tools channels`
    先归档再删, 免得下次又靠人肉上服务器;
  · 站内引用检查: 无页面链到 /cases/, /tools//channels/ 各仅自引用, sitemap/llms.txt 都不含它们。
  · 线上验证: `/tools/` → **410**、`/channels/` → **410**、`/cases/x/` → 410、`/blog/` 与 `/` → 200。

**顺手修掉巡检的"假红"**: 业务机探自己公网域名要走 CF 回环, 实测间歇 `000`(超时), 而外部同时刻全是
200 —— 于是 `ops_check.py` 的 SEO 段现在**每个 URL 多探一次本机源站**(127.0.0.1 + Host, 外部结果再
重试 1 次), `inspect.py` 按源站定级: **外部失败 + 源站 200 → 🟡(多为 CF/回环抖动)**, 源站也失败才 🔴。

**守卫**: **1ao**（退役路径 prune 步骤 / 410 口径 / SEO 探针源站分级）。

### 3.30 「调度主心跳停摆」原来是**假红**：存活心跳必须与工作量解耦 (2026-09-24)

**owner**: "🔴 调度主心跳停摆 19min (v3-backend 宕/卡死) 问题调查了吗?"

**调查结论: v3-backend 一直活着, 是判据错。** 证据链:
  · `systemctl show v3-backend` → `ActiveState=active, NRestarts=0`, 进程自 22:47 起连跑 3h;
  · 进程状态 `Ssl / wchan=hrtimer_nanosleep / CPU 0.6%` → 正常在 sleep, 没卡死;
  · 同期 journal `v3-backend` **没有任何重启记录**, 但满是 `ArcticShift ReadTimeout`;
  · run_log 的 pull 间隔实测 **15/20/22/25 分钟** (23:0x–01:1x), 之后档案恢复 → 间隔回到 **1-2.6 分钟**。
  ⇒ 因为**只有 pull 一条心跳**, 而 pull 腿被上游拖慢 (archive 超时 + 重试退避) 时, 一轮 pull 本身
    就走 15-25 分钟 → 巡检连报 5 次"调度主心跳停摆 15/37/25/15/19min" (23:21/23:41/00:05/01:06/01:11)。
    这是 §1.1 家族里最讨厌的一类: **把"上游慢"报成"我们的服务死了"**, 会把人往错误方向带。

**修法（把两种故障分开）**:
  · `v3_scheduler` 起**独立守护线程** `_heartbeat_tick`, 每 60s 写一条 `tick` —— 与"这一轮在干什么"
    完全解耦 (主循环被上游拖住也不影响它);
  · `ops_check` 采集 `tick` (`_EXPECT["tick"]=300`);
  · `inspect` **两级判级**: `tick` 停 >5min → 🔴 **调度存活心跳停摆 (v3-backend 宕/卡死)**;
    `tick` 正常但 `pull` 停 >15min → 🟡 **取货腿慢** (附上一轮 pull 详情, 指向上游/档案);
    老进程 (没有 tick) 仍按旧口径 🔴 兼容。

**教训**: 心跳要回答的问题是"**进程还活着吗**", 就不能挂在"这一轮跑完了吗"上 —— 否则上游一慢,
监控就会替上游喊"我们宕机了"。

**守卫**: **1as**（守护线程 / tick 采集 / 两级判级）。

**守卫**: `tests/test_doc_contract_guards.py` **1ad.w–ab**（表 / 存稿函数 / `draft=` 契约 / 整屏工具 / 补鉴权 /
skill 文案）+ **1ae**（正文 / 复核 / 纪律口径 / tie-break / next 措辞 / skill 两份）+ **1af**（TTL 刷新 /
v2 树 provider / 丢弃无时间戳 / 有草稿在前 / 界面 force + 新鲜度文案 / skill 两份）+ **1ag**（复查腿 /
效果字段 / 6h 接线 / 界面状态徽章 / skill 两份）+ **1ah**（收链接 / 已发清单 / 三态分页 / 文案键）+
**1ai**（头部评论者口径 / 机器人过滤 / 徽章不可得的证据 / 工具在役 / skill 两份）+ **1ak**（范例富集:
选人看均赞 / 案例够长够多词 / 按人轮转 / 冷社区自适应 / 风格统计 / 进两份任务书）。

---

### 3.31 触达建议一次 25–44s：两条**缺失索引**扫同一张 8.3GB 表 + 确定性语料每次重算 (2026-09-24)

**owner**: "触达建议需要每次额外生成吗? 每次拉取都很慢?"

**实测**（`comment_store` = 11,236,390 行 / 8.3 GB）:
  · 一次 `advise()` = 一次 `vibe_outreach_advice` = **25–44 秒**；**同一线索连调两次一样慢**；
  · cProfile：耗时 100% 落在 `psycopg2 cursor.execute`，且只分布在两条 SQL 上：

| 查询 | 出自 | 实测量 | 为什么慢 |
|---|---|---|---|
| `WHERE parent_id IN (…) AND (body ILIKE …×15)` | `top_replies → _ask_counts / _ask_samples` | **12–13 s ×2** | **`parent_id` 无索引** → 8.3 GB Parallel Seq Scan |
| `SELECT author, sub, COUNT(*), SUM(score) … WHERE author IN (…)` | `style_corpus` 跨 sub 分布 | **11.8 s** | **`author` 无索引** → 同上 |

  · 关键: 两条都是**与请求内容无关**的固定成本 —— r/shaving 这种**一条候选都选不出来**的社区，
    一次建议照样 25 s（它只是"没有 picks"，扫描一秒没少）。
  ⇒ 所以"需要每次额外生成吗": **不需要**。语料对入参是**确定性**的（同 sub + 同参数 → 同结果），
    而写稿是"逐条线索取任务书"→ 同一 sub 一天被问几十次，每次都重算同一份。

**修法（两层，缺一不可）**:
  · ① **索引** —— `scripts/pg_add_comment_lookup_indexes.py`（一次性迁移）:
    `idx_comment_author_sub (author, lower(sub)) INCLUDE (score)` + `idx_comment_parent_id (parent_id)`；
    **`CREATE INDEX CONCURRENTLY`**（不阻塞采集写入）、先查 `pg_indexes` 幂等、INVALID 残留先 DROP 再建。
  · ② **缓存** —— `outreach_advice.style_corpus` 加**进程内 TTL 缓存**（入参为键 / 600 s / 至多 96 条）:
    命中即复用；回执**如实标注** `cached / age_sec / computed_at`（复用不隐藏）；`fresh=True` 绕过；
    **只缓存成功结果**（错误不粘住）。

**纪律（这次差点踩的坑）**: 大表索引**绝不放进每请求的 schema init 路径**。
2026-09-13 那次 `CREATE INDEX IF NOT EXISTS` 抢表锁 **4 小时**、所有新进程卡在 `init_tables`（见
`post_store.py` 的事故注释）—— 11M 行建索引要**几分钟**，放进 `_pg_ensure_schema` 等于重演：
所以走**一次性迁移脚本**，热路径一行不动。

**教训**: 用户说"慢"时，先问**是哪一条 SQL**，别先怪链路/上游。
41 s 里有 24 s 是一条 `ILIKE` 追问统计在扫 8.3 GB，另 12 s 是一条 author 分布查询 ——
两条都是**索引缺失**，加完索引后应回落到亚秒级。**"确定性结果 + 高频重复调用"必须缓存**，
并让回执能看出"这是复用的、多久前的"。

**守卫**: **1at**（缓存 / 分层 / 如实标注 / 错误不缓存 / 迁移脚本 CONCURRENTLY / 大表索引不进热路径）。

---

### 3.32 触达草稿"驴唇不对马嘴": 任务书**没说对方是谁** (2026-09-24)

**owner**: "现在触达草稿有点驴唇不对马嘴, 例如…别人推广产品, 你问这个产品有什么问题"。

**实录**（r/AppBusiness · Financial Freedom Planner）：作者在**招测试者**（贴了 Play 商店链接、
"I need testers who try and give feedback"、"I'd be happy to test your app in return"），
我们生成的草稿是 `What part of the planning flow felt unclear when you first tried it?`
—— **把做产品的人当成了用户**。

**根因不是文笔, 是任务书里没有"对方是谁"这一面**:
  · 任务书只有 `verdict`（能不能回）+ 社区规则 + 8 条硬约束 —— **没有"他要什么"**;
  · 12 句范例**清一色求助型形状**（问对方处境 / 给一条我们的经验）→ 模型模仿到的形状天然是"提问";
  · 而 `l3_check` 的 `value_first` **只要求含问号** → 任何问句都算"先帮到人", 包括上面那句废话。

**修法（四件, 全部确定性零模型）**:
  ① `lead_intent()` —— 线索意图分类（词面命中 + 优先级: 招测试/求反馈 · 求工具 · 求助 · 抱怨 ·
     分享 · 未知）, 命中词一并回传（**判据可核对**, 不做语义猜测）;
  ② 任务书新增【这条线索要什么】段 —— 他是谁 / 他想要什么 / ✅该这么写 / ⛔**别这么写**;
  ③ 范例**按意图给**（招测试型给同行视角的 6 句, 并标注"优先学这个形状"; 通用 12 句降级为"只在贴合时才用"）;
  ④ `intent_fit_check()` 进 `draft_check` —— 招测试/推广型线索里, "把作者当用户"的句式
     **直接判不通过**（owner 报的那句命中 `when you first tried`）。

**为什么 ④ 不塞进 `l3_check`**: 同一个句式在**求助型**线索里完全正确（对方就是用户）——
判据必须**依赖线索意图**, 所以它是 `intent_fit` 而不是通用 L3 规则（守卫里有逆测）。

**纪律**: "确定性分类 + 按类给口径 + 按类给范例" 是这类"模型答得对但答偏了"的通用解法 ——
只加一句禁令不够, 因为模型模仿的是**范例的形状**, 而不是禁令的字面。

**守卫**: **1au**（分类 / 失配句式 / 任务书段 / 本意图范例 / 回执 + 自检接线 / skill 两份）+
`test_g1_g8_guards.py::t_intent`（13 条, 含逆测: 求助型不判失配、无信号不硬猜）。

---

### 3.33 触达草稿「对比测试」: 拿线上 1017 条已存草稿校准三个误判 (2026-09-24)

**owner**: "选一些已经生成过草稿的, 来做对比测试"。

**样本**: `delivered_log` 里**已有草稿**的 **1017 条**（全量，不是抽样），同一批跑**改前 / 改后**两版代码。

| 指标 | 改前 | 改后 | 说明 |
|---|---|---|---|
| `intent_fit` 失配（把 maker 当 user） | 1 | 1 | 就是 owner 报的 **4300**；这类**罕见但真实** |
| `no_pitch` 判不过 | 18 | **2** | 18 条**逐条读下来全是误报** |
| `value_first` 判不过 | 85 | **9** | 85 条里绝大多数是**好草稿** |
| `no_markup`（新增判据） | — | 17 | 暴露「抄了任务书分节标记」的历史草稿 |
| `length` | 4 | 4 → 保存时剥标记后 **0** | 假失败：CJK 标签被计成词 |
| 意图 `unknown` | 395 | **342** | 补了「A vs B」「best … for」「which one」等 |
| 意图 `seeking_tool` / `seeking_advice` | 54 / 94 | **109 / 139** | 同上；`soliciting_feedback` 421→381 |

**量出来的三个误判（都在我们自己的判据里，不在模型侧）**:
  ① **`no_pitch` 是子串匹配** —— "y**our product**" 含 "our product"、"signup-to-paid rate" 含 "signup"、
     "how checkout handles…" 含 "checkout" ⇒ **问对方的产品/漏斗被判成"推销自家产品"**。
     修：只留无歧义短语 + 上下文敏感项改**词边界 + 第一人称所有格**。逆测：Check out our app… / We built a tool…DM me /
     Sign up for our beta 仍判不过。
  ② **`value_first` 只认问句 + 13 个词** —— 陈述式经验/建议（"Trimmer first on the flat-lying ones,
     then foil — saves me so many passes."）被判"没先帮到人"；而 owner 报的那句**因为有问号反而通过**
     ⇒ 这条判据**两个方向都不准**。修：加"具体性"信号（数字/英文数词/比较级/第二人称所有格+名词/
     **句中专名**/句首祈使建议动词）。踩过的坑：把专名并进 `re.I` 正则 → `[A-Z]` 变成任意字母 →
     **负向对照全部误判通过**；所以专名单独走大小写敏感判定。逆测：Nice app, good luck! / Looks great, well done. /
     Thanks for sharing. 仍判不过。
  ③ **分节标记被抄进草稿** —— 任务书「范例」段的 `# 帖下评论` 被当成草稿的一部分（17 条），发出去评论
     就带着这行字；还因为 CJK 逐字计词触发**假 `length` 失败**。修：`sanitize_draft()` 保存前
     **只剥行首标记**（正文一个字不动），回执给 `draft_sanitized{changed, stripped}`；新增
     `no_markup` 兜底；任务书里也写明"这些符号不要写进草稿"。

**意图优先级也跟着校准**: 拆成 **强招测试**（商店链接 / 要测试者 / "would you use" / 求 roast —— 一票定）
与**弱信号**（"我做了个 app"），弱信号排在**提问之后** —— 实测 4383「Where can I get genuine internal
feedback for my app?」是**在问方法**，旧顺序会给他"给一条第一印象"的错口径。

**留下的残余（如实记录）**: `value_first` 是**下限**不是质量判官（校准后仍有 9/1017 陈述句被判不过）；
4383 这类"求平台/求社区"会被 `seeking_tool` 先接走（口径不完美但不误导）。真正针对本次事故的判据是
`intent_fit`（只对招测试/推广型生效）。

**教训**: 判据上线后要用**真实存量数据回测**一遍 —— 这次 1017 条一跑，18/1017 与 85/1017 两处误报率立刻现形；
靠"读代码觉得没问题"发现不了。

**守卫**: **1av** + `test_g1_g8_guards.py::t_l3_calibration`（误报样本必须通过 / 真推销与纯表态必须不过）。

---

### 3.34 消息新鲜度: "10 分钟抢占新鲜创口" —— 数据源够快, 慢的是**排序** (2026-09-24)

**owner**: "互动最关键的是帖子发出后 10 分钟内, 能否抢占交互的新鲜创口, 而我们的帖池都是老贴, 是否有办法解决"。

**实测 (线上)**:

| 事实 | 数字 |
|---|---|
| 交付时帖子年龄 (近 7 天 894 条) | p10 69 h / **p50 335 h (14 天)** / p90 653 h; ≤10 分钟 **0 条**, ≤1 小时 0.4% |
| 数据源新鲜度 | 全站最新帖入库距今 **0.3 分钟**; 24h 内"发帖 10 分钟内"就被我们拿到的帖 **7,413 条** (≈300 条/小时) |
| 订阅内可用新鲜供给 | 188 个订阅 sub 里, 近 6h 命中活跃关键词 166 条 (27.7 条/小时), 其中 **发帖 10 分钟内到手 78 条 = 13 条/小时 ≈ 312 条/天** |
| 客户需求 | pro = 3000/月 ≈ **4 条/小时** ⇒ 供给是需求的 3 倍以上 |
| 延迟拆解 (n=1600) | 发帖→进池 p50 **115 h**、进池→交付 p50 **165 h** |

⇒ **不是拿不到新帖, 是新帖被排在队尾**:
  · 交付排序 = 每个 sub 内按 `id` 升序的轮转 (= FIFO), 而池子里绝大多数是**历史回填帖**
    (一次匹配把 30–90 天窗口全灌进来) ⇒ 新帖排在几千条老帖后面, 永远等不到;
  · 订阅管线本身 ~22.5 分钟一轮 (64 次/24h) ⇒ 新帖最坏 22 分钟才进池, 抢不到 10 分钟窗口。
  · 反证: 历史交付里确有帖龄 **0.4 h (24 分钟)** 的记录 (id 3644/3623/3645, SaaS/SaaSSales/startup)
    —— 链路能力一直在, 只是不是默认行为。

**修法 (2026-09-24 owner 批"同意。B 当然算啦")**:
  ① **交付排序加新鲜层** (`pipeline/lead_order.py`): 轮转号从"纯 `id` 序"改成
     **sub 内"新鲜优先 + id 稳定序"** —— `post_utc` (发帖时间) 落在窗口 (默认 2h) 的候选先占 rr=1..k,
     于是**下一批交付**就轮到它们。**跨 sub 公平不变** (每轮仍是每个 sub 各取一条 → 谁也不会饿死;
     `test_lead_order_fairness.py` 有逆测 F2/F3); 无 cutoff 时退化为旧 id 序 = 完全兼容。
  ② **新帖即时匹配腿** (`v3_scheduler.run_fresh_post_subs`): 每 60s 查一次"谁家订阅的 sub 里
     冒出了 ≤30 分钟的新帖", 命中就立刻跑该订阅的管线 (纯 PG, 均值 0.8s) → 发帖→进池 从 ~22 分钟压到 ≤1 分钟;
     同订阅 3 分钟冷却 + 单次最多 10 个订阅 (有界, 不抢常规轮的资源)。
  ③ **巡检盯两件事** (`monitor_check.py`): "池内新鲜候选数" + "24h 交付的实际帖龄 (中位/≤1h 条数)" ——
     只有前者多而后者老 = 新鲜层没生效, 报警。**B 的线索照常计配额** (owner 定)。
  ④ 老库补列 `lead_pool.post_utc` (先查 catalog 再 DDL —— 不给热路径加表锁); 入池时写发帖时间。

**已知边界 (如实记录)**:
  · 评论级线索 (近 7 天交付里 38/900 = 4.2%) 的 `post_utc` 暂缺 (入库路径拿不到帖时间) → 一律按"不新鲜"
    走 FIFO; 要覆盖需要 `match_comments` 带上帖时间 (单独一轮)。
  · 我们的产品**不代发** (agent 写稿 → 用户复制发出): 我们能控的是"线索到手 + 草稿就绪";
    要真正打 10 分钟窗口, 客户端还需要推送/通知 (未做, 待 owner 定)。

**巡检口径二次修正 (同日, 实测第一版是假红)**: 第一版写的是"池里新鲜候选多 + 交付都老 = 新鲜层没生效",
线上立刻报了一条 🟡。实测查下去**不成立**: 那 12 次交付全部发生在 **06:00–09:30**, 而池里那些新鲜候选
(楼主帖 13:41/14:33/14:49/15:17 入池) **是交付之后才有的** —— 交付那一刻该 sub 一条 ≤10 分钟的新帖都没有,
不是排序没生效, 是那时压根没新鲜货 (同样可见: 24h 交付 97 条里, **交付时同 sub 有 ≤10 分钟新帖的 = 0 次**)。
真判别式: **交付发生时**同 sub 有没有"已入池 (`created_at < d.ts`) 且发帖 ≤10 分钟
(`post_utc >= epoch(d.ts)-600`)"的未领行; 只有这个数 > 0 才报警。池里堆着新鲜候选却一直没人来领 =
**客户节奏**, 只作数据展示, 不报警 (诚实报警的前提是别喊狼来了 —— 喊多了这个 🟡 就没人看了)。
报告里三个数同时给: 未领新鲜候选 / 交付帖龄 / 交付时曾有新帖的次数。

**守卫**: **1aw** (含 1aw.h/i/j 的判别式与"不喊狼来了") + `test_lead_order_fairness.py::t_fresh_layer`
(F0–F9, 含逆测: 无 cutoff 保持旧序 / 新鲜层不破坏跨 sub 公平 / 新鲜帖领完后回落 FIFO)。


---

### 3.35 养号 = **一条订阅**（归一化深度 1，2026-09-24）

**owner**: "养号不应该放在订阅的产品中, 而应该是左侧栏 —— 并列为一个独立的订阅产品, 所有用户都可以开启…
我认为订阅本身的逻辑完全可以承担养号的责任, 应该把养号真正的和订阅功能归一化, 将养号作为一个订阅"。

**为什么这个方向对**（不是"再加个入口"）: 养号一直缺的**不是独立入口, 是订阅这层状态机** ——
没有开关（关不掉）、没有清单（社区散在代码常量里）、没有配额账本、进不了左侧栏（侧栏只渲染
`product_subs` 行）。实测代价: 账号订阅数分布里 **19/34（56%）订阅数为 0**，这些账号
**根本进不去养号**（工作台要由 `openWorkbench(sid)` 打开）；而服务端养号**本来就是账号级**的
（`vibe_warmup_*` 全按社区 `sub` 取参、社区清单独立于需求池 §3.21、前端面板引用
`curSub/subId` 的行数 = **0**）。

**owner 四条口径（照做）**: ① 包含在**所有付费档**（免费档也能开）；② **占用 leads 配额**；
③ **5 条/天 节奏不变**；④ **默认开**。

**归一化后它长这样**:

| 订阅里的概念 | 触达订阅 | 养号订阅 |
|---|---|---|
| `product_subs` 行 | 一条需求追踪 | 一个账号的养号计划（`track_type='warmup'`） |
| `status` | active/paused/cancelled | 同 —— **这就是以前没有的"关掉养号"** |
| `product_sub_list` | 追踪的社区 | **养号社区清单**（`WARMUP_SEED` 的 comment 社区，物化入库） |
| `product_keywords` | 需求词表 | **不需要**（选帖靠低移除率 + 有流量 + 6h 甜点窗） |
| 配额 | `vibe_leads` 领一条 = 1 | `vibe_warmup_log` **发一条 = 1**（同一本 `usage_log.leads_used`） |
| 任务书 / 交稿 | `vibe_outreach_advice` / `draft=` | `vibe_warmup_prompt` / `warmup_draft`（形状同、规矩相反） |

**配额单位为什么选"发出的评论"而不是"取的帖"**: ① 与 5 条/天 **同一量纲**，不打架；
② 只有真发出去才花配额，诚实（取帖不花，因为客户可能一条都不发）。

**落地（深度 1，本次）**: `pipeline/warmup_sub.py`（ensure 默认开 / materialize 清单 /
active 状态判定 / today 进度 / charge 记账）→ 接到 `vibe_list_subs`（保证默认开 + 下发
`track_type`）、`vibe_warmup_subs`（回订阅状态+今日进度）、`vibe_warmup_threads`
（**暂停后不再发帖单**）、`vibe_warmup_log`（记账即计配额 + 超 5 条给纪律提示）；
复查腿 `recheck_logged` 尊重订阅状态（关了不复查，不白烧档案请求）；app 侧工作台按
`track_type` 只显示养号面板 + 侧栏显示「今日 x/5」+ 界面写清配额口径（zh/en）。

**还没做（深度 2，owner 已批"先 1 后 2"）**: 养号帖也由 `run_product_pipeline` 产出、
进 `lead_pool`、由 `vibe_leads` **统一领取** —— 那时才真正共用轮转公平与**新鲜层**
（刚发的帖最容易拿赞，正是攒 karma 的甜点），`vibe_leads` 对 warmup 行走不同回执形状。

**守卫**: **1ax** + `test_g1_g8_guards.py::t_warmup_as_subscription`（纯函数位: 清单来源 /
配额单位 / 不含高风险社区 / 档位口径）。

---

### 3.36 养号归一化**深度 2**: 养号帖进 lead_pool, 与需求共用领取/轮转/新鲜层 (2026-09-24)

owner 批"同意建议" = 先 1 后 2。深度 1（§3.35）已把**订阅外壳**立起来（`track_type='warmup'`
+ 社区清单 + 状态机 + 配额账本）；深度 2 把**产出与领取**也并进来。

**改了什么**:
  · `lead_pool.track_type`（默认 'outreach'）—— 候选属于哪条腿;
  · 新增 `pipeline/warmup_match.py`: 养号**不看关键词** —— 社区清单 → **最近 3 天 + 有流量**的帖
    → 入池（`track_type='warmup'`）; 已存草稿/已记账的帖不再入池, 单轮上限 20;
  · `run_product_pipeline` 按 `track_type` **分流**: 养号订阅走养号匹配（不需要词表、
    也不需要 `product_id`）—— 否则它会卡在 `no_keywords` 闸门上"永远不产出";
  · `vibe_leads`: 回执每条带 `track_type/warmup`（养号没有 verdict/评分, 下一步是
    `vibe_warmup_prompt`）; **领取不计费**（计费留在 `vibe_warmup_log`: 1 条发出的评论
    = 1 `leads_used`, 避免双重计费）; 养号帖**不进**「已领取未判定」闸门（它没有判定这回事）;
  · `run_fresh_post_subs`: 新帖即时匹配腿也覆盖养号订阅（`product_id=0`, 靠 track_type 识别）
    —— 刚发的帖最容易拿到赞, 这正是"新鲜层"对养号的价值。

**为什么值得做（不只是"整理结构"）**: 养号从此吃到三样东西 —— ① 领取的**轮转公平**（不会某个社区霸屏）;
② **新鲜层**（发帖 ≤2 小时的帖优先, 攒 karma 的甜点）; ③ **同一本配额账**（客户在一个地方看到全部用量）。

**同日自伤事故（记在这里, 因为它正是这次改动暴露的）**: 做 §3.34 新鲜层时, 我在
`lead_order.RETURNING_COLUMNS` 末尾多加了一列 `post_utc`（只想调试用）, 而
`vibe_leads` 的解包元数是**写死的 14** → **线上每次领取都 ValueError, 客户拉不到线索约 1 小时**
（证据: `usage_log` 里 `vibe_leads` 的最后一条停在部署前, 而 cron 每 30 分钟一次）。
修法: 去掉那一列（新鲜度本来就编码在 `rr` 里）+ 补**真正的守卫**：
`test_lead_order_fairness.py::t_returning_contract` 静态比对"RETURNING 列数 == vibe_leads 解包元数"
（并正确处理括号内逗号, 否则 `COALESCE(a,b)` 会被数成两列）。
教训: 我当时的守卫断言的是"源串里有 post_utc"（= 我写错的那版）—— **守卫必须断言跨文件契约成立, 而不是断言我自己的写法**。

**同日修正（owner 实测"产品订阅中的 Warm-up tab 还残留着"）**: 归一化只做了"养号订阅只显示养号面板",
  忘了反方向 —— **产品订阅里那个「养号」tab 还在**。修法: `WB_TABS_PRODUCT` = 产品订阅的可见 tab
  去掉 `warmup`（养号入口只剩左侧栏那条订阅, **一个功能一个入口**）; 侧栏养号条目按界面语言显示名字
  （`wu.subProduct`）而不是服务端的英文名。守卫 1ax.h/i。

**触达侧同款效果仪表盘（同日, owner: "触达侧同款效果仪表盘"）**: 触达原来只有**一行 chip**
（已发/存活/被删/有人回/回复率），看不出"**哪条真的有人回、哪个社区值**"。照养号那张卡补齐三样（`metrics._outreach_stats`）:
① 累计赞/均赞（`outreach_score`）; ② 分社区（赞/条/有人回）; ③ **最好的几条**（带永久链接，点开即看）。
"最好的几条"只取**真发出去且拿到赞**的行（`outreach_comment_id<>''` 且 `outreach_score>0`）——
声明/待确认不算（§3.14 的同一口径）。界面：相关线索面板的 `bar` 上挂一张效果卡（空列表/筛选空/有列表
三条路径共用一处插入），与养号那张同款；数据全部来自监控腿写回的事实，**零外部请求**。守卫 1bf。

**Reddit account 改成侧栏栏目 + 主区面板（同日, owner: "将 Reddit account 作为一个左侧栏同等级的栏目, 而非弹窗吧"）**:
原来它是侧栏一个按钮 → 弹对话框（`#dlgWrap`），对话框里还塞着"看养号清单"按钮（归一化前的形态）。
现在: 那条用 `.subnav-item` 样式（与订阅同级）+ `.on` 选中态 → 点击把内容画在**主区**
`#account-pane`（用户名/ karma / 账号年龄 + 保存 + 说明 + 指到养号订阅）; 打开订阅时恢复 tab 栏并收起账号面板;
旧对话框实现**已删**（不留第二条入口）。数据仍是一次性全局配置（`vibe_outreach_profile`）。
守卫 1be; 同时改掉一条过期守卫（1aa.k 原来断言"对话框里有养号清单入口" —— 那是归一化前的设计）。

**养号效果进订阅侧仪表盘（同日, owner: "让养号值不值一眼可见"）**: 只看"发了几条"看不出值不值 ——
养号唯一的产出是**评论活着 + 拿到赞(≈karma)**。所以订阅摘要加 `with_effect`: 侧栏那条养号订阅显示
「今日 x/5 · **+k 赞**」, 面板顶部给**效果卡**（已发 / 存活率 / 累计赞 / 有人回 + 分社区(赞/条) +
**最好的几条**(带永久链接, 点开即看)）。数据全部来自既有的 6 小时复查台账, **零外部请求**;
`effect_stats.best` 顺带补上 `post_id + permalink`（原来只有 comment_id, 界面点不开）。守卫 1bd。

**暂停/恢复（owner 选 A, 同日落地）**: 养号既然是一条订阅, 就要能"开-关-**回来**"。加 `vibe_warmup_status(enabled)`
（工具数 51 → 52）: `false` → `paused`（不发帖单、不复查；**已发出的评论仍在监控名单**）,
`true` → `active`; 幂等; 缺订阅按"默认开"先建。与 `vibe_unsubscribe`（`cancelled`）**不是一回事**
（暂停可恢复, 取消不可）。app 养号页右上角有「暂停养号 / 恢复养号」按钮, 暂停时面板画暂停态 + 恢复入口
（服务端 `vibe_warmup_threads` 回 `paused: true` + note）。守卫 1bc。

**收尾（同日）**:
  · **养号池行回写 delivered**（`warmup_sub.mark_lead_delivered`）—— 领取把行标 'sent' 是对的,
    但"领了"≠"发了": `vibe_warmup_log` 才是终点, 记账时把该行推到 `delivered`
    （只动本订阅、只在未终态时推 = 幂等; 回执带 `pool_marked`）。不回写的话池子里会长期堆
    'sent' 的养号行, 看不出哪些真发了, 阶段语义也和需求侧不一致;
  · **线上那份 skill 包副本纳入 §13 漂移比对** —— 业务机 `/opt/vibedollar/publish/vibedollar-skill/SKILL*.md`
    是客户侧 skill 的一份副本, 实测**腐了两天无人报警**（`publish/` 既不在 ENTRIES 也不在反向范围）。
    现纳入 `check_systemd_scripts` 的 md5 清单（69 条）, 每小时比对; 更新时一并
    `deploy_python.py publish/vibedollar-skill/SKILL.md …` 即可（默认映射正好落到那个路径）。

**守卫**: **1ay**（a–h）+ `t_returning_contract`（R1–R3）+ **1az**（skill 两份的 agent 侧契约）+
**1ba**（回写 + skill 包纳入漂移比对）+ **1bb**（任务书语言 + 范例去链接, §3.37）。

**agent 侧契约（必须跟着改, 否则客户 agent 会拿养号行去评分/写触达稿）**: skill 两份（zh/en）都写明 ——
① 养号行带 `track_type='warmup'` + `warmup: true`; ② **不评分**（不进未判定闸门）、
**不写触达草稿**, 直接 `vibe_warmup_prompt`; ③ 配额口径 = **发出 1 条评论 = 1 条 lead**
（领取不计费）; ④ 5 条/天; ⑤ 养号是订阅、可暂停/取消。守卫 **1az** 逐条盯着这五句。

---

### 3.37 养号任务书按**目标语言整份出** + 范例**去链接** (2026-09-24)

owner 贴回两条生成结果: 有的评论是中文、有的是英文（"llm 生成的评论也很大概率是中文的……也有时是英文"）。
根因不是模型不稳定, 是**任务书整份中文**、输出要求只写"只回一条评论正文" —— 模型按**指令语言**写。
同一份任务书还暴露第二个洞: **风格范例里混着 preview.redd.it 链接**, 而硬约束那条写着"绝对禁止链接"
—— 我们给模型看的示例违反自己的约束（模型照抄示例, "示例即规范"）。

修法（`pipeline/warmup.py`）:
  · **语言由目标决定, 不由我们决定**: `target_lang(sub, post)` → 英文社区出**全英文**任务书
    （含 `WARMUP_PROMPT_RULES_EN`, 首条即 "Write the comment in ENGLISH"）; 中文社区出中文;
  · **`check_draft(draft, title, lang)` 加语言判据**: 目标是英文而草稿里出现 CJK（`_is_cjk_text`）→ 判不过
    （判据落在"可检验"的一侧, 不靠人肉抽查）;
  · **`clean_example()` 给范例去链接**: 除出去重/截断外, 把 `_EXAMPLE_URL_RE` 命中的 URL 整段删掉; 短于 40 字
    的范例直接丢弃（残句比没有更糟）。风格/参考/`top_replies` 三条路径都过它。

教训: **提示词里的示例就是规范的一部分** —— 示例与硬约束冲突时, 模型选示例。改约束必须同时扫示例。守卫 **1bb**。

---

### 3.38 可观测 karma 监控: **两条曲线, 一个下界** (2026-09-24)

owner 问"能监控账号的 karma 值变化吗"。先做**三条路的实测**, 结论记在 `pipeline/karma_obs.py` 模块注释里
（免得下次再问一遍）:

| 路 | 实测结果 | 能用吗 |
|---|---|---|
| Reddit `about.json` | 对本机 **403**（要 OAuth 应用凭证） | ❌ owner 明确"3 就不做了" |
| 档案 `users/search?author=X` | 有 `comment_karma`/`post_karma`, 但 `comment_stats_updated_at` 对**所有**用户（含 spez）都是 **2025-03-25**（548 天前的冻结快照）, 且 4 个活跃作者里 1 个查无此人 | ❌ 数字不会动 = 既误报又漏报 |
| **我们自己评论的赞数**（养号 6h 复查 + 触达 T+24h/72h/7d 写回） | **持续刷新** | ✅ 账号 karma 增长的**下界** |

所以监控的是第三路, 叫「**我们观测到的赞**」。数据落 `account_karma_log`, 用 `source` 区分两条曲线:

  · `source='self'` —— 用户**自报总分**（每次保存账号资料记一笔; 靠用户更新）;
  · `source='observed'` —— 我们观测到的赞（养号 + 触达评论 score 之和; **每日腿自动记**:
    `v3_scheduler.run_daily` 的 karma 快照腿 + `karma_obs.daily_snapshot_all`, 只挑**有证据行**的账号;
    幂等 —— 同一天同值不重复写, 趋势看的是变化）。

**口径纪律（界面必须遵守）**: 两个数**不是一回事** —— 总分包含账号全部历史活动, 我们只算"我们派出去过、
且还活着"的评论; 观测值永远是增长的**下界**。账户页 Karma 趋势卡因此**分三列**: 自报总分（+ 窗口增量）/
观测到的赞（+ 窗口增量）/ 当前在榜（养号 x + 触达 y）, 下面一行 90 天观测 sparkline, 再一行写明口径差异。
**不许把观测值当总分报**（诚实标注 > 报个好看的数）。`vibe_account_ramp` 的 30 天爬坡表只取自报行
（`COALESCE(source,'self')='self'`）, 否则会被观测快照混进来。

**聚合列必须显式 `AS` 别名**: PG 把 `COALESCE(SUM(..),0)` 命名为 `coalesce`、`SUM(CASE..)` 命名为 `sum`
—— 靠这种隐式名字读值, 换一条 SQL 就静默变 0（"读数是 0" 与 "没读到" 分不出来）。同理**求和也要按证据行过滤**
（只写 `SUM(score)` 会把声明/待确认那些行的分数算进来, 与条数口径不一致 → 界面上的均值是错的）。

窗口在 **Python 里**算（`ts` 是 'YYYY-MM-DD HH:MM:SS' 文本, 字典序即时间序）而不是用 PG `interval` 语法 ——
这样 sqlite 夹具能跑真逻辑, 而"两条曲线会不会串"这种性质**只有真跑一遍才靠得住**（守卫 1bg.d–j 就是这么验的）。

**运维面**: patrol 盯「快照是否在动」（`monitor_check.py` 的 `karma_obs` 块: 有评论证据的账号数 / 近 24h 快照数 /
最后时间戳）—— 腿静默失败时曲线照样是平的, 必须有人喊; `inspect.py` 报告里有一行同级可见。守卫 **1bg**。

---


### 3.39 被删熔断的**漏判**: 档案把作者一起抹了就数不到 (2026-09-24)

owner 问"Desperate_Suit_7624 这个号没被禁吧"，查下来发现熔断在最该拦的场景是**瞎的**。

**现象**: 该账号 7 天内 2 条触达被移除，`outreach_pause` 却是 `removed_7d=0, paused=false`。
根因: 评论被移除后，档案返回的 `author` 是 `[deleted]`（实测这两行就是 body=`[removed]` +
author=`[deleted]`），而旧代码把**档案返回的作者原样**写进 `outreach_author`；
熔断/冷号节流都按这一列计数 ⇒ 存 `[deleted]` 就等于把这批**全漏掉**。
（两条路径: `retry_claims` 认领重查、`confirm_by_link` 贴链接核对 —— 发现路径本来就传查询名，所以没漏。）

**修法**（归属可确定，所以不用猜）:
  · `author_for_store(queried, returned)` —— 只有档案**没给出可用作者**
    （`''`/`[deleted]`/`[removed]`）时才回填**我们查询的那个用户名**，真作者照实存；
  · 新增 `delivered_log.outreach_author_src`（`'author'` / `'query'`）—— 「档案当时有没有给出作者」
    这个事实要留下来（回填只解决**计数归属**，不代表谁删的）；
  · 发现路径把原始 `author` 一路带进写库（`match_comments` 加 `raw_author`）；
  · 熔断回执多一个 `removed_scrubbed`（其中档案把作者也抹掉的条数），界面横幅在暂停时加一句
    「其中 N 条档案里作者已被抹掉（[deleted]）」；
  · **窗口在 Python 里算**（`PAUSE_WINDOW_DAYS`）而不是 PG `interval`: sqlite 夹具因此能跑**真逻辑**
    （守卫 1z.u 就是拿夹具真跑出"数得到 2 条 + 触发暂停"，修前这里是 `paused=false`）；
  · 存量脏行用 `scripts/fix_scrubbed_author_attribution.py` 回填（**默认只预演**；`--apply` 才写）。

**为什么回填是安全的**: 发现/认领路径只按**当前用户名**取数（`fetch_author_comments(username)`），
所以作者缺失行的归属是确定的。唯一风险是"7 天内换过用户名"的账号被旧号的移除牵连 ——
方向偏保守（多停一次 48h 比漏掉一次封号前兆便宜），且预演会先把影响面列清楚。

**⚠️ 更正（同日，owner 一手观察推翻我自己的推断）**: 我原先把「档案里 `author=[deleted]`」读成
"平台/站方动的手"，并据此在界面文案里写「版主删帖不会抹作者」。**错了** —— owner 在那个 Reddit
账号里看到的是**版主手动删除**（他的原话:「这两个评论其实没有任何意义，我在发的时候就意识到了」）。
两个无效推理必须记牢:
  · 公开 API **不填** `banned_by` / `banned_at_utc` / `mod_reason_title` / `mod_reports` ——
    所以"这些字段为空"**不构成**"不是版主删的"的证据（拿它当证据就是我这次的错）;
  · 档案（Arctic Shift）对被移除的评论会**连作者一起抹成 `[deleted]`** —— 所以 `author=[deleted]`
    只等价于"这条被移除了"，**与谁删的无关**。
结论: 这条数据路径能回答"有没有被移除"（这正是熔断需要的），**不能回答"谁移除的"**。
界面/回执一律只说"被移除 + 档案抹了作者"，不再出现"站方/平台"字样（守卫 1z.x 盯着它别再回来）。

**顺带确认的事实**（回答 owner 的问题）: 该账号**没被封** —— 档案按作者搜能取到 4 条评论
（最新一条是当天 12:29），我们养号那条复查 6 次全 `alive`；被删的 2 条是**版主**删的
（内容没信息量 —— owner 自己发的时候就意识到了），配上"7 天新号 + karma 1 + 1551 条 leads 用量"，该降速。
另: 直连 Reddit 的 `about.json`/`/user/X/` 从我们两个观测点都测不出结论
（`spez` 与不存在的随机号**同样 403、同一份 190240 字节拦截页** —— 对照组证明这条路径无效），
而档案 `users/search` 里查不到他是因为那份索引**冻结在 2025-03**，7 天新号本就不可能在里面，**不能当封号证据**。

**产品侧的教训（比熔断本身更值钱）**: 这两条被删的原因是**内容没有信息量**（owner: "没有任何意义"），
不是带了推广。现有 L3 判据盯的是 value_first / no_pitch / no_markup / intent_fit ——
「说了等于没说」是**另一种失败模式**，得单独进判据（这两条正好是现成的负样本）。

---

### 3.40 回复的**动作**必须匹配发帖人想要什么 (2026-09-24)

owner 定调: 「当人们发帖的时候, 发帖人希望得到什么 —— **不同类型的帖子, 发帖人希望得到的东西是不同的**」。
并指出两条被版主删掉的草稿**不是**"信息增量"问题, 而是驴唇不对马嘴:

| 帖子 | 我们写的 | 为什么会被删 |
|---|---|---|
| r/SideProject「I built Epidex, a TV/movie/anime tracker for Android with no account and no login」 | Local-only is the right call. **How are you handling multi-device users who still want sync?** | 后半句是**质疑产品设计** —— owner:「这种对产品质疑的, 谁不会把它删除」 |
| r/buildinpublic「I'm 17 and have been building a free financial literacy platform for kids」 | Curious how the two age tiers differ — **what changed most for the 13-17 group?** | 把**次要分类**当讨论重点, 没碰核心价值 —— owner:「一个分类方法被当成重点来讨论而非对于其核心价值」 |

**实测对照**（近 45 天, 商业/独立开发社区 26 条高赞顶层回复 + 那两个帖子的**全部**回复）:
  · 高赞回复几乎全是**陈述句**: 给一个判断 / 讲一段自己的经历 / 点破一个前提。均赞最高的几个号
    （CheapRentalCar 均 31.6、AirFrierMachine 均 19.0、HustlinInTheHall 均 15.2）共同点不是"问得好",
    是**每条都在给判断或经历**;
  · 我们已存的 **1017 条草稿: 76% 以问号结尾**（开头两词最高频 `Curious how` 208 条），
    第一人称经验 **0%**;
  · 那两个帖子里**活下来的唯一一条**（u/Sea-Location-2456）: 先肯定他做对的取舍（local-first / 隐私是痛点）,
    再顺着他当时的处境给下一步（Play 测试要求）—— 一句质疑都没有;
  · 情绪/幽默**也可以高赞**（344 赞:「It's for people who want to dramatically close their phones
    after an heated argument」）—— 所以不是"必须有信息增量"。

**落地**:
  · `poster_intent(lead)`: 帖子类型 → **他想要什么** + 该做的动作 / 别做的动作
    （五类: 发布/成果 · 求助/提问 · 吐槽/情绪 · 里程碑/自嘲 · 观点/争论; 词面命中, 回传命中词）;
  · `move_fit_check(text, code)`: 动作适配自检（质疑产品设计 / 只有提问 / 说教 / 没祝贺 / 骑墙 五类句式）
    —— 作为 `draft_check` 的第 10 条, **失配直接判不通过**;
  · 任务书新增「**他发这条想要什么**」段: 他想要什么 + ✅该做的动作 + ⛔别做的动作 +
    「**陈述句为主, 一条回复最多一个问号**」+ **两条被删草稿作为真实反例**（别再重复）;
  · 回执新增 `poster_intent`（与 `lead_intent` 并列: 一个是"他是谁", 一个是"他此刻想要什么"）。

**纪律**: 四种动作（给答案 / 给经历 / 给肯定 / 给情绪）都可以, 唯独不该是"考问作者"。
判据只判**结构性失配**, 不判文笔、不判观点对错。

**回测**（`scripts/backtest_intent_moves.py`, 只读）: 对已存草稿逐条跑同一套判据, 量出帖子类型分布 /
动作分布 / 失配率与失配原因 top10 —— 数字见提交说明（修复前后对照）。

守卫 **1bh**（含真逻辑: 两条被删草稿必须判不过、五种意图的高赞形状必须放行）。

---

### 3.41 旧草稿全部作废 + 范例池重写 (2026-09-24)

owner 三条指令: ① 「旧的草稿都应该重新写过, 留着基本没有什么价值」 ② 补分类覆盖 ③ 做"判断质量"。

**① 作废 (可逆)**: `scripts/purge_stale_drafts.py` 先把**现有 1017 条草稿原样归档**到
`outreach_draft_archive`（含 api_key / sub_id / post_id / 帖子意图 / 动作判定 / 归档时间 / 原因），
再清空 `delivered_log.outreach_draft` —— 之后 agent 取任务书就是"还没写稿", 用新任务书重写。
**不动计费**（草稿从来不是计费物, 计的是 leads）。

实测这批旧稿的画像（全量 1017, 同一套判据）:
  · **动作失配 620 条 = 61%**（最近 300 条是 43% —— 越早的越差）;
  · 帖子类型: **发布 550 (54%)** / unknown 175 / 里程碑 121 / 求助 86 / 情绪 64 / 观点 21;
  · 样例（全部问句收尾, 且都发在发布帖下）: "Which part was hardest for your testers…" /
    "Congrats on shipping. What's the first workflow early users keep coming back to?" /
    "Curious how the AI coach handles a 2am craving — scripted or freeform?";
  · 归档表同时就是"动作失配"的**负样本集**（复盘用）, 也能一句 UPDATE 回滚。

**② 范例池重写（"范例就是规范"）**: 实测**通用 12 句里 11 句以问号结尾**、招测试型 6 句全问号 ——
任务书一边写"陈述句为主", 一边给清一色问句范例, 模型学的是范例。现在:
  · 通用 12 句与招测试型 6 句**全部改成陈述句**（先给判断/经验, 至多一问）;
  · 新增 `POSTER_DRAFTS`: **按帖子意图给范例**（发布→肯定取舍+下一步; 求助→最短答案;
    情绪→共鸣; 里程碑→祝贺; 观点→表态）, 任务书里**最优先**展示这一组;
  · 守卫 **1bh.l** 逐条断言: **31 句范例**必须过 `l3_check` + **它自己那条意图的** `move_fit_check`
    + ≤18 词 + **不许问句收尾** —— 范例自己过不了判据就不许当范例。
  · 新增 6 个 `why_code`（affirm_tradeoff / next_step / answer_direct / relate_same /
    cheer_specific / stance_clear）+ 界面文案（zh/en）。

**③ 分类覆盖**（owner 认可 "是的"）: 补了三处词面 —— "Anyone else…?" / "Am I the only one…?"
判**情绪（找同类）**而不是求助（实测那条 177 赞的回复就是一句共鸣）; "Where should I start…" /
"What would you do…" 判求助; "is X dead/over…" / "do you actually…" 判观点。
unknown 占比从 91/300 降下来（见回测）。

**④ 具体度判据**（owner 认可 "是的", 只提醒不否决）: `specificity_check(text, lead)` ——
看这条回复里有没有**可核对的东西**: 数字 / 因果条件 / 自己的经验 / 比较 / **区分反驳**
（"Building an app is not the same as maintaining it." 176 赞）/ 借用了**帖子里的细节**（长词重合）。
接进 `draft_check` 第 11 条, **只加提醒不改 pass** —— 高赞里也有纯情绪句
（"i've been in a slump for 3 weeks" 177 赞）, 硬否决会误杀情绪类。任务书同步加一句
"至少给一个可核对的东西 —— 正确但空的话没人接"。

守卫 **1bh**（a–p）: 意图判定 / 动作判据 / 任务书两段 / 真实反例 / 范例自洽 31 句 / 具体度校准 /
分类覆盖。回测脚本 `scripts/backtest_intent_moves.py`, 作废脚本 `scripts/purge_stale_drafts.py`。

---

### 3.42 巡检 🔴「ops_check 超时」= 小数据时代的全表聚合长大了 (2026-09-24 晚)

**症状**: 巡检报告 🔴「业务机检查失败 (ops_check 超时 (>240s), 耗时 240.3s)」—— 整段数据缺失,
只剩备份提示。与上午那次(§3.34 后我自己的 332 分钟孤儿事务)不同, 这次是**结构性**的。

**根因**: ops_check 里"库存 / 水位 / 命中 / 评论时间基准"那一段写于 comment_store **还是 10 万级**
的时候 (代码注释里就写着"10 万级 → 全表聚合可接受"、**"50 万级全表 COUNT() FILTER, 巡检 SSH 预算
90s 内可接受"**), 而实测已经是 **1,265 万行 / 8.3 GB**。逐条计时 (19:11, load 4.2 / 2 核):

| 查询 | 耗时 |
|---|---|
| `COUNT(*) FROM comment_store` | 13.2 s |
| `COUNT(DISTINCT lower(sub))` | 32.3 s |
| `MAX(fetched_at) FROM comment_store` | 14.2 s |
| `COUNT(*) WHERE fetched_at >= h24` | 1.3 s |
| `COUNT(*) WHERE COALESCE(matched_at,'') <> ''` | 16.5 s |
| `COUNT(*) FILTER (created_utc=0), COUNT(*)` | 26.2 s |
| `COUNT(*) FROM post_store` | 33.1 s |
| `MAX(fetched_at) FROM post_store` | 32.0 s |
| **这一段合计** | **168.9 s** |

加上其它阶段 ⇒ 越过 240 s ⇒ 报告整段变红。

**修法**:
  · **三条索引**（`scripts/pg_add_comment_lookup_indexes.py` 新增, CONCURRENTLY 不阻塞写入, 已建好,
    用时 46.8 / 46.0 / 33.4 s）: `comment_store(fetched_at DESC)`、`post_store(fetched_at DESC)`、
    `comment_store(matched_at)` → 水位 `MAX` **14.2s → 0.9ms / 32.0s → 0.3ms**, 命中计数 **16.5s → 0.9s**;
  · **大表计数改估算 + 抽样（都显式标注）**: post_store 计数用 `pg_class.reltuples`（33.1s → 0，
    回执标 `post_store_est`，报告写 "≈ (reltuples 估算)"）; `created_utc=0` 占比改 **1% 抽样**
    （26.2s → <1s，回执标 `comment_created_zero_sampled`，报告写 "[1% 抽样]"）;
  · **不换口径**: `comment_subs` 保持精确的 `COUNT(DISTINCT lower(sub))` (32.3s)。
    我先试过用 pg_stats 的 n_distinct 估算, 但它给的是**大小写敏感**口径 (12,736 vs 精确 35,494) ——
    **换口径比慢更糟**, 而且索引建好后预算已经够;
  · 巡检（monitor_check）把这三条新索引也纳入每小时核对: 掉一条 → 🟡 + 给修复命令
    （它们被删 = 巡检自己先炸, 必须自盯自）。

**结果**（业务机实测）: ops_check **>240 s (超时) → 110.35 s**（其中还包含两个保留的精确聚合
13.2 + 32.3 s）⇒ 2.2× 余量; 报告恢复完整渲染, 估算/抽样口径在报告里一眼可见。

**教训**: ① "写于小数据时代的全表聚合"会随数据长大**静默吃掉预算**, 直到某天整段报警 ——
把"表多大 / 单查询多久"写进注释, 定期复测; ② 改用估算/抽样时**必须显式标注**
（估算冒充精确值比不报更糟）; ③ 口径不能为了性能偷偷改（大小写敏感 vs 不敏感就是两个数）。

---

**§3.44 收尾（2026-09-24 夜，owner: 一个客户就把服务压垮那还搞个屁 → 少往返/小体积）**

一晚上的实测结论（钉住，别再重新猜）:

| 口径 | 数字 |
|---|---|
| 服务端真耗时（`vibe_perf`） | 读 p50 **90 ms** / advice p50 200 ms / `vibe_delivered` 34 ms |
| 回环（业务机 127.0.0.1:8769） | 0.10 s |
| 公网（新加坡侧，CF + cloudflared 隧道） | 0.19 s |
| **用户侧（中国）单次调用** | **~1.5 s（p95 3.07 s）**，且偶发 **TLS 握手超时** |

⇒ **慢的 95% 在跨境链路的每一次往返**，服务端与隧道都不是瓶颈（重工具 3 路并发无退化）。

因此今晚只做两件事 **少往返 / 小体积**，共 6 刀（每次都用数字验收）:

| 改法 | 效果 |
|---|---|
| `vibe_perf` 打点（p50/p95 + `mcp_call_log`）+ 重工具准入（全局 ≤4 / 单 key ≤2，轻读不设限） | 服务端不再盲；一个客户吃不满线程池 |
| 首屏聚合读 `vibe_app_bootstrap` | 首屏 **2 次往返 → 1 次**，29 → **13.3 KB** |
| 只读批量读 `vibe_bundle`（硬白名单；能给 key 归位；能写工具丢写参数并如实回 `stripped`） | 一次往返跑 ≤6 个只读工具 |
| `vibe_delivered` 带 `include_body:false` | 单次 **119.2 KB → 零头** |
| relevant tab 逐条建议 → 一次 bundle | 往返 **N → N/6** |
| 建议瘦身 `include_prompt:false`（默认 True，agent 契约不变） | 6 条 **165.5 → 91.5 KB** |

**遗留给下一步（按序，均已定位）**:
  1. **仍偏大**（单条 advice 15.3 KB 原始体，其中 progress 2.0 / layers 1.5 / publish_verdict 0.8 /
     rules 0.8 KB）—— 列表路径只回渲染字段，rules 原文与 layers 明细挪到按需取;
  2. 其余 tab 的**串行序列**接 `vibe_bundle`（kw / recycle / warmup 面板）;
  3. **cron 搬到运维机**（owner 定调: 每 2 小时、公网端点、**不做 SSH 转发**）并删掉业务机那行 ——
     注意业务机上是 `/opt/vibedollar/scripts/loop_runner.py`（**不在仓库里的包装脚本**），
     动它前先看清它怎么拿 key/LLM key;
  4. 出"改造前后"对照表（往返数 / 体积 / p95），数据源用 `vibe_perf` + `mcp_call_log`。

---

**§3.44 补（2026-09-25 夜，owner: "app 端所有页面都很慢 … 是不是 app 也从 MCP 调用的问题"）**

**分渠道记账** —— 只有它能回答这个问题（混算总量时，一个 agent 的批量轮询就能把工作台的体感埋掉）:

| 项 | 结果 |
|---|---|
| `mcp_call_log.channel` | `web` = app 工作台（Origin/Referer 是本站）/ `agent` = MCP 客户端；老行归 `unknown`（不猜） |
| 线上实测（3 次 `vibe_perf`：1 次带 Origin + 1 次带 skill UA） | `db_by_channel` = web n=10 p50 16 ms / agent n=2 p50 16.5 ms；行级 `ch` 与 `api_key_tail` 都正确 |

**顺带挖出一个完全沉默的失效**: `call_tool` 原来读 `(kw or {}).get("headers")` 取请求头 ——
FastMCP 把 headers 作为**工具参数依赖**（`CurrentHeaders()`）注入，根本不走 `**kw`，于是
① `api_key_tail` **全是空串**（`vibe_perf` 无法按 key 归因）; ② 重工具的**单 key 名额**
`HEAVY_PER_KEY=2` **从未生效**（所有调用挤在 `key_tail=""` 同一个桶里 ≈ 只剩全局 4）。
改用 SDK 请求上下文（`fastmcp.server.dependencies.get_http_headers(include_all=True)`，同时兼容
同步/异步两种实现）后两者一起恢复。教训: 打点里**恒为空**的字段不是"没数据"，是**代码从来没拿到过** ——
上线后必须看一次真实值（这次就是靠"key 尾号全空"这个反常特征挖出来的）。

**§3.44 补②（2026-09-25 夜，owner: "app 端其实只要做个最终交付的表格渲染就行了" + "时不时就丢数据"）**

| 项 | 处置 |
|---|---|
| 6 个管理 tab（待评分/相关/回收/词表/供需/养号）+ 建订阅表单 + 健康页 + 邮件提醒开关 | **退场**（markup 上 `u-display-none`；DOM 留给 JS 与文案引用，不给入口） |
| 侧栏点订阅 | 从"进工作台"改成**进这个订阅的交付表**（`DELIVERY.scope`）；订阅视图只画交付表，不混账号级的档案/karma |
| 4 个 sessionStorage 缓存（`app_dash` / `wbc2_` / `pend_` / `adv1_`） | **删**（读=不采用，写=清残留）—— "刷新了还是旧数据 / 数据丢一下"就是它们 |
| 会话里的 API key | **留**（它不是数据缓存；删了每次打开都要重粘） |
| 交付表的语言 | **跟随页面语言**：语言切换要重画「账号」视图与侧栏清单 —— `onVibeLang` 原来只重画工作台面板/健康页，交付表停在**首次绘制时的语言**（owner: 英文页面里交付表还是中文 = 中英混杂又来了；与 09-12 placeholder 漏 i18n 同一类事故） |

口径：注册/付款在 price 与 Account 页；建订阅/判定/加词都在**客户 agent 侧**走 MCP —— app 只是交付 JSON 的渲染器。

---

**§3.45 双语契约（2026-09-25，owner 第三次撞同一类："又是只有一份中文的？"）**

同一类事故已经撞了三次：① **2026-09-12** placeholder 漏 i18n（下拉/输入框占位符中英混杂，lang.js 注释里留了记录）；
② **2026-09-25** 交付表**漏挂重画**（页面英文、交付表整块中文）；③ **2026-09-25** 静态兜底残留中文 **25 处**
（app 20 + account 5）。三次都不是"翻译没写"，而是**同步的一环漏了**。

**契约：一处文案，三层必须同步**

| 层 | 要求 | 漏了会怎样 | 判据（本地跑得到） |
|---|---|---|---|
| ① 字典 | 每个 key **zh + en 成对**；服务端只回 code/参数，界面按语言渲染（不许回中文散文） | 某个语言下露出 key 名或缺文 | prepush **R4 i18n 无缺键**；guards `1bo.a`（交付表 21 条 `dl.*`；`out.d.*` 同契约） |
| ② 渲染 | **凡是用 `T()` 画的面板，必须挂进 `applyLang()` 的重画清单** —— `T()` 是**渲染时求值**，不会自己更新 | 该块停在**首次绘制时的语言**，只有它不跟着切换 → 中英混杂 | guards `1bo.g/h`（交付表 + 侧栏清单 + 引导卡） |
| ③ 兜底 | HTML 里 `data-i18n` 的初始文本、`data-i18n-ph` 的 placeholder **必须是英文**（与 `<html lang="en">` 一致） | 慢加载 / JS 失败时露出中文兜底 | guards `1bp.a–c`（扫全站 14 个页面） |

**新增面板 checklist（照这四步走就不会再撞）**
1. 文案先进字典：`site/js/app-texts.js`（app）或该页的 `i18n-*.js`，**zh + en 成对**；
2. 渲染函数**挂进 `applyLang()`**（语言切换时重画自己那一块）；用 `T()` 就必须挂，没有例外；
3. HTML 兜底写**英文**（跟站点其它页一致），中文只允许出现在注释里；
4. `python tests/test_doc_contract_guards.py` 全绿 + `python scripts/prepush_check.py` 11/11。

**为什么写进约定而不是只靠守卫**：三次里有两次是**新面板**引入的（交付表、引导卡），守卫只能钉住"已经存在的东西"；
checklist 管的是"下次新增时"。守卫是网，约定是路。

---

**§3.46 交付表的"判定"列曾整列假"不相关"（2026-09-25，owner: "Judged 列全是 not relevant?"）**

**症状**：`vibe_delivery` 的 `judgement.relevant` 对**每一行**都回 `false` —— app 交付表的「判定」整列"不相关"。

**根因（两处叠加，都是老毛病）**
1. 归因 SQL 写的是 `... FROM lead_pool WHERE api_key=? AND post_id IN (...)` —— **`lead_pool` 根本没有 `post_id` 列**
   （它的键是 `url_hash`）→ SQL 报 `UndefinedColumn`；
2. 该查询被 **`try/except: _lp = {}`** 包着 → 异常被吞 → 归因表恒空 → 每行都算出 `relevant=false`。
   即：**一次完全静默的失败，换来一整列看起来正常的错数据**（与 §3.43 那次"key 尾号恒空"同一形状）。

**修法**
- 归因键改用**两表都有的 `url_hash`**（+ `api_key` + `sub_id`；实测 1:1，1772 条交付可归因 1295 条）；
- 该查询**故意不再 try/except** —— 列名/语义再错就让它 500，不要静默回错数据；
- `judgement.relevant` 改**三态** `true` / `false` / **`null`（没有判定记录 → 界面 "—"）**，并加 `judgement.basis`
  如实标注来源：`judged`（有判定明细）/ `delivered`（池里标 delivered）/ `delivered_log`（只剩交付记录）/
  `unknown`（有归因行但没判过）；
- app 判定列用弱色小字标出来源（池内已交付 / 仅交付记录），避免"全都是人工判过的"错觉。

**线上实测（内部 key fa822d，637 条交付）**：修正前 `relevant` 全 `false`；修正后
`RELEVANT {True: 500, False: 0, None: 0}`、`BASIS {delivered: 388, judged: 35, delivered_log: 77}` ——
与 SQL 真值逐项吻合（judged 35 / delivered_only 388 / no_row 214）。

**判据**：guards `1bm.j`（必须用 `url_hash` 归因，旧 `post_id` 写法不许再出现）、`1bm.k`（三态 + 不许
`bool(reason)` 式推断）、`1bm.l`（app 三态渲染）、`1bm.m`（依据要标出来）。

**教训**：① 关联前先确认**列真的存在**（这是第三次猜列名翻车：`track_type` / `intent` / `post_id`）；
② `try/except` 包住"数据正确性"查询 = 把错误变成假数据，宁可 500；③ "空 / 查不到 ≠ 不相关" —— 今晚第四次。

---

**§3.47 侧栏三项 + "不回"的理由（2026-09-25 owner 三连）**

| 报的问题 | 真因 | 修法 | 判据 |
|---|---|---|---|
| 侧栏余量行不需要（先"写入额度余量 29/30"，再"Read calls left 958/960 怎么还在?"） | 第一刀只删了 write 桶，owner 立刻发现 read 那格还在 ⇒ 结论是**用户要交付表，不要限流仪表盘** | 侧栏**整行退场**（`statRate` / `renderRateStat` / `rateTightest` / TTL / 30s 心跳全删），只留**计费桶的 toast 预警**（领取要花钱，快用完必须说一句）；app 里于是**零定时器** | 1bo.q / 1bn.a / `tests/test_app_rate_hint.py` ②⑧ |
| "本月领取 –/– / 今日领取 –/–" | 我的 `vibe_app_bootstrap` 集成把 `{ok, balance, data}` **信封**当成了余额对象 → `state.balance.claim_quota` 恒 undefined（服务端一直是好的：`claim_quota.month_used/limit` 都在） | bootstrap 路返回余额**本体**；消费侧 `bal.balance || bal` 两条路都认 | 1bo.p |
| Draft 全是 "no reply — no draft needed" 没理由、没建议 | 只落了 `draft_skip=dont_reply`，**没落原因**；而原因在 advise 时本来是有结构的（`draft_hold.level` + `blocks[].code`） | 新列 `draft_skip_reason`（=`level:code,code`）+ 交付 JSON 带 `draft.skip_level`/`skip_codes` 与 `account_safety`；app 按 code 渲染理由与建议（账号层面 → 先养号） | 1bm.p/q |
| Deliveries 撑爆窗口 / Draft 列要和 Post 同宽并换行 / 「不是说每列加筛选排序吗?」 | 表只有 `width:100%` 没有列宽约束、标题与草稿还**硬截断**（70/90 字）→ 长文本把表撑开，右边几列被挤出视口；筛选/排序当初只在提案里，**没实现** | `colgroup` 定死列宽（Post = Draft = 24%）+ `table-layout:fixed` + `overflow-wrap:anywhere` + `.dl-scroll` 横向兜底；表头可点排序，表头下一行是每列筛选器（sub/post 文本，stage/judge/draft/effect 下拉）+ 清除筛选；筛选只换 `tbody`（不整卡重画 ⇒ 输入框不丢焦点） | 1bm.r/s |
| 筛选/排序组件难看、「跟整个风格完全不搭」 | 我把 11px 裸 input/select 塞进了表头行（`.dl-frow`），尺寸/圆角/边框色都不属于本站控件语汇 | 筛选搬到表格**上方**的 `.dl-tools` 工具条，复用站点控件（`--r-md` / `--c-border-control` / `--c-surface-2` / `--fs-12`，宽度 auto）；排序箭头改 CSS `::after`（↕/↑/↓），不再往标题里拼字符；「清除筛选」只在有筛选时出现，计数靠右 | 1bm.t |
| 「固定显示 200，不能翻页，如何看全部内容」 | `vibe_delivery` 一次最多回 `limit` 条且没有游标，app 一次拉 200 就到此为止（导出也只拉 500 —— 852 条只导一半） | 服务端加 **keyset 翻页**：`before_id` 游标 + `total`/`has_more`/`next_before`（取 n+1 条判有无下一页），CSV 逐页导出用 `csv_header=false` 只留一次表头；app 每页显示 100 行 + `[载入更多]` + 上一页/下一页 + 「已载 m/n 条」，导出改成逐页循环拉全 | 1bm.u/v |
| 「现在的效果怎么监控，没地方贴链接了，仅凭用户账号能否监控」 | app 面板退场后**声明式**入口只剩 agent 侧（`vibe_outreach_sent` / `confirm_by_link`）；**账号发现式**监控其实一直开着（`monitor_step` 每 6h：按 `reddit_username` 从档案拉增量评论 → `match_comments` 按 `link_id == t3_<post_id>` 或 `parent_id == t1_<线索评论>` 匹配"已交付未登记"的线索 → 写 comment_id/state/score/replies，再走 T+24h/72h/7d 复查），但界面上既看不到它开着、也看不出为什么没数据 | 服务端把**监控覆盖**摊开：每行 `monitor.registered` + 信封 `monitor_coverage`（整作用域 已登记/未登记 + `username_set` + `last_check`）；发现候选池 `_unregistered_leads` **200 → 2000**；app 效果列改三态（有事实 / 待复查 / **未登记**）+ 覆盖行 + 缺用户名提示 | 1bm.w/x |

**老行的遗憾（如实说）**：2026-09-25 之前的 **410 条 skip 没留原因**（当时只写了标记），界面显示「原因未记录」——不猜。
从这次起新写的都带 `level + codes`；账号级原因（节流/熔断）由 `account_safety` **现算**，老行也受益。
查过那 410 条的行内痕迹：58 条 thread_removed / 4 条 locked / 1 条 bot_author，其余 347 条行内没有任何标记 ——
所以"理由"只能靠落库那一刻算出来的 `draft_hold`，事后无法还原（这也是为什么它必须落库）。

**监控的两条路与实测边界（2026-09-25 查证，记下来免得再问）**
- ① **声明式**：agent 发完调 `vibe_outreach_sent(delivered_id, comment_url)`（或 `confirm_by_link` 核对）→ 落 `outreach_comment_id` + `outreach_declared_at`；app 面板退场后 app 端不再有贴链接的入口。
- ② **账号发现式（不需要任何链接）**：`v3_scheduler` → `monitor_step()` 每 6h（`run_log` 事件 `monitor`），按 profile 的 `reddit_username` 调档案 `/comments/search?author=`（Arctic Shift，**不是** Reddit 官方 `/user/about.json` —— 后者对我们 403）拉**增量**评论（游标 = 上次评论时间，只有发现腿能推进）。
- **实测 1（能取到）**：`baixu1986@qq.com` / `u/Desperate_Suit_7624` 近 60 天拉到 **6 条**评论（AskReddit / NoStupidQuestions×2 / founder / buildinpublic / SaasDevelopers）。
- **实测 2（匹配不上 = 事实而非 bug）**：这 6 条**没有一条**落在我们交付的帖里（buildinpublic 那条是 `t3_1wo7d41`，而该订阅交付的是 `t3_1u2f8fk`）⇒ `wrote=0`。账号发现只覆盖"他在**我们交付的帖**里评论"这一种情况。
- **实测 3（覆盖率的真相）**：该账号 852 条交付里 **只有 2 条**登记了评论（`4301`/`4201`，且 `outreach_state=removed` —— 正是触发账号熔断的那 2 条）。剩下 848 条既没人贴链接、账号发现也没匹配上 ⇒ 效果列只能显示"未登记"。
- **前提**：另一个客户 key（`690861018@qq.com`）**没填 `reddit_username`** ⇒ `discover_user` 直接 `skipped: no_username`，账号发现对它是关着的 —— 这就是"仅凭账号"的总开关。

### 3.43 部署要证「真在服务」；MCP 部署要**零中断**（2026-10-15）

**这条是两起事故叠出来的。**

**事故 1（2026-09-23，§3.27）**：`systemctl is-active` = active，但 MCP **502 约 7 分钟** —— 进程在 ≠ 在服务。

**事故 2（2026-10-15）**：改成查端口后**又假绿一次**。现象与数据：
- 部署 `mcp_server.py` → 老进程卡在 uvicorn `Waiting for connections to close`，**一直占着 `127.0.0.1:8769` 直到 `TimeoutStopSec`(90s) 超时被 SIGKILL**；
- 于是 `ss -ltn | grep :8769` 在 18:38:2x **立刻命中** → 脚本打印「✅ 端口 8769 在听」+「✅ 部署完成」；
- 而同一窗口 `cloudflared` 打出 **10 条 `connection refused`**，含**公网真实请求**（`dest=https://mcp.vibedollar.net/mcp`）
  ⇒ **一次约 95 秒的线上中断被"部署完成"盖住了**。

**⇒ 纪律 A：就绪判定必须"三证齐全"，缺一不可**（`scripts/deploy_python.py`）

| # | 证 | 为什么不能省 |
|:-:|:--|:--|
| ① | 端口在听 | 进程在 ≠ 在服务（事故 1） |
| ② | **MainPID 变了** | 端口在听 ≠ 是新实例 —— 老进程占着端口时①会假绿（事故 2） |
| ③ | **MCP `initialize` 真握手**（200 **且** 响应含 `serverInfo`） | 端口在听 ≠ HTTP 能应答 |
| ④ | **新 MainPID ∈ 端口属主**（`ss -ltnp`） | 有"保活实例"时，只打握手会假绿 —— 新实例 bind 失败也照样 200（别的实例答的） |

**⇒ 纪律 B：MCP 部署必须零中断（`--reuse-port` + 保活实例）**
- unit 的 ExecStart 带 `--reuse-port` → `mcp_server.py` 用 `SO_REUSEPORT` 绑端口 ⇒ **同一端口可并存两个实例**。
- 部署流程：**先起保活实例（transient unit，同一份 ExecStart）→ 等它真握手 → 再 `systemctl restart` 主 unit → 等主 unit 真就绪 → 停保活实例**。
- **实测对照**（同一台机、同一天）：

| 口径 | 18:38 改前 | 19:11 蓝绿 |
|:--|--:|--:|
| cloudflared `connection refused` | **8 条** | **0 条** |
| 停机时长 | **约 95s** | **对外 ≈0**（主 unit 重启 0.2s，保活实例顶着） |

- ⚠️ **前提**：`SO_REUSEPORT` 要求**同端口所有 socket 都设了它**，否则新 bind 直接 `EADDRINUSE`
  —— 所以**老进程必须已经带 `--reuse-port`**（迁移时需一次普通重启）。保活实例起不来时脚本**自动回退**
  普通重启（有停机，但绝不比改动前差），实测回退路径报 `OSError: [Errno 98] Address already in use` 后正常回退。
- ⚠️ **别抄 ExecStart**：保活实例的 argv 是**读 unit 的 `ExecStart`** 得来的 —— 脚本里另抄一份必然漂移
  （`deploy/mcp-server.service` 与线上就漂过：线上多一个 `VIBEDOLLAR_DB=…`）。
- ⚠️ 顺带解决了「排空慢」：旧实例收到 SIGTERM 后 uvicorn 先关监听 socket ⇒ **新连接不再进它**，
  老连接慢慢排空 —— 于是那 90s "卡顿"**不再是停机**，只是后台收尾。

**⇒ 纪律 C：计时必须在远端，且用毫秒**
- 本机计时会把 SSH 往返算成停机：实测**真停 3 秒，本机却报 41 秒** ⇒ 每次部署都误报 🟡 = 噪声。
- 秒级 `date +%s` 取整又会把**真 2 秒**报成 **0 秒**（19:09:01→19:09:01）⇒ 改 `date +%s%3N`。

**⇒ 纪律 D：`--check-only` 必须分批**
- `check_only()` 把所有文件拼成**一条** ssh 命令；本机（Windows）实测 **~8KB 处被截断**
  （30 个文件 7,684 字符 OK；40 个 10,152 字符直接 `unexpected EOF while looking for matching '"'`）
  ⇒ 47 个文件的 `vibedollar_v2` 全量比对**根本跑不了**。已改每批 20 个。

**守卫**：`tests/test_doc_contract_guards.py` 的 **1aj 段（4 → 15+ 条）** 覆盖以上 A/B/C/D。
其中原 `1aj.b/1aj.c` 钉的是 `LISTEN_OK` —— **那正是被推翻的假绿机制**，故按**原意**
（"别让『部署完成』盖住一次线上中断"）重写，而不是迁就旧字符串。

## 4. 「明确不做」清单（owner 定调，不得再问）

| 项 | 说明 | 出处 |
|---|---|---|
| **服务端不跑判定模型**（含 Jev/TypeSafe 这类决策模型） | 语义判定归 agent/人；服务端只摊开证据、接收结果。唯一例外：**单独声明 + 单独计费 + 客户显式开启**的产品能力，且结果标「机器判定」、可覆盖 —— **不许静默代判** | `01-architecture.md` §模型层分工原则；`docs/jev-shadow-eval-20260921.md` |
| 不重写 git 历史 | filter-repo 风险大于收益；靠轮换作废即可；代价=历史里旧口令字符串仍在但已无效；**如未来要开源仓库，必须重写** | pg-password-rotation-runbook-20260915.md:155-158 |
| 不加跨进程 API 令牌桶 | 当前靠各自退避已足够（实测 0 限流中断）；**owner 2026-09-13 决定：不加** | pg-schema…data-health-20260913.md:268-271 |
| 不追「走完一轮」 | 上游受限下很可能长期达不到；追它等于跟上游斗，收益只是把 bands_stale_24h 数字变好看；现有姿态 = 轮转持续循环 + 只有「长期零推进」才告警，让它自愈 | handoff-20260915-rev2-delta.md:209-212 |
| 不调大 work_mem | 查证后无收益（4MB → 9.18s，64MB → 9.69s）且内存紧（当时仅剩 415 MB free，40 连接 × 64MB 反有 OOM 风险） | pg-schema…data-health-20260913.md:296-301 |
| 不做邮箱枚举修复 | 改中性响应会牺牲注册 UX（P1-3，UX 取舍） | review-status-20260911.md:32,86 |
| 不做验证码哈希 | TTL 10 分钟、且 DB 本就按设计存明文 API key（BYOK）→ 收益有限 | review-status-20260911.md:34,86 |
| 不改 API key 明文存储 | BYOK 设计取舍，保持 | review-status-20260911.md:35,86 |
| 不做 _ROOT_LEGACY 概念 | 长期挂黄字会让人学会忽略，「比没有检查更糟」 | handoff-20260915-rev2-delta.md:224-226 |
| 扫描规则不用 allowlist | allowlist 会随文档增长而腐化 | handoff-20260915-rev2-delta.md:96 |
| 不做人工追溯 | 历史 5 笔 ¥0.01 实单入口已封（token 为空），对应 starter 订阅也已自然到期 | security-api-key-rotation-20260911.md:32-33 |
| **不做 Reddit OAuth**（拿官方 `about.json` 的精确 karma） | 需要应用凭证 + 回调 + 令牌保管 + 审核面；换来的只是「精确总分」，而**增长**这件事我们自己评论的赞数已经量得出来（下界，且是唯一在动的信号）。owner 2026-09-24：「3 就不做了」 | 本文 §3.38 |

---

## 5. ⚠️ 已被推翻的旧结论（本文件范围）

| 旧结论 | 现结论 | 出处 |
|---|---|---|
| 「档案里 `author=[deleted]` = 平台/站方删的评论」（我据此在界面写了「版主删帖不会抹作者」） | **作废**: 公开 API 根本不填 `banned_by`/`mod_reason_title`/`mod_reports`（字段为空证明不了什么），档案对被移除的评论一律把作者抹成 `[deleted]` ⇒ 只能回答"被移除了"，回答不了"谁移除的"。实测那两条是**版主**删的（owner 一手确认） | owner 2026-09-24 一手观察; 本文 §3.39 更正段 |
| 「sub `alphaandbetausers` 交付率 3.2%, 是噪声 sub, 应移出清单」 | **作废并反转**: 那是**旧口径**判出来的。按定稿口径重判 213 条历史 rejected, **204 条 (95.8%) 翻案**, 修复后该 sub 交付率 **209/220 = 95%, 是全订阅最好的 sub 之一** | scripts/ab_rejudge_alphaandbetausers_20260921.json; docs/lead-relevance-caliber-20260921.md |
| 「`beta users` 是噪声词（交付率 9.6%）」「`pre-launch` 是噪声词（9.5%）」 | **作废**: 低交付率是**旧判定口径**(招募/发布 = 无关)造成的假阴性, 不是词的性质。owner 2026-09-21 裁定「招募自家测试者/首批用户 = 有诉求」「问别人怎么拿到首批用户 = 有诉求」后, 这两个词命中的正是本产品要找的人 | docs/lead-relevance-caliber-20260921.md; docs/jev-shadow-eval-20260921.md §11 |
| 「sub `alphaandbetausers` 太脏 (3.2% 交付) 应移出清单」 | **作废并反转**: 它是**最对口的 sub 之一**, 2026-09-21 已加回清单 (`mode=add`)。同理 `automation`(9/10) 的噪声结论也作废 —— n=10 且口径已变 | 同上 |
| 「4.5 小时 DELETE 是因为删除量大」 | 待删只有 8,612–9,533 行；真因是 NOT IN + WindowAgg 的执行计划灾难（代价 1,295 亿 → NOT EXISTS 71.6 万） | pg-schema-producers-consumers-20260912.md 同批 data-health-20260913.md:46-79 |
| 「R32（2026-08-26）已修 post_store 的 DDL 问题」 | 只修了 ALTER，**漏了两条 CREATE INDEX IF NOT EXISTS** —— 正是 09-13 停产事故的直接原因 | post-store-lock-incident-and-ddl-guard-20260913.md:34-35 |
| 「C6 停滞是参数契约变了」 | 上游 422 报文实为 Timeout（"Timeout. Maybe slow down a bit"）冒充 422；深游标 + 大页触发 | handoff-20260915-rev2-delta.md:266-276 |
| 「09-07 两处异常均为巡检口径误报——系统实际健康」 | 真实故障：last_post_ids 脏数据崩 tick 循环，pulled=0 持续 9h | inspection-anomaly-intake-stall-20260907.md:4-6,40-53 |
| 「pull_sub 心跳超时=巡检口径误报」 | 修正判据后确认为真实故障（到期 sub 全失败 pulled=0）；新判据用 due_n 区分合法静默与真停滞 | inspection-anomaly-intake-stall-20260907.md:79-90 |
| 「巡检第 14 段用 _sub_catalog_c6.cursor mtime 判活」 | 分带轮转后该文件不再被写 → 3h 后必然永久误报；已改为看 sub_catalog_band_state，旧游标降级为 legacy_* | handoff-20260915-rev2-delta.md:155-159 |
| 「secret-scan 通过 = 无明文凭据」 | 错：当时只有 3 条正则，不含 DSN / sk-；P2 已补到 4 组 | handoff-20260915-rev2-delta.md:27,85-96 |
| 「仓库里没有明文凭据（值只在服务器 .env / ssh / cloudflared）」 | PG 口令曾在仓库 db.py:19，与线上 .env 逐字节相同（md5 b7c42279…） | handoff-20260915-rev2-delta.md:26 |
| 「PG 明文 DSN 共 290 处」 | 实测 301 处（grep -oE 出现次数，含 untracked）；290 是 grep 截断前的下限 | handoff-20260915-rev2-delta.md:65 |
| 「业务机 /tmp 只有 3 个文件」 | 实测 2,088 个 / 34 MB（后续 2,128 / 37 MB） | handoff-20260915-rev2-delta.md:28,237-242 |
| 「VIBEDOLLAR_DB_MODE 已移除，应一并清理」 | 仍是 3 个生产路径读取的活开关（internal_api.py:214/416、creem_payment/subscriptions_store.py:29,53、scripts/reconcile_creem.py:51）；保留，不要清 | pg-password-rotation-runbook-20260915.md:44-57 |
| 「运维机部署待执行 / 巡检只在业务机」 | 巡检一直部署在新加坡运维机、每小时跑 | pg-ops28-backup-20260826.md:29-36 |
| 「REFRESH_COMMENTS_CAP=3000」 | 已改 **300**（7 天窗内最新 300 条），常量注释写明**勿调回 3000**（防回归，测试断言 cap ≤500 / 窗口 ≤7 天） | pg-schema…data-health-20260913.md:406-409 |
| 「P2 评论缺口 = 3000 − have（条数口径）」 | 已改按 tier 分口径：deep → 深度口径（覆盖到 now − days）；非 deep → 保底 3000（**当时**；2026-09-16 起改为**上限语义**，见 `core/02` §5）但取货量改为「已存前缀 + 缺口」 | pg-schema…data-health-20260913.md:415-435 |
| 「sshd 加固 drop-in 放 99- 即可」 | sshd_config 首次出现的值生效，被 cloud-init 的 50-cloud-init.conf 压过；改名 10- 才生效 | review-status-20260911.md:19-21 |
| 「ops_check 报告 3 项多余运维脚本」 | 实际 15 项（两处截断藏了总数） | scripts/ops/README.md:132-136 |
| 「content_type_restricted 是一个 code」 | ⚠️ 已撤销：实测一上线成新垃圾箱 618 条、45% 拿不出具体约束词 | session-handoff-20260915.md:77 |
| 「三源 gates 合并已生效」 | 补丁从 rules_json 找 submit_text（实际在列上）→ 不报错的静默降级，gates 全空；靠黄金样例 fashionreps 才逮出来 | session-handoff-20260915.md:113-114；_tools/merge_rules_json.py:34-36 |
| 「营销机队那几站 0% 交付 = 供应或判分环节有问题」 | **作废**: 真因是**消费端适配器伪造判定**（`call_llm` 对象数组截断 + `_score_batch` 补默认 irrelevant, 18,143 条 / 24 天）—— 判分与供应都不是主因。**但池子的真实相关率只有 ~14% (盲判 23/160)**, 那才是要攻的指标; "0%" 与 "14%" 不是同一件事 | docs/material-score-fake-verdict-20260922.md |
| 「LLM 精提取结果表无版本可追溯」 | ✅ **已修（2026-09-15）**：`sub_rule_llm` 加 `prompt_version` + `run_id` 两列；提取脚本提升为 `scripts/llm_review_sub_rules.py`（原先在 `_tools/` **未入 git**）。**存量 8,490 行留空 = 版本未知**（不做虚假追溯）。 | session-handoff-20260915.md:52,99 |
| 「触达建议一次 25–44s 是上游档案/网络慢」 | **作废**: 全在本地 PG —— 两条**缺索引**的全表扫描（`parent_id IN (…) AND body ILIKE …×15` 12–13s ×2、`author IN (…) GROUP BY author, sub` 11.8s，8.3GB Parallel Seq Scan）。上游档案慢是**另一条腿**（pull 取货/存活复查），与建议生成无关 | §3.31 |

---

## 6. 文档未覆盖

- 文档未覆盖：正式的事故台账 / on-call / SLA / 事故等级定义 —— 事故散落在各专题报告与 handoff 里，无统一编号体系。
- 文档未覆盖：2026-09-15 之后的事故与纪律变更（本文覆盖到 2026-09-15）。
- 文档未覆盖：guard connection pool 修复方案（A/B/C）最终是否实施（文档状态为「待审批」）。
- ~~文档未覆盖：post_store 的 cleanup_expired 分批 DELETE 是否落地（文档为「建议」）。~~ **已核实（2026-09-15 读码）：已落地** —— `CLEANUP_BATCH=20000` + `_expired_ids` 先取 ID 再按批 DELETE，删除条件改用 `NOT EXISTS` 反连接。旧文档的「建议改分批」应视为已完成。
- 文档未覆盖：ALTER ROLE vibedollar SET lock_timeout='5s' 是否最终采用（文档为「待 owner 定」）。
- ~~文档未覆盖：sub_rule_llm 加 prompt_version / run_id、合并脚本 bans 去重口径、r/fashionreps 的 min_karma 漏抽、全库 gates 的 "stated" 清理 —— 四项均标「待办」，无完成记录。~~
  ✅ **四项 + 进度输出已于 2026-09-15 全部实施**（提交 `6f92982`）：
  - `sub_rule_llm` 加 `prompt_version`/`run_id`（存量留空=未知）；
  - `sub_rules.py` 支持 `N/M karma` 比值形式（fashionreps 的 `10/10 karma` 原先**静默漏抽**）；
  - 合并脚本 bans 改为**按 code 收敛 + 具体优先**（旧键 `(code, applies_to)` 太细 → 225 个 sub 有同 code 多 applies_to，其中 **49 个策略真矛盾**）；
  - `gates` 不再写字面量 `"stated"`（实测 **60 个 sub**）→ 移进 `gates_stated[]`，**消费侧 `outreach_advice.rules_view` 同步为两种形状都认**；
  - 合并脚本每 500 行一条进度（原先全量 **95,217 行中途零输出**）。
  另：两个 `_tools/` 下**未入 git** 的一次性脚本已提升为 `scripts/llm_review_sub_rules.py` / `scripts/merge_sub_rules.py`。
- 文档未覆盖：那 5 个不在 sub_catalog 的 hot sub（dogadvice / malegrooming / puppy101 / newtubers / dogs）的处置结果（文档为「待办」）。
