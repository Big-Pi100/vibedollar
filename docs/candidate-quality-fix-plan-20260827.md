# vibedollar 候选质量修复方案（2026-08-27）

> **状态**: 待审批（基于双报告: industry-mapping-audit + candidate-quality-feedback-gap）
> **目标**: 候选质量从"开环"（静态 seed + 静态映射）→"闭环"（数据流恢复 + 自愈机制）
> **原则**: 最小改动恢复数据流（P0 先行）→ 机制化防复发（P1/P2）→ 存量错配止损（并行）

---

## 〇、问题总览（方案要解决的 5 个缺口）

```
① 帖驱动候选无 kw → 用户评分无法关联词 → 降权断（20% 错配无反馈拦截）
② kw_feedback 断流 → 词优化空转（record_kw 仅词驱动——PG 不跑）
③ industry_keywords 零反馈 → 行业词 seed 即终态（无淘汰/扩充）
④ sub_feedback 断流 → 换血空转（帖驱动不写 record_sub）
⑤ wrong-mapped 无纠正 → 15 个严重错配订阅（20%）持续污染
```

---

## 一、P0 恢复数据流（3 项——最小改动——让优化"有数据可用"）

### P0-① 帖驱动入池带 kw + kw_type='industry'（断点 2 解除）

```
文件: vibedollar_v2/pipeline/post_driven_match.py（_match_batch）
现状: INSERT (sub_id, api_key, url, title, subreddit, score, reason,
  intent, status, created_at) —— 无 kw/kw_type（lead_pool 列已存在
  迁移 2026-08-23——只是帖驱动不写）
改动:
  hits 查询 SELECT DISTINCT k.industry_id, k.kw, count(*)（加 k.kw）
  → 每行业取命中数最大词（review 补设计——行为确定）:
    DISTINCT ON (k.industry_id) k.industry_id, k.kw, count(*) AS n
    ORDER BY k.industry_id, count(*) DESC
    ——每 (帖,行业) 一行——kw = 该行业命中数最大词
  INSERT 加 kw=代表词、kw_type='industry'
  （一帖多行业 → 每 (帖,行业) 一行——UNIQUE(sub_id,url) 兜底——最终
   落库 kw 为插入成功行——行为确定后不再随机）
效果:
  ✓ 用户评分反馈落到 scoring_feedback.kw=行业词（不再空）
  ✓ consume_feedback 可关联（见 P0-②）
  ✓ vibe_leads 返回 kw 有值（当前帖驱动候选 kw=''——用户看到空）
边界: 一帖多词——取 count 最大词或首个词（行业粒度足够——不追求词粒度）
验证: 领取帖驱动候选 → kw 非空 + kw_type='industry'；评分 → scoring_feedback.kw 有值
```

### P0-② consume_feedback 支持行业词降权（断点 3 起步）

```
文件: vibedollar_v2/pipeline/word_optimizer.py（consume_feedback）
现状: 只 UPDATE kw_feedback（f.kw != '' 且 kw∈专属词表）
改动: 加行业词分支——
  irrelevant 反馈且 kw ∈ industry_keywords →
    UPDATE industry_keywords SET hit_count = GREATEST(hit_count-1, 0)
    WHERE industry_id=?, kw=?
  （hit_count 现有列复用——负反馈即命中衰减——不新增表）
  trust 护栏复用（不可信用户减半——对齐现有逻辑）
边界:
  ⚠️ 行业词全局共享（多订阅用同一行业词）——降权影响所有关联产品
     ——这是行业词特性（全局质量信号）——反馈充分时正确
  ⚠️ 反馈少时降权可能误伤——设最低样本门槛（如该词累计反馈 ≥3
     才生效——对齐 MIN_SAMPLE_FOR_TRUST 模式）
效果: 行业词开始有"好坏"数据——低效词可识别（P1-① 数据源）
验证: 行业词 irrelevant 反馈 → hit_count 下降；低样本不误伤
```

### P0-③ 帖驱动写 record_sub（断点 4 解除）

```
文件: vibedollar_v2/v3_scheduler.py（run_pipelines PG 分支）
现状: backfill 后只回写 last_run_at——不写 sub_feedback
改动: backfill 返回后按 subreddit 聚合命中 → record_sub(subreddit,
  hit, pool_empty)——每 subreddit 调一次
  （review 补设计——关键澄清: record_sub 的 sub = subreddit（sub_
  feedback 键——与 sub_pull 同维度）——非 sub_id（产品订阅）——
  帖驱动候选关联的是帖的 subreddit（_match_batch hits 循环已拿到
  p.sub——按 p.sub 聚合本轮新增数即可——低改动但需明确）
  签名已确认: feedback.py:127 record_sub(sub, hit, pool_empty)
效果: sub_feedback 恢复数据 → optimize_sub_pool（换血）有依据
边界: hit=本轮新增（backfill 增量——非全量）——需 backfill 返回
  按 subreddit 统计的增量明细（比原方案略大——聚合 p.sub）
验证: run_pipelines 后 sub_feedback 有当日记录（subreddit 粒度）
```

---

## 二、P1 行业词优化机制（3 项——对齐 word_optimizer 模式）

### P1-① 低效行业词淘汰（数据源 = P0-②）

```
文件: 新 scripts/industry/optimize_industry_words.py（对齐 word_optimizer）
机制（run_daily 调度——每日）:
  低效判定: hit_count 低（<阈值）+ 相关反馈差（P0-② 数据）
    → status='retired'（不删除——可追溯）
  样本门槛: 该词累计反馈 ≥3 才判定（防误伤）
效果: 行业词从"seed 即终态"到"持续清洗"
验证: 低效词标记 retired → 帖驱动匹配不再命中（查询加 status='active'）
```

### P1-② 行业缺口 LLM 生成新词（数据驱动扩充）

```
机制（每周——run_daily 周任务）:
  候选缺失行业（product_industries 无映射的产品行业 / 候选长期 0
  的行业）→ LLM 生成新词（对齐 seed_words._gen 模式）
  验证命中（FTS 测试帖命中率）→ 达标入池（source='generated'）
效果: 行业词持续生长——覆盖新需求表达
验证: 新词入池 → 后续帖驱动命中数上升
```

### P1-③ 行业清单扩充（游戏/娱乐/教育/健康等非 SaaS 向）

```
文件: scripts/industry/seed_words.py（INDUSTRIES）+ map_products.py（SLUGS）
改动: 新增 8-10 个行业（gaming / streaming / education / health-fitness
  / fintech / travel / food-delivery / ecommerce-niche 等——覆盖
  PlayHub 这类"无行业可映射"的产品）
同步: 两处清单一致 + 灌入种子词（seed_words 跑一遍）
重映射: PlayHub 等无合适行业的存量产品（映射到新行业）
验证: PlayHub 映射到 gaming → 候选帖主题与游戏相关
```

---

## 三、P2 映射与质量自愈（3 项）

### P2-① 相关性审计接调度（防 wrong-mapped 复发）

```
工具已建: scripts/industry/candidate_relevance_audit.py（75 订阅已跑）
改动: 接 cron（每周）→ 输出低相关订阅清单 → 自动标记待检
  （lead_pool 加 audit 状态 or 独立 audit_log 表——简单起见
   audit 结果落 docs 或 run_log）
效果: 新增订阅/重映射后——错配自动被发现（不再等人工抽查）
验证: 下轮审计复跑 → 错配数下降（修复生效的证据）
```

### P2-② verify_mapping 接调度（LLM 双检）

```
文件: scripts/industry/verify_mapping.py（已存在——未接调度）
改动: 接 cron（每周——与 P2-① 错开）→ 复核全量映射 → 低置信
  映射标记待人工确认
效果: map_products 的 LLM 分类错误被第二道 LLM 检查拦截
验证: verify 输出低置信清单 → 与 P2-① 交叉验证
```

### P2-③ 候选质量巡检指标

```
文件: scripts/ops/ops_check.py（加 12 号检查）
改动: 巡检加"严重错配订阅数量"（每订阅抽样 3 候选 → LLM 相关
  性——成本高则改为周任务——日巡检用静态信号: 低分候选占比）
效果: 候选质量可观测（巡检邮件呈现——趋势监控）
验证: 巡检输出错配订阅数 → 修复后归零
```

---

## 四、存量错配止损（并行——不等 P0/P1）

### 4-① 15 个严重错配订阅映射修正

```
前置: 人工确认清单（LLM 判断启发式——LyricFast/Kinetic 等可能误判）
动作（确认后一次性）:
  - 错配订阅删除错误行业映射（product_industries）
  - 清理已污染候选（错配订阅 lead_pool 的无关帖——标记 retired）
  - 映射正确的行业（用现有 50 行业或等 P1-③ 新行业）
影响: sub179 PlayHub 等 15 个订阅候选恢复相关
```

### 4-② map_products LLM 偏置根治

```
文件: scripts/industry/map_products.py
改动: 分类 prompt 加约束——"无匹配行业 → 输出 null（不硬选通用
  行业）"——null 的产品走 R16 兜底/人工映射
效果: 未来新产品不再被塞进"最接近"的通用行业（1/2/57 过度附加
  根因消除）
验证: 重跑映射（抽样 5 个无匹配产品）→ 输出 null 而非硬选
```

---

## 五、实施顺序（依赖关系）

```
阶段 1（P0——恢复数据流——本周）:
  P0-① 帖驱动带 kw → P0-② 行业词降权 → P0-③ record_sub
  （① 是 ② 的前提——③ 独立——可并行 ①③ 后 ②）
  + 4-② LLM 偏置根治（独立——顺手）

阶段 2（存量止损——与阶段 1 并行）:
  4-① 15 订阅映射修正（人工确认清单 → 一次性执行）

阶段 3（P1——行业词优化——下周）:
  P1-① 淘汰（依赖 P0-② 数据积累 1 周）→ P1-② 生成 → P1-③ 扩充

阶段 4（P2——自愈机制——持续）:
  P2-① 审计接调度 → P2-② verify 接调度 → P2-③ 巡检指标
```

---

## 六、风险与边界

```
① 行业词全局共享 → 降权影响多产品——设样本门槛（≥3 反馈）+ 观察
② 帖驱动带 kw 后——评分反馈数据量激增（此前 kw='' 全断）——
  consume_feedback 处理量上升——分批处理防长事务
③ record_sub 每订阅每日 1 条——数据量小——无压力
④ P1-③ 扩充行业后重映射——影响现有候选（部分订阅候选主题变化）
  ——需用户确认重映射范围
⑤ LLM 审计/验证的调用成本——每周 1-2 次（64 订阅 × 2 工具）
  ≈ 130 次调用/周——约 ¥0.5/周（可控——LLM 成本预算内）
```

---

## 七、验证方案（每阶段验收标准）

```
阶段 1 验收:
  ✓ 帖驱动候选 kw 非空 + kw_type='industry'（MCP 领取实测）
  ✓ 行业词 irrelevant 反馈 → hit_count 下降（脚本验证）
  ✓ sub_feedback 每日有记录（run_log/sub_feedback 查询）
  ✓ review 口径澄清: 阶段 1 验收 = "新错配可被反馈拦截"（评分
    关联行业词生效——用户标 irrelevant → 该词降权）——存量错配
    修正归阶段 2 验收（重跑审计错配数下降）

阶段 2 验收:
  ✓ 15 个错配订阅候选主题与产品相关（审计复跑 <40 分归零）

阶段 3 验收:
  ✓ 低效行业词 retired 生效（匹配查询跳过）
  ✓ 新行业（gaming）候选主题正确（PlayHub 案例）
  ✓ 行业词数量增长（seed 2687 → 生成扩充）

阶段 4 验收:
  ✓ 周审计自动跑 + 错配自动标记（无需人工）
  ✓ 巡检呈现错配订阅数（修复后归零——趋势监控）
```

---

## 七-b、行业 id 实证（review 后终核——2026-08-27 直接查表）

```
⚠️ 行业 id 一律以 industries 表查询为准（AUTOINCREMENT 插入序——
  不等于 INDUSTRY_SLUGS 清单索引序——按清单推断会错）:
  生产实证（SELECT industry_id, name FROM industries）:
    id=1 social-media-scheduling | id=2 ai-writing-assistant
    id=34 link-in-bio | id=43 database-service | id=57 automation
  行业表 51 行 | industry_keywords distinct 50 | slug 清单 60
  （清单 60 = 代码定义——实际灌入 51——部分 slug 未建行业）
  过度附加行业（audit3 映射清单实证）: 1（社媒）/2（AI 文章）
    /57（automation）——被 30+ 订阅附加
  （有审查意见称 43=saas-boilerplate/57=stock-photo——生产实证
    不符——操作前必须查询确认——本方案以实证为准）
```

## 八、涉及文件清单

```
P0-① vibedollar_v2/pipeline/post_driven_match.py（INSERT 加 kw/kw_type）
P0-② vibedollar_v2/pipeline/word_optimizer.py（consume_feedback 行业词分支）
P0-③ vibedollar_v2/v3_scheduler.py（run_pipelines 写 record_sub）
P1-① 新 scripts/industry/optimize_industry_words.py
P1-② 同上（生成函数）
P1-③ scripts/industry/seed_words.py + map_products.py
P2-① scripts/industry/candidate_relevance_audit.py（接调度）
P2-② scripts/industry/verify_mapping.py（接调度）
P2-③ scripts/ops/ops_check.py（12 号检查）
4-① 生产数据（product_industries + lead_pool 清理——审批后执行）
4-② scripts/industry/map_products.py（prompt 约束）
```

*方案 2026-08-27 02:10 | 待审批——批准后按阶段 1 开始实施*
