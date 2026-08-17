# vibedollar-knowledge（独立项目，2026-08-16 从主项目拆出）

> 定位：**vibedollar 的知识库服务**——类似案例 / 可用渠道 / 工具链 / 新发现候选。
> 主项目 vibedollar（输入产品→输出客户）**不再包含**本服务。

## 为什么独立

- 主项目聚焦核心闭环（扩词→搜索→评估→优化），知识库是**独立数据资产**
- 知识库有独立迭代节奏（案例积累/清洗/扩充），与线索管线解耦
- 需要时作为**可选 MCP 工具**挂回主项目（`vibe_knowledge`），不需要时零耦合

## 架构

```
vibedollar_knowledge/
  knowledge/              # 知识库数据 (484 案例, 3.6M)
    cases/{id}.yaml       # 案例 (methodology.pain_points 等)
    acquisition/          # 获客案例
    business-models/      # 商业模式
    toolchains/           # 工具链
  knowledge_service.py    # M7: 查询服务 (product_type/revenue 过滤, tier 权限)
  case_discoverer.py      # 案例发现/扩充
```

## 服务接口（挂回主项目时）

`vibe_knowledge(product_type, min_revenue, limit, headers)`:
- Free: 聚合视图（收入中位数/渠道 Top/工具链 Top/TOP3 案例摘要）
- Starter/Pro: 全量明细（limit 20/50）

## 与主项目的关系

- 主项目 `vibedollar_v2/` 不 import knowledge_service
- 知识库查询作为独立 MCP 服务部署（如需）
- 数据独立演进：知识库更新不触发主项目发布

## 保密

- 知识库为内部数据资产；对外不公开案例明细/方法论
