# 计费深度调研 (v2): 量的口径 · 公平使用 · 单位成本与定价对齐 (2026-09-10)

> 承接 `docs/billing-model-competitor-survey-20260910.md` (v1: 计量单位竞品对比)。
> owner 决定: ① **不设超额** —— 池规模固定即产品边界, 超了只能删 sub/词 或升级;
> ② fair-use 上限与价格需**更深调研, 与单位成本对齐**。
> 数据: 官网/第三方 2026-06~08 定价 + 我方服务器实测 (19:2x)。

## 1. 竞品的"量"与公平使用条款 (2026)

| 工具 | 计量 | 入门 | 中档 | 高档 | **量的上限/超额政策** |
|---|---|---|---|---|---|
| **Prowlo** (MCP 原生) | watchers + keywords | **$19** = 25 watchers + 20 kw | $79 Scale | $299+ Team | 宣称 "no compute units, no bandwidth quotas"; watcher 每小时检查; keyword monitor ~每日; 14 天试用(3 词) |
| **Syften** | community filters + **每日结果数** | $29.95 = 3 filters + **100 结果/天** | $49.95 = 20 filters + **200/天** | $119.95 = 100 filters + **500/天** | **硬性每日结果上限**; X/YouTube 为付费 add-on |
| **Brand24** | keywords + **mentions/月** | $249 = 3 kw + **2,000 mentions/月** | $349 = 7 kw + 10,000 | $499 = 12 kw + 40,000; $699 = 25 + 100,000 | mention 配额 + **加购 $25/kw、$25/10k mentions**; 刷新 12h/小时/实时 分档 |
| **Octolens** | keywords + mentions/月 | **$159 = 10 kw + 15,000 mentions** | $499 = 40 kw + 50,000 | Custom | **超额明码: $0.013/mention、$10/额外 kw**; 7 天试用 1,000 mentions |
| **Mentionkit** | keywords + mentions/月 | $30 = 10 kw + 5,000 | $60 = 20 kw + 10,000 | $150 = 40 kw + 20,000 | 硬性月配额 |
| **Redreach** | 席位 + 量 | $19 Starter | $39 Growth | $79 Pro(agency) | 按档限量; $12 三天体验 |
| **KWatch** | keywords | $19 | — | — | — |
| **Apify** (管道) | **按条** | $20/1k leads + $60/1k searches | — | — | 纯按量 |
| **F5Bot** | 关键词邮件提醒 | $0 | — | — | 免费(不含分析) |

**规律**:
1. **双计量 = keywords(复杂度) + volume(结果/mentions, 用量)** —— volume 上限**明确、按档递增**
   (Syften 100/200/500 天; Brand24 2k→100k 月; Octolens 15k/50k; Mentionkit 5k/10k/20k)。
2. **刷新频率也是分档杠杆**(12h → 小时 → 实时)。
3. 超额普遍存在但**明码**(Brand24 $25/10k mentions; Octolens $13/1k)——
   我们选择**不设超额**, 靠"删减或升级", 更简单也更像 Prowlo 的"flat & predictable"。
4. 单位价 (归一化): **$/关键词** ≈ Mentionkit $3-3.75 · Syften $2.5/filter · Octolens $10-16/kw ·
   Brand24 $25/kw(add-on) ; **$/1k mentions** ≈ Brand24 $5.99-99.5 · Octolens $10.6 (超额 $13)。

## 2. 我方单位成本 (服务器实测)

**拉取吞吐**(v2.2 era, 7d 全量首拉):

| sub | posts | comments | 秒 | items/s |
|---|---:|---:|---:|---:|
| RoverPetSitting | 269 | 2,694 | 122 | 24.3 |
| dogs | 242 | 2,689 | 150 | 19.5 |
| DogAdvice | 961 | 2,931 | 134 | 29.0 |
| OpenDogTraining | 98 | 2,147 | 75 | 29.9 |
| DogCare | 39 | 38 | 114 | 0.7 |
| Dogwalking | 8 | 18 | 19 | 1.4 |
| roastmystartup | 195 | 274 | 113 | 4.2 |

- **单 sub 7d 首拉: 8-167 秒**(中位 ~110s); 增量拉取远小于此。
- 存储: post_store **767 MB / 542,741 帖 ≈ 1.4 KB/帖**; comment_store **89 MB / 50,016 评 ≈ 1.8 KB/评**; 库总 **2,326 MB**。
- 池: active 232 (其中 **小时级 166** / 日级 69) · retired 1,218。

**单 sub 月成本估算** (按中位 sub ≈ 3,000 items/7d):

| 成本项 | 估算 | 说明 |
|---|---|---|
| 存储 | ~20 MB/月 → **≈$0.002** | 按 $0.10/GB |
| 拉取工作线程 | 小时级增量 ~5-20s × 720 ≈ 1-4 h/月 → **≈$0.03-0.13** | 2 vCPU VPS ≈ $0.03/h |
| 匹配计算 (FTS × 轮次) | 48 轮/天 × 50 词 ≈ 2,400 次/天 → **≈$0.1-0.5** | 主导项, 随 词×sub×轮次 线性 |
| **合计** | **≈$0.2-0.7 / sub / 月** | — |

→ **pro 档 20 subs 的边际成本 ≈ $4-14/月**, 相对 $79 定价**毛利率 ~82-95%**。
**结论: 价格不构成成本约束; fair-use 的目的是保护共享拉取线程与速率上限、并防"20 个超大版"滥用
(这正是 GummySearch 的死因: 订阅价与实际数据成本脱钩)。**

## 3. 建议: 双计量 + 分档刷新 + fair-use 兜底 (不计费)

### 3.1 档位 (subs × keywords)

| 档位 | subs | keywords | 建议价 | 对标锚点 |
|---|---:|---:|---:|---|
| free / demo | 2 | 5 | $0 (14 天或 demo 上限) | Prowlo 试用 3 kw |
| **starter** | **10** | **20** | **$29/mo** | Prowlo $19(25 watchers/20kw) · Mentionkit $30(10kw/5k) · Redreach $19 · Syften $29.95(3 filters) |
| **pro** | **20** | **50** | **$79/mo** | Syften $49.95(20 filters) / $119.95(100) · Prowlo Scale $79 · Octolens $159(10kw/15k) · Brand24 $249(3kw) |
| scale (可选, 后续) | 40 | 100 | $149-199 | Syften PRO $119.95 · Octolens $499 |

- **starter 建议从 $39 降到 $29**: 入门带在 $19-30(Prowlo/Mentionkit/KWatch/Redreach),
  $39 会让我们在"只看价格"的对比里直接出局; 降到 $29 仍高于 Prowlo($19) 但**我们卖的是
  筛选过的线索 + 无结果上限**, 价值差可讲清。
- **pro $79 维持**: 夹在 Syften Standard($49.95) 与 PRO($119.95) 之间, 且关键词数(50)
  远多于同价位的 Prowlo(20) / Syften(20), 同时**不设 mentions/结果上限**(竞品全部设限)。
- 不设超额 → 触顶只能**删减 sub/词** 或 **升级** (与 Prowlo "flat & predictable" 同调)。

### 3.2 刷新频率分档 (竞品普遍如此, 且是我们真实的成本杠杆)

| 档位 | 拉取节奏 | 对标 |
|---|---|---|
| free | 每日 1 次 | Brand24 Individual 12h · Prowlo keyword 每日 |
| starter | 每 6 小时 | Brand24 Team 小时 · Syften 未标 |
| pro | 每小时 | Prowlo watcher 小时 · Brand24 Pro 实时(我们次一档) |

### 3.3 Fair-use 兜底 (条款级, 不计费、不提示用量)

- **每订阅每日入库条目上限**: starter **25,000 条/日**, pro **50,000 条/日**
  (参照: 我们最大的 12-sub SaaS 面实测 ≈11,500 条/日 → 上限≈典型值 4×);
- 触顶行为: **不额外收费**, 超出部分顺延到次日拉取(降级为"慢一些", 不断供);
- 条款写明"公平使用"用于防滥用(超大版堆叠), 与 GummySearch 式成本失控隔离。

## 4. 实现影响 (在 v1 清单基础上补充)

1. `TIER_LIMITS` 增加 `subs_max` / `kw_max` / `pull_cadence`; `delivered_scope` 退役为
   SLA 展示口径(计费不再挂钩);
2. 强制点: `vibe_sub_list_update`(现 `_SUB_LIST_MAX=100` → 按档) + 关键词新增(加 `kw_max`);
3. `vibe_submit_score` 去掉配额消耗与钱包扣费 → 纯反馈;
4. `vibe_balance` 暴露 `subs_used/subs_max`、`kw_used/kw_max`、`cadence`;
5. 交付评估 `commitment` 口径重定义(不再锚 quota, 改为池规模对应的可交付预期);
6. 对外文档/页面: `mcp-service-guide.md`(v1.5 `$0.05/条` 漂移 + Starter 500 vs 代码 800)、
   `site/pricing.html`、`llms.txt`、`SKILL`;
7. 迁移: 现有订阅均在新档内(#367 5 subs/24 kw; #371 12 subs/24 kw)。

## 5. 待 owner 决策 (收敛到 2 个)

1. **入门价**: $29(建议, 抢低价带) 还是维持 $39(品牌溢价)?
2. **fair-use 上限口径**: 用"每日入库条目"(建议 starter 25k / pro 50k), 还是改用
   "超大版计 2 个 slot"的权重法(更好懂, 但对客户更"玄")?
   —— 刷新分档(日/6 小时/小时)是否一并纳入档位差异?
