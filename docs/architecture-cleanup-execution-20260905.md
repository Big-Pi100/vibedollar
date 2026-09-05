# 架构清理执行记录（2026-09-05——P0/P1/P2）

> 依据：`docs/architecture-panorama.md`（2026-09-05 盘点 + review §5）——执行 P0-P2 清理。
> 原则：git rm 归档（历史完整保留可恢复）——未跟踪备份后删——删除前引用实证——CI/服务器无副作用。

---

## P0 完成（安全清理——2 类 5 提交）

| 提交 | 内容 | 量 |
|---|---|---|
| `6e7e349` | ops/ 时间戳探针 39 个（health_extra* 24 + health_link* 15——git NEVER 从未提交）——备份 `backup/panorama-p0-20260905/` 后删 + git rm 根 `mcp_server.py` v1/`server.py`/`pipeline.py` + tools auto_iterate/judge_eval_pool | 5 tracked + 39 untracked |
| `a279cf6` | tools 评估工具（batch_test/build_testset/llm_cross_eval——working tree 已删残留——一次性）| 3 |
| `9c80027` | tools 迁移/探针（v3_migrate_m7+switch/probe_prowlo×2/ph_customer_test/score_parallel_test/vd_self_full——迁移完成/一次性）| 7 |

**P0 删除总**: 17 tracked 文件（~4800 行）+ 39 未跟踪探针——全部可恢复（git 历史 / 备份目录）。

**安全实证**: CI 无 pytest（deploy.yml）；collector 仅注释引用根 mcp_server；根 pipeline/ 目录保留（V3 config 依赖）；服务器文件不受影响（部署单向）。

---

## P1 完成（权威源定案 + 服务器备份——重大方向修正）

### ⚠️ 关键实证（_srv_mcp.py 权威源——review 误判纠正）

```
vibe_sd_update/orch 功能（9-4/9-5）只加在 _srv_mcp.py（本地 vibedollar_v2/
mcp_server.py 0 处）→ 服务器 vibedollar_v2/mcp_server.py 含 vibe_sd_update
（grep 2 + mtime 09-05 14:46）→ 生产实际内容 = _srv_mcp 线
→ 09-05 早期 review 曾误判"唯一源 = vibedollar_v2/mcp_server.py"——服务器
  实证后撤销（83c7958 恢复原论断）
教训: 双副本判断必须查【服务器实际内容 + 功能在哪份】——不能只看 systemd 路径
```

| 提交 | 内容 |
|---|---|
| `83c7958` | 文档 §1/§5.2 二次修正（_srv_mcp 权威源恢复——review 误判撤销）|
| `f0f9fcf` | 本地 vibedollar_v2/mcp_server.py 对齐 _srv_mcp.py（cp——diff 0——双副本恢复一致）|

**部署流定稿**: 改 `_srv_mcp.py` → cp 同步 vibedollar_v2/mcp_server.py → scp 服务器 → 重启 mcp-server。

**#601 核验**: _srv_mcp.py 含 threading/信号量修复（6 处——未丢）。

**服务器备份**: 103 关键文件全量备份（服务器 `/opt/vibedollar/backup/vps-drift-20260905/` 1.6M——漂移保底不丢）。

**重启验证**: mcp-server active + initialize OK + tools/list 含 vibe_sd_update（生产功能在位）。

---

## P2 完成（疑似废弃归档——2 提交 + 1 待决）

| 提交 | 内容 | 引用实证 |
|---|---|---|
| `efc0717` | v2 providers 3（anysearch/prowlo/kevsosmooth）+ word_cleaner + monitor.py | kevsosmooth/word_cleaner 零引用；monitor 无运行时 import（sub_pull 仅注释对齐）；v2 anysearch/prowlo 仅废弃 sub_backend + 手动 run_pipeline 引用——生产用根 pipeline/providers（get_providers 实证）|
| `351feaa` | tests 7（test_cors_web_selfservice/test_mcp_security/test_mcp_server/test_qa_independent_security/test_search_parser/test_usage_log_single_write/test_vibe_reddit_clamp）| 硬 import 已删 v1 根 mcp_server（6e7e349 后）——pytest 收集挂——测试目标消失 |

**V1 内容管线链**（pipeline/loop/evaluate/grill/benchmark/domain_subs + modules benchmark_analyzer/grill_validator/solution_generator/need_inverter/cli）: 无 cron（实证）+ 无 V3 引用 + 案例链核心（enrich_cases）不依赖——**完整自循环子系统——归档需人工确认"无手动运营"——待决（文档 B 类）**。

**scripts 旧链**: casebase_launcher 06:30 cron 在跑（保留）+ email_screen_cases 被它 import（保留）——gen_queue/gen_emails_by_sub/material_pick/fetch_competitor_leads 无 cron（孤立——手动使用待确认）。

---

## ⚠️ 待决事项（用户裁决——未擅动）

### 1. tests/ 57 个未提交删除（非本轮操作——working tree 残留）

```
现状: tests/*.py 现存 0——git status 64 D（含我归档 7——57 是早前 working tree 删除）
危险: 57 里含文档【应保留】测试——test_internal_api/test_mailproxy/
   test_mailer_proxy/test_reconcile_creem（对应现行生产）+ test_phase2_commitment
   （跟 V3 例外）
选项: ① 全提交（激进）② 恢复保留 4-6 + 提交其余 ③ 全恢复 ④ 保持现状
```

### 2. V1 内容管线链归档（需确认无手动 cli/loop 运营）

### 3. scripts 旧链 gen_queue 等（手动使用待确认）

### 4. 漂移 50 个方向甄别（ops/ 双份 = 本地 scripts/ops/ 映射——非漂移；服务器一次性残留 mtr/pdm_r13 等——服务器无 git 调试文件；真漂移多数 = 本地领先——服务器备份已保底）

---

## 清理总览

```
P0: 17 tracked + 39 探针归档（backup/panorama-p0-20260905/ + git 历史恢复）
P1: _srv_mcp 权威源定案（83c7958 + f0f9fcf——本地双副本一致）+ 服务器 103 备份
P2: 12 tracked 归档（providers 5 + tests 7——引用实证）
待决: tests 57（用户裁决）+ V1 链 + scripts 旧链 + 漂移方向
剩余 P3: 生成物/垃圾（social-pipeline node_modules 86MB + 服务器 .bak/data 堆积）
```

## 恢复路径

```
git rm 文件:  git checkout HEAD~N -- <path>  (历史完整)
未跟踪探针:  backup/panorama-p0-20260905/<name>
服务器内容:  服务器 /opt/vibedollar/backup/vps-drift-20260905/
```
