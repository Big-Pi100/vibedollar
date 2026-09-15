# #138 事件综合调查与完整修复方案（2026-08-28）

> 范围：综合 #138 打分链路调查（交还模式/行业词/闸门/body 交付）+ 修复方案（已实施 + 待决策 + 新缺口）
> 状态：**部分已实施**（行业词停用+清理、P0-1 v2）——本文档为全貌与后续行动

---

## 一、事件链总览（#138 暴露的系统性缺陷）

```
#138 订阅 (reddit lead gen)
  ├─ ① R19 去重误删 → 已恢复 (683 候选回归)
  ├─ ② drain 脚本 judge() 批量评分 → _has_user_scoring≥3 → 交还模式
  ├─ ③ 交还模式 (score=赞数) → system_score=heat_score (555 条中 5 条有 LLM 分)
  ├─ ④ 行业词入池 (帖驱动 backfill) 持续制造零分候选 (13,972 条)
  ├─ ⑤ 闸门被自动评分绕过 (drain 领完全池)
  └─ ⑥ 用户拿到的候选只有 title (lead_pool 无 body)
```

**本质**：#138 不是单点事故，而是**四个机制缺陷的叠加暴露**——交还触发判定、行业词机制定位、闸门真实性、候选交付完整性。

---

## 二、已实施修复（✅ 代码入库 + VPS 执行）

### 2.1 行业词入池停用 + 清理（9b5fb3d）
- **停用**：`v3_scheduler.py` 帖驱动 backfill 分支 `if False and is_pg()`——保留结构可回退；post_driven_match.py 保留（脚本可手动调用）
- **清理**：VPS 删除 lead_pool `kw_type='industry'` new+sent **13,844 条**（delivered/rejected 428 保留不追溯）
- **保留**：industry_keywords/product_industries 数据（阶段 3 重建用）；map_products 映射、optimize_industry_words retire 保留
- **公网验证**：138 无新行业词候选，last_run 正常 ✅

### 2.2 P0-1 交还触发校验 v2（a003405）
- **窗口密度校验**：任意 60s 窗口内 ≥3 条评分 = 批量脚本 → 不交还（修 v1 首尾跨度可分批绕过）
- **空串/解析失败** → 保守不交还（不放行漏洞）
- **总跨度 <60s** → 脚本（整体批量）
- 真实用户集中评分轻微误伤（方向保守，可接受）

---

## 三、调查确认的机制事实（后续方案依据）

### 3.1 交还模式仍在运行（5 订阅受影响）
公网实证：138/178/180/182/183 候选全部 raw/industry 零 LLM 分；138 pending score=2169/458/165/108/65（赞数级）。verdict 更新版"交还未关打分"断言错误（133 条 verdict = audit_sample 抽检 sys_verdict，非词驱动实时打分）。

### 3.2 用户评分优化链路（✅ 存在，每日调度）
```
用户评分 (vibe_submit_score → scoring_feedback)
  ├─ run_daily → consume_feedback: irrelevant + kw非空 + consumed=0
  │    → kw_feedback.avg_score -3 → _weak_kws 排序提前 (专属词降权)
  │    → 行业词 hit_count 衰减 (样本≥3 + trust 护栏)
  └─ run_daily → audit_sample: consumed=1 未抽检抽 15% → 系统 LLM 打分
       → 写 sys_verdict/sys_score → 一致率<60% → 标记不可信
```

### 3.3 打分与词搜的 body 覆盖（✅ 匹配/打分有 body，交付没有）
| 环节 | body | 证据 |
|---|---|---|
| 词搜匹配 | ✅ | PG `p.tsv @@`（title+body 生成列）；SQLite FTS 索引含 body；fts_match SELECT p.body |
| LLM 打分 | ✅ | `_lead_text = title + '\n' + body` → batch_score 全文打分 |
| **交付（vibe_leads）** | ❌ | **lead_pool 无 body 列** → 用户只有 title；评论只有 body[:120] |

---

## 四、待决策/待确认项

### 4.1 138 交还状态（用户待拍板）
交还模式下用户评分**仍驱动优化闭环**（专属词降权链路通）——138 用户手动评 555 条 → irrelevant 424 条 → 专属词降权生效。**唯一损失 = 交付排序是赞数而非相关度**。

| 选项 | 效果 | 建议 |
|---|---|---|
| A. 接受交还 | 138 用户自己打分，优化闭环正常 | 默认（合理——用户确实在手动评）|
| B. 清 138 scoring_feedback 历史 | 交还失效 → LLM 打分恢复 | 需用户主动决策（丢评分历史）|
| C. 调 GRACE 阈值 | 提高交还门槛（全局影响）| 不建议（138 是真实手动评分，阈值不是问题）|

**倾向 A**——交还语义（用户评分定去留）与 138 实际行为一致；P0-1 v2 已防脚本伪装，真实用户交还无害。

### 4.2 手动 CSV 评分是否已提交（需 VPS 确认）
```sql
-- 138 评分历史与消费状态
SELECT COUNT(*), SUM(CASE WHEN consumed=1 THEN 1 ELSE 0 END)
FROM scoring_feedback WHERE sub_id=138 AND user_verdict != '';
-- 未消费 irrelevant (consume_feedback 待处理)
SELECT COUNT(*) FROM scoring_feedback
WHERE sub_id=138 AND user_verdict='irrelevant' AND consumed=0;
```

---

## 五、新缺口与修复方案（待实施）

### 5.1 闸门评分真实性缺口（P1，防脚本全量拉池）
**现状**：闸门只检查"sent 清零"——drain 用 judge() 自动评分提交即可持续解锁领完全池（555 条全量实证）。v3.1 设计"候选免费、评分才计费"使经济损失有限，但**领走独占**风险（sent 锁批致真实用户拿不到）真实存在（7 天过期兜底已有）。

**方案**（三选一，建议 ①+② 组合）：
```
① 评分来源标记: vibe_submit_score 可选参数 source='manual'|'agent' (默认 manual)
   → scoring_feedback 加 source 列 → 闸门仅对 manual 评分解锁? 
   (风险: agent 评分是合法用户行为 — 用户自己 agent 评分也应解锁)
② 领取轮次上限: 每账号每订阅每日最多领 N 轮 (如 5 轮) — 防 30 轮全量
   → 简单直接, 不误伤正常使用
③ 评分间隔校验(对齐 P0-1): 60s 内提交 >N 条评分的会话 → 视为脚本
   → 但脚本慢速提交可绕过 (与交还判定同款问题)
```
**建议**：② 领取轮次上限（最简单、可配置、不误伤）+ 保持 7 天过期兜底。① 涉及语义变更（用户 agent 评分合法），暂缓。

### 5.2 body 交付用户（P1，用户评分质量）
**现状**：打分用完整 body，用户评分只有 title（评论 120 字）——**用户评分信息量 < 系统打分信息量**，与"用户评分定去留"核心语义冲突（用户看不到正文如何判断相关性？）。

**方案**：
```sql
-- ① lead_pool 加 body 列 (幂等迁移, 对齐现有 _migrate_add_column 模式)
_migrate_add_column(conn, "lead_pool", "body", "TEXT DEFAULT ''")
-- ② 入池时带 body: product_match L266-271 / post_driven_match L95-100 /
--    _match_comments L417-425 三处 INSERT 加 body (post_store.body 截断如 1000)
-- ③ vibe_leads 返回 body (SELECT 加列 + posts_out dict 加字段)
-- ④ 存量回填: UPDATE lead_pool lp SET body = ps.body
--    FROM post_store ps WHERE lp.url 提取 post_id = ps.post_id AND lp.body=''
```
**影响评估**：
- lead_pool 增大（70,794 行 × body 截断 1000 ≈ 数十 MB）——可接受
- 查询/配额逻辑不受影响（只加列不改索引）；vibe_leads 返回 payload 变大（限 50/批可承受）
- 用户评分依据补齐 → 评分质量提升 → consume_feedback 降权更准 → 词表优化更准

### 5.3 盲区① 补充（已随清理消除，仅记录）
industry 组候选 kw 为字面量 `''`（两个引号字符）——consume_feedback 的 `f.kw != ''` 判定通过但 `UPDATE ... WHERE kw=''''` 0 行命中（无效降权）。**已随行业词清理消除**；若阶段 3 重建行业词机制，入池时须修正 kw 写入（传真实行业词或 NULL）。

### 5.4 MCP + SKILL 文案增强——让用户重视回灌评分质量（P1，纯文案）
**动机**：#138 事件暴露"用户评分→词表优化"闭环存在，但用户对**自己的评分如何反向影响候选质量**无感知——评分敷衍/批量乱评既浪费闭环价值，也会被一致性护栏降权。应在 MCP 工具描述与 SKILL 文档中明确"回灌评分 = 你的词表质量"。

**文案背后机制（已代码实证，不虚标）**：
- irrelevant → 词降权：`consume_feedback` 每日消费，`kw_feedback.avg_score -3` → `_weak_kws` 排序提前 → 弱词不再推（word_optimizer L306-357）
- 一致性护栏：`audit_sample` 抽 15%，一致率 <60% → `feedback_trust.trust_rate` 降 → 反馈降权减半（L380-449）——"敷衍评分会被识别"属实
- 词表按订阅独立（product_keywords 按 product_id）——"你的评分塑造你的词表"属实

**① MCP `vibe_submit_score` 描述（mcp_server.py L974-982 增强）**：
```python
"""评分回传 (用户定稿): 对候选评分, relevant 才计费进交付。

scores 格式 (用户 agent 用自己的 LLM 评分后按此回传):
  [{"id": 候选id, "verdict": "relevant|irrelevant",
    "score": 0-100, "reason": "简短理由"}]
- relevant: 计月配额 1 条 → 进 delivered_log (交付列表)
- irrelevant: 记反馈回灌 → 该候选关联词降权 → 后续该词的弱候选减少,
  推送向你的真实需求收敛 (评分质量 = 你的词表质量 — 认真评, 越推越准;
  敷衍评或批量乱评会被一致性护栏识别并降权你的反馈影响, 等于浪费)
- 候选本身免费 (vibe_leads 不扣费)
"""
```

**② SKILL.md L83 增强（Rules 段）**：
```
- **Also return `irrelevant`**: that's how the system learns your standard.
  Every `irrelevant` score downgrades the keyword that produced that candidate —
  so the weak matches stop coming and pushes converge to what you actually want.
  **Your scoring quality IS your keyword quality**: score honestly and thoroughly
  (read the full body, judge on your real buyer profile), and the pipeline
  self-tunes around you. Careless or bulk-scored feedback is detected by the
  consistency guard and weighted down — so it's in your interest to score well,
  not just to score fast.
```

**③ SKILL.md L116 增强（Best practices 段，须与 body 交付同批实施）**：
```
- **`vibe_leads` returns candidates (posts + comments, free)**: id / title / url / body —
  your agent reads the **full body** (not just title) and judges, then returns scores
  via `vibe_submit_score`. Reading the body matters: your scores tune the keywords,
  and tuning is only as good as the judgment behind it.
```
⚠️ 当前代码 lead_pool 无 body 列、交付只有 title——此句是 **body 交付修复（5.2）落地后的目标态**；修复前 SKILL 写 body 与实际不符。**顺序：先 5.2 代码，后 5.4-③ 文案**。

**④ SKILL.md L54 vibe_score_discuss 增强（可选）**：
```
| `vibe_score_discuss` | ... | **Calibration (optional)**: view/respond to disagreements
  with the system reference score — we tune the standard to match your judgment. Use it
  when a candidate's reference score surprises you; it also flags where your scoring may
  be drifting, so the pipeline stays aligned with your real definition of a good lead |
```

**实施注意**：SKILL 是 `publish/vibedollar-skill` submodule，需单独提交；MCP 描述改动随 mcp_server.py 部署。纯文案无逻辑风险，但 ③ 必须排在 5.2 之后。

---

## 六、完整行动清单（优先级排序）

| # | 动作 | 类型 | 状态 | 优先级 |
|---|---|---|---|---|
| 1 | 行业词入池停用（if False 开关）| 代码 | ✅ 已实施 (9b5fb3d) | P0 |
| 2 | 清理 industry 候选 new+sent 13,844 条 | SQL | ✅ 已实施 | P0 |
| 3 | P0-1 交还触发窗口密度校验 v2 | 代码 | ✅ 已实施 (a003405) | P0 |
| 4 | verdict 第三轮修正入库 | 文档 | ✅ 已实施 (d340157) | P0 |
| 5 | 138 交还状态决策（建议 A 接受）| 决策 | ⏳ 待用户 | — |
| 6 | VPS 确认 138 评分提交/消费状态（4.2 SQL）| 验证 | ⏳ 待执行 | P1 |
| 7 | **body 交付用户**（lead_pool 加 body + 三处入池 + 回填）| 代码 | ⏳ 待实施 | **P1** |
| 8 | **闸门领取轮次上限**（每日 N 轮防全量拉池）| 代码 | ⏳ 待实施 | P1 |
| 9 | **MCP/SKILL 文案增强**（回灌评分=词表质量；5.4-③ 须在 7 之后）| 文档+代码 | ⏳ 待实施 | P1 |
| 10 | 行业词阶段 3 重建（≥10 万条评分-交付匹配触发）| 远期 | 挂起 | 阶段3 |

---

## 七、验收标准

| 项 | 标准 |
|---|---|
| 行业词停用 | 24h 内 lead_pool 无新 `kw_type='industry'` 行 |
| 138 打分 | （若选 B 清历史）新候选 score 0-100 相关度分 + 中文 reason |
| body 交付 | vibe_leads 返回字段含 body，用户评分可看正文 |
| 闸门防全量 | drain 类脚本 30 轮循环被轮次上限截断 |
| 交还判定 | 脚本批量评分（任意 60s ≥3 条）不触发交还 |

---

## 附录：关键代码位置

| 文件 | 行 | 逻辑 |
|---|---|---|
| vibedollar_v2/v3_scheduler.py | L59, L110-132 | POST_DRIVEN_INTERVAL + 帖驱动分支（已停用）|
| vibedollar_v2/pipeline/product_match.py | L312-345 | _has_user_scoring 窗口密度校验（P0-1 v2）|
| vibedollar_v2/pipeline/product_match.py | L153-154, L266-271 | _lead_text（title+body 打分）/ 入池（待加 body）|
| vibedollar_v2/pipeline/post_store.py | L256-300 | fts_match（PG tsv @@ / SQLite FTS，返回 body）|
| vibedollar_v2/mcp_server.py | L840-860, L925-940 | 闸门（sent 锁定）/ vibe_leads 返回（待加 body）|
| vibedollar_v2/mcp_server.py | L1044-1049 | vibe_submit_score 写 scoring_feedback |
| vibedollar_v2/pipeline/word_optimizer.py | L306-357, L386-449 | consume_feedback / audit_sample |
| docs/sub138-deletion-investigation-20260828.md | — | #138 消失（R19 误删）|
| docs/sub138-score-investigation-verdict-20260828.md | — | agent 核实（第三轮修正）|
