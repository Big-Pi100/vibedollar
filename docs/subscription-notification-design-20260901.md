# 订阅候选就绪通知设计（防等待流失）— 2026-09-01

> **来源**：2026-09-01 用户指正——产品特性（候选积累非即时——30 分钟~数小时
> 冷门更久）必须在**对外公开文档说明**（已做：mcp-service-guide「候选积累特性」
> + vibe_subscribe 返回文案诚实化——mcp_server L829）；交付方式 = **邮件提醒**
> ——用户没耐心等结果就流失——就绪主动通知。
> **归属**：主程序产品能力（所有客户受益——营销系统作为客户同样体验）。

## 一、问题（实证）

```
现状: 订阅建立 → 后台 pipeline 积累候选（30min~数小时/冷门更久）
     → 用户【自己回来】 vibe_leads 查 → 首查候选 0 → 以为产品没用 → 流失
原返回文案: "几分钟后用 vibe_leads 查看"（误导——实际 30min~数小时）
```

## 二、设计（就绪邮件通知）

### 触发

```
product_pipeline 入池后（lead_pool 有 status='new'）→ 检测该订阅是否已通知
  → 未通知 → 发就绪邮件 → 标记已通知（notified）
去重: 每订阅【首次】就绪通知一次（防轰炸）——后续新批可选低频
      （如每订阅后续每 7 天汇总通知——待定）
```

### 邮件（复用注册邮件 SMTP——api_key 邮件已有通道）

```
主题: 你的订阅有候选就绪了（vibedollar）
正文: 你订阅的「{product}」有 {N} 条新候选
      —— Reddit 上有 {N} 条相关需求信号等待你领取
      领取: vibe_leads(subscription_id={id}, limit=20)（或网页账户查看）
      评分后解锁下一批（claim 后必须全评——relevant/irrelevant 都回传）
      —— vibedollar | find the customers who are already looking for you
```

### 去重标记（product_subs 加列）

```
ALTER TABLE product_subs ADD COLUMN notified INTEGER DEFAULT 0;  -- 首次就绪通知标记
（或 notified_at TEXT——记录通知时间——后续低频汇总用）
```

### 实现位置

```
主程序（v3_scheduler / product_pipeline——入池循环后检测 + 发信）
或独立通知器（每日巡检后处理——检测新就绪订阅 → 邮件）
——由主程序主导排期（营销侧不实现——作为客户消费该体验）
```

## 三、对外文档（已完成）

| 文档 | 内容 |
|---|---|
| `docs/mcp-service-guide.md` | 「候选积累不是即时的」（30 分钟~数小时——冷门更久——真实需求信号特性）+「就绪邮件通知」承诺 |
| `vibedollar_v2/mcp_server.py` L829 | vibe_subscribe 返回文案诚实化（不再"几分钟"误导）|

## 四、实施清单（主程序排期）

1. product_subs 加 notified 列（迁移）
2. 入池后检测 + 发就绪邮件（复用注册邮件 SMTP）
3. 首次通知去重（notified 标记）——后续低频汇总待定
4. 验证（订阅 → 候选入池 → 邮件收到 → 标记）

## 五、验收

- 新订阅候选就绪 → 用户 30 分钟内收到邮件（无需轮询）
- 每订阅首次通知一次（不轰炸）
- 通知含产品名 + 候选数 + 领取指引
