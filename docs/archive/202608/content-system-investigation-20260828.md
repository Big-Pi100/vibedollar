> **相关文档**（相互引用）:
> 📎 [marketing-plan-20260823](marketing-plan-20260823.md)
> 📎 [marketing-plan-review-after-data-base-20260829](marketing-plan-review-after-data-base-20260829.md)
> 📎 [seo-plan-20260822](seo-plan-20260822.md)

---

# vibedollar 内容/知识体系调查与现状梳理（2026-08-28）

> 调查背景：用户纠正"文章体系"理解——案例库+订阅线索融合创作（热门博客/冷门邮件）——
> 本文梳理：知识库三目录来源、产品清单来源、已生成文章资产质量、旧路径残留与正确路径

---

## 一、核心结论（先看这个）

```
✅ 正确内容体系（六-f 方法论——2026-08-26 用户定调）:
   素材 = vibedollar 订阅真实线索（Reddit 需求帖 + 优化词）
   单产品垂直文（词做 SEO 骨架 + 帖做证据血肉 + 邮件定向复用）
   热度二次创作（选材→拆解基因→二次创作→软植入）
   → 样板重做【待产出】——这是当前唯一卡点

❌ 旧路径残留（已清理/待处理）:
   ① "149 泛文"概念（实测 149 = 149 产品可生成——非草稿数——文档已修正）
   ② 483 篇 published 模板文章（单案例深解——模板拼装——SEO 发布风险高）
   ③ 8 篇 reddit-demand 博客（旧路径产物——不合格——暂不动）
```

---

## 二、知识库三个目录——来源与区别（已查实）

### 2.1 数量关系
```
vibedollar_knowledge/ 全树 946 yaml = cases 484 + acquisition 40
                                 + business-models 7 + toolchains 415
knowledge/cases = vibedollar_knowledge/knowledge/cases = 484（同一份数据）
```

### 2.2 目录定位与来源
| 目录 | 内容 | 来源 |
|---|---|---|
| **vibedollar_knowledge/**（946） | 知识库**独立项目**（2026-08-16 从主项目拆出——README 明说）——数据 + 服务代码（case_discoverer 案例发现 / knowledge_service 查询） | 数据源头 |
| **vibedollar_knowledge/knowledge/cases/**（484） | 案例库——**Starter Story 批量导入**（479/484 标注 platform: Starter Story, format: batch_import + 102 web/other）——字段：tagline/description/founder/build/revenue/sources | Starter Story 网页抓取 + LLM 字段提取 |
| **knowledge/**（484+40+7+415） | 主项目内同款（cases 同数据）+ **3 个衍生维度**（acquisition 获客 / business-models 商业模式 / toolchains 工具链——标注 `# source: auto-extracted from knowledge/cases/`——从 484 案例自动抽取） | 同源 + 自动衍生 |

### 2.3 案例库数据质量（抽查 200 个）
```
url 空 183/200（91.5%）  revenue 空 200/200（100%）
→ 批量导入的原始页信息有限——大部分案例残缺
→ 仅 snag 等精选案例完整（founder 全字段/收入/构建故事）
```

### 2.4 与文章生成的关系
```
article_builder.py（social-pipeline）: 读 knowledge/cases → 确定性模板
→ published/{slug}/article.json（483 篇——见 §三）
```

---

## 三、已生成文章资产——质量评估（483 篇全量扫描）

### 3.1 483 篇 published（article_builder 模板生成——零 LLM）
```
硬指标: 无空壳（<300 字符 0 篇）/ 无占位符（0 篇）
长度: 459-3159（avg 1452 / med 1061 字符——偏薄）
质量硬伤:
  ① 模板重复严重（每篇同款开头"这是X的故事——月入$X，所有数字
     来自创始人公开访谈"——483 篇同构）
  ② 标题同模板（"X做出Y：月入$Z的独立开发案例"）
  ③ 数据稀疏篇空洞（keytomic 459 字符——"公开财务数据有限，以方法论为主"占位）
  ④ 中英混排粗糙（中文正文插英文原文 description）
SEO 风险: 483 篇模板化重复 → Google Helpful Content 判"低质内容农场"风险
         → 全量发布风险 > 收益
```

### 3.2 8 篇 reddit-demand 博客（site/blog——旧路径产物）
```
《Who's Asking for X on Reddit (N Signals)》——hookle 36 Signals 等 8 篇
判定: 不合格（六-f 定调前的旧路径产物——用户确认）
处理: 暂不动（用户定——保留）
```

---

## 四、冷门/热门订阅清单——来源（已查实）

### 4.1 清单文件
`docs/marketing/product-list-outreach-20260823.md`（社媒排期/管理领域起步）

### 4.2 来源方式（人工搜集——与知识库无关）
```
① 找产品: whatlaunched.today / Product Hunt / Indie Hackers / 官网
   （Postiz/Hookle/Publer/Sprout 初筛）
② 冷门: 刚发布/小规模（SchedPilot 2026-05 发布 2 upvotes / Posthive
   无活跃订阅 / SocialCal 捷克独立创始人）
③ 找邮箱: 官网/创始人公开邮箱（GitHub 提交验证——redacted@postiz.com 等）
④ 订阅: vibe_subscribe → 管线积累 Reddit 候选
⑤ 双轨: track_type = seo（热门）/ outreach（冷门——人工判断 MRR/规模）
```

### 4.3 当前已订阅
```
Postiz(152 SEO)/Hookle(153 outreach)/SchedPilot(154)/Posthive(156)/
TryPost(157)/SocialCal(159) + 营销账号（Truebase 155 候选 29 高分等）
下一批待收: Metricool/SocialBee/Loomly/Crowdfire/Replug 邮箱
```

---

## 五、旧路径残留清理（已执行/待执行）

| # | 残留 | 处理 |
|---|---|---|
| 1 | marketing-plan L40/L245 "149 泛文"表述 | ✅ 已修正（改为六-f 样板重做） |
| 2 | marketing-plan L143 "实测 149"旧验证 | ✅ 已标注（旧路径——六-f 取代） |
| 3 | 8 篇 reddit-demand 博客 | ⏳ 暂不动（用户定） |
| 4 | 483 篇 published 模板文 | ⏳ 待定（不推荐全量发布——模板重复风险） |

---

## 六、结论与行动建议

### 6.1 正确体系（已确认）
```
案例库（知识库——故事素材）+ vibedollar 订阅线索（Reddit 需求素材）
→ 热门: 单产品垂直文（SEO——词骨架+帖证据+案例故事）
→ 冷门: 案例+线索 → 敲门砖邮件（获客）
```

### 6.2 卡点与下一步
```
① 样板重做【唯一卡点】: 选订阅产品 → 取词 → 取帖 → 热度二次创作
   → 线索充足性已验证: Truebase（155 new + 29 高分）可用
② 知识库: 不建议整理（A/B 方案——文章只挑完整案例即可）
③ 483 篇 published: 不推荐全量发布（模板重复 SEO 风险）
④ 产品清单: 继续扩充（每批 3-5 个——Metricool 等）
```

### 6.3 遗留问题（待用户决策）
```
- 8 篇 reddit-demand 博客最终处理（下架/重写/保留）
- 483 篇 published 的去留（精选发布？废弃？改造模板？）
- 知识库是否做轻整理（单一数据源标注）
```

---

## 附录：关键文件位置

| 文件 | 内容 |
|---|---|
| docs/marketing/marketing-plan-20260823.md | 推广总计划（六-f 方法论权威） |
| docs/marketing/product-list-outreach-20260823.md | 冷门/热门产品清单（人工搜集） |
| docs/marketing/seo-cold-start-plan-20260826.md | SEO 冷启动（GSC 已解锁） |
| vibedollar_knowledge/ | 知识库独立项目（946 yaml + 服务代码） |
| knowledge/ | 主项目知识库（484 cases + 衍生维度） |
| social-pipeline/published/ | 483 篇模板文章（article_builder 生成） |
| social-pipeline/article_builder.py | 模板生成器（确定性——零 LLM） |
| site/blog/ | 8 篇 reddit-demand（旧路径）+ 9 篇需求文 |
