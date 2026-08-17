# 案例知识库自动更新管线设计

> 目标：自动发现Starter Story/Product Hunt/Indie Hackers上的新成功案例，提取结构化数据，写入知识库

---

## 一、管线流程

```
定时触发（或手动）
  │
  ▼
Phase A: 搜索新案例
  ├── Starter Story: 搜索最新访谈（关键词 "Starter Story" + "$/mo"）
  ├── Product Hunt: 搜索最新产品（关键词 "Product Hunt" + "launch"）
  ├── Indie Hackers: 搜索收入分享
  └── X/Twitter: 搜索 build in public + revenue screenshots
  │
  ▼
Phase B: 去重判断
  ├── 提取候选产品名称
  ├── 对比 index.yaml 中已有案例
  └── 标记新案例 / 已存在 / 更新
  │
  ▼
[主理人介入] 用 WebSearch 搜索每个新案例的详细信息
  │
  ▼
Phase C: LLM提取结构化数据
  ├── 输入：WebSearch 搜索结果（多条+多个来源）
  ├── LLM 提取：名称/创始人/收入/构建时间/技术栈/商业模式/获客策略
  └── 输出：结构化的 YAML 内容
  │
  ▼
Phase D: 写入知识库
  ├── 生成 cases/{id}.yaml
  ├── 更新 cases/index.yaml
  └── 提交 git
  │
  ▼
Phase E: 通知结果
  └── 输出新增/更新的案例列表
```

## 二、关键设计决策

### 2.1 搜索策略

| 源 | 搜索方式 | 频率 |
|:---|:--------|:----|
| **Starter Story** | WebSearch `site:starterstory.com "month" "app"` | 每次手动触发 |
| **Product Hunt** | WebSearch `site:producthunt.com "launched" "maker"` | 每次手动触发 |
| **Indie Hackers** | WebSearch `site:indiehackers.com "MRR" "built"` | 每次手动触发 |
| **X/Twitter** | WebSearch `site:x.com "$K/mo" "built with"` | 每次手动触发 |

### 2.2 半自动工作流（主理人介入）

```
管线输出搜索词 → 主理人用 WebSearch 搜索 → 结果喂回管线 → 管线提取入库
```

主理人只需要做"搜索"这一步，提取和入库由管线自动完成。

### 2.3 LLM提取prompt

复用 `prompts/vibe_extract.md`，但因为输入是搜索结果而非产品描述，需要小幅修改。

### 2.4 去重逻辑

- 按 product_name 模糊匹配（去除空格/大小写/特殊字符后对比）
- 如果名称相似度 > 80% → 标记为"已存在"
- 如果名称不同但 founder_name 相同 → 标记为"该创始人新项目"

## 三、实现文件

| 文件 | 说明 |
|:----|:-----|
| `pipeline/vibe_product_demo.py` | 自动更新管线入口 |
| `prompts/vibe_discover.md` | 从搜索结果中提取候选案例的prompt |

## 四、手动触发方式

```bash
# 搜索新案例+展示候选列表
python pipeline/vibe_product_demo.py --search

# 用搜索结果提取+入库
python pipeline/vibe_product_demo.py --extract "paste搜索结果..."

# 全自动（搜索+提取+入库，需主理人介入搜索步骤）
python pipeline/vibe_product_demo.py --auto
```

## 五、实现优先级

| 阶段 | 内容 | 估算 |
|:----|:-----|:----|
| P0 | `prompts/vibe_discover.md` + `vibe_product_demo.py` 搜索+提取 | ~1小时 |
| P1 | 去重逻辑 + YAML写入 + 索引更新 | ~1小时 |
| P2 | 验证：跑一轮发现新案例 | ~0.5小时 |
