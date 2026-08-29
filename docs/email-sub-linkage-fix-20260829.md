# 邮箱-订阅关联修复方案（2026-08-29）

> 问题：邮箱数据（emails.json）与订阅（product_subs）两套孤立数据——无关联键，
> 邮件目标筛选本末倒置（先候选多→查邮箱→大部分不可发）
> 目标：冷门轨门槛"有邮箱才进"真正落地——邮箱入库时关联订阅，筛选自动按邮箱可得性

---

## 一、现状（已核实）

```
emails.json (27 条有邮箱): {domain, emails:{邮箱:来源页}} —— 无 product 名/无 sub_id
product_subs: product(长描述) + sub_id + track_type —— 无 domain 列
desc_fetch: 已有 _domains(name) 域名提取（可复用）
EmailEnrich: 已输出 {url, domain, emails} —— 但独立落盘 emails.json，未接订阅
→ 两套数据无 JOIN 键，冷门轨筛选靠人工
```

## 二、修复方案（3 步）

### ① product_subs 加 domain 列 + 订阅时回填

```python
# mcp_server.py 建表迁移（幂等）
_migrate_add_column(conn, "product_subs", "domain", "TEXT DEFAULT ''")

# vibe_subscribe 时回填（复用 desc_fetch._domains）
from vibedollar_v2.pipeline.desc_fetch import _domains
doms = _domains(product_name)  # 从产品名提取候选域名
# 取第一个可解析的（或全部存逗号分隔）
conn.execute("UPDATE product_subs SET domain=? WHERE id=?",
             (",".join(doms[:3]), sub_id))
```

**domain 来源**：product 描述太长不适合提取——应**从产品名/官网**提取。
现有 `desc_fetch._domains(name)` 已实现（产品名 → 候选域名列表）。
**存量回填**：对已有 96 订阅跑一次回填脚本（desc_fetch 逻辑 → UPDATE domain）。

### ② 邮箱数据接入订阅（domain 为 JOIN 键）

```python
# EmailEnrich 输出扩展：emails.json 保持 {domain, emails}
# 新增关联层：data/materials/emails_by_sub.json
#   {sub_id, domain, email: "xx@yy", verified: bool, fetched_at}
# 生成：读 product_subs.domain ↔ emails.json.domain JOIN → 落盘

# 筛选（冷门轨门槛自动）:
#   SELECT ps.id, ps.product, ej.email FROM product_subs ps
#   JOIN emails_by_sub ej ON ej.domain = ps.domain
#   WHERE ps.track_type='outreach' AND ps.status='active'
#     AND ej.verified=1
```

**关键**：`emails_by_sub.json` 由脚本生成（domain JOIN），**不手动维护**。
verified 标记：EmailEnrich 提取后人工/规则确认（滤占位）。

### ③ 邮箱清洗 + 筛选顺序反转

```python
# 邮箱清洗（滤占位/垃圾）:
BLOCK_PATTERNS = [
    "email@yourwebsite.com", "vous@exemple.fr", "example@", "name@",
    "your@", "user@", "admin@example",  # 占位
    "no-reply@", "noreply@", "donotreply@",  # 无回复
]
# 27 条 → 有效 ~23（滤 4 条占位 + no-reply 类）

# 筛选顺序（反转——先邮箱后候选）:
#   ① 有邮箱的 outreach 订阅（emails_by_sub JOIN）
#   ② 按候选数/相关性排序（lead_pool new 数）
#   ③ 取 top ≤5（邮件 ≤5/周红线）
```

## 三、实施步骤

| # | 动作 | 说明 |
|---|---|---|
| 1 | product_subs 加 domain 列（幂等迁移）| mcp_server.py |
| 2 | vibe_subscribe 回填 domain（复用 _domains）| 新订阅自动带 |
| 3 | 存量回填脚本 scripts/backfill_sub_domain.py | 96 订阅补 domain |
| 4 | 生成 emails_by_sub.json（domain JOIN）| 新脚本 scripts/gen_emails_by_sub.py |
| 5 | 邮箱清洗（BLOCK_PATTERNS 滤占位/no-reply）| email_enrich 或 gen 脚本内 |
| 6 | 邮件目标筛选：先邮箱后候选（top ≤5）| 替代人工挑 |

## 四、W2 修正（方案落地后）

```
修复后筛选（先邮箱）:
  ① emails_by_sub（有邮箱的 outreach 订阅）
  ② 按候选排 → 取 top 5
  → Truebase(inquire@)/Netcore(delight@) 确定 + 其他有邮箱的
    （如 indexly/korrel 等 EmailEnrich 结果——若已订阅则直接可用，
     未订阅则先订阅积累候选）
→ W2 首发 = 邮箱确定的订阅（Truebase + Netcore 起步，余 3 从有邮箱池补）
```

## 五、验收

| 项 | 标准 |
|---|---|
| domain 回填 | 96 订阅 domain 非空（存量脚本跑完）|
| emails_by_sub | 生成后 JOIN 结果可查（有邮箱订阅清单自动）|
| 邮箱清洗 | 27 → 有效 ~23（无占位/no-reply）|
| 筛选反转 | W2 选材 = 先邮箱后候选（不再选到没邮箱的产品）|
| 巡检 | 邮件健康节加"有邮箱订阅数"（冷门轨门槛状态）|

## 六、红线保持

- 邮件 ≤5/周 + 全个性化（不变）
- 邮箱隐私：emails.json/emails_by_sub 已 .gitignore（防泄露——复用现有规则）
- 敲门砖内容 = 真实需求证据（候选帖引用——六-f）
