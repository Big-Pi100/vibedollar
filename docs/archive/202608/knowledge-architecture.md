# Vibedollar 知识架构设计方案

> 设计日期：2026年7月28日
> 目的：将成功案例、商业模式、获客渠道、AI工具链纳入统一知识架构

---

## 一、现状与原则

**核心原则**：所有知识库内容（商业模式、获客渠道、AI工具链）一律从 `knowledge/cases/` 已有成功案例自动提取。**不凭空捏造，不从外部调研补充，不依赖LLM编造。** 案例里有什么，知识库里就有什么。案例没有的字段就空缺，等新案例入库后自然扩展。

```
vibedollar/
├── knowledge/cases/                          # 成功案例知识库（已有，散落在项目根目录）
│   ├── index.yaml                  # 12个案例索引
│   └── *.yaml                      # 每个案例的完整数据
├── pipeline/
│   ├── cli.py                      # 主管线（Reddit需求发现→方案）
│   ├── vibe_opportunity.py         # 商机分析管线（读knowledge/cases/匹配）
│   └── vibe_product_demo.py        # 案例发现管线（写入knowledge/cases/）
└── prompts/
    ├── invert_product.md           # 含Step 1.5供需识别
    ├── solution.md                 # 方案生成
    └── grill_5.md                  # Acquisition Grill
```

**问题**：案例库孤零零放在项目根，商业模式和获客完全靠LLM自由发挥，没有结构化知识支撑。

---

## 二、目标架构

```
knowledge/
├── knowledge/cases/                          # 📦 成功案例（从 knowledge/cases/ 移入）
│   ├── index.yaml
│   ├── snag.yaml
│   ├── payout.yaml
│   └── ...
│
├── business-models/                # 💰 商业模式模式库
│   ├── index.yaml
│   ├── subscription.yaml           # 订阅制
│   ├── marketplace.yaml            # 平台抽成
│   ├── transaction.yaml            # 交易抽成
│   ├── freemium.yaml               # 免费增值
│   ├── affiliate.yaml              # 联盟佣金
│   ├── ads.yaml                    # 广告
│   └── hybrid.yaml                 # 混合模式
│
├── acquisition/                    # 📢 获客渠道模式库
│   ├── index.yaml
│   ├── ugc_meta_ads.yaml           # UGC→Meta付费广告 (Snag)
│   ├── influencer_growth.yaml      # 网红合作增长 (Payout)
│   ├── organic_social.yaml         # 社交媒体自然增长
│   ├── content_seo.yaml            # 内容营销+SEO (CodeGuide)
│   ├── partnership.yaml            # 渠道合作 (LaunchFast)
│   ├── build_in_public.yaml        # 公开构建 (Photo AI)
│   ├── product_led.yaml            # 产品驱动增长 (Letterly)
│   └── viral_trend.yaml            # 社交媒体热点 (Pep AI)
│
└── toolchains/                     # 🔧 AI工具链知识库
    ├── index.yaml
    ├── snag.yaml                   # Cursor+Claude Code+Supabase, 4-5h
    ├── payout.yaml                 # Cursor, 14天
    ├── letterly.yaml               # Cursor, 2个月
    ├── prayer_lock.yaml            # AI tools, 3天
    └── patterns.yaml               # 跨案例工具链模式总结
```

---

## 三、每个知识库的构成

> **所有内容一律从 `knowledge/knowledge/cases/` 已有案例提取，不凭空捏造，不从外部调研补充。**
> 提取方式：遍历所有 `status: complete` 案例 → 聚合其 `model.type`、`acquisition.primary`、`build.tools` → 去重整理 → 产出模式知识库。

### 3.1 案例覆盖度

当前12个案例中，可提取的知识密度：

| 案例 | 状态 | 商业模式 | 获客渠道 | 工具链 |
|:----|:----|:---------|:---------|:------|
| Snag | ✅ complete | subscription | ugc_growth | Cursor+Claude+Supabase, 4-5h |
| Payout | ✅ complete | subscription | influencer_growth | Cursor, 14天 |
| LaunchFast | ✅ complete | subscription | partnership_growth | — |
| ToneAdapt | ✅ complete | subscription | ugc_growth | — |
| Letterly | ✅ complete | subscription | product_led_growth | — |
| Photo AI | ⏳ pending | — | — | — |
| CodeGuide | ⏳ pending | — | — | — |
| Base44 | ✅ complete | acquisition | — | — |
| Prayer Lock | ⏳ pending | — | — | — |
| Pep AI | ⏳ pending | subscription | organic_social_media | — |
| MyFutureSelf | ⏳ pending | — | — | — |
| Profit AI | ⏳ pending | — | — | — |

数据完整的5个案例已覆盖3种商业模式变体（subscription为主）、3种获客渠道、2套工具链。需先补全pending案例的字段才能提取更多模式。

### 3.2 商业模式（business-models/）

从案例 `model.type` 字段提取，聚合归类：

```
# 提取逻辑
每个案例贡献: business_name → model.type
同类型合并 → 形成模式条目
同名不同案例的比较定价/数据差异
```

例如从Snag/Payout/ToneAdapt/Letterly/LaunchFast提取的 `subscription` 模式：

```
# business-models/subscription.yaml
# 来源：从案例库自动提取，非人工调研

derived_from:
  - snag:   "$30K MRR, $4.99-9.99/month, free trial"
  - payout: "$20K MRR"
  - launchfast: "$25K MRR"
  - toneadapt: "$25K MRR"
  - letterly: "$250K MRR"

common_traits:
  - free_trial → paid conversion
  - weekly/monthly/yearly tiering
  - high LTV if retention > 6 months

applicable_when:
  - 产品提供持续价值（非一次性使用）
  - 用户有高频使用场景
  
未覆盖的模式：
  [待更多case补充后自动扩展]
```

每个新案例入库时自动检查是否新增模式，避免重复。

### 3.3 获客渠道（acquisition/）

从案例 `acquisition.primary` 和 `acquisition.growth_loop` 字段提取：

```
# acquisition/ugc_ads.yaml
# 来源：从案例库自动提取

derived_from:
  - snag: "TikTok UGC → Meta付费广告 → 放大爆款素材"
  - payout: "UGC展示产品→病毒传播→付费广告放大"
  - toneadapt: "UGC增长"

common_pattern:
  1. 制作真实使用场景的短视频
  2. 自然获客（UGC爆发）
  3. 筛选高ROI素材投放付费广告
  4. 持续优化LTV/CAC

applicable_when:
  - 产品视觉上有吸引力（容易拍视频）
  - 客单价够支撑广告成本
```

### 3.4 AI工具链（toolchains/）

从案例 `build.tools` + `build_time` + 方法论等字段提取：

```
# toolchains/snag.yaml
# 来源：从案例库自动提取

derived_from: snag

tools:
  primary:
    - Cursor (主IDE)
    - Claude Code (AI编程)
    - Supabase (后端+DB)
    - Swift/SwiftUI (iOS原生)

timeline: "4-5 hours"
cost_estimate: "$0（AI月费已付，Supabase免费层起步）"

# toolchains/payout.yaml
derived_from: payout
tools:
  primary:
    - Cursor (主IDE)
timeline: "14 days"
```

跨案例汇总后可输出 `patterns.yaml`：

```
# toolchains/patterns.yaml
# 跨案例工具链模式总结

common_stack:
  - Cursor/Claude Code: 所有案例都用的AI编程工具
  - Supabase: 后端托管首选（Snag、Payout均使用）
  - SwiftUI / Flutter: 移动端快速开发

speed_insights:
  - 用AI描述UI截图 → 自动生成界面: Snag 4-5小时
  - 遇到Bug截图问AI: 缩短调试时间
  - Supabase免费层起步: MVP成本接近零
```

---

## 四、管线集成方案

### 4.1 主管线（cli.py）集成

```
Phase 1: 发现需求 (保持不变)
  invert_product.md → 构造帖 (已包含Step 1.5)
  
Phase 2: 竞品调研 (benchmark.py)
  → 不变，但搜索结果补充 `knowledge/knowledge/cases/` 匹配

Phase 3: 方案生成 (solution.md → grill.py)
  → 从 `knowledge/business-models/` 加载可行商业模式列表
  → 从 `knowledge/acquisition/` 加载匹配获客策略
  → 从 `knowledge/toolchains/` 评估技术可行性和成本
  → 输出：方案 + 推荐商业模式 + 推荐获客渠道 + 工具链建议
```

### 4.2 商机分析管线（vibe_opportunity.py）集成

```
当前：只匹配 knowledge/cases/ 知识库
改进后：同时匹配三库
  Phase 1: 特征提取 → 匹配 knowledge/cases/ + business-models/ + acquisition/
  Phase 2-3: 参考匹配结果生成方案
  Phase 4 Grill: 引用匹配的商业模式和获客数据验证
```

### 4.3 案例发现管线（vibe_product_demo.py）集成

```
当前：只发现成功案例
改进后：分析案例时同时提取
  - 该案例的商业模式类型
  - 该案例的获客渠道
  - 该案例使用的AI工具链
  写入知识库时自动更新三个索引
```

---

## 五、prompt 修改计划

| Prompt | 修改内容 | 状态 |
|:-------|:---------|:-----|
| `invert_product.md` | Step 1.5 明确"谁提供、谁需求" + 结构化输出 | ✅ **已修** |
| `solution.md` | 方案生成时引用 `knowledge/business-models/` 和 `knowledge/acquisition/` 知识 | ⏳ |
| `grill_5.md` | Acquisition Grill引用 `knowledge/acquisition/` 具体策略 | ⏳ |
| `vibe_solution.md` | 同步更新引用三库 | ⏳ |

---

## 六、文件位置迁移

```
当前位置       →       目标位置
knowledge/cases/                 knowledge/knowledge/cases/   (mv)
                       knowledge/business-models/  (新建)
                       knowledge/acquisition/     (新建)
                       knowledge/toolchains/      (新建)
```

所有读 `knowledge/cases/` 的代码需要更新路径指向 `knowledge/knowledge/cases/`。

---

## 七、实施顺序

> 所有知识库内容从 `knowledge/knowledge/cases/` 已有案例提取，不调研不编造。

| 优先级 | 任务 | 依赖 | 工作量 | 状态 |
|:------|:-----|:-----|:-------|:----|
| **P0** | 创建 `knowledge/` 目录，迁移 `cases` → `knowledge/cases` | 无 | 10min | ✅ 已完成 |
| **P0** | 修正所有代码路径 `cases/` → `knowledge/cases/` | ↑ | 15min | ✅ 已完成 |
| **P0** | 补全pending案例的字段（工具链、商业模式、获客），从已获取的访谈数据中提取 | 无 | 1h | ⏳ 进行中 |
| **P0** | 遍历complete案例，提取 `model.type` → 聚合去重 → `knowledge/business-models/` | 补全pending后最佳 | 30min |
| **P0** | 遍历complete案例，提取 `acquisition.primary` → 聚合去重 → `knowledge/acquisition/` | 补全pending后最佳 | 30min |
| **P1** | 遍历complete案例，提取 `build.tools` + `build_time` → 聚合去重 → `knowledge/toolchains/` | 补全pending后最佳 | 20min |
| **P1** | 更新 `solution.md` 引用三个知识库 | 知识库就绪 | 30min |
| **P1** | 更新 `grill_5.md` 引用获客知识库 | acquisition/就绪 | 15min |
| **P2** | 更新 `vibe_opportunity.py` 加载三个知识库 | 知识库就绪 | 30min |
| **P2** | 更新 `vibe_product_demo.py` 自动提取模式/渠道 | 知识库就绪 | 30min |

> **关键依赖**：当前12个案例只有5个complete。先补全pending案例的缺失字段（从已存访谈数据提取），然后再做知识库聚合。否则提取出来的模式会遗漏数据。

**最小可行方案**：即使只从5个complete案例提取，也能产出：
- 1种商业模式（subscription，5个案例支撑）
- 3种获客渠道（ugc_growth / influencer_growth / product_led_growth / partnership_growth）
- 2套工具链（Snag + Payout）
