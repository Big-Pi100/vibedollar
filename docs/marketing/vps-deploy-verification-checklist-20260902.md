# VPS 部署验证清单（2026-09-02 — audit 1.6/2.2/2.6/3.1/3.2/3.3 + minor + 判真管线阶段 3）

> **目标**：本地已编译/逻辑验证的全部改动，在 VPS（/opt/vibedollar）逐项部署并
> 用真实数据验证——顺序 = 依赖序（先表结构 → 先独立服务 → 后消费者 → 后编排）。
> 每步有命令 + 预期 + 回滚。**mcp-server / systemd 重启类操作需用户确认后执行**（铁律）。

## 〇、改动清单（本次待部署）

| 文件 | 改动 | 类别 |
|---|---|---|
| `scripts/marketing_db.py` | pipeline_leads 表（全帖+判真+状态机+轨道）+ materials 扩容列 | 表结构 |
| `scripts/migrate_materials_to_pipeline.py` | materials 295 行 → pipeline_leads（一次性） | 迁移 |
| `scripts/lead_judge_sync.py` | 落库切 pipeline_leads（status=new） | 独立服务 |
| `scripts/sub_selector.py` | A1 消费切 pipeline_leads（不再 MCP claim） | A1 |
| `scripts/content_planner.py` | A3 消费切 pipeline_leads | A3 |
| `scripts/marketing_flow.py` | stage_3 前置 lead_judge_sync + stage_6 补给 + stage_2b 退役 | C1 编排 |
| `scripts/expand_post_store.py` | `_register_sub` 注册主程序 sub_pull | 补给 |
| `scripts/a1_judge_audit.py` | 复核读 pipeline_leads | 复核 |
| `scripts/ops/mkt_check.py` | 15 号 pricing + 16 号 judge_sync 检查 | 巡检 |
| `scripts/ops_server.py` | email_approve/reject 状态守卫 | 控制台 |
| `scripts/casebase_launcher.py` | `_probe_contact` 落库 email/social | launcher |
| `scripts/competitor_pricing_check.py` | insert_decision 参数错位 + 失败留痕 | pricing |
| `vibedollar_v2/pipeline/feedback.py` | decide_kw n_pooled>0 | 主程序 |
| `vibedollar_v2/v3_scheduler.py` | run_daily -0.9 decide_* 接线 | 主程序 |
| `.github/workflows/deploy.yml` | 补 scripts/ops/ 同步 | CI |

**部署方式**：git push main → CI 自动同步 knowledge + scripts（新增 scripts/ops/）
→ 主程序 vibedollar_v2 文件需手动 scp（CI 不含 vibedollar_v2）。营销 scripts 手动
scp 亦可（不依赖 CI 触发路径）。

---

## 一、部署前（本地已完成）

- [x] 全部改动文件 `py_compile` 通过
- [x] pipeline_leads 本地建表 + (sub_id,post_id) 幂等实测（重插不增）
- [x] `marketing_flow.py --stage all --dry-run` → 只跑 3/4/5/6（2b 退役生效）
- [x] sub_selector 死代码重构后逐段审查

---

## 二、VPS 部署步骤（按依赖序）

### 步骤 1：同步代码
```bash
# 从本地 push（CI 部署 scripts 部分）或手动 scp：
cd /opt/vibedollar && git pull origin main   # 若 CI 已含
# 手动补 CI 不含的 vibedollar_v2 改动：
scp vibedollar_v2/pipeline/feedback.py vibedollar_v2/v3_scheduler.py ubuntu@43.160.214.151:/opt/vibedollar/vibedollar_v2/...
```
**预期**：文件到 VPS；`python -m py_compile` 关键文件通过（VPS venv）。

### 步骤 2：建表（pipeline_leads）+ 迁移 materials
```bash
cd /opt/vibedollar
venv/bin/python -c "import sys; sys.path.insert(0,'scripts'); import marketing_db; marketing_db.init_db(); print('tables ok')"
venv/bin/python scripts/migrate_materials_to_pipeline.py --dry-run   # 先看
venv/bin/python scripts/migrate_materials_to_pipeline.py              # 真迁移
```
**预期**：
- pipeline_leads 表存在（22 列含 status/track/judge_source）
- dry-run 列出 ~295 行映射（sub → cold/hot/comp + product）
- 真迁移后 `SELECT COUNT(*) FROM pipeline_leads` ≈ materials 行数；重跑 0 新增（幂等）
- 回滚：`DROP TABLE pipeline_leads`（数据可重迁，materials 仍在）

### 步骤 3：lead_judge_sync 真实验证（独立服务）
```bash
venv/bin/python scripts/lead_judge_sync.py --dry-run --sample 0   # 领取预览
venv/bin/python scripts/lead_judge_sync.py --sample 3              # 真实：领→落 pipeline_leads→闭合→采样
venv/bin/python scripts/lead_judge_sync.py --sample 3              # 重跑（幂等验证）
```
**预期**：
- dry-run 领取正常（无 PoolError——#601 保持）
- 第一轮：落库>0（新积累候选）；第二轮：已落库帖不重复（`stored` 少/0）——(sub_id,post_id) unique 生效
- audits/judge_YYYYMMDD_{sub}.md 采样文件生成
- metrics `judge_sync_daily` 今日有值

### 步骤 4：A1（sub_selector）消费验证
```bash
venv/bin/python scripts/sub_selector.py --dry-run --limit 20
# 真实跑（先小范围 --sub 单订阅验证）：
venv/bin/python scripts/sub_selector.py --sub <某 cold sub_id> --limit 20
```
**预期**：
- dry-run 显示从 pipeline_leads 读到候选（status=new, track=cold）→ 词效/存活/证据/邮箱
- 真实跑：产草稿（emails draft）或"无官网邮箱跳过"；审视过帖标 drafted/closed
- **关键**：不再出现 MCP claim/回传调用（输出无"存活回传/死帖回传"）
- 重跑同 sub：已 drafted/closed 帖不再重复处理（输出"候选 0"或跳过）

### 步骤 5：A3（content_planner）消费验证
```bash
venv/bin/python scripts/content_planner.py --dry-run
venv/bin/python scripts/content_planner.py --sub <某 sub_id>   # 真实（一产品一篇）
```
**预期**：读 pipeline_leads relevant 帖 → 选题（articles draft）或 _blog_exists 跳过；无 MCP claim。

### 步骤 6：C1 编排（stage_3 前置判真同步）
```bash
venv/bin/python scripts/marketing_flow.py --stage 3 --dry-run
venv/bin/python scripts/marketing_flow.py --stage 3            # 真实（只产 draft 不发送——安全）
```
**预期**：r0 judge_sync 领/落/闭合 >0 → r1 select 产草稿 → r2 draft 生成 → r3 content_select → r4 content_gen；2b 不在输出。

### 步骤 7：stage_6 补给验证
```bash
venv/bin/python scripts/marketing_flow.py --stage 6            # expand_post_store --register-only
```
**预期**：L1 27 sub 注册守护输出（新注册 0/在册 27——因 expand 已注册）；metrics pool_replenish 写入。

### 步骤 8：巡检/控制台/launcher/pricing 改动验证
```bash
venv/bin/python scripts/ops/mkt_check.py        # 15 pricing + 16 judge_sync 检查不报错
venv/bin/python scripts/ops/ops_check.py        # mkt_scored_24h 仍正常（服务端指标不受 2b 退役影响）
# ops_server 守卫需重启进程（用户确认后）：
sudo systemctl restart ops-server   # 或对应 unit 名（需确认）
venv/bin/python scripts/casebase_launcher.py --dry-run --n=3    # _probe_contact 落库路径
venv/bin/python scripts/competitor_pricing_check.py --limit 2   # decisions.verdict 现在有 diff/ok/fail
```
**预期**：
- mkt_check JSON 含 pricing_diff_24h/pricing_fail_24h/judge_sync 字段
- ops_server 重启后：approve 已 sent 邮件被拒（守卫生效）——控制台试操作
- pricing decisions 表 verdict 列非空（原参数错位已修）

### 步骤 9：主程序侧（feedback / v3_scheduler）— 需重启 v3-backend/scheduler
```bash
# 改动: decide_kw n_pooled 门槛 + run_daily -0.9 decide_* 接线
# 重启（用户确认后）：
sudo systemctl restart <v3-backend 或 scheduler unit 名>   # 需确认实际 unit 名
# 验证（重启后首次 daily 或手动触发）：
venv/bin/python -c "from vibedollar_v2.pipeline import feedback; print(feedback.decide_kw())"
```
**预期**：
- decide_kw 返回结构正常（monitor 词现在需 n_pooled>0）
- run_daily 日志出现 "daily: decide 词 Mx/Ry"（有词可决策时）
- **mcp-server 不动**（本批无 vibe_* 接口改动——若需重启另行确认）

---

## 三、验证矩阵（汇总）

| 验证点 | 命令 | 通过标准 |
|---|---|---|
| pipeline_leads 建表 | marketing_db.init_db | 22 列 + 幂等索引 |
| materials 迁移 | migrate_materials_to_pipeline | 295 行迁入 + 幂等 |
| lead_judge_sync | --sample 3 两次 | 落库>0 且重跑不重复 |
| A1 消费 | sub_selector --dry/--sub | 无 MCP claim + 草稿/状态流转 |
| A3 消费 | content_planner --dry | 无 MCP claim + 选题 |
| C1 stage_3 | marketing_flow --stage 3 | r0-r4 全 ok |
| stage_6 | marketing_flow --stage 6 | 27 sub 注册守护 |
| mkt_check | 手动跑 | 15/16 字段无异常 |
| ops_server 守卫 | 重启后控制台 | sent 邮件 approve 被拒 |
| feedback/v3_scheduler | 重启后 daily | decide 日志出现 |

## 四、回滚

- **营销表/脚本**：pipeline_leads 可 DROP 重迁；sub_selector/content_planner 改回
  MCP claim 需 git revert（旧版在 git 历史）；lead_judge_sync 停 cron 即停
- **C1**：`--stage 2b` 仍可手动（应急），恢复 2b 回 all 只需删 marketing_flow 一行
- **主程序**：feedback/v3_scheduler 改动独立小——revert 后重启即可
- **部署纪律**：site 类操作一律 deploy_site.sh（首页覆盖事故防线）——本批无 site 改动

## 五、风险与观察点

1. **A1/A3 切换后首日**：pipeline_leads 需 lead_judge_sync 先填充——stage_3 内置
   前置 r0 保证顺序；若 lead_judge_sync 当日领取 0（服务端无新候选），A1 输出
   "无 cold 新候选"是**正常**（非断链——等 30min 主程序 pipeline 积累）
2. **mkt_scoring 退役**：确认无其他 cron 引用 mkt_scoring（grep 已查——仅注释）
3. **ops_check mkt_scored_24h**：若巡检因此告警（原依赖 mkt_scoring 评分量），
   需确认 lead_judge_sync 回传量达标——观察 1-2 天
4. **VPS 与本地行数差异**：迁移数按 VPS materials 实际行（本地库是空壳——295 为
   VPS 实测值）
5. **系统盘/资源**：pipeline_leads 帖全文 ≤4000 字 × 日均 100-200 条——增量极小；
   复核采样 audits/ 目录建议巡检观察增长（可加清理策略）
