# 判真独立服务设计（素材评分本地化——审计 2.2 定调）— 2026-09-02

> **用户定调（2026-09-02 audit 2.2）**：判真应作为**独立服务**——从 vibedollar
> 领取 → 评分 → 保存为**独立数据**（营销本地库），供营销系统调用。营销系统
> **不是每次直接从 MCP 调用服务**，而是调用【定期领取并评分后的帖子数据】。

## 一、现状与问题（链路 4 问前置）

```
现状: A1 (sub_selector) / A3 (content_planner) / 2b (mkt_scoring) / comp
      (fetch_competitor_leads) 各自直接调 MCP vibe_leads 领取 → 各自处理
问题: ① 判真逻辑散落各模块 (A1 判真已单点化到服务端 — 但领取/评分/闭合
        仍每模块各做一套 — 语义漂移风险)
      ② 无本地持久化 — 领取即用即弃 (vibe_leads 免费领取但帖不落本地 —
        复核/审计/离线分析无数据底座)
      ③ a1_judge_audit 抽样真值复核无数据源 — 只能现场 claim (干扰生产
        领取状态)
```

## 二、目标架构（用户定调）

```
┌─────────────┐   定期领取+评分    ┌──────────────────┐   消费    ┌──────────┐
│ vibedollar  │ ◄───────────────  │ 判真独立服务      │ ────────► │ A1 选材   │
│ (MCP 公网)  │  vibe_leads        │ lead_judge_sync   │  本地表    │ A3 选题   │
│ lead_pool   │  vibe_submit_score │ (scripts/ 每日)   │  materials│ 2b 评分   │
└─────────────┘ ────────────────► │                   │ ────────► │ 复核/审计 │
        回传评分 (闭合+回灌)       └──────────────────┘           └──────────┘

判真独立服务职责 (单一所有权 — 营销侧唯一 MCP 领取/回传入口):
  ① 领取: 遍历 active 订阅 → vibe_leads (posts + pending — 免费)
  ② 评分: 服务端已判 (posts = 判真单点化后的相关候选) — 服务端存证
     (2026-09-01 定调: A1 不再应用侧 LLM 判真 — 复用服务端判定)
  ③ 闭合: vibe_submit_score 回传 (防 sent 堆积 + 批次闸解锁 — 同 A1 机制)
  ④ 落库: 评分结果 + 帖全文存营销本地 materials 表 (幂等 post_id)
  ⑤ 复核 (2.2 缺口): 抽样已落库帖 → 人工/第二道 LLM 判真标注 →
     a1_judge_audit --score 统计误杀率 — 数据源 = 本地 materials (不再现场 claim)
```

## 三、数据契约（materials 表扩容）

现状 materials 表（A0 契约 — posts 迁移目标 — 从未启用）:
```sql
materials (id, sub_id, post_id, title, author, subreddit, body, score, created_at)
```
扩容（幂等加列 — 对齐 A1 证据契约 + 服务端判定字段）:
```sql
ALTER TABLE materials ADD COLUMN url TEXT DEFAULT '';      -- 帖链接 (抽验/证据)
ALTER TABLE materials ADD COLUMN reason TEXT DEFAULT '';   -- 服务端判定理由
ALTER TABLE materials ADD COLUMN intent TEXT DEFAULT '';   -- strong/medium/weak
ALTER TABLE materials ADD COLUMN kw TEXT DEFAULT '';       -- 来源词
ALTER TABLE materials ADD COLUMN verdict TEXT DEFAULT '';  -- relevant/irrelevant (服务端)
ALTER TABLE materials ADD COLUMN judge_source TEXT DEFAULT 'server'; -- server/llm/human
ALTER TABLE materials ADD COLUMN claimed_at TEXT DEFAULT '';  -- 领取时间
CREATE UNIQUE INDEX IF NOT EXISTS idx_mat_sub_post ON materials(sub_id, post_id);
```
去重键: (sub_id, post_id) — 同帖不同订阅分属不同 sub_id（轨道独立）——幂等重跑安全。

## 四、判真独立服务（新脚本 lead_judge_sync.py）

```
用法 (VPS cron — 稳定前每日 — 与 C1 同频):
  python scripts/lead_judge_sync.py [--dry-run] [--sub N] [--limit 20]

流程:
  ① 遍历 MKT_KEYS (mkt_01~10) + COMP_KEY active 订阅
  ② 每订阅: vibe_leads 领取 (limit — posts + pending)
     - posts: 服务端已评相关候选 (判真单点化 — 不再应用侧 LLM)
     - pending: 上次领取未评分 → 先回传闭合 (同 A1 防堆积)
  ③ 落库: 每帖写 materials (INSERT OR IGNORE — (sub_id, post_id) 幂等)
     - verdict=relevant (服务端已判) — judge_source='server'
     - 帖全文 body 截断存储 (≤4000 — 供复核/证据上下文)
  ④ 回传: 领取帖全量 submit_score (verdict=relevant — 闭合状态 —
     服务端机制 — 同 A1 存活回传) — 失败记 decisions + 告警
  ⑤ 复核采样 (2.2): 当日落库帖按 (sub_id, score desc) 抽 N 条 →
     落 audit 标注文件 (audits/judge_{date}_{sub}.md) — 待人工补 TRUE=
  ⑥ 记录 metrics judge_sync_daily {claimed, stored, scored, sampled}
     — mkt_check 消费 (领取>0 但 scored=0 → 告警 — 收敛前提缺失同款)

改造影响:
  A1 sub_selector: 领候选源保持 vibe_leads (邮件选材需最新领取) — 但
    证据/复核数据源 = 本地 materials (抽验/判真审计不再现场 claim)
  a1_judge_audit: --extract 改读本地 materials (status 不干扰生产领取)
```

## 五、与现有机制的关系（防破坏）

| 机制 | 关系 |
|---|---|
| 判真单点化 (09-01) | 保持一致 — 服务端已判 — 独立服务不重复 LLM 判真 |
| sent 批次闸 / pending | 独立服务统一领取+回传闭合 — 消除多模块各自领取的闸门竞争 |
| 词效过滤 (kw_effect) | A1 内保留 (应用侧数据驱动) — 独立服务存全量已判 |
| 竞品监控 comp | comp 订阅同样过独立服务 — 但 comp 轨道消费 objection_kb 入料 — 落库口径同 cold |
| 配额/成本 | vibe_leads 免费领取 — 回传不额外计费 (2026-08-20 定稿) |

## 六、实施步骤（分阶段 — 每步可验证）

```
阶段 1 ✅ (2026-09-02 — VPS 真实验证): lead_judge_sync 独立服务 (领195/
   落库195/闭合195/幂等 ✓) + 复核采样落 audits/
阶段 2 ✅ (2026-09-02): a1_judge_audit 改读本地 + mkt_check 16 号心跳告警
阶段 3 ✅ (2026-09-02 — VPS 部署 9 步全过): 营销管线正式表 pipeline_leads
   (materials 295 行迁移幂等 ✓) + A1/A3 消费切 pipeline_leads (不再 MCP
   claim — 状态机防重消费 — 真实草稿 #17/#18) + C1 stage_3 前置 judge_sync
   + mkt_scoring (stage_2b) 退役
```

## 七、验收

- pipeline_leads 落库 (judge_sync_daily stored>0 — 巡检 16 号消费) ✅
- 重跑幂等 (unique(sub_id,post_id)) ✅ VPS 实测
- A1/A3 消费 pipeline_leads 真实草稿产出 (sparktoro/leadbomb) ✅
- mkt_check 16 号 judge_sync 心跳 (claimed 99/stored 99/err 0) ✅
- a1_judge_audit 从 pipeline_leads 复核 (不干扰生产领取) ✅
