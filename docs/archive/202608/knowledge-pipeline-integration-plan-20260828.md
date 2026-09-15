# vibedollar 案例知识库管线整合方案（2026-08-28）

> 目标：理顺"案例知识库 → 案例筛选 → vibedollar 监控 → 内容生成"管线，清理重复结构
> 方法：3 路并行只读审计（知识库结构 / 案例筛选 / 监控生成）+ 综合
> 状态：**调查完成，方案待拍板**（未改动任何代码/数据）

---

## 一、全景：管线现状与核心断点

```
[知识库]                    [筛选]                  [监控]                  [内容生成]
knowledge/cases(484)   →   email_screen(26硬编码)  → vibe_subscribe  →  article_builder
vibedollar_knowledge        merge_case_to_sub          │                 (读 knowledge/cases
(946 完全重复)              (人工筛网×2)               ↓                   → 483 模板文)
                            track_type 死字段      lead_pool 候选     ❌ 六-f 素材链零代码
                                                    (Reddit 需求帖)      (文章=agent 手工)
```

**三个关键事实**：
1. **vibedollar_knowledge/ 是 946 文件字节级完全重复的孤儿目录**——主项目零 import、零部署、零消费，副本靠一次人工同步（5328864）追平，无机制保证
2. **"案例→订阅"链路强依赖人工**（挑名单→筛邮箱→甄别→分轨），自动化的只有"订阅→候选"（v3 管线完整闭环）
3. **六-f 方法论（素材=订阅真实线索）在代码里零实现**——内容侧仍挂在旧路径（article_builder 读案例库产模板文），文章生产 100% 依赖 agent 手工

---

## 二、知识库重复结构审计（完全重复判定）

### 2.1 重复度确认
| 项 | 结论 | 判定 |
|---|---|---|
| 两份 cases | 484/484 字节级一致（全量 SHA256 + 5 案例内容 diff 0 行）| **完全重复** |
| 三衍生维度 | acquisition(40)/business-models(7)/toolchains(415) 两侧全存在且字节一致 | **完全重复** |
| 消费方 | 7 个运行期消费者 100% 指向主项目 `knowledge/`（deploy.yml 同步的也是它）| vibedollar_knowledge **零消费** |
| import 检查 | 主项目零 import `vibedollar_knowledge`（仅 5 处文档/注释提及）| **孤儿目录** |
| git 历史 | 拆出 commit 被 08-17 重建抹平；拆出后 knowledge/ 有 4 个写入 commit；副本靠人工追平 | 数据重复/机制人工 |

### 2.2 额外死代码
| 文件 | 问题 |
|---|---|
| `vibedollar_knowledge/case_discoverer.py` | 与 `pipeline/modules/case_discoverer.py` SHA 全同；无人 import；**路径解析损坏**（in-place 指向不存在的 E:\data）|
| `vibedollar_knowledge/knowledge_service.py` | 与主项目版分叉（路径已适配 parent.parent）；**无人调用**；且即使运行也读主项目目录 |

---

## 三、案例筛选链路审计（强人工依赖）

### 3.1 实际数据流
```
Starter Story → batch_fetch(428 slugs) → starter_story_businesses.json
  → vibe_product_demo(LLM提取) → knowledge/cases/{id}.yaml
  → enrich_cases(字段补全) → index.yaml(483)
  → extract_knowledge(衍生 acquisition/toolchains/business-models)
  ──【人工断点】──
  → email_screen_cases(硬编码26产品, stdout不落盘)
  → 人工甄别邮箱 → merge_case_to_sub --track cold|hot
  → vibe_subscribe → 词表 → FTS → 打分 → lead_pool
```

### 3.2 断链点
| # | 断点 | 类型 |
|---|---|---|
| 1 | **知识库→筛选 零代码连接**（email_screen 硬编码 26 产品，不读 cases）| 🔴 |
| 2 | **track_type 死字段**（vibe_subscribe 无 track 参数；merge 不写；全库无 'seo' 写入路径——分轨只靠账号池）| 🔴 |
| 3 | **分轨扫描无脚本留存**（482→322热门/160冷门 是一次性操作，不可复现）| 🔴 |
| 4 | 双筛网脱节（邮箱筛选人工 stdout vs desc 过滤脚本——不校验邮箱）| 🟠 |
| 5 | automation-1786113825224（客户线索库 daily）已 PAUSED，cron 在仓库外 | 🟠 |

---

## 四、监控生成链路审计（闭环 + 核心断点）

### 4.1 监控侧（✅ 完整闭环）
```
vibe_subscribe → 词表(product_keywords: 初始化40词/每日优化/反馈降权)
  → sub_pull(60s采集) + 词搜(2h) → post_store
  → product_match(30min): FTS逐词匹配 → batch_score LLM打分(≥20)
  → lead_pool(含 heat 热度) → vibe_leads(原子领取) → vibe_submit_score(回灌)
  → 调度: v3_scheduler 词驱动主路径 + 帖驱动已停用 + 行业词已停用
```

### 4.2 内容侧（❌ 旧路径 + 核心断点）
| 断点 | 证据 |
|---|---|
| **① lead_pool→文章素材 无桥接代码**（核心）| article_builder 只读 knowledge/cases（L22-25）；六-f 素材链（候选帖+优化词+热度）无任何生产代码消费；文章=agent 手工 |
| ② product_signal 素材表（seo-plan 规划）从未建表 | grep 0 代码引用 |
| ③ track_type 只有列迁移无读写 | mcp_server L211，grep 仅 1 处 |
| ④ sub_feedback.top_kws 有写无读 | get_top_kws 0 调用方 |
| ⑤ 帖驱动/行业词停用 | ✅ 已闭环（修复非缺口）|

### 4.3 词表与案例库关联（❌ 完全独立两套数据）
| 维度 | product_keywords（监控侧）| knowledge/cases（内容侧）|
|---|---|---|
| 来源 | LLM 生成 | Starter Story 批量导入 |
| 存放 | DB 表 | YAML 文件 |
| 关联 | **无**——唯一间接点是人工 merge_case_to_sub | |

---

## 五、整合方案（待拍板）

### 5.1 知识库清理（立即可行，低风险）
```
① 删除 vibedollar_knowledge/ 全目录（946 文件孤儿）
   - 主项目消费方 100% 指向 knowledge/，删除零影响
   - 或保留为归档分支（git tag）而非工作区副本
② 或改子模块/软链（若坚持"独立项目"语义）——不推荐（主项目在用）
③ 顺带删除损坏的 vibedollar_knowledge/case_discoverer.py 路径问题
```
**建议**：① 直接删除 + git tag 归档（`knowledge-archive-20260816`）。单一数据源 = 主项目 `knowledge/`。

### 5.2 筛选链路自动化（P1，消除人工断点）
```
① 分轨扫描脚本化: scripts/industry/score_cases.py — 读 index.yaml →
   revenue_mrr>=50K 热门/否则冷门 → 输出清单 (替代一次性人工操作)
② track_type 落地: merge_case_to_sub 调用时写 track_type='seo'|'outreach'
   (vibe_subscribe 加可选 track 参数 或 merge 直接 UPDATE)
③ 邮箱筛选落盘: email_screen_cases 结果写 data/screen_result.json
   (人工甄别后 merge_case_to_sub 读取——消除 stdout 人工转抄)
④ 候选优先级入筛选: 从 lead_pool 候选最多产品选下一批
   (替代纯人工挑名单——已有执行日志先例)
```

### 5.3 内容生成桥接（P1，六-f 落地——核心）
```
① 建 product_signal 素材表 (seo-plan 已规划):
   id/sub_id/lead_id/url/title/score/kw/subreddit/heat/created_at
   → 导出器: 每订阅聚合 lead_pool score>=90 高分帖 + tail 词 + heat
② material_exporter.py: 按六-f 字段输出素材 JSON
   (替代 material_pick.py 终端打印——落盘可复用)
③ article_builder 改造 (或新 builder):
   读 product_signal 素材 (候选帖证据) + knowledge/cases 故事
   → 单产品垂直文 (词做骨架 + 帖做证据 + 案例做故事)
   —— 这才是六-f 的"素材=订阅真实线索"
④ 483 篇旧模板文: 判定 (精选发布/废弃/改造) 待用户定
```

### 5.4 优先级与工作量

| # | 动作 | 类型 | 优先级 | 工作量 |
|---|---|---|---|---|
| 1 | 删除 vibedollar_knowledge/（git tag 归档）| 清理 | **P0**（立即）| 5min |
| 2 | 分轨扫描脚本化 + track_type 落地 | 代码 | P1 | 0.5d |
| 3 | 邮箱筛选落盘 + 候选优先级入筛选 | 代码 | P1 | 0.5d |
| 4 | product_signal 表 + material_exporter | 代码 | **P1**（六-f 核心）| 1d |
| 5 | article_builder 改造为六-f 单产品垂直文 | 代码 | P1 | 1-2d |
| 6 | 483 篇旧模板文去留决策 | 决策 | P2 | — |

---

## 六、待用户拍板

1. **vibedollar_knowledge/ 删除 or 保留归档**？（建议：删除 + git tag）
2. **筛选自动化**是否实施（分轨脚本/track_type/邮箱落盘）？
3. **product_signal 素材表**是否落地（六-f 桥接核心）？
4. **483 篇旧模板文**去留？
5. 8 篇 reddit-demand 旧博客处理（沿用此前"暂不动"）？

## 附录：审计证据文件

| 环节 | 关键文件 |
|---|---|
| 知识库结构 | vibedollar_knowledge/README.md；git ls-tree 对比；deploy.yml L78 |
| 案例筛选 | scripts/email_screen_cases.py；scripts/merge_case_to_sub.py；customer-leads-merge-plan |
| 监控生成 | vibedollar_v2/mcp_server.py；product_match.py；social-pipeline/article_builder.py；marketing-plan-20260823.md（六-f）|
