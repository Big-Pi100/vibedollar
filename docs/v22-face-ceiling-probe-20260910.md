# v2.2 垂直供给面上限探针报告 (2026-09-10, dog walking)

> 状态: 探针子 agent 于 02:11 (+08) 停止写入, 未发最终报告 (会话外部进程/子 agent 通道
> 被环境禁用); 本报告由父 agent 依其原始产物整理 (probe_supply/, 135 文件) — 所有数字
> 可回溯到原始文件, 无推算替代实测, 推算处均标注口径。
> 批准: owner 2026-09-10 批准跑面上限探针 (dog 全量候选 sub 7d 实测 + SaaS 对照)。
> 关联: docs/v22-sub-face-strategy-20260910.md, docs/v22-perf-test-report-20260910.md,
> docs/delivery-assessment-design-20260910.md。

## 1. 方法与被测对象

- 订阅 #367 (pro, "dog walking scheduling app for independent dog walkers")。
- 候选 sub curation: catalog 域查询 (dog/pet/walk/sit/rover/wag) + ArcticShift 直拉
  两轮扫描 (37 + 49 个候选名), 存活判据 = 7d 有帖且承载狗步行业务社区。
- 最终清单 **18 sub** 于 01:35:52 经 `vibe_sub_list_update` mode=replace 落地, 02:00 前
  全部 in_pool (取货完成); 剔除噪声 sub doggrooming (perf 实证 0 交付/6 拒绝)。
- 评分: 5 轮领取+评分, 共 **97 条** (≤100 批准上限 ✓), 覆盖全部候选 (账本 162 = 45
  delivered + 117 rejected, 含 perf 期 65 条)。
- 原始数据: `E:\WorkBuddy\2026-07-22-12-51-59\vibedollar_v2\probe_supply\`
  (candidate_subs.md / ledger.json / probe_score_agg.json / comment_vol_7d.json /
  saas_density.json / saas_uncapped.json / scores_pass1-5.json / steady*.jsonl)。

## 2. 帖侧实测 (18-sub 全量面, 7d 语料窗)

| sub | matched | relevant | rel_rate | 7d posts (Arctic) |
|---|---|---|---|---|
| RoverPetSitting | 79 | 34 | 43.0% | 277 |
| petsitting | 13 | 6 | 46.2% | 79 |
| WagWalker | 6 | 4 | 66.7% | 9 |
| DogDayCare | 2 | 1 | 50.0% | 17 |
| Dogwalking | 2 | 0 | 0% | 8 |
| DogAdvice | 18 | 0 | 0% | ≥400 |
| dogs | 11 | 0 | 0% | ≥400 |
| puppy101 | 9 | 0 | 0% | 329 |
| Dogowners | 4 | 0 | 0% | 89 |
| Dogtraining | 4 | 0 | 0% | 289 |
| DogTrainingTips | 3 | 0 | 0% | 64 |
| OpenDogTraining | 2 | 0 | 0% | 98 |
| DogCare | 1 | 0 | 0% | 39 |
| PetBoarding | 1 | 0 | 0% | 1 |
| puppytraining | 1 | 0 | 0% | 15 |
| doggrooming (perf 期) | 6 | 0 | 0% | — |
| PetCare / Reactivedogs / puppy | 0 | 0 | — | 2 / 159 / 22 |
| **合计** | **162** | **45** | **27.8%** | — |

**分组结论 (关键)**:
- **从业者 sub** (RoverPetSitting/petsitting/WagWalker/DogDayCare/Dogwalking): 102 候选,
  **45 relevant (44.1%)** — 全部相关产出都来自这里。
- **养狗人/训练 sub** (其余 14 个): 54 候选, **0 relevant (0%)** — 扩面新增的全部是噪声。
  即 "加 sub" 在窄垂直迅速饱和: 4→18 sub (4.5×) 只多 54 候选、0 相关。

**7d 投影 ↔ 承诺线**:
- 候选: 162/7d = **23.1/天** vs 入池线 200/天 → **差 8.7×**
- 相关: 45/7d = **6.4/天** vs delivered 目标 100/天 → **差 15.6×**
- 探针自身口径 (仅其 97 条): 21 relevant / 97 = 21.6% (perf 期 24/65=36.9%)。

## 3. 评论通道: 未开采 (最大杠杆, 本次实测的重要副产物)

| sub | 7d posts | 7d comments |
|---|---|---|
| RoverPetSitting | 277 | **2000** |
| petsitting | 79 | **1700** |
| DogDayCare | 17 | 134 |
| WagWalker | 9 | 45 |
| Dogwalking | 8 | 18 |
| DogCare | 39 | 38 |
| PetCare/PetBoarding | 2 / 1 | 0 / 0 |

- 核心两 sub 评论体量 ≈ **7× 帖量** (3,700 vs 356 / 7d)。
- 但 162 条候选中 **评论候选 = 0**: 全量 grep `is_comment: true` / `kw_type: comment` /
  非空 `comment_id` 均无匹配 (探针 5 轮领取文件)。
- 代码机制确认 (`pipeline/product_match.py`): 帖匹配用 `kw_type='post'` 词 (L279),
  评论匹配用**独立的 `kw_type='comment'` 词** (L282, limit 15); #367 词表为帖侧词
  → comment 词为空 → L447 自述"词型限制取消待评论语料充实后放开"。
- 含义: 当前"窄垂直供给顶 ≈ 6 relevant/天"是**帖侧口径**; 评论语料 (≈529/天, 仅核心两
  sub) 未进匹配面。按帖侧 27.8% 密度粗估上限 ≈145 候选/天 — 但评论更短、密度不可直接
  类比, **必须实测** (加 comment 型词或按设计放开词型限制)。这是决定"窄垂直是否真的
  不可服务"的前置测量。

## 4. SaaS 热垂直对照 (12 sub, 7d)

| sub | 7d posts (封顶 800) | heur hits | manual 抽样 (y/5) |
|---|---|---|---|
| SaaS | 800 | 97 | 1 |
| SideProject | 800 | 27 | 0 |
| smallbusiness | 800 | 78 | 0 |
| buildinpublic | 773 | 32 | 1 |
| indiehackers | 718 | 65 | 1 |
| webdev | 670 | 36 | 0 |
| microsaas | 636 | 50 | 0 |
| EntrepreneurRideAlong | 613 | 44 | 0 |
| startups | 296 | 14 | 1 |
| roastmystartup | 197 | 107 | 3 |
| Entrepreneur | 63 | 7 | 3 |
| sweatystartup | 19 | 2 | 2 |
| **合计** | **6,385/7d ≈ 912/天** | 559 | **12/60 = 20%** |

- 未封顶实测 (saas_uncapped): SaaS 1,645/7d, SideProject 5,000/7d, smallbusiness 945/7d
  → 真实量级更大。
- **密度近似**: SaaS 20% vs dog 从业者 44% / 全面 27.8% — 需求密度不是差异来源;
  **差异是语料总量 (~40×)**。
- 推估: 热垂直 12 sub 封顶口径 ≈ 180 需求帖/天 > pro 100/天 delivered 线 →
  **扩面机制对热垂直成立** (与 repo 实证一致: 全库扫基线窗 matched 26 万/24h)。

## 5. 结论 (回答探针的两个问题)

1. **扩面后能否达到承诺线? 窄垂直 (dog): 不能。** 帖侧天花板 ≈ 23 候选/天、
   ≈6 相关/天, 距 pro 线 9-16×; 且扩面已饱和 (新增 14 sub 贡献 0 相关)。
   → owner 定方向 (交付评估 + 分层承诺) 得到实测支持。
2. **热垂直 (SaaS/创始人 — 客户主体): 能。** 供给 ~40× 于 dog, 密度相近, 12 sub 即
   >100/天量级 → 扩面机制通用可行, 承诺可维持。
3. **瓶颈定位**: 垂直语料总量 (热度) — 不是词表 (已 2 轮收敛)、不是 sub 数量、不是算法。
4. **未测杠杆 (前置测量建议)**: 评论通道。核心两 sub 评论 ≈7× 帖量却零候选 —
   在宣布窄垂直顶之前必须测评论启用后的日供给。

## 6. 缺陷与副作用记录

- **BUG (real)**: `vibe_sub_list_update` 的 `str(s).strip().lstrip("r/")` (mcp_server.py
  L2481) 用字符集合剥离, 会把**小写 r 开头的 sub 名**剥坏 (reactivedogs → eactivedogs)。
  探针以大写 R 规避 (Reactivedogs)。一行修复:
  `s = s[2:] if s.lower().startswith("r/") else s`。
- 大 sub (dogs/DogAdvice/SideProject/SaaS) Arctic 拉取封顶 400/800, 日量用 "≥" 口径。
- 评论量取回值 2000/1700 疑为分页/封顶值, 记为 "≥" 口径。
- 稳态观察仅 3 轮 × ~3 分钟 (02:05-02:11, pooled_today 恒 162) — 未覆盖完整管线周期;
  7d 投影改用 "7d 语料窗 ÷ 7" 口径 (每 sub 首拉即 7d backlog), 已在 §2 标注。
- delivered_month 45 含 perf 期 24 条; 探针自身 21 条。
- 探针未消耗完批准额度 (97/100 评分提交)。

## 7. 建议下一步 (待 owner 决策)

1. **评论通道实测 (推荐先做)**: 给 #367 加 comment 型词 (或按设计放开评论词型限制) →
   重测 per-sub 日供给 → 得出"帖+评"真实天花板; ~30-60min, 低配额成本。
2. **交付评估落地**: 以 dog 为第一例 (#367): 帖侧 帖/评合并前的诚实日线 ≈ 6/天;
   评论通道测完再更新。落 `vibe_sub_health` 扩展字段 (设计已定稿)。
3. **热垂直走扩面通用机制**: SaaS/创始人产品的 agent 清单扩到 10-20 sub 即 > 承诺线。
4. **修 lstrip bug + 部署** (一行, 影响所有小写 r 开头 sub 名)。

---

## 8. 追加更正 (2026-09-10 16:13 — 评论通道根因)

- §3 把"评论候选 0"归因于"评论匹配用独立 `kw_type='comment'` 词、而 #367 词表全为帖侧词"
  —— **该归因不成立 (不完整)**。真正根因: `comment_store.matched_at` **100% 行被污染为
  字面量两个引号 `''`** (49,742 / 49,742), 而评论匹配的水位条件是 `matched_at = ''`
  (真空串) → **一条评论都不会被扫描**; 词表里有没有 comment 词都一样为 0。
  已修复 (数据清洗 + 列默认值): 见 `docs/comment-channel-rootcause-fix-20260910.md` §3。
- §3 的**方向性结论依然成立**: 评论语料确实在库 (49,742 条 / 18 sub, tsv/FTS 可用),
  是未开采的供给面; 但 §3 里 "按帖侧密度粗估 ≈145 候选/天" 属**未验证上限**, 勿当结论 ——
  真实量级待下一轮管线实测 (修复时点 16:13; 基线 pooled_today=183 / stock=11 / delivered 51)。
- 补充发现 (§6 之外): 探针 #2 记录 **pending 锁** —— 10 条未评分 pending 会让
  `vibe_leads` 直接 `source_status=locked` / `posts=0`, 即使有候选也领不出。已评掉那 10 条
  (7 relevant / 3 irrelevant, 全为**帖**; found_at 跨 02:46→12:38 ≈ 22/天, 与帖侧估计吻合)。
- 另: 探针 #2 的 `PROGRESS.md` 称"部署端 `_match_comments` 用同一份 top-30 词表" ——
  该判断基于**陈旧工作区副本** (E:\WorkBuddy\2026-07-22-12-51-59\vibedollar_v2, 停在 08-27),
  非权威仓库/部署代码; 权威代码是分开取词 (post 30 / comment 15)。
